import unittest
from unittest import mock

from scripts.turnstile import TurnstileStatus, is_turnstile_load_error, solve_turnstile


class _FakeLocator:
    def __init__(self, count: int = 0, box: dict | None = None) -> None:
        self._count = count
        self._box = box

    def count(self) -> int:
        return self._count

    def nth(self, _idx: int) -> "_FakeLocator":
        return self

    def scroll_into_view_if_needed(self, timeout: int = 3000) -> None:
        return None

    def bounding_box(self) -> dict | None:
        return self._box


class _FakePage:
    def __init__(self, ts_lens: list[int], body_text: str = "", box: dict | None = None) -> None:
        self._ts_lens = list(ts_lens)
        self._body_text = body_text
        self._box = box
        self.mouse = mock.Mock()

    def evaluate(self, script: str, *_args):
        if "cf-turnstile-response" in script and "length" in script:
            return self._ts_lens.pop(0) if len(self._ts_lens) > 1 else self._ts_lens[0]
        if "innerText" in script:
            return self._body_text
        return None

    def locator(self, _sel: str) -> _FakeLocator:
        if self._box:
            return _FakeLocator(count=1, box=self._box)
        return _FakeLocator(count=0, box=None)


class TestTurnstile(unittest.TestCase):
    def test_load_error_detection(self) -> None:
        page = _FakePage([-1], body_text="Sorry, we couldn't load security check.")
        self.assertTrue(is_turnstile_load_error(page))
        clean = _FakePage([-1], body_text="Login form ready")
        self.assertFalse(is_turnstile_load_error(clean))

    @mock.patch("scripts.turnstile.time.sleep", return_value=None)
    def test_solve_turnstile_silent_pass(self, _sleep) -> None:
        page = _FakePage([128])
        status = solve_turnstile(page, detect_timeout=3)
        self.assertEqual(status, TurnstileStatus.OK)
        self.assertEqual(status, "ok")

    @mock.patch("scripts.turnstile.time.sleep", return_value=None)
    def test_solve_turnstile_absent(self, _sleep) -> None:
        page = _FakePage([-1])
        status = solve_turnstile(page, detect_timeout=2, absent_status=TurnstileStatus.MISSING)
        self.assertEqual(status, TurnstileStatus.MISSING)

    @mock.patch("scripts.turnstile.time.sleep", return_value=None)
    def test_solve_turnstile_load_error(self, _sleep) -> None:
        page = _FakePage([0], body_text="Please turn off blockers to continue")
        status = solve_turnstile(page, detect_timeout=2)
        self.assertEqual(status, TurnstileStatus.LOAD_ERROR)

    @mock.patch("scripts.turnstile.time.sleep", return_value=None)
    def test_solve_turnstile_click_then_pass(self, _sleep) -> None:
        page = _FakePage(
            [0, 0, 0, 0, 250],
            box={"x": 100, "y": 200, "width": 300, "height": 65},
        )
        status = solve_turnstile(
            page,
            detect_timeout=2,
            render_timeout=2,
            render_check_after=1,
            max_clicks=2,
            max_click_loops=3,
            post_click_polls=2,
        )
        self.assertEqual(status, TurnstileStatus.OK)
        page.mouse.click.assert_called_once()

    @mock.patch("scripts.turnstile.time.sleep", return_value=None)
    def test_solve_turnstile_not_rendered(self, _sleep) -> None:
        page = _FakePage([0], box=None)
        status = solve_turnstile(
            page,
            detect_timeout=2,
            render_timeout=2,
            render_check_after=1,
            max_clicks=2,
            max_click_loops=2,
        )
        self.assertEqual(status, TurnstileStatus.NOT_RENDERED)


if __name__ == "__main__":
    unittest.main()
