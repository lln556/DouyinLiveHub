<div align="center">

<h1>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/hero-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/hero-light.svg" />
  <img alt="DouyinLiveHub" src="docs/assets/hero-dark.svg" width="100%" />
</picture>
</h1>

<br />

**Self-hosted web archive for public Douyin livestream interactions**
Built with Python, Flask, Socket.IO, Protobuf, and MySQL 8 via Docker Compose for personal study and technical research.

<p>
  <a href="https://github.com/lln556/DouyinLiveHub/releases"><img src="https://img.shields.io/github/v/release/lln556/DouyinLiveHub?style=flat-square&color=F43F5E&label=Release" alt="Release" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/lln556/DouyinLiveHub?style=flat-square&color=334155&label=License" alt="License" /></a>
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+" /></a>
  <a href="https://flask.palletsprojects.com/"><img src="https://img.shields.io/badge/Flask-3.0%2B-0F172A?style=flat-square&logo=flask&logoColor=white" alt="Flask 3.0+" /></a>
  <a href="https://docs.docker.com/compose/"><img src="https://img.shields.io/badge/Docker-Compose-2496ED?style=flat-square&logo=docker&logoColor=white" alt="Docker Compose" /></a>
  <a href="https://www.mysql.com/"><img src="https://img.shields.io/badge/MySQL-8.0-4479A1?style=flat-square&logo=mysql&logoColor=white" alt="MySQL 8.0" /></a>
  <a href="#testing-and-quality"><img src="https://img.shields.io/badge/Tests-896%20cases-10B981?style=flat-square&logo=pytest&logoColor=white" alt="896 Tests" /></a>
</p>

<p>
  <a href="README.md">简体中文</a> ·
  <strong>English</strong> ·
  <a href="#core-features">Core features</a> ·
  <a href="#interface-gallery">Gallery</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#faq">FAQ</a>
</p>

<br />

<img src="docs/assets/preview.webp" alt="DouyinLiveHub Demo Preview" width="100%" />

</div>

> [!NOTE]
> All screenshots and the animated preview use sanitized mock data. Streamer names, viewer names, and gift records shown below are fictional.

---

## Core features

<table>
  <tr>
    <td width="50%" valign="top">
      <strong>24/7 multi-room polling</strong><br />
      Paste a numeric room ID, a Douyin handle, a <code>live.douyin.com</code> URL, or mobile share text. Supports active room pinning, staggered start intervals with random jitter, room archiving, and a first-deploy setup checklist with a guided tour.
    </td>
    <td width="50%" valign="top">
      <strong>DIY box unpacking and deduplication</strong><br />
      An embedded 1,882-entry official gift ID catalog resolves DIY gift box contents, and BUFF tier tables price upgraded gifts. <code>WebcastBindingGiftMessage</code> effect packets are sampled for diagnostics and excluded from accounting, while <code>trace_id</code> checks (with a persistent <code>msg_id</code> fallback) prevent duplicate writes across reconnects.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>Multi-cookie pool with failover</strong><br />
      Manage multiple browser cookies in the web console with <code>round_robin</code>, <code>least_loaded</code>, or <code>failover</code> allocation, per-entry proxy and User-Agent overrides, scheduled probes, and cooldown reassignment. Entries persist locally in <code>data/cookie_pool.json</code> with <code>0600</code> permissions outside Git.
    </td>
    <td width="50%" valign="top">
      <strong>Live stream backfill and emoji rendering</strong><br />
      Opening a live room loads the 50 most recent records before streaming over Socket.IO, while offline rooms show the last session summary and rankings. Base official emojis load from 213 bundled local WebP files, while custom emojis and live stickers load from stream-provided CDN URLs.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>Multi-range ECharts dashboard and user cards</strong><br />
      Filter from 7 days to custom dates with shareable deep links (<code>?live_id=...&amp;range=...&amp;session_id=...</code>). Per-session income and like averages exclude zero-value sessions from their denominators, while average duration uses only sessions with a start time. Debounced 350 ms fuzzy search finds nicknames, IDs, or blank nicknames, and user cards toggle between live and historical scopes with deduplicated local avatar history and aggregated former nicknames.
    </td>
    <td width="50%" valign="top">
      <strong>Vendored frontend and 896 automated tests</strong><br />
      Vue, pruned Tailwind CSS, ECharts, and Socket.IO ship locally under <code>static/vendor/</code> with Gzip compression and cache headers. Includes <code>/login</code> authentication, runtime HTTP/SOCKS5 proxy settings, web retention controls, and 35 test files containing 896 pytest cases.
    </td>
  </tr>
</table>

---

## Interface gallery

<table>
  <tr>
    <td width="50%" align="center">
      <a href="docs/screenshots/01-home.png"><img src="docs/screenshots/01-home.png" alt="Monitoring console" width="100%" /></a>
      <br /><sub><strong>Monitoring console</strong> · Status filters, live pinning, and proxy/cookie pills</sub>
    </td>
    <td width="50%" align="center">
      <a href="docs/screenshots/02-room.png"><img src="docs/screenshots/02-room.png" alt="Live room feed" width="100%" /></a>
      <br /><sub><strong>Live room feed</strong> · 50-message backfill, badges, and contributor/like boards</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <a href="docs/screenshots/03-stats.png"><img src="docs/screenshots/03-stats.png" alt="Analytics dashboard" width="100%" /></a>
      <br /><sub><strong>Analytics dashboard</strong> · Core KPIs, ECharts trends, and linked leaderboards</sub>
    </td>
    <td width="50%" align="center">
      <a href="docs/screenshots/05-user-modal.png"><img src="docs/screenshots/05-user-modal.png" alt="Scoped user card" width="100%" /></a>
      <br /><sub><strong>Scoped user profile card</strong> · Live vs. historical toggle with timestamped logs</sub>
    </td>
  </tr>
</table>

<details>
<summary>View additional screenshot (350 ms fuzzy user search dropdown)</summary>
<br />
<p align="center">
  <a href="docs/screenshots/04-search.png"><img src="docs/screenshots/04-search.png" alt="Fuzzy user search" width="85%" /></a>
  <br /><sub>Type a nickname, user ID, Douyin ID, or a space (for blank nicknames) on the room or stats page</sub>
</p>
</details>

---

## Architecture

```mermaid
flowchart LR
    DY["Douyin Live WebSocket"] --> CRAWL["crawler/<br/>Signatures · Probes · Reconnect"]
    POOL["services/cookie_pool.py<br/>Multi-Cookie Pool · Health · Failover"] --> CRAWL
    CRAWL --> PROTO["protobuf/<br/>betterproto Frame Decoding"]
    PROTO --> HANDLER["ws_handlers/<br/>1,882 Gift Catalog · trace_id Dedupe"]
    HANDLER --> DB[("MySQL 8<br/>8 Application Tables")]
    HANDLER --> SIO["Flask-SocketIO<br/>Live Event Broadcast"]
    SCHED["services/scheduler_service.py<br/>Restarts · Snapshots · Retention"] --> DB
    DB --> HTTP["app.py & api/rooms.py<br/>HTTP Query & Config API"]
    SIO --> UI["Web Console<br/>Vue · Tailwind · ECharts · 213 Local Emojis"]
    HTTP --> UI
```

<details>
<summary>Expand module layout and the 8 MySQL tables</summary>

| Layer | Key paths | Responsibilities |
| :--- | :--- | :--- |
| Protocol and fetcher | `crawler/`, `protobuf/` | WebSocket sessions, `mini_racer` JS signature generation, room status probes, `betterproto` binary decoding |
| Services and scheduler | `ws_handlers/`, `services/room_manager.py`, `services/avatar_history.py`, `services/cookie_pool.py`, `services/cookie_health.py`, `services/data_service.py`, `services/scheduler_service.py` | Message routing, DIY box unpacking and replay dedupe, deduplicated SSRF-guarded local avatar archiving, multi-room lifecycles, cookie pool management, SQLAlchemy persistence, periodic jobs |
| Web and API | `app.py`, `api/rooms.py` | Flask HTTP endpoints, Socket.IO broadcasts, `/login` authentication, authenticated `/avatar_img/` local cache route, runtime proxy and cookie settings |
| Bundled frontend | `templates/`, `static/`, `static/vendor/`, `data/emoji_img/` | Vue pages, pruned Tailwind CSS, ECharts charts, 213 local WebP base emojis, Gzip and cache headers |
| Persistence | `models/database.py` | 8 MySQL 8 tables: `live_rooms`, `live_sessions`, `chat_messages`, `gift_messages`, `room_stats`, `user_contributions`, `user_avatar_history`, `system_events` |

</details>

---

## Comparison with saermart/DouyinLiveWebFetcher

DouyinLiveHub builds on [saermart/DouyinLiveWebFetcher](https://github.com/saermart/DouyinLiveWebFetcher). Use the upstream CLI tool if you want only a terminal readout for one room. Use DouyinLiveHub if you want persistent multi-room tracking and local analytics in a browser.

| Capability | DouyinLiveHub | saermart/DouyinLiveWebFetcher |
| :--- | :--- | :--- |
| Multi-room 24/7 polling | Tracks multiple rooms, connects on stream start, and staggers probes with random jitter | Runs manually for one room |
| Storage and history | Persists 8 tables in MySQL 8 with session, range, user, and avatar/nickname history queries | Prints to terminal unless you build storage |
| Web UI and charts | Console, live room feed, ECharts dashboard, and viewer cards with vendored frontend libraries | No web interface |
| Cookie management | Web multi-cookie pool with round-robin, least-loaded, failover, and cooldown logic | Uses a guest `ttwid` cookie |
| Gift unpacking and dedupe | 1,882-entry gift catalog for DIY box unpacking, BUFF skin pricing, and `trace_id` reconnect dedupe | Reads raw single-packet fields only |
| Danmaku rendering | Renders official emojis, rich text, and stickers using 213 local WebP base emoji files | Plain text output |
| Deployment and access | Docker Compose setup, login protection, and runtime HTTP/SOCKS5 proxy settings | Manual local Python setup |

---

## Quick start

### Recommended: Docker Compose

> [!IMPORTANT]
> Edit `.env` to replace the placeholder `SECRET_KEY`, login credentials, and MySQL passwords before starting Compose. `docker-compose.yml` publishes port `7654` on all host interfaces by default.

```bash
git clone https://github.com/lln556/DouyinLiveHub.git
cd DouyinLiveHub
cp .env.example .env
# Edit .env to set SECRET_KEY, AUTH_USERNAME, AUTH_PASSWORD, and MySQL passwords
docker compose up -d --build
```

Open `http://localhost:7654` once both containers are healthy. If login credentials are set, the app redirects to `/login`.

> [!TIP]
> Starting in May 2026, guest connections may not receive gift payloads. Add a browser Cookie under **Cookie settings** in the web console, or configure the multi-cookie pool when monitoring multiple rooms.

<details>
<summary>View minimum .env variables (full reference in .env.example)</summary>

```env
APP_PORT=7654
SECRET_KEY=replace-with-a-random-string
AUTH_USERNAME=admin
AUTH_PASSWORD=replace-with-a-strong-password
MYSQL_ROOT_PASSWORD=replace-with-root-password
MYSQL_PASSWORD=replace-with-db-password
# Optional. Configure if gift events stop arriving, or manage cookies in the web console.
DOUYIN_COOKIE=
```

See [`.env.example`](.env.example) for the full configuration reference.

</details>

<details>
<summary>Alternative: local installation with uv (Python 3.11+ / MySQL 8)</summary>

Ensure you have Python 3.11+, `uv`, and a reachable MySQL 8 database, then update `DATABASE_URL`, `SECRET_KEY`, and login credentials in `.env`.

```bash
git clone https://github.com/lln556/DouyinLiveHub.git
cd DouyinLiveHub
cp .env.example .env
# Update DATABASE_URL, SECRET_KEY, and login credentials in .env
./scripts/install.sh
./scripts/init-db.sh
./scripts/run.sh
```

</details>

---

## Live detection

Each monitor keeps the latest numeric room ID from the live page or enter response in memory. While the ID is fresh, the monitor checks Reflow first. It connects immediately only when Reflow confirms that the same ID is live. The cache stores no cookies or live status and clears on restart.

A broadcaster can start a new session while the previous ID still shows an ended stream. If Reflow reports an ended stream, returns a different ID, times out, or sends an invalid response, the monitor checks the page and, if needed, enter in the same cycle. These checks refresh the ID. A Reflow miss adds one request and cannot end a session on its own.

The monitor passes the newly confirmed room ID to the WebSocket connection. The cookie pool still selects credentials for each connection. When a status check fails or returns an empty response, the monitor retries after 3 seconds and then 5 seconds before resuming the regular interval. Failed checks do not count as evidence that a stream ended.

| Setting | Purpose |
| --- | --- |
| `MONITOR_STATUS_POLL_INTERVAL` | Regular polling interval in seconds. The default is 60 seconds. The example configuration sets 90 seconds. |
| `MONITOR_PEAK_POLL_INTERVAL` | Polling interval around typical start times. Defaults to 12 seconds. Set to 0 to disable the speedup. |
| `MONITOR_REFLOW_ENABLED` | Defaults to `True`. Set to `False` to use only the page and enter checks. |
| `MONITOR_REFLOW_CACHE_TTL` | Room ID cache lifetime in seconds. Defaults to 300. Set to 0 to disable caching and Reflow. |

When polling starts, the monitor reads the room's last 30 sessions. If streams began within 30 minutes of the current time of day on at least two days in the past 14 days, it uses the shorter interval. This increases request volume during those periods. Network latency, jitter, and staggering across rooms affect the actual interval.

The `ws_open` and `first_message` events in `system_events` store the platform start time, detection time, connection time, and first nonempty message time in `event_data` as Unix seconds. The `source` field identifies which check confirmed the stream as live (`reflow`, `page`, or `enter`). Unknown platform start times stay null. Session statistics still start when the monitor creates the local session.

## Testing and quality

The repository includes unit, API integration, and Playwright browser E2E tests. At the current commit, the suite contains **35 test files and 896 pytest cases**.

> [!CAUTION]
> `tests/.env.test` targets an isolated `douyin_live_test` database on `localhost:3307` (separate from the default Compose MySQL mapping on `127.0.0.1:3306`). `tests/conftest.py` truncates all 8 application tables before every test, so never point it at a database holding real records.

<details>
<summary>View test layer commands and E2E prerequisites</summary>

Running `./scripts/test.sh e2e` or the default full run requires Playwright Chromium and a running app server. See [`docs/playwright-harness-design.md`](docs/playwright-harness-design.md) for setup details.

```bash
# Run unit tests (no browser required)
./scripts/test.sh unit

# Run API integration tests
./scripts/test.sh integration

# Run Playwright browser E2E tests (requires Chromium and a running app)
./scripts/test.sh e2e

# Run the full suite
./scripts/test.sh

# Verify the exact collected test count
uv run pytest --collect-only -q tests/
```

</details>

---

## FAQ

<details>
<summary>Why do chat messages arrive while gift events are missing?</summary>

Starting in May 2026, guest connections may not receive gift payloads. Log in at `https://live.douyin.com/`, copy the Cookie header from your browser developer tools, and add it in the web console Cookie settings. Use the multi-cookie pool if you monitor several rooms concurrently.

</details>

<details>
<summary>How do I fix pricing for a new skin or box gift?</summary>

Set `GIFT_PRICE_OVERRIDES` in `.env` with a JSON object mapping gift names to diamond prices, such as `GIFT_PRICE_OVERRIDES={"GiftName": 999}`. Keep `GIFT_PACKET_SAMPLING_ENABLED=True` to inspect privacy-scrubbed payload structures in `logs/gift_packet_samples.jsonl`.

</details>

<details>
<summary>How can the Docker container reach a proxy running on the host?</summary>

Set the proxy host to `host.docker.internal` in `.env` or the web UI, and allow LAN connections in your host proxy client. `docker-compose.yml` already maps `host.docker.internal:host-gateway`.

</details>

<details>
<summary>How do I control data retention or back up the database?</summary>

Set `DATA_RETENTION_DAYS` in `.env` or the web settings dialog (`90` days by default; `0` disables scheduled cleanup). Scheduled cleanup prunes expired records from `chat_messages`, `gift_messages`, `room_stats`, `system_events`, and `user_avatar_history` in bounded batches, deleting unreferenced local cached avatar files under `data/avatars/` while exempting active live sessions for chat and gift records. Run `scripts/backup_db.sh` for database backups.

</details>

---

## Disclaimer

This project is intended strictly for personal study and technical research. The following uses are prohibited:

- Commercial monetization, lead generation, or reselling collected data.
- Disrupting Douyin or third-party systems, abusing platform services, or bypassing platform controls.
- Unauthorized collection, theft, trading, or misuse of personal information, privacy data, or login credentials.
- Any activity that violates applicable local or national laws.

Users assume full legal responsibility for how they run this software. The maintainers are not liable for misuse.

If any part of this repository infringes your rights, open an issue to contact the maintainers for prompt review.

---

## Credits and license

- Built on [saermart/DouyinLiveWebFetcher](https://github.com/saermart/DouyinLiveWebFetcher) under the [GNU Affero General Public License v3.0](LICENSE).
- The embedded gift ID catalog references the MIT-licensed `opedium/Barra` seed data and public gift catalog structure.

<div align="center">
  <br />
  <sub>If this repository helps your learning or personal workflow, consider leaving a Star on GitHub.</sub>
</div>
