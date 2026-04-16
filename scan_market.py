from __future__ import annotations

import argparse
import os
from pathlib import Path
import time

from agent_system.store import ObservationStore, StrategyObservation, resolve_agent_db_path
from gmgn_strategy.discovery import (
    as_bool,
    build_manual_candidates,
    build_trending_candidates,
    load_discovery_config,
    load_trending_discovery_configs,
    trending_query_payload,
)
from gmgn_strategy.gmgn import (
    build_market_context,
    fetch_follow_wallet_trades,
    fetch_recent_1m_kline,
    fetch_token_security,
    fetch_token_info,
    merge_market_candidates,
)
from gmgn_strategy.notify import load_state, load_telegram_config, maybe_send_telegram_alert, save_state
from gmgn_strategy.pending import (
    PENDING_CANDIDATES_KEY,
    forget_pending_candidate,
    load_pending_candidates,
    pending_candidate_key,
    prune_pending_candidates,
    remember_pending_candidate,
)
from gmgn_strategy.strategy import StrategyConfig, evaluate_candle

DEFAULT_PENDING_TTL_SECONDS = 30 * 60
DEFAULT_PENDING_MAX_CANDIDATES = 200


def run_scan(config_path: str | Path, *, show_all: bool = False, max_candidates: int = 100) -> int:
    strategy = StrategyConfig.load(config_path)
    discovery = load_discovery_config(config_path)
    state_path = Path(os.getenv("SCAN_STATE_PATH", ".scan_state.json"))
    state = load_state(state_path)
    telegram_cfg = load_telegram_config(
        enabled=os.getenv("TELEGRAM_ENABLED", "true").strip().lower() not in {"0", "false", "no"},
        bot_token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
        chat_id=os.getenv("TELEGRAM_CHAT_ID", ""),
        targets=os.getenv("TELEGRAM_TARGETS", ""),
        dedupe_seconds=int(os.getenv("TELEGRAM_DEDUPE_SECONDS", "900")),
        state_path=state_path,
    )
    observation_store: ObservationStore | None = None
    try:
        observation_store = ObservationStore(resolve_agent_db_path(state_path.parent))
    except Exception as exc:
        if show_all:
            print(f"agent_store_init_error={exc}")
    chains = discovery.get("chains") or ["sol"]
    follow_cfg = discovery.get("follow_wallet") or {}
    trending_cfgs = load_trending_discovery_configs(discovery)
    pending_ttl_seconds = int(
        discovery.get("pending_ttl_seconds")
        or follow_cfg.get("pending_ttl_seconds")
        or DEFAULT_PENDING_TTL_SECONDS
    )
    pending_max_candidates = int(
        discovery.get("pending_max_candidates")
        or follow_cfg.get("pending_max_candidates")
        or DEFAULT_PENDING_MAX_CANDIDATES
    )
    now_ts = int(time.time())

    raw_candidates = build_manual_candidates(discovery, [str(chain).strip() for chain in chains])
    for chain in chains:
        chain_str = str(chain)
        follow_rows: list[dict] = []
        if as_bool(follow_cfg.get("enabled"), True):
            follow_rows = fetch_follow_wallet_trades(
                chain=chain_str,
                limit=int(follow_cfg.get("limit") or 100),
                wallet=str(follow_cfg.get("wallet") or "").strip() or None,
                side=str(follow_cfg.get("side") or "buy").strip() or None,
                min_amount_usd=float(follow_cfg["min_amount_usd"]) if "min_amount_usd" in follow_cfg else None,
                max_amount_usd=float(follow_cfg["max_amount_usd"]) if "max_amount_usd" in follow_cfg else None,
            )
        deduped_rows = merge_market_candidates(
            [
                {
                    "chain": chain_str,
                    "address": str(item.get("base_address") or "").strip(),
                    "_follow_trade": item,
                    "source": "follow_wallet",
                }
                for item in follow_rows
                if str(item.get("base_address") or "").strip()
            ]
        )
        for item in deduped_rows:
            remember_pending_candidate(
                state,
                chain=chain_str,
                address=str(item["address"]),
                now_ts=now_ts,
                ttl_seconds=pending_ttl_seconds,
                source=str(item.get("source") or "follow_wallet"),
            )
        raw_candidates.extend(deduped_rows)

    for trending_cfg in trending_cfgs:
        if not as_bool(trending_cfg.get("enabled"), True):
            continue
        query = trending_query_payload(trending_cfg)
        configured_chain = str(
            trending_cfg.get("network")
            or trending_cfg.get("chain")
            or query.get("network")
            or query.get("chain")
            or ""
        ).strip()
        candidate_chains = [configured_chain] if configured_chain else [str(chain).strip() for chain in chains]
        ttl_seconds = int(trending_cfg.get("pending_ttl_seconds") or pending_ttl_seconds)
        for chain_str in candidate_chains:
            trending_rows = merge_market_candidates(build_trending_candidates(chain_str, trending_cfg))
            for item in trending_rows:
                remember_pending_candidate(
                    state,
                    chain=chain_str,
                    address=str(item["address"]),
                    now_ts=now_ts,
                    ttl_seconds=ttl_seconds,
                    source=str(item.get("source") or "trending"),
                )
            raw_candidates.extend(trending_rows)

    pending_candidates = load_pending_candidates(state, now_ts)
    candidates = merge_market_candidates(raw_candidates, pending_candidates)
    candidates = candidates[: max(1, max_candidates)]
    print(
        f"fresh_candidates={len(raw_candidates)} "
        f"pending_candidates={len(pending_candidates)} "
        f"candidates={len(candidates)}"
    )

    triggered_count = 0
    for item in candidates:
        chain = str(item["chain"])
        address = str(item["address"])
        chain_strategy = strategy.for_chain(chain)
        try:
            info = fetch_token_info(chain, address)
            security = fetch_token_security(chain, address)
            context = build_market_context(info, security)
            candles = fetch_recent_1m_kline(chain, address, 180)
            if len(candles) < max(chain_strategy.lookback_minutes, 5) + 1:
                if show_all:
                    print(f"skip {chain} {context.symbol or address} failures=not_enough_candles")
                continue
            result = evaluate_candle(candles, len(candles) - 1, context, chain_strategy)
        except Exception as exc:
            if show_all:
                print(f"{chain}:{address} error={exc}")
            continue

        if result.triggered or "honeypot" in result.failures:
            forget_pending_candidate(state, chain=chain, address=address)

        if observation_store is not None:
            try:
                entry_price_usd = (
                    result.market_cap_usd / context.circulating_supply
                    if context.circulating_supply > 0
                    else 0.0
                )
                observation_store.upsert_observation(
                    StrategyObservation(
                        strategy_name="EARLY[FOLLOW]",
                        timeframe="1m",
                        chain=chain,
                        address=address,
                        symbol=context.symbol or address,
                        source=str(item.get("source") or "unknown"),
                        observation_time_ms=result.signal_time_ms,
                        scan_time_ms=int(time.time() * 1000),
                        triggered=result.triggered,
                        failures=result.failures,
                        market_cap_usd=result.market_cap_usd,
                        liquidity_usd=context.liquidity_usd,
                        token_age_minutes=result.token_age_minutes,
                        breakout_pct=result.breakout_pct,
                        reclaim_from_low_pct=result.reclaim_from_low_pct,
                        close_change_3m_pct=result.close_change_3m_pct,
                        close_change_5m_pct=result.close_change_5m_pct,
                        top_10_holder_rate=context.top_10_holder_rate,
                        top_bundler_trader_percentage=context.top_bundler_trader_percentage,
                        entry_price_usd=entry_price_usd,
                        circulating_supply=context.circulating_supply,
                    )
                )
            except Exception as exc:
                if show_all:
                    print(f"agent_store_write_error={chain}:{address}:{exc}")

        if not result.triggered and not show_all:
            continue

        status = "TRIGGER" if result.triggered else "skip"
        print(
            f"{status} {chain} {context.symbol or address} "
            f"time={result.format_time()} "
            f"mc={result.market_cap_usd:,.0f} "
            f"age={result.token_age_minutes:.1f}m "
            f"liq={context.liquidity_usd:,.0f} "
            f"top10={context.top_10_holder_rate:.2f} "
            f"bundler={context.top_bundler_trader_percentage:.2f} "
            f"breakout={result.breakout_pct:.1f}% "
            f"reclaim={result.reclaim_from_low_pct:.1f}% "
            f"3m={result.close_change_3m_pct:.1f}% "
            f"5m={result.close_change_5m_pct:.1f}% "
            f"failures={','.join(result.failures) if result.failures else '-'}"
        )
        if result.triggered:
            try:
                sent = maybe_send_telegram_alert(
                    telegram_cfg,
                    chain=chain,
                    symbol=context.symbol or address,
                    address=address,
                    result=result,
                )
            except Exception as exc:
                print(f"telegram_error={exc}")
            else:
                if sent:
                    print(f"telegram_sent={chain}:{address}")
            triggered_count += 1

    latest_state = load_state(state_path)
    merged_state = latest_state if isinstance(latest_state, dict) else {}
    merged_state[PENDING_CANDIDATES_KEY] = state.get(PENDING_CANDIDATES_KEY, {})
    pending_count = prune_pending_candidates(merged_state, int(time.time()), pending_max_candidates)
    save_state(state_path, merged_state)
    print(f"triggered={triggered_count}")
    print(f"pending_retained={pending_count}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Scan GMGN follow-wallet candidates for launch confirms.")
    parser.add_argument("--config", default="strategy_config.json", help="Strategy config path")
    parser.add_argument("--show-all", action="store_true", help="Print non-triggered candidates too")
    parser.add_argument(
        "--max-candidates",
        type=int,
        default=100,
        help="Maximum candidates to evaluate after dedupe",
    )
    args = parser.parse_args()
    return run_scan(args.config, show_all=args.show_all, max_candidates=args.max_candidates)


if __name__ == "__main__":
    raise SystemExit(main())

