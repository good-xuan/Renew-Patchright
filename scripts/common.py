#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""共享工具模块：统一日志、脱敏、私有文件写入、代理配置、Telegram 通知、截图与 CF 调试日志。"""

import logging
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

BJ_TZ = ZoneInfo("Asia/Shanghai")
DEFAULT_PROXY_SERVER = "http://127.0.0.1:10809"
_TRUTHY = ("1", "true", "yes", "on")


class _BeijingFormatter(logging.Formatter):
    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:
        dt = datetime.fromtimestamp(record.created, tz=BJ_TZ)
        return dt.strftime(datefmt or "%Y-%m-%d %H:%M:%S %Z")


def get_logger(name: str = "renew") -> logging.Logger:
    """获取统一配置（北京时间 + stdout 实时输出）的 Logger。"""
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(_BeijingFormatter("[%(asctime)s] %(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


_LOGGER = get_logger("renew")


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in _TRUTHY


def now_str() -> str:
    return datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M:%S %Z")


def log(msg: str, level: int = logging.INFO) -> None:
    _LOGGER.log(level, msg)


def mask_email(email: str) -> str:
    if not email:
        return "未配置"
    if "@" not in email:
        return f"{email[:2]}****" if len(email) > 2 else "****"
    name, domain = email.split("@", 1)
    return f"{name[:2]}****{name[-2:]}@{domain}" if len(name) > 4 else f"{name}@{domain}"


def write_private_file(path: Path, content: str, mode: int = 0o600) -> None:
    """以原子方式写入文件并强制权限（默认 0600）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    tmp_path = Path(tmp_name)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            fp.write(content)
            fp.flush()
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def get_proxy_settings() -> tuple[bool, str]:
    is_proxy = env_bool("IS_PROXY", default=False)
    proxy_server = os.environ.get("PROXY_SERVER", "").strip() or DEFAULT_PROXY_SERVER
    return is_proxy, proxy_server


def get_active_proxy() -> str:
    is_proxy, proxy_server = get_proxy_settings()
    return proxy_server if (is_proxy and proxy_server) else ""


def send_tg(
    site: str,
    icon: str,
    status: str,
    detail: str = "",
    account: str = "",
    screenshot_path: str | None = None,
) -> bool:
    token = os.environ.get("TG_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TG_CHAT_ID", "").strip()
    if not token or not chat_id:
        log("⚠️ Telegram 未配置，跳过通知")
        return False

    lines = [f"🌐 {site} 通知", "", f"{icon} {status}"]
    if account:
        lines.append(f"👤 账号: {mask_email(account)}")
    lines.append(f"⏱ 时间: {now_str()}")
    if detail:
        lines.append(f"📝 {detail}")
    text = "\n".join(lines)

    tg_use_proxy = env_bool("TG_USE_PROXY", default=False)
    proxy_url = get_active_proxy() if tg_use_proxy else ""
    proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else None

    try:
        if screenshot_path and Path(screenshot_path).is_file():
            caption = text if len(text) <= 900 else text[:897] + "..."
            with open(screenshot_path, "rb") as fp:
                r = requests.post(
                    f"https://api.telegram.org/bot{token}/sendPhoto",
                    data={"chat_id": chat_id, "caption": caption},
                    files={"photo": ("result.png", fp, "image/png")},
                    proxies=proxies,
                    timeout=15,
                )
        else:
            r = requests.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={"chat_id": chat_id, "text": text},
                proxies=proxies,
                timeout=10,
            )
        r.raise_for_status()
        log("✅ Telegram 通知已发送")
        return True
    except Exception as e:
        safe_err = str(e).replace(token, "***")
        log(f"❌ Telegram 发送失败: {safe_err}", level=logging.ERROR)
        return False


def take_screenshot(page, prefix: str, name: str) -> str | None:
    if page is None:
        return None
    shot = str(Path(tempfile.gettempdir()) / f"{prefix}_{name}.png")
    try:
        page.screenshot(path=shot)
        return shot
    except Exception as e:
        log(f"⚠️ 截图失败: {e}", level=logging.WARNING)
        return None


def append_cf_error(detail: str, cf_errors: list[str] | None) -> str:
    if not cf_errors:
        return detail
    last_err = cf_errors[-1][:180]
    return f"{detail}\nCF: {last_err}" if detail else f"CF: {last_err}"


def notify_with_shot(
    site: str,
    prefix: str,
    icon: str,
    status: str,
    detail: str = "",
    account: str = "",
    page=None,
    cf_errors: list[str] | None = None,
    shot_name: str = "result",
    log_icon: str | None = None,
) -> bool:
    shown_icon = log_icon or icon
    log(f"{shown_icon} {status}" + (f" | {detail.replace(chr(10), ' ')}" if detail else ""))
    tg_detail = append_cf_error(detail, cf_errors)
    shot = take_screenshot(page, prefix, shot_name)
    sent = send_tg(site, icon, status, tg_detail, account=account, screenshot_path=shot)
    if shot:
        if sent:
            Path(shot).unlink(missing_ok=True)
        else:
            log(f"📎 截图已保留: {shot}")
    return sent


def get_current_url(page) -> str:
    try:
        return page.evaluate("() => window.location.href") or page.url
    except Exception:
        return page.url


def get_title(page) -> str:
    try:
        return page.title() or ""
    except Exception:
        return ""


def get_body_text(page) -> str:
    try:
        return page.evaluate("() => document.body ? document.body.innerText : ''") or ""
    except Exception:
        return ""


def attach_cf_debug_logs(page, errors: list[str]) -> None:
    """监听并缓存 Cloudflare Turnstile 网络层错误日志。"""
    def record(msg: str) -> None:
        log(f"🚫 {msg}", level=logging.WARNING)
        if len(errors) >= 20:
            errors.pop(0)
        errors.append(msg)

    def on_request_failed(req) -> None:
        if "cloudflare.com" in req.url or "turnstile" in req.url:
            record(f"CF 请求失败: {req.url} -> {req.failure}")

    def on_response(resp) -> None:
        if "cloudflare.com" in resp.url and resp.status >= 400:
            record(f"CF 响应异常: {resp.status} {resp.url}")

    page.on("requestfailed", on_request_failed)
    page.on("response", on_response)
