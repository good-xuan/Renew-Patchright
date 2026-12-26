import sys
import types
import unittest

if "patchright" not in sys.modules:
    patchright_mod = types.ModuleType("patchright")
    sync_api_mod = types.ModuleType("patchright.sync_api")
    sync_api_mod.sync_playwright = lambda *args, **kwargs: None  # type: ignore[attr-defined]
    patchright_mod.sync_api = sync_api_mod  # type: ignore[attr-defined]
    sys.modules["patchright"] = patchright_mod
    sys.modules["patchright.sync_api"] = sync_api_mod

from scripts.browser import build_proxy_config, mask_proxy


class TestBrowserHelpers(unittest.TestCase):
    def test_mask_proxy(self) -> None:
        self.assertEqual(mask_proxy(""), "")
        self.assertEqual(mask_proxy("http://127.0.0.1:10809"), "http://127.0.0.1:10809")
        self.assertEqual(mask_proxy("http://user:pass@proxy.example.com:8080"), "http://***@proxy.example.com:8080")
        self.assertEqual(mask_proxy("socks5://user:p%40ss@[::1]:1080"), "socks5://***@[::1]:1080")

    def test_build_proxy_config(self) -> None:
        self.assertIsNone(build_proxy_config("   "))
        self.assertEqual(
            build_proxy_config("http://127.0.0.1:10809"),
            {"server": "http://127.0.0.1:10809"},
        )
        self.assertEqual(
            build_proxy_config("http://alice:p%40ss@proxy.example.com:8080"),
            {"server": "http://proxy.example.com:8080", "username": "alice", "password": "p@ss"},
        )
        self.assertEqual(
            build_proxy_config("socks5://u:p@[2001:db8::1]:1080"),
            {"server": "socks5://[2001:db8::1]:1080", "username": "u", "password": "p"},
        )


if __name__ == "__main__":
    unittest.main()
