# Renew-Patchright

单仓库集中管理 5 个自动登录/续期任务，统一基于 **Patchright**（真实 Chrome + `xvfb-run` + `swiftshader-webgl` + 主世界 WebGL 渲染器伪装），同时支持 **GitHub Actions** 与 **本地 Debian 13** 两种部署方式。

## 目录结构

```text
.
├── .github/workflows/
│   ├── ci.yml              # push / PR 语法检查、工作流 YAML 校验与单元测试
│   ├── wispbyte.yml        # 每月 1/8/15/22/29 日 UTC 21:15（北京时间 05:15）
│   ├── bothosting.yml      # 每 3 天 UTC 21:35（北京时间 05:35）
│   ├── discord.yml         # 当前 cron 为 0 22 2 2 *（每年 2 月 2 日 UTC 22:00，如需定期运行请调整）
│   ├── katabump.yml        # 每 2 天 UTC 22:30（北京时间 06:30）
│   ├── lunes.yml           # 每月 1/8/15/22/29 日 UTC 22:50（北京时间 06:50）
│   └── keepalive.yml       # 每月 1 号 UTC 00:00 自动维护 .keepalive，防 60 天休眠
├── scripts/
│   ├── browser.py          # 共享 Patchright 启动器（WebGL 启用/伪装、主世界诊断、出口 IP、代理脱敏）
│   ├── common.py           # 共享工具（统一 logging、脱敏、0600 原子写入、代理读取、Telegram 通知、截图、CF 日志）
│   ├── turnstile.py        # 共享 Cloudflare Turnstile 检测、定位、点击与状态枚举（StrEnum）
│   └── start_xray_proxy.py # 本地 Xray 代理（vless/trojan/hy2/socks5/http + SHA-256 校验 + 0600 配置/日志）
├── tests/                  # 离线单元测试（unittest + mock）
├── wispbyte.py
├── bothosting.py
├── discord.py
├── katabump.py
├── lunes.py
├── requirements.txt
├── run_local.sh            # 本地 Debian 13 启动脚本（自动加载 .env 与启停 Xray）
├── .env.example            # 本地环境变量模板
└── DEBIAN13.md             # 本地 Debian 13 部署与 crontab 说明
```

> 注：`.keepalive` 会在 `keepalive.yml` 首次运行后自动生成，无需手动创建。

## 代理配置（按站点独立指定）

每个任务按以下优先级读取代理：
1. **站点专属 Secret**：`WISPBYTE_NODE_LINK` / `BOTHOSTING_NODE_LINK` / `DISCORD_NODE_LINK` / `KATABUMP_NODE_LINK` / `LUNES_NODE_LINK`
2. **全局默认 Secret**：`NODE_LINK`
3. 均留空则 **直连**

支持协议：`vless://`、`trojan://`、`hysteria2://`、`hy2://`、`http://`、`https://`、`socks5://`、`socks://`。日志中的带账密代理会自动脱敏。

## Secrets 与 Variables

| 名称 | 类型 | 用途 | 必填 |
| --- | --- | --- | --- |
| `WISPBYTE_EMAIL` / `WISPBYTE_PASSWORD` | Secret | Wispbyte 账号密码 | 是（Wispbyte） |
| `BOTHOSTING_EMAIL` / `BOTHOSTING_PASSWORD` | Secret | Bot-hosting 账号密码 | 是（Bot-hosting） |
| `DISCORD_EMAIL` / `DISCORD_PASSWORD` | Secret | Discord 账号（邮箱/手机号）密码 | 是（Discord） |
| `KATABUMP_EMAIL` / `KATABUMP_PASSWORD` | Secret | KataBump 账号密码 | 是（KataBump） |
| `LUNES_EMAIL` / `LUNES_PASSWORD` | Secret | Lunes 账号密码 | 是（Lunes） |
| `TG_BOT_TOKEN` / `TG_CHAT_ID` | Secret | Telegram 通知（默认直连发送） | 否 |
| `*_NODE_LINK` / `NODE_LINK` | Secret | 专属代理 / 全局默认代理 | 否 |
| `XRAY_VERSION` | Variable | 固定 Xray-core 版本（留空用 `releases/latest`） | 否 |
| `LUNES_LOGIN_URL` | Variable | 自定义 Lunes 登录地址（默认 `https://betadash.lunes.host/login`，兼容旧 `LOGIN_URL`） | 否 |
| `DISCORD_LOGIN_URL` | Variable | 自定义 Discord 登录地址（默认 `https://discord.com/login`） | 否 |
| `WEBGL_SPOOF` | Variable | 是否启用 WebGL 渲染器伪装（默认 `true`） | 否 |
| `TG_USE_PROXY` | Variable | Telegram 通知是否走节点代理（默认 `false` 直连） | 否 |
| `PRINT_EXIT_IP` | Variable | 启动时是否打印浏览器出口 IP（默认 `true`，设 `false` 可隐藏） | 否 |

## 部署方式

### 方式一：GitHub Actions
1. 将仓库文件推送到 GitHub。
2. 在 **Settings → Secrets and variables → Actions** 中按上表配置对应 Secrets 与 Variables。
3. 进入 **Actions** 页面，先手动触发一次 `workflow_dispatch` 验证运行。

> 全部工作流统一使用最新主版本：`actions/checkout@v7`、`actions/setup-python@v7`、`actions/upload-artifact@v7`，并配置 `concurrency` 并发控制。

### 方式二：本地 Debian 13
参考 [DEBIAN13.md](DEBIAN13.md) 安装依赖、复制 `.env.example` 为 `.env`，然后通过 `./run_local.sh <wispbyte|bothosting|katabump|lunes|discord|all>` 或 `crontab` 运行。

## 本地验证与测试

```bash
python3 -m compileall -q .
bash -n run_local.sh
python3 -m unittest discover -s tests -v
```
