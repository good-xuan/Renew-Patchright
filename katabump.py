#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import sys
import time

from scripts.browser import mask_proxy, open_browser_page
from scripts.common import (
    append_cf_error as _append_cf_error,
    attach_cf_debug_logs,
    get_active_proxy,
    get_current_url,
    get_title,
    log,
    send_tg,
)
from scripts.turnstile import (
    TURNSTILE_REASON_MAP,
    TurnstileStatus,
    click_captcha_box,
    get_captcha_box,
    is_turnstile_load_error,
    solve_turnstile,
    turnstile_exists,
)

# ===== 配置 =====
SITE = "katabump"
EMAIL = os.environ.get("KATABUMP_EMAIL", "").strip()
PASSWORD = os.environ.get("KATABUMP_PASSWORD", "")

BASE_URL = "https://dashboard.katabump.com"

# ===== 页面提示过滤关键词 =====
_IGNORED_ALERT_KEYWORDS = (
    "changing the server type",
    "更改服务器类型",
    "修改服务器类型",
    "reset your startup command",
    "启动命令和环境变量将重置",
)

_CANT_RENEW_KEYWORDS = (
    "can't renew",
    "cannot renew",
    "unable",
    "not yet",
    "未到",
    "还不能续期",
    "无法续期",
    "不能续期",
    "暂不能续期",
    "暂时无法续期",
)

_RENEWED_KEYWORDS = (
    "renewed",
    "success",
    "extended",
    "成功",
    "已续期",
)

# ===== 页面注入脚本 =====
_EXPAND_TS_JS = """
() => {
    const ts = document.querySelector('input[name="cf-turnstile-response"]');
    if (!ts) return 'no-turnstile';
    let el = ts;
    for (let i = 0; i < 20 && (el = el.parentElement); i++) {
        const s = getComputedStyle(el);
        if ([s.overflow, s.overflowX, s.overflowY].includes('hidden')) {
            el.style.overflow = 'visible';
        }
        el.style.minWidth = 'max-content';
    }
    document.querySelectorAll('iframe[src*="challenges.cloudflare.com"]').forEach(f => {
        Object.assign(f.style, {
            width: '300px', height: '65px', minWidth: '300px',
            visibility: 'visible', opacity: '1'
        });
    });
    return 'done';
}
"""


def send_tg_message(status_icon: str, status_text: str, detail: str = "") -> None:
    send_tg(SITE, status_icon, status_text, detail=detail, account=EMAIL)


def save_screenshot(page, path: str) -> None:
    try:
        page.screenshot(path=path)
    except Exception as e:
        log(f"⚠️ 截图失败 ({path}): {e}")


def js_fill_input(page, selector: str, text: str) -> None:
    page.evaluate(
        """([sel, val]) => {
            const el = document.querySelector(sel);
            if (!el) return;
            const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set;
            setter ? setter.call(el, val) : (el.value = val);
            el.dispatchEvent(new Event('input', { bubbles: true }));
            el.dispatchEvent(new Event('change', { bubbles: true }));
        }""",
        [selector, text],
    )


def _normalize_alert(text: str) -> str:
    return " ".join((text or "").split())


def _is_ignored_alert(text: str) -> bool:
    low = text.lower()
    return any(kw in low for kw in _IGNORED_ALERT_KEYWORDS)


def _read_alerts(page) -> list[str]:
    try:
        raw = page.evaluate("""() =>
            Array.from(document.querySelectorAll('div.alert'))
                .filter(el => {
                    const s = getComputedStyle(el);
                    if (s.display === 'none' || s.visibility === 'hidden' || parseFloat(s.opacity) === 0) {
                        return false;
                    }
                    return el.getClientRects().length > 0;
                })
                .map(el => (el.innerText || '').trim())
                .filter(Boolean)
        """) or []
    except Exception:
        return []

    alerts = []
    for txt in raw:
        norm = _normalize_alert(txt)
        if norm and not _is_ignored_alert(norm):
            alerts.append(norm)
    return alerts


def _filter_new_alerts(cur_alerts: list[str], before_alerts: set[str]) -> list[str]:
    return [a for a in cur_alerts if a not in before_alerts]


def _is_logged_in(page) -> bool:
    cur_url = get_current_url(page).split("?")[0].lower()
    title = get_title(page).lower()
    return cur_url.startswith(f"{BASE_URL.lower()}/dashboard") or "dashboard | katabump" in title


def handle_turnstile(page) -> TurnstileStatus:
    return solve_turnstile(
        page,
        detect_timeout=0,
        absent_status=None,
        render_timeout=12,
        render_check_after=2,
        max_clicks=6,
        max_click_loops=12,
        pre_wait_sec=2,
        expand_js=_EXPAND_TS_JS,
        search_parent=True,
    )


# ===== 登录流程 =====
def _wait_for_login_form_through_cf(page) -> bool:
    log("⏳ 等待 Cloudflare 验证通过...")
    last_click_at = 0.0
    cf_clicks = 0

    for i in range(1, 31):
        try:
            src = (page.content() or "").lower()
        except Exception:
            src = ""
        if 'name="email"' in src or 'type="email"' in src:
            log(f"✅ Cloudflare 验证已通过（{i}s）")
            return True

        now = time.monotonic()
        if i >= 5 and cf_clicks < 3 and (now - last_click_at) >= 8:
            box, source = get_captcha_box(page, scroll=True, search_parent=True)
            if box:
                cf_clicks += 1
                last_click_at = now
                click_captcha_box(page, box, source, f"第 {cf_clicks} 次点击整页 CF 验证")

        time.sleep(1)

    log("⚠️ Cloudflare 验证可能未通过，继续尝试...")
    return False


def login(page, cf_errors: list[str]) -> tuple[bool, str]:
    login_url = f"{BASE_URL}/auth/login"
    log(f"🌐 打开登录页面: {login_url}")
    try:
        page.goto(login_url, wait_until="domcontentloaded", timeout=60000)
    except Exception as e:
        log(f"❌ 打开登录页失败: {e}")
        save_screenshot(page, "login_load_fail.png")
        return False, _append_cf_error(f"打开登录页失败: {str(e)[:120]}", cf_errors)

    time.sleep(3)

    max_form_attempts = 2
    for form_attempt in range(1, max_form_attempts + 1):
        if form_attempt > 1:
            log(f"🔄 刷新登录页并重试（第 {form_attempt}/{max_form_attempts} 次）...")
            try:
                page.reload(wait_until="domcontentloaded", timeout=60000)
            except Exception as e:
                log(f"❌ 刷新登录页失败: {e}")
                return False, _append_cf_error(f"刷新登录页失败: {str(e)[:120]}", cf_errors)
            time.sleep(3)

        _wait_for_login_form_through_cf(page)

        email_loc = page.locator('input[type="email"], input[name="email"]').first
        try:
            email_loc.wait_for(state="visible", timeout=15000)
        except Exception:
            log(f"❌ 页面未加载出登录表单 (URL: {get_current_url(page)}, Title: {get_title(page)})")
            save_screenshot(page, "login_load_fail.png")
            return False, _append_cf_error(f"未加载登录表单 (Title: {get_title(page)})", cf_errors)

        try:
            btns = page.locator("button")
            for i in range(btns.count()):
                btn = btns.nth(i)
                try:
                    if btn.is_visible() and (btn.inner_text() or "").strip().lower() in (
                        "accept", "accept all", "accept cookies", "i accept"
                    ):
                        btn.click()
                        time.sleep(0.5)
                        break
                except Exception:
                    continue
        except Exception:
            pass

        log("📧 填写账号密码...")
        js_fill_input(page, 'input[type="email"], input[name="email"]', EMAIL)
        time.sleep(1)
        js_fill_input(page, 'input[type="password"], input[name="password"]', PASSWORD)
        time.sleep(3)

        log("⏳ 等待 Turnstile 验证框出现...")
        ts_found = False
        ts_load_err = False
        for i in range(1, 11):
            if is_turnstile_load_error(page):
                ts_load_err = True
                log(f"❌ 第 {i}s 检测到 Turnstile 无法加载")
                break
            if turnstile_exists(page):
                ts_found = True
                log(f"✅ 检测到 Turnstile（{i}s）")
                break
            time.sleep(1)

        if ts_load_err:
            if form_attempt < max_form_attempts:
                continue
            save_screenshot(page, "login_turnstile_fail.png")
            return False, _append_cf_error("Turnstile 加载失败/被拦截", cf_errors)

        if ts_found:
            ts_status = handle_turnstile(page)
            if ts_status != TurnstileStatus.OK:
                if ts_status in (TurnstileStatus.LOAD_ERROR, TurnstileStatus.NOT_RENDERED) and form_attempt < max_form_attempts:
                    continue
                reason = TURNSTILE_REASON_MAP.get(ts_status, "Turnstile 验证失败")
                log(f"❌ 登录界面的 {reason}")
                save_screenshot(page, "login_turnstile_fail.png")
                return False, _append_cf_error(reason, cf_errors)
        else:
            log("ℹ️ 未检测到 Turnstile")

        log("🖱️ 敲击回车提交表单...")
        pass_loc = page.locator('input[name="password"], input[type="password"]').first
        pass_loc.press("Enter")

        log("⏳ 等待登录跳转...")
        for _ in range(15):
            time.sleep(1)
            if _is_logged_in(page):
                log(f"✅ 登录成功！(URL: {get_current_url(page)}, Title: {get_title(page)})")
                return True, ""

        cur_url = get_current_url(page)
        cur_title = get_title(page)
        log(f"❌ 登录失败，页面未跳转。(URL: {cur_url}, Title: {cur_title})")
        save_screenshot(page, "login_failed.png")
        return False, _append_cf_error(f"页面未跳转 (Title: {cur_title})", cf_errors)

    return False, _append_cf_error("登录失败", cf_errors)


# ===== 自动续期流程 =====
def _goto_server_detail(page) -> str:  # "ok" | "wait" | "fail"
    log("🖥️ 正在进入服务器续期页...")
    time.sleep(5)

    for alert_text in _read_alerts(page):
        if any(kw in alert_text.lower() for kw in _CANT_RENEW_KEYWORDS):
            log(f"ℹ️ 页面顶部提示: {alert_text}")
            send_tg_message("ℹ️", "未到续期时间", alert_text)
            return "wait"

    selectors = (
        'a[href*="/servers/edit?id="]',
        'td a[href*="/servers/edit"]',
        'table a[href*="/servers/edit"]',
        'table td a',
    )
    see_link = None
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            loc.wait_for(state="visible", timeout=8000)
            see_link = loc
            log(f"✅ 通过选择器找到链接: {sel}")
            break
        except Exception:
            continue

    if see_link is None:
        log("⚠️ 选择器未命中，尝试文本匹配...")
        try:
            links = page.locator("a")
            for i in range(links.count()):
                a = links.nth(i)
                try:
                    if a.is_visible() and (a.inner_text() or "").strip().lower() in ("see", "查看"):
                        see_link = a
                        log("✅ 通过文本 'See/查看' 找到链接")
                        break
                except Exception:
                    continue
        except Exception:
            pass

    if see_link is None:
        log(f"❌ 未找到 'See' 链接 (URL: {get_current_url(page)}, Title: {get_title(page)})")
        save_screenshot(page, "servers_page_fail.png")
        return "fail"

    log("🖱️ 点击 'See' 进入服务器详情页...")
    see_link.click()
    time.sleep(5)
    log(f"📄 当前页面: {get_current_url(page)}")
    return "ok"


def _open_renew_modal(page) -> bool:
    log("🔄 查找 Renew 按钮...")
    btn_selectors = (
        'button[data-bs-target="#renew-modal"]',
        'button.btn.btn-outline-primary',
    )
    renew_btn = None
    for sel in btn_selectors:
        try:
            loc = page.locator(sel).first
            loc.wait_for(state="visible", timeout=10000)
            renew_btn = loc
            break
        except Exception:
            continue

    if renew_btn is None:
        log("❌ 未找到 Renew 按钮")
        return False

    try:
        renew_btn.evaluate("el => el.scrollIntoView({ behavior: 'smooth', block: 'center' })")
    except Exception:
        pass
    time.sleep(0.8)
    renew_btn.click()
    log("🖱️ 已点击 Renew 按钮，等待确认框...")
    time.sleep(3)

    try:
        page.locator("div.modal.show").first.wait_for(state="visible", timeout=5000)
        log("✅ Renew 模态框已弹出")
        return True
    except Exception:
        log("⚠️ 模态框未弹出")
        save_screenshot(page, "renew_modal_fail.png")
        return False


def _submit_renew(
    page,
    timeout: int = 60,
    before_alerts: set[str] | None = None,
) -> tuple[bool, list[str]]:
    baseline = before_alerts if before_alerts is not None else set(_read_alerts(page))

    log("🖱️ 点击模态框中的 Renew 按钮...")
    try:
        submit = page.locator("div.modal.show button.btn.btn-primary").first
        submit.wait_for(state="visible", timeout=10000)
        if "verifying" not in (submit.inner_text() or "").lower():
            submit.click()
        else:
            log("⏳ 按钮已在验证中，跳过重复点击...")
    except Exception:
        page.evaluate("""() => {
            const m = document.querySelector('div.modal.show');
            if (!m) return;
            for (const b of m.querySelectorAll('button')) {
                const t = (b.textContent || '').trim().toLowerCase();
                if (/renew|续期/.test(t) && !t.includes('verifying')) {
                    b.click();
                    break;
                }
            }
        }""")

    log(f"⏳ 等待验证与提交完成（最多 {timeout}s）...")
    last_btn_text = ""
    ts_hint_shown = False
    for i in range(1, timeout + 1):
        time.sleep(1)

        new_alerts = _filter_new_alerts(_read_alerts(page), baseline)
        if new_alerts:
            log(f"✅ 检测到页面提示（{i}s）")
            return True, new_alerts

        try:
            modal_open = bool(page.evaluate("() => document.querySelector('div.modal.show') !== null"))
        except Exception:
            modal_open = True
        if not modal_open:
            log(f"✅ Renew 模态框已关闭（{i}s），等待结果提示...")
            time.sleep(3)
            return True, _filter_new_alerts(_read_alerts(page), baseline)

        if i >= 5 and not ts_hint_shown:
            try:
                has_modal_ts = bool(page.evaluate("""() => {
                    const m = document.querySelector('div.modal.show');
                    return !!(m && m.querySelector('iframe[src*="challenges.cloudflare.com"]'));
                }"""))
                if has_modal_ts:
                    log("ℹ️ 检测到模态框内存在 Turnstile iframe，等待其完成验证...")
                    ts_hint_shown = True
            except Exception:
                pass

        try:
            cur_text = page.evaluate("""() => {
                const b = document.querySelector('div.modal.show button.btn.btn-primary');
                return b ? (b.textContent || '').trim() : '';
            }""") or ""
        except Exception:
            cur_text = ""
        if cur_text and (cur_text != last_btn_text or i % 5 == 0):
            log(f"   [{i}s] 按钮状态: {cur_text}")
            last_btn_text = cur_text

    log("⚠️ 等待超时，模态框仍未关闭")
    return False, []


def _check_renew_result(
    page,
    before_alerts: set[str] | None = None,
    detected_alerts: list[str] | None = None,
) -> None:
    log("📋 检查续期结果...")
    baseline = before_alerts or set()
    alerts = detected_alerts if detected_alerts else _filter_new_alerts(_read_alerts(page), baseline)
    if not alerts:
        time.sleep(3)
        alerts = _filter_new_alerts(_read_alerts(page), baseline)

    if alerts:
        alert_text = " | ".join(alerts)
        log(f"📩 有效页面提示: {alert_text}")
        low = alert_text.lower()
        if any(kw in low for kw in _CANT_RENEW_KEYWORDS):
            send_tg_message("⏳", "未到续期时间", alert_text)
        elif any(kw in low for kw in _RENEWED_KEYWORDS):
            send_tg_message("✅", "续期成功", alert_text)
        else:
            send_tg_message("ℹ️", "续期操作已执行", alert_text)
    else:
        log("ℹ️ 未检测到续期相关的有效提示框（已保存截图 renew_result_check.png）")
        save_screenshot(page, "renew_result_check.png")
        send_tg_message("ℹ️", "续期操作已执行", "未检测到明确提示")


def renew_server(page) -> bool:
    log("#" * 25 + "\n  开始自动续期流程\n" + "#" * 25)
    status = _goto_server_detail(page)
    if status == "wait":
        return True
    if status != "ok":
        send_tg_message("❌", "续期失败", "未找到服务器详情入口")
        return False
    if not _open_renew_modal(page):
        send_tg_message("❌", "续期失败", "未能打开续期确认弹窗")
        return False
    before_alerts = set(_read_alerts(page))
    submitted, new_alerts = _submit_renew(page, timeout=60, before_alerts=before_alerts)
    _check_renew_result(page, before_alerts=before_alerts, detected_alerts=new_alerts)
    return submitted


# ===== 入口 =====
def main() -> int:
    log("#" * 25 + "\n   katabump 自动登录续期\n" + "#" * 25)
    if not EMAIL or not PASSWORD:
        log("❌ 未设置 KATABUMP_EMAIL 或 KATABUMP_PASSWORD 环境变量。")
        return 1

    proxy_url = get_active_proxy()
    if proxy_url:
        log(f"🔗 挂载代理: {mask_proxy(proxy_url)}")
    else:
        log("🌐 未使用代理，直连访问")

    log("🚀 启动 Patchright (channel=chrome)...")
    cf_errors: list[str] = []
    try:
        with open_browser_page(proxy_url=proxy_url) as (_, page):
            attach_cf_debug_logs(page, cf_errors)

            ok, reason = login(page, cf_errors)
            if ok:
                renew_ok = renew_server(page)
                log("🧹 任务结束，正在关闭浏览器...")
                exit_code = 0 if renew_ok else 1
            else:
                log("❌ 登录失败，终止后续续期操作。")
                send_tg_message("❌", "登录失败", reason or "未知")
                log("🧹 任务结束，正在关闭浏览器...")
                exit_code = 1
    except Exception as e:
        log(f"💥 运行异常: {e}")
        send_tg_message("❌", "运行异常", _append_cf_error(str(e)[:200], cf_errors))
        return 1

    log("✅ 脚本执行完毕。")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
