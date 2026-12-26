#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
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
    notify_with_shot,
)
from scripts.turnstile import TURNSTILE_REASON_MAP, TurnstileStatus, solve_turnstile

SITE = "wispbyte"
EMAIL = os.environ.get("WISPBYTE_EMAIL", "").strip()
PASSWORD = os.environ.get("WISPBYTE_PASSWORD", "")
LOGIN_URL = "https://wispbyte.com/client/login"

_WISPBYTE_CAPTCHA_SELECTORS = (
    ("div.auth-captcha", "container"),
    ('iframe[src*="challenges.cloudflare.com"]', "iframe"),
)


def _fail(status: str, detail: str = "", page=None, cf_errors=None, shot_name: str = "fail", log_icon: str = "❌") -> int:
    notify_with_shot(
        SITE, SITE, "❌", status,
        detail=detail, account=EMAIL, page=page, cf_errors=cf_errors,
        shot_name=shot_name, log_icon=log_icon,
    )
    return 1


def is_logged_in(page) -> bool:
    clean = get_current_url(page).split("?")[0].rstrip("/").lower()
    auth_suffixes = ("/login", "/register", "/forgot-password", "/reset-password")
    if "wispbyte.com/client" in clean and not clean.endswith(auth_suffixes):
        return True
    body = get_body_text(page)
    return "Your servers" in body and "Create server" in body


def dismiss_not_now(page) -> None:
    """尝试关闭登录后的推广弹窗（Not now），没有则静默跳过。"""
    try:
        btn = page.get_by_role("button", name="Not now")
        if btn.count() > 0 and btn.first.is_visible(timeout=2000):
            btn.first.click()
            log("🖱 已点击弹窗 'Not now'")
            time.sleep(1.5)
    except Exception:
        pass


def handle_turnstile(page) -> TurnstileStatus:
    return solve_turnstile(
        page,
        detect_timeout=20,
        absent_status=TurnstileStatus.MISSING,
        check_iframe_on_detect=False,
        render_timeout=16,
        render_check_after=4,
        max_clicks=5,
        max_click_loops=10,
        selectors=_WISPBYTE_CAPTCHA_SELECTORS,
    )


def main() -> int:
    if not EMAIL or not PASSWORD:
        return _fail("登录失败（未配置账号密码）")

    proxy_url = get_active_proxy()
    if proxy_url:
        log(f"🔗 挂载代理: {mask_proxy(proxy_url)}")

    log("🚀 启动 Patchright (channel=chrome)...")
    cf_errors: list[str] = []
    try:
        with open_browser_page(proxy_url=proxy_url) as (_, page):
            attach_cf_debug_logs(page, cf_errors)

            log(f"🌐 打开: {LOGIN_URL}")
            page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60000)
            time.sleep(4)

            max_form_attempts = 2
            ts_status = TurnstileStatus.FAIL
            pass_loc = None

            for form_attempt in range(1, max_form_attempts + 1):
                if form_attempt > 1:
                    log(f"🔄 刷新页面并重试（第 {form_attempt}/{max_form_attempts} 次）...")
                    page.reload(wait_until="domcontentloaded", timeout=60000)
                    time.sleep(4)

                title = get_title(page).lower()
                if "request blocked" in title:
                    return _fail("登录失败（WAF 拦截）", get_title(page), page=page, cf_errors=cf_errors, shot_name="blocked")

                email_loc = page.locator('input[type="email"], input[name="email"]').first
                try:
                    email_loc.wait_for(state="visible", timeout=25000)
                except Exception:
                    return _fail("登录失败（未加载表单）", get_title(page), page=page, cf_errors=cf_errors, shot_name="load_fail")

                log("📧 填写邮箱和密码...")
                email_loc.click()
                email_loc.fill(EMAIL)
                time.sleep(0.5)

                pass_loc = page.locator('input[type="password"], input[name="password"]').first
                pass_loc.click()
                pass_loc.fill(PASSWORD)
                time.sleep(1)

                ts_status = handle_turnstile(page)
                if ts_status == TurnstileStatus.OK:
                    break
                if (
                    ts_status in (TurnstileStatus.LOAD_ERROR, TurnstileStatus.MISSING, TurnstileStatus.NOT_RENDERED)
                    and form_attempt < max_form_attempts
                ):
                    continue
                break

            if ts_status != TurnstileStatus.OK:
                reason = TURNSTILE_REASON_MAP.get(ts_status, "Turnstile 未通过")
                return _fail(
                    f"登录失败（{reason}）",
                    f"URL: {get_current_url(page)}",
                    page=page, cf_errors=cf_errors, shot_name="ts_fail",
                )

            time.sleep(0.5)
            log("🖱 提交登录...")
            submit_btn = page.locator('button[type="submit"]').first
            if submit_btn.count() > 0 and submit_btn.is_visible():
                for _ in range(10):
                    if submit_btn.is_enabled():
                        break
                    time.sleep(0.5)
                submit_btn.click()
            else:
                pass_loc.press("Enter")

            log("⏳ 等待跳转...")
            for _ in range(45):
                time.sleep(1)
                if is_logged_in(page):
                    time.sleep(2)
                    dismiss_not_now(page)
                    time.sleep(1)
                    notify_with_shot(SITE, SITE, "✅", "登录成功", account=EMAIL, page=page, shot_name="ok")
                    return 0

            return _fail(
                "登录失败（未跳转）",
                f"Title: {get_title(page)}\nURL: {get_current_url(page)}",
                page=page, cf_errors=cf_errors, shot_name="fail",
            )

    except Exception as e:
        return _fail("登录异常", str(e)[:200], cf_errors=cf_errors, log_icon="💥")


if __name__ == "__main__":
    sys.exit(main())
