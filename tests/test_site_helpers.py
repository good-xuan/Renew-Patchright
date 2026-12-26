import importlib
import os
import sys
import types
import unittest
from unittest import mock

if "patchright" not in sys.modules:
    patchright_mod = types.ModuleType("patchright")
    sync_api_mod = types.ModuleType("patchright.sync_api")
    sync_api_mod.sync_playwright = lambda *args, **kwargs: None  # type: ignore[attr-defined]
    patchright_mod.sync_api = sync_api_mod  # type: ignore[attr-defined]
    sys.modules["patchright"] = patchright_mod
    sys.modules["patchright.sync_api"] = sync_api_mod

import bothosting
import discord
import katabump
import lunes


class TestSiteHelpers(unittest.TestCase):
    def test_bothosting_importable_without_env(self) -> None:
        self.assertIsNotNone(bothosting.format_countdown)

    def test_bothosting_date_and_countdown_helpers(self) -> None:
        self.assertEqual(bothosting.format_countdown("02:15:30"), "2h15min")
        self.assertEqual(bothosting.format_countdown("00:45:00"), "45min")
        self.assertEqual(bothosting.normalize_date("12/5/2026"), "2026/12/05")
        self.assertEqual(bothosting.normalize_date("2026/1/9"), "2026/01/09")
        self.assertEqual(bothosting.extract_expiry_date("Expires: 12/25/2026"), "2026/12/25")
        self.assertIsNone(bothosting.extract_expiry_date("No date here"))

    def test_katabump_alert_helpers(self) -> None:
        self.assertEqual(katabump._normalize_alert("  Hello   world \n! "), "Hello world !")
        self.assertTrue(katabump._is_ignored_alert("Changing the server type resets data"))
        self.assertFalse(katabump._is_ignored_alert("Server renewed successfully"))
        self.assertEqual(
            katabump._filter_new_alerts(["old", "new"], {"old"}),
            ["new"],
        )

    def test_discord_is_logged_in(self) -> None:
        page = mock.Mock()
        page.evaluate.return_value = "https://discord.com/channels/@me"
        self.assertTrue(discord.is_logged_in(page))
        page.evaluate.return_value = "https://discord.com/login"
        self.assertFalse(discord.is_logged_in(page))

    def test_lunes_login_url_env_priority(self) -> None:
        with mock.patch.dict(os.environ, {"LUNES_LOGIN_URL": "https://custom.lunes.test/login", "LOGIN_URL": "https://old.test/login"}):
            importlib.reload(lunes)
            self.assertEqual(lunes.LOGIN_URL, "https://custom.lunes.test/login")
        with mock.patch.dict(os.environ, {"LUNES_LOGIN_URL": "", "LOGIN_URL": "https://old.test/login"}):
            importlib.reload(lunes)
            self.assertEqual(lunes.LOGIN_URL, "https://old.test/login")
        with mock.patch.dict(os.environ, {"LUNES_LOGIN_URL": "", "LOGIN_URL": ""}):
            importlib.reload(lunes)
            self.assertEqual(lunes.LOGIN_URL, "https://betadash.lunes.host/login")


if __name__ == "__main__":
    unittest.main()
