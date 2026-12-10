# DouyinLiveHub

[简体中文](README.md) | English

DouyinLiveHub is a self-hosted web archive for public Douyin livestream interactions, built for personal study and technical research. It runs on Python, Flask, Socket.IO, Protobuf, and MySQL 8 with Docker Compose, storing danmaku, gifts, likes, and session metrics locally for live monitoring and historical review.

[![Python](https://img.shields.io/badge/Python-3.11%2B-blue)](https://www.python.org/downloads/)
[![Flask](https://img.shields.io/badge/Flask-3.0%2B-green)](https://flask.palletsprojects.com/)
[![Docker](https://img.shields.io/badge/Docker-Compose-2496ED)](https://docs.docker.com/compose/)
[![License](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](LICENSE)

> All screenshots use sanitized mock data. Streamer names, viewer names, and gift logs shown below are fictional.

## Comparison with saermart/DouyinLiveWebFetcher

DouyinLiveHub builds on [saermart/DouyinLiveWebFetcher](https://github.com/saermart/DouyinLiveWebFetcher). Use the upstream CLI tool if you want only a terminal readout for one room. Use DouyinLiveHub if you want persistent multi-room tracking and local analytics in a browser.

| Capability | DouyinLiveHub | saermart/DouyinLiveWebFetcher |
| :--- | :--- | :--- |
| Multi-room 24/7 polling | Tracks multiple rooms, connects on stream start, and staggers probes with random jitter | Runs manually for one room |
| Storage and history | Persists 7 tables in MySQL 8 with session, range, and user queries | Prints to terminal unless you build storage |
| Web UI and charts | Console, live room feed, ECharts dashboard, and viewer cards with vendored frontend libraries | No web interface |
| Cookie management | Web multi-cookie pool with round-robin, least-loaded, failover, and cooldown logic | Uses a guest `ttwid` cookie |
| Gift unpacking and dedupe | 1,882-entry gift catalog for DIY box unpacking, BUFF skin pricing, and `trace_id` reconnect dedupe | Reads raw single-packet fields only |
| Danmaku rendering | Renders official emojis, rich text, and stickers using 213 local WebP base emoji files | Plain text output |
| Deployment and access | Docker Compose setup, login protection, and runtime HTTP/SOCKS5 proxy settings | Manual local Python setup |

## Core features

### 1. Monitoring console and room lifecycle

![Monitoring console](docs/screenshots/01-home.png)

- **Status filtering and active room pinning.** Five summary cards filter rooms by home list, live monitoring, waiting, stopped or errored, and archived. Live rooms stay pinned at the top with viewer count and session diamond total.
- **Flexible room intake.** Paste a numeric room ID, a Douyin handle, a `live.douyin.com` URL, or mobile share text. The backend extracts the identifier and polls status using staggered start intervals and random jitter.
- **First-deploy onboarding and archiving.** New deployments display a setup checklist and an interactive tour on the home page. You can archive rooms, restore them later, or delete them permanently after confirmation.

### 2. Live room feed, emojis, and gift accounting

![Room detail](docs/screenshots/02-room.png)

- **Cold-start backfill and offline preview.** Opening a live room loads the 50 most recent messages before streaming new events over Socket.IO. When a host is offline, the page displays the closing messages, contribution ranking, and cumulative like ranking from the last session.
- **Emoji and badge rendering.** The web client renders official emojis, rich-text fragments, and stickers. Base official emojis load from 213 local WebP files bundled in the repository, while custom emojis and live stickers load from Douyin CDN URLs carried in stream messages.
- **DIY box unpacking and replay deduplication.** An embedded 1,882-entry catalog resolves DIY gift box contents, and BUFF tier tables price upgraded gifts. Combo effect packets (`WebcastBindingGiftMessage`) are sampled for privacy-scrubbed diagnostics and excluded from accounting, while `trace_id` checks (with a persistent `msg_id` fallback) block duplicate records across reconnects.

### 3. Multi-range analytics dashboard

![Analytics dashboard](docs/screenshots/03-stats.png)

- **Automatic default load and deep links.** Opening the stats page loads a 7-day summary across all rooms. Query parameters (`?live_id=...&range=...&session_id=...`) link directly to specific rooms, ranges, and sessions.
- **Flexible ranges and filtered per-session averages.** Filter by 7 days, 30 days, month, year, all time, or custom dates. Per-session income and like averages exclude zero-value sessions from their respective denominators, while average duration divides by sessions that have a start time.
- **Synchronized charts and leaderboards.** Switch the ECharts view between revenue, gifts, likes, and peak viewers while updating the contributor board, like board, and session table together.

### 4. Cross-room user search and scoped user cards

![User search](docs/screenshots/04-search.png)

![User card](docs/screenshots/05-user-modal.png)

- **Debounced fuzzy lookup.** Type a nickname, user ID, or Douyin ID in the room or stats page to search automatically after 350 ms. Enter a space to locate blank-nickname accounts.
- **Live and historical scopes.** Click any viewer name in the message feed, leaderboard, or search dropdown to open a profile card with level badges, totals, and timestamped chat and gift logs. Toggle between the active live session and cumulative history.

### 5. Cookie pool, proxy, and retention controls

- **Multi-cookie pool with failover.** Manage multiple browser cookies in the web console with `round_robin`, `least_loaded`, or `failover` allocation, per-entry proxy and User-Agent overrides, scheduled health checks, failure cooldowns, and automatic room reassignment. Entries persist locally in `data/cookie_pool.json` with `0600` file permissions and stay out of Git.
- **Authentication and proxy controls.** Setting `AUTH_USERNAME` and `AUTH_PASSWORD` enables `/login` protection. HTTP and SOCKS5 proxies can be updated at runtime from the web UI.
- **Price overrides and scrubbed packet sampling.** Pass JSON mappings in `GIFT_PRICE_OVERRIDES` to override diamond values for new or special gifts by name. With `GIFT_PACKET_SAMPLING_ENABLED=True`, privacy-scrubbed structures of unusual gift packets are written to `logs/gift_packet_samples.jsonl` for debugging.
- **Data retention and backups.** Configure `DATA_RETENTION_DAYS` in `.env` or the web settings dialog (`90` days by default; `0` keeps data permanently). Scheduled cleanup prunes expired records from `chat_messages`, `gift_messages`, `room_stats`, and `system_events` in bounded batches while preserving active live sessions. Run `scripts/backup_db.sh` for database backups.

## Quick start

### Option 1. Docker Compose (recommended)

Edit `.env` to replace the placeholder `SECRET_KEY`, login credentials, and MySQL passwords before starting Compose, because `docker-compose.yml` publishes port `7654` on all host interfaces by default.

```bash
git clone https://github.com/lln556/DouyinLiveHub.git
cd DouyinLiveHub
cp .env.example .env
# Edit .env to set SECRET_KEY, AUTH_USERNAME, AUTH_PASSWORD, and MySQL passwords
docker compose up -d --build
```

Open `http://localhost:7654` once both containers are healthy. If you set login credentials, the app redirects to `/login`.

Minimum required environment variables are shown below. See [`.env.example`](.env.example) for the full configuration reference.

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

### Option 2. Local installation with uv

Ensure you have Python 3.11+, `uv`, and a reachable MySQL 8 database before running these steps. Update `DATABASE_URL` and login credentials in `.env` first.

```bash
git clone https://github.com/lln556/DouyinLiveHub.git
cd DouyinLiveHub
cp .env.example .env
# Update DATABASE_URL, SECRET_KEY, and login credentials in .env
./scripts/install.sh
./scripts/init-db.sh
./scripts/run.sh
```

## Architecture and testing

The codebase is organized into four layers.

- **Protocol and fetcher layer.** `crawler/` handles WebSocket sessions, JS signature generation via `mini_racer`, and room status checks. `protobuf/` decodes binary frames with `betterproto`.
- **Service and scheduling layer.** `ws_handlers/` routes parsed messages. `services/` manages room lifecycles (`room_manager.py`), the multi-cookie pool (`cookie_pool.py`), health probes (`cookie_health.py`), SQLAlchemy persistence (`data_service.py`), and background tasks (`scheduler_service.py`).
- **Web and database layer.** `app.py` and `api/rooms.py` expose Flask HTTP endpoints and Socket.IO broadcasts backed by 7 MySQL 8 tables defined in `models/database.py` (`live_rooms`, `live_sessions`, `chat_messages`, `gift_messages`, `room_stats`, `user_contributions`, and `system_events`).
- **Bundled frontend layer.** `templates/` and `static/` use Vue, pruned Tailwind CSS, ECharts, and Socket.IO client libraries vendored under `static/vendor/`, served with Gzip compression and cache headers.

The repository includes unit, API integration, and Playwright browser E2E tests. At the current commit, the suite contains 33 test files and 849 pytest cases.

Prepare these prerequisites before running tests.

- **Isolated test database.** `tests/.env.test` targets `douyin_live_test` on `localhost:3307` (separate from the default Compose MySQL mapping on `127.0.0.1:3306`). `tests/conftest.py` truncates all 7 application tables before every test, so never point it at a database that holds real data.
- **Browser E2E setup.** Running `./scripts/test.sh e2e` or the default full run requires Playwright Chromium and a running app server. See [`docs/playwright-harness-design.md`](docs/playwright-harness-design.md) for setup details.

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

## FAQ

**Why do chat messages arrive while gift events are missing?**
Starting in May 2026, guest connections may not receive gift payloads. Log in at `https://live.douyin.com/`, copy the Cookie header from your browser developer tools, and add it in the web console Cookie settings. Use the multi-cookie pool if you monitor several rooms concurrently.

**How do I fix pricing for a new skin or box gift?**
Set `GIFT_PRICE_OVERRIDES` in `.env` with a JSON object mapping gift names to diamond prices, such as `GIFT_PRICE_OVERRIDES={"GiftName": 999}`. Keep `GIFT_PACKET_SAMPLING_ENABLED=True` to inspect privacy-scrubbed payload structures in `logs/gift_packet_samples.jsonl`.

**How can the Docker container reach a proxy running on the host?**
Set the proxy host to `host.docker.internal` in `.env` or the web UI, and allow LAN connections in your host proxy client. `docker-compose.yml` already maps `host.docker.internal:host-gateway`.

**How do I prevent automatic cleanup of old records?**
Set `DATA_RETENTION_DAYS=0` in `.env` or change the retention option in the web console. The default 90-day cleanup prunes `chat_messages`, `gift_messages`, `room_stats`, and `system_events` while protecting active live sessions.

## Disclaimer

This project is intended strictly for personal study and technical research. The following uses are prohibited:

- Commercial monetization, lead generation, or reselling collected data.
- Disrupting Douyin or third-party systems, abusing platform services, or bypassing platform controls.
- Unauthorized collection, theft, trading, or misuse of personal information, privacy data, or login credentials.
- Any activity that violates applicable local or national laws.

Users assume full legal responsibility for how they run this software. The maintainers are not liable for misuse.

If any part of this repository infringes your rights, open an issue to contact the maintainers for prompt review.

## Credits and license

- Built on [saermart/DouyinLiveWebFetcher](https://github.com/saermart/DouyinLiveWebFetcher) under the [GNU Affero General Public License v3.0](LICENSE).
- The embedded gift ID catalog references the MIT-licensed `opedium/Barra` seed data and public gift catalog structure.

If this repository helps your learning or personal workflow, consider leaving a Star on GitHub.
