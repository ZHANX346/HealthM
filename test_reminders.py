import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import reminders


class ReminderTest(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).with_name("reminders.example.json")
        self.settings = json.loads(path.read_text(encoding="utf-8"))

    def test_daily_plan(self):
        weight, medication = reminders.plan(self.settings)
        self.assertNotEqual(weight["title"], medication["title"])
        self.assertIn("BYHOUR=8;BYMINUTE=30", weight["schedule"])
        self.assertIn("BYHOUR=21;BYMINUTE=0", medication["schedule"])
        for task in (weight, medication):
            self.assertTrue(task["is_enabled"])
            self.assertIn("FREQ=DAILY", task["schedule"])
            self.assertEqual(task["default_timezone"], "Asia/Shanghai")
            self.assertNotIn("DTSTART", task["schedule"])

    def test_independent_pause(self):
        before = reminders.plan(self.settings)
        self.settings["weight"].update(time="00:05", enabled=False, timezone="UTC")
        weight, medication = reminders.plan(self.settings)
        self.assertEqual(medication, before[1])
        self.assertFalse(weight["is_enabled"])
        self.assertIn("BYHOUR=0;BYMINUTE=5", weight["schedule"])
        self.assertEqual(weight["default_timezone"], "UTC")

    def test_invalid_settings(self):
        for field, value in (("time", "24:00"), ("time", "10:60"), ("time", None),
                             ("timezone", "Invalid/Zone"), ("timezone", []),
                             ("enabled", 1), ("task_id", "unexpected")):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                reminders.plan({**self.settings, "weight": {**self.settings["weight"], field: value}})
        with self.assertRaises(ValueError):
            reminders.plan({"weight": self.settings["weight"]})

    def test_preview_from_history_without_writing_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable, reminders.__file__, "-"],
                                    input=json.dumps(self.settings), text=True, cwd=tmp,
                                    check=True, capture_output=True)
            self.assertEqual(json.loads(result.stdout), reminders.plan(self.settings))
            self.assertEqual(list(Path(tmp).iterdir()), [])
