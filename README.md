# GMGN OpenAPI Case S1: EARLY[FOLLOW] Compose Pack

This folder is a **self-contained**, compose-ready runtime for the same `EARLY[FOLLOW]` scanner behavior.

You can run it as its own service from inside this directory.

By default it runs:
- follow-wallet discovery
- 1-minute confirmation flow

All scan logic needed by this case is bundled inside this folder (so you can deploy just this directory on a server without the repo root).

## Why this case is worth submitting

- Same runtime behavior as the root scanner, but isolated in one folder.
- Can be started with `docker-compose up -d --build`.
- Keeps Telegram push and scanner state local to this case directory.
- Uses only `GMGN_API_KEY` plus one Telegram target.

## Folder layout

```text
gmgn_openapi_case_s1_cluster_scout/
  Dockerfile
  .dockerignore
  docker-compose.yml
  .env.example
  scan_market.py
  follow_wallet_loop.py
  README.md
  reports/
  agent_system/
  gmgn_strategy/
  strategy_config.json
```

## Runtime

The compose service starts `follow_wallet_loop.py`, which continuously calls the local `scan_market.py` via:

- config: `strategy_config.json`
- interval: `60s`
- max candidates: `100`

The strategy config is the same `EARLY[FOLLOW]` setup you already use in the root repo:

- discovery: `follow-wallet` buys
- chains: `sol`, `bsc`
- loopback window: `3m`
- market cap: `80k` to `500k`
- liquidity floor: `20k`
- Solana token age override: `>= 5m`

## Telegram push

Supported environment variables:

- `TELEGRAM_ENABLED=true`
- `TELEGRAM_BOT_TOKEN=...`
- `TELEGRAM_CHAT_ID=...`
- `TELEGRAM_DEDUPE_SECONDS=1800`
- `SCAN_STATE_PATH=...`

This pack uses one Telegram target only: `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID`.

Because this runtime uses `follow-wallet`, your `gmgn-cli` typically also requires `GMGN_PRIVATE_KEY`.

## Requirements

- Docker + Docker Compose (recommended path)
- Python 3.11+ (if running without Docker)
- `GMGN_API_KEY`
- `GMGN_PRIVATE_KEY` (commonly required by `gmgn-cli` for follow-wallet)
- Optional Telegram envs (see above)

## Quick start

### 1. Ensure `gmgn-cli` is available

```bash
npm install -g gmgn-cli
```

### 2. Configure credentials

For Docker Compose, put your values in `.env`.

Example local `.env`:

```bash
GMGN_API_KEY=your_key_here
GMGN_PRIVATE_KEY="-----BEGIN PRIVATE KEY-----\n...\n-----END PRIVATE KEY-----"
TELEGRAM_ENABLED=true
TELEGRAM_BOT_TOKEN=your_bot_token
TELEGRAM_CHAT_ID=your_chat_id
```

The compose file reads this case-local `.env` automatically.

### 3. Run the case with Docker Compose

```bash
cd gmgn_openapi_case_s1_cluster_scout
docker-compose up -d --build
```

Logs:

```bash
docker-compose logs -f cluster-scout
```

### 4. Run the same mode without Docker

For non-Docker runs, export the same values into your shell first:

```bash
cd gmgn_openapi_case_s1_cluster_scout
set -a
source .env
set +a
```

Then start the loop directly from this folder:

```bash
python3 follow_wallet_loop.py --interval 60 --max-candidates 100
```

## Case-local state

Runtime files stay inside `reports/`:

- scanner pending state
- Telegram dedupe state
- default `SCAN_STATE_PATH`

Your `.env` stays in the case folder and is not copied into the image build.

## Setup

```bash
cp .env.example .env
```
