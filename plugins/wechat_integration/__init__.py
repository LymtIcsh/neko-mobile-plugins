from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any, Optional
import base64
import io
import os
import hashlib
import json
from pathlib import Path

from plugin.sdk.plugin import NekoPluginBase, lifecycle, neko_plugin, plugin_entry, Ok, Err, SdkError, tr, ui

from .config_store import WechatConfigStore
from .wechat_client import WechatClient
from .delivery import DeliveryJournal, SendOutcome

# Sliding-window cap: the most recent 20 turns (2 messages each: user + assistant), preventing an active session from overflowing history
MAX_HISTORY_TURNS = 20
MAX_HISTORY_MESSAGES = MAX_HISTORY_TURNS * 2


def build_open_ui_payload(*, plugin_id: str, available: bool, i18n=None) -> dict[str, Any]:
    path = f"/plugin/{plugin_id}/ui/" if available else ""
    message_key = "ui.open_path.message" if available else "ui.unavailable.message"
    default_message = "UI 已注册" if available else "UI 未注册"
    message = i18n.t(message_key, default=default_message) if i18n else default_message
    return {
        "available": available,
        "path": path,
        "message": message,
    }


class LoginSession:
    """WeChat QR-code login session"""

    def __init__(self, qrcode: str, qrcode_img_content: str):
        self.qrcode = qrcode
        self.qrcode_img_content = qrcode_img_content
        self.started_at = time.time()
        self.status = "wait"  # wait / confirmed / expired / error
        self.bot_token: Optional[str] = None
        self.account_id: Optional[str] = None
        self.base_url: Optional[str] = None
        self.user_id: Optional[str] = None
        self.error: Optional[str] = None


@neko_plugin
class WechatIntegrationPlugin(NekoPluginBase):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.file_logger = self.enable_file_logging(log_level="INFO")
        self.logger = self.file_logger
        self.config_store = WechatConfigStore(self.data_path())
        self._settings: dict[str, Any] = self.config_store.default_config()
        self.wechat_client: Optional[WechatClient] = None
        self._login_session: Optional[LoginSession] = None
        self._qr_expired_count = 0
        self._sync_buf: str = ""
        self._context_tokens: dict[str, str] = {}
        self._running: bool = False
        self._message_task: Optional[asyncio.Task] = None
        self._settle_memory_tasks: set[asyncio.Task] = set()
        self._shutdown_event = asyncio.Event()
        self._auth_state_lock = asyncio.Lock()
        self._wechat_sessions: dict[str, dict[str, Any]] = {}  # user_id → {history, last_activity}
        self._delivery_lock = asyncio.Lock()
        self._delivery_journal = None
        self._delivery_states: dict[str, str] = {}

    # ------------------------------------------------------------------ config
    async def _load_config(self) -> dict[str, Any]:
        self._settings = await self.config_store.load()
        return dict(self._settings)

    async def _ensure_config_initialized(self) -> dict[str, Any]:
        if not await self.config_store.exists():
            return self.config_store.default_config()
        return await self._load_config()

    async def _create_config(self) -> dict[str, Any]:
        self._settings = await self.config_store.create_empty()
        return dict(self._settings)

    async def _persist_config(self, settings: Optional[dict[str, Any]] = None) -> bool:
        try:
            candidate = dict(self._settings if settings is None else settings)
            identity_fields = ("token", "account_id", "user_id", "base_url", "bot_type")
            if any(candidate.get(key) != self._settings.get(key) for key in identity_fields):
                candidate["binding_revision"] = int(self._settings.get("binding_revision", 0)) + 1
            saving = asyncio.create_task(self.config_store.save(candidate))
            cancelled = False
            # 文件写入在线程中执行；重复取消也不能释放仍在写凭据的任务。
            while not saving.done():
                try:
                    await asyncio.shield(saving)
                except asyncio.CancelledError:
                    cancelled = True
            self._settings = saving.result()
            if cancelled:
                self._sync_client_from_settings()
                raise asyncio.CancelledError
            return True
        except Exception as e:
            self.logger.error(f"持久化微信配置失败: {e}")
            return False

    def _sync_client_from_settings(self) -> None:
        if self.wechat_client:
            self.wechat_client.base_url = str(self._settings.get("base_url") or "https://ilinkai.weixin.qq.com").rstrip("/")
            self.wechat_client.token = self._settings.get("token") or None

    # --------------------------------------------------------------- lifecycle
    @lifecycle(id="startup")
    async def startup(self, **_):
        if not await self.config_store.exists():
            await self._create_config()
        settings = await self._ensure_config_initialized()
        self.logger.info(f"[wechat_integration] startup settings loaded")

        self.wechat_client = WechatClient(
            base_url=str(settings.get("base_url") or "https://ilinkai.weixin.qq.com"),
            cdn_base_url=str(settings.get("cdn_base_url") or "https://novac2c.cdn.weixin.qq.com/c2c"),
            api_timeout_ms=int(settings.get("api_timeout_ms") or 15000),
            token=settings.get("token") or None,
        )

        self._sync_buf = str(settings.get("sync_buf") or "")

        self.register_static_ui("static")
        self.set_list_actions([
            {
                "id": "open_ui",
                "label": self.i18n.t("ui.actions.open", default="打开 UI"),
                "kind": "ui",
                "target": f"/plugin/{self.plugin_id}/ui/",
                "open_in": "new_tab",
            }
        ])
        return Ok({"status": "ready"})

    @lifecycle(id="shutdown")
    async def shutdown(self, **_):
        self._shutdown_event.set()
        if self._message_task and not self._message_task.done():
            self._message_task.cancel()
            try:
                await self._message_task
            except asyncio.CancelledError:
                pass
            self._message_task = None
        self._running = False

        # Every turn has already gone through /cache.  Flush the cached turns
        # before the plugin disappears so an otherwise-active conversation is
        # summarized/reviewed too.  Do not send ``history`` to /process here:
        # that endpoint persists its input again and would duplicate the turns
        # that /cache has already written.
        active_sessions = list(self._wechat_sessions.values())
        self._wechat_sessions.clear()
        if active_sessions:
            results = await asyncio.gather(
                *(
                    self._settle_memory_session(
                        str(session.get("her_name") or ""), reason="plugin_shutdown"
                    )
                    for session in active_sessions
                    if session.get("memory_enabled") and session.get("history")
                ),
                return_exceptions=True,
            )
            failures = sum(result is not True for result in results)
            if failures:
                self.logger.warning(
                    "[wechat_integration] failed to settle %d active memory session(s) on shutdown",
                    failures,
                )
        if self._settle_memory_tasks:
            results = await asyncio.gather(
                *list(self._settle_memory_tasks),
                return_exceptions=True,
            )
            failures = sum(result is not True for result in results)
            if failures:
                self.logger.warning(
                    "[wechat_integration] failed to settle %d pending memory session(s) on shutdown",
                    failures,
                )
        if self.wechat_client:
            await self.wechat_client.close()
            self.wechat_client = None
        return Ok({"status": "shutdown"})

    # --------------------------------------------------------- login helpers
    @staticmethod
    def _mask_token(token: str) -> str:
        normalized = str(token or "")
        if not normalized:
            return ""
        if len(normalized) <= 6:
            return "*" * len(normalized)
        return f"{normalized[:3]}***{normalized[-3:]}"

    def _is_logged_in(self) -> bool:
        return bool(self._settings.get("token"))

    def _is_login_session_valid(self) -> bool:
        if not self._login_session:
            return False
        elapsed_ms = (time.time() - self._login_session.started_at) * 1000
        return elapsed_ms < 5 * 60_000  # 5 minutes

    # --------------------------------------------------------- build state
    def _build_dashboard_state(self) -> dict[str, Any]:
        settings = dict(self._settings or {})
        is_logged_in = self._is_logged_in()
        login_session = self._login_session

        qrcode_url = ""
        if login_session and login_session.status == "wait":
            try:
                import qrcode as qrcode_lib
                img = qrcode_lib.make(
                    login_session.qrcode_img_content,
                    error_correction=qrcode_lib.constants.ERROR_CORRECT_L,
                    box_size=10,
                    border=2,
                )
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                qrcode_url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
            except Exception:
                qrcode_url = ""

        return {
            "login": {
                "logged_in": is_logged_in,
                "account_id": settings.get("account_id") or None,
                "user_id": settings.get("user_id") or None,
                "status": login_session.status if login_session else ("logged_in" if is_logged_in else "idle"),
                "error": login_session.error if login_session else None,
            },
            "qrcode": {
                "url": qrcode_url,
                "has_session": login_session is not None,
                "status": login_session.status if login_session else "idle",
                "expired_count": self._qr_expired_count,
            },
            "settings": {
                "base_url": settings.get("base_url", "https://ilinkai.weixin.qq.com"),
                "token_configured": is_logged_in,
                "token_masked": self._mask_token(str(settings.get("token") or "")),
                "bot_type": settings.get("bot_type", "3"),
                "show_onboarding": bool(settings.get("show_onboarding", True)),
                "auto_reply_running": self._running,
            },
            "config_ready": True,
            "deliveries": dict(getattr(self, "_delivery_states", {})),
            "ui": build_open_ui_payload(plugin_id=self.plugin_id, available=True, i18n=self.i18n),
        }

    # ------------------------------------------------------------ ui context
    @ui.context(id="wechat_integration")
    async def get_dashboard_context(self):
        state = self._build_dashboard_state()
        return {
            **state,
            "actions": [
                {"id": "start_login", "entry_id": "start_login"},
                {"id": "poll_login_status", "entry_id": "poll_login_status"},
                {"id": "refresh_qrcode", "entry_id": "refresh_qrcode"},
                {"id": "logout", "entry_id": "logout"},
                {"id": "save_settings", "entry_id": "save_settings"},
                {"id": "get_dashboard_state", "entry_id": "get_dashboard_state"},
                {"id": "start_auto_reply", "entry_id": "start_auto_reply"},
                {"id": "stop_auto_reply", "entry_id": "stop_auto_reply"},
                {"id": "send_message", "entry_id": "send_message"},
            ],
        }

    async def open_ui(self, **_):
        return Ok(build_open_ui_payload(plugin_id=self.plugin_id, available=True, i18n=self.i18n))

    # ------------------------------------------------------- plugin entries
    @plugin_entry(
        id="get_dashboard_state",
        name=tr("entries.get_dashboard_state.name", default="获取控制面板状态"),
        description=tr("entries.get_dashboard_state.description", default="读取微信插件当前的登录状态、二维码信息和配置。"),
        input_schema={"type": "object", "properties": {}},
    )
    async def get_dashboard_state(self, **_):
        return Ok(self._build_dashboard_state())

    @ui.action(id="start_login", label=tr("ui.qrcode.start", default="开始扫码登录"), refresh_context=True)
    @plugin_entry(
        id="start_login",
        name=tr("entries.start_login.name", default="开始扫码登录"),
        description=tr("entries.start_login.description", default="向微信 OpenClaw API 请求一个新的登录二维码，开始扫码登录流程。"),
        input_schema={"type": "object", "properties": {}},
    )
    async def start_login(self, **_):
        if not self.wechat_client:
            return Err(SdkError("微信客户端未初始化"))

        if self._is_logged_in():
            return Ok({
                **self._build_dashboard_state(),
                "message": self.i18n.t("messages.already_logged_in", default="已登录，无需重新扫码"),
            })

        try:
            bot_type = str(self._settings.get("bot_type") or "3")
            data = await self.wechat_client.get_qrcode(bot_type=bot_type)
        except Exception as e:
            self.logger.error(f"获取微信二维码失败: {e}")
            return Err(SdkError(f"获取二维码失败: {e}"))

        qrcode = str(data.get("qrcode") or "").strip()
        qrcode_img_content = str(data.get("qrcode_img_content") or "").strip()

        if not qrcode or not qrcode_img_content:
            return Err(SdkError("微信 API 未返回有效的二维码数据"))

        self._login_session = LoginSession(qrcode=qrcode, qrcode_img_content=qrcode_img_content)
        self._qr_expired_count = 0
        self.logger.info(f"[wechat_integration] 二维码已生成，等待扫码")

        return Ok(self._build_dashboard_state())

    @ui.action(id="poll_login_status", label=tr("ui.qrcode.poll", default="刷新登录状态"), refresh_context=True)
    @plugin_entry(
        id="poll_login_status",
        name=tr("entries.poll_login_status.name", default="查询扫码状态"),
        description=tr("entries.poll_login_status.description", default="轮询当前二维码的扫码状态，检查是否已被扫描或确认。"),
        input_schema={"type": "object", "properties": {}},
    )
    async def poll_login_status(self, **_):
        if not self.wechat_client:
            return Err(SdkError("微信客户端未初始化"))

        login_session = self._login_session
        if not login_session:
            return Ok({
                **self._build_dashboard_state(),
                "message": self.i18n.t("messages.no_qrcode", default="没有活跃的登录会话，请先获取二维码"),
            })

        try:
            data = await self.wechat_client.poll_qrcode_status(login_session.qrcode)
        except asyncio.TimeoutError:
            return Ok(self._build_dashboard_state())
        except Exception as e:
            self.logger.error(f"轮询微信扫码状态失败: {e}")
            if self._login_session is login_session:
                login_session.status = "error"
                login_session.error = str(e)
            return Ok(self._build_dashboard_state())

        # Logout or QR refresh may replace the session while the API call is in flight.
        if self._login_session is not login_session:
            return Ok(self._build_dashboard_state())

        status = str(data.get("status") or "wait").strip()
        login_session.status = status

        if status == "expired":
            self._qr_expired_count += 1
            if self._qr_expired_count > 3:
                login_session.error = self.i18n.t("errors.qr_max_retry", default="二维码已过期，超过重试次数，请刷新二维码")
                return Ok(self._build_dashboard_state())
            # Auto-refresh
            try:
                bot_type = str(self._settings.get("bot_type") or "3")
                new_data = await self.wechat_client.get_qrcode(bot_type=bot_type)
                new_qrcode = str(new_data.get("qrcode") or "").strip()
                new_img = str(new_data.get("qrcode_img_content") or "").strip()
                if new_qrcode and new_img and self._login_session is login_session:
                    self._login_session = LoginSession(qrcode=new_qrcode, qrcode_img_content=new_img)
                    self.logger.info(f"[wechat_integration] 二维码已过期，已自动刷新 ({self._qr_expired_count}/3)")
            except Exception as e:
                self.logger.warning(f"自动刷新二维码失败: {e}")
            return Ok(self._build_dashboard_state())

        if status == "confirmed":
            bot_token = data.get("bot_token")
            account_id = data.get("ilink_bot_id")
            base_url = data.get("baseurl")
            user_id = data.get("ilink_user_id")

            if not bot_token:
                login_session.error = self.i18n.t("errors.no_token", default="登录确认但未返回凭证")
                login_session.status = "error"
                return Ok(self._build_dashboard_state())

            async with self._auth_state_lock:
                if self._login_session is not login_session:
                    return Ok(self._build_dashboard_state())

                login_session.bot_token = str(bot_token)
                login_session.account_id = str(account_id) if account_id else None
                login_session.base_url = str(base_url) if base_url else None
                login_session.user_id = str(user_id) if user_id else None

                # Persist a copy so a failed write cannot partially mutate runtime auth state.
                logged_in_settings = dict(self._settings)
                logged_in_settings["token"] = login_session.bot_token
                if login_session.account_id:
                    logged_in_settings["account_id"] = login_session.account_id
                if login_session.user_id:
                    logged_in_settings["user_id"] = login_session.user_id
                if login_session.base_url:
                    logged_in_settings["base_url"] = login_session.base_url.rstrip("/")

                if not await self._persist_config(logged_in_settings):
                    login_session.status = "error"
                    login_session.error = self.i18n.t("errors.login_persist_failed", default="无法保存登录凭证")
                    return Ok(self._build_dashboard_state())
                self._sync_client_from_settings()

            self.logger.info(
                f"[wechat_integration] 登录成功: account_id={login_session.account_id} user_id={login_session.user_id}"
            )

        if status == "error":
            login_session.error = str(data.get("error") or data.get("errmsg") or "未知错误")

        return Ok(self._build_dashboard_state())

    @ui.action(id="refresh_qrcode", label=tr("ui.qrcode.refresh", default="刷新二维码"), refresh_context=True)
    @plugin_entry(
        id="refresh_qrcode",
        name=tr("entries.refresh_qrcode.name", default="刷新二维码"),
        description=tr("entries.refresh_qrcode.description", default="重新向微信 OpenClaw API 请求一个新的登录二维码。"),
        input_schema={"type": "object", "properties": {}},
    )
    async def refresh_qrcode(self, **_):
        # Reuse start_login logic
        return await self.start_login()

    @ui.action(
        id="logout",
        label=tr("ui.actions.logout", default="退出登录"),
        tone="danger",
        refresh_context=True,
    )
    @plugin_entry(
        id="logout",
        name=tr("entries.logout.name", default="退出登录"),
        description=tr(
            "entries.logout.description",
            default="停止微信消息监听并清除本机保存的登录凭证。",
        ),
        input_schema={"type": "object", "properties": {}},
    )
    async def logout(self, **_):
        # Commit the disk state first. If this fails, runtime stays logged in and
        # remains consistent with what the next plugin start would restore.
        async with self._auth_state_lock:
            logged_out_settings = dict(self._settings)
            for key in ("token", "account_id", "user_id", "sync_buf"):
                logged_out_settings[key] = ""

            if not await self._persist_config(logged_out_settings):
                return Err(SdkError(
                    self.i18n.t("errors.logout_failed", default="退出登录失败：无法清除本地登录凭证")
                ))
            self._sync_client_from_settings()
            self._login_session = None

        await self.stop_auto_reply()
        self._shutdown_event.set()
        self._running = False
        self._message_task = None

        self._qr_expired_count = 0
        self._sync_buf = ""
        self._context_tokens.clear()

        settle_candidates = [
            (user_id, session)
            for user_id, session in self._wechat_sessions.items()
            if session.get("memory_enabled") and session.get("history")
        ]
        failed_sessions = {}
        if settle_candidates:
            results = await asyncio.gather(
                *(
                    self._settle_memory_session(
                        str(session.get("her_name") or ""), reason="logout"
                    )
                    for _, session in settle_candidates
                ),
                return_exceptions=True,
            )
            failed_sessions = {
                user_id: session
                for (user_id, session), result in zip(settle_candidates, results)
                if result is not True
            }
            if failed_sessions:
                self.logger.warning(
                    "[wechat_integration] failed to settle %d active memory session(s) on logout",
                    len(failed_sessions),
                )
        self._wechat_sessions.clear()
        self._wechat_sessions.update(failed_sessions)

        self.logger.info("[wechat_integration] logged out and cleared local credentials")
        return Ok(self._build_dashboard_state())

    @ui.action(id="save_settings", label=tr("entries.save_settings.name", default="保存设置"), refresh_context=True)
    @plugin_entry(
        id="save_settings",
        name=tr("entries.save_settings.name", default="保存微信设置"),
        description=tr("entries.save_settings.description", default="保存微信插件当前的 API 地址、Bot 类型等设置。"),
        input_schema={
            "type": "object",
            "properties": {
                "base_url": {"type": "string"},
                "bot_type": {"type": "string"},
                "show_onboarding": {"type": "boolean"},
            },
            "additionalProperties": False,
        },
    )
    async def save_settings(
        self,
        base_url: Optional[str] = None,
        bot_type: Optional[str] = None,
        show_onboarding: Optional[bool] = None,
        **_,
    ):
        async with self._auth_state_lock:
            updated_settings = dict(self._settings)
            if base_url is not None:
                updated_settings["base_url"] = str(base_url or "https://ilinkai.weixin.qq.com").strip()
            if bot_type is not None:
                updated_settings["bot_type"] = str(bot_type or "3").strip()
            if show_onboarding is not None:
                updated_settings["show_onboarding"] = bool(show_onboarding)

            success = await self._persist_config(updated_settings)
            if success:
                self._sync_client_from_settings()

        payload = self._build_dashboard_state()
        payload["persisted"] = success
        return Ok(payload)

    # ------------------------------------------------------ message handling
    @staticmethod
    def _extract_text_from_item_list(item_list: list[dict[str, Any]] | None) -> str:
        if not item_list:
            return ""
        text_parts: list[str] = []
        for item in item_list:
            item_type = int(item.get("type") or 0)
            if item_type == 1:
                t = str(item.get("text_item", {}).get("text", "")).strip()
                if t:
                    text_parts.append(t)
            elif item_type == 2:
                text_parts.append("[图片]")
            elif item_type == 3:
                voice_text = str(item.get("voice_item", {}).get("text", "")).strip()
                text_parts.append(voice_text or "[语音]")
            elif item_type == 4:
                text_parts.append("[文件]")
            elif item_type == 5:
                text_parts.append("[视频]")
        return "\n".join(text_parts).strip()

    async def _generate_wechat_reply(self, user_id: str, message: str) -> str | None:
        """Generate a WeChat reply. WeChat is an owner-only channel, so the conversation partner is always the owner."""
        try:
            from config.prompts.prompts_sys import (
                SESSION_INIT_PROMPT,
                normalize_sys_prompt_locale,
            )
            from main_logic.core import apply_role_placeholders
            from utils.config_manager import get_config_manager
            from utils.llm_client import create_chat_llm_async
            from utils.language_utils import get_global_language_full

            config_manager = get_config_manager()
            master_name, her_name, _, catgirl_data, _, lanlan_prompt_map, _, _, _ = config_manager.get_character_data()
            model_config = config_manager.get_model_api_config("agent")
            base_url = str(model_config.get("base_url") or "").strip()
            model = str(model_config.get("model") or "").strip()
            api_key = str(model_config.get("api_key") or "").strip()

            if not base_url or not model:
                self.logger.warning("[wechat_integration] agent model not configured, skip reply")
                return None

            master_title = master_name if master_name else "主人"
            character_prompt = lanlan_prompt_map.get(her_name, "你是一个友好的AI助手")

            # Additional character-card fields
            current_character = catgirl_data.get(her_name, {})
            character_card_fields = {}
            for key, value in current_character.items():
                if key not in ["_reserved", "voice_id", "system_prompt", "model_type",
                               "live2d", "vrm", "vrm_animation", "lighting", "vrm_rotation",
                               "live2d_item_id", "item_id", "idleAnimation"]:
                    if isinstance(value, (str, int, float, bool)) and value:
                        character_card_fields[key] = value

            # Language
            # #2500 step 2: retrieve the full code, then normalize through prompts_sys. The old format="short"
            # conversion was incidental, not intentional; it collapsed zh-TW to zh and gave traditional-Chinese users simplified
            # templates. ⚠️ Raw full-code lookup is also wrong: simplified Chinese has full code 'zh-CN', while this table's key
            # is 'zh'.
            short_language = normalize_sys_prompt_locale(get_global_language_full())
            init_prompt_template = SESSION_INIT_PROMPT.get(
                short_language, SESSION_INIT_PROMPT["zh"],
            )

            # Build the system prompt
            system_prompt_parts = [
                init_prompt_template.format(name=her_name),
                apply_role_placeholders(character_prompt, lanlan_name=her_name, master_name=master_title),
            ]
            if character_card_fields:
                system_prompt_parts.append("\n======角色卡额外设定======")
                for field_name, field_value in character_card_fields.items():
                    rendered_value = apply_role_placeholders(
                        str(field_value), lanlan_name=her_name, master_name=master_title,
                    )
                    system_prompt_parts.append(f"{field_name}: {rendered_value}")
                system_prompt_parts.append("======角色卡设定结束======")
            system_prompt_parts.append(
                f"\n======身份定义======\n"
                f"- 你自己：{her_name}，你是当前回复者\n"
                f"- 主人：{master_title}，是固定身份\n"
                f"- 当前对话对象：{master_title}（微信ID: {user_id}），这就是{master_title}本人\n"
                f"- 微信是主人专用通道，通过微信联系你的人就是{master_title}本人\n"
                f"======身份定义结束======\n"
                f"\n======微信私聊环境（主人专用）======\n"
                f"- 你正在通过微信与{master_title}私聊\n"
                f"- 请保持角色设定，用简短自然的话回复（不超过50字）\n"
                f"- 不要使用 Markdown 格式，不要使用表情符号\n"
                f"- 记住你是 {her_name}，始终以 {her_name} 的身份回复\n"
                f"- 在回复中自然地称呼对方为\"{master_title}\"\n"
                f"- 注意不要重复之前的发言\n"
                f"======环境说明结束======"
            )
            system_prompt = "\n".join(system_prompt_parts)

            # Get or create conversation history
            now = time.time()
            self._cleanup_wechat_sessions(now)
            session_key = f"{her_name}:{user_id}"
            session = self._wechat_sessions.get(session_key)
            if session is None:
                # New session: load memory context
                memory_context = await self._fetch_memory_context(her_name)
                session = {
                    "history": [],
                    "last_activity": now,
                    "her_name": her_name,
                    "memory_enabled": True,
                }
                self._wechat_sessions[session_key] = session
                self.logger.info(
                    f"[wechat_integration] new session for {user_id}, memory_ctx_len={len(memory_context or '')}"
                )
            else:
                memory_context = None
            session["last_activity"] = now

            # Build the system prompt, including memory context
            final_system_prompt = system_prompt
            if memory_context:
                final_system_prompt = system_prompt + "\n\n" + memory_context

            # Build complete message list: system + history (trimmed to window cap) + new_user_msg
            messages = [{"role": "system", "content": final_system_prompt}]
            # Defensive trimming: take only the most recent MAX_HISTORY_MESSAGES messages
            recent_history = session["history"][-MAX_HISTORY_MESSAGES:]
            messages.extend(recent_history)
            messages.append({"role": "user", "content": message})

            llm = await create_chat_llm_async(
                model=model,
                base_url=base_url,
                api_key=api_key,
                max_completion_tokens=300,
                timeout=30.0,
                provider_type=model_config.get("provider_type"),
            )
            try:
                response = await llm.ainvoke(messages)
                reply = (getattr(response, "content", "") or "").strip()
                if reply:
                    # 草稿尚未发送，不写正式上下文或原记忆。
                    return reply
                self.logger.warning("[wechat_integration] LLM returned empty reply")
                return None
            finally:
                aclose = getattr(llm, "aclose", None)
                if callable(aclose):
                    try:
                        await aclose()
                    except Exception:
                        pass
        except Exception as e:
            self.logger.error(f"[wechat_integration] generate reply failed: {e}")
            return None

    def _cleanup_wechat_sessions(self, now: float | None = None) -> None:
        """Clean up WeChat sessions inactive for more than 5 minutes, finalizing memory before deletion"""
        if now is None:
            now = time.time()
        stale = [
            uid for uid, s in self._wechat_sessions.items()
            if now - s.get("last_activity", 0) > 300
        ]
        for uid in stale:
            session = self._wechat_sessions.get(uid)
            if session and session.get("memory_enabled") and session.get("history"):
                task = asyncio.ensure_future(
                    self._settle_memory_session(
                        session["her_name"], reason="idle_timeout"
                    )
                )
                self._settle_memory_tasks.add(task)
                task.add_done_callback(self._settle_memory_tasks.discard)
            del self._wechat_sessions[uid]
            self.logger.info(f"[wechat_integration] cleaned up stale session: {uid}")

    # ------------------------------------------------ Memory Server helpers
    @staticmethod
    async def _fetch_memory_context(her_name: str) -> str | None:
        """Load conversation memory from Memory Server"""
        try:
            import httpx
            from config import MEMORY_SERVER_PORT
            # WeChat has no explicit per-conversation locale.  Omitting the
            # process fallback lets Memory Server restore the durable locale.
            async with httpx.AsyncClient(timeout=5.0, proxy=None, trust_env=False) as client:
                response = await client.get(
                    f"http://127.0.0.1:{MEMORY_SERVER_PORT}/new_dialog/{her_name}",
                )
                if response.is_success:
                    memory = response.text.strip()
                    if memory:
                        return memory
        except Exception:
            pass
        return None

    @staticmethod
    async def _cache_memory_delta(her_name: str, messages: list[dict[str, Any]]) -> None:
        """Cache incremental conversation content to Memory Server"""
        try:
            import json
            import httpx
            from config import MEMORY_SERVER_PORT
            # Do not persist the process fallback as user-declared evidence.
            payload = {
                "input_history": json.dumps(messages, ensure_ascii=False),
            }
            async with httpx.AsyncClient(timeout=5.0, proxy=None, trust_env=False) as client:
                response = await client.post(
                    f"http://127.0.0.1:{MEMORY_SERVER_PORT}/cache/{her_name}",
                    json=payload,
                )
                if response.is_success:
                    return
        except Exception:
            pass

    @staticmethod
    async def _settle_memory_session(her_name: str, reason: str) -> bool:
        """Finalize sessions already persisted through ``/cache`` without writing conversation messages again."""
        if not her_name:
            return False
        try:
            import json
            import httpx
            from config import MEMORY_SERVER_PORT
            # /settle with an empty increment performs compression/review for
            # cached turns.  Passing the in-memory session history to /process
            # would append the same messages to recent history and SQLite again.
            # Locale is likewise omitted because WeChat did not declare one.
            payload = {
                "input_history": json.dumps([], ensure_ascii=False),
            }
            async with httpx.AsyncClient(timeout=30.0, proxy=None, trust_env=False) as client:
                response = await client.post(
                    f"http://127.0.0.1:{MEMORY_SERVER_PORT}/settle/{her_name}",
                    json=payload,
                )
                if response.is_success:
                    return True
        except Exception:
            # Keep the failure non-fatal, matching the cache path's behavior.
            pass
        return False

    def _binding_identity(self) -> dict:
        from utils.config_manager import get_config_manager
        manager = get_config_manager()
        data = manager.load_characters(require_authoritative=True)
        name = data.get("当前猫娘", "")
        uid = data.get("猫娘", {}).get(name, {}).get("_reserved", {}).get("character_uid", "")
        if not uid:
            raise ValueError("当前角色缺少稳定身份")
        # 文件版本能识别角色 A→B→A，而不仅比较最后的名字。
        path = Path(manager.get_config_path("characters.json"))
        stat = path.stat()
        return {"profileId": "neko:" + uid, "characterName": name,
            "accountId": f"{self._settings.get('account_id', '')}:{self._settings.get('user_id', '')}",
            "bindingRevision": int(self._settings.get("binding_revision", 0)),
            "roleRevision": [stat.st_mtime_ns, stat.st_size],
            "credentialsHash": hashlib.sha256(str(self._settings.get("token", "")).encode()).hexdigest()}

    async def _journal(self):
        if getattr(self, "_delivery_journal", None) is None:
            self._delivery_journal = DeliveryJournal(self.data_path())
            await self._delivery_journal.recover()
        return self._delivery_journal

    async def _stage_inbound_message(self, msg: dict[str, Any]):
        sender = str(msg.get("from_user_id") or "").strip()
        # 该插件是主人专用入口，二维码返回的主人身份不能被任意联系人继承。
        if not sender or sender != str(self._settings.get("user_id") or ""):
            return
        if str(msg.get("message_type", 1)) != "1" or not msg.get("message_id"):
            return
        text = self._extract_text_from_item_list(msg.get("item_list"))
        if not text:
            return
        journal = await self._journal()
        identity = await asyncio.to_thread(self._binding_identity)
        key, record = await journal.receive({**msg, "text": text}, identity)
        return journal, key, record

    async def _handle_inbound_message(self, msg: dict[str, Any]) -> None:
        if not hasattr(self, "_delivery_lock"):
            self._delivery_lock = asyncio.Lock()
        async with self._delivery_lock:
            staged = await self._stage_inbound_message(msg)
            if staged:
                await self._process_delivery(*staged)

    async def _resume_deliveries(self):
        if not hasattr(self, "_delivery_lock"):
            self._delivery_lock = asyncio.Lock()
        async with self._delivery_lock:
            journal = await self._journal()
            for key, record in await journal.records():
                if self._shutdown_event.is_set():
                    return
                await self._process_delivery(journal, key, record)

    async def _process_delivery(self, journal, key, record):
        if not hasattr(self, "_delivery_states"):
            self._delivery_states = {}
        self._delivery_states[key] = record["status"]
        if record["status"] in {"committed", "unknown", "model_unknown", "superseded", "abandoned"}:
            return
        frozen = record["input"]
        for other_key, other in await journal.records():
            if record["status"] != "accepted" and other_key != key and other["status"] in {"unknown", "model_unknown", "sending", "generating"} and all(
                other["input"].get(field) == frozen.get(field) for field in ("accountId", "profileId", "targetId")):
                return
        def current_identity(value):
            return all(frozen.get(field) == value.get(field) for field in
                ("profileId", "accountId", "bindingRevision", "roleRevision", "credentialsHash"))
        if record["status"] != "accepted":
            if self._shutdown_event.is_set() or not current_identity(await asyncio.to_thread(self._binding_identity)):
                await journal.update(key, status="superseded", error="账号或角色已变化")
                return
            if not record["draft"]:
                await journal.update(key, status="generating")
                try:
                    reply = await self._generate_wechat_reply(user_id=frozen["targetId"], message=frozen["text"])
                except BaseException:
                    await asyncio.shield(journal.update(key, status="model_unknown", error="模型结果待核对"))
                    raise
                if not reply:
                    await journal.update(key, status="model_unknown", error="模型未确认完整答复")
                    return
                record = await journal.update(key, draft=reply, status="ready")
            if self._shutdown_event.is_set() or not current_identity(await asyncio.to_thread(self._binding_identity)):
                await journal.update(key, status="superseded", error="生成后账号或角色已变化")
                return
            await journal.update(key, status="sending")
            self._context_tokens[frozen["targetId"]] = frozen["contextToken"]
            try:
                outcome = await self._send_text_message(frozen["targetId"], record["draft"], client_id=record["clientId"])
            except BaseException:
                await asyncio.shield(journal.update(key, status="unknown", error="发送期间中断，结果待核对"))
                raise
            record = await journal.update(key, status=outcome.status, error=outcome.error)
            self._delivery_states[key] = outcome.status
            if outcome.status != "accepted":
                return
        # 发送后切号也保留原事件回执；只提交原冻结身份，不再发消息。
        part = {"id": "reply-text", "type": "text", "purpose": "answer", "text": record["draft"],
            "semanticId": "reply", "semanticText": record["draft"]}
        message = {"profileId": frozen["profileId"], "scope": "personal", "provider": "WECHAT",
            "accountId": frozen["accountId"], "eventId": frozen["eventId"], "text": frozen["text"],
            "targetId": frozen["targetId"], "senderId": frozen["targetId"], "conversationId": frozen["targetId"],
            "conversationKind": "owner", "isGroup": False}
        payload = record.get("commit") or {"message": message, "turnId": record["clientId"],
            "createdAt": int(time.time() * 1000), "draft": {"reply": record["draft"], "parts": [part]},
            "delivery": {"receiptId": record["clientId"], "confirmedParts": [
                {"partId": "reply-text", "semanticId": "reply", "semanticText": record["draft"]}]}}
        await journal.update(key, commit=payload)
        try:
            await self._commit_delivery(payload)
        except Exception:
            self.logger.warning("微信已获发送回执，记忆提交待恢复；不会重发")
            return
        await journal.update(key, status="committed", error="")
        self._delivery_states[key] = "committed"
        session = self._wechat_sessions.get(f"{frozen['characterName']}:{frozen['targetId']}")
        if session is not None:
            session["history"].extend([{"role": "user", "content": frozen["text"]}, {"role": "assistant", "content": record["draft"]}])
            del session["history"][:-MAX_HISTORY_MESSAGES]

    async def _commit_delivery(self, payload):
        import httpx
        from config import MAIN_SERVER_PORT
        from utils.instance_access import instance_key
        token = await asyncio.to_thread(instance_key)
        async with httpx.AsyncClient(timeout=30, proxy=None, trust_env=False) as client:
            result = await client.post(f"http://127.0.0.1:{MAIN_SERVER_PORT}/api/platform/commit", json=payload,
                headers={"Authorization": "Bearer " + token})
            result.raise_for_status()
            if result.json().get("status") != "committed":
                raise RuntimeError("原记忆未确认提交")

    async def _poll_inbound_updates(self) -> None:
        if not self.wechat_client:
            return

        async with self._auth_state_lock:
            polling_identity = await asyncio.to_thread(self._binding_identity)
        data = await self.wechat_client.get_updates(sync_buf=self._sync_buf)

        def same_binding():
            current = self._binding_identity()
            return current == polling_identity and not self._shutdown_event.is_set()

        async with self._auth_state_lock:
            if not await asyncio.to_thread(same_binding):
                return

        ret = int(data.get("ret") or 0)
        errcode = data.get("errcode", 0)
        if ret != 0 and ret is not None:
            errmsg = str(data.get("errmsg", ""))
            self.logger.warning(
                f"[wechat_integration] getupdates error: ret={ret} errcode={errcode} errmsg={errmsg}"
            )
            return
        if errcode and int(errcode) != 0:
            errmsg = str(data.get("errmsg", ""))
            # Session timeout: clear token, force re-login
            if int(errcode) == -14:
                self.logger.warning(
                    "[wechat_integration] session timeout, clearing token for re-login"
                )
                async with self._auth_state_lock:
                    if not await asyncio.to_thread(same_binding):
                        return
                    if not await self._persist_config({**self._settings, "token": "", "sync_buf": ""}):
                        raise OSError("微信失效凭据未确认清除")
                    self._sync_buf = ""
                    self._context_tokens.clear()
                    self._login_session = None
                    self._sync_client_from_settings()
                return
            self.logger.warning(
                f"[wechat_integration] getupdates error: ret={ret} errcode={errcode} errmsg={errmsg}"
            )
            return

        staged = []
        for msg in data.get("msgs", []) if isinstance(data.get("msgs"), list) else []:
            if self._shutdown_event.is_set():
                return
            if not isinstance(msg, dict):
                continue
            async with self._auth_state_lock:
                if not await asyncio.to_thread(same_binding):
                    return
                record = await self._stage_inbound_message(msg)
            if record:
                staged.append(record)
        # 整批先落盘，再推进游标；生成失败不丢弃同一响应中的后续消息。
        if data.get("get_updates_buf"):
            async with self._auth_state_lock:
                if not await asyncio.to_thread(same_binding):
                    return
                candidate = {**self._settings, "sync_buf": str(data["get_updates_buf"])}
                if not await self._persist_config(candidate):
                    raise OSError("微信接收游标未确认保存")
                self._sync_buf = candidate["sync_buf"]
        if not hasattr(self, "_delivery_lock"):
            self._delivery_lock = asyncio.Lock()
        async with self._delivery_lock:
            for record in staged:
                await self._process_delivery(*record)

    async def _send_text_message(self, user_id: str, text: str, *, client_id: str = "") -> SendOutcome:
        if not self.wechat_client or not self._is_logged_in():
            self.logger.warning("[wechat_integration] cannot send: not logged in")
            return SendOutcome("not_started", "未登录")
        if not text or not text.strip():
            return SendOutcome("not_started", "消息为空")

        context_token = self._context_tokens.get(user_id)
        if not context_token:
            self.logger.warning(
                f"[wechat_integration] no context_token for {user_id}, cannot send"
            )
            return SendOutcome("not_started", "缺少原会话上下文")

        payload = {
            "base_info": {"channel_version": "kiraai"},
            "msg": {
                "from_user_id": "",
                "to_user_id": user_id,
                "client_id": client_id or uuid.uuid4().hex,
                "message_type": 2,
                "message_state": 2,
                "context_token": context_token,
                "item_list": [
                    {"type": 1, "text_item": {"text": text.strip()}}
                ],
            },
        }

        try:
            await self.wechat_client.send_message_payload(payload)
            self.logger.info(f"[wechat_integration] send_message ok: to={user_id} len={len(text)}")
            return SendOutcome("accepted")
        except Exception as e:
            return SendOutcome("rejected" if getattr(e, "definitely_rejected", False) else "unknown", type(e).__name__)

    async def _run_message_loop(self) -> None:
        while not self._shutdown_event.is_set():
            if not self._is_logged_in():
                await asyncio.sleep(2)
                continue
            try:
                await self._resume_deliveries()
                await self._poll_inbound_updates()
                if not self._shutdown_event.is_set():
                    await asyncio.sleep(1)
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.logger.error(f"[wechat_integration] poll inbound failed: {e}")
                await asyncio.sleep(5)

    # --------------------------------------------------- plugin entries (msg)
    @plugin_entry(
        id="start_auto_reply",
        name=tr("entries.start_auto_reply.name", default="开始消息监听"),
        description=tr(
            "entries.start_auto_reply.description",
            default="开始接收微信消息并自动推送到 AI 对话，AI 可以直接回复。",
        ),
        input_schema={"type": "object", "properties": {}},
    )
    async def start_auto_reply(self, **_):
        if os.environ.get("NEKO_ANDROID_RUNTIME") == "1":
            return Err(SdkError("Android微信收发由社交连接中的原生入口负责，请在那里连接账号，避免重复监听"))
        if not self._is_logged_in():
            return Err(SdkError(
                self.i18n.t("errors.not_logged_in", default="未登录，请先扫码登录后再开始消息监听")
            ))
        if self._running:
            return Ok({"status": "already_running"})

        self._shutdown_event.clear()
        self._running = True
        self._message_task = asyncio.create_task(self._run_message_loop())
        self.logger.info("[wechat_integration] auto-reply message loop started")
        return Ok(self._build_dashboard_state())

    @plugin_entry(
        id="stop_auto_reply",
        name=tr("entries.stop_auto_reply.name", default="停止消息监听"),
        description=tr(
            "entries.stop_auto_reply.description",
            default="停止接收微信消息，不再自动推送到 AI 对话。",
        ),
        input_schema={"type": "object", "properties": {}},
    )
    async def stop_auto_reply(self, **_):
        if not self._running and not self._message_task:
            return Ok({"status": "not_running"})

        self._shutdown_event.set()
        if self._message_task and not self._message_task.done():
            self._message_task.cancel()
            try:
                await self._message_task
            except asyncio.CancelledError:
                pass
            self._message_task = None
        self._running = False
        self.logger.info("[wechat_integration] auto-reply message loop stopped")
        return Ok(self._build_dashboard_state())

    @plugin_entry(id="abandon_delivery", name="放弃微信未发送生成",
        description="仅在用户明确要求时放弃模型结果未知的未发送回合，解除后续消息阻塞；不会重生成或发送原事件。",
        input_schema={"type": "object", "properties": {"delivery_id": {"type": "string"}},
            "required": ["delivery_id"], "additionalProperties": False})
    async def abandon_delivery(self, delivery_id: str, **_):
        if not hasattr(self, "_delivery_lock"):
            self._delivery_lock = asyncio.Lock()
        async with self._delivery_lock:
            journal = await self._journal()
            record = dict(await journal.records()).get(delivery_id)
            if not record or record["status"] != "model_unknown":
                return Err(SdkError("只能放弃尚未发送且模型结果未知的回合"))
            current = await asyncio.to_thread(self._binding_identity)
            if any(record["input"].get(field) != current.get(field) for field in ("accountId", "profileId")):
                return Err(SdkError("请在原账号和角色下放弃未发送回合"))
            await journal.update(delivery_id, status="abandoned", error="用户已放弃未发送生成")
            self._delivery_states[delivery_id] = "abandoned"
            return Ok({"status": "abandoned", "delivery_id": delivery_id})

    @plugin_entry(id="resolve_delivery", name="核对微信发送结果",
        description="核对原会话后，确认已发送或确认未发送；仅当前原账号及角色可操作。",
        input_schema={"type": "object", "properties": {"delivery_id": {"type": "string"},
            "was_sent": {"type": "boolean"}}, "required": ["delivery_id", "was_sent"], "additionalProperties": False})
    async def resolve_delivery(self, delivery_id: str, was_sent: bool, **_):
        if type(was_sent) is not bool:
            return Err(SdkError("发送核对需要明确的布尔结果"))
        if not hasattr(self, "_delivery_lock"):
            self._delivery_lock = asyncio.Lock()
        async with self._delivery_lock:
            journal = await self._journal()
            record = dict(await journal.records()).get(delivery_id)
            if not record or record["status"] != "unknown":
                return Err(SdkError("只能核对保存的未知发送结果"))
            current = await asyncio.to_thread(self._binding_identity)
            if any(record["input"].get(field) != current.get(field) for field in
                ("profileId", "accountId", "bindingRevision", "roleRevision", "credentialsHash")):
                return Err(SdkError("原账号或角色已变化，回执仅供查证"))
            updated = await journal.update(delivery_id, status="accepted" if was_sent else "ready", error="")
            if was_sent:
                await self._process_delivery(journal, delivery_id, updated)
            return Ok({"status": "accepted" if was_sent else "ready", "delivery_id": delivery_id})

    @plugin_entry(
        id="send_message",
        name=tr("entries.send_message.name", default="发送微信消息"),
        description=tr(
            "entries.send_message.description",
            default="向指定微信用户发送一条文本消息。需要先在消息监听中收到过该用户的消息。",
        ),
        input_schema={
            "type": "object",
            "properties": {
                "user_id": {"type": "string", "description": "目标微信用户 ID"},
                "text": {"type": "string", "description": "要发送的文本内容"},
            },
            "required": ["user_id", "text"],
            "additionalProperties": False,
        },
    )
    async def send_message(self, user_id: str, text: str, **_):
        if not self._is_logged_in():
            return Err(SdkError(
                self.i18n.t("errors.not_logged_in", default="未登录，请先扫码登录")
            ))
        self.logger.info(f"[wechat_integration] send_message called: user={user_id} text={text[:50]}")
        outcome = await self._send_text_message(str(user_id).strip(), str(text).strip())
        if outcome.status == "accepted":
            return Ok({"status": "accepted", "user_id": str(user_id).strip()})
        if outcome.status == "unknown":
            return Err(SdkError("发送结果待核对，禁止自动重发"))
        return Err(SdkError(
            self.i18n.t(
                "errors.send_failed",
                default="发送失败：未找到该用户的 context_token，请先通过消息监听接收一条该用户的消息。",
            )
        ))
