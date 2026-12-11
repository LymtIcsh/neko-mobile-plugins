from __future__ import annotations

import json
import secrets
import base64
import tomllib
from pathlib import Path
from typing import Any, cast

import httpx


class WechatResponseError(RuntimeError):
    """保留拒绝证据；网络中断和畸形成功响应不授予重发许可。"""

    def __init__(self, message: str, *, definitely_rejected: bool = False):
        super().__init__(message)
        self.definitely_rejected = definitely_rejected


class WechatClient:
    """WeChat OpenClaw API client."""

    def __init__(
        self,
        *,
        base_url: str = "https://ilinkai.weixin.qq.com",
        cdn_base_url: str = "https://novac2c.cdn.weixin.qq.com/c2c",
        api_timeout_ms: int = 15000,
        token: str | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.cdn_base_url = cdn_base_url.rstrip("/")
        self.api_timeout_ms = api_timeout_ms
        self.token = token
        self._http_client: httpx.AsyncClient | None = None
        # 请求头与 base_info 共用插件清单版本，避免硬编码值与已安装版本漂移。
        manifest = tomllib.loads(Path(__file__).with_name("plugin.toml").read_text(encoding="utf-8"))
        self._channel_version = manifest["plugin"]["version"]
        major, minor, patch = (int(part) for part in self._channel_version.split("."))
        self._client_version = str((major << 16) | (minor << 8) | patch)

    async def ensure_http_client(self) -> None:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(
                timeout=self.api_timeout_ms / 1000,
                follow_redirects=True,
            )

    async def close(self) -> None:
        if self._http_client is not None and not self._http_client.is_closed:
            await self._http_client.aclose()
            self._http_client = None

    def _build_base_headers(
        self, token_required: bool = False, *, application_only: bool = False,
    ) -> dict[str, str]:
        headers = {
            "iLink-App-Id": "bot",
            "iLink-App-ClientVersion": self._client_version,
        }
        # 二维码状态 GET 只声明应用身份，不附加 Bot 鉴权类请求头。
        if application_only:
            return headers
        headers.update({
            "Content-Type": "application/json",
            "AuthorizationType": "ilink_bot_token",
            "X-WECHAT-UIN": base64.b64encode(
                str(secrets.randbits(32)).encode("utf-8")
            ).decode("utf-8"),
        })
        if token_required and self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _resolve_url(self, endpoint: str) -> str:
        return f"{self.base_url}/{endpoint.lstrip('/')}"

    async def request_json(
        self,
        method: str,
        endpoint: str,
        *,
        params: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
        token_required: bool = False,
        timeout_ms: int | None = None,
        headers: dict[str, str] | None = None,
        application_only: bool = False,
    ) -> dict[str, Any]:
        await self.ensure_http_client()
        assert self._http_client is not None
        req_timeout = (timeout_ms if timeout_ms is not None else self.api_timeout_ms) / 1000
        merged_headers = self._build_base_headers(
            token_required=token_required, application_only=application_only,
        )
        if headers:
            merged_headers.update(headers)
        if token_required:
            # 使用副本补齐官方观测字段，不改动调用方保存的消息载荷。
            payload = dict(payload or {})
            payload["base_info"] = {
                "channel_version": self._channel_version,
                "bot_agent": f"N.E.K.O/{self._channel_version}",
            }

        resp = await self._http_client.request(
            method,
            self._resolve_url(endpoint),
            params=params,
            json=payload,
            headers=merged_headers,
            timeout=req_timeout,
        )
        text = resp.text
        if resp.status_code >= 400:
            raise WechatResponseError(f"{method} {endpoint} HTTP {resp.status_code}",
                definitely_rejected=400 <= resp.status_code < 500 and resp.status_code != 408)
        if not text:
            return {}
        data = json.loads(text)
        if not isinstance(data, dict):
            raise RuntimeError(f"{method} {endpoint} failed: expected JSON object")
        return cast(dict[str, Any], data)

    async def get_qrcode(self, bot_type: str = "3") -> dict[str, Any]:
        """按官方 POST 契约获取登录二维码，不携带 Bot 鉴权令牌。"""
        return await self.request_json(
            "POST",
            "ilink/bot/get_bot_qrcode",
            params={"bot_type": bot_type},
            payload={"local_token_list": []},
            token_required=False,
            timeout_ms=15000,
        )

    async def poll_qrcode_status(self, qrcode: str) -> dict[str, Any]:
        """用应用请求头轮询二维码扫描状态。"""
        return await self.request_json(
            "GET",
            "ilink/bot/get_qrcode_status",
            params={"qrcode": qrcode},
            token_required=False,
            timeout_ms=35000,
            application_only=True,
        )

    async def get_updates(self, sync_buf: str = "") -> dict[str, Any]:
        """Long-poll for new messages."""
        return await self.request_json(
            "POST",
            "ilink/bot/getupdates",
            payload={
                "get_updates_buf": sync_buf,
            },
            token_required=True,
            timeout_ms=35000,
        )

    async def send_message_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        """发送消息并区分 HTTP 接受与官方 ret 业务结果。"""
        data = await self.request_json(
            "POST",
            "ilink/bot/sendmessage",
            payload=payload,
            token_required=True,
        )
        for key in ("ret", "errcode"):
            if key in data and type(data[key]) is not int:
                raise WechatResponseError(f"微信发送回执 {key} 类型无效，结果待核对")
        ret, errcode = data.get("ret"), data.get("errcode", 0)
        if (ret is not None and ret != 0) or errcode != 0:
            raise WechatResponseError(f"微信拒绝发送 ret={ret} errcode={errcode}", definitely_rejected=True)
        if ret is None:
            raise WechatResponseError("微信缺少明确发送回执，结果待核对")
        return data
