#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""共享 Cloudflare Turnstile 检测、定位与点击处理模块。"""

import time
from collections.abc import Sequence
from enum import StrEnum

from scripts.common import get_body_text, log

DEFAULT_CAPTCHA_SELECTORS: tuple[tuple[str, str], ...] = (
    ('iframe[src*="challenges.cloudflare.com"]', "iframe"),
    ("div.cf-turnstile", "container"),
    ("div.auth-captcha", "container"),
)

TURNSTILE_LEN_JS = """
() => {
    const el = document.querySelector('input[name="cf-turnstile-response"]');
    return el ? (el.value || '').length : -1;
}
"""

TURNSTILE_EXISTS_JS = """
() => document.querySelector('input[name="cf-turnstile-response"]') !== null
"""


class TurnstileStatus(StrEnum):
    OK = "ok"
    ABSENT = "absent"
    MISSING = "missing"
    LOAD_ERROR = "load_error"
    NOT_RENDERED = "not_rendered"
    FAIL = "fail"


TURNSTILE_REASON_MAP: dict[TurnstileStatus, str] = {
    TurnstileStatus.LOAD_ERROR: "Turnstile 加载失败/被拦截",
    TurnstileStatus.MISSING: "未检测到 Turnstile 组件",
    TurnstileStatus.NOT_RENDERED: "Turnstile 验证框未渲染（疑似网络超时）",
    TurnstileStatus.FAIL: "Turnstile 未通过",
}


def get_turnstile_length(page) -> int:
    try:
        return int(page.evaluate(TURNSTILE_LEN_JS))
    except Exception:
        return -1


def turnstile_exists(page) -> bool:
    try:
        return bool(page.evaluate(TURNSTILE_EXISTS_JS))
    except Exception:
        return False


def is_turnstile_load_error(page) -> bool:
    lower = get_body_text(page).lower()
    return "couldn't load" in lower or "turn off blockers" in lower


def _find_parent_box(page, scroll: bool) -> dict | None:
    try:
        return page.evaluate(
            """(doScroll) => {
                const el = document.querySelector('input[name="cf-turnstile-response"]');
                let cur = el ? el.parentElement : null;
                while (cur && cur !== document.body) {
                    const r = cur.getBoundingClientRect();
                    if (r.width >= 150 && r.height >= 40 && r.height <= 160) {
                        if (doScroll) cur.scrollIntoView({ block: 'center' });
                        const r2 = cur.getBoundingClientRect();
                        return { x: r2.x, y: r2.y, width: r2.width, height: r2.height };
                    }
                    cur = cur.parentElement;
                }
                return null;
            }""",
            scroll,
        )
    except Exception:
        return None


def get_captcha_box(
    page,
    selectors: Sequence[tuple[str, str]] = DEFAULT_CAPTCHA_SELECTORS,
    scroll: bool = False,
    search_parent: bool = False,
) -> tuple[dict | None, str]:
    """定位可见的 Turnstile 验证框，返回 (bounding_box, source)。"""
    for sel, source in selectors:
        try:
            loc = page.locator(sel)
            for i in range(loc.count()):
                el = loc.nth(i)
                try:
                    if scroll:
                        el.scroll_into_view_if_needed(timeout=3000)
                    box = el.bounding_box()
                    if box and box["width"] > 20 and box["height"] > 20:
                        return box, source
                except Exception:
                    continue
        except Exception as e:
            if scroll:
                log(f"⚠️ 获取 {sel} 失败: {e}")

    if search_parent:
        rect = _find_parent_box(page, scroll=scroll)
        if rect:
            return rect, "container"

    return None, ""


def click_captcha_box(page, box: dict, source: str, label: str = "点击 Turnstile") -> None:
    """点击 Turnstile 验证框左侧复选框位置。"""
    cx = box["x"] + (28 if source == "iframe" else max(28, (box["width"] - 300) / 2 + 28))
    cy = box["y"] + box["height"] / 2
    log(f"🖱 {label} ({source}): box={box}, click=({cx:.1f}, {cy:.1f})")
    page.mouse.click(cx, cy)


def solve_turnstile(
    page,
    *,
    detect_timeout: int = 10,
    absent_status: TurnstileStatus | None = TurnstileStatus.ABSENT,
    check_iframe_on_detect: bool = True,
    render_timeout: int = 16,
    render_check_after: int = 4,
    max_clicks: int = 5,
    max_click_loops: int = 10,
    post_click_polls: int = 16,
    pre_wait_sec: float = 0,
    expand_js: str | None = None,
    selectors: Sequence[tuple[str, str]] = DEFAULT_CAPTCHA_SELECTORS,
    search_parent: bool = False,
) -> TurnstileStatus:
    """统一的 Cloudflare Turnstile 自动等待与点击验证流程。"""
    log("🔍 等待 Cloudflare Turnstile 挂载...")
    if pre_wait_sec > 0:
        time.sleep(pre_wait_sec)

    if detect_timeout > 0:
        for i in range(1, detect_timeout + 1):
            if is_turnstile_load_error(page):
                log(f"❌ 第 {i}s 检测到 Turnstile 无法加载（疑似被拦截或网络失败）")
                return TurnstileStatus.LOAD_ERROR
            ts_len = get_turnstile_length(page)
            if ts_len > 20:
                log(f"✅ Turnstile 已静默通过（{i}s, len={ts_len}）")
                return TurnstileStatus.OK
            has_widget = ts_len >= 0
            if not has_widget and check_iframe_on_detect:
                try:
                    has_widget = page.locator('iframe[src*="challenges.cloudflare.com"]').count() > 0
                except Exception:
                    has_widget = False
            if has_widget:
                log(f"⏳ 检测到 Turnstile（{i}s），等待自动验证及渲染...")
                break
            time.sleep(1)
        else:
            if absent_status is not None:
                log(f"ℹ️ {detect_timeout}s 内未检测到 Turnstile 组件 ({absent_status})")
                return absent_status
    else:
        if is_turnstile_load_error(page):
            log("❌ 检测到 Turnstile 无法加载（疑似被拦截或网络失败）")
            return TurnstileStatus.LOAD_ERROR
        ts_len = get_turnstile_length(page)
        if ts_len > 20:
            log(f"✅ Turnstile 已静默通过（len={ts_len}）")
            return TurnstileStatus.OK

    if expand_js:
        for _ in range(3):
            try:
                page.evaluate(expand_js)
            except Exception:
                pass
            time.sleep(0.5)

    for sec in range(1, render_timeout + 1):
        if is_turnstile_load_error(page):
            log(f"❌ 第 {sec}s 等待渲染时检测到 Turnstile 无法加载")
            return TurnstileStatus.LOAD_ERROR
        ts_len = get_turnstile_length(page)
        if ts_len > 20:
            log(f"✅ Turnstile 已自动通过（len={ts_len}）")
            return TurnstileStatus.OK
        if sec >= render_check_after:
            box, source = get_captcha_box(
                page, selectors=selectors, scroll=False, search_parent=search_parent
            )
            if box:
                log(
                    f"📦 验证框已渲染（{sec}s, source={source}, "
                    f"size={box['width']:.0f}x{box['height']:.0f}）"
                )
                break
        time.sleep(1)

    clicks = 0
    for _ in range(max_click_loops):
        if clicks >= max_clicks:
            break
        if is_turnstile_load_error(page):
            log("❌ 点击阶段检测到 Turnstile 无法加载")
            return TurnstileStatus.LOAD_ERROR
        ts_len = get_turnstile_length(page)
        if ts_len > 20:
            log(f"✅ Turnstile 已通过（len={ts_len}）")
            return TurnstileStatus.OK

        box, source = get_captcha_box(
            page, selectors=selectors, scroll=True, search_parent=search_parent
        )
        if not box:
            log("⏳ 验证框暂未撑开（height<=20），等待 1s 后重试...")
            time.sleep(1)
            continue

        clicks += 1
        click_captcha_box(page, box, source, f"第 {clicks} 次尝试点击 Turnstile")
        for _ in range(post_click_polls):
            time.sleep(0.5)
            if is_turnstile_load_error(page):
                log("❌ 点击后检测到 Turnstile 无法加载")
                return TurnstileStatus.LOAD_ERROR
            ts_len = get_turnstile_length(page)
            if ts_len > 20:
                log(f"✅ Turnstile 通过（第 {clicks} 次, len={ts_len}）")
                return TurnstileStatus.OK

    if clicks == 0:
        log("❌ Turnstile 验证框始终未渲染（height<=20），疑似网络超时")
        return TurnstileStatus.NOT_RENDERED

    log(f"❌ Turnstile 验证失败（最终 token len={get_turnstile_length(page)}）")
    return TurnstileStatus.FAIL
