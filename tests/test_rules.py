import tempfile
import unittest
from datetime import datetime, timezone
from decimal import Decimal as D
from pathlib import Path

from cryptop import rules
from cryptop.models import Transaction, TxType
from cryptop.report import build


def dep(when, qty, value, desc, asset="CRO", label=""):
    return Transaction(timestamp=datetime.fromisoformat(when).replace(tzinfo=timezone.utc),
                       type=TxType.DEPOSIT, received_amount=D(qty), received_asset=asset,
                       value_gbp=D(value), description=desc, label=label, source="t")


def wd(when, qty, value, desc, asset="CRO"):
    return Transaction(timestamp=datetime.fromisoformat(when).replace(tzinfo=timezone.utc),
                       type=TxType.WITHDRAWAL, sent_amount=D(qty), sent_asset=asset,
                       value_gbp=D(value), description=desc, source="t")


def buy(when, qty, gbp, asset="CRO"):
    return Transaction(timestamp=datetime.fromisoformat(when).replace(tzinfo=timezone.utc),
                       type=TxType.TRADE, sent_amount=D(gbp), sent_asset="GBP",
                       received_amount=D(qty), received_asset=asset, source="t")


DEFAULTS = [rules.validate(**r) for r in rules.DEFAULT_RULES]


class Rules(unittest.TestCase):
    def test_cashback_is_gift_at_market_value_not_income(self):
        r = build([dep("2024-05-01T10:00", 10, 2, "Card Cashback")], DEFAULTS)
        self.assertEqual(r.pools["CRO"].cost, D(2))
        self.assertNotIn(2024, r.years)  # no income and no disposals that year
        self.assertEqual(r.movements, [])
        self.assertEqual(r.rule_hits[0], 1)

    def test_crypto_earn_is_income(self):
        r = build([dep("2024-05-01T10:00", 1, 3, "Crypto Earn")], DEFAULTS)
        self.assertEqual(r.years[2024].income_total, D(3))
        self.assertEqual(r.pools["CRO"].cost, D(3))

    def test_match_is_case_insensitive_substring_and_direction_specific(self):
        r = build([dep("2024-05-01T10:00", 1, 1, "CARD CASHBACK 12.5%"),
                   wd("2024-05-02T10:00", 1, 1, "Card Cashback Reversal")], DEFAULTS)
        self.assertEqual(r.rule_hits[0], 1)
        self.assertEqual([(g.type, g.description) for g in r.movements],
                         [("withdrawal", "Card Cashback Reversal")])

    def test_tagged_rows_untouched(self):
        # Already-tagged rows arrive as INCOME from the importer, not DEPOSIT.
        t = dep("2024-05-01T10:00", 1, 1, "Card Cashback")
        t.type = TxType.INCOME
        r = build([t], DEFAULTS)
        self.assertEqual(r.years[2024].income_total, D(1))

    def test_zero_cost_and_spend(self):
        rs = [rules.validate("deposit", "bonus", "zero_cost"),
              rules.validate("withdrawal", "pay merchant", "spend")]
        r = build([buy("2024-05-01T09:00", 10, 50),
                   dep("2024-05-01T10:00", 10, 5, "Bonus"),
                   wd("2024-06-01T10:00", 5, 4, "Pay merchant")], rs)
        [d] = r.years[2024].disposals
        self.assertEqual(d.proceeds, D(4))
        self.assertEqual(d.cost, D("12.5"))  # pool 20 CRO @ £50 -> 5 cost £12.50

    def test_validation(self):
        with self.assertRaises(ValueError):
            rules.validate("deposit", "x", "spend")
        with self.assertRaises(ValueError):
            rules.validate("deposit", "  ", "income")

    def test_load_seeds_defaults_and_roundtrips(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "rules.json"
            self.assertEqual(rules.load(p), DEFAULTS)
            self.assertTrue(p.exists())
            rules.save(p, DEFAULTS[:1])
            self.assertEqual(rules.load(p), DEFAULTS[:1])


class RulesV2(unittest.TestCase):
    def test_purchase_is_acquisition_at_value_not_income(self):
        rs = [rules.validate("deposit", "buy cro", "purchase")]
        r = build([dep("2020-09-21T10:00", 1000, 120, "Buy CRO")], rs)
        self.assertEqual(r.pools["CRO"].cost, D(120))
        self.assertEqual(r.movements, [])
        self.assertNotIn(2020, r.years)

    def test_no_description_rule_needs_and_respects_asset(self):
        with self.assertRaises(ValueError):
            rules.validate("deposit", "(no description)", "transfer")
        rs = [rules.validate("deposit", "(no description)", "transfer", "eth")]
        r = build([dep("2022-07-04T10:00", "0.021", 18, "", asset="ETH"),
                   dep("2022-07-04T10:00", "0.001", 1, "", asset="BTC")], rs)
        self.assertEqual([(g.asset, g.description) for g in r.movements],
                         [("BTC", "(no description)")])

    def test_asset_restricts_description_rule(self):
        rs = [rules.validate("withdrawal", "ledger", "transfer", "CRO")]
        r = build([wd("2023-03-20T10:00", 10, 1, "Ledger"),
                   wd("2023-03-20T10:00", 1, 1, "Ledger", asset="BTC")], rs)
        self.assertEqual([g.asset for g in r.movements], ["BTC"])

    def test_json_roundtrip_and_errors(self):
        rs = rules.from_json('[{"direction":"deposit","match":"Buy CRO","action":"purchase"},'
                             '{"direction":"withdrawal","match":"(no description)",'
                             '"action":"transfer","asset":"eth"}]')
        self.assertEqual(rules.from_json(rules.to_json(rs)), rs)
        self.assertEqual(rs[1].asset, "ETH")
        for bad in ['{"a":1}', '[{"direction":"deposit","match":"x","action":"spend"}]', '[oops']:
            with self.assertRaises(ValueError):
                rules.from_json(bad)


if __name__ == "__main__":
    unittest.main()
