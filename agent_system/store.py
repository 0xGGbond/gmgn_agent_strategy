from __future__ import annotations

from dataclasses import asdict, dataclass
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
from typing import Any

DEFAULT_AGENT_DB_NAME = ".agent_observations.sqlite3"
LABEL_HORIZONS_MINUTES = {
    "1h": 60,
    "6h": 6 * 60,
    "24h": 24 * 60,
}


@dataclass(frozen=True)
class StrategyObservation:
    strategy_name: str
    timeframe: str
    chain: str
    address: str
    symbol: str
    source: str
    observation_time_ms: int
    scan_time_ms: int
    triggered: bool
    failures: tuple[str, ...]
    market_cap_usd: float
    liquidity_usd: float
    token_age_minutes: float
    breakout_pct: float
    top_10_holder_rate: float
    top_bundler_trader_percentage: float
    entry_price_usd: float
    circulating_supply: float
    reclaim_from_low_pct: float | None = None
    close_change_3m_pct: float | None = None
    close_change_5m_pct: float | None = None
    close_change_6h_pct: float | None = None
    close_change_12h_pct: float | None = None
    latest_volume_usd: float | None = None
    avg_volume_usd: float | None = None
    volume_vs_avg: float | None = None


def resolve_agent_db_path(base_dir: str | Path | None = None) -> Path:
    override = os.getenv("AGENT_DB_PATH", "").strip()
    if override:
        return Path(override).expanduser()
    if base_dir is not None:
        return Path(base_dir) / DEFAULT_AGENT_DB_NAME
    return Path.cwd() / DEFAULT_AGENT_DB_NAME


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


class ObservationStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        with closing(_connect(self.path)) as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS strategy_observations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    strategy_name TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    chain TEXT NOT NULL,
                    address TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    source TEXT NOT NULL,
                    observation_time_ms INTEGER NOT NULL,
                    scan_time_ms INTEGER NOT NULL,
                    triggered INTEGER NOT NULL,
                    failures_json TEXT NOT NULL,
                    market_cap_usd REAL NOT NULL,
                    liquidity_usd REAL NOT NULL,
                    token_age_minutes REAL NOT NULL,
                    breakout_pct REAL NOT NULL,
                    reclaim_from_low_pct REAL,
                    close_change_3m_pct REAL,
                    close_change_5m_pct REAL,
                    close_change_6h_pct REAL,
                    close_change_12h_pct REAL,
                    latest_volume_usd REAL,
                    avg_volume_usd REAL,
                    volume_vs_avg REAL,
                    top_10_holder_rate REAL NOT NULL,
                    top_bundler_trader_percentage REAL NOT NULL,
                    entry_price_usd REAL NOT NULL,
                    circulating_supply REAL NOT NULL,
                    future_1h_max_up_pct REAL,
                    future_1h_max_drawdown_pct REAL,
                    future_6h_max_up_pct REAL,
                    future_6h_max_drawdown_pct REAL,
                    future_24h_max_up_pct REAL,
                    future_24h_max_drawdown_pct REAL,
                    label_updated_at_ts INTEGER,
                    created_at_ts INTEGER NOT NULL DEFAULT (unixepoch()),
                    UNIQUE(strategy_name, chain, address, observation_time_ms)
                );
                CREATE INDEX IF NOT EXISTS idx_strategy_observations_strategy_time
                ON strategy_observations(strategy_name, chain, observation_time_ms);
                """
            )
            conn.commit()

    def upsert_observation(self, observation: StrategyObservation) -> None:
        payload = asdict(observation)
        payload["failures_json"] = json.dumps(list(observation.failures), ensure_ascii=True)
        payload["triggered"] = 1 if observation.triggered else 0
        columns = [
            "strategy_name",
            "timeframe",
            "chain",
            "address",
            "symbol",
            "source",
            "observation_time_ms",
            "scan_time_ms",
            "triggered",
            "failures_json",
            "market_cap_usd",
            "liquidity_usd",
            "token_age_minutes",
            "breakout_pct",
            "reclaim_from_low_pct",
            "close_change_3m_pct",
            "close_change_5m_pct",
            "close_change_6h_pct",
            "close_change_12h_pct",
            "latest_volume_usd",
            "avg_volume_usd",
            "volume_vs_avg",
            "top_10_holder_rate",
            "top_bundler_trader_percentage",
            "entry_price_usd",
            "circulating_supply",
        ]
        assignments = ", ".join(
            f"{column}=excluded.{column}" for column in columns if column not in {"strategy_name", "chain", "address", "observation_time_ms"}
        )
        with closing(_connect(self.path)) as conn:
            conn.execute(
                f"""
                INSERT INTO strategy_observations ({", ".join(columns)})
                VALUES ({", ".join(":" + column for column in columns)})
                ON CONFLICT(strategy_name, chain, address, observation_time_ms)
                DO UPDATE SET {assignments}
                """,
                {column: payload.get(column) for column in columns},
            )
            conn.commit()

    def fetch_rows_for_labeling(self, *, now_ts: int, limit: int = 100) -> list[sqlite3.Row]:
        rows: list[sqlite3.Row] = []
        with closing(_connect(self.path)) as conn:
            for row in conn.execute(
                """
                SELECT *
                FROM strategy_observations
                WHERE
                    (
                        future_1h_max_up_pct IS NULL
                        AND observation_time_ms <= ?
                    )
                    OR (
                        future_6h_max_up_pct IS NULL
                        AND observation_time_ms <= ?
                    )
                    OR (
                        future_24h_max_up_pct IS NULL
                        AND observation_time_ms <= ?
                    )
                ORDER BY observation_time_ms ASC
                LIMIT ?
                """,
                (
                    (now_ts - LABEL_HORIZONS_MINUTES["1h"] * 60) * 1000,
                    (now_ts - LABEL_HORIZONS_MINUTES["6h"] * 60) * 1000,
                    (now_ts - LABEL_HORIZONS_MINUTES["24h"] * 60) * 1000,
                    max(1, limit),
                ),
            ):
                rows.append(row)
        return rows

    def update_labels(
        self, observation_id: int, *, labels: dict[str, float | None], updated_at_ts: int
    ) -> None:
        if not labels:
            return
        assignments = ", ".join(f"{column}=:{column}" for column in labels)
        payload: dict[str, Any] = dict(labels)
        payload["id"] = observation_id
        payload["label_updated_at_ts"] = updated_at_ts
        with closing(_connect(self.path)) as conn:
            conn.execute(
                f"""
                UPDATE strategy_observations
                SET {assignments},
                    label_updated_at_ts=:label_updated_at_ts
                WHERE id=:id
                """,
                payload,
            )
            conn.commit()

    def fetch_recent_rows(
        self,
        *,
        since_time_ms: int,
        strategy_name: str | None = None,
        chain: str | None = None,
    ) -> list[sqlite3.Row]:
        clauses = ["observation_time_ms >= ?"]
        params: list[Any] = [since_time_ms]
        if strategy_name:
            clauses.append("strategy_name = ?")
            params.append(strategy_name)
        if chain:
            clauses.append("chain = ?")
            params.append(chain)
        query = (
            "SELECT * FROM strategy_observations "
            f"WHERE {' AND '.join(clauses)} "
            "ORDER BY observation_time_ms DESC"
        )
        with closing(_connect(self.path)) as conn:
            return list(conn.execute(query, params))


def decode_failures(row: sqlite3.Row) -> tuple[str, ...]:
    raw = row["failures_json"]
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return ()
    if not isinstance(payload, list):
        return ()
    return tuple(str(item) for item in payload)

