# GitHub Daily Radar（GitHub 每日开源雷达）

[![Build and Push Docker Image](https://github.com/hengxin007/github-daily-radar/actions/workflows/docker-publish.yml/badge.svg)](https://github.com/hengxin007/github-daily-radar/actions/workflows/docker-publish.yml)
[![Docker Pulls](https://img.shields.io/docker/pulls/hengxin007/github-daily-radar)](https://hub.docker.com/r/hengxin007/github-daily-radar)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/hengxin007/github-daily-radar/blob/main/LICENSE)

一套开箱即用、可长期无人值守运行在 Linux VPS 上的 **GitHub 每日开源观察自动化系统**。每天早上 **09:30（北京时间，可自定义）** 自动向你的微信（PC 端 / 手机端直收）或 QQ 推送三件套：

1. **GitHub 日榜简报高清图**（1920px 宽，Top 10 排名皇冠徽章、中文一句话摘要、今日增长、累计 Star / Fork）
2. **社区精选高清图**（自动从 Hacker News / Reddit 公开讨论中挖掘 10 个未登官方日榜的潜力开源项目，带彩色来源标签与近 7 日防重）
3. **带可点击链接的详细 PDF 报告**（含 GitHub 仓库链接、HN/Reddit 原帖讨论链接、高赞评论中文摘录、SQLite 跨日 Star 追踪与使用注意事项）

> 默认采用 **纯爬虫 + 免费机翻（0 LLM 费用）** 即可直接跑通全套出图与推送；随时在 `.env` 里开启 `LLM_ENABLED=true` 并填入任意 OpenAI 兼容 API（如 DeepSeek / Gemini / Groq / 各类中转站）即可一键升级为深度中文研报。

---

## 效果预览

### 1. GitHub 日榜简报（1920px 高清视觉卡片）
![GitHub 日榜简报预览](https://raw.githubusercontent.com/hengxin007/github-daily-radar/main/docs/assets/preview-daily.jpg)

### 2. 社区精选（Hacker News & Reddit 潜力项目）
![社区精选预览](https://raw.githubusercontent.com/hengxin007/github-daily-radar/main/docs/assets/preview-community.jpg)

---

## 核心特性

- **零大模型费用即可运行**：默认纯爬虫 + SQLite 缓存的免费英译中 + 技术词表修正，0 API 成本；同时原生支持 `LLM_ENABLED=true` 升级深度研报（API 失败时自动降级，不漏推）。
- **多源互补 + 社区评论反查**：抓取 GitHub Trending 日榜的同时，自动扫描 Hacker News（首页 & Show HN）与 Reddit 技术板块，并为上榜项目反查 HN/Reddit 真实社区讨论与高赞热评。
- **跨日 Star 追踪与防重**：本地 SQLite 持续记录每日快照，自动计算社区精选项目的真实跨日 Star 增量，并自动排除官方日榜及近 7 日已推送的重复项目。
- **原生多架构镜像，即拉即用**：Docker Hub 官方同步构建 `linux/amd64` 与 `linux/arm64` 双架构镜像，内置 Noto Sans CJK 中文字体与 Playwright Chromium，宿主机零依赖。
- **微信 / QQ 多通道可插拔**：首选「企业微信自建应用 + 微信插件」（使用个人微信原生兼容的 `text` + `image` + `file` 格式，PC/手机个人微信直收、零封号风险），同时内置 OneBot v11 (NapCat QQ) 与 PushPlus 扩展口。
- **专为“放服务器一年不管”设计**：内置日志轮转、成品过期清理、SQLite 自动裁剪与月度 `VACUUM`、`/tmp` 内存盘与内存上限防护，常驻运行无爆盘风险。

---

## 快速部署（Docker Pull 一键开箱）

镜像地址：`hengxin007/github-daily-radar:latest`（支持 `amd64` / `arm64`）

```bash
docker pull hengxin007/github-daily-radar:latest
```

### 方式一：Docker Compose 部署（推荐，无需拉取源码）

在你的 Linux VPS（如 Debian 12 / Ubuntu）上执行：

```bash
mkdir -p /opt/github-daily-radar && cd /opt/github-daily-radar

# 下载配置文件
curl -fsSLO https://raw.githubusercontent.com/hengxin007/github-daily-radar/main/docker-compose.yml
curl -fsSLO https://raw.githubusercontent.com/hengxin007/github-daily-radar/main/config.yaml
curl -fsSL https://raw.githubusercontent.com/hengxin007/github-daily-radar/main/.env.example -o .env

# 编辑 .env 填入推送配置（见下方 3 分钟企业微信配置指南）
nano .env

# 拉取预构建镜像
docker compose pull
```

### 首次上线三步验证

```bash
# 1) 5 秒验证微信推送通道与可信 IP 是否生效
docker compose run --rm github-radar --test-notify

# 2) 仅本地采集+出图干跑（不推送，成品输出到 ./data/output/YYYY-MM-DD/）
docker compose run --rm github-radar --dry-run

# 3) 立即完整跑一遍并把 2 张高清图 + PDF 推到微信
docker compose run --rm github-radar --now
```

确认收到后，启动后台常驻调度（默认每天北京时间 **09:20** 采集渲染，**09:30** 准点推送）：

```bash
docker compose up -d
docker compose logs -f
```

### 日常更新镜像

```bash
cd /opt/github-daily-radar
docker compose pull && docker compose up -d
```

---

## 3 分钟配置「企业微信自建应用 + 微信插件」（PC 个人微信直收）

> 个人可免费注册（无需营业执照），零封号风险、无需挂机。配置完成后不需要装企业微信客户端，直接在**个人微信（PC 端 / 手机端）**里每天 09:30 收高清图和 PDF 附件。

1. **免费注册企业微信**：打开 [work.weixin.qq.com](https://work.weixin.qq.com/)，用个人微信扫码创建一个个人团队（名称任填）。
2. **获取 `WECOM_CORP_ID`**：进入管理后台「我的企业」→ 最底部「企业 ID」。
3. **创建自建应用**：
   - 进入「应用管理」→「自建」→「创建应用」（名称填 `GitHub开源雷达`，可见范围选你自己）。
   - 记录应用详情页的 **`AgentId`**（填 `WECOM_AGENT_ID`）和 **`Secret`**（填 `WECOM_SECRET`）。
4. **添加企业可信 IP（必做）**：
   - 在应用详情页最下方找到「企业可信 IP」→ 填入你 VPS 的公网 IPv4 地址（在 VPS 上运行 `curl -4 ifconfig.me` 获取）。
5. **开启「微信插件」让个人微信直接收消息**：
   - 进入「我的企业」→ 左侧最下方「微信插件」→ 用个人微信扫描邀请关注二维码。
   - 关注后，你在 PC 微信和手机微信里即可直接接收 1 条文本简报 + 2 张高清图 + 1 份可点击 PDF。

---

## 环境变量说明（`.env`）

| 变量名 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `TZ` | `Asia/Shanghai` | 容器与调度时区 |
| `COLLECT_TIME` | `09:20` | 每日自动采集、分析与渲染时间（`HH:MM`） |
| `PUSH_TIME` | `09:30` | 每日准点推送时间（`HH:MM`） |
| `GITHUB_TOKEN` | *(空)* | **强烈建议填写**免费只读 GitHub PAT，将 API 限额从 60 次/h 提升至 5000 次/h |
| `LLM_ENABLED` | `false` | 设为 `true` 开启 OpenAI 兼容大模型深度中文研报模式 |
| `LLM_BASE_URL` | `https://api.deepseek.com/v1` | 任意 OpenAI 兼容接口地址（DeepSeek / Gemini / Groq / OpenRouter / 中转站） |
| `LLM_API_KEY` | *(空)* | 大模型 API Key（仅 `LLM_ENABLED=true` 时需要） |
| `LLM_MODEL` | `deepseek-chat` | 模型名称 |
| `FREE_TRANSLATE_ENABLED` | `true` | 未开 LLM 时是否启用免费英译中 |
| `NOTIFIERS` | `wecom` | 启用的推送通道，可多选逗号分隔：`wecom`、`onebot`、`pushplus` |
| `WECOM_CORP_ID` | *(空)* | 企业微信企业 ID |
| `WECOM_AGENT_ID` | *(空)* | 企业微信自建应用 AgentId |
| `WECOM_SECRET` | *(空)* | 企业微信自建应用 Secret |
| `WECOM_TO_USER` | `@all` | 接收人（`@all` 表示应用可见范围内全体） |
| `ONEBOT_HTTP_URL` | *(空)* | 可选：NapCat / OneBot v11 HTTP 地址（如 `http://host:3000`） |
| `ONEBOT_ACCESS_TOKEN` | *(空)* | 可选：OneBot Bearer Token |
| `ONEBOT_TARGET_TYPE` | `private` | 可选：`private`（私聊）或 `group`（群聊） |
| `ONEBOT_TARGET_ID` | *(空)* | 可选：接收消息的 QQ 号或 QQ 群号 |
| `PUSHPLUS_TOKEN` | *(空)* | 可选：PushPlus Token（纯图文摘要，不支持 PDF 附件） |
| `RETENTION_DAYS` | `30` | 宿主机 `./data/output/` 每日成品保留天数，超期自动删除 |

更细粒度的榜单语言过滤、Reddit 关注的 Subreddit 列表、防重天数与图片格式，可直接修改同目录下的 [`config.yaml`](https://github.com/hengxin007/github-daily-radar/blob/main/config.yaml)（修改后无需重新构建镜像）。

---

## 长期无人值守资源占用保障（365 天封顶核算）

| 资源项 | 自动维护策略 | 1 年稳态上限 |
| :--- | :--- | :--- |
| Docker 容器日志 | `json-file` 自动轮转（`max-size: 10m`, `max-file: 3`） | **≤ 30 MB** |
| 每日成品归档（`data/output/`） | 每次运行自动清理超过 `RETENTION_DAYS`（默认 30 天）的旧目录 | **≈ 65 MB** |
| SQLite 数据库（`data/history.db`） | 自动淘汰 60 天前旧翻译缓存、365 天前旧快照，并每月 1 日自动 `VACUUM` | **< 5 MB** |
| Chromium 临时文件（`/tmp`） | 挂载 `tmpfs: /tmp:size=256m`，不写宿主机磁盘 | **0 宿主机占用** |
| 内存与僵尸进程 | 空闲仅跑轻量 Python 调度器；Chromium 每日仅存活 ~5 秒；配 `init: true` + `mem_limit: 1g` | **空闲 ~40 MB，峰值 ~300 MB** |

---

## 本地源码开发 / 手动构建

```bash
git clone https://github.com/hengxin007/github-daily-radar.git
cd github-daily-radar
cp .env.example .env

# 使用 Docker 本地构建运行
docker build -t hengxin007/github-daily-radar:latest .
docker compose run --rm github-radar --dry-run

# 或使用 uv / Python 3.11+ 本地调试
uv venv --python 3.12
uv pip install -e .
playwright install chromium
github-radar --dry-run
```

## License

[MIT License](https://github.com/hengxin007/github-daily-radar/blob/main/LICENSE)
