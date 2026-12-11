"""Android宿主依赖选择；原插件文件保持不变，未知二进制在导入前拒绝。"""

from __future__ import annotations

import json
import hashlib
import platform
import sys
import tomllib
import zipfile
from dataclasses import dataclass
from pathlib import Path

from plugin._types.exceptions import PluginError
from plugin._types.version import SDK_VERSION
from plugin.core.packaged_metadata import compute_source_sha256, source_stat_summary
from plugin.core.python_dependencies import find_missing_python_requirements


class AndroidDependencyError(PluginError):
    """保持可读诊断，不把导入失败转换成插件已启动。"""


@dataclass(frozen=True)
class AndroidDependencySelection:
    paths: tuple[Path, ...]
    profile_id: str | None = None
    host_requirements: tuple[str, ...] = ()


def _load_profiles() -> list[dict]:
    data = json.loads(Path(__file__).with_name("android_dependency_profiles.json").read_text(encoding="utf-8"))
    return data["profiles"]


def _runtime_abi() -> str:
    return {"aarch64": "arm64-v8a", "arm64": "arm64-v8a", "x86_64": "x86_64"}.get(platform.machine().lower(), "unknown")


def _host_missing(requirements: tuple[str, ...]) -> list[str]:
    # 不允许其他插件偶然插入的vendor冒充APK内依赖。
    paths = [p for p in sys.path if "vendor" not in Path(p).parts]
    return find_missing_python_requirements(requirements, search_paths=paths)


def inspect_android_archive(package_path: Path) -> dict[str, object] | None:
    """安装前只读原包，不解包和导入；依赖匹配不等于功能验收。"""
    if not callable(getattr(sys, "getandroidapilevel", None)):
        return None
    with package_path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    result = {"status": "unverified", "message": "尚未完成 Android 功能验证；安装后请逐项检查配置与实际运行。",
              "package_sha256": digest, "functional_verified": False}
    for profile in _load_profiles():
        if profile["package_sha256"] != digest:
            continue
        valid_host = (profile["python"] == f"{sys.version_info.major}.{sys.version_info.minor}"
                      and profile["sdk"] == SDK_VERSION and _runtime_abi() in profile["abis"])
        missing = _host_missing(tuple(profile["host_requirements"]))
        if not valid_host or missing:
            return {**result, "status": "blocked", "message": "当前 Android 宿主不满足此版本的依赖要求。"}
        return {**result, "status": "host_profile", "profile_id": profile["id"],
                "message": "此原包有 Android 依赖配置；账号登录、实际收发与后台运行仍需验证。"}
    with zipfile.ZipFile(package_path) as archive:
        for member in archive.infolist():
            if member.is_dir():
                continue
            with archive.open(member) as stream:
                magic = stream.read(4)
            native = Path(member.filename).suffix.lower() in {".so", ".pyd", ".dll", ".exe", ".dylib"} or magic == b"\x7fELF" or magic[:2] == b"MZ"
            if member.filename.endswith(".dist-info/WHEEL"):
                if member.file_size > 16384:
                    native = True
                else:
                    tags = [line[5:].strip() for line in archive.read(member).decode("utf-8").splitlines() if line.startswith("Tag: ")]
                    native = native or not tags or any(not tag.endswith("-none-any") for tag in tags)
            if native:
                return {**result, "status": "blocked", "message": "此包包含尚未适配的原生依赖或外部程序，当前手机不能直接安装使用。"}
    return result


def resolve_android_dependencies(config_path: Path) -> AndroidDependencySelection | None:
    if not callable(getattr(sys, "getandroidapilevel", None)):
        return None
    root = config_path.parent
    if config_path.is_file():
        with config_path.open("rb") as stream:
            plugin_id = tomllib.load(stream).get("plugin", {}).get("id")
        if plugin_id in {"qq_android", "wechat_android"}:
            raise AndroidDependencyError("旧微信/QQ手机通道已退役，请启用实际集成插件；旧配置和历史不会删除")
        if plugin_id == "app_launcher":
            raise AndroidDependencyError("Android 请使用“应用启动器 · 手机”（app_launcher_android），桌面路径配置保持不变")
    vendor = root / "vendor"
    if not vendor.is_dir():
        return AndroidDependencySelection(())
    summary = source_stat_summary(vendor)
    if summary.untrustworthy:
        raise AndroidDependencyError("Android 插件依赖包含链接或不可读取文件，无法核对兼容性")
    native = [name for name in summary.names if Path(name).suffix.lower() in {".so", ".pyd", ".dll", ".dylib", ".exe"}]
    for name in summary.names:
        with (vendor / name).open("rb") as stream:
            magic = stream.read(4)
        if magic == b"\x7fELF" or magic[:2] == b"MZ" or magic in {b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe"}:
            native.append(name)
        if name.endswith(".dist-info/WHEEL"):
            tags = [line[5:].strip() for line in (vendor / name).read_text(encoding="utf-8").splitlines() if line.startswith("Tag: ")]
            if not tags or any(not tag.endswith("-none-any") for tag in tags):
                native.append(name)
    if not native:
        return AndroidDependencySelection((vendor,))
    with config_path.open("rb") as stream:
        plugin = tomllib.load(stream).get("plugin", {})
    candidates = [p for p in _load_profiles() if p["plugin_id"] == plugin.get("id") and p["version"] == plugin.get("version")]
    if candidates:
        tree = source_stat_summary(root)
        fingerprint = compute_source_sha256(root) if not tree.untrustworthy else ""
        for profile in candidates:
            if fingerprint != profile["source_sha256"]:
                continue
            if (profile["python"] != f"{sys.version_info.major}.{sys.version_info.minor}"
                    or profile["sdk"] != SDK_VERSION or _runtime_abi() not in profile["abis"]):
                raise AndroidDependencyError("Android 插件依赖配置与当前宿主版本或架构不匹配")
            requirements = tuple(profile["host_requirements"])
            missing = _host_missing(requirements)
            if missing:
                raise AndroidDependencyError("Android 宿主缺少匹配依赖：" + ", ".join(missing))
            return AndroidDependencySelection((), profile["id"], requirements)
    raise AndroidDependencyError("Android 尚无匹配此原包的原生依赖配置；请使用已验证版本，或在支持的环境运行")
