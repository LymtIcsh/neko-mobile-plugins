"""手机抖音管理入口；账号、许可、队列及回执继续归Android传输宿主管理。"""

import sys
from plugin.sdk.plugin import NekoPluginBase, neko_plugin, plugin_entry, lifecycle, Ok


def host_state():
    return {"available": callable(getattr(sys, "getandroidapilevel", None)),
            "action": "neko-android://platform/douyin", "connection_verified": False,
            "transport_owner": "android_host"}


@neko_plugin
class DouyinAndroidPlugin(NekoPluginBase):
    @lifecycle(id="startup")
    async def startup(self, **kwargs):
        self.register_static_ui("static")
        return Ok(host_state())

    @plugin_entry(id="get_host_state", name="手机抖音入口状态", description="只读检查手机入口；不代表账号连接或消息送达。")
    async def get_host_state(self, **kwargs):
        return Ok(host_state())
