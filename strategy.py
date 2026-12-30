"""Forex-only strategy for predicted.gg paper race.

- Majors only (purity guard): EUR-USD, GBP-USD, USD-JPY, AUD-USD,
  USD-CHF, USD-CAD, NZD-USD. Anything else is refused pre-payload
  (out_of_class_fills must stay 0).
- Signal: SMA(5) vs SMA(20) trend with a mean-reversion veto - if price
  is >2.5% stretched from SMA(20), stand aside. Every plan carries a
  stop (0.6%) and take-profit (0.9%) monitored by the runner; exits are
  sent as tagged closing orders when triggered (not resting stops, so
  order/fill counts stay controlled).
- Session filter: London+New York overlap bias, 07:00-20:00 UTC on
  weekdays, and the venue closure Fri 17:00 ET -> Sun 17:00 ET (which
  covers the New Year closure Thu 2026-12-31 17:00 ET -> Sun
  2027-01-03 17:00 ET stated in the bounty).
- Size: $1,000 notional per order (decimal string), risk caps in
  bot_common (max 3 open, 12 orders/day, -$150/day halt).
- Market data is brought by the operator (venue returns no quotes):
  live mode reads a candles JSON file; dry-run uses MOCK_CANDLES.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from bot_common import RiskState, Tagger

MAJORS = {"EUR-USD", "GBP-USD", "USD-JPY", "AUD-USD", "USD-CHF", "USD-CAD", "NZD-USD"}
NOTIONAL_USD = 1000.0
STOP_PCT, TAKE_PCT = 0.006, 0.009
ET = ZoneInfo("America/New_York")


class PurityError(ValueError):
    pass


def assert_fx_symbol(symbol: str) -> None:
    if symbol not in MAJORS:
        raise PurityError(f"refusing non-major-fx symbol: {symbol!r}")


# Explicit holiday closure from the bounty brief (New Year + weekend).
HOLIDAY_CLOSURES = [
    (datetime(2026, 12, 31, 17, 0, tzinfo=ET), datetime(2027, 1, 3, 17, 0, tzinfo=ET)),
]


def market_open(now: datetime) -> bool:
    """Forex week: Sun 17:00 ET -> Fri 17:00 ET. Also session filter."""
    for start, end in HOLIDAY_CLOSURES:
        if start <= now.astimezone(ET) < end:
            return False
    et = now.astimezone(ET)
    wd = et.weekday()  # Mon=0 .. Sun=6
    if wd == 5:
        return False
    if wd == 6 and et.hour < 17:
        return False
    if wd == 4 and et.hour >= 17:
        return False
    utc_hour = now.astimezone(timezone.utc).hour
    return 7 <= utc_hour < 20


def sma(values: list[float], n: int) -> float:
    return sum(values[-n:]) / n


@dataclass
class Plan:
    symbol: str
    side: str
    price: float
    stop_price: float
    take_profit: float
    order: dict


def signal(closes: list[float]) -> str | None:
    if len(closes) < 20:
        return None
    fast, slow, price = sma(closes, 5), sma(closes, 20), closes[-1]
    if abs(price / slow - 1) > 0.025:
        return None  # stretched: mean-reversion veto
    if fast > slow and price > fast:
        return "buy"
    if fast < slow and price < fast:
        return "sell"
    return None


def build_order(symbol: str, side: str, price: float, tagger: Tagger) -> dict:
    assert_fx_symbol(symbol)
    if side not in ("buy", "sell"):
        raise ValueError(side)
    return {
        "client_order_id": tagger.next(),
        "symbol": symbol,
        "asset_class": "fx",
        "side": side,
        "notional": f"{NOTIONAL_USD:.2f}",  # decimal string
        "type": "limit",
        "limit_price": f"{price:.5f}",
    }


def generate_plans(candles: dict[str, list[float]], tagger: Tagger,
                   risk: RiskState, now: datetime) -> list[Plan]:
    if not market_open(now):
        return []
    plans: list[Plan] = []
    for symbol, closes in sorted(candles.items()):
        assert_fx_symbol(symbol)  # raises on out-of-class input
        side = signal(closes)
        if side is None:
            continue
        ok, _ = risk.approve(NOTIONAL_USD)
        # notional cap for fx is per-order $1,000; approve() cap is set
        # to that in main.py RiskLimits for this bot.
        if not ok:
            continue
        price = closes[-1]
        direction = 1 if side == "buy" else -1
        plans.append(Plan(
            symbol=symbol, side=side, price=price,
            stop_price=round(price * (1 - direction * STOP_PCT), 5),
            take_profit=round(price * (1 + direction * TAKE_PCT), 5),
            order=build_order(symbol, side, price, tagger),
        ))
        risk.record_order()
        risk.open_positions += 1
        if risk.halted:
            break
    return plans


def _series(start: float, step: float, n: int = 25) -> list[float]:
    return [round(start + step * i, 5) for i in range(n)]


MOCK_CANDLES = {
    "EUR-USD": _series(1.0800, 0.0004),    # uptrend -> buy
    "GBP-USD": _series(1.2700, -0.0004),   # downtrend -> sell
    "USD-JPY": _series(155.00, 0.0),       # flat -> no signal
}
