#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import re
import sys
import time

from scripts.browser import mask_proxy, open_browser_page
from scripts.common import (
    attach_cf_debug_logs,
    get_active_proxy,
    get_body_text,
    get_current_url,
    get_title,
    log,
    mask_email,
    notify_with_shot,
    send_tg,
)
from scripts.turnstile import (
    TURNSTILE_REASON_MAP,
    TurnstileStatus,
    click_captcha_box,
    get_captcha_box,
    solve_turnstile,
)

# ===== 配置 =====
SITE = "lunes"
LOGIN_URL = (
    os.environ.get("LUNES_LOGIN_URL", "").strip()
    or os.environ.get("LOGIN_URL", "").strip()
    or "https://betadash.lunes.host/login"
)

MAX_RETRIES = 2
RETRY_DELAY_SEC = 5
NAV_TIMEOUT_MS = 60_000

HUMAN_CHECK_RE = re.compile(
    r"Verify you are human|需要验证|安全检查|review the security|Just a moment|Cloudflare|Turnstile",
    re.I,
)
LOGIN_URL_RE = re.compile(r"/login(?:\?|$|/)|/auth/login", re.I)
SUCCESS_RE = re.compile(
    r"Manage Servers|Create Server|Betadash|FREE SERVERS WILL BE DELETED|Dashboard|Announcements|Control Panel|Tap to open console|Logout|Sign out",
    re.I,
)
ERROR_TEXT_RE = re.compile(
    r"Complete the login verification|Invalid|incorrect|wrong|错误|失败|无效|不正确",
    re.I,
)

USER_SELECTORS = ('input[type="email"]', 'input[name="email"]', 'input[name="username"]', 'input[type="text"]')
PASS_SELECTORS = ('input[type="password"]', 'input[name="password"]')
LOGIN_BTN_KEYWORDS = ("sign in", "log in", "login", "登录")


def _notify(
    icon: str,
    status: str,
    detail: str = "",
    username: str = "",
    page=None,
    cf_errors: list[str] | None = None,
    shot_name: str = "result",
) -> bool:
    return notify_with_shot(
        SITE, SITE, icon, status,
        detail=detail, account=username, page=page, cf_errors=cf_errors,
        shot_name=shot_name,
    )


def find_first_visible(page, selectors: tuple[str, ...]):
    for sel in selectors:
        try:
            loc = page.locator(sel)
            for i in range(loc.count()):
                el = loc.nth(i)
                try:
                    if el.is_visible():
                        return el
                except Exception:
                    continue
        except Exception:
            continue
    return None


def find_login_button(page):
    try:
        btns = page.locator('button[type="submit"]')
        for i in range(btns.count()):
            el = btns.nth(i)
            if el.is_visible():
                return el
    except Exception:
        pass
    try:
        btns = page.locator("button")
        for i in range(btns.count()):
            el = btns.nth(i)
            if not el.is_visible():
                continue
            if any(kw in (el.inner_text() or "").strip().lower() for kw in LOGIN_BTN_KEYWORDS):
                return el
    except Exception:
        pass
    return None


def detect_error_message(page, body_text: str) -> str:
    m = ERROR_TEXT_RE.search(body_text)
    if m:
        for line in body_text.splitlines():
            if ERROR_TEXT_RE.search(line) and len(line.strip()) > 1:
                return line.strip()[:200]
        return m.group(0)
    for sel in (".error-message", ".alert-error", ".text-danger", '[class*="error"]', '[class*="alert"]'):
        try:
            loc = page.locator(sel)
            for i in range(loc.count()):
                el = loc.nth(i)
                if el.is_visible():
                    txt = (el.inner_text() or "").strip()
                    if len(txt) > 1:
                        return txt[:200]
        except Exception:
            continue
    return ""


def handle_page_human_check(page) -> bool:
    """处理打开登录页时的整页 Cloudflare 人机验证。"""
    log("🔍 检测到整页人机验证，等待自动通过...")

    def _cleared() -> bool:
        if find_first_visible(page, USER_SELECTORS) is not None:
            return True
        body = get_body_text(page).strip()
        return bool(body) and not HUMAN_CHECK_RE.search(body)

    for sec in range(1, 7):
        time.sleep(1)
        if _cleared():
            log(f"✅ 整页验证已自动通过（{sec}s）")
            return True

    for attempt in range(1, 5):
        if _cleared():
            return True
        box, source = get_captcha_box(page, scroll=True)
        if not box:
            time.sleep(1)
            continue
        click_captcha_box(page, box, source, f"第 {attempt} 次点击整页验证")
        for _ in range(12):
            time.sleep(0.5)
            if _cleared():
                log(f"✅ 整页验证通过（第 {attempt} 次）")
                return True
    return _cleared()


def handle_turnstile(page) -> TurnstileStatus:
    return solve_turnstile(
        page,
        detect_timeout=10,
        absent_status=TurnstileStatus.ABSENT,
        check_iframe_on_detect=True,
        render_timeout=16,
        render_check_after=4,
        max_clicks=5,
        max_click_loops=10,
    )


def open_server_detail(page) -> bool:
    """登录成功后尝试点击进入 Manage Server 详情页。"""
    selectors = (
        "xpath=//*[contains(translate(normalize-space(.), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'tap to open console')]/ancestor::*[self::a or self::button or @role='button' or contains(@class,'cursor-pointer')][1]",
        "xpath=//*[contains(translate(normalize-space(.), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'tap to open console')]",
        "a[href*='/server']",
    )
    for sel in selectors:
        try:
            loc = page.locator(sel)
            for i in range(loc.count()):
                el = loc.nth(i)
                if not el.is_visible():
                    continue
                el.scroll_into_view_if_needed(timeout=3000)
                time.sleep(0.5)
                try:
                    el.click(timeout=5000)
                except Exception:
                    el.evaluate("node => node.click()")
                time.sleep(3)
                body = get_body_text(page)
                return any(k in body for k in ("NOW MANAGING", "Manage Server", "Head Home"))
        except Exception:
            continue
    return False


def attempt_login(username: str, password: str, retry: int) -> dict:
    proxy_url = get_active_proxy()
    if proxy_url:
        log(f"🔗 挂载代理: {mask_proxy(proxy_url)}")
    tag = f"1_{retry}"
    cf_errors: list[str] = []

    log(f"🚀 [{mask_email(username)}] 启动 Patchright (channel=chrome)...")
    try:
        with open_browser_page(proxy_url=proxy_url) as (_, page):
            attach_cf_debug_logs(page, cf_errors)
            try:
                log(f"🌐 打开: {LOGIN_URL}")
                page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
                time.sleep(3)

                if find_first_visible(page, USER_SELECTORS) is None and HUMAN_CHECK_RE.search(get_body_text(page)):
                    if not handle_page_human_check(page):
                        _notify("❌", "登录失败（整页人机验证未通过）", get_current_url(page), username, page, cf_errors, f"cf_{tag}")
                        return {"success": False, "username": username, "message": "整页人机验证未通过"}

                deadline = time.time() + 30
                user_el = pass_el = None
                while time.time() < deadline:
                    user_el = find_first_visible(page, USER_SELECTORS)
                    pass_el = find_first_visible(page, PASS_SELECTORS)
                    if user_el and pass_el:
                        break
                    time.sleep(1)
                if not (user_el and pass_el):
                    _notify("❌", "登录失败（未加载表单）", get_title(page), username, page, cf_errors, f"load_{tag}")
                    return {"success": False, "username": username, "message": "未加载登录表单"}

                log("📧 填写邮箱和密码...")
                user_el.click()
                user_el.fill(username)
                time.sleep(0.5)
                pass_el.click()
                pass_el.fill(password)
                time.sleep(0.5)

                ts_status = handle_turnstile(page)
                if ts_status in (TurnstileStatus.LOAD_ERROR, TurnstileStatus.NOT_RENDERED, TurnstileStatus.FAIL):
                    reason = TURNSTILE_REASON_MAP.get(ts_status, "Turnstile 未通过")
                    _notify("❌", f"登录失败（{reason}）", f"URL: {get_current_url(page)}", username, page, cf_errors, f"ts_{tag}")
                    return {"success": False, "username": username, "message": reason}

                login_btn = find_login_button(page)
                if not login_btn:
                    _notify("❌", "登录失败（未找到登录按钮）", "", username, page, cf_errors, f"btn_{tag}")
                    return {"success": False, "username": username, "message": "未找到登录按钮"}

                for _ in range(10):
                    if login_btn.is_enabled():
                        break
                    time.sleep(0.5)

                old_url = get_current_url(page)
                log("🖱 提交登录...")
                login_btn.click()

                log("⏳ 等待跳转...")
                nav_deadline = time.time() + 45
                while time.time() < nav_deadline:
                    try:
                        if get_current_url(page) != old_url and page.evaluate("() => document.readyState") == "complete":
                            break
                    except Exception:
                        pass
                    time.sleep(1)
                time.sleep(3)

                url = get_current_url(page)
                body_after = get_body_text(page)
                err_msg = detect_error_message(page, body_after)
                if err_msg and "verification" in err_msg.lower():
                    _notify("❌", "登录失败（验证未通过）", err_msg, username, page, cf_errors, f"err_{tag}")
                    return {"success": False, "username": username, "message": err_msg}

                still_login = bool(LOGIN_URL_RE.search(url))
                if (not still_login and find_first_visible(page, PASS_SELECTORS) is None) or SUCCESS_RE.search(body_after):
                    log("✅ 登录成功")
                    detail_ok = open_server_detail(page)
                    msg = "已进入详情页" if detail_ok else "登录成功（未确认进详情页）"
                    _notify("✅", "登录成功", msg, username, page, shot_name=f"ok_{tag}")
                    return {"success": True, "username": username, "message": msg}

                _notify("❌", "登录失败", err_msg or f"URL: {url}", username, page, cf_errors, f"fail_{tag}")
                return {"success": False, "username": username, "message": err_msg or "登录失败"}

            except Exception as e:
                log(f"💥 登录异常: {e}")
                _notify("❌", "登录异常", str(e)[:200], username, page, cf_errors, f"exc_{tag}")
                return {"success": False, "username": username, "message": str(e)[:120]}
    except Exception as e:
        log(f"💥 浏览器启动异常: {e}")
        send_tg(SITE, "❌", "浏览器启动异常", str(e)[:200], account=username)
        return {"success": False, "username": username, "message": str(e)[:120]}


def main() -> int:
    email = os.environ.get("LUNES_EMAIL", "").strip()
    password = os.environ.get("LUNES_PASSWORD", "")
    if not email or not password:
        log("❌ 环境变量 LUNES_EMAIL 或 LUNES_PASSWORD 未设置")
        send_tg(SITE, "❌", "初始化失败", "LUNES_EMAIL 或 LUNES_PASSWORD 未设置")
        return 1

    for retry in range(MAX_RETRIES + 1):
        if retry > 0:
            log(f"🔄 第 {retry}/{MAX_RETRIES} 次重试...")
            time.sleep(RETRY_DELAY_SEC)
        result = attempt_login(email, password, retry)
        if result.get("success"):
            log("✅ 登录成功")
            return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
