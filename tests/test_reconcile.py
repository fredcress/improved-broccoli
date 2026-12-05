import os
import tempfile
import unittest
from datetime import date
from decimal import Decimal as D
from pathlib import Path

from cryptop import reconcile as rec
from cryptop.models import Disposal, Match

# Made-up figures in the layout of Koinly's capital gains report export.
REPORT = """Capital gains report 2024-2025
"Date Sold","Date Acquired","Asset","Amount","Cost (GBP)","Proceeds (GBP)","Gain / loss","Notes","Wallet Name","Holding period"
"01/06/2024 10:00","Multiple","CRO;3219","1,000","£50.00","£60.00","£10.00","","Crypto.com","Long term"
"01/07/2024 09:00","","CRO","400","£16.00","£14.00","-£2.00","","Crypto.com",""
"01/07/2024 18:00","","CRO","200","£8.00","£6.00","-£2.00","","Crypto.com",""
"15/08/2024 12:00","","BTC","0.01","£300.00","£500.00","£200.00","","Kraken",""
"""


def disp(day, asset, q, proceeds, cost, fees="0"):
    return Disposal(day, asset, D(q), D(proceeds), D(fees),
                    [Match("s104", D(q), D(cost), D(proceeds), D(fees))])


class Parse(unittest.TestCase):
    def test_parses_preamble_uk_dates_and_money(self):
        rows, errors = rec.parse(REPORT, "r.csv")
        self.assertEqual(errors, [])
        self.assertEqual(len(rows), 4)
        r = rows[0]
        self.assertEqual((r.day, r.asset, r.qty, r.cost, r.proceeds, r.gain),
                         (date(2024, 6, 1), "CRO", D(1000), D(50), D(60), D(10)))
        self.assertEqual(rows[1].gain, D(-2))

    def test_utc_dates_convert_to_uk_day(self):
        text = "Date Sold,Asset,Amount,Cost (GBP),Proceeds (GBP)\n2024-06-01 23:30:00 UTC,ETH,1,10,15\n"
        rows, _ = rec.parse(text)
        self.assertEqual(rows[0].day, date(2024, 6, 2))  # BST
        self.assertEqual(rows[0].gain, D(5))  # computed when no gain column

    def test_transaction_export_is_rejected_clearly(self):
        with self.assertRaisesRegex(rec.GainsReportError, "capital gains report"):
            rec.parse("Date (UTC),Type,Sent Amount,Sent Currency\n2024-01-01,buy,1,GBP\n")

    def test_overlapping_files_warn(self):
        with tempfile.TemporaryDirectory() as t:
            for n in ("a.csv", "b.csv"):
                (Path(t) / n).write_text(REPORT)
            rows, errors, warnings = rec.load(sorted(Path(t).glob("*.csv")))
            self.assertEqual(len(rows), 8)
            self.assertTrue(any("counted twice" in w for w in warnings))


class Compare(unittest.TestCase):
    def setUp(self):
        rows, _ = rec.parse(REPORT)
        cryptop = [
            disp(date(2024, 6, 1), "CRO", "1000", "60", "50"),       # same
            disp(date(2024, 7, 1), "CRO", "600", "20", "30"),        # cost differs
            disp(date(2024, 8, 16), "BTC", "0.01", "500", "300"),    # a day later
            disp(date(2024, 9, 1), "ETH", "0.001", "2", "1"),        # only in cryptop
            disp(date(2020, 1, 1), "ETH", "1", "100", "50"),         # year not in Koinly
        ]
        self.res = rec.compare(cryptop, rows)

    def test_only_koinly_years(self):
        self.assertEqual(list(self.res), [2024])

    def test_lines(self):
        yc = self.res[2024]
        by = {(l.day, l.asset): l for l in yc.lines}
        self.assertFalse(by[(date(2024, 6, 1), "CRO")].differs)
        jul = by[(date(2024, 7, 1), "CRO")]
        self.assertEqual(jul.koinly.qty, D(600))  # same-day rows aggregated
        self.assertEqual(jul.gain_diff, D(-6))     # cryptop -10 vs Koinly -4
        self.assertEqual(jul.status, "cost differs")
        self.assertEqual(by[(date(2024, 8, 15), "BTC")].status, "only in Koinly")
        self.assertIn("time-zone", by[(date(2024, 8, 15), "BTC")].hint)
        self.assertEqual(by[(date(2024, 9, 1), "ETH")].status, "only in cryptop")
        self.assertEqual(yc.koinly_gain, D(206))
        self.assertEqual(yc.differing[0].asset, "BTC")
        self.assertEqual(len(yc.differing), 4)

    def test_cost_only_status(self):
        rows, _ = rec.parse(REPORT)
        res = rec.compare([disp(date(2024, 6, 1), "CRO", "1000", "60", "40")], rows)
        line = next(l for l in res[2024].lines if l.day == date(2024, 6, 1))
        self.assertEqual(line.status, "cost differs")
        self.assertEqual(res[2024].by_asset()[0][0], "BTC")


class Page(unittest.TestCase):
    def test_page_and_upload_dir(self):
        with tempfile.TemporaryDirectory() as t:
            os.environ["CRYPTOP_DATA"] = t
            try:
                from cryptop import web
                empty = web.compare_page(None, False).decode()
                self.assertIn("Drop Koinly capital gains reports", empty)
                (web.koinly_dir() / "gains.csv").write_text(REPORT)
                html = web.compare_page(2024, False).decode()
                self.assertIn("Days that differ", html)
                self.assertIn("only in Koinly", html)
                self.assertEqual(html.count("<table"), html.count("</table>"))
                self.assertIn("Show all days", html)
                self.assertIn("All disposal days", web.compare_page(2024, True).decode())
                # transaction imports must not pick up the Koinly report
                self.assertEqual(web.import_files(), [])
            finally:
                os.environ.pop("CRYPTOP_DATA", None)


if __name__ == "__main__":
    unittest.main()
