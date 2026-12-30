"""Tests are isolated. No user profile or real meal photos are needed."""
from contextlib import closing
from datetime import date, timedelta
import json
from pathlib import Path
import shutil
import subprocess
import sys
import sqlite3
import tempfile
import unittest

import healthm


LEGACY_SCHEMA = """
CREATE TABLE IF NOT EXISTS profile (
    id INTEGER PRIMARY KEY CHECK(id=1),
    height_cm REAL, goal TEXT, target_weight_kg REAL, target_fat_pct REAL,
    target_kcal REAL, target_protein_g REAL, timezone TEXT
);
INSERT OR IGNORE INTO profile(id) VALUES (1);
CREATE TABLE IF NOT EXISTS body (
    day TEXT PRIMARY KEY, weight_kg REAL, fat_pct REAL,
    CHECK(weight_kg IS NOT NULL OR fat_pct IS NOT NULL)
);
CREATE TABLE IF NOT EXISTS meals (
    id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL,
    meal TEXT NOT NULL, input TEXT NOT NULL, items TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('draft','saved')),
    version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS meals_by_day ON meals(state,day);
PRAGMA user_version=1;
"""


def meal(**overrides):
    return dict({"meal": "午餐", "input": "照片", "items": [
        {"name": "模拟食物甲", "amount": 150, "unit": "g", "basis": 100,
         "kcal": 120, "protein_g": 4, "fat_g": 2, "carbs_g": 21.5},
        {"name": "模拟饮品乙", "amount": 1, "unit": "瓶", "kcal": 50,
         "protein_g": 2, "fat_g": 0, "carbs_g": 10.5, "source": "包装标示"}
    ]}, **overrides)


class DiaryTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / "data" / "health.db"
        self.db = healthm.connect(self.path)
        self.addCleanup(self.db.close)

    def run_op(self, op, **args):
        return healthm.execute(self.db, {"op": op, **args})

    def test_empty_and_private(self):
        self.assertEqual(self.path.stat().st_mode & 0o077, 0)
        self.assertEqual(self.path.parent.stat().st_mode & 0o077, 0)
        self.assertFalse(self.run_op("status")["profile_set"])
        self.assertIsNone(self.run_op("diary")["totals"]["kcal"])

    def test_energy_preview(self):
        self.run_op("profile", age_years=40, sex="女", height_cm=160,
                    weight_kg=65, target_kcal=1800)
        self.assertIsNone(self.run_op("energy", day="昨天")["resting_kcal"])
        self.assertIsNone(self.run_op("energy", total_kcal=2100, intake_complete=True)["deficit_kcal"])
        saved = self.run_op("meal", **meal())
        self.run_op("confirm", id=saved["id"], version=1)
        preview = self.run_op("energy")
        self.assertEqual(preview["resting_kcal"], 1289)
        self.assertEqual(preview["logged_kcal"], 230)
        self.assertIsNone(preview["expenditure_kcal"])
        self.assertEqual(len(preview["needs"]), 2)
        self.assertIsNone(self.run_op("energy", total_kcal=1800)["deficit_kcal"])
        light = self.run_op("energy", activity="轻", intake_complete=True)
        self.assertEqual(light["expenditure_range_kcal"], [1805, 2178])
        self.assertEqual(light["deficit_range_kcal"], [1575, 1948])
        self.assertEqual(light["needs"], [])
        self.run_op("profile", age_years=41)
        self.assertEqual(self.run_op("energy")["resting_kcal"], 1284)
        self.run_op("profile", age_years=15)
        self.assertIsNone(self.run_op("energy", pal=1.5, intake_complete=True)["deficit_kcal"])
        for args in ({"pal": True}, {"pal": 0.8}, {"total_kcal": 2000, "activity": "高"},
                     {"activity": "xx"}, {"intake_complete": 1}, {"total_kcal": 0}):
            with self.assertRaises(ValueError):
                self.run_op("energy", **args)

    def test_energy_blocked_by_pending_and_unknown(self):
        args = dict(total_kcal=2000, intake_complete=True)
        saved = self.run_op("meal", **meal(items=[
            {"name":"模拟合计", "amount":1, "unit":"份", "kcal":2050}]))
        self.run_op("confirm", id=saved["id"], version=1)
        self.assertEqual(self.run_op("energy", **args)["deficit_kcal"], -50)
        self.run_op("add_member", name="测试家庭成员")
        self.assertIsNone(self.run_op("energy", member=2, **args)["logged_kcal"])
        draft = self.run_op("meal", **meal(items=[{"name":"模拟未知", "amount":1, "unit":"份"}]))
        self.assertIsNone(self.run_op("energy", **args)["deficit_kcal"])
        self.run_op("confirm", id=draft["id"], version=1)
        result = self.run_op("energy", **args)
        self.assertEqual(result["missing_kcal_items"], 1)
        self.assertIsNone(result["deficit_kcal"])

    def test_profile_and_partial_daily_body(self):
        info = self.run_op("profile", height_cm=175, weight_kg=70, fat_pct=22,
                           goal="模拟目标", target_weight_kg=68, timezone="Asia/Shanghai")
        self.assertEqual(info["zone"], "Asia/Shanghai")
        self.run_op("body", day="昨天", weight_kg=71)
        self.run_op("body", fat_pct=21, replace=True)
        updated = self.run_op("profile", target_protein_g=120)["profile"]
        self.assertEqual(updated["latest_weight_kg"]["weight_kg"], 70)
        self.assertEqual(updated["latest_fat_pct"]["fat_pct"], 21)
        self.assertEqual(updated["height_cm"], 175)
        self.assertEqual(self.run_op("status")["body_days"], 2)

    def test_profile_conflict_rolls_back(self):
        self.run_op("body", weight_kg=70)
        with self.assertRaises(ValueError):
            self.run_op("profile", weight_kg=71, height_cm=180, fat_pct=20)
        p = self.run_op("profile")["profile"]
        self.assertIsNone(p["height_cm"])
        self.assertIsNone(p["latest_fat_pct"])
        self.assertEqual(self.run_op("body", weight_kg=70, fat_pct=20)["fat_pct"], 20)

    def test_draft_scale_confirm_edit_and_query(self):
        a = self.run_op("meal", **meal())
        self.assertEqual(self.run_op("pending")[0]["id"], a["id"])
        self.assertEqual(self.run_op("diary")["days"], {})
        self.assertEqual(a["totals"]["kcal"], 230)
        b = self.run_op("edit", id=a["id"], version=1, index=1, amount=75)
        self.assertEqual([n["kcal"] for n in b["per_item"]], [90, 50])
        self.assertEqual(b["totals"]["kcal"], 140)
        self.assertEqual(b["totals"]["protein_g"], 5)
        self.assertEqual(b["totals"]["carbs_g"], 26.6)
        self.assertEqual(b["state"], "draft")
        c = self.run_op("confirm", id=a["id"], version=2)
        self.assertEqual(c["state"], "saved")
        self.assertEqual(self.run_op("diary")["totals"]["kcal"], 140)
        self.assertEqual(self.run_op("pending"), [])
        self.run_op("edit", id=a["id"], version=3, day="昨天", meal="晚餐", index=1, amount=150)
        self.assertEqual(self.run_op("diary")["days"], {})
        self.assertEqual(self.run_op("diary", day="昨天")["totals"]["kcal"], 230)
        self.assertEqual(self.run_op("show", id=a["id"])["meal"], "晚餐")

    def test_text_meal_unknowns_are_not_zero(self):
        a = self.run_op("meal", **meal(input="文字", items=[
            {"name": "未知", "amount": 1, "unit": "份"},
            {"name": "标签", "amount": 1, "unit": "盒", "kcal": 15, "source": "用户提供"}]))
        self.run_op("confirm", id=a["id"], version=1)
        sums = self.run_op("diary")["totals"]
        self.assertEqual(sums["kcal"], 15)
        self.assertEqual(sums["missing_items"]["kcal"], 1)
        self.assertIsNone(sums["protein_g"])
        self.assertEqual(sums["missing_items"]["fat_g"], 2)

    def test_whole_serving_and_item_replacement(self):
        a = self.run_op("meal", **meal(input="文字", items=[
            {"name": "模拟食品", "amount": 2, "unit": "个", "kcal": 300}]))
        b = self.run_op("edit", id=a["id"], version=1, index=1, amount=1)
        self.assertEqual(b["totals"]["kcal"], 150)
        c = self.run_op("edit", id=a["id"], version=2, items=b["items"] + [
            {"name": "模拟饮料", "amount": 250, "unit": "ml", "basis": 100, "kcal": 25}])
        self.assertEqual(c["totals"]["kcal"], 212.5)
        self.assertEqual(c["totals"]["estimated_items"], 2)
        self.assertEqual(self.run_op("diary")["days"], {})

    def test_repeated_submission_and_discard(self):
        a = self.run_op("meal", **meal())
        b = self.run_op("meal", **meal(input="文字"))
        self.assertEqual(b["possible_duplicate"], a["id"])
        self.run_op("discard", id=a["id"], version=1)
        self.assertEqual(self.run_op("pending"), [])
        c = self.run_op("meal", **meal())
        self.assertNotEqual(a["id"], c["id"])
        self.run_op("confirm", id=c["id"], version=1)
        with self.assertRaises(ValueError):
            self.run_op("discard", id=c["id"], version=2)
        self.assertIn("possible_duplicate", self.run_op("meal", **meal()))
        self.run_op("meal", **meal(repeat=True))
        self.assertEqual(self.run_op("status")["meals"], {"draft": 1, "saved": 1})

    def test_other_chat_does_not_overwrite_newer_changes(self):
        a = self.run_op("meal", **meal())
        with closing(healthm.connect(self.path)) as other:
            healthm.execute(other, {"op": "edit", "id": a["id"], "version": 1, "meal": "早餐"})
        for op in ("confirm", "discard", "edit"):
            with self.assertRaises(ValueError):
                self.run_op(op, id=a["id"], version=1)
        self.assertEqual(self.run_op("show", id=a["id"])["meal"], "早餐")

    def test_multiple_entries_and_range(self):
        for day in ("今天", "昨天"):
            for slot in ("早餐", "加餐"):
                a = self.run_op("meal", **meal(day=day, meal=slot))
                self.run_op("confirm", id=a["id"], version=1)
        self.run_op("body", day="前天", weight_kg=65)
        history = self.run_op("diary", start="前天")
        self.assertEqual(len(history["days"]), 3)
        self.assertEqual(history["days_with_meals"], 2)
        self.assertEqual(history["totals"]["kcal"], 920)

    def test_invalid_input(self):
        for request in [
            {"op": "body", "fat_pct": 101}, {"op": "body", "weight_kg": -1},
            {"op": "body", "weight_kg": True}, {"op": "profile", "timezone": "invalid-zone"},
            {"op": "body", "day": "2025-02-29", "fat_pct": 20},
            {"op": "diary", "start": "今天", "end": "昨天"},
            {"op": "profile", "height": 178}, {"op": "meal", **meal(items=[])},
            {"op": "meal", **meal(items=[{"name": "甲", "unit": "g", "amount": 1, "basis": 0}])},
            {"op": "meal", **meal(items=[{"name": "甲", "unit": "g", "amount": 1, "kcal": -1}])},
            {"op": "meal", **meal(items=[{"name": "甲", "unit": "g", "amount": 1, "photo": "fake"}])},
        ]:
            with self.subTest(request=request), self.assertRaises(ValueError):
                healthm.execute(self.db, request)
        self.assertFalse(self.run_op("status")["profile_set"])
        self.assertFalse(self.run_op("pending"))

    def test_day_boundaries(self):
        self.assertEqual(healthm.day_of("昨天", date(2024, 3, 1)), "2024-02-29")
        self.assertEqual(healthm.day_of("前天", date(2026, 1, 1)), "2025-12-30")
        with self.assertRaises(ValueError):
            healthm.day_of((date.today() + timedelta(days=1)).isoformat(), date.today())

    def test_household_isolation(self):
        other = self.run_op("add_member", name="家人甲")
        self.assertEqual(self.run_op("members"), [{"id": 1, "name": "本人"}, other])
        self.run_op("profile", height_cm=170, weight_kg=73, goal="目标 A")
        self.run_op("profile", member=other["id"], height_cm=160, weight_kg=56,
                    goal="目标 B", timezone="Asia/Tokyo")
        self.assertEqual(self.run_op("profile", member="家人甲")["profile"]["goal"], "目标 B")
        self.assertEqual(self.run_op("profile")["profile"]["height_cm"], 170)
        self.assertEqual(self.run_op("status", member="家人甲")["zone"], "Asia/Tokyo")
        self.assertEqual(self.run_op("profile")["profile"]["latest_weight_kg"]["weight_kg"], 73)
        a = self.run_op("meal", **meal())
        b = self.run_op("meal", member="家人甲", **meal())
        self.assertNotEqual(a["id"], b["id"])
        self.assertEqual([row["id"] for row in self.run_op("pending")], [a["id"]])
        for op in ("show", "discard", "edit", "confirm"):
            with self.assertRaisesRegex(ValueError, "没有找到"):
                self.run_op(op, id=b["id"], version=1)
        self.run_op("confirm", member="家人甲", id=b["id"], version=1)
        self.assertIsNone(self.run_op("diary")["totals"]["kcal"])
        self.assertEqual(self.run_op("diary", member="家人甲")["totals"]["kcal"], 230)
        self.assertEqual(self.run_op("status")["meals"], {"draft": 1})
        with self.assertRaises(ValueError):
            self.run_op("add_member", name=" 家人甲 ")
        with self.assertRaises(ValueError):
            self.run_op("body", member="不存在", weight_kg=60)

    def test_reference_and_measured_are_distinct(self):
        self.run_op("profile", age_years=30, sex="男", height_cm=180, weight_kg=81)
        ref = self.run_op("bmi_reference")
        self.assertAlmostEqual(ref["bmi"], 25)
        self.assertEqual(ref["estimated_fat_pct"], 20.7)
        self.assertIsNone(self.run_op("profile")["profile"]["target_weight_kg"])
        self.run_op("bmi_reference", targets=True, estimate=True)
        p = self.run_op("profile")["profile"]
        self.assertEqual(p["target_fat_pct"], 16.2)
        self.assertEqual(p["latest_fat_estimate"]["estimated_fat_pct"], 20.7)
        self.assertIsNone(p["latest_fat_pct"])
        self.run_op("body", fat_pct=19)
        self.assertIsNone(self.run_op("profile")["profile"]["latest_fat_estimate"])
        with self.assertRaises(ValueError):
            self.run_op("bmi_reference", estimate=True)
        self.assertEqual(self.run_op("profile")["profile"]["latest_fat_pct"]["fat_pct"], 19)
        self.run_op("add_member", name="乙")
        self.run_op("profile", member="乙", age_years=15, sex="男", height_cm=165, weight_kg=60)
        with self.assertRaises(ValueError):
            self.run_op("bmi_reference", member="乙", targets=True)

    def test_migration_from_v1(self):
        path = self.root / "old.db"
        with closing(sqlite3.connect(path)) as old:
            old.executescript(LEGACY_SCHEMA)
            old.execute("UPDATE profile SET goal='保留目标',height_cm=177")
            old.execute("INSERT INTO body VALUES('2025-01-01',75,23)")
            for state in ("saved", "draft", "draft"):
                old.execute("INSERT INTO meals(day,meal,input,items,state,version) VALUES(?,?,?,?,?,3)",
                            ("2025-01-01", "午餐", "照片", json.dumps(healthm.normalize(meal()["items"])), state))
            old.execute("DELETE FROM meals WHERE id=3")
            old.commit()
        with closing(healthm.connect(path)) as db:
            self.assertEqual(healthm.execute(db, {"op":"profile"})["profile"]["goal"], "保留目标")
            day = healthm.execute(db, {"op":"diary","day":"2025-01-01"})["days"]["2025-01-01"]
            self.assertEqual(day["body"]["fat_pct"], 23)
            self.assertEqual(day["meals"][0]["id"], 1)
            self.assertEqual(healthm.execute(db, {"op":"pending"})[0]["version"], 3)
            healthm.execute(db, {"op":"add_member", "name":"测试成员"})
            self.assertEqual(healthm.execute(db, {"op":"pending", "member":2}), [])
            m = healthm.execute(db, {"op":"meal", "member":2, **meal()})
            self.assertGreater(m["id"], 3)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
        with closing(healthm.connect(path)) as db:
            self.assertEqual(len(healthm.execute(db, {"op":"members"})), 2)

    def test_new_process_persistence(self):
        script = self.root / "healthm.py"
        shutil.copyfile(healthm.__file__, script)
        def cli(op, **args):
            p = subprocess.run([sys.executable, str(script)], text=True, capture_output=True,
                               input=json.dumps({"op": op, **args}), check=True)
            return json.loads(p.stdout)
        cli("profile", height_cm=173)
        a = cli("meal", **meal())
        self.assertEqual(cli("pending")[0]["id"], a["id"])
        cli("confirm", id=a["id"], version=a["version"])
        self.assertEqual(cli("diary")["totals"]["kcal"], 230)
        self.assertEqual(cli("profile")["profile"]["height_cm"], 173)


if __name__ == "__main__":
    unittest.main()
