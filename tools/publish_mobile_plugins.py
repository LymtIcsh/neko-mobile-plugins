"""向明确授权的 GitHub 仓库发布审阅过的插件源码；默认只生成发布清单。"""
from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT.parent / "neko"
REPO = "LymtIcsh/neko-mobile-plugins"
spec = importlib.util.spec_from_file_location("mobile_packages", ROOT / "tools/build_mobile_plugin_packages.py")
packages = importlib.util.module_from_spec(spec)
spec.loader.exec_module(packages)
HOST_CORE = (
    "static/app/android-pet.js", "plugin/server/static/mobile-shell.js", "plugin/server/static/neko-mobile.css",
    "plugin/server/infrastructure/builtin_removals.py", "plugin/server/application/plugins/lifecycle_service.py",
    "plugin/server/application/plugins/query_service.py", "plugin/server/application/plugins/registry_service.py",
    "plugin/server/application/plugins/router_query_service.py", "plugin/server/application/plugins/dispatch_service.py",
    "plugin/runs/trigger_service.py", "plugin/server/routes/plugin_ui.py", "plugin/server/routes/plugins.py",
    "app/agent_server/api_runtime.py", "app/agent_server/api_routes.py", "app/android_app_launcher.py",
    "plugin/core/android_dependencies.py", "plugin/core/android_dependency_profiles.json",
)
HOST_ANDROID = (
    "app/build.gradle.kts", "app/src/main/AndroidManifest.xml", "app/src/main/java/com/nekopet/app/AppSettings.kt",
    "app/src/main/java/com/nekopet/app/NekoApplication.kt", "app/src/main/java/com/nekopet/app/plugin/PluginBootReceiver.kt",
    "app/src/main/java/com/nekopet/app/plugin/PluginRuntimeService.kt", "app/src/main/java/com/nekopet/app/plugin/PluginStartupPolicy.kt",
    "app/src/main/java/com/nekopet/app/web/AndroidPetBridge.kt", "app/src/main/java/com/nekopet/app/web/SocialConnectionsActivity.kt",
    "app/src/main/java/com/nekopet/app/ui/PrismTheme.kt", "app/src/main/java/com/nekopet/app/ui/ConnectionScreen.kt",
)
FRONTEND = (
    "src/api/plugins.ts", "src/types/api.ts", "src/composables/useMobileViewport.ts",
    "src/composables/usePluginListContextActions.ts", "src/views/PluginList.vue", "src/assets/styles/common.css",
    "src/components/layout/AppLayout.vue", "src/components/plugin/PluginContextMenu.vue",
    "src/components/plugin/PluginMobileRow.vue", "src/components/plugin/hosted/ui-kit/styles.css",
    "src/i18n/locales/zh-CN.ts", "src/i18n/locales/en-US.ts",
)


def sources() -> dict[str, bytes]:
    files = {"LICENSE": (CORE / "LICENSE").read_bytes(), "NOTICE": (CORE / "NOTICE").read_bytes(),
             "README.md": (ROOT / "docs/mobile-0.8.3-validation.md").read_bytes()}
    for name in packages.PLUGIN_IDS:
        for relative, path in packages.source_files(CORE / "plugin/plugins" / name):
            files[f"plugins/{name}/{relative}"] = path.read_bytes()
    for name in HOST_CORE:
        files["host/neko/" + name] = (CORE / name).read_bytes()
    for name in HOST_ANDROID:
        files["host/android/" + name] = (ROOT / name).read_bytes()
    for name in FRONTEND:
        files["host/neko/frontend/plugin-manager/" + name] = (CORE / "frontend/plugin-manager" / name).read_bytes()
    for name in ("build_mobile_plugin_packages.py", "publish_mobile_plugins.py"):
        files["tools/" + name] = (ROOT / "tools" / name).read_bytes()
    secret = re.compile(rb"(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{30,}|sk-[A-Za-z0-9]{30,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----)")
    for name, data in files.items():
        if secret.search(data):
            raise ValueError("疑似凭据禁止发布：" + name)
    return files


def credential() -> str:
    result = subprocess.run(["git", "credential", "fill"], input="protocol=https\nhost=github.com\n\n", text=True, capture_output=True, check=True)
    values = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    return values["password"]


def request(token: str, path: str, payload=None, *, method=None):
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request("https://api.github.com/repos/" + REPO + path, data=data,
        headers={"Authorization": "Bearer " + token, "User-Agent": "Neko-Mobile-Release", "Accept": "application/vnd.github+json", "Content-Type": "application/json"},
        method=method or ("GET" if data is None else "POST"))
    with urllib.request.urlopen(req, timeout=60) as response:
        return json.load(response)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    files = sources()
    manifest = {name: hashlib.sha256(data).hexdigest() for name, data in sorted(files.items())}
    evidence = ROOT / ".codex/neko-mobile-plugin-20261211/github-source-manifest.json"
    evidence.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding="utf-8")
    print(json.dumps({"repository": REPO, "files": len(files), "bytes": sum(map(len, files.values())), "publish": args.publish}))
    if not args.publish:
        return
    token = credential()
    repo = request(token, "")
    if not repo["permissions"]["push"]:
        raise PermissionError("目标仓库无推送权限")
    try:
        ref = request(token, "/git/ref/heads/main")
        parent = ref["object"]["sha"]
    except urllib.error.HTTPError as error:
        if error.code not in (404, 409):
            raise
        # Git Database API 拒绝空仓库的首棵树，先用 Contents API 创建 main。
        initialized = request(token, "/contents/README.md", {
            "message": "Initialize mobile plugin candidate repository",
            "content": base64.b64encode(files["README.md"]).decode(), "branch": "main",
        }, method="PUT")
        parent = initialized["commit"]["sha"]
    base_tree = request(token, "/git/commits/" + parent)["tree"]["sha"]
    tree = []
    for name, data in sorted(files.items()):
        item = {"path": name, "mode": "100644", "type": "blob"}
        try:
            item["content"] = data.decode("utf-8")
        except UnicodeDecodeError:
            item["sha"] = request(token, "/git/blobs", {"content": base64.b64encode(data).decode(), "encoding": "base64"})["sha"]
        tree.append(item)
    payload = {"tree": tree}
    if base_tree:
        payload["base_tree"] = base_tree
    tree_sha = request(token, "/git/trees", payload)["sha"]
    commit = request(token, "/git/commits", {"message": "Publish mobile plugin candidate sources and validation boundaries", "tree": tree_sha, "parents": [parent] if parent else []})
    if parent:
        request(token, "/git/refs/heads/main", {"sha": commit["sha"], "force": False}, method="PATCH")
    else:
        request(token, "/git/refs", {"ref": "refs/heads/main", "sha": commit["sha"]})
    request(token, "", {"default_branch": "main"}, method="PATCH")
    result = {"repository": REPO, "commit": commit["sha"], "files": len(files), "tree": tree_sha}
    evidence.with_name("github-source-published.json").write_text(json.dumps(result, indent=2) + '\n', encoding="utf-8")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
