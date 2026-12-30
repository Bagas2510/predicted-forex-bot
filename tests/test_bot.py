import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bot_common import RiskLimits, RiskState, Tagger, bind_nonce
import strategy

IN_SESSION = datetime(2026, 12, 29, 14, 0, tzinfo=timezone.utc)  # Tue 09:00 ET


class Tagging(unittest.TestCase):
    def test_format_and_sequence(self):
        t = Tagger("a1b2c3d4")
        self.assertEqual(t.next(), "mf1.a1b2c3d4.1")
        self.assertEqual(t.next(), "mf1.a1b2c3d4.2")

    def test_bind_nonce(self):
        n = bind_nonce("predicted-forex-week-01", "acct1", "agt_1")
        self.assertRegex(n, r"^mf1:[a-z2-7]{40}$")


class PurityAndSession(unittest.TestCase):
    def test_majors_only(self):
        strategy.assert_fx_symbol("EUR-USD")
        for s in ("SPY", "BTC-USD", "EUR-JPY", "XAU-USD"):
            with self.assertRaises(strategy.PurityError):
                strategy.assert_fx_symbol(s)

    def test_new_year_closure(self):
        # Thu 2026-12-31 17:00 ET = 22:00 UTC close; Sun 2027-01-03 17:00 ET reopen.
        self.assertFalse(strategy.market_open(datetime(2027, 1, 1, 14, 0, tzinfo=timezone.utc)))
        self.assertFalse(strategy.market_open(datetime(2027, 1, 2, 14, 0, tzinfo=timezone.utc)))
        self.assertTrue(strategy.market_open(IN_SESSION))


class RiskAndDryRun(unittest.TestCase):
    def _risk(self):
        return RiskState(RiskLimits(max_position_notional_usd=strategy.NOTIONAL_USD))

    def test_daily_loss_halt(self):
        r = self._risk()
        r.daily_pnl_usd = -200
        self.assertEqual(strategy.generate_plans(strategy.MOCK_CANDLES, Tagger("a1b2c3d4"), r, IN_SESSION), [])

    def test_closed_market_no_plans(self):
        closed = datetime(2027, 1, 1, 14, 0, tzinfo=timezone.utc)
        self.assertEqual(strategy.generate_plans(strategy.MOCK_CANDLES, Tagger("a1b2c3d4"), self._risk(), closed), [])

    def test_dry_run_generation_tagged_with_stops(self):
        plans = strategy.generate_plans(strategy.MOCK_CANDLES, Tagger("deadbeef"), self._risk(), IN_SESSION)
        self.assertEqual(len(plans), 2)  # EUR buy, GBP sell, JPY flat
        for i, p in enumerate(plans, 1):
            self.assertEqual(p.order["client_order_id"], f"mf1.deadbeef.{i}")
            self.assertEqual(p.order["asset_class"], "fx")
            self.assertIsInstance(p.order["notional"], str)
            if p.side == "buy":
                self.assertLess(p.stop_price, p.price)
                self.assertGreater(p.take_profit, p.price)
            else:
                self.assertGreater(p.stop_price, p.price)
                self.assertLess(p.take_profit, p.price)


if __name__ == "__main__":
    unittest.main()
