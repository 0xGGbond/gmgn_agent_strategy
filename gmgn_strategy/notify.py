from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
import time
from urllib import error, request

from .strategy import SignalResult

# Keep Bark as a normal single push. Critical alerts are treated like
# repeating alarms by macOS NotificationCenter when mirrored from Bark.
DAY_APP_BURST_URL = "https://api.day.app/47TXmMddy7iFxyxmXgPJQC/jojo"
DAY_APP_BURST_COUNT = 1
NTFY_BURST_URL = "https://ntfy.sh/gm"
NTFY_BURST_BODY = b"Hi"
NTFY_BURST_COUNT = 10
NTFY_BURST_DELAY_SECONDS = 0.1


def as_int(value: object, default: int = 0) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        return int(value)
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class TelegramTarget:
    bot_token: str
    chat_id: str


@dataclass(frozen=True)
class TelegramConfig:
    enabled: bool
    targets: tuple[TelegramTarget, ...]
    dedupe_seconds: int
    state_path: Path


def parse_telegram_targets(*, bot_token: str, chat_id: str, targets: str = "") -> tuple[TelegramTarget, ...]:
    rows: list[TelegramTarget] = []
    primary_bot_token = bot_token.strip()
    primary_chat_id = chat_id.strip()
    if primary_bot_token and primary_chat_id:
        rows.append(TelegramTarget(bot_token=primary_bot_token, chat_id=primary_chat_id))

    for raw_item in re.split(r"[\n,;]+", targets.strip()):
        item = raw_item.strip()
        if not item:
            continue
        if "@" not in item:
            raise ValueError(
                "invalid TELEGRAM_TARGETS entry; expected bot_token@chat_id"
            )
        target_bot_token, target_chat_id = item.split("@", 1)
        target_bot_token = target_bot_token.strip()
        target_chat_id = target_chat_id.strip()
        if not target_bot_token or not target_chat_id:
            raise ValueError(
                "invalid TELEGRAM_TARGETS entry; expected bot_token@chat_id"
            )
        rows.append(TelegramTarget(bot_token=target_bot_token, chat_id=target_chat_id))

    deduped: list[TelegramTarget] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        key = (row.bot_token, row.chat_id)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(row)
    return tuple(deduped)


def target_alert_key(alert_key: str, target: TelegramTarget) -> str:
    bot_id = target.bot_token.split(":", 1)[0].strip() or target.bot_token
    return f"{alert_key}:{bot_id}:{target.chat_id}"


def load_telegram_config(
    *,
    enabled: bool,
    bot_token: str,
    chat_id: str,
    targets: str = "",
    dedupe_seconds: int,
    state_path: str | Path,
) -> TelegramConfig:
    resolved_targets = parse_telegram_targets(
        bot_token=bot_token,
        chat_id=chat_id,
        targets=targets,
    )
    return TelegramConfig(
        enabled=enabled and bool(resolved_targets),
        targets=resolved_targets,
        dedupe_seconds=max(0, dedupe_seconds),
        state_path=Path(state_path),
    )


def resolve_state_path(path: Path) -> Path:
    if path.exists() and path.is_dir():
        return path / "state.json"
    return path


def load_state(path: Path) -> dict:
    state_path = resolve_state_path(path)
    if not state_path.exists():
        return {}
    try:
        payload = json.loads(state_path.read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def save_state(path: Path, payload: dict) -> None:
    state_path = resolve_state_path(path)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(payload, ensure_ascii=True, indent=2, sort_keys=True))


def should_send_alert(
    state: dict,
    key: str,
    now_ts: int,
    dedupe_seconds: int,
    *,
    legacy_keys: tuple[str, ...] = (),
) -> bool:
    alerts = state.get("telegram_alerts") or {}
    last_sent = as_int(alerts.get(key))
    if last_sent <= 0:
        for legacy_key in legacy_keys:
            last_sent = max(last_sent, as_int(alerts.get(legacy_key)))
    return last_sent <= 0 or now_ts >= last_sent + dedupe_seconds


def mark_alert_sent(state: dict, key: str, now_ts: int) -> None:
    alerts = state.setdefault("telegram_alerts", {})
    alerts[key] = now_ts


def format_alert_reason(result: SignalResult) -> str:
    return (
        "passed EARLY[FOLLOW] on the latest 1m candle because price stayed close "
        f"to the recent 3m high ({result.breakout_pct:.1f}%), rebounded strongly "
        f"from the local low ({result.reclaim_from_low_pct:.1f}%), and kept "
        f"short-term momentum over 3m/5m ({result.close_change_3m_pct:.1f}% / "
        f"{result.close_change_5m_pct:.1f}%)."
    )


def format_alert_message(chain: str, symbol: str, address: str, result: SignalResult) -> str:
    return (
        f"{chain.upper()} {symbol} EARLY[FOLLOW]\n"
        f"reason: {format_alert_reason(result)}\n"
        f"addr: {address}\n"
        f"time: {result.format_time()}\n"
        f"mc: ${result.market_cap_usd:,.0f}\n"
        f"breakout: {result.breakout_pct:.1f}%\n"
        f"reclaim: {result.reclaim_from_low_pct:.1f}%\n"
        f"3m: {result.close_change_3m_pct:.1f}%\n"
        f"5m: {result.close_change_5m_pct:.1f}%"
    )


def send_telegram_message(target: TelegramTarget, message: str) -> None:
    payload = json.dumps(
        {
            "chat_id": target.chat_id,
            "text": message,
            "disable_web_page_preview": True,
        }
    ).encode("utf-8")
    req = request.Request(
        f"https://api.telegram.org/bot{target.bot_token}/sendMessage",
        data=payload,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with request.urlopen(req, timeout=10) as response:
            body = response.read().decode("utf-8", errors="replace")
    except error.URLError as exc:
        raise RuntimeError(f"telegram send failed: {exc}") from exc
    try:
        result = json.loads(body)
    except json.JSONDecodeError as exc:
        raise RuntimeError("telegram send failed: invalid JSON response") from exc
    if not result.get("ok"):
        raise RuntimeError(f"telegram send failed: {result.get('description') or 'unknown error'}")


def send_day_app_burst(url: str = DAY_APP_BURST_URL, count: int = DAY_APP_BURST_COUNT) -> None:
    for _ in range(max(0, count)):
        req = request.Request(url, method="GET")
        try:
            with request.urlopen(req, timeout=10) as response:
                response.read()
        except error.URLError as exc:
            raise RuntimeError(f"day.app send failed: {exc}") from exc


def send_ntfy_burst(
    url: str = NTFY_BURST_URL,
    body: bytes = NTFY_BURST_BODY,
    count: int = NTFY_BURST_COUNT,
    delay_seconds: float = NTFY_BURST_DELAY_SECONDS,
) -> None:
    burst_count = max(0, count)
    for idx in range(burst_count):
        req = request.Request(url, data=body, method="POST")
        try:
            with request.urlopen(req, timeout=10) as response:
                response.read()
        except error.URLError as exc:
            raise RuntimeError(f"ntfy send failed: {exc}") from exc
        if idx + 1 < burst_count and delay_seconds > 0:
            time.sleep(delay_seconds)


def maybe_send_telegram_alert(
    config: TelegramConfig,
    *,
    chain: str,
    symbol: str,
    address: str,
    result: SignalResult,
) -> bool:
    if not config.enabled:
        return False
    now_ts = int(time.time())
    state = load_state(config.state_path)
    alert_key = f"{chain}:{address}:confirm_launch"
    pending_targets = [
        target
        for target in config.targets
        if should_send_alert(
            state,
            target_alert_key(alert_key, target),
            now_ts,
            config.dedupe_seconds,
            legacy_keys=(alert_key,),
        )
    ]
    if not pending_targets:
        return False
    message = format_alert_message(chain, symbol, address, result)
    send_error: RuntimeError | None = None
    sent_any = False
    for target in pending_targets:
        try:
            send_telegram_message(target, message)
        except RuntimeError as exc:
            if send_error is None:
                send_error = exc
            continue
        mark_alert_sent(state, target_alert_key(alert_key, target), now_ts)
        sent_any = True

    if not sent_any and send_error is not None:
        raise send_error

    followup_error: RuntimeError | None = None
    if sent_any:
        for sender in (send_day_app_burst, send_ntfy_burst):
            try:
                sender()
            except RuntimeError as exc:
                if followup_error is None:
                    followup_error = exc
        save_state(config.state_path, state)
    if send_error is not None:
        raise send_error
    if followup_error is not None:
        raise followup_error
    return sent_any

