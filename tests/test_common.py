import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import common


class TestCommon(unittest.TestCase):
    def test_env_bool(self) -> None:
        with mock.patch.dict(os.environ, {"FLAG_TEST": "true"}):
            self.assertTrue(common.env_bool("FLAG_TEST"))
        with mock.patch.dict(os.environ, {"FLAG_TEST": "YES"}):
            self.assertTrue(common.env_bool("FLAG_TEST"))
        with mock.patch.dict(os.environ, {"FLAG_TEST": "0"}):
            self.assertFalse(common.env_bool("FLAG_TEST", default=True))
        with mock.patch.dict(os.environ, {"FLAG_TEST": "   "}):
            self.assertTrue(common.env_bool("FLAG_TEST", default=True))

    def test_mask_email(self) -> None:
        self.assertEqual(common.mask_email(""), "未配置")
        self.assertEqual(common.mask_email("ab"), "****")
        self.assertEqual(common.mask_email("alice"), "al****")
        self.assertEqual(common.mask_email("ab@example.com"), "ab@example.com")
        self.assertEqual(common.mask_email("alexander@example.com"), "al****er@example.com")

    def test_get_active_proxy(self) -> None:
        with mock.patch.dict(os.environ, {"IS_PROXY": "false", "PROXY_SERVER": "http://127.0.0.1:8888"}):
            self.assertEqual(common.get_active_proxy(), "")
        with mock.patch.dict(os.environ, {"IS_PROXY": "true", "PROXY_SERVER": ""}):
            self.assertEqual(common.get_active_proxy(), common.DEFAULT_PROXY_SERVER)
        with mock.patch.dict(os.environ, {"IS_PROXY": "1", "PROXY_SERVER": "http://127.0.0.1:9999"}):
            self.assertEqual(common.get_active_proxy(), "http://127.0.0.1:9999")

    def test_append_cf_error(self) -> None:
        self.assertEqual(common.append_cf_error("base", None), "base")
        self.assertEqual(common.append_cf_error("base", []), "base")
        self.assertEqual(common.append_cf_error("", ["boom"]), "CF: boom")
        self.assertEqual(common.append_cf_error("base", ["first", "second"]), "base\nCF: second")

    def test_write_private_file_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "secret.json"
            common.write_private_file(target, '{"secret": true}')
            mode = stat.S_IMODE(target.stat().st_mode)
            self.assertEqual(mode, 0o600)
            self.assertEqual(target.read_text(encoding="utf-8"), '{"secret": true}')

    def test_send_tg_redacts_token_on_error(self) -> None:
        token = "123456:SECRET_TOKEN_ABC"
        with (
            mock.patch.dict(os.environ, {"TG_BOT_TOKEN": token, "TG_CHAT_ID": "999"}),
            mock.patch.object(common.requests, "post", side_effect=RuntimeError(f"failed https://api.telegram.org/bot{token}/sendMessage")),
            mock.patch.object(common, "log") as mock_log,
        ):
            ok = common.send_tg("site", "❌", "fail")
        self.assertFalse(ok)
        logged_text = " ".join(str(call.args[0]) for call in mock_log.call_args_list)
        self.assertNotIn(token, logged_text)
        self.assertIn("***", logged_text)

    def test_get_title_fallback(self) -> None:
        page = mock.Mock()
        page.title.side_effect = RuntimeError("closed")
        self.assertEqual(common.get_title(page), "")


if __name__ == "__main__":
    unittest.main()
