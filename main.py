#!/usr/bin/env python3
"""Entrypoint (bounty contract): copies PREDICTED.json to
/output/PREDICTED.json (falls back to ./output/ when /output is not
writable, e.g. local dry-run), then runs ONE strategy pass.

Default = dry-run on mock candles, no network, no key.
Live paper mode requires BOTH --live AND env PREDICTED_API_KEY, plus a
real COMMIT8 (env or git HEAD) and an operator-supplied candles file
(--candles candles.json: {"EUR-USD": [closes...], ...}).
Schedule it externally (cron) in forex hours; see README/PLAN.
Paper trading only - no real money.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from bot_common import DryRunClient, PredictedClient, RiskLimits, RiskState, Tagger, resolve_commit8
import strategy

ROOT = Path(__file__).resolve().parent


def copy_predicted() -> Path:
    src = ROOT / "PREDICTED.json"
    for dest_dir in (Path("/output"), ROOT / "output"):
        try:
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = dest_dir / "PREDICTED.json"
            shutil.copyfile(src, dest)
            return dest
        except OSError:
            continue
    raise RuntimeError("could not copy PREDICTED.json to /output or ./output")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true", help="live PAPER mode (needs PREDICTED_API_KEY)")
    ap.add_argument("--candles", help="JSON file {symbol: [closes]} (live mode)")
    args = ap.parse_args(argv)

    dest = copy_predicted()
    print(f"PREDICTED.json -> {dest}")

    commit8 = resolve_commit8()
    risk = RiskState(RiskLimits(max_position_notional_usd=strategy.NOTIONAL_USD))
    tagger = Tagger(commit8)

    if not args.live:
        # Fixed in-session timestamp so dry-run output is deterministic.
        now = datetime(2026, 12, 29, 14, 0, tzinfo=timezone.utc)
        plans = strategy.generate_plans(strategy.MOCK_CANDLES, tagger, risk, now)
        client = DryRunClient()
        for p in plans:
            client.place_order(p.order)
            print(f"DRY-RUN plan {p.symbol} {p.side} stop={p.stop_price} tp={p.take_profit}:",
                  json.dumps(p.order))
        print(f"dry-run complete: {len(plans)} plans, 0 sent. commit8={commit8}")
        return 0

    api_key = os.environ.get("PREDICTED_API_KEY", "")
    if not api_key:
        print("REFUSING live: PREDICTED_API_KEY not set", file=sys.stderr)
        return 2
    if commit8 == "00000000":
        print("REFUSING live: set COMMIT8 to the submitted commit's first 8 hex", file=sys.stderr)
        return 2
    if not args.candles:
        print("REFUSING live: --candles file required (venue returns no quotes)", file=sys.stderr)
        return 2
    now = datetime.now(timezone.utc)
    if not strategy.market_open(now):
        print("forex market/session closed now; no orders")
        return 0
    candles = json.loads(Path(args.candles).read_text())
    plans = strategy.generate_plans(candles, tagger, risk, now)
    client = PredictedClient(api_key)
    for p in plans:
        resp = client.place_order(p.order)
        print("PAPER order accepted:", p.order["client_order_id"], p.symbol,
              "receipt:", bool(resp.get("receipt")))
    print(f"live paper pass complete: {len(plans)} orders")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
