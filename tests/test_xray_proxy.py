import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import start_xray_proxy as xray


class TestXrayProxy(unittest.TestCase):
    def test_normalize_proxy_url(self) -> None:
        self.assertEqual(xray.normalize_proxy_url("socks://127.0.0.1:1080"), "socks5://127.0.0.1:1080")
        self.assertEqual(xray.normalize_proxy_url("SOCKS://user:pass@host:1080"), "socks5://user:pass@host:1080")
        self.assertEqual(xray.normalize_proxy_url("http://127.0.0.1:8080"), "http://127.0.0.1:8080")

    def test_validate_xray_version(self) -> None:
        self.assertEqual(xray.validate_xray_version(""), "")
        self.assertEqual(xray.validate_xray_version("v25.1.1"), "v25.1.1")
        with self.assertRaises(ValueError):
            xray.validate_xray_version("../bad/version")

    def test_parse_vless_ws_tls_with_pin(self) -> None:
        link = (
            "vless://uuid-123@example.com:443"
            "?type=ws&security=tls&path=%2Fws&host=cdn.example.com&sni=sni.example.com"
            "&alpn=h2,http/1.1&pcs=AA:BB:CC&flow=xtls-rprx-vision#node"
        )
        out = xray.parse_outbound(link)
        self.assertEqual(out["protocol"], "vless")
        self.assertEqual(out["settings"]["id"], "uuid-123")
        self.assertEqual(out["settings"]["flow"], "xtls-rprx-vision")
        self.assertEqual(out["streamSettings"]["network"], "ws")
        self.assertEqual(out["streamSettings"]["wsSettings"]["path"], "/ws")
        tls = out["streamSettings"]["tlsSettings"]
        self.assertEqual(tls["serverName"], "sni.example.com")
        self.assertEqual(tls["alpn"], ["h2", "http/1.1"])
        self.assertEqual(tls["pinnedPeerCertSha256"], "aabbcc")

    def test_parse_trojan_and_hy2(self) -> None:
        trojan = xray.parse_outbound("trojan://secret@t.example.com:443?security=reality&pbk=PK&sid=SID")
        self.assertEqual(trojan["protocol"], "trojan")
        self.assertEqual(trojan["settings"]["servers"][0]["password"], "secret")
        self.assertEqual(trojan["streamSettings"]["realitySettings"]["publicKey"], "PK")

        hy2 = xray.parse_outbound("hy2://pw@h.example.com:8443?sni=h.example.com&insecure=1&pinSHA256=DE:AD")
        self.assertEqual(hy2["protocol"], "hysteria")
        tls = hy2["streamSettings"]["tlsSettings"]
        self.assertEqual(tls["alpn"], ["h3"])
        self.assertTrue(tls["allowInsecure"])
        self.assertEqual(tls["pinnedPeerCertSha256"], "dead")

    def test_parse_invalid_links(self) -> None:
        with self.assertRaises(ValueError):
            xray.parse_outbound("vless://uuid@:443")
        with self.assertRaises(ValueError):
            xray.parse_outbound("vmess://abc@example.com:443")

    def test_write_github_env_rejects_newlines(self) -> None:
        with self.assertRaises(ValueError):
            xray.write_github_env({"PROXY_SERVER": "http://127.0.0.1:10809\nEVIL=1"})

    def test_write_private_file_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "config.json"
            xray.write_private_file(p, "{}")
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)

    def test_wait_port_fails_fast_when_process_exits(self) -> None:
        proc = mock.Mock(spec=subprocess.Popen)
        proc.poll.return_value = 2
        proc.returncode = 2
        with self.assertRaisesRegex(RuntimeError, "code=2"):
            xray.wait_port("127.0.0.1", 65432, timeout_s=5, proc=proc)


if __name__ == "__main__":
    unittest.main()
