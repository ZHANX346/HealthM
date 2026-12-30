"""Exercise the V0.3 tools and portable distribution using only synthetic data."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

import healthm
import pack_skill


def plate():
    return [
        {"name": "米饭", "amount": 180, "unit": "g", "basis": 100,
         "kcal": 120, "note": "模拟熟重"},
        {"name": "饮料", "amount": 250, "unit": "ml", "basis": 100,
         "kj": 209.2, "protein_g": 3, "source": "包装标示"},
    ]


class MealTrackerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.db = healthm.connect(self.root / "isolated.db")
        self.addCleanup(self.db.close)

    def run_op(self, op, **values):
        return healthm.execute(self.db, {"op": op, **values})

    def draft(self, **kwargs):
        return self.run_op("meal", meal="午餐", input="照片", items=plate(), **kwargs)

    def test_label_preview_does_not_need_db(self):
        item = dict(plate()[1], share=[1, 2])
        output = healthm.execute(None, {"op": "preview", "items": [item]})
        self.assertEqual(output["state"], "preview")
        self.assertEqual(output["items"][0]["amount"], 125)
        self.assertEqual(output["totals"]["kcal"], 62.5)
        self.assertEqual(output["totals"]["protein_g"], 3.8)
        self.assertIsNone(output["totals"]["fat_g"])
        self.assertEqual(self.run_op("pending"), [])

    def test_no_double_energy_and_invalid_shares(self):
        for bad in ({"kcal": 12}, {"share": [1, 0]}, {"share": [3, 2]},
                    {"share": [True, 2]}, {"share": [0, 1]}, {"kj": -1}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.run_op("meal", meal="午餐", items=[dict(plate()[1], **bad)])
        self.assertEqual(self.run_op("pending"), [])

    def test_half_then_two_thirds_of_original(self):
        a = self.draft()
        b = self.run_op("edit", id=a["id"], version=1, changes=[
            {"name": "米饭", "share": [1, 2]}, {"name": "饮料", "remove": True}])
        self.assertEqual(b["totals"]["kcal"], 108)
        self.assertEqual(b["version"], 2)
        self.assertEqual(b["items"][0]["served"], 180)
        self.assertFalse(self.run_op("diary")["days"])
        c = self.run_op("edit", id=a["id"], version=2,
                        changes=[{"name": "米饭", "share": [2, 3]}])
        self.assertEqual(c["items"][0]["amount"], 120)
        self.assertEqual(c["totals"]["kcal"], 144)
        self.run_op("confirm", id=a["id"], version=3)
        self.assertEqual(self.run_op("diary")["totals"]["kcal"], 144)

    def test_first_photo_already_split(self):
        rice = dict(plate()[0], share=[1, 2])
        del rice["basis"]
        a = self.run_op("meal", meal="晚餐", items=[rice])
        self.assertEqual(a["totals"]["kcal"], 60)
        self.assertEqual(a["items"][0]["basis"], 180)
        b = self.run_op("edit", id=a["id"], version=1,
                        changes=[{"index": 1, "share": [1, 1]}])
        self.assertEqual(b["totals"]["kcal"], 120)
        self.assertEqual(b["items"][0]["note"], "模拟熟重")

    def test_edit_saved_with_index_delete_replace_and_add(self):
        a = self.draft()
        self.run_op("confirm", id=a["id"], version=1)
        self.run_op("edit", id=a["id"], version=2, changes=[
            {"index": 1, "remove": True}, {"index": 2, "replace": dict(plate()[1], amount=100)},
            {"add": {"name": "模拟小食", "unit": "个", "amount": 1, "kcal": 25}}])
        day = self.run_op("diary")
        self.assertEqual(day["totals"]["kcal"], 75)
        self.assertEqual(self.run_op("status")["meals"], {"saved": 1})

    def test_ambiguous_or_invalid_change_is_atomic(self):
        a = self.draft()
        for change in ({"name": "未知", "remove": True}, {"add": None},
                       {"name": "米饭", "amount": 40}, {"index": 2, "name": "米饭", "amount": 40},
                       {"index": 2, "remove": False}, {"name": "饮料", "amount": 0}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.run_op("edit", id=a["id"], version=1,
                            changes=[{"name": "米饭", "amount": 80}, change])
            self.assertEqual(self.run_op("show", id=a["id"]), a)
        b = self.run_op("meal", meal="晚餐", items=[plate()[0], plate()[0]])
        with self.assertRaises(ValueError):
            self.run_op("edit", id=b["id"], version=1, changes=[{"name": "米饭", "amount": 80}])

    def test_member_scope_and_stale_edit(self):
        who = self.run_op("add_member", name="模拟家人")["id"]
        a = self.draft(member=who)
        changes = [{"name": "米饭", "amount": 50}]
        with self.assertRaises(ValueError):
            self.run_op("edit", id=a["id"], version=1, changes=changes)
        self.run_op("edit", member=who, id=a["id"], version=1, changes=changes)
        with self.assertRaises(ValueError):
            self.run_op("edit", member=who, id=a["id"], version=1, changes=changes)
        self.assertEqual(self.run_op("pending"), [])

    def test_portable_install_in_two_workspaces(self):
        package = self.root / "meal-tracker.zip"
        pack_skill.build(package)
        with ZipFile(package) as bundle:
            self.assertEqual(set(bundle.namelist()), {
                "meal-tracker/SKILL.md", "meal-tracker/agents/openai.yaml",
                "meal-tracker/references/commands.md", "meal-tracker/scripts/healthm.py"})
            self.assertIsNone(bundle.testzip())
            bundle.extractall(self.root)
        script = self.root / "meal-tracker/scripts/healthm.py"
        one, two = self.root / "项目 1", self.root / "项目 2"
        one.mkdir()
        two.mkdir()

        def cli(cwd, **request):
            p = subprocess.run([sys.executable, str(script), "--workspace"], cwd=cwd,
                               input=json.dumps(request), text=True, capture_output=True, check=True)
            return json.loads(p.stdout)

        self.assertEqual(cli(one, op="preview", items=plate())["totals"]["kcal"], 341)
        self.assertFalse(list(one.iterdir()))
        a = cli(one, op="meal", meal="午餐", input="照片", items=plate())
        b = cli(one, op="edit", id=a["id"], version=a["version"],
                changes=[{"name": "饮料", "share": [1, 2]}])
        cli(one, op="confirm", id=b["id"], version=b["version"])
        self.assertEqual(cli(one, op="diary")["totals"]["kcal"], 278.5)
        self.assertEqual(cli(two, op="diary")["days"], {})
        self.assertTrue((one / "healthm-data/health.db").is_file())
        self.assertFalse((script.parent / "data").exists())


if __name__ == "__main__":
    unittest.main()
