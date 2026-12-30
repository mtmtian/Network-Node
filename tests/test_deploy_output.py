#!/usr/bin/env python3
import pathlib
import os
import shlex
import shutil
import subprocess
import tempfile
import textwrap
import unittest


PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent


class DeployOutputTest(unittest.TestCase):
    def test_vps_help_documents_one_command_migration(self):
        result = subprocess.run(
            ["bash", str(PROJECT_ROOT / "deploy-vps.sh"), "--help"],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--copy-config-from", result.stdout)
        self.assertIn("--check-only", result.stdout)
        self.assertIn("--install-key", result.stdout)
        self.assertIn("--ssh-interface", result.stdout)

    def test_vps_entrypoint_requires_explicit_profile(self):
        result = subprocess.run(
            ["bash", str(PROJECT_ROOT / "deploy-vps.sh")],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("VPS_PROFILE", result.stderr)

    def test_vps_check_only_uses_flags_without_creating_profile_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            fake_bin = root / "bin"
            fake_bin.mkdir()
            fake_ssh = fake_bin / "ssh"
            fake_ssh.write_text(
                "#!/bin/sh\n"
                "case \"$*\" in *mt@*) exit 1 ;; esac\n"
                "printf 'Debian GNU/Linux 12|x86_64'\n"
            )
            fake_ssh.chmod(0o755)
            private_key = root / "id_ed25519"
            private_key.write_text("test-only-placeholder\n")
            state = root / "state"
            env = os.environ.copy()
            env["PATH"] = f"{fake_bin}:{env['PATH']}"
            env["NETWORK_NODE_STATE_DIR"] = str(state)
            result = subprocess.run(
                [
                    "bash",
                    str(PROJECT_ROOT / "deploy-vps.sh"),
                    "--profile",
                    "cstone-next",
                    "--host",
                    "198.51.100.10",
                    "--ssh-key",
                    str(private_key),
                    "--check-only",
                ],
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertIn("readiness 检查通过", result.stdout)
            self.assertFalse(state.exists())

    def test_vps_check_only_preserves_remote_readiness_diagnostic(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            fake_bin = root / "bin"
            fake_bin.mkdir()
            fake_ssh = fake_bin / "ssh"
            fake_ssh.write_text(
                "#!/bin/sh\n"
                "case \"$*\" in *mt@*) exit 1 ;; esac\n"
                "printf '只支持 Debian/Ubuntu，当前为 alpine\\n' >&2\n"
                "exit 42\n"
            )
            fake_ssh.chmod(0o755)
            private_key = root / "id_ed25519"
            private_key.write_text("test-only-placeholder\n")
            env = os.environ.copy()
            env["PATH"] = f"{fake_bin}:{env['PATH']}"
            result = subprocess.run(
                [
                    "bash",
                    str(PROJECT_ROOT / "deploy-vps.sh"),
                    "--profile",
                    "cstone-next",
                    "--host",
                    "198.51.100.10",
                    "--ssh-key",
                    str(private_key),
                    "--check-only",
                ],
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("当前为 alpine", result.stderr)

    def test_vps_check_only_binds_ssh_to_requested_interface(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            fake_bin = root / "bin"
            fake_bin.mkdir()
            fake_ssh = fake_bin / "ssh"
            fake_ssh.write_text(
                "#!/bin/sh\n"
                "printf '%s\\n' \"$*\" >> \"$SSH_ARGS_LOG\"\n"
                "case \"$*\" in *mt@*) exit 1 ;; esac\n"
                "printf 'Debian GNU/Linux 12|x86_64'\n"
            )
            fake_ssh.chmod(0o755)
            private_key = root / "id_ed25519"
            private_key.write_text("test-only-placeholder\n")
            ssh_args_log = root / "ssh-args.log"
            env = os.environ.copy()
            env["PATH"] = f"{fake_bin}:{env['PATH']}"
            env["SSH_ARGS_LOG"] = str(ssh_args_log)
            result = subprocess.run(
                [
                    "bash",
                    str(PROJECT_ROOT / "deploy-vps.sh"),
                    "--profile",
                    "cstone-next",
                    "--host",
                    "198.51.100.10",
                    "--ssh-key",
                    str(private_key),
                    "--ssh-interface",
                    "en0",
                    "--check-only",
                ],
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            calls = ssh_args_log.read_text().splitlines()
            self.assertGreaterEqual(len(calls), 2)
            self.assertTrue(all("BindInterface=en0" in call for call in calls))

    def test_check_only_rejects_interactive_key_install(self):
        result = subprocess.run(
            [
                "bash",
                str(PROJECT_ROOT / "deploy-vps.sh"),
                "--profile",
                "cstone-next",
                "--host",
                "198.51.100.10",
                "--check-only",
                "--install-key",
            ],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("不能同时使用", result.stderr)

    def test_reality_client_password_is_redacted_from_logs(self):
        command = (
            f'PROFILE_NAME=test; . "{PROJECT_ROOT / "core" / "common.sh"}"; '
            f'. "{PROJECT_ROOT / "core" / "deploy.sh"}"; '
            "printf 'before\\nREALITY_PUBLIC_KEY=client-secret\\nafter\\n' | redact_server_output"
        )
        result = subprocess.run(
            ["bash", "-c", command],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout,
            "before\nREALITY_PUBLIC_KEY=[redacted]\nafter\n",
        )
        self.assertNotIn("client-secret", result.stdout)

    def test_vps_profile_is_passed_to_secret_generation_subprocess(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            shutil.copytree(PROJECT_ROOT / "core", root / "core")
            shutil.copytree(PROJECT_ROOT / "config", root / "config")
            command = textwrap.dedent(
                f"""
                set -euo pipefail
                PROJECT_DIR='{root}'
                PROFILE_NAME=frantech
                NETWORK_NODE_STATE_DIR='{root / 'state'}'
                . \"$PROJECT_DIR/core/common.sh\"
                . \"$PROJECT_DIR/core/deploy.sh\"
                PROVIDER_TITLE='Test VPS'
                PROVIDER_DESCRIPTION='provider=test'
                provider_init() {{ :; }}
                provider_preflight() {{ :; }}
                provider_configure() {{
                    mkdir -p \"$STATE_DIR\"
                    cp \"$PROJECT_DIR/config/deploy.conf.example\" \"$CONF_FILE\"
                    printf 'CLIENT_FILE_PREFIX=frantech-client\\n' >> \"$CONF_FILE\"
                }}
                provider_provision() {{ setkv STATIC_IP 203.0.113.10; }}
                provider_install() {{ printf 'REALITY_PUBLIC_KEY=test-public-key\\n'; }}
                provider_print_summary() {{ :; }}
                output=\"$(run_deploy)\"
                printf '%s\\n' \"$output\"
                test -f \"$STATE_DIR/.secrets.env\"
                test ! -e \"$PROJECT_DIR/profiles/gcloud/.secrets.env\"
                test -f \"$PROJECT_DIR/clash-configs/stash/frantech-client.yaml\"
                test -f \"$PROJECT_DIR/clash-configs/mihomo/frantech-client.yaml\"
                grep -F 'Stash 配置: {root}/clash-configs/stash/frantech-client.yaml' <<<\"$output\" >/dev/null
                """
            )
            result = subprocess.run(
                ["bash", "-c", command],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def test_vps_provider_copies_non_secret_config_with_isolated_client_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            source_state = root / "profiles" / "cstone"
            source_state.mkdir(parents=True)
            (source_state / "deploy.conf").write_text(
                "DEVICES=mac\nREALITY_PORT=443\n"
                "CLIENT_FILE_PREFIX=cstonecloud\n"
                "CDN_ENABLE=false\nCDN_HOSTNAME=old.example.com\nWARP_ENABLE=false\nGCP_ACCOUNT=test@example.com\n"
            )
            (source_state / ".secrets.env").write_text("DO_NOT_COPY=secret\n")
            command = textwrap.dedent(
                f"""
                set -euo pipefail
                PROJECT_DIR={shlex.quote(str(root))}
                PROFILE_NAME=cstone-next
                VPS_CONFIG_FROM_PROFILE=cstone
                VPS_HOST=203.0.113.10
                mkdir -p "$PROJECT_DIR/core" "$PROJECT_DIR/providers" "$PROJECT_DIR/config"
                cp {shlex.quote(str(PROJECT_ROOT / 'core' / 'common.sh'))} "$PROJECT_DIR/core/common.sh"
                cp {shlex.quote(str(PROJECT_ROOT / 'core' / 'settings.py'))} "$PROJECT_DIR/core/settings.py"
                cp {shlex.quote(str(PROJECT_ROOT / 'providers' / 'vps.sh'))} "$PROJECT_DIR/providers/vps.sh"
                cp {shlex.quote(str(PROJECT_ROOT / 'config' / 'deploy.conf.example'))} "$PROJECT_DIR/config/deploy.conf.example"
                . "$PROJECT_DIR/core/common.sh"
                . "$PROJECT_DIR/providers/vps.sh"
                VPS_SSH_PORT=22 VPS_SSH_KEY=/test/key VPS_ADMIN_USER=mt VPS_BOOTSTRAP_USER=root VPS_SSH_INTERFACE=
                provider_configure >/dev/null
                ! grep -E '^(CDN|WARP|GCP)_' "$CONF_FILE" || exit 1
                grep -Fx 'DEVICES=mac' "$CONF_FILE" >/dev/null
                grep -Fx 'REALITY_PORT=443' "$CONF_FILE" >/dev/null
                grep -Fx 'CLIENT_FILE_PREFIX=cstone-next' "$CONF_FILE" >/dev/null
                grep -Fx 'CLIENT_FILE_PREFIX=cstonecloud' "$PROJECT_DIR/profiles/cstone/deploy.conf" >/dev/null
                test ! -e "$STATE_DIR/.secrets.env"
                """
            )
            result = subprocess.run(
                ["bash", "-c", command],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def test_readiness_runs_before_profile_state_is_created(self):
        deploy = (PROJECT_ROOT / "core" / "deploy.sh").read_text()
        self.assertLess(
            deploy.index("    provider_readiness\n"),
            deploy.index("  provider_configure\n"),
        )

    def test_server_install_fails_when_a_required_service_is_inactive(self):
        setup = (PROJECT_ROOT / "core" / "setup-server.sh").read_text()
        self.assertIn('systemctl is-active --quiet "$service"', setup)
        self.assertIn('echo "服务启动失败：$service"', setup)

    def test_server_env_quotes_special_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            state = root / "state"
            state.mkdir()
            command = textwrap.dedent(
                f"""
                set -euo pipefail
                PROJECT_DIR={shlex.quote(str(PROJECT_ROOT))}
                PROFILE_NAME=test
                NETWORK_NODE_STATE_DIR={shlex.quote(str(state))}
                . "$PROJECT_DIR/core/common.sh"
                . "$PROJECT_DIR/core/deploy.sh"
                DEVICES=mac
                setkv ANYTLS_PASS "a'b\\$c"
                target={shlex.quote(str(root / 'server-env.sh'))}
                build_server_env "$target"
                expected="a'b\\$c"
                . "$target"
                test "$ANYTLS_PASS" = "$expected"
                """
            )
            shutil.copy(PROJECT_ROOT / "core" / "common.sh", root / "common.sh")
            shutil.copy(PROJECT_ROOT / "core" / "deploy.sh", root / "deploy.sh")
            result = subprocess.run(
                ["bash", "-c", command],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def test_removed_features_stop_deployment_before_ssh_or_profile_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            for name in ("core", "providers", "config"):
                shutil.copytree(PROJECT_ROOT / name, root / name)
            shutil.copy(PROJECT_ROOT / "deploy-vps.sh", root)
            fake_bin = root / "bin"
            fake_bin.mkdir()
            for name in ("ssh", "scp", "ssh-copy-id"):
                (fake_bin / name).write_text("#!/bin/sh\ntouch \"$REMOTE_TOUCHED\"\nexit 1\n")
                (fake_bin / name).chmod(0o755)
            key = root / "key"
            key.touch()
            (root / "key.pub").touch()
            touched = root / "remote-touched"
            env = os.environ | {"PATH": f"{fake_bin}:{os.environ['PATH']}", "REMOTE_TOUCHED": str(touched)}
            env.pop("NETWORK_NODE_STATE_DIR", None)
            source = root / "profiles" / "old"
            source.mkdir(parents=True)

            def deploy(profile, *args):
                return subprocess.run(
                    ["bash", str(root / "deploy-vps.sh"), "--profile", profile, "--host", "203.0.113.10",
                     "--ssh-key", str(key), "--install-key", *args],
                    env=env, text=True, capture_output=True, check=False)

            for setting in ("CDN_ENABLE=true", "CDN_ONLY=true", "WARP_ENABLE=true"):
                (source / "deploy.conf").write_text(f"DEVICES=mac\n{setting}\n")
                for profile, args in (("old", ()), ("new", ("--copy-config-from", "old"))):
                    with self.subTest(setting=setting, profile=profile):
                        result = deploy(profile, *args)
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn("已移除", result.stderr)
                        self.assertFalse(touched.exists())
                        self.assertEqual([p.name for p in source.iterdir()], ["deploy.conf"])
                        self.assertFalse((root / "profiles/new").exists())
            # The same harness does reach the remote step once the retired switch is off.
            (source / "deploy.conf").write_text("DEVICES=mac\nCDN_ENABLE=false\n")
            self.assertNotEqual(deploy("old").returncode, 0)
            self.assertTrue(touched.exists())


if __name__ == "__main__":
    unittest.main()
