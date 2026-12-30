#!/usr/bin/env python3
"""Local profile maintenance; never contacts or changes a server."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "core"))
from settings import NAME, load_settings, validate


def main():
    parser = argparse.ArgumentParser(description="本地配置管理；不显示凭据，不访问服务器")
    parser.add_argument("action", choices=("status", "validate", "render", "check"))
    parser.add_argument("--profile", required=True)
    parser.add_argument("--client", choices=("stash", "mihomo", "both"))
    args = parser.parse_args()
    if not NAME.fullmatch(args.profile):
        parser.error("profile 仅支持 1-64 位字母、数字、下划线和连字符")
    state = ROOT / "profiles" / args.profile
    if not (state / "deploy.conf").is_file():
        parser.error("profile 不存在；请先通过部署入口创建")
    settings = load_settings(state)
    if args.client:
        settings["CLIENT_TARGET"] = "stash" if args.client == "both" else args.client
    if args.action == "status":
        print(f"Profile: {args.profile}")
        print("客户端输出: " + ("已停用" if settings.get("CLIENT_CONFIG_ENABLE", "true") == "false" else "已启用"))
        print(f"配置位置: {state / 'deploy.conf'}")
        print(f"密码/凭据位置: {state / '.secrets.env'}（工具自动管理，不需要记忆）")
        print(f"连接设置位置: {state / 'connection.conf'}")
        print(f"客户端文件位置: {ROOT / 'clash-configs'}")
        print("备份完整 profile 及其中的 ssh/；不要只备份 YAML，也不要上传或粘贴凭据。")
        return
    validate(settings, deployment=args.action == "validate")
    if args.action == "validate":
        print("本地配置校验通过；未修改凭据或访问服务器")
        return
    command = [sys.executable, str(ROOT / "core" / "gen-clash.py")]
    if args.action == "check":
        command.append("--check")
    if args.client:
        command += ["--client", args.client]
    env = os.environ | {"NETWORK_NODE_ROOT": str(ROOT), "NETWORK_NODE_STATE_DIR": str(state),
                        "NETWORK_NODE_PROFILE": args.profile}
    if args.action in ('render', 'check'):
        from profile_lock import profile_lock
        with profile_lock(state):
            return subprocess.call(command, env=env)
    return subprocess.call(command, env=env)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError) as exc:
        sys.exit(f"ERROR: {exc}")
