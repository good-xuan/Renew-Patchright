#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""共享的 Patchright 浏览器启动器（含 WebGL 启用、渲染器伪装、诊断与代理脱敏）。"""

import os
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import SplitResult, unquote, urlsplit

from patchright.sync_api import sync_playwright
from scripts.common import env_bool, log

_WEBGL_SPOOF_JS = r"""
(() => {
  const VENDOR = "Google Inc. (Intel)";
  const RENDERER = "ANGLE (Intel, Mesa Intel(R) UHD Graphics 620 (KBL GT2), OpenGL 4.6)";

  const patchProto = (proto) => {
    if (!proto || !proto.getParameter) return;
    const orig = proto.getParameter;
    const patched = function (param) {
      if (param === 37445) return VENDOR;    // UNMASKED_VENDOR_WEBGL
      if (param === 37446) return RENDERER;  // UNMASKED_RENDERER_WEBGL
      return orig.call(this, param);
    };
    Object.defineProperty(patched, "toString", {
      value: () => orig.toString(),
    });
    proto.getParameter = patched;
  };

  if (typeof WebGLRenderingContext !== "undefined") patchProto(WebGLRenderingContext.prototype);
  if (typeof WebGL2RenderingContext !== "undefined") patchProto(WebGL2RenderingContext.prototype);
})();
"""

_DIAG_JS = r"""
() => {
  const info = {
    webdriver: navigator.webdriver,
    vendor: null,
    renderer: null,
    tz: Intl.DateTimeFormat().resolvedOptions().timeZone,
  };
  try {
    const c = document.createElement("canvas");
    const gl = c.getContext("webgl2") || c.getContext("webgl");
    if (gl) {
      const ext = gl.getExtension("WEBGL_debug_renderer_info");
      info.vendor = ext ? gl.getParameter(ext.UNMASKED_VENDOR_WEBGL) : gl.getParameter(gl.VENDOR);
      info.renderer = ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER);
    } else {
      info.renderer = "NO_WEBGL";
    }
  } catch (e) {
    info.renderer = "ERR:" + e.message;
  }
  return info;
}
"""


def _format_netloc(parsed: SplitResult) -> str:
    host = parsed.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"{host}:{parsed.port}" if parsed.port else host


def mask_proxy(proxy_url: str) -> str:
    """脱敏代理 URL 中的用户名与密码，防止日志泄露凭据。"""
    raw = (proxy_url or "").strip()
    if not raw:
        return ""
    parsed = urlsplit(raw)
    if parsed.username is not None or parsed.password is not None:
        return f"{parsed.scheme}://***@{_format_netloc(parsed)}"
    return raw


def build_proxy_config(proxy_url: str) -> dict[str, str] | None:
    """将 proxy URL 解析为 Patchright/Playwright proxy 字典。"""
    raw = (proxy_url or "").strip()
    if not raw:
        return None
    parsed = urlsplit(raw)
    if parsed.scheme and (parsed.username is not None or parsed.password is not None):
        proxy: dict[str, str] = {"server": f"{parsed.scheme}://{_format_netloc(parsed)}"}
        if parsed.username is not None:
            proxy["username"] = unquote(parsed.username)
        if parsed.password is not None:
            proxy["password"] = unquote(parsed.password)
        return proxy
    return {"server": raw}


def _resolve_profile_dir(profile_dir: str | Path | None) -> tuple[Path, bool]:
    """返回 (profile 目录路径, 退出时是否需要自动清理)。"""
    if profile_dir is not None:
        return Path(profile_dir), False
    env_profile = os.environ.get("PROFILE_DIR", "").strip()
    if env_profile:
        return Path(env_profile), False
    return Path(tempfile.mkdtemp(prefix="patchright_profile_")), True


def _print_diag(page: Any) -> None:
    """在主世界读取真实可见的 WebGL / webdriver / 时区诊断信息。"""
    try:
        # Patchright 的 page.evaluate 默认在隔离世界运行，检测 add_init_script 效果必须传 isolated_context=False
        diag = page.evaluate(_DIAG_JS, isolated_context=False)
        log(
            f"[diag] webdriver={diag['webdriver']} | tz={diag['tz']} | "
            f"webgl={diag['vendor']} / {diag['renderer']}"
        )
    except Exception as e:
        log(f"[diag] WebGL 诊断失败: {e}")


@contextmanager
def open_browser_page(
    proxy_url: str = "",
    profile_dir: str | Path | None = None,
    default_timeout_ms: int = 30_000,
) -> Iterator[tuple[Any, Any]]:
    target_dir, is_temp = _resolve_profile_dir(profile_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    webgl_spoof = env_bool("WEBGL_SPOOF", default=True)
    print_exit_ip = env_bool("PRINT_EXIT_IP", default=True)

    launch_kwargs: dict[str, Any] = {
        "user_data_dir": str(target_dir),
        "channel": "chrome",
        "headless": False,
        "no_viewport": True,
        "args": [
            "--use-gl=angle",
            "--use-angle=swiftshader-webgl",
            "--enable-unsafe-swiftshader",
            "--enable-webgl",
        ],
    }

    proxy_cfg = build_proxy_config(proxy_url)
    if proxy_cfg:
        launch_kwargs["proxy"] = proxy_cfg

    try:
        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(**launch_kwargs)
            try:
                if webgl_spoof:
                    context.add_init_script(_WEBGL_SPOOF_JS)
                page = context.pages[0] if context.pages else context.new_page()
                page.set_default_timeout(default_timeout_ms)

                diag_done = False
                if print_exit_ip:
                    try:
                        page.goto("https://api.ip.sb/ip", wait_until="domcontentloaded", timeout=15_000)
                        exit_ip = (page.inner_text("body") or "").strip()
                        log(f"[diag] 出口 IP: {exit_ip}")
                        _print_diag(page)
                        diag_done = True
                    except Exception as e:
                        log(f"[diag] 获取出口 IP 失败: {e}")

                if not diag_done:
                    try:
                        page.goto("about:blank")
                    except Exception:
                        pass
                    _print_diag(page)

                yield context, page
            finally:
                context.close()
    finally:
        if is_temp:
            shutil.rmtree(target_dir, ignore_errors=True)
