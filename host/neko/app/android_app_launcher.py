"""手机启动器的持久目标与请求结果；桌面路径不进入此命名空间。"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import threading
import time
from uuid import uuid4


def _host():
    if not callable(getattr(sys, "getandroidapilevel", None)):
        raise RuntimeError("手机启动器仅在 N.E.K.O. Android 中可用")
    from java import jclass
    return jclass("com.nekopet.app.plugin.AndroidAppLauncherBridge")


def available_apps() -> list[dict]:
    return json.loads(str(_host().listLaunchableAppsJson()))


def launch_target(target: dict, request_id: str) -> dict:
    return json.loads(str(_host().launchJson(
        target["packageName"], target["componentName"], target["label"], request_id)))


class LauncherStore:
    def __init__(self, directory: Path):
        self.path = Path(directory) / "phone-apps.json"
        self.lock = threading.RLock()

    def _read(self):
        if not self.path.exists():
            return {"schema": 1, "apps": [], "requests": {}}
        state = json.loads(self.path.read_text(encoding="utf-8"))
        if state.get("schema") != 1 or not isinstance(state.get("apps"), list) or not isinstance(state.get("requests"), dict):
            raise ValueError("手机应用配置格式无效，请保留文件并检查记录")
        return state

    def _write(self, state):
        from utils.file_utils import atomic_write_json
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.path, state, ensure_ascii=False)

    def saved(self):
        with self.lock:
            return self._read()["apps"]

    def register(self, component_name: str, aliases: list[str], *, name: str = "", description: str = ""):
        if not isinstance(aliases, list) or len(aliases) > 20 or any(not isinstance(a, str) or not a.strip() or len(a) > 80 for a in aliases):
            raise ValueError("别名必须为最多20个非空短名称")
        if not isinstance(name, str) or len(name) > 80 or not isinstance(description, str) or len(description) > 500:
            raise ValueError("应用名称最多80字，描述最多500字")
        target = next((row for row in available_apps() if row["componentName"] == component_name), None)
        if target is None:
            raise ValueError("未找到可见的手机启动入口，请刷新应用列表")
        with self.lock:
            state = self._read()
            old = next((row for row in state["apps"] if row["componentName"] == component_name), None)
            row = {"id": old["id"] if old else str(uuid4()), "platform": "android",
                   "packageName": target["packageName"], "componentName": component_name,
                   "label": name.strip() or target["label"], "aliases": list(dict.fromkeys(a.strip() for a in aliases))}
            if description or (old and "description" in old):
                row["description"] = description
            state["apps"] = [a for a in state["apps"] if a["id"] != row["id"]] + [row]
            self._write(state)
            return row

    def remove(self, app_id: str):
        with self.lock:
            state = self._read()
            state["apps"] = [row for row in state["apps"] if row["id"] != app_id]
            self._write(state)

    def launch(self, app_id: str, request_id: str):
        if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 128:
            raise ValueError("打开请求缺少有效请求ID")
        with self.lock:
            state = self._read()
            previous = state["requests"].get(request_id)
            if previous:
                if previous["appId"] != app_id:
                    raise ValueError("同一请求ID不能用于另一个应用")
                return previous
            target = next((a for a in state["apps"] if a["id"] == app_id), None)
            if target is None:
                raise ValueError("请先选择并保存手机应用")
            result = {"requestId": request_id, "appId": app_id, "packageName": target["packageName"],
                      "componentName": target["componentName"], "status": "unknown", "verified": False,
                      "message": "打开请求结果待核对，不自动重复执行", "at": time.time()}
            # 先持久化未知状态；进程在系统调用期间退出也不能补发同一请求。
            state["requests"][request_id] = result
            self._write(state)
            current = next((a for a in available_apps() if a["componentName"] == target["componentName"] and a["packageName"] == target["packageName"]), None)
            if current is None:
                result.update(status="not_launchable", message="未找到可见的应用入口，可能已卸载或受到可见性限制")
            else:
                launched = launch_target(current, request_id)
                if launched.get("requestId") != request_id:
                    raise ValueError("系统返回的打开请求ID不一致，结果保持待核对")
                status = launched.get("status")
                if status not in {"accepted", "not_launchable", "permission_denied", "needs_user_action", "unknown"}:
                    raise ValueError("系统返回未知启动状态，结果保持待核对")
                result.update(status=status, message=launched.get("message", "打开请求结果待核对"))
            self._write(state)
            return dict(result)

    def recent(self):
        with self.lock:
            return sorted(self._read()["requests"].values(), key=lambda row: row["at"], reverse=True)[:10]
