"""Synthetic-only tests for report periods, coverage and privacy."""
from datetime import date, timedelta
from pathlib import Path
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

import healthm as hm
import health_report as hr
import pack_skill


class HealthReportTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / "healthm-data" / "health.db"
        self.db = hm.connect(self.path)
        self.addCleanup(self.db.close)
        self.end = date(2024, 3, 2)

    def op(self, op, **kwargs):
        return hm.execute(self.db, dict(op=op, **kwargs))

    def add(self, offset, name, member=1, saved=True, **macros):
        day = (self.end - timedelta(days=offset)).isoformat()
        item = dict(name=name, amount=1, unit="份", **macros)
        row = self.op("meal", day=day, member=member, meal="早餐", items=[item])
        if saved:
            self.op("confirm", member=member, id=row["id"], version=row["version"])
        return row["id"]

    def view(self, period="week", who=1, **kwargs):
        return hr.snapshot(self.db, who=who, period=period, end=self.end.isoformat(), **kwargs)

    def test_calendar_boundaries(self):
        spans = hr.windows("overview", self.end)
        self.assertEqual(spans["day"], (self.end, self.end))
        self.assertEqual(spans["week"][0], date(2024, 2, 25))
        self.assertEqual(spans["month"][0], date(2024, 2, 2))
        self.assertEqual(len(spans), 5)
        self.assertEqual(self.view("custom", start="2024-02-29")["views"]["custom"][0]["span"], 3)
        for key, start in (("custom", None), ("custom", "2024-03-03"), ("week", "2024-02-25")):
            with self.assertRaises(ValueError):
                self.view(key, start=start)

    def test_incomplete_days_zero_and_comparison(self):
        self.add(0, "第一项", kcal=80, fat_g=5)
        self.add(0, "第二项", protein_g=22)
        self.add(1, "第三项", kcal=200, protein_g=10)
        self.add(6, "零值", kcal=0, protein_g=0)
        self.add(7, "前期", kcal=180)
        self.add(14, "更早", kcal=800)
        s, days = self.view()["views"]["week"]
        self.assertEqual(len(days), 3)
        self.assertEqual((s["meal_count"], s["meal_days"]), (4, 3))
        self.assertEqual(s["totals"]["kcal"], 280)
        self.assertEqual(s["by_slot"]["早餐"], 280)
        self.assertEqual(s["metrics"]["kcal"]["mean"], 100)
        self.assertEqual(s["metrics"]["kcal"]["n"], 2)
        self.assertEqual(s["metrics"]["kcal"]["delta"], -80)
        self.assertEqual(s["metrics"]["protein_g"]["mean"], 5)
        self.assertIsNone(s["metrics"]["fat_g"]["mean"])
        self.assertIn("已知部分", hr.render(self.view()))

    def test_privacy_and_escaping(self):
        other = self.op("add_member", name="仅他人可见")["id"]
        self.add(0, "私有记录", member=other, kcal=980)
        self.add(0, "草稿秘密", saved=False, kcal=999)
        self.add(0, "<script>unsafe()</script>", kcal=80)
        self.add(1, "前一天的内容", kcal=90)
        page = hr.render(self.view("day"))
        for secret in ("仅他人可见", "私有记录", "草稿秘密", "前一天的内容", "<script>", "http://", "https://"):
            self.assertNotIn(secret, page)
        self.assertIn("&lt;script&gt;", page)
        self.assertEqual(self.view("day", who=other)["views"]["day"][0]["totals"]["kcal"], 980)
        with self.assertRaises(ValueError):
            self.view(who=999)

    def test_estimate_never_enters_fat_trend(self):
        self.op("body", day="2024-03-02", weight_kg=78)
        with self.db:
            self.db.execute("UPDATE body SET estimated_fat_pct=21,estimate_method='模拟'")
        data = self.view()
        self.assertNotIn("21%", hr.render(self.view("custom", start="2024-03-02", who=1)).replace("估算 21%", ""))
        self.assertIn("估算 21%", hr.render(data))
        self.assertEqual(data["views"]["week"][0]["metrics"]["fat_pct"]["n"], 0)
        self.assertIn("暂不判断趋势", hr.render(data))
        self.op("body", day="2024-02-29", fat_pct=22.3)
        m = self.view()["views"]["week"][0]["metrics"]["fat_pct"]
        self.assertEqual((m["n"], m["mean"]), (1, 22.3))

    def test_readonly_report_refresh_and_permissions(self):
        key = self.add(0, "模拟食物", kcal=300)
        def render_report():
            before = self.path.read_bytes()
            out = hr.generate(self.path, self.root / "reports", period="week", end=self.end.isoformat())
            self.assertEqual(before, self.path.read_bytes())
            return Path(out["file"])
        first = render_report()
        self.assertEqual(first.stat().st_mode & 0o077, 0)
        self.assertEqual(first.parent.stat().st_mode & 0o077, 0)
        self.assertIn("300 千卡", first.read_text())
        self.op("edit", id=key, version=2, changes=[{"index": 1, "share": [1, 2]}])
        self.assertEqual(first, render_report())
        self.assertIn("150 千卡", first.read_text())
        with self.assertRaises(sqlite3.OperationalError):
            hr.generate(self.root / "missing.db", self.root)
        self.assertFalse((self.root / "missing.db").exists())

    def test_empty_and_long_range(self):
        self.assertIn("还没有已确认的记录", hr.render(self.view("overview")))
        self.add(0, "首日", kcal=123)
        self.add(364, "末日", kcal=456)
        page = hr.render(self.view("year"))
        self.assertIn("首日", page)
        self.assertIn("末日", page)
        self.assertIn("每 8 天一组", page)

    def test_export_for_standalone_meal_tracker(self):
        package = self.root / "report.zip"
        pack_skill.build(package, "health-report")
        with ZipFile(package) as z:
            self.assertEqual(set(z.namelist()), {"health-report/" + k for k in (
                "SKILL.md","agents/openai.yaml","scripts/health_report.py",
                "scripts/health_report.css","scripts/healthm.py")})
            z.extractall(self.root)
        self.add(0, "临时测试餐", kcal=123)
        result = subprocess.run([sys.executable, "-B", "health-report/scripts/health_report.py",
                                 "--workspace", "week", "--end", self.end.isoformat()], cwd=self.root,
                                text=True, capture_output=True, check=True)
        out = json.loads(result.stdout)
        self.assertEqual(out["summary"]["totals"]["kcal"], 123)
        self.assertIn("临时测试餐", Path(out["file"]).read_text())


if __name__ == "__main__":
    unittest.main()
