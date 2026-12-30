"""Build an explicitly labelled demo using an ephemeral database."""
from contextlib import closing
from datetime import date, timedelta
import math
import sqlite3

import healthm as hm
import health_report as reports


def demo():
    end = date(2025, 6, 29)
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        hm.migrate(db)
        db.execute("UPDATE profile SET name='示例成员' WHERE id=1")
        db.commit()
        for i in range(180):
            day = (end - timedelta(days=i)).isoformat()
            if i not in (12, 15, 24):
                body = {"weight_kg": round(73.2 + i*.018 + .36*math.sin(i*1.14), 2)}
                if i % 3 == 0 or i < 7:
                    body["fat_pct"] = round(20.5 + i*.007 + .3*math.cos(i), 1)
                hm.execute(db, dict(op="body", day=day, **body))
            if i in (10, 22, 23, 40):
                continue
            for j, (slot, name, energy) in enumerate([
                ("早餐","牛奶燕麦与鸡蛋",420), ("午餐","香菇鸡肉饭",680),
                ("晚餐","煎鱼、米饭与青菜",610), ("加餐","酸奶与水果",155)]):
                kcal = energy + round(78*math.sin(i*1.82+j*.34))
                item = dict(name=name, unit="份", amount=1, kcal=kcal, source="估算",
                            protein_g=round(kcal*.053,1), carbs_g=round(kcal*.12,1), fat_g=round(kcal*.034,1))
                m = hm.execute(db, dict(op="meal", meal=slot, day=day, items=[item]))
                hm.execute(db, dict(op="confirm", id=m["id"], version=m["version"]))
        return reports.snapshot(db, end=end.isoformat())


if __name__ == "__main__":
    print(reports.save(demo(), reports.ROOT / "reports", demo=True))
