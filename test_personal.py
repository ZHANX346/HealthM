"""V0.5 fixtures use disposable databases, never a copy of a personal diary."""
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
import sqlite3
import tempfile
import unittest

import healthm as hm
import health_report as hr


def food(name="示例牛奶"):
    return {"name": name, "unit": "ml", "amount": 250, "basis": 100,
            "kj": 209.2, "protein_g": 3, "source": "包装标示"}


class PersonalTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = hm.connect(self.root / "test.db")
        self.addCleanup(self.db.close)
        self.today = hm.clock(self.db, 1)[0]

    def op(self, op, **kw):
        return hm.execute(self.db, dict(op=op, **kw))

    def saved(self, **kw):
        a = self.op("meal", meal="早餐", **kw)
        return self.op("confirm", id=a["id"], version=1, member=kw.get("member", 1))

    def test_migrate_v2_existing_household(self):
        path = self.root / "legacy.db"
        with closing(sqlite3.connect(path)) as db:
            db.executescript(hm.SCHEMA)
            db.execute("INSERT INTO profile(id,name,goal) VALUES(1,'本人','测试')")
            db.execute("INSERT INTO profile(id,name) VALUES(2,'第二位')")
            db.execute("INSERT INTO body(member_id,day,weight_kg) VALUES(2,'2025-01-01',60)")
            db.execute("PRAGMA user_version=2")
            db.commit()
        with closing(hm.connect(path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 3)
            self.assertEqual(hm.execute(db, {"op":"profile"})["profile"]["goal"], "测试")
            self.assertEqual(hm.execute(db, {"op":"status","member":2})["body_days"], 1)
            self.assertEqual(hm.execute(db, {"op":"favorites","member":2})["favorites"], [])
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_template_is_snapshot_and_reuse_is_draft(self):
        a = self.saved(items=[dict(food(), share=[1, 2]), food("饮品乙")], day="昨天")
        f = self.op("save_favorite", name="工作日早餐", meal_id=a["id"], meal_version=2)
        self.assertNotIn("served", f["items"][0])
        self.assertEqual(self.op("favorites", query="牛奶")["favorites"][0]["name"], "工作日早餐")
        b = self.op("reuse", favorite=f["favorite"], version=1,
                    changes=[{"index": 1, "share":[1,2]}, {"name":"饮品乙", "remove":True}])
        self.assertEqual(b["items"][0]["amount"], 62.5)
        self.assertEqual(b["state"], "draft")
        self.assertEqual(self.op("diary")["days"], {})
        self.assertEqual(self.op("favorites")["favorites"][0]["items"][0]["amount"], 125)
        self.assertEqual(self.op("show", id=a["id"])["items"][0]["served"], 250)
        c = self.op("reuse", meal_id=a["id"], meal_version=2)
        self.assertEqual(c["totals"], a["totals"])
        self.assertEqual(self.op("reuse", favorite=f["favorite"], version=1)["possible_duplicate"], c["id"])

    def test_saved_item_selection_and_draft_rejection(self):
        a = self.saved(items=[food(), food("第二项")])
        f = self.op("save_favorite", name="单品", meal_id=a["id"], meal_version=2, index=2)
        self.assertEqual([i["name"] for i in f["items"]], ["第二项"])
        b = self.op("reuse", favorite=f["favorite"], version=1)
        with self.assertRaises(ValueError):
            self.op("save_favorite", name="草稿", meal_id=b["id"], meal_version=1)
        with self.assertRaises(ValueError):
            self.op("reuse", meal_id=a["id"], meal_version=1)

    def test_families_versions_and_history(self):
        other = self.op("add_member", name="甲")["id"]
        f = self.op("save_favorite", name="同名", items=[food()], meal="早餐")
        key = f["favorite"]
        self.assertFalse(self.op("favorites", member=other)["favorites"])
        self.op("save_favorite", name="同名", items=[food("甲的食物")], member=other)
        for operation in ["remove_favorite","reuse","portion"]:
            with self.assertRaises(ValueError):
                self.op(operation, member=other, favorite=key, version=1)
        with self.assertRaises(ValueError):
            self.op("save_favorite", name="同名", items=[food()])
        draft = self.op("reuse", favorite=key, version=1)
        self.op("confirm", id=draft["id"], version=1)
        self.op("save_favorite", name="新早餐", items=[food("新食物")], favorite=key, version=1)
        with self.assertRaises(ValueError):
            self.op("remove_favorite", favorite=key, version=1)
        self.op("remove_favorite", favorite=key, version=2)
        self.assertFalse(self.op("favorites")["favorites"])
        self.assertEqual(self.op("diary")["totals"]["kcal"], 125)
        self.assertEqual(len(self.op("favorites", member=other)["favorites"]), 1)

    def test_reverse_portion_preserves_sources_and_does_not_log(self):
        k = self.op("save_favorite", name="饮品", items=[food()])["favorite"]
        out = self.op("portion", favorite=k, version=1, target={"kcal": 100})
        self.assertEqual(out["items"][0]["amount"], 200)
        self.assertEqual(out["totals"]["protein_g"], 6)
        self.assertEqual(out["items"][0]["source"], "包装标示")
        p = self.op("portion", favorite=k, version=1, target={"protein_g": 3})
        self.assertEqual(p["totals"]["kcal"], 50)
        for target in ({"fat_g": 3}, {"kcal": 0}, {"kcal": 100, "protein_g": 5}):
            with self.assertRaises(ValueError):
                self.op("portion", favorite=k, version=1, target=target)
        self.assertEqual(self.op("pending"), [])
        self.assertEqual(self.op("diary")["days"], {})

    def test_goal_preview_is_not_a_profile_update(self):
        self.assertIsNone(self.op("goal_gap")["gap"])
        self.op("profile", weight_kg=70, target_weight_kg=65)
        self.assertEqual(self.op("goal_gap", target_kg=71)["gap"]["difference_kg"], -1)
        self.assertEqual(self.op("goal_gap")["gap"]["difference_kg"], 5)
        self.assertIsNone(hr.snapshot(self.db, end="昨天")["views"]["week"][0]["review"]["gap"])

    def test_weekly_coverage_and_real_food_days(self):
        self.op("profile", target_weight_kg=65)
        for i in (0, 1, 3, 25, 28):
            self.op("body", day=(self.today-timedelta(days=i)).isoformat(), weight_kg=70 if i < 7 else 71)
        name = "<unsafe>"
        self.saved(items=[food(name), food(name)])
        self.saved(day="昨天", items=[food(name)])
        self.op("meal", day="前天", meal="加餐", items=[food(name)])
        def review():
            return hr.snapshot(self.db, period="month")["views"]["month"][0]["review"]
        self.assertIsNone(review()["change_kg"])
        self.op("body", day=(self.today-timedelta(days=29)).isoformat(), weight_kg=71)
        self.assertEqual(review()["change_kg"], -1)
        self.assertEqual(review()["gap"]["difference_kg"], 5)
        self.assertEqual(review()["frequent"], [{"name":name,"days":2,"saved":False}])
        self.assertNotIn(name, hr.render(hr.snapshot(self.db)))
        self.op("save_favorite", name="常喝", items=[food(name)])
        self.assertTrue(review()["frequent"][0]["saved"])
        other = self.op("add_member", name="甲")["id"]
        self.assertFalse(hr.snapshot(self.db,who=other)["views"]["week"][0]["review"]["frequent"])


if __name__ == "__main__":
    unittest.main()
