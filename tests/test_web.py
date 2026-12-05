import os
import tempfile
import unittest
from pathlib import Path

SAMPLE = """date,type,sent_amount,sent_asset,received_amount,received_asset,value_gbp,description
2024-05-01T10:00:00Z,trade,100,GBP,1000,CRO,,
2024-05-03T10:00:00Z,deposit,,,3,CRO,0.25,Card Cashback
2024-05-04T10:00:00Z,deposit,,,2,CRO,0.20,Crypto Earn
2024-05-05T10:00:00Z,deposit,,,50,CRO,5,Supercharger Reward
2024-06-01T10:00:00Z,trade,500,CRO,,GBP,,
2024-06-01T10:00:00Z,trade,500,CRO,60,GBP,,
2024-07-01T10:00:00Z,withdrawal,10,CRO,,,1,Card Cashback Reversal
"""


class RenderPage(unittest.TestCase):
    """Render the full page with disposals, income, rules and unclassified rows."""

    def test_render_all_sections(self):
        from cryptop import web
        with tempfile.TemporaryDirectory() as d:
            os.environ["CRYPTOP_DATA"] = d
            try:
                (Path(d) / "imports").mkdir()
                (Path(d) / "imports" / "t.csv").write_text(SAMPLE)
                html = web.render(None).decode()
                for year in (2024, 2023):
                    web.render(year)
                csv_out = web.disposals_csv(2024).decode()
            finally:
                del os.environ["CRYPTOP_DATA"]
        self.assertIn("Classification rules", html)
        self.assertIn("card cashback", html)
        self.assertIn("Disposals", html)
        self.assertIn("s104", html)
        self.assertIn("Supercharger Reward", html)
        self.assertIn("Card Cashback Reversal", html)
        self.assertIn("Errors", html)  # the trade row with no received amount
        self.assertIn("2024-06-01,CRO,500", csv_out)


class AssetLedger(unittest.TestCase):
    def test_running_balance_and_ignored(self):
        from cryptop.report import build, ledger
        from cryptop.importers.generic import read_rows
        import csv, io
        text = """date,type,sent_amount,sent_asset,received_amount,received_asset,value_gbp,description
2024-05-01T10:00:00Z,trade,100,GBP,1000,CRO,,
2024-05-02T10:00:00Z,deposit,,,500,CRO,50,Mystery
2024-05-03T10:00:00Z,trade,1200,CRO,150,GBP,,
"""
        txs, errs = read_rows(csv.DictReader(io.StringIO(text)), "t")
        r = build(txs, [])
        lines = ledger(r, "CRO")
        self.assertEqual([(l.kind, str(l.balance)) for l in lines],
                         [("acquisition", "1000"), ("ignored deposit", "1000"),
                          ("disposal", "-200")])

    def test_asset_page_renders(self):
        from cryptop import web
        with tempfile.TemporaryDirectory() as d:
            os.environ["CRYPTOP_DATA"] = d
            try:
                (Path(d) / "imports").mkdir()
                (Path(d) / "imports" / "t.csv").write_text(SAMPLE)
                html = web.render_asset("CRO").decode()
                main = web.render(None).decode()
            finally:
                del os.environ["CRYPTOP_DATA"]
        self.assertIn("CRO ledger", html)
        self.assertIn("/asset?name=CRO", main)


if __name__ == "__main__":
    unittest.main()
