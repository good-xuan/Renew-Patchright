#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import sys
import time

from scripts.browser import mask_proxy, open_browser_page
from scripts.common import (
    get_active_proxy,
    get_body_text,
    get_current_url,
    get_title,
    log,
    notify_with_shot,
)

SITE = "discord"
EMAIL = os.environ.get("DISCORD_EMAIL", "").strip()
PASSWORD = os.environ.get("DISCORD_PASSWORD", "")
LOGIN_URL = os.environ.get("DISCORD_LOGIN_URL", "").strip() or "https://discord.com/login"


def _fail(status: str, detail: str = "", page=None, shot_name: str = "fail", log_icon: str = "❌") -> int:
    notify_with_shot(
        SITE, SITE, "❌", status,
        detail=detail, account=EMAIL, page=page,
        shot_name=shot_name, log_icon=log_icon,
    )
    return 1


def is_logged_in(page) -> bool:
    clean = get_current_url(page).split("?")[0].rstrip("/").lower()
    return "discord.com/channels" in clean or clean.endswith("/app")


def _detect_blocker(page) -> tuple[str, str] | None:
    """检测常见的登录阻碍状态，返回 (status, shot_name) 或 None。"""
    try:
        frames = page.locator('iframe[src*="hcaptcha.com"]')
        for i in range(frames.count()):
            if frames.nth(i).is_visible(timeout=500):
                return ("登录失败（触发 hCaptcha 人机验证）", "captcha")
    except Exception:
        pass

    try:
        mfa_input = page.locator(
            'input[autocomplete="one-time-code"], input[placeholder*="6-digit"], input[aria-label*="6-digit"]'
        ).first
        if mfa_input.count() > 0 and mfa_input.is_visible(timeout=500):
            return ("登录失败（需要 2FA 双重验证）", "2fa")
    except Exception:
        pass

    body = get_body_text(page).lower()
    if "login or password is invalid" in body:
        return ("登录失败（账号或密码错误）", "invalid_cred")
    if "new login location" in body or "verify by email" in body or "check your email" in body:
        return ("登录失败（需要邮箱验证新登录地点）", "verify_email")
    if "two-factor authentication" in body or "enter discord auth/backup code" in body or "enter a 6-digit" in body:
        return ("登录失败（需要 2FA 双重验证）", "2fa")
    if "account has been disabled" in body or "suspended" in body:
        return ("登录失败（账号已被禁用或受限）", "disabled")
    if "are you human" in body or "verify you are human" in body:
        return ("登录失败（触发人机验证）", "captcha")
    return None


def main() -> int:
    if not EMAIL or not PASSWORD:
        return _fail("登录失败（未配置账号密码）")

    proxy_url = get_active_proxy()
    if proxy_url:
        log(f"🔗 挂载代理: {mask_proxy(proxy_url)}")

    log("🚀 启动 Patchright (channel=chrome)...")
    try:
        with open_browser_page(proxy_url=proxy_url) as (_, page):
            log(f"🌐 打开: {LOGIN_URL}")
            page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60000)
            time.sleep(4)

            if is_logged_in(page):
                notify_with_shot(SITE, SITE, "✅", "登录成功（已保持登录）", account=EMAIL, page=page, shot_name="ok")
                return 0

            email_loc = page.locator('input[name="email"], input[type="email"]').first
            try:
                email_loc.wait_for(state="visible", timeout=25000)
            except Exception:
                return _fail(
                    "登录失败（未加载登录表单）",
                    f"Title: {get_title(page)}\nURL: {get_current_url(page)}",
                    page=page, shot_name="load_fail",
                )

            log("📧 填写账号和密码...")
            email_loc.click()
            email_loc.fill(EMAIL)
            time.sleep(0.5)

            pass_loc = page.locator('input[name="password"], input[type="password"]').first
            pass_loc.click()
            pass_loc.fill(PASSWORD)
            time.sleep(0.8)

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

            log("⏳ 等待跳转或状态响应...")
            last_blocker = None
            for sec in range(1, 46):
                time.sleep(1)
                if is_logged_in(page):
                    log(f"✅ 登录成功（{sec}s）")
                    time.sleep(3)
                    notify_with_shot(SITE, SITE, "✅", "登录成功", account=EMAIL, page=page, shot_name="ok")
                    return 0

                if sec >= 3:
                    blocker = _detect_blocker(page)
                    if blocker:
                        last_blocker = blocker
                        if blocker[1] in ("invalid_cred", "verify_email", "2fa", "disabled") or sec >= 12:
                            return _fail(
                                blocker[0],
                                f"URL: {get_current_url(page)}",
                                page=page, shot_name=blocker[1],
                            )

            if last_blocker:
                return _fail(
                    last_blocker[0],
                    f"URL: {get_current_url(page)}",
                    page=page, shot_name=last_blocker[1],
                )

            return _fail(
                "登录失败（未跳转）",
                f"Title: {get_title(page)}\nURL: {get_current_url(page)}",
                page=page, shot_name="fail",
            )

    except Exception as e:
        return _fail("登录异常", str(e)[:200], log_icon="💥")


if __name__ == "__main__":
    sys.exit(main())
