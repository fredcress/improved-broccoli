import csv
import io
import unittest
from decimal import Decimal as D

from cryptop.importers import koinly
from cryptop.models import TxType
from cryptop.report import build

SAMPLE = """Koinly transaction history
Date (UTC),Type,Label,Sending Wallet,Sent Amount,Sent Currency,Sent Cost Basis,Receiving Wallet,Received Amount,Received Currency,Received Cost Basis,Fee Amount,Fee Currency,Gain (GBP),Net Value (GBP),Fee Value (GBP),TxSrc,TxDest,TxHash,Description
2024-01-10 10:00:00 UTC,fiat_deposit,,,,,,Kraken,5000,GBP,,,,,5000,,,,,
2024-01-11 10:00:00 UTC,buy,,Kraken,4000,GBP,,Kraken,0.1,BTC,,10,GBP,,4000,10,,,,
2024-02-01 10:00:00 UTC,transfer,,Kraken,0.1,BTC,,Ledger BTC,0.0999,BTC,,0.0001,BTC,,4200,4.2,,,abc,
2024-03-01 10:00:00 UTC,crypto_deposit,staking,,,,,Ledger ETH,0.01,ETH,,,,,25,,,,,
2024-06-01 10:00:00 UTC,sell,,Ledger BTC,0.05,BTC,,Kraken,2600,GBP,,,,,2600,,,,,
2024-06-02 10:00:00 UTC,crypto_withdrawal,lost,Ledger ETH,0.01,ETH,,,,,,,,,25,,,,,
"""


def parse(text):
    lines = koinly._skip_preamble(io.StringIO(text))
    reader = csv.DictReader(lines)
    return koinly.read_rows(reader, reader.fieldnames, "k.csv")


class KoinlyImport(unittest.TestCase):
    def test_parse_and_classify(self):
        txs, errors, warnings = parse(SAMPLE)
        self.assertEqual(errors, [])
        self.assertEqual([t.type for t in txs],
                         [TxType.TRADE, TxType.TRANSFER, TxType.INCOME, TxType.TRADE])
        self.assertEqual(txs[0].value_gbp, D(4000))
        self.assertEqual(txs[0].timestamp.tzinfo is not None, True)
        self.assertTrue(any("lost" in w for w in warnings))

    def test_end_to_end(self):
        txs, _, _ = parse(SAMPLE)
        r = build(txs)
        # Transfer fee (Feb 2024, tax year 2023/24): 0.0001 BTC disposed for £4.20
        # out of the pool (0.1 BTC @ £4,010).
        [fee_disp] = r.years[2023].disposals
        self.assertEqual(fee_disp.proceeds, D("4.2"))
        self.assertEqual(fee_disp.cost, D("4.010"))
        # Sale (June 2024, 2024/25): 0.05 BTC from remaining pool 0.0999 @ £4,005.99.
        [sale] = r.years[2024].disposals
        self.assertEqual(sale.proceeds, D(2600))
        self.assertAlmostEqual(float(sale.cost), 4005.99 * 0.05 / 0.0999, places=6)
        self.assertEqual(r.years[2023].income_total, D(25))


# Header row from a real Koinly export (values below are made up).
FULL_HEADER = ("ID (read-only),Parent ID (read-only),Date (UTC),Type,Tag,From Wallet (read-only),"
               "From Wallet ID,From Amount,From Currency,To Wallet (read-only),To Wallet ID,"
               "To Amount,To Currency,Fee Amount,Fee Currency,Net Worth Amount,Net Worth Currency,"
               "Fee Worth Amount,Fee Worth Currency,Net Value (read-only),Fee Value (read-only),"
               "Value Currency (read-only),Deleted,From Source (read-only),To Source (read-only),"
               "Negative Balances (read-only),Missing Rates (read-only),"
               "Missing Cost Basis (read-only),Synced To Accounting At (UTC read-only),TxSrc,"
               "TxDest,TxHash,Method Name (read-only),Description")


class KoinlyFullExport(unittest.TestCase):
    def rows(self, *rows):
        cols = FULL_HEADER.split(",")
        return "\n".join([FULL_HEADER] + [
            ",".join(str(r.get(c, "")) for c in cols) for r in rows])

    def test_from_to_columns_and_values(self):
        text = self.rows(
            {"ID (read-only)": "a1", "Date (UTC)": "2024-01-11 10:00:00 UTC", "Type": "buy",
             "From Amount": "4000", "From Currency": "GBP", "To Amount": "0.1",
             "To Currency": "BTC", "Fee Amount": "10", "Fee Currency": "GBP",
             "Net Value (read-only)": "4000", "Fee Value (read-only)": "10",
             "Value Currency (read-only)": "GBP", "Deleted": "false"},
            {"ID (read-only)": "a2", "Date (UTC)": "2024-06-01 10:00:00 UTC", "Type": "exchange",
             "From Amount": "0.05", "From Currency": "BTC", "To Amount": "1",
             "To Currency": "ETH", "Net Value (read-only)": "2600",
             "Value Currency (read-only)": "GBP", "Deleted": "false",
             "Missing Rates (read-only)": "true"},
            {"ID (read-only)": "a3", "Date (UTC)": "2024-07-01 10:00:00 UTC", "Type": "sell",
             "From Amount": "1", "From Currency": "ETH", "To Amount": "9999",
             "To Currency": "GBP", "Deleted": "true"},
        )
        self.assertTrue(koinly.looks_like_koinly(FULL_HEADER.split(",")))
        txs, errors, warnings = parse(text)
        self.assertEqual(errors, [])
        self.assertEqual(len(txs), 2)  # deleted row skipped
        buy, swap = txs
        self.assertEqual((buy.sent_asset, buy.received_asset), ("GBP", "BTC"))
        self.assertEqual(buy.fee_value_gbp, D(10))
        self.assertEqual(swap.value_gbp, D(2600))
        self.assertIn("koinly a2", swap.source)
        self.assertTrue(any("missing rates" in w for w in warnings))

    def test_falls_back_to_net_worth(self):
        text = self.rows({"Date (UTC)": "2024-06-01 10:00:00 UTC", "Type": "exchange",
                          "From Amount": "1", "From Currency": "ETH", "To Amount": "0.05",
                          "To Currency": "BTC", "Net Worth Amount": "2500",
                          "Net Worth Currency": "GBP"})
        txs, errors, _ = parse(text)
        self.assertEqual(errors, [])
        self.assertEqual(txs[0].value_gbp, D(2500))

    def test_non_gbp_value_is_error(self):
        text = self.rows({"Date (UTC)": "2024-06-01 10:00:00 UTC", "Type": "exchange",
                          "From Amount": "1", "From Currency": "ETH", "To Amount": "0.05",
                          "To Currency": "BTC", "Net Value (read-only)": "3000",
                          "Value Currency (read-only)": "USD"})
        _, errors, _ = parse(text)
        self.assertEqual(len(errors), 1)
        self.assertIn("not GBP", errors[0])


class KoinlyCurrencyIds(unittest.TestCase):
    """Real exports suffix currencies with Koinly ids ("GBP;12") and may be tab-separated."""

    HEADER = FULL_HEADER.split(",")

    def make(self, delim, rows):
        lines = [delim.join(self.HEADER)]
        for r in rows:
            lines.append(delim.join(r.get(c, "") for c in self.HEADER))
        return "\n".join(lines) + "\n"

    ROWS = [
        {"ID (read-only)": "x1", "Date (UTC)": "2020-08-03 16:18:04", "Type": "trade",
         "From Wallet (read-only)": "Crypto.com;crypto_com", "From Amount": "100",
         "From Currency": "GBP;12", "To Wallet (read-only)": "Crypto.com;crypto_com",
         "To Amount": "1000", "To Currency": "CRO;3219", "Fee Amount": "0",
         "Net Worth Amount": "100", "Net Worth Currency": "GBP;12",
         "Net Value (read-only)": "100", "Fee Value (read-only)": "0",
         "Value Currency (read-only)": "GBP;12", "Deleted": "false"},
        {"ID (read-only)": "x2", "Date (UTC)": "2020-08-03 17:27:01", "Type": "deposit",
         "To Amount": "50", "To Currency": "CRO;3219", "Fee Amount": "0",
         "Net Worth Amount": "10", "Net Worth Currency": "USD;10",
         "Net Value (read-only)": "7.5", "Value Currency (read-only)": "GBP;12",
         "Deleted": "false", "Description": "Sign-up Bonus Unlocked"},
        {"ID (read-only)": "x3", "Date (UTC)": "2020-08-10 00:42:08", "Type": "deposit",
         "Tag": "reward", "To Amount": "10", "To Currency": "CRO;3219", "Fee Amount": "0",
         "Net Value (read-only)": "1.5", "Value Currency (read-only)": "GBP;12",
         "Deleted": "false", "Description": "Crypto Earn"},
        {"ID (read-only)": "x4", "Date (UTC)": "2020-09-01 12:00:00", "Type": "trade",
         "From Amount": "500", "From Currency": "CRO;3219", "To Amount": "80",
         "To Currency": "GBP;12", "Fee Amount": "0",
         "Net Value (read-only)": "80", "Value Currency (read-only)": "GBP;12",
         "Deleted": "false"},
    ]

    def check(self, delim):
        import tempfile, os
        from cryptop.report import load
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "export.csv")
            with open(p, "w", newline="") as f:
                f.write(self.make(delim, self.ROWS))
            txs, errors, warnings = load([p])
        self.assertEqual(errors, [])
        self.assertEqual([t.type for t in txs],
                         [TxType.TRADE, TxType.DEPOSIT, TxType.INCOME, TxType.TRADE])
        self.assertEqual(txs[0].sent_asset, "GBP")
        self.assertEqual(txs[0].received_asset, "CRO")
        self.assertEqual(txs[2].value_gbp, D("1.5"))
        r = build(txs)
        [sale] = r.years[2020].disposals
        # pool: 1000 CRO @ £100 + 10 CRO income @ £1.50 -> 1010 CRO @ £101.50
        self.assertEqual(sale.cost.quantize(D("0.0001")), (D("101.5") * 500 / 1010).quantize(D("0.0001")))
        self.assertEqual([(g.type, g.asset, g.description) for g in r.movements],
                         [("deposit", "CRO", "Sign-up Bonus Unlocked")])

    def test_comma(self):
        self.check(",")

    def test_tab(self):
        self.check("\t")

    def test_xlsx_rejected(self):
        import tempfile, os
        from cryptop.report import load
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "export.csv")
            with open(p, "wb") as f:
                f.write(b"PK\x03\x04junk")
            _, errors, _ = load([p])
        self.assertIn("Excel", errors[0])


if __name__ == "__main__":
    unittest.main()
