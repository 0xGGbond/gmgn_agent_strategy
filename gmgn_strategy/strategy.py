from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from zoneinfo import ZoneInfo
import json
from pathlib import Path


CHAIN_OVERRIDE_FIELDS = {
    "min_market_cap_usd",
    "max_market_cap_usd",
    "min_liquidity_usd",
    "min_token_age_minutes",
    "breakout_pct_min",
    "reclaim_from_low_pct_min",
    "close_change_3m_pct_min",
    "close_change_5m_pct_min",
    "max_top_10_holder_rate",
    "max_top_bundler_trader_percentage",
}


def pct_change(current: float, previous: float) -> float:
    if previous <= 0:
        return 0.0
    return ((current / previous) - 1.0) * 100.0


@dataclass(frozen=True)
class Candle:
    time_ms: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    amount: float = 0.0


@dataclass(frozen=True)
class MarketContext:
    address: str
    symbol: str
    circulating_supply: float
    creation_timestamp: int
    is_honeypot: bool
    liquidity_usd: float = 0.0
    top_10_holder_rate: float = 0.0
    top_bundler_trader_percentage: float = 0.0


@dataclass(frozen=True)
class StrategyConfig:
    lookback_minutes: int
    min_market_cap_usd: float
    max_market_cap_usd: float | None
    min_liquidity_usd: float
    min_token_age_minutes: float
    breakout_pct_min: float
    reclaim_from_low_pct_min: float
    close_change_3m_pct_min: float
    close_change_5m_pct_min: float
    max_top_10_holder_rate: float | None
    max_top_bundler_trader_percentage: float | None
    chain_overrides: dict[str, dict[str, float | None]]

    @classmethod
    def load(cls, path: str | Path) -> "StrategyConfig":
        payload = json.loads(Path(path).read_text())
        return cls(
            lookback_minutes=max(1, int(payload["lookback_minutes"])),
            min_market_cap_usd=float(payload["min_market_cap_usd"]),
            max_market_cap_usd=(
                float(payload["max_market_cap_usd"])
                if payload.get("max_market_cap_usd") is not None
                else None
            ),
            min_liquidity_usd=float(payload["min_liquidity_usd"]),
            min_token_age_minutes=float(payload.get("min_token_age_minutes") or 0.0),
            breakout_pct_min=float(payload["breakout_pct_min"]),
            reclaim_from_low_pct_min=float(payload["reclaim_from_low_pct_min"]),
            close_change_3m_pct_min=float(payload["close_change_3m_pct_min"]),
            close_change_5m_pct_min=float(payload["close_change_5m_pct_min"]),
            max_top_10_holder_rate=(
                float(payload["max_top_10_holder_rate"])
                if payload.get("max_top_10_holder_rate") is not None
                else None
            ),
            max_top_bundler_trader_percentage=(
                float(payload["max_top_bundler_trader_percentage"])
                if payload.get("max_top_bundler_trader_percentage") is not None
                else None
            ),
            chain_overrides={
                str(chain).strip().lower(): {
                    str(key): float(value) if value is not None else None
                    for key, value in settings.items()
                    if str(key) in CHAIN_OVERRIDE_FIELDS
                }
                for chain, settings in (payload.get("chain_overrides") or {}).items()
                if isinstance(settings, dict)
            },
        )

    def for_chain(self, chain: str | None) -> "StrategyConfig":
        normalized = str(chain or "").strip().lower()
        if not normalized:
            return self
        overrides = self.chain_overrides.get(normalized)
        if not overrides:
            return self

        resolved: dict[str, float | None] = {}
        for field_name in CHAIN_OVERRIDE_FIELDS:
            if field_name in overrides:
                resolved[field_name] = overrides[field_name]
        return replace(self, **resolved)


@dataclass(frozen=True)
class SignalResult:
    triggered: bool
    signal_time_ms: int
    market_cap_usd: float
    token_age_minutes: float
    breakout_pct: float
    reclaim_from_low_pct: float
    close_change_3m_pct: float
    close_change_5m_pct: float
    failures: tuple[str, ...]

    def format_time(self, timezone: str = "Asia/Shanghai") -> str:
        dt = datetime.fromtimestamp(self.signal_time_ms / 1000, tz=ZoneInfo(timezone))
        return dt.strftime("%Y-%m-%d %H:%M:%S %Z")


def build_candles(payload: list[dict[str, object]]) -> list[Candle]:
    return [
        Candle(
            time_ms=int(item["time"]),
            open=float(item["open"]),
            high=float(item["high"]),
            low=float(item["low"]),
            close=float(item["close"]),
            volume=float(item.get("volume") or 0.0),
            amount=float(item.get("amount") or 0.0),
        )
        for item in payload
    ]


def market_cap_usd_at(context: MarketContext, candle: Candle) -> float:
    return candle.close * context.circulating_supply


def token_age_minutes_at(context: MarketContext, candle: Candle) -> float:
    return (candle.time_ms / 1000 - context.creation_timestamp) / 60.0


def evaluate_candle(
    candles: list[Candle],
    index: int,
    context: MarketContext,
    config: StrategyConfig,
) -> SignalResult:
    candle = candles[index]
    failures: list[str] = []
    market_cap_usd = market_cap_usd_at(context, candle)
    token_age_minutes = token_age_minutes_at(context, candle)

    breakout_pct = 0.0
    reclaim_from_low_pct = 0.0
    close_change_3m_pct = 0.0
    close_change_5m_pct = 0.0

    if context.is_honeypot:
        failures.append("honeypot")
    if market_cap_usd < config.min_market_cap_usd:
        failures.append("market_cap")
    if config.max_market_cap_usd is not None and market_cap_usd > config.max_market_cap_usd:
        failures.append("market_cap")
    if context.liquidity_usd < config.min_liquidity_usd:
        failures.append("liquidity")
    if token_age_minutes < config.min_token_age_minutes:
        failures.append("token_age")
    if (
        config.max_top_10_holder_rate is not None
        and context.top_10_holder_rate > config.max_top_10_holder_rate
    ):
        failures.append("top_10_holder_rate")
    if (
        config.max_top_bundler_trader_percentage is not None
        and context.top_bundler_trader_percentage > config.max_top_bundler_trader_percentage
    ):
        failures.append("bundler")
    if index < config.lookback_minutes:
        failures.append("lookback")
    if index < 5:
        failures.append("close_change_window")

    if "lookback" not in failures and "close_change_window" not in failures:
        lookback_window = candles[index - config.lookback_minutes : index]
        lookback_high = max(item.high for item in lookback_window)
        lookback_low = min(item.low for item in lookback_window)
        breakout_pct = pct_change(candle.close, lookback_high)
        reclaim_from_low_pct = pct_change(candle.close, lookback_low)
        close_change_3m_pct = pct_change(candle.close, candles[index - 3].close)
        close_change_5m_pct = pct_change(candle.close, candles[index - 5].close)

        if breakout_pct < config.breakout_pct_min:
            failures.append("breakout")
        if reclaim_from_low_pct < config.reclaim_from_low_pct_min:
            failures.append("reclaim")
        if close_change_3m_pct < config.close_change_3m_pct_min:
            failures.append("close_change_3m")
        if close_change_5m_pct < config.close_change_5m_pct_min:
            failures.append("close_change_5m")

    return SignalResult(
        triggered=not failures,
        signal_time_ms=candle.time_ms,
        market_cap_usd=market_cap_usd,
        token_age_minutes=token_age_minutes,
        breakout_pct=breakout_pct,
        reclaim_from_low_pct=reclaim_from_low_pct,
        close_change_3m_pct=close_change_3m_pct,
        close_change_5m_pct=close_change_5m_pct,
        failures=tuple(failures),
    )


def replay_first_signal(
    candles: list[Candle],
    context: MarketContext,
    config: StrategyConfig,
) -> SignalResult | None:
    for index in range(len(candles)):
        result = evaluate_candle(candles, index, context, config)
        if result.triggered:
            return result
    return None

