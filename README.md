# DouyinLiveHub

简体中文 | [English](README_EN.md)

DouyinLiveHub 是一个用于个人学习研究与自托管的抖音直播公开互动记录站。它基于 Python、Flask、Socket.IO、Protobuf 和 MySQL 8 构建，通过 Docker Compose 启动，可将多个直播间的公开弹幕、礼物、点赞与场次数据持久化到本地，并在 Web 端做实时查看、历史回溯与图表分析。

[![Python](https://img.shields.io/badge/Python-3.11%2B-blue)](https://www.python.org/downloads/)
[![Flask](https://img.shields.io/badge/Flask-3.0%2B-green)](https://flask.palletsprojects.com/)
[![Docker](https://img.shields.io/badge/Docker-Compose-2496ED)](https://docs.docker.com/compose/)
[![License](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](LICENSE)

> 所有截图均使用脱敏 Mock 数据。截图中的主播昵称、观众昵称和礼物记录均为虚构，仅用于界面演示。

## 与上游命令行脚本的定位差异

本项目基于 [saermart/DouyinLiveWebFetcher](https://github.com/saermart/DouyinLiveWebFetcher) 二次开发。如果你只需要在终端临时查看单个直播间的实时流，直接使用上游命令行工具更轻量。如果你需要长期、多房间、本地持久化的个人复盘环境，以下是主要差异。

| 维度 | DouyinLiveHub | saermart/DouyinLiveWebFetcher |
| :--- | :--- | :--- |
| 多房间与自动开播监控 | 支持多房间 24 小时轮询，开播自动连接，带错峰轮询与随机抖动 | 面向单房间手动运行 |
| 数据持久化与回溯 | MySQL 8 落库 7 张业务表，支持按场次、时段与用户检索历史 | 默认终端打印，需自行实现存储与查询 |
| Web 控制台与图表 | 内置控制台、实时房间页、ECharts 统计看板与用户卡片，核心前端库本地打包 | 无图形界面 |
| Cookie 管理与容灾 | Web 端多 Cookie 池，支持顺序轮询、最少负载、主备切换与自动冷却故障转移 | 默认使用游客 `ttwid` Cookie |
| 礼物拆盒与去重 | 内置 1,882 条礼物目录拆解 DIY 盲盒，支持 BUFF 进阶定价与 `trace_id` 重连去重 | 仅读取原始单包字段 |
| 弹幕渲染 | 支持官方表情、富文本与贴纸渲染，内置 213 张本地 WebP 基础表情图标 | 纯文本输出 |
| 部署与安全 | Docker Compose 启动，支持账号密码登录保护与 HTTP/SOCKS5 代理热配置 | 本地 Python 环境手动运行 |

## 功能说明

### 1. 监控控制台与多房间管理

![监控控制台](docs/screenshots/01-home.png)

- **状态卡片筛选与开播置顶**。顶部 5 张统计卡分别对应主页房间、直播监控中、等待开播、已停止或异常、已归档，点击可直接筛选。开播中的房间自动置顶，并显示在线人数与本场收益。
- **灵活添加房间**。支持直接输入纯数字房间号、抖音号，或粘贴 `live.douyin.com` 链接与 App 分享文案。系统自动提取房间标识，并按错峰启动间隔与随机抖动轮询开播状态。
- **首次部署引导与归档管理**。新部署用户首次打开首页会看到配置检查清单与交互指引。房间支持单条归档、随时恢复和二次确认永久删除。

### 2. 房间实时流、弹幕表情与礼物计账

![房间详情](docs/screenshots/02-room.png)

- **冷启动回填与未开播预览**。进入直播中的房间时，页面先回填近期 50 条弹幕与礼物，再衔接 Socket.IO 实时推送。主播未开播时自动展示上一场收官消息、贡献榜与累计点赞榜，开播后自动切换为实时流。
- **弹幕表情与等级渲染**。支持官方表情、富文本与贴纸渲染。213 张官方基础表情图标以本地 WebP 文件随仓库分发，自定义表情与动态贴纸按直播消息中的链接加载。
- **DIY 盲盒拆解与防重计账**。内置 1,882 条官方礼物 ID 目录用于解析 DIY 盲盒内含礼物，结合新版 Protobuf BUFF 等级价格表处理进阶超跑等特殊礼物定价。系统将 `WebcastBindingGiftMessage` 连击特效包仅作脱敏诊断采样而不计入金额，并通过 `trace_id`（缺失时回退至 `msg_id` 持久化键）防止断线重连导致的重复入账。

### 3. 多维度数据统计看板

![数据统计](docs/screenshots/03-stats.png)

- **默认加载与 URL 深链**。打开页面自动加载全部房间近 7 天汇总，切换房间与时间范围无闪烁刷新。支持 `?live_id=...&range=...&session_id=...` URL 参数直达指定视图。
- **时间维度与指标口径**。覆盖近 7 天、近 30 天、按月、按年、总榜和自定义日期范围。页面展示 4 项核心 KPI 与场均数据。场均收入和场均点赞的分母分别剔除各自为零值的场次，场均时长按包含开播时间的场次计算。
- **联动图表与榜单**。ECharts 趋势图支持在收入、礼物、点赞、峰值观看之间切换，下方贡献榜、点赞榜和场次明细同步更新。

### 4. 跨房间用户检索与双维度用户卡片

![用户搜索](docs/screenshots/04-search.png)

![用户卡片](docs/screenshots/05-user-modal.png)

- **防抖模糊检索**。在统计页或房间页输入昵称、ID 或抖音号，约 350 毫秒自动触发检索，同时支持输入空格查找空白昵称用户。
- **当场与历史双作用域**。点击消息流、榜单或搜索结果中的任意观众，可弹出用户卡片查看等级、粉丝团、汇总指标和带时间戳的完整发言与送礼明细，并在当前直播场次与历史累计记录之间切换。

### 5. 多 Cookie 池、代理与数据运维

- **多 Cookie 池与自动故障转移**。可在 Web 端动态维护多条浏览器 Cookie，支持 `round_robin`（顺序轮询）、`least_loaded`（最少负载）和 `failover`（主备切换）三种分配策略，支持单条代理与 UA 覆盖、定时测活、失效冷却和房间自动切流。凭据以 `0600` 权限保存在本地 `data/cookie_pool.json` 且不进入 Git 仓库。
- **登录保护与代理热配置**。配置 `AUTH_USERNAME` 与 `AUTH_PASSWORD` 后自动启用 `/login` 登录鉴权。支持 HTTP 与 SOCKS5 代理在线修改。
- **自定义礼物单价与脱敏采样**。通过 `GIFT_PRICE_OVERRIDES` 传入 JSON 映射即可按名称覆盖特殊礼物单价。开启 `GIFT_PACKET_SAMPLING_ENABLED` 后，可将未知或异常礼物报文的脱敏结构写入 `logs/gift_packet_samples.jsonl` 便于排查。
- **数据保留与备份**。支持在 Web 控制台或环境变量中设置 `DATA_RETENTION_DAYS`（默认 `90` 天，设为 `0` 表示永久保留）。自动清理会分批删除超过保留期的历史弹幕（`chat_messages`）、礼物明细（`gift_messages`）、统计快照（`room_stats`）与系统事件（`system_events`），同时跳过正在直播中的活动场次。仓库另附 `scripts/backup_db.sh` 用于数据库备份。

## 快速开始

### 方式一：Docker Compose（推荐）

执行以下命令前，请先编辑 `.env`，替换默认占位凭据（`SECRET_KEY`、`AUTH_USERNAME`、`AUTH_PASSWORD` 与 MySQL 密码），再启动容器。默认 `docker-compose.yml` 会将应用端口 `7654` 暴露到宿主机全部网卡。

```bash
git clone https://github.com/lln556/DouyinLiveHub.git
cd DouyinLiveHub
cp .env.example .env
# 编辑 .env，先替换 SECRET_KEY、登录账号密码与数据库密码
docker compose up -d --build
```

容器就绪后，在浏览器打开 `http://localhost:7654`。配置登录账号与密码后，首次访问会自动跳转至 `/login`。

最小关键环境变量如下，完整说明见 [`.env.example`](.env.example)。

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

### 方式二：本地 uv 运行

本地运行前，请先准备好 Python 3.11 及以上版本、`uv` 包管理器和可访问的 MySQL 8 实例，并修改 `.env` 中的 `DATABASE_URL` 与登录凭据。

```bash
git clone https://github.com/lln556/DouyinLiveHub.git
cd DouyinLiveHub
cp .env.example .env
# 修改 .env 中的 DATABASE_URL、SECRET_KEY 与登录凭据
./scripts/install.sh
./scripts/init-db.sh
./scripts/run.sh
```

## 架构与测试

核心代码分为四个层次。

- **抓取与协议层**。`crawler/` 负责 WebSocket 连接、JS 签名生成（`mini_racer`）和房间状态探测，`protobuf/` 使用 `betterproto` 解析直播二进制消息。
- **业务与调度层**。`ws_handlers/` 路由弹幕、礼物、点赞与统计消息，`services/` 管理多房间生命周期（`room_manager.py`）、多 Cookie 池（`cookie_pool.py`）、健康探测（`cookie_health.py`）、数据读写（`data_service.py`）和定时调度（`scheduler_service.py`）。
- **Web 与数据层**。`app.py` 与 `api/rooms.py` 提供 Flask HTTP API 和 Socket.IO 实时推送，`models/database.py` 定义了 7 张 MySQL 8 数据表（`live_rooms`、`live_sessions`、`chat_messages`、`gift_messages`、`room_stats`、`user_contributions`、`system_events`）。
- **本地打包前端层**。`templates/` 与 `static/` 使用 Vue、裁剪版 Tailwind CSS、ECharts 和 Socket.IO 客户端。核心前端依赖均打包在 `static/vendor/`，配合 Gzip 与缓存头提供服务。

项目包含单元测试、API 集成测试和 Playwright 浏览器 E2E 测试。在当前版本中，测试套件涵盖 33 个测试文件、849 个测试用例。

运行测试前请先确认以下前置条件。

- **独立测试库**。`tests/.env.test` 默认连接 `localhost:3307` 上的 `douyin_live_test`（不同于默认 `docker-compose.yml` 映射的 `127.0.0.1:3306`）。`tests/conftest.py` 会在每个测试前清空全部 7 张业务表，切勿将其指向包含真实记录的数据库。
- **浏览器 E2E 环境**。运行 `./scripts/test.sh e2e` 或默认全量测试前，需先安装 Playwright Chromium 并启动待测应用实例，详细说明见 [`docs/playwright-harness-design.md`](docs/playwright-harness-design.md)。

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

## 常见问题

**为什么能收到弹幕，但收不到礼物推送？**
自 2026 年 5 月起，游客身份连接直播间可能不会下发礼物消息。登录 `https://live.douyin.com/` 获取浏览器请求头中的 Cookie，通过 Web 控制台顶部的 Cookie 设置填入即可。如果同时监控多个房间，建议在 Cookie 池中配置多条凭据并启用轮换与自动故障转移。

**遇到平台新出的特殊皮肤或盲盒礼物，价格统计不准确怎么办？**
在 `.env` 中配置 `GIFT_PRICE_OVERRIDES`，传入 JSON 格式的礼物名称与钻石单价映射，例如 `GIFT_PRICE_OVERRIDES={"新礼物名称": 999}`。同时可保持 `GIFT_PACKET_SAMPLING_ENABLED=True`，在 `logs/gift_packet_samples.jsonl` 查看脱敏后的报文结构用于排查。

**Docker 容器里如何访问宿主机上的代理？**
在 `.env` 或 Web 代理设置中将代理主机设为 `host.docker.internal`，并在宿主机代理工具中允许局域网或容器网段连接。`docker-compose.yml` 已默认注入 `host.docker.internal:host-gateway` 映射。

**如何控制历史数据占用空间？**
环境变量 `DATA_RETENTION_DAYS` 默认值为 `90` 天，可在 Web 控制台直接调整。自动清理覆盖超期的历史弹幕、礼物明细、统计快照与系统事件（跳过活动场次）。将该值设为 `0` 会禁用自动清理并永久保留本地历史记录。

## 免责声明

本项目仅用于个人学习研究与技术交流，**严禁**用于以下用途：

- 商业谋利、广告获客、二次售卖采集数据。
- 破坏抖音及第三方系统、扰乱平台秩序、规避风控。
- 盗取、贩卖、滥用用户个人信息、隐私或登录凭证。
- 任何违反所在国家或地区法律法规的行为。

使用者需自行承担因不当使用产生的全部法律风险与后果。本项目作者不对滥用造成的任何损害负责。

如本项目内容涉及侵权或其他权益问题，请通过 Issue 联系维护者，确认后会在合理时间内处理。

## 致谢与许可

- 本项目基于 [saermart/DouyinLiveWebFetcher](https://github.com/saermart/DouyinLiveWebFetcher) 二次开发，采用 [GNU Affero General Public License v3.0](LICENSE) 开源许可。
- 内置官方礼物 ID 注册表种子参考了 MIT 许可的 `opedium/Barra` 项目与公开礼物列表结构。

如果这个项目对你的学习或个人复盘有帮助，欢迎在右上角点一个 Star 支持。
