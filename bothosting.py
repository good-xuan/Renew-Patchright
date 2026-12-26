#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import random
import re
import sys
import time

from scripts.browser import mask_proxy, open_browser_page
from scripts.common import (
    append_cf_error as _append_cf_error,
    attach_cf_debug_logs,
    get_active_proxy,
    get_body_text,
    get_current_url,
    get_title,
    log,
    send_tg,
)
from scripts.turnstile import is_turnstile_load_error

# 环境变量配置
EMAIL = os.environ.get("BOTHOSTING_EMAIL", "").strip()
PASSWORD = os.environ.get("BOTHOSTING_PASSWORD", "")

BASE_URL = "https://bot-hosting.net"


def send_telegram_message(message: str) -> None:
    send_tg("bot-hosting", "ℹ️", "续期通知", detail=message, account=EMAIL)


def format_notification(status: str, extra: str = "", error: str = "", expiry_date: str = "") -> str:
    parts = [status]
    if expiry_date:
        parts.append(f"📅 到期时间: {expiry_date}")
    if extra:
        parts.append(extra)
    if error:
        parts.append(f"⚠️ 错误信息: {error}")
    return "\n".join(parts)


# ===== 页面辅助 =====
def js(page, script_body: str, default=None):
    try:
        result = page.evaluate(f"() => {{ {script_body} }}")
        return default if result is None else result
    except Exception:
        return default


def get_page_source(page) -> str:
    try:
        return page.content() or ""
    except Exception:
        return ""


# ===== Turnstile 处理（兼容 Shadow DOM）=====
TURNSTILE_TOKEN_JS = """
try {
    if (window.turnstile && window.turnstile.getResponse) {
        var t = window.turnstile.getResponse();
        if (t) return t;
    }
} catch (e) {}
var el = document.querySelector('input[name="cf-turnstile-response"]');
return el ? (el.value || '') : '';
"""

TURNSTILE_EXISTS_JS = """
return document.querySelector(
    'input[name="cf-turnstile-response"], iframe[src*="challenges.cloudflare.com"], .cf-turnstile'
) !== null;
"""

TS_COORDS_JS = """
function findWidget(root) {
    var els = root.querySelectorAll(
        'iframe[src*="challenges.cloudflare.com"], .cf-turnstile, [id*="cf-chl"]'
    );
    for (var i = 0; i < els.length; i++) {
        var r = els[i].getBoundingClientRect();
        if (r.width > 50 && r.height > 20) return els[i];
    }
    var all = root.querySelectorAll('*');
    for (var j = 0; j < all.length; j++) {
        if (all[j].shadowRoot) {
            var f = findWidget(all[j].shadowRoot);
            if (f) return f;
        }
    }
    return null;
}
function boxFromTokenInput() {
    var el = document.querySelector('input[name="cf-turnstile-response"]');
    var cur = el ? el.parentElement : null;
    for (var k = 0; k < 6 && cur; k++) {
        var r = cur.getBoundingClientRect();
        if (r.width > 100 && r.width < 600 && r.height > 30 && r.height < 140) return cur;
        cur = cur.parentElement;
    }
    return null;
}
var hit = findWidget(document) || boxFromTokenInput();
if (!hit) return null;
hit.scrollIntoView({ block: 'center' });
var hr = hit.getBoundingClientRect();
return { cx: Math.round(hr.x + 30), cy: Math.round(hr.y + hr.height / 2), w: Math.round(hr.width), h: Math.round(hr.height) };
"""


def diag_turnstile_dom(page) -> None:
    snap = js(page, """
        var out = [];
        var ifr = document.querySelectorAll('iframe');
        out.push('top-doc iframes: ' + ifr.length);
        for (var i = 0; i < ifr.length; i++) {
            var r = ifr[i].getBoundingClientRect();
            out.push('iframe w=' + Math.round(r.width) + ' h=' + Math.round(r.height) + ' src=' + (ifr[i].src || '').slice(0, 90));
        }
        var ts = document.querySelectorAll('[class*="turnstile"], [id*="turnstile"], input[name="cf-turnstile-response"]');
        out.push('turnstile-ish elements: ' + ts.length);
        for (var j = 0; j < ts.length; j++) {
            var rr = ts[j].getBoundingClientRect();
            var cls = (typeof ts[j].className === 'string') ? ts[j].className : (ts[j].getAttribute('class') || '');
            out.push(' - ' + ts[j].tagName + ' class=' + cls + ' w=' + Math.round(rr.width) + ' h=' + Math.round(rr.height));
        }
        out.push('window.turnstile=' + (typeof window.turnstile) + ' readyState=' + document.readyState);
        return out.join('\\n');
    """, "")
    for line in str(snap).splitlines():
        log("   [diag] " + line)


def wait_turnstile_present(page, timeout: int = 12) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if js(page, TURNSTILE_EXISTS_JS, False):
            return True
        time.sleep(1)
    return False


def turnstile_token(page) -> str:
    token = js(page, TURNSTILE_TOKEN_JS, "")
    return token if isinstance(token, str) else ""


def click_turnstile(page, locate_timeout: int = 10) -> bool:
    coords = None
    deadline = time.time() + locate_timeout
    while time.time() < deadline:
        coords = js(page, TS_COORDS_JS, None)
        if coords:
            break
        time.sleep(1)

    if not coords:
        log("⚠️ 无法定位 Turnstile 坐标, 打印现场诊断:")
        diag_turnstile_dom(page)
        return False

    cx, cy = int(coords["cx"]), int(coords["cy"])
    log(f"🖱️ 点击 Turnstile ({cx}, {cy}, size={coords.get('w')}x{coords.get('h')})")
    try:
        page.mouse.click(cx, cy)
        return True
    except Exception as e:
        log(f"⚠️ 点击失败: {e}")
        return False


def handle_turnstile(page, timeout: int = 90, tag: str = "Turnstile", first_wait: int = 6) -> bool:
    log(f"🛡️ 处理 {tag} 验证...")
    if turnstile_token(page):
        log(f"✅ {tag} 已静默通过")
        return True

    deadline = time.time() + timeout
    next_click = time.time() + first_wait
    clicks = 0
    while time.time() < deadline:
        if is_turnstile_load_error(page):
            log(f"❌ {tag} 加载失败（疑似被拦截或网络错误）")
            return False
        if turnstile_token(page):
            log(f"✅ {tag} 已通过 (已获取 token)")
            return True
        if time.time() >= next_click:
            clicks += 1
            log(f"🖱️ 第 {clicks} 次点击 {tag} 验证框...")
            click_turnstile(page)
            next_click = time.time() + 10 + random.uniform(0, 3)
        time.sleep(1.5)

    ok = bool(turnstile_token(page))
    log(f"{'✅' if ok else '❌'} {tag}{'已通过' if ok else '未通过'}")
    return ok


# ===== 日期与倒计时辅助 =====
def format_countdown(countdown_str: str) -> str:
    try:
        h, m, _ = countdown_str.split(":")
        h, m = int(h), int(m)
        return f"{h}h{m}min" if h > 0 else f"{m}min"
    except Exception:
        return countdown_str


def normalize_date(date_str: str) -> str:
    parts = date_str.split("/")
    if len(parts) == 3:
        if len(parts[2]) == 4:   # MM/DD/YYYY
            return f"{parts[2]}/{int(parts[0]):02d}/{int(parts[1]):02d}"
        if len(parts[0]) == 4:   # YYYY/MM/DD
            return f"{parts[0]}/{int(parts[1]):02d}/{int(parts[2]):02d}"
    return date_str


DATE_RE = r"(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}|\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2})"
COOLDOWN_RE = re.compile(r"(?:Renew in|Renewal cooldown)\s+(\d{1,2}:\d{2}:\d{2})", re.I)


def extract_expiry_date(page_source: str) -> str | None:
    patterns = (
        r"[Ee]xpires\s*[:\-]?\s*" + DATE_RE,
        DATE_RE,
    )
    for pattern in patterns:
        match = re.search(pattern, page_source)
        if match:
            return normalize_date(match.group(1))
    return None


def get_expiry_from_dom(page) -> str | None:
    for selector in ("span.st-meta", ".st-meta", '[class*="st-meta"]'):
        try:
            loc = page.locator(selector).first
            if loc.count() > 0:
                txt = (loc.inner_text() or "").strip()
                match = re.search(DATE_RE, txt)
                if match:
                    return normalize_date(match.group(1))
        except Exception:
            pass
    return None


def find_outer_renew_button(page):
    """返回 (locator, button_text, countdown_text) 元组。"""
    selectors = (
        'button:has-text("Renew free plan")',
        'button.btn.btn-primary.btn-sm',
        '[class*="btn btn-primary btn-sm"]',
    )
    for sel in selectors:
        try:
            loc = page.locator(sel)
            for i in range(loc.count()):
                el = loc.nth(i)
                try:
                    if not el.is_visible():
                        continue
                    txt = (el.inner_text() or "").strip()
                    match = COOLDOWN_RE.search(txt)
                    if match:
                        return None, txt, match.group(1)
                    if "Renew" in txt:
                        return el, txt, None
                except Exception:
                    continue
        except Exception:
            continue
    return None, "", None


# ===== 主流程 =====
def main() -> int:
    if not (EMAIL and PASSWORD):
        log("ℹ️ 未配置 BOTHOSTING_EMAIL 或 BOTHOSTING_PASSWORD, 脚本终止。")
        return 1

    log("#" * 25)
    log("   Bot-hosting 自动续期")
    log("#" * 25)

    proxy_url = get_active_proxy()
    if proxy_url:
        log(f"🔗 挂载代理: {mask_proxy(proxy_url)}")
    else:
        log("🍭 未使用代理，直连访问")

    cf_errors: list[str] = []
    log("🚀 启动 Patchright (channel=chrome)...")
    try:
        with open_browser_page(proxy_url=proxy_url) as (_, page):
            attach_cf_debug_logs(page, cf_errors)

            login_ok = False
            try:
                log(f"🌐 访问 {BASE_URL}/login")
                page.goto(f"{BASE_URL}/login", wait_until="domcontentloaded", timeout=60000)
                time.sleep(3)

                page.locator('button[type="submit"]').first.click()
                time.sleep(8)

                email_loc = page.locator('input[type="email"]').first
                email_loc.wait_for(state="visible", timeout=20000)
                log("📧 填写邮箱...")
                email_loc.fill(EMAIL)
                time.sleep(1)

                log("🔑 填写密码...")
                pass_loc = page.locator('input[type="password"]').first
                pass_loc.fill(PASSWORD)
                time.sleep(3)

                if wait_turnstile_present(page):
                    if not handle_turnstile(page, timeout=90, tag="登录 Turnstile", first_wait=6):
                        log("⚠️ 登录界面的 Turnstile 验证未通过，继续尝试提交...")
                else:
                    log("ℹ️ 未检测到 Turnstile")

                time.sleep(1)
                page.locator('button[type="submit"]').first.click()
                log("🖱️ 提交登录按钮")
                time.sleep(6)

                page.goto(f"{BASE_URL}/dash/billings", wait_until="domcontentloaded", timeout=60000)
                time.sleep(3)
                current_url = get_current_url(page)
                current_title = get_title(page)
                log(f"📝 当前URL: {current_url}, Title: {current_title}")

                if "/dash/billings" in current_url and "/login" not in current_url and "error=" not in current_url:
                    login_ok = True
                    log("✅ Password 登录成功, 当前已到达账单页")
                else:
                    log(f"❌ Password 登录后仍未到达账单页，当前URL: {current_url}")
            except Exception as e:
                log(f"❌ Password 登录过程异常: {type(e).__name__}: {str(e)[:150]}")

            if not login_ok:
                send_telegram_message(
                    format_notification(
                        "❌ 登录失败",
                        error=_append_cf_error("Password 登录失败", cf_errors),
                    )
                )
                return 1

            # 提取当前到期日期
            time.sleep(3)
            page_source = get_body_text(page) + "\n" + get_page_source(page)
            current_expiry = get_expiry_from_dom(page) or extract_expiry_date(page_source)
            if current_expiry:
                log(f"📅 当前到期日期: {current_expiry}")
            else:
                log("⚠️ 未能提取当前到期日期")

            # 寻找外部续期按钮
            outer_btn, btn_text, countdown_text = find_outer_renew_button(page)
            if countdown_text:
                log(f"⏳ 续期冷却中, 未到续期时间: '{btn_text}'")
            elif outer_btn is not None:
                log(f"✅ 续期按钮可用: '{btn_text}'")

            # 点击外部续期按钮并确认弹窗真正打开（最多重试 3 次）
            if outer_btn is not None:
                def _modal_is_open() -> bool:
                    try:
                        dialog = page.locator('div[role="dialog"], [aria-modal="true"]')
                        if dialog.count() > 0 and dialog.first.is_visible():
                            return True
                    except Exception:
                        pass
                    return bool(js(page, TURNSTILE_EXISTS_JS, False))

                log("🔄 点击外部续期按钮，等待验证窗口...")
                modal_opened = False
                for attempt in range(1, 4):
                    try:
                        btn, _, _ = find_outer_renew_button(page)
                        target = btn if btn is not None else outer_btn
                        target.scroll_into_view_if_needed(timeout=5000)
                        time.sleep(1)
                        if attempt == 1:
                            target.click(timeout=10000)
                            log(f"🖱️ 第 {attempt} 次点击外部续期按钮 (normal)")
                        elif attempt == 2:
                            target.click(force=True, timeout=10000)
                            log(f"🖱️ 第 {attempt} 次点击外部续期按钮 (force)")
                        else:
                            page.evaluate(
                                """() => {
                                    const btns = Array.from(document.querySelectorAll('button'));
                                    const hit = btns.find(b => b.offsetParent !== null && /Renew\\s*free\\s*plan|续期免费套餐/i.test(b.innerText || ''));
                                    if (hit) hit.click();
                                }"""
                            )
                            log(f"🖱️ 第 {attempt} 次点击外部续期按钮 (JS click)")
                    except Exception as e:
                        log(f"⚠️ 第 {attempt} 次点击外部续期按钮异常: {e}")

                    wait_end = time.time() + 10
                    while time.time() < wait_end:
                        if _modal_is_open():
                            modal_opened = True
                            break
                        time.sleep(0.5)
                    if modal_opened:
                        log(f"✅ 续期弹窗已打开（第 {attempt} 次尝试）")
                        break

                if not modal_opened:
                    try:
                        page.screenshot(path="bot_open_modal_debug.png")
                    except Exception:
                        pass
                    log("❌ 点击外部续期按钮 3 次后弹窗仍未打开，终止续期")
                    send_telegram_message(
                        format_notification(
                            "❌ 续期失败",
                            error=_append_cf_error("点击 Renew free plan 后弹窗未打开", cf_errors),
                            expiry_date=current_expiry or "（未获取到）",
                        )
                    )
                    return 1

                # 处理弹窗中的 Turnstile
                turnstile_passed = True
                if wait_turnstile_present(page):
                    turnstile_passed = handle_turnstile(page, timeout=90, tag="弹窗 Turnstile", first_wait=6)
                else:
                    log("ℹ️ 未检测到 Turnstile")

                if not turnstile_passed:
                    log("❌ Turnstile 验证最终未通过，脚本退出")
                    send_telegram_message(
                        format_notification(
                            "❌ 续期失败",
                            error=_append_cf_error("Turnstile 验证未通过", cf_errors),
                        )
                    )
                    return 1

                # 关闭可能遮挡弹窗的全屏广告（不触碰续期弹窗自身，也不拦截 Turnstile）
                def _dismiss_ad_overlay() -> bool:
                    closed_any = False
                    ad_close_selectors = (
                        '#dismiss-button',
                        '[aria-label="Close ad" i]',
                        'button:text-is("Close")',
                        'div[role="button"]:text-is("Close")',
                        'span:text-is("Close")',
                    )
                    for sel in ad_close_selectors:
                        try:
                            loc = page.locator(sel)
                            for idx in range(loc.count()):
                                el = loc.nth(idx)
                                if not el.is_visible(timeout=300):
                                    continue
                                in_dialog = el.evaluate(
                                    "node => !!node.closest('div[role=\"dialog\"], [aria-modal=\"true\"]')"
                                )
                                if in_dialog:
                                    continue
                                el.click(timeout=3000)
                                log(f"🧹 已关闭广告浮层 ({sel})")
                                closed_any = True
                                time.sleep(0.8)
                        except Exception:
                            pass
                    for frame in page.frames:
                        if frame == page.main_frame:
                            continue
                        furl = (frame.url or "").lower()
                        fname = (frame.name or "").lower()
                        if "challenges.cloudflare.com" in furl or "turnstile" in furl:
                            continue
                        if not any(k in furl or k in fname for k in ("aswift", "googleads", "doubleclick", "ad_iframe", "vignette", "googlesyndication")):
                            continue
                        for sel in ad_close_selectors:
                            try:
                                el = frame.locator(sel).first
                                if el.count() > 0 and el.is_visible(timeout=300):
                                    el.click(timeout=3000)
                                    log(f"🧹 已关闭 iframe 广告 ({fname or furl[:40]})")
                                    closed_any = True
                                    time.sleep(0.8)
                                    break
                            except Exception:
                                pass
                    return closed_any

                # 点击续期确认按钮（兼容全屏广告遮挡 + 多选择器兜底）
                log("⏳ 等待续期按钮可用并点击...")
                time.sleep(4)
                _dismiss_ad_overlay()
                modal_selectors = (
                    'div[role="dialog"] button.btn-primary',
                    'div[role="dialog"] button[type="submit"]',
                    'div[role="dialog"] button:has-text("Renew")',
                    'div[role="dialog"] button:has-text("Confirm")',
                    'div[role="dialog"] button:has-text("续期")',
                    '[aria-modal="true"] button.btn-primary',
                    '[aria-modal="true"] button:has-text("Renew")',
                    '[aria-modal="true"] button:has-text("Confirm")',
                    '[aria-modal="true"] button:has-text("续期")',
                )
                clicked = False
                round_num = 0
                deadline = time.time() + 20
                while time.time() < deadline and not clicked:
                    round_num += 1
                    for sel in modal_selectors:
                        try:
                            loc = page.locator(sel).first
                            if loc.count() == 0 or not loc.is_visible(timeout=500):
                                continue
                            label = (loc.inner_text() or "").strip()
                            log(f"🖱️ 准备点击弹窗按钮 ({sel}): {label!r}")
                            if round_num == 1:
                                loc.click(timeout=5000)
                            elif round_num == 2:
                                _dismiss_ad_overlay()
                                loc.click(force=True, timeout=5000)
                            else:
                                _dismiss_ad_overlay()
                                loc.evaluate("el => el.click()")
                            log("✅ 已点击续期按钮")
                            clicked = True
                            break
                        except Exception as e:
                            first_line = str(e).splitlines()[0][:120]
                            log(f"⚠️ 点击尝试失败 (round={round_num}, {sel}): {first_line}")
                    if not clicked:
                        time.sleep(0.5)

                if not clicked:
                    try:
                        btn_texts = page.evaluate(
                            "() => Array.from(document.querySelectorAll('button'))"
                            ".filter(b => b.offsetParent !== null)"
                            ".map(b => (b.innerText || '').trim())"
                            ".filter(Boolean).slice(0, 15)"
                        )
                        dialog_cnt = page.locator('div[role="dialog"], [aria-modal="true"]').count()
                        log(f"⚠️ 未找到弹窗确认按钮 (dialog_count={dialog_cnt}, 可见按钮={btn_texts})")
                        page.screenshot(path="bot_modal_debug.png")
                    except Exception as e:
                        log(f"⚠️ 续期按钮诊断失败: {e}")

                if clicked:
                    modal_closed = False
                    for sec in range(1, 21):
                        time.sleep(1)
                        try:
                            dialog = page.locator('div[role="dialog"], [aria-modal="true"]')
                            if dialog.count() == 0 or not dialog.first.is_visible():
                                modal_closed = True
                                log(f"✅ 续期弹窗已关闭（{sec}s）")
                                break
                        except Exception:
                            modal_closed = True
                            break

                    if not modal_closed:
                        try:
                            dialog_txt = (page.locator('div[role="dialog"], [aria-modal="true"]').first.inner_text() or "").strip()
                            log(f"⚠️ 弹窗 20s 后仍未关闭，内容: {dialog_txt[:200]}")
                        except Exception:
                            pass

                try:
                    page.screenshot(path="bot_after_click.png")
                except Exception:
                    pass

                page.reload(wait_until="domcontentloaded", timeout=60000)
                log("⏳ 等待新的过期时间...")
                time.sleep(6)
                try:
                    page.locator('span.st-meta, button:has-text("Renew"), button:has-text("cooldown")').first.wait_for(
                        state="visible", timeout=15000
                    )
                except Exception:
                    pass

                new_page_text = get_body_text(page) + "\n" + get_page_source(page)
                new_expiry = get_expiry_from_dom(page) or extract_expiry_date(new_page_text)
                log(f"🔎 到期日期对比: 原={current_expiry} -> 新={new_expiry}")

                try:
                    page.screenshot(path="bot_after_reload.png")
                except Exception:
                    pass

                new_match = COOLDOWN_RE.search(new_page_text)
                if new_match:
                    new_countdown = new_match.group(1)
                    log(f"✅ 续期成功！新的倒计时: {new_countdown}")
                    if new_expiry:
                        log(f"📅 新的到期日期: {new_expiry}")
                    send_telegram_message(
                        format_notification(
                            "✅ 续期成功",
                            extra=f"⏱️ 可续期时间: {format_countdown(new_countdown)}后",
                            expiry_date=new_expiry or "（未获取到）",
                        )
                    )
                elif new_expiry and new_expiry != current_expiry:
                    log(f"✅ 续期成功，到期日期已更新为: {new_expiry}")
                    send_telegram_message(
                        format_notification(
                            "✅ 续期成功",
                            extra="到期日期已更新",
                            expiry_date=new_expiry,
                        )
                    )
                else:
                    log("⚠️ 续期结果未知，到期日期未变化，请手动检查")
                    send_telegram_message(
                        format_notification(
                            "⚠️ 续期可能未成功",
                            extra="请登录后台检查",
                            expiry_date=current_expiry or "（未获取到）",
                        )
                    )
                    return 1
            else:
                if countdown_text:
                    friendly = format_countdown(countdown_text)
                    log(f"⏳ 未到续期时间，倒计时: {countdown_text} ({friendly})")
                    send_telegram_message(
                        format_notification(
                            "⏳ 未到续期时间",
                            extra=f"⏱️ 可续期时间: {friendly}后",
                            expiry_date=current_expiry or "（未获取到）",
                        )
                    )
                else:
                    log("ℹ️ 未找到续期按钮或倒计时，状态未知")
                    send_telegram_message(
                        format_notification(
                            "⚠️ 续期状态未知",
                            extra="未找到续期按钮或倒计时，请手动检查",
                            expiry_date=current_expiry or "（未获取到）",
                        )
                    )
                    return 1

            log("🏁 脚本执行完毕")
            return 0
    except Exception as e:
        log(f"💥 运行异常: {e}")
        send_telegram_message(
            format_notification(
                "❌ 运行异常",
                error=_append_cf_error(str(e)[:200], cf_errors),
            )
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
