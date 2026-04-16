from __future__ import annotations

import json
from pathlib import Path

from .gmgn import fetch_trending_tokens, merge_market_candidates

TRENDING_LOCAL_RANGE_FIELDS: dict[str, tuple[str, ...]] = {
    "min_marketcap": ("market_cap", "marketcap"),
    "max_marketcap": ("market_cap", "marketcap"),
    "min_liquidity": ("liquidity",),
    "max_liquidity": ("liquidity",),
    "min_holder_count": ("holder_count",),
    "max_holder_count": ("holder_count",),
    "min_swaps": ("swaps",),
    "max_swaps": ("swaps",),
    "min_volume": ("volume",),
    "max_volume": ("volume",),
}


def load_discovery_config(path: str | Path) -> dict:
    payload = json.loads(Path(path).read_text())
    discovery = payload.get("discovery") or {}
    return discovery if isinstance(discovery, dict) else {}


def as_bool(value: object, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    normalized = str(value).strip().lower()
    if not normalized:
        return default
    return normalized not in {"0", "false", "no", "off", "null", "none"}


def as_enabled_flag(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value == 1
    normalized = str(value).strip().lower()
    return normalized in {"1", "true", "yes", "on"}


def as_optional_float(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def as_str_list(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    text = str(value).strip()
    return [text] if text else []


def unique_strs(values: list[str]) -> list[str]:
    seen: set[str] = set()
    rows: list[str] = []
    for item in values:
        if item in seen:
            continue
        seen.add(item)
        rows.append(item)
    return rows


def build_manual_candidates(discovery: dict, default_chains: list[str]) -> list[dict]:
    raw = discovery.get("manual")
    if raw is None:
        raw = discovery.get("manual_candidates")

    if isinstance(raw, list):
        items = raw
    elif raw is None:
        items = []
    else:
        items = [raw]

    fallback_chains = unique_strs([str(chain).strip() for chain in default_chains if str(chain).strip()])
    candidates: list[dict] = []
    for item in items:
        enabled = True
        source = "manual"
        address = ""
        chains = fallback_chains

        if isinstance(item, dict):
            enabled = as_bool(item.get("enabled"), True)
            source = str(item.get("source") or "manual").strip() or "manual"
            address = str(item.get("address") or "").strip()
            configured_chains = unique_strs(as_str_list(item.get("chains")) + as_str_list(item.get("chain")))
            if configured_chains:
                chains = configured_chains
        else:
            address = str(item).strip()

        if not enabled or not address or not chains:
            continue
        for chain in chains:
            candidates.append(
                {
                    "chain": chain,
                    "address": address,
                    "source": source,
                }
            )
    return merge_market_candidates(candidates)


def load_trending_discovery_configs(discovery: dict) -> list[dict]:
    raw = discovery.get("trending")
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    if not isinstance(raw, dict):
        return []

    raw_queries = raw.get("queries")
    if not isinstance(raw_queries, list):
        return [raw]

    base = {key: value for key, value in raw.items() if key != "queries"}
    merged: list[dict] = []
    for item in raw_queries:
        if not isinstance(item, dict):
            continue
        merged.append({**base, **item})
    return merged


def trending_query_payload(config: dict) -> dict:
    raw = config.get("query")
    return raw if isinstance(raw, dict) else config


def trending_local_value(item: dict, field_names: tuple[str, ...]) -> float | None:
    for field_name in field_names:
        value = as_optional_float(item.get(field_name))
        if value is not None:
            return value
    return None


def trending_filter_tags(filter_query: dict) -> list[str]:
    tags: list[str] = []
    for key, value in filter_query.items():
        if key in TRENDING_LOCAL_RANGE_FIELDS:
            continue
        if as_enabled_flag(value):
            tags.append(str(key))
    return tags


def trending_matches_filter_query(item: dict, filter_query: dict, keywords: list[str]) -> bool:
    for key, field_names in TRENDING_LOCAL_RANGE_FIELDS.items():
        threshold = as_optional_float(filter_query.get(key))
        if threshold is None:
            continue
        current = trending_local_value(item, field_names)
        if current is None:
            return False
        if key.startswith("min_") and current < threshold:
            return False
        if key.startswith("max_") and current > threshold:
            return False

    if keywords:
        haystack = " ".join(
            str(item.get(field_name) or "")
            for field_name in ("symbol", "name", "address", "launchpad_platform", "exchange")
        ).lower()
        if not all(keyword.lower() in haystack for keyword in keywords):
            return False

    return True


def build_trending_candidates(chain: str, config: dict) -> list[dict]:
    query = trending_query_payload(config)
    tab = str(query.get("tab") or "trending").strip().lower()
    if tab != "trending":
        return []

    filter_query = query.get("filterQuery")
    filter_query = filter_query if isinstance(filter_query, dict) else {}
    keywords = as_str_list(query.get("keywordSearch"))
    interval = str(config.get("interval") or query.get("interval") or "24h").strip() or "24h"
    limit = max(1, int(config.get("limit") or query.get("limit") or 100))
    order_by = str(
        config.get("order_by")
        or config.get("orderBy")
        or query.get("order_by")
        or "volume"
    ).strip() or "volume"
    direction = str(config.get("direction") or query.get("direction") or "desc").strip() or "desc"
    filters = unique_strs(as_str_list(config.get("filters")) + trending_filter_tags(filter_query))
    platforms = unique_strs(
        as_str_list(config.get("platforms"))
        + as_str_list(config.get("platform"))
        + as_str_list(query.get("platforms"))
        + as_str_list(query.get("platform"))
    )
    rows = fetch_trending_tokens(
        chain=chain,
        interval=interval,
        limit=limit,
        order_by=order_by,
        direction=direction,
        filters=filters or None,
        platforms=platforms or None,
    )

    source = str(
        config.get("source")
        or config.get("id")
        or query.get("id")
        or f"trending_{interval}_{order_by}"
    )
    candidates: list[dict] = []
    for item in rows:
        address = str(item.get("address") or "").strip()
        if not address:
            continue
        if not trending_matches_filter_query(item, filter_query, keywords):
            continue
        candidates.append(
            {
                "chain": chain,
                "address": address,
                "_trending_rank": item,
                "source": source,
            }
        )
    return candidates

