import unittest
from datetime import date, datetime, timezone
from decimal import Decimal as D

from cryptop.models import EventKind, TaxEvent, Transaction, TxType
from cryptop.normalize import normalize
from cryptop.uk import taxyear
from cryptop.uk.matching import match_asset

ACQ, DISP = EventKind.ACQUISITION, EventKind.DISPOSAL


def ev(day, kind, qty, gbp, fees=0, asset="BTC"):
    return TaxEvent(day, asset, kind, D(qty), D(gbp), D(fees))


def d(n):  # day n of 2024
    return date(2024, 1, 1).fromordinal(date(2024, 1, 1).toordinal() + n - 1)


class Section104(unittest.TestCase):
    def test_hmrc_pool_example(self):
        # HMRC CRYPTO22200-style: 100 for £1,000, then 50 for £125,000, sell 50 for £300,000.
        r = match_asset("BTC", [
            ev(d(1), ACQ, 100, 1000),
            ev(d(50), ACQ, 50, 125000),
            ev(d(100), DISP, 50, 300000),
        ])
        [disp] = r.disposals
        self.assertEqual(disp.cost, D(42000))
        self.assertEqual(disp.gain, D(258000))
        self.assertEqual(r.pool.qty, D(100))
        self.assertEqual(r.pool.cost, D(84000))

    def test_disposal_fees_reduce_gain(self):
        r = match_asset("BTC", [ev(d(1), ACQ, 1, 100), ev(d(100), DISP, 1, 200, fees=5)])
        self.assertEqual(r.disposals[0].gain, D(95))


class SameDay(unittest.TestCase):
    def test_same_day_then_pool(self):
        r = match_asset("BTC", [
            ev(d(1), ACQ, 100, 1000),
            ev(d(60), DISP, 50, 2000),
            ev(d(60), ACQ, 20, 600),
        ])
        [disp] = r.disposals
        rules = {m.rule: m for m in disp.matches}
        self.assertEqual(rules["same-day"].qty, D(20))
        self.assertEqual(rules["same-day"].cost, D(600))
        self.assertEqual(rules["s104"].qty, D(30))
        self.assertEqual(rules["s104"].cost, D(300))
        self.assertEqual(disp.gain, D(2000 - 900))
        self.assertEqual(r.pool.qty, D(70))
        self.assertEqual(r.pool.cost, D(700))

    def test_multiple_same_day_disposals_are_one(self):
        r = match_asset("BTC", [
            ev(d(1), ACQ, 10, 100),
            ev(d(60), DISP, 2, 50),
            ev(d(60), DISP, 3, 100),
        ])
        [disp] = r.disposals
        self.assertEqual(disp.qty, D(5))
        self.assertEqual(disp.proceeds, D(150))
        self.assertEqual(disp.cost, D(50))


class BedAndBreakfast(unittest.TestCase):
    def test_buyback_within_30_days(self):
        r = match_asset("BTC", [
            ev(d(1), ACQ, 100, 1000),
            ev(d(60), DISP, 50, 2500),
            ev(d(70), ACQ, 50, 3000),
            ev(d(200), DISP, 100, 5000),
        ])
        first, second = r.disposals
        self.assertEqual([m.rule for m in first.matches], ["bed-and-breakfast"])
        self.assertEqual(first.gain, D(-500))
        # Day-70 buy was used up by B&B, so the pool is still 100 @ £1,000.
        self.assertEqual(second.cost, D(1000))
        self.assertEqual(second.gain, D(4000))

    def test_day_30_matches_day_31_does_not(self):
        base = [ev(d(1), ACQ, 100, 100), ev(d(60), DISP, 10, 100)]
        r30 = match_asset("BTC", base + [ev(d(90), ACQ, 10, 500)])
        r31 = match_asset("BTC", base + [ev(d(91), ACQ, 10, 500)])
        self.assertEqual(r30.disposals[0].matches[0].rule, "bed-and-breakfast")
        self.assertEqual(r31.disposals[0].matches[0].rule, "s104")

    def test_same_day_has_priority_over_bnb(self):
        # Day-70 buy is matched to the day-70 sale (same day), not B&B'd to day 60.
        r = match_asset("BTC", [
            ev(d(1), ACQ, 100, 100),
            ev(d(60), DISP, 10, 50),
            ev(d(70), ACQ, 10, 999),
            ev(d(70), DISP, 10, 1000),
        ])
        first, second = r.disposals
        self.assertEqual([m.rule for m in first.matches], ["s104"])
        self.assertEqual([m.rule for m in second.matches], ["same-day"])
        self.assertEqual(second.cost, D(999))

    def test_bnb_earliest_disposal_first(self):
        r = match_asset("BTC", [
            ev(d(1), ACQ, 100, 1000),
            ev(d(60), DISP, 10, 200),
            ev(d(65), DISP, 10, 200),
            ev(d(70), ACQ, 15, 450),  # £30 each
        ])
        first, second = r.disposals
        self.assertEqual(first.cost, D(300))  # 10 B&B
        rules = {m.rule: m for m in second.matches}
        self.assertEqual(rules["bed-and-breakfast"].qty, D(5))
        self.assertEqual(rules["bed-and-breakfast"].cost, D(150))
        self.assertEqual(rules["s104"].qty, D(5))
        self.assertEqual(rules["s104"].cost, D(50))

    def test_oversold_is_flagged(self):
        r = match_asset("BTC", [ev(d(1), ACQ, 1, 100), ev(d(2), DISP, 2, 300)])
        self.assertEqual(r.disposals[0].cost, D(100))
        self.assertEqual(len(r.warnings), 1)


class TaxYear(unittest.TestCase):
    def test_boundaries(self):
        self.assertEqual(taxyear.tax_year(date(2025, 4, 5)), 2024)
        self.assertEqual(taxyear.tax_year(date(2025, 4, 6)), 2025)
        self.assertEqual(taxyear.label(2024), "2024/25")

    def test_uk_local_date_in_bst(self):
        # 23:30 UTC on 5 April 2025 is 00:30 BST on 6 April -> new tax year.
        ts = datetime(2025, 4, 5, 23, 30, tzinfo=timezone.utc)
        self.assertEqual(taxyear.uk_date(ts), date(2025, 4, 6))


def tx(when, type_, **kw):
    return Transaction(timestamp=datetime.fromisoformat(when).replace(tzinfo=timezone.utc),
                       type=type_, source="t", **kw)


class Normalize(unittest.TestCase):
    def test_gbp_buy_fee_adds_to_cost(self):
        n = normalize([tx("2024-06-01T12:00", TxType.TRADE, sent_amount=D(1000), sent_asset="GBP",
                          received_amount=D("0.02"), received_asset="BTC",
                          fee_amount=D(5), fee_asset="GBP")])
        [e] = n.events
        self.assertEqual((e.asset, e.kind, e.gbp), ("BTC", ACQ, D(1005)))

    def test_crypto_swap_with_crypto_fee(self):
        n = normalize([tx("2024-06-01T12:00", TxType.TRADE, sent_amount=D(1), sent_asset="ETH",
                          received_amount=D("0.05"), received_asset="BTC",
                          fee_amount=D("0.01"), fee_asset="ETH", value_gbp=D(3000))])
        disp, acq, fee = n.events
        self.assertEqual((disp.asset, disp.kind, disp.gbp, disp.fees), ("ETH", DISP, D(3000), D(30)))
        self.assertEqual((acq.asset, acq.kind, acq.gbp), ("BTC", ACQ, D(3000)))
        self.assertEqual((fee.asset, fee.kind, fee.qty, fee.gbp), ("ETH", DISP, D("0.01"), D(30)))

    def test_transfer_fee_is_disposal_without_allowable_cost(self):
        n = normalize([tx("2024-06-01T12:00", TxType.TRANSFER, sent_amount=D(1), sent_asset="BTC",
                          received_amount=D(1), received_asset="BTC",
                          fee_amount=D("0.0001"), fee_asset="BTC", fee_value_gbp=D(5))])
        [e] = n.events
        self.assertEqual((e.kind, e.qty, e.gbp, e.fees), (DISP, D("0.0001"), D(5), D(0)))

    def test_income_is_acquisition_and_income(self):
        n = normalize([tx("2024-06-01T12:00", TxType.INCOME, received_amount=D(1),
                          received_asset="ETH", value_gbp=D(2500), label="staking")])
        self.assertEqual(n.events[0].gbp, D(2500))
        self.assertEqual(n.income[0].gbp, D(2500))

    def test_missing_value_is_error(self):
        n = normalize([tx("2024-06-01T12:00", TxType.TRADE, sent_amount=D(1), sent_asset="ETH",
                          received_amount=D("0.05"), received_asset="BTC")])
        self.assertEqual(len(n.errors), 1)


class Pairing(unittest.TestCase):
    def w(self, when, qty, asset="CRO", **kw):
        return tx(when, TxType.WITHDRAWAL, sent_amount=D(qty), sent_asset=asset, **kw)

    def dep(self, when, qty, asset="CRO", **kw):
        return tx(when, TxType.DEPOSIT, received_amount=D(qty), received_asset=asset,
                  value_gbp=D(1), **kw)

    def test_pairs_close_matching_amounts(self):
        n = normalize([self.w("2024-01-01T10:00", 100), self.dep("2024-01-01T10:05", "99.5")])
        self.assertEqual((n.paired, n.unmatched), (1, []))

    def test_deposit_slightly_before_withdrawal(self):
        n = normalize([self.dep("2024-01-01T09:30", 100), self.w("2024-01-01T10:00", 100)])
        self.assertEqual(n.paired, 1)

    def test_no_pair_if_too_late_wrong_asset_or_amount(self):
        n = normalize([self.w("2024-01-01T10:00", 100), self.dep("2024-01-03T10:00", 100),
                       self.dep("2024-01-01T10:01", 100, asset="ETH"),
                       self.dep("2024-01-01T10:02", 80), self.dep("2024-01-01T10:03", 101)])
        self.assertEqual(n.paired, 0)
        self.assertEqual(len(n.unmatched), 5)

    def test_each_deposit_used_once(self):
        n = normalize([self.w("2024-01-01T10:00", 100), self.w("2024-01-01T10:01", 100),
                       self.dep("2024-01-01T10:02", 100)])
        self.assertEqual(n.paired, 1)
        self.assertEqual(len(n.unmatched), 1)

    def test_withdrawal_fee_still_disposed(self):
        n = normalize([self.w("2024-01-01T10:00", 100, fee_amount=D(1), fee_asset="CRO",
                              fee_value_gbp=D("0.1")),
                       self.dep("2024-01-01T10:05", 100)])
        [e] = n.events
        self.assertEqual((e.kind, e.qty, e.gbp), (DISP, D(1), D("0.1")))

    def test_groups(self):
        from cryptop.report import group_movements
        g = group_movements([
            self.dep("2024-01-01T10:00", 5, description="Card Cashback"),
            self.dep("2024-02-01T10:00", 7, description="Card Cashback"),
            self.dep("2024-02-01T10:00", 1, description="Withdraw to 0xabcdef1234567890"),
        ])
        cash = next(x for x in g if x.description == "Card Cashback")
        self.assertEqual((cash.count, cash.qty, cash.gbp), (2, D(12), D(2)))


class ForeignFiat(unittest.TestCase):
    def test_buy_with_eur_uses_gbp_value(self):
        n = normalize([tx("2024-06-01T12:00", TxType.TRADE, sent_amount=D(1000), sent_asset="EUR",
                          received_amount=D(1000), received_asset="CRO", value_gbp=D(850),
                          fee_amount=D(10), fee_asset="EUR")])
        self.assertEqual(n.errors, [])
        [e] = n.events  # no EUR disposal, no EUR fee disposal
        self.assertEqual((e.asset, e.kind, e.gbp), ("CRO", ACQ, D("858.5")))  # fee £8.50 by rate

    def test_sell_for_eur_is_disposal_at_gbp_value(self):
        n = normalize([tx("2024-06-01T12:00", TxType.TRADE, sent_amount=D(1), sent_asset="BTC",
                          received_amount=D(60000), received_asset="EUR", value_gbp=D(51000))])
        [e] = n.events
        self.assertEqual((e.asset, e.kind, e.gbp), ("BTC", DISP, D(51000)))

    def test_eur_to_gbp_exchange_ignored(self):
        n = normalize([tx("2024-06-01T12:00", TxType.TRADE, sent_amount=D(100), sent_asset="EUR",
                          received_amount=D(85), received_asset="GBP")])
        self.assertEqual((n.events, n.errors), ([], []))

    def test_eur_movements_not_unclassified(self):
        n = normalize([tx("2024-06-01T12:00", TxType.DEPOSIT, received_amount=D(100),
                          received_asset="EUR")])
        self.assertEqual(n.unmatched, [])

    def test_stablecoins_are_crypto(self):
        n = normalize([tx("2024-06-01T12:00", TxType.TRADE, sent_amount=D(100), sent_asset="GBP",
                          received_amount=D(100), received_asset="TGBP")])
        self.assertEqual(n.events[0].asset, "TGBP")


if __name__ == "__main__":
    unittest.main()
