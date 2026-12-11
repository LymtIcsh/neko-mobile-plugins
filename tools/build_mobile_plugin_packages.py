"""从唯一正规源码直接写交付归档，不创建源码副本或 staging 工作树。"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT.parent / "neko"
sys.path.insert(0, str(CORE))

PLUGIN_IDS = (
    "app_launcher", "app_launcher_android", "wechat_integration", "douyin_android", "mcp_adapter",
    "web_search", "lifekit", "memo_reminder", "music_pusher", "netease_music", "jukebox_controller",
    "proactive_controller", "claude_companion", "game_agent_minecraft",
)
EXCLUDED = {".git", ".env", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache", "node_modules",
            "data", "logs", "dist", "build", "user-data.json", "plugin.meta.json"}
SOURCE_SUFFIXES = {".py", ".pyi", ".toml", ".json", ".js", ".ts", ".tsx", ".css", ".html", ".md", ".txt", ".svg", ".png", ".jpg", ".woff2", ".ttf"}


def source_files(source: Path):
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source)
        if any(part in EXCLUDED or part.startswith(".") for part in relative.parts):
            continue
        if path.is_symlink():
            raise ValueError(f"发布源码不接受符号链接：{relative}")
        if path.is_file() and (path.suffix.lower() in SOURCE_SUFFIXES or path.name in {"LICENSE", "NOTICE"}):
            yield relative.as_posix(), path


def build_package(source: Path, output: Path, *, license_bytes: bytes) -> dict:
    from plugin.neko_plugin_cli.core.inspect import inspect_package

    plugin = tomllib.loads((source / "plugin.toml").read_text(encoding="utf-8"))["plugin"]
    plugin_id = plugin["id"]
    if plugin_id != source.name or not plugin_id.replace("_", "").isalnum():
        raise ValueError("插件 ID 与正规目录不一致")
    entries = {f"plugins/{plugin_id}/{relative}": path.read_bytes() for relative, path in source_files(source)}
    entries[f"plugins/{plugin_id}/LICENSE.host-Apache-2.0.txt"] = license_bytes
    digest = hashlib.sha256()
    for name, content in sorted(entries.items()):
        digest.update(name.encode() + b"\0" + content + b"\0")
    manifest = '\n'.join(f'{key} = {json.dumps(value, ensure_ascii=False)}' for key, value in {
        "schema_version": "1.0", "package_type": "plugin", "id": plugin_id,
        "package_name": plugin.get("name", plugin_id), "version": plugin["version"],
    }.items()) + '\n'
    metadata = f'[payload]\nhash_algorithm = "sha256"\nhash = "{digest.hexdigest()}"\n[source]\nkind = "mobile-reviewed-source"\npaths = ["{plugin_id}"]\n'
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise FileExistsError(f"交付包已存在，拒绝覆盖：{output.name}")
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for name, content in {"manifest.toml": manifest.encode(), "metadata.toml": metadata.encode(),
                              **{"payload/" + name: value for name, value in entries.items()}}.items():
            item = zipfile.ZipInfo(name, date_time=(2026, 12, 11, 0, 0, 0))
            item.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(item, content)
    inspected = inspect_package(output)
    assert inspected.payload_hash_verified is True
    return {"id": plugin_id, "version": plugin["version"], "file": output.name,
            "bytes": output.stat().st_size, "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
            "payload_hash": inspected.payload_hash, "payload_hash_verified": True,
            "required_host": "N.E.K.O. Android >=0.8.3", "physical_device_verified": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if not output.is_relative_to(ROOT):
        raise ValueError("输出必须位于已授权 Android 工作区")
    license_bytes = (CORE / "LICENSE").read_bytes()
    results = [build_package(CORE / "plugin/plugins" / name, output / f"{name}.neko-plugin", license_bytes=license_bytes) for name in PLUGIN_IDS]
    (output / "plugins.json").write_text(json.dumps({"release": "0.8.3-candidate", "plugins": results}, ensure_ascii=False, indent=2) + '\n', encoding="utf-8")
    print(json.dumps({"validated_packages": len(results), "output": str(output)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
