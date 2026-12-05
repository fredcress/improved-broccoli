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


if __name__ == "__main__":
    unittest.main()
