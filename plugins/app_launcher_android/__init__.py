"""独立手机适配入口；复用宿主 SDK、静态页面和原有运行任务接口。"""
import asyncio
from pathlib import Path
from uuid import uuid4

from app.android_app_launcher import LauncherStore, available_apps
from plugin.sdk.plugin import NekoPluginBase, neko_plugin, plugin_entry, lifecycle, Ok, Err, SdkError
from plugin.sdk.shared.core.base_runtime import resolve_plugin_data_dir


@neko_plugin
class AndroidAppLauncherPlugin(NekoPluginBase):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.launcher = LauncherStore(resolve_plugin_data_dir(self.ctx))

    @lifecycle(id="startup")
    async def startup(self, **kwargs):
        self.register_static_ui(str(Path(__file__).resolve().parent.parent / "app_launcher" / "static"))
        return Ok({"status": "ready", "platform": "android", "functional_verified": False})

    @plugin_entry(id="list_apps", name="列出手机应用", description="返回可见启动入口和已保存目标；同名应用使用包名和组件区分。")
    async def list_apps(self, **kwargs):
        try:
            return Ok({"available": await asyncio.to_thread(available_apps), "saved": self.launcher.saved(), "recent": self.launcher.recent()})
        except (RuntimeError, ValueError, OSError) as error:
            return Err(SdkError(str(error)))

    @plugin_entry(id="register_app", name="保存手机应用", description="从真实手机应用列表保存入口和别名，不接受电脑文件路径。",
                  input_schema={"type": "object", "properties": {"component_name": {"type": "string"}, "aliases": {"type": "array", "items": {"type": "string"}}, "name": {"type": "string"}, "description": {"type": "string"}}, "required": ["component_name"]})
    async def register_app(self, component_name: str, aliases=None, name: str = "", description: str = "", **kwargs):
        try:
            return Ok(await asyncio.to_thread(self.launcher.register, component_name, [] if aliases is None else aliases, name=name, description=description))
        except (RuntimeError, ValueError, OSError) as error:
            return Err(SdkError(str(error)))

    @plugin_entry(id="launch_app", name="请求打开手机应用", description="只打开已保存的手机目标。系统接受不代表目标已出现；需要用户操作时请先回到前台。同名目标必须指定app_id。",
                  input_schema={"type": "object", "properties": {"app_id": {"type": "string"}, "name": {"type": "string"}, "request_id": {"type": "string"}}},
                  llm_result_fields=["status", "message", "verified", "requestId"])
    async def launch_app(self, app_id: str = "", name: str = "", request_id: str = "", **kwargs):
        try:
            if not app_id:
                matches = [a for a in self.launcher.saved() if name and (a["label"].casefold() == name.casefold() or name.casefold() in [v.casefold() for v in a["aliases"]])]
                if len(matches) != 1:
                    raise ValueError("未找到唯一的手机应用，请列出已保存目标并使用app_id")
                app_id = matches[0]["id"]
            return Ok(await asyncio.to_thread(self.launcher.launch, app_id, request_id or str(uuid4())))
        except (RuntimeError, ValueError, OSError) as error:
            return Err(SdkError(str(error)))

    @plugin_entry(id="remove_app", name="移除手机应用快捷入口", description="仅移除启动器中的选择，不卸载手机应用。",
                  input_schema={"type": "object", "properties": {"app_id": {"type": "string"}}, "required": ["app_id"]})
    async def remove_app(self, app_id: str, **kwargs):
        await asyncio.to_thread(self.launcher.remove, app_id)
        return Ok({"removed": True})
