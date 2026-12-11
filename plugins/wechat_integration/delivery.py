"""微信插件的持久回合状态；模型、平台发送和记忆提交分别恢复。"""

from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

from filelock import FileLock

from utils.file_utils import atomic_write_json, read_json


@dataclass(frozen=True)
class SendOutcome:
    status: str
    error: str = ""


class DeliveryJournal:
    def __init__(self, directory: Path):
        self.path = Path(directory) / "delivery.json"

    async def _change(self, operation):
        def change():
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with FileLock(str(self.path) + ".lock", timeout=10):
                state = read_json(self.path) if self.path.exists() else {"version": 1, "records": {}}
                if not isinstance(state, dict) or state.get("version") != 1 or not isinstance(state.get("records"), dict):
                    raise ValueError("微信回执记录损坏，暂停自动发送")
                result = operation(state["records"])
                atomic_write_json(self.path, state)
                return deepcopy(result)
        return await asyncio.to_thread(change)

    async def receive(self, message: dict, identity: dict):
        key = hashlib.sha256(json.dumps([identity["accountId"], identity["profileId"], message["message_id"]],
            ensure_ascii=False).encode()).hexdigest()
        frozen = {**identity, "eventId": str(message["message_id"]), "text": message["text"],
            "targetId": str(message["from_user_id"]), "contextToken": str(message.get("context_token") or "")}
        def received(records):
            old = records.get(key)
            if old:
                if any(old["input"].get(field) != frozen.get(field) for field in ("accountId", "profileId", "eventId", "text", "targetId")):
                    raise ValueError("同一微信事件内容或主体发生变化")
                # 新的上下文令牌不能改变已有草稿及原发送身份。
                return key, old
            record = {"input": frozen, "status": "received", "clientId": "neko-" + key, "draft": "", "error": ""}
            records[key] = record
            return key, record
        return await self._change(received)

    async def update(self, key: str, **fields):
        def changed(records):
            record = records[key]
            record.update(fields)
            return record
        return await self._change(changed)

    async def recover(self):
        def recovered(records):
            for record in records.values():
                if record["status"] == "sending":
                    record.update(status="unknown", error="发送期间退出，结果待核对")
                elif record["status"] == "generating":
                    record.update(status="model_unknown", error="模型请求期间退出，结果待核对")
            return list(records.items())
        return await self._change(recovered)

    async def records(self):
        return await self._change(lambda records: list(records.items()))
