import csv
import io
import os
import re
import tempfile
import unittest
from pathlib import Path

SAMPLE = """date,type,sent_amount,sent_asset,received_amount,received_asset,value_gbp,description
2023-05-01T10:00:00Z,trade,100,GBP,1000,CRO,,
2023-05-03T10:00:00Z,deposit,,,3,CRO,0.25,Card Cashback
2023-05-04T10:00:00Z,deposit,,,2,CRO,0.20,Crypto Earn
2024-05-05T10:00:00Z,deposit,,,36000,CRO,5,Supercharger Reward
2024-06-01T10:00:00Z,trade,500,CRO,,GBP,,
2024-06-01T10:00:00Z,trade,500,CRO,60,GBP,,
2024-07-01T10:00:00Z,trade,600,CRO,20,GBP,,
2024-07-02T10:00:00Z,withdrawal,10,CRO,,,1,Card Cashback Reversal
"""


class Pages(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["CRYPTOP_DATA"] = self.tmp.name
        (Path(self.tmp.name) / "imports").mkdir()
        (Path(self.tmp.name) / "imports" / "t.csv").write_text(SAMPLE)
        from cryptop import web
        self.web = web
        self.ctx = web.context()

    def tearDown(self):
        os.environ.pop("CRYPTOP_DATA", None)
        os.environ.pop("CRYPTOP_PASSWORD", None)
        self.tmp.cleanup()

    def test_every_page_renders(self):
        from cryptop import ui
        pages = {
            "overview": ui.overview(self.ctx), "year": ui.year_page(self.ctx, 2024),
            "year-default": ui.year_page(self.ctx, None), "holdings": ui.holdings(self.ctx),
            "ledger": ui.ledger_page(self.ctx, "CRO"), "review": ui.review(self.ctx),
            "rules": ui.rules_page(self.ctx), "imports": ui.imports_page(self.ctx),
            "editor": ui.rules_editor(self.ctx, "[]", "oops"),
        }
        for name, b in pages.items():
            html = b.decode()
            self.assertTrue(html.startswith("<!DOCTYPE html>"), name)
            self.assertEqual(html.count("<table"), html.count("</table>"), name)
            self.assertNotRegex(html, r"\d E\+\d|\dE\+\d", name)  # no exponent quantities

    def test_overview_content(self):
        html = self.web.render().decode()
        self.assertIn("Net capital gain by tax year", html)
        self.assertIn("<svg", html)
        self.assertIn("2024/25", html)
        self.assertIn("/review", html)

    def test_year_disposals_and_tags(self):
        from cryptop import ui
        html = ui.year_page(self.ctx, 2024).decode()
        self.assertIn("Disposals", html)
        self.assertIn("class='tag", html)
        self.assertIn("Download CSV", html)

    def test_review_has_unclassified_and_errors(self):
        from cryptop import ui
        html = ui.review(self.ctx).decode()
        self.assertIn("Supercharger Reward", html)
        self.assertIn("Card Cashback Reversal", html)
        self.assertIn("could not be used", html)  # trade row without received amount
        self.assertIn("name='action'", html)

    def test_ledger_flags_negative(self):
        from cryptop import ui
        html = ui.ledger_page(self.ctx, "CRO").decode()
        self.assertIn("first-negative", html)
        self.assertIn("36,000", html)  # formatted quantity

    def test_csv_download(self):
        out = self.web.disposals_csv(2024).decode()
        self.assertIn("2024-06-01,CRO,500", out)


class Formatting(unittest.TestCase):
    def test_qty_and_money(self):
        from decimal import Decimal as D
        from cryptop.ui import money, qty
        self.assertEqual(qty(D("3.6E+4")), "36,000")
        self.assertEqual(qty(D("2E+3")), "2,000")
        self.assertEqual(qty(D("-0.40556297")), "-0.40556297")
        self.assertEqual(qty(D("1890.3400")), "1,890.34")
        self.assertEqual(money(D("-1234.5")), "-£1,234.50")
        self.assertEqual(money(D("0")), "£0.00")


class Sessions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["CRYPTOP_DATA"] = self.tmp.name
        os.environ["CRYPTOP_PASSWORD"] = "pw1"

    def tearDown(self):
        os.environ.pop("CRYPTOP_DATA", None)
        os.environ.pop("CRYPTOP_PASSWORD", None)
        self.tmp.cleanup()

    def test_session_roundtrip_expiry_and_password_change(self):
        from cryptop import web
        tok = web.make_session(now=1000)
        self.assertTrue(web.valid_session(tok, now=1001))
        self.assertFalse(web.valid_session(tok, now=1000 + 31 * 86400))
        exp, _, sig = tok.partition(".")
        self.assertFalse(web.valid_session(f"{int(exp) + 999}.{sig}", now=1001))
        self.assertFalse(web.valid_session("garbage", now=1001))
        os.environ["CRYPTOP_PASSWORD"] = "pw2"
        self.assertFalse(web.valid_session(tok, now=1001))


if __name__ == "__main__":
    unittest.main()
