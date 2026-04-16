from __future__ import annotations

import json
import subprocess
import time

from .strategy import Candle, MarketContext, build_candles


def as_float(value: object, default: float = 0.0) -> float:
    if value is None:
        return default
    if isinstance(value, bool):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def run_gmgn_json_command(args: list[str]) -> dict:
    try:
        completed = subprocess.run(
            args,
            check=True,
            capture_output=True,
            text=True,
        )
    except subprocess.CalledProcessError as exc:
        stderr = (exc.stderr or "").strip()
        stdout = (exc.stdout or "").strip()
        details = stderr or stdout or f"exit status {exc.returncode}"
        cmd = " ".join(args)
        raise RuntimeError(f"gmgn command failed: {cmd} :: {details}") from exc
    return json.loads(completed.stdout)


def fetch_token_info(chain: str, address: str) -> dict:
    return run_gmgn_json_command(
        ["gmgn-cli", "token", "info", "--chain", chain, "--address", address, "--raw"]
    )


def fetch_token_security(chain: str, address: str) -> dict:
    return run_gmgn_json_command(
        ["gmgn-cli", "token", "security", "--chain", chain, "--address", address, "--raw"]
    )


def fetch_kline(chain: str, address: str, resolution: str, from_ts: int, to_ts: int) -> list[Candle]:
    payload = run_gmgn_json_command(
        [
            "gmgn-cli",
            "market",
            "kline",
            "--chain",
            chain,
            "--address",
            address,
            "--resolution",
            resolution,
            "--from",
            str(from_ts),
            "--to",
            str(to_ts),
            "--raw",
        ]
    )
    return build_candles(payload["list"])


def fetch_trending_tokens(
    chain: str,
    interval: str,
    limit: int,
    order_by: str | None = None,
    direction: str | None = None,
    filters: list[str] | None = None,
    platforms: list[str] | None = None,
) -> list[dict]:
    args = [
        "gmgn-cli",
        "market",
        "trending",
        "--chain",
        chain,
        "--interval",
        interval,
        "--limit",
        str(limit),
        "--raw",
    ]
    if order_by:
        args.extend(["--order-by", order_by])
    if direction:
        args.extend(["--direction", direction])
    for item in filters or []:
        args.extend(["--filter", item])
    for item in platforms or []:
        args.extend(["--platform", item])
    payload = run_gmgn_json_command(args)
    rank = (((payload.get("data") or {}).get("rank")) if isinstance(payload, dict) else None) or []
    return [item for item in rank if isinstance(item, dict)]


def fetch_follow_wallet_trades(
    chain: str,
    limit: int,
    *,
    wallet: str | None = None,
    side: str | None = None,
    min_amount_usd: float | None = None,
    max_amount_usd: float | None = None,
) -> list[dict]:
    args = [
        "gmgn-cli",
        "track",
        "follow-wallet",
        "--chain",
        chain,
        "--limit",
        str(limit),
        "--raw",
    ]
    if wallet:
        args.extend(["--wallet", wallet])
    if side:
        args.extend(["--side", side])
    if min_amount_usd is not None:
        args.extend(["--min-amount-usd", str(min_amount_usd)])
    if max_amount_usd is not None:
        args.extend(["--max-amount-usd", str(max_amount_usd)])
    payload = run_gmgn_json_command(args)
    rows = payload.get("list") if isinstance(payload, dict) else None
    return [item for item in (rows or []) if isinstance(item, dict)]


def fetch_trenches_tokens(
    chain: str,
    types: list[str],
    limit: int,
    sort_by: str | None = None,
    direction: str | None = None,
) -> list[dict]:
    args = [
        "gmgn-cli",
        "market",
        "trenches",
        "--chain",
        chain,
        "--limit",
        str(limit),
        "--raw",
    ]
    for item in types:
        args.extend(["--type", item])
    if sort_by:
        args.extend(["--sort-by", sort_by])
    if direction:
        args.extend(["--direction", direction])
    payload = run_gmgn_json_command(args)
    rows: list[dict] = []
    if not isinstance(payload, dict):
        return rows
    for key in types:
        values = payload.get(key) or []
        if isinstance(values, list):
            rows.extend(item for item in values if isinstance(item, dict))
    return rows


def merge_market_candidates(*groups: list[dict]) -> list[dict]:
    merged: list[dict] = []
    seen: set[str] = set()
    for group in groups:
        for item in group:
            chain = str(item.get("chain") or "").strip()
            address = str(item.get("address") or "").strip()
            if not chain or not address:
                continue
            key = f"{chain}:{address}"
            if key in seen:
                continue
            seen.add(key)
            merged.append(item)
    return merged


def build_market_context(info: dict, security: dict | None = None) -> MarketContext:
    circulating_supply = float(info.get("circulating_supply") or info.get("total_supply") or 0)
    security_payload = security if isinstance(security, dict) else {}
    is_honeypot = bool(security_payload.get("is_honeypot") or security_payload.get("honeypot"))
    stat = info.get("stat") if isinstance(info.get("stat"), dict) else {}
    pool = info.get("pool") if isinstance(info.get("pool"), dict) else {}
    return MarketContext(
        address=str(info["address"]),
        symbol=str(info.get("symbol") or ""),
        circulating_supply=circulating_supply,
        creation_timestamp=int(info.get("creation_timestamp") or info.get("open_timestamp") or 0),
        is_honeypot=is_honeypot,
        liquidity_usd=as_float(info.get("liquidity") or pool.get("liquidity")),
        top_10_holder_rate=as_float(stat.get("top_10_holder_rate")),
        top_bundler_trader_percentage=as_float(stat.get("top_bundler_trader_percentage")),
    )


def fetch_live_market_context(chain: str, address: str) -> MarketContext:
    info = fetch_token_info(chain, address)
    security = fetch_token_security(chain, address)
    return build_market_context(info, security)


def fetch_recent_1m_kline(chain: str, address: str, minutes: int) -> list[Candle]:
    now_ts = int(time.time())
    from_ts = now_ts - (minutes * 60)
    return fetch_kline(chain, address, "1m", from_ts, now_ts)

