<div align="center">

<h1>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/hero-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/hero-light.svg" />
  <img alt="DouyinLiveHub" src="docs/assets/hero-dark.svg" width="100%" />
</picture>
</h1>

<br />

**面向个人学习研究与自托管的抖音直播公开互动记录站**
基于 Python、Flask、Socket.IO、Protobuf 与 MySQL 8，通过 Docker Compose 启动，将多直播间的公开弹幕、礼物、点赞与场次数据持久化到本地并在 Web 端实时回溯分析。

<p>
  <a href="https://github.com/lln556/DouyinLiveHub/releases"><img src="https://img.shields.io/github/v/release/lln556/DouyinLiveHub?style=flat-square&color=F43F5E&label=Release" alt="Release" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/lln556/DouyinLiveHub?style=flat-square&color=334155&label=License" alt="License" /></a>
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+" /></a>
  <a href="https://flask.palletsprojects.com/"><img src="https://img.shields.io/badge/Flask-3.0%2B-0F172A?style=flat-square&logo=flask&logoColor=white" alt="Flask 3.0+" /></a>
  <a href="https://docs.docker.com/compose/"><img src="https://img.shields.io/badge/Docker-Compose-2496ED?style=flat-square&logo=docker&logoColor=white" alt="Docker Compose" /></a>
  <a href="https://www.mysql.com/"><img src="https://img.shields.io/badge/MySQL-8.0-4479A1?style=flat-square&logo=mysql&logoColor=white" alt="MySQL 8.0" /></a>
  <a href="#测试与质量保证"><img src="https://img.shields.io/badge/Tests-896%20cases-10B981?style=flat-square&logo=pytest&logoColor=white" alt="896 Tests" /></a>
</p>

<p>
  <strong>简体中文</strong> ·
  <a href="README_EN.md">English</a> ·
  <a href="#核心能力">核心能力</a> ·
  <a href="#界面预览">界面预览</a> ·
  <a href="#系统架构">系统架构</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#常见问题">常见问题</a>
</p>

<br />

<img src="docs/assets/preview.webp" alt="DouyinLiveHub 界面演示" width="100%" />

</div>

> [!NOTE]
> 所有截图与演示动画均基于脱敏 Mock 数据生成。画面中的主播昵称、观众昵称和礼物记录均为虚构，仅用于界面展示。

---

## 核心能力

<table>
  <tr>
    <td width="50%" valign="top">
      <strong>24 小时多房间轮询</strong><br />
      粘贴纯数字房间号、抖音号、<code>live.douyin.com</code> 链接或 App 分享文案自动识别。支持开播置顶、错峰启动间隔与随机抖动、单条归档恢复，以及首次部署新手检查清单与指引。
    </td>
    <td width="50%" valign="top">
      <strong>DIY 盲盒拆解与防重计账</strong><br />
      内置 1,882 条官方礼物 ID 目录拆解 DIY 礼盒，结合 BUFF 等级价格表处理进阶礼物定价。跳过 <code>WebcastBindingGiftMessage</code> 连击特效包记账，并通过 <code>trace_id</code>（缺失时回退至 <code>msg_id</code>）防止重连重复入账。
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>多 Cookie 池与自动故障转移</strong><br />
      Web 端动态管理多条浏览器 Cookie，支持 <code>round_robin</code>、<code>least_loaded</code> 与 <code>failover</code> 三种分配策略、单条代理与 UA 覆盖、定时测活与失效冷却。凭据以 <code>0600</code> 权限保存于本地 <code>data/cookie_pool.json</code>，不进入 Git。
    </td>
    <td width="50%" valign="top">
      <strong>实时弹幕流与本地表情渲染</strong><br />
      进入直播中房间先回填近 50 条记录再衔接 Socket.IO 推送，未开播时展示上一场收官消息与榜单。213 张官方基础表情以本地 WebP 文件随仓库分发，自定义表情与动态贴纸按消息链接加载。
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>多维度 ECharts 看板与用户卡片</strong><br />
      覆盖近 7 天至自定义日期范围，支持 URL 深链直达（<code>?live_id=...&amp;range=...&amp;session_id=...</code>）。场均收入与场均点赞分别剔除各自零值场次，场均时长按含开播时间的场次计算。350 毫秒防抖搜索支持空白昵称与抖音号，用户卡片可切换当场与历史双维度档案，自动去重存档历史头像到本地并汇总曾用名。
    </td>
    <td width="50%" valign="top">
      <strong>本地打包前端与 896 项自动化测试</strong><br />
      Vue、裁剪版 Tailwind CSS、ECharts 与 Socket.IO 均打包在 <code>static/vendor/</code> 并开启 Gzip 缓存。支持 <code>/login</code> 登录保护、HTTP/SOCKS5 代理热配置、数据保留天数可视化设置，配备 35 个测试文件共 896 个 pytest 用例。
    </td>
  </tr>
</table>

---

## 界面预览

<table>
  <tr>
    <td width="50%" align="center">
      <a href="docs/screenshots/01-home.png"><img src="docs/screenshots/01-home.png" alt="监控控制台" width="100%" /></a>
      <br /><sub><strong>监控控制台</strong> · 5 状态卡片筛选、开播置顶与快捷代理/Cookie 胶囊</sub>
    </td>
    <td width="50%" align="center">
      <a href="docs/screenshots/02-room.png"><img src="docs/screenshots/02-room.png" alt="房间实时监控" width="100%" /></a>
      <br /><sub><strong>房间实时流</strong> · 近期 50 条回填、表情等级渲染与贡献/点赞双榜</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <a href="docs/screenshots/03-stats.png"><img src="docs/screenshots/03-stats.png" alt="多维度统计看板" width="100%" /></a>
      <br /><sub><strong>数据统计看板</strong> · 4 项核心 KPI、ECharts 趋势图与榜单场次联动</sub>
    </td>
    <td width="50%" align="center">
      <a href="docs/screenshots/05-user-modal.png"><img src="docs/screenshots/05-user-modal.png" alt="观众互动档案卡" width="100%" /></a>
      <br /><sub><strong>观众用户卡片</strong> · 当场与历史双作用域切换及带时间戳明细</sub>
    </td>
  </tr>
</table>

<details>
<summary>查看更多截图（350 毫秒模糊搜索下拉界面）</summary>
<br />
<p align="center">
  <a href="docs/screenshots/04-search.png"><img src="docs/screenshots/04-search.png" alt="用户名检索激活" width="85%" /></a>
  <br /><sub>在统计页或房间页输入昵称、ID、抖音号或空格（空白昵称），350 毫秒自动列出命中候选</sub>
</p>
</details>

---

## 系统架构

```mermaid
flowchart LR
    DY["抖音直播 WebSocket"] --> CRAWL["crawler/<br/>签名生成 · 状态探测 · 重连"]
    POOL["services/cookie_pool.py<br/>多 Cookie 池 · 测活 · 故障转移"] --> CRAWL
    CRAWL --> PROTO["protobuf/<br/>betterproto 帧解码"]
    PROTO --> HANDLER["ws_handlers/<br/>1,882 礼物拆盒 · trace_id 去重"]
    HANDLER --> DB[("MySQL 8<br/>8 张业务表")]
    HANDLER --> SIO["Flask-SocketIO<br/>实时事件广播"]
    SCHED["services/scheduler_service.py<br/>失败重启 · 快照 · 数据清理"] --> DB
    DB --> HTTP["app.py & api/rooms.py<br/>HTTP 查询与配置接口"]
    SIO --> UI["Web 控制台<br/>Vue · Tailwind · ECharts · 213 本地表情"]
    HTTP --> UI
```

<details>
<summary>展开查看核心模块与 8 张 MySQL 数据表</summary>

| 层级 | 核心文件 | 职责 |
| :--- | :--- | :--- |
| 抓取与协议层 | `crawler/`、`protobuf/` | WebSocket 连接、`mini_racer` JS 签名生成、房间状态探测、`betterproto` 二进制帧解码 |
| 业务与调度层 | `ws_handlers/`、`services/room_manager.py`、`services/avatar_history.py`、`services/cookie_pool.py`、`services/cookie_health.py`、`services/data_service.py`、`services/scheduler_service.py` | 弹幕与礼物路由、DIY 盲盒与防重计账、历史头像去重与防 SSRF 本地存档、多房间生命周期、多 Cookie 池与测活、SQLAlchemy 读写、定时快照与清理 |
| Web 与接口层 | `app.py`、`api/rooms.py` | Flask HTTP API、Socket.IO 实时推送、`/login` 鉴权、受保护的 `/avatar_img/` 头像缓存路由、代理与 Cookie 在线配置 |
| 本地打包前端层 | `templates/`、`static/`、`static/vendor/`、`data/emoji_img/` | Vue 响应式页面、裁剪版 Tailwind CSS、ECharts 图表、213 张本地 WebP 基础表情、Gzip 与缓存头 |
| 数据持久层 | `models/database.py` | MySQL 8 共 8 张表：`live_rooms`、`live_sessions`、`chat_messages`、`gift_messages`、`room_stats`、`user_contributions`、`user_avatar_history`、`system_events` |

</details>

---

## 与上游命令行脚本的定位差异

本项目基于 [saermart/DouyinLiveWebFetcher](https://github.com/saermart/DouyinLiveWebFetcher) 二次开发。如果你只需要在终端临时查看单个直播间的实时流，直接使用上游命令行工具更轻量。如果你需要长期、多房间、本地持久化的个人复盘环境，以下是主要差异。

| 维度 | DouyinLiveHub | saermart/DouyinLiveWebFetcher |
| :--- | :--- | :--- |
| 多房间与自动开播监控 | 多房间 24 小时轮询，开播自动连接，带错峰轮询与随机抖动 | 面向单房间手动运行 |
| 数据持久化与回溯 | MySQL 8 落库 8 张业务表，支持按场次、时段与用户检索历史及头像曾用名档案 | 默认终端打印，需自行实现存储与查询 |
| Web 控制台与图表 | 控制台、实时房间页、ECharts 统计看板与用户卡片，核心前端库本地打包 | 无图形界面 |
| Cookie 管理与容灾 | Web 端多 Cookie 池，支持顺序轮询、最少负载、主备切换与自动冷却故障转移 | 默认使用游客 `ttwid` Cookie |
| 礼物拆盒与去重 | 内置 1,882 条礼物目录拆解 DIY 盲盒，支持 BUFF 进阶定价与 `trace_id` 重连去重 | 仅读取原始单包字段 |
| 弹幕渲染 | 支持官方表情、富文本与贴纸渲染，内置 213 张本地 WebP 基础表情图标 | 纯文本输出 |
| 部署与安全 | Docker Compose 启动，支持账号密码登录保护与 HTTP/SOCKS5 代理热配置 | 本地 Python 环境手动运行 |

---

## 快速开始

### 推荐方式：Docker Compose

> [!IMPORTANT]
> 执行 `docker compose up` 前请务必编辑 `.env`，替换默认占位凭据（`SECRET_KEY`、`AUTH_USERNAME`、`AUTH_PASSWORD` 与 MySQL 密码）。默认 `docker-compose.yml` 会将应用端口 `7654` 暴露到宿主机全部网卡。

```bash
git clone https://github.com/lln556/DouyinLiveHub.git
cd DouyinLiveHub
cp .env.example .env
# 编辑 .env，先替换 SECRET_KEY、登录账号密码与数据库密码
docker compose up -d --build
```

容器健康启动后打开 `http://localhost:7654`。配置登录账号与密码后，首次访问会自动跳转至 `/login`。

> [!TIP]
> 自 2026 年 5 月起，游客身份连接直播间可能不会下发礼物消息。如需完整记录礼物，可在 Web 控制台顶部 **Cookie 设置** 中填入浏览器 Cookie，多房间场景建议使用内置多 Cookie 池。

<details>
<summary>展开查看最小 .env 关键项（完整配置见 .env.example）</summary>

```env
APP_PORT=7654
SECRET_KEY=replace-with-a-random-string
AUTH_USERNAME=admin
AUTH_PASSWORD=replace-with-a-strong-password
MYSQL_ROOT_PASSWORD=replace-with-root-password
MYSQL_PASSWORD=replace-with-db-password
# 可选，收不到礼物推送时再配置，也可在 Web 控制台的 Cookie 池界面动态添加
DOUYIN_COOKIE=
```

完整环境变量说明见 [`.env.example`](.env.example)。

</details>

<details>
<summary>备选方式：本地 uv 环境运行（Python 3.11+ / MySQL 8）</summary>

本地运行前，请先准备好 Python 3.11 及以上版本、`uv` 包管理器和可访问的 MySQL 8 实例，并修改 `.env` 中的 `DATABASE_URL`、`SECRET_KEY` 与登录凭据。

```bash
git clone https://github.com/lln556/DouyinLiveHub.git
cd DouyinLiveHub
cp .env.example .env
# 修改 .env 中的 DATABASE_URL、SECRET_KEY 与登录凭据
./scripts/install.sh
./scripts/init-db.sh
./scripts/run.sh
```

</details>

---

## 开播检测

每个监控房间单独在内存中保存最近一次从直播间页面或 enter 接口获取的场次号。缓存有效时，先用 Reflow 查询该场次。只有场次号匹配且状态明确为直播中，才直接发起连接。缓存里没有 Cookie 或直播状态，重启服务会清空缓存。

主播换场后，旧场次可能仍显示已下播。Reflow 返回未开播、场次号不符、超时或响应异常时，程序在同一轮继续查询直播间页面，必要时调用 enter 并更新场次号。Reflow 的下播结果不会单独结束场次。快检未命中时会多一次请求。

监控程序会把刚确认的场次号交给 WebSocket 连接使用。连接仍按 Cookie 池策略单独分配凭据。状态接口返回空响应或查询失败时，程序最多快速复查两次，分别等待 3 秒和 5 秒，持续失败后恢复常规间隔。查询失败不计入连续下播次数。

| 配置 | 用途 |
| --- | --- |
| `MONITOR_STATUS_POLL_INTERVAL` | 常规轮询间隔，单位为秒。代码默认 60 秒，示例配置为 90 秒。 |
| `MONITOR_PEAK_POLL_INTERVAL` | 常开播时段的间隔，默认 12 秒。设为 0 可关闭时段加速。 |
| `MONITOR_REFLOW_ENABLED` | 默认 `True`。设为 `False` 仅使用页面和 enter 检测。 |
| `MONITOR_REFLOW_CACHE_TTL` | 场次号缓存的有效期，默认 300 秒。设为 0 关闭缓存和快检。 |

每次进入轮询时，系统读取该房间最近 30 场记录。如果近 14 天内至少有两天在当前时间前后 30 分钟内开播，就按较短间隔探测。网络耗时、随机抖动和跨房间错峰都会影响实际间隔。常开播时段内请求量会增加。

`system_events` 中的 `ws_open` 和 `first_message` 事件在 `event_data` 中记录平台开播时间、检测时间、连接成功时间和首条非空消息时间，单位为 Unix 秒。`source` 值为 `reflow`、`page` 或 `enter`，表示哪个来源确认了开播。无法确认的平台时间留空。场次统计仍从本地连接建场时开始。

## 测试与质量保证

项目包含单元测试、API 集成测试和 Playwright 浏览器 E2E 测试，当前提交涵盖 **35 个测试文件、896 个 pytest 用例**。

> [!CAUTION]
> `tests/.env.test` 默认连接 `localhost:3307` 上的独立测试库 `douyin_live_test`（不同于默认 `docker-compose.yml` 映射的 `127.0.0.1:3306`）。`tests/conftest.py` 会在每个测试前清空全部 8 张业务表，切勿将其指向包含真实数据的数据库。

<details>
<summary>展开查看分层测试命令与 E2E 前置要求</summary>

运行 `./scripts/test.sh e2e` 或默认全量测试前，需先安装 Playwright Chromium 并启动待测应用实例，详见 [`docs/playwright-harness-design.md`](docs/playwright-harness-design.md)。

```bash
# 运行单元测试（不依赖浏览器）
./scripts/test.sh unit

# 运行 API 集成测试
./scripts/test.sh integration

# 运行 Playwright 浏览器 E2E 测试（需 Chromium 与运行中的应用）
./scripts/test.sh e2e

# 运行全部测试
./scripts/test.sh

# 复核当前收集到的测试用例数
uv run pytest --collect-only -q tests/
```

</details>

---

## 常见问题

<details>
<summary>为什么能收到弹幕，但收不到礼物推送？</summary>

自 2026 年 5 月起，游客身份连接直播间可能不会下发礼物消息。登录 `https://live.douyin.com/` 获取浏览器请求头中的 Cookie，通过 Web 控制台顶部的 Cookie 设置填入即可。如果同时监控多个房间，建议在 Cookie 池中配置多条凭据并启用轮换与自动故障转移。

</details>

<details>
<summary>遇到平台新出的特殊皮肤或盲盒礼物，价格统计不准确怎么办？</summary>

在 `.env` 中配置 `GIFT_PRICE_OVERRIDES`，传入 JSON 格式的礼物名称与钻石单价映射，例如 `GIFT_PRICE_OVERRIDES={"新礼物名称": 999}`。同时可保持 `GIFT_PACKET_SAMPLING_ENABLED=True`，在 `logs/gift_packet_samples.jsonl` 查看脱敏后的报文结构用于排查。

</details>

<details>
<summary>Docker 容器里如何访问宿主机上的代理？</summary>

在 `.env` 或 Web 代理设置中将代理主机设为 `host.docker.internal`，并在宿主机代理工具中允许局域网或容器网段连接。`docker-compose.yml` 已默认注入 `host.docker.internal:host-gateway` 映射。

</details>

<details>
<summary>如何控制历史数据占用空间或定期备份？</summary>

环境变量 `DATA_RETENTION_DAYS` 默认值为 `90` 天，可在 Web 控制台直接调整。自动清理分批删除超过保留期的历史弹幕（`chat_messages`）、礼物明细（`gift_messages`）、统计快照（`room_stats`）、系统事件（`system_events`）与过期历史头像记录（`user_avatar_history`），同时清理已无任何记录引用的本地头像缓存文件（`data/avatars/`）；其中弹幕与礼物清理会跳过正在直播中的活动场次。将该值设为 `0` 会禁用自动清理并永久保留本地历史记录。仓库另附 `scripts/backup_db.sh` 用于数据库备份。

</details>

---

## 免责声明

本项目仅用于个人学习研究与技术交流，**严禁**用于以下用途：

- 商业谋利、广告获客、二次售卖采集数据。
- 破坏抖音及第三方系统、扰乱平台秩序、规避风控。
- 盗取、贩卖、滥用用户个人信息、隐私或登录凭证。
- 任何违反所在国家或地区法律法规的行为。

使用者需自行承担因不当使用产生的全部法律风险与后果。本项目作者不对滥用造成的任何损害负责。

如本项目内容涉及侵权或其他权益问题，请通过 Issue 联系维护者，确认后会在合理时间内处理。

---

## 致谢与许可

- 本项目基于 [saermart/DouyinLiveWebFetcher](https://github.com/saermart/DouyinLiveWebFetcher) 二次开发，采用 [GNU Affero General Public License v3.0](LICENSE) 开源许可。
- 内置官方礼物 ID 注册表种子参考了 MIT 许可的 `opedium/Barra` 项目与公开礼物列表结构。

<div align="center">
  <br />
  <sub>如果这个项目对你的学习或个人复盘有帮助，欢迎在右上角点一个 Star 支持。</sub>
</div>
