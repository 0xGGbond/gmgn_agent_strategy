from __future__ import annotations

PENDING_CANDIDATES_KEY = "pending_candidates"


def pending_candidate_key(chain: str, address: str) -> str:
    return f"{chain}:{address}"


def load_pending_candidates(state: dict, now_ts: int) -> list[dict]:
    pending = state.get(PENDING_CANDIDATES_KEY)
    if not isinstance(pending, dict):
        return []

    rows: list[dict] = []
    for key, value in pending.items():
        if not isinstance(value, dict):
            continue
        chain = str(value.get("chain") or "").strip()
        address = str(value.get("address") or "").strip()
        if not chain or not address or key != pending_candidate_key(chain, address):
            continue
        expires_at_ts = int(value.get("expires_at_ts") or 0)
        if expires_at_ts > 0 and expires_at_ts < now_ts:
            continue
        rows.append(
            {
                "chain": chain,
                "address": address,
                "source": str(value.get("source") or "pending"),
                "_pending": True,
                "_first_seen_ts": int(value.get("first_seen_ts") or 0),
                "_last_seen_ts": int(value.get("last_seen_ts") or 0),
                "_expires_at_ts": expires_at_ts,
            }
        )

    rows.sort(
        key=lambda item: (
            int(item.get("_last_seen_ts") or 0),
            int(item.get("_first_seen_ts") or 0),
            str(item.get("chain") or ""),
            str(item.get("address") or ""),
        ),
        reverse=True,
    )
    return rows


def remember_pending_candidate(
    state: dict,
    *,
    chain: str,
    address: str,
    now_ts: int,
    ttl_seconds: int,
    source: str,
) -> None:
    pending = state.setdefault(PENDING_CANDIDATES_KEY, {})
    if not isinstance(pending, dict):
        pending = {}
        state[PENDING_CANDIDATES_KEY] = pending

    key = pending_candidate_key(chain, address)
    existing = pending.get(key) if isinstance(pending.get(key), dict) else {}
    first_seen_ts = int(existing.get("first_seen_ts") or now_ts)
    pending[key] = {
        "chain": chain,
        "address": address,
        "source": source,
        "first_seen_ts": first_seen_ts,
        "last_seen_ts": now_ts,
        "expires_at_ts": now_ts + max(0, ttl_seconds),
    }


def forget_pending_candidate(state: dict, *, chain: str, address: str) -> None:
    pending = state.get(PENDING_CANDIDATES_KEY)
    if not isinstance(pending, dict):
        return
    pending.pop(pending_candidate_key(chain, address), None)


def prune_pending_candidates(state: dict, now_ts: int, max_candidates: int) -> int:
    pending = state.get(PENDING_CANDIDATES_KEY)
    if not isinstance(pending, dict):
        state[PENDING_CANDIDATES_KEY] = {}
        return 0

    valid_entries: list[tuple[str, dict]] = []
    for key, value in pending.items():
        if not isinstance(value, dict):
            continue
        chain = str(value.get("chain") or "").strip()
        address = str(value.get("address") or "").strip()
        expires_at_ts = int(value.get("expires_at_ts") or 0)
        if not chain or not address or key != pending_candidate_key(chain, address):
            continue
        if expires_at_ts > 0 and expires_at_ts < now_ts:
            continue
        valid_entries.append((key, value))

    valid_entries.sort(
        key=lambda item: (
            int(item[1].get("last_seen_ts") or 0),
            int(item[1].get("first_seen_ts") or 0),
        ),
        reverse=True,
    )
    trimmed = valid_entries[: max(0, max_candidates)]
    state[PENDING_CANDIDATES_KEY] = {key: value for key, value in trimmed}
    return len(trimmed)

