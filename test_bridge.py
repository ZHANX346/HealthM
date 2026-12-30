"""Use .bridge/venv/bin/python -m unittest test_bridge for full stdio integration."""
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import healthm as hm
from healthm_probe import probe

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
except ImportError:
    ClientSession = None


class Bridge(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "data" / "health.db"
        with closing(hm.connect(self.path)) as db:
            hm.execute(db, {"op": "add_member", "name": "测试家人"})
            hm.execute(db, {"op": "body", "member": 2, "weight_kg": 64})
            hm.execute(db, {"op": "meal", "member": 2, "meal": "早餐",
                            "items": [{"name": "家人专用", "amount": 1, "unit": "份"}]})

    def test_no_creation_or_upgrade(self):
        other = self.path.with_name("absent.db")
        with self.assertRaises(sqlite3.Error):
            probe(other)
        self.assertFalse(other.exists())
        other.touch()
        with self.assertRaises(ValueError):
            probe(other)
        self.assertEqual(other.stat().st_size, 0)

    @unittest.skipIf(ClientSession is None, "请使用 HealthM 的 MCP 虚拟环境")
    async def test_stdio(self):
        code = "import sys,healthm_mcp as h;from pathlib import Path;h.server(Path(sys.argv[1])).run()"
        params = StdioServerParameters(command=sys.executable, args=["-c", code, str(self.path)],
                                       cwd=str(Path(__file__).parent.resolve()))
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            self.assertEqual(len(tools), 19)
            for name in ("healthm_profile", "healthm_energy"):
                self.assertTrue(next(t for t in tools if t.name == name).annotations.readOnlyHint)
            self.assertTrue(all(t.annotations.openWorldHint is False for t in tools))
            self.assertTrue(all(not t.inputSchema["additionalProperties"] for t in tools))

            async def call(tool_name, error=False, **args):
                result = await session.call_tool("healthm_" + tool_name, args)
                raw = result.content[0].text
                self.assertEqual(result.isError, error, raw)
                self.assertNotIn("家人专用", raw)
                return None if error else json.loads(raw)

            before = self.path.read_bytes()
            check = await call("ping")
            self.assertEqual(check["receipt"], (self.path.parents[1]/".bridge/last-check").read_text().strip())
            self.assertEqual((await call("diary"))["days"], {})
            self.assertIsNone((await call("profile"))["profile"]["latest_weight_kg"])
            self.assertIsNone((await call("energy"))["weight"])
            await call("profile", error=True, age_years=44)
            await call("energy", error=True, member=2)
            await call("energy", error=True, intake_complete="yes")
            self.assertEqual((await call("pending"))["pending"], [])
            await call("measure", error=True, member=2, weight_kg=60)
            await call("measure", error=True, weight_kg=True)
            await call("show", error=True, id=1)
            await call("confirm", error=True, id=1, version=1)
            await call("sql", error=True)
            self.assertEqual(self.path.read_bytes(), before)
            with closing(hm.connect(self.path)) as db:
                hm.execute(db, dict(op="profile", age_years=40, height_cm=180, sex="男"))
            await call("measure", weight_kg=72)
            await call("measure", error=True, weight_kg=73)
            self.assertEqual((await call("latest"))["latest_weight_kg"]["weight_kg"], 72)
            self.assertEqual((await call("latest"))["height_cm"], 180)
            self.assertEqual((await call("profile"))["profile"]["age_years"], 40)
            await call("gap", target_kg=68)
            items = [dict(name="测试牛奶", amount=200, unit="ml", basis=100, kcal=60)]
            self.assertEqual((await call("preview", items=items))["totals"]["kcal"], 120)
            draft = await call("draft", items=items, meal="早餐", source="照片")
            key = draft["id"]
            self.assertEqual((await call("draft", items=items, meal="早餐"))["possible_duplicate"], key)
            self.assertEqual((await call("diary"))["days_with_meals"], 0)
            items[0]["amount"] = 100
            edit = await call("correct", id=key, version=draft["version"], items=items)
            await call("confirm", error=True, id=key, version=draft["version"])
            saved = await call("confirm", id=key, version=edit["version"])
            self.assertEqual((await call("diary"))["totals"]["kcal"], 60)
            before = self.path.read_bytes()
            preview = (await call("diary"))["energy"]
            self.assertEqual(preview["resting_kcal"], 1650)
            self.assertNotIn("profile", preview)
            self.assertIsNone((await call("energy", activity="中"))["deficit_kcal"])
            estimate = await call("energy", pal=1.6, intake_complete=True)
            self.assertEqual(estimate["deficit_kcal"], 2580)
            self.assertEqual(before, self.path.read_bytes())
            self.assertEqual((await call("report"))["meal_count"], 1)
            await call("cancel", error=True, id=key, version=saved["version"])
            fav = await call("collect", name="测试早餐", meal_id=key, meal_version=saved["version"])
            self.assertEqual(len((await call("favorites"))["favorites"]), 1)
            ref = {"favorite": fav["favorite"], "version": fav["version"]}
            portions = await call("portion", **ref, metric="kcal", target=120)
            self.assertEqual(portions["servings"], 2)
            reused = await call("reuse", **ref, meal="加餐")
            await call("cancel", id=reused["id"], version=reused["version"])
        with closing(hm.connect(self.path)) as db:
            self.assertEqual(hm.execute(db, {"op":"diary"})["totals"]["kcal"], 60)
            self.assertEqual(hm.execute(db, {"op":"show","member":2,"id":1})["state"], "draft")
            self.assertEqual(hm.execute(db, {"op":"profile","member":2})["profile"]["latest_weight_kg"]["weight_kg"], 64)
