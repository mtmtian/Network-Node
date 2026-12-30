#!/usr/bin/env python3
import pathlib
import unittest


PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent


class ProviderScriptTest(unittest.TestCase):
    def test_xray_direct_outbounds_prefer_ipv4(self):
        setup = (PROJECT_ROOT / "core" / "setup-server.sh").read_text()
        self.assertIn(
            "XRAY_OUTBOUNDS='{\"protocol\":\"freedom\",\"settings\":{\"domainStrategy\":\"UseIPv4\"}}'",
            setup,
        )
        self.assertNotIn('"domainStrategy": "UseIPv6v4"', setup)

    def test_server_setup_uses_isolated_installer_directory(self):
        setup = (PROJECT_ROOT / "core" / "setup-server.sh").read_text()
        self.assertIn('INSTALL_TMP="$(mktemp -d)"', setup)
        self.assertNotIn('download_file /tmp/', setup)
        self.assertIn('flock -n 9', setup)


if __name__ == "__main__":
    unittest.main()
