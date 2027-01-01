"""HealthM local household diary for the Codex project."""
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
import json
import math
import os
from pathlib import Path
import sqlite3
import sys
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

VERSION = "0.7.0"
DB = Path(__file__).resolve().parent / "data" / "health.db"
NUTRIENTS = ("kcal", "protein_g", "fat_g", "carbs_g")
MEALS = ("早餐", "午餐", "晚餐", "加餐", "其他")
SCHEMA_VERSION = 3
LIBRARY = """
CREATE TABLE favorites (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    member_id INTEGER NOT NULL REFERENCES profile(id),
    name TEXT NOT NULL COLLATE NOCASE,
    meal TEXT, items TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1,
    UNIQUE(member_id, name)
)
"""
SCHEMA = """
CREATE TABLE profile (
    id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL COLLATE NOCASE,
    height_cm REAL, goal TEXT, target_weight_kg REAL, target_fat_pct REAL,
    target_kcal REAL, target_protein_g REAL, timezone TEXT,
    age_years INTEGER, age_as_of TEXT, sex TEXT, target_basis TEXT
);
CREATE TABLE body (
    member_id INTEGER NOT NULL REFERENCES profile(id),
    day TEXT NOT NULL, weight_kg REAL, fat_pct REAL,
    estimated_fat_pct REAL, estimate_method TEXT,
    PRIMARY KEY(member_id, day),
    CHECK(weight_kg IS NOT NULL OR fat_pct IS NOT NULL),
    CHECK(estimated_fat_pct IS NULL OR (fat_pct IS NULL AND weight_kg IS NOT NULL))
);
CREATE TABLE meals (
    id INTEGER PRIMARY KEY AUTOINCREMENT, member_id INTEGER NOT NULL REFERENCES profile(id),
    day TEXT NOT NULL, meal TEXT NOT NULL, input TEXT NOT NULL, items TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('draft','saved')),
    version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX meals_by_member_day ON meals(member_id,state,day);
"""


def migrate(db):
    # Lock before reading user_version so parallel first launches cannot both migrate.
    with db:
        db.execute("BEGIN IMMEDIATE")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == SCHEMA_VERSION:
            return
        if version == 2:
            db.execute(LIBRARY)
            db.execute("PRAGMA user_version=3")
            return
        if version not in (0, 1):
            raise ValueError("数据库版本不兼容，未执行操作")
        if version == 1:
            for table in ("profile", "body", "meals"):
                db.execute(f"ALTER TABLE {table} RENAME TO old_{table}")
        for statement in SCHEMA.split(";"):
            if statement.strip():
                db.execute(statement)
        if version == 0:
            db.execute("INSERT INTO profile(id,name) VALUES(1,'本人')")
        else:
            db.execute("""INSERT INTO profile(id,name,height_cm,goal,target_weight_kg,target_fat_pct,
                          target_kcal,target_protein_g,timezone)
                          SELECT id,'本人',height_cm,goal,target_weight_kg,target_fat_pct,
                          target_kcal,target_protein_g,timezone FROM old_profile""")
            db.execute("""INSERT INTO body(member_id,day,weight_kg,fat_pct)
                          SELECT 1,day,weight_kg,fat_pct FROM old_body""")
            db.execute("""INSERT INTO meals(id,member_id,day,meal,input,items,state,version)
                          SELECT id,1,day,meal,input,items,state,version FROM old_meals""")
            # A discarded draft's number must never refer to a new meal.
            db.execute("""UPDATE sqlite_sequence SET seq=MAX(seq,COALESCE(
                       (SELECT seq FROM sqlite_sequence WHERE name='old_meals'),0))
                       WHERE name='meals'""")
            for table in ("old_meals", "old_body", "old_profile"):
                db.execute(f"DROP TABLE {table}")
        db.execute(LIBRARY)
        db.execute("PRAGMA user_version=3")


def connect(path=DB):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Create privately even before SQLite writes the schema.
    os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
            migrate(db)
    except Exception:
        db.close()
        raise
    return db


def require(ok, message):
    if not ok:
        raise ValueError(message)


def fields(obj, allowed):
    require(isinstance(obj, dict), "请输入 JSON 对象")
    extra = obj.keys() - set(allowed)
    require(not extra, "未知字段 " + ", ".join(sorted(extra)))


def string(value, key, limit=120):
    require(isinstance(value, str) and 0 < len(value.strip()) <= limit,
            f"{key} 需要 1 至 {limit} 个字符")
    return value.strip()


def number(value, key, maximum=100000, zero=False):
    require(type(value) in (float, int) and 0 <= value <= maximum
            and (zero or value >= 0.0001) and math.isfinite(value),
            f"{key} 数值或单位有误")
    return value


def clock(db, member):
    zone = db.execute("SELECT timezone FROM profile WHERE id=?", (member,)).fetchone()[0]
    now = datetime.now(ZoneInfo(zone)) if zone else datetime.now().astimezone()
    return now.date(), zone or f"Mac ({now:%Z %z})"


def day_of(value, today):
    offsets = {"today": 0, "yesterday": 1, "今天": 0, "昨天": 1, "前天": 2}
    require(isinstance(value, str), "日期需要 YYYY-MM-DD")
    if value in offsets:
        return (today - timedelta(days=offsets[value])).isoformat()
    try:
        day = date.fromisoformat(value)
    except ValueError:
        raise ValueError("无效日期，请使用 YYYY-MM-DD") from None
    require(day.isoformat() == value and day <= today, "请用 YYYY-MM-DD，日期不能晚于今天")
    return value


def profile(db, member):
    info = dict(db.execute("SELECT * FROM profile WHERE id=?", (member,)).fetchone())
    del info["id"]
    del info["name"]
    for key in ("weight_kg", "fat_pct"):
        row = db.execute(f"SELECT day, {key} FROM body WHERE member_id=? AND {key} IS NOT NULL ORDER BY day DESC LIMIT 1", (member,)).fetchone()
        info["latest_" + key] = dict(row) if row else None
    latest = db.execute("""SELECT day,estimated_fat_pct,estimate_method FROM body
                         WHERE member_id=? AND (estimated_fat_pct IS NOT NULL OR fat_pct IS NOT NULL)
                         ORDER BY day DESC LIMIT 1""", (member,)).fetchone()
    info["latest_fat_estimate"] = dict(latest) if latest and latest["estimated_fat_pct"] is not None else None
    return info


def record_body(db, member, req, today):
    day = day_of(req.get("day", "today"), today)
    previous = db.execute("SELECT * FROM body WHERE member_id=? AND day=?", (member, day)).fetchone()
    data = dict(previous) if previous else {
        "member_id": member, "day": day, "weight_kg": None, "fat_pct": None,
        "estimated_fat_pct": None, "estimate_method": None}
    metrics = {"weight_kg": 1500, "fat_pct": 100}
    require(metrics.keys() & req.keys(), "请提供体重或体脂率")
    for key, high in metrics.items():
        if key in req:
            value = number(req[key], key, high)
            require(data[key] in (None, value) or req.get("replace") is True,
                    f"{day} 已有 {key}={data[key]}，请确认是否改为 {value}")
            if value != data[key]:
                data["estimated_fat_pct"] = data["estimate_method"] = None
            data[key] = value
    db.execute("""INSERT INTO body VALUES (:member_id,:day,:weight_kg,:fat_pct,:estimated_fat_pct,:estimate_method)
                  ON CONFLICT(member_id,day) DO UPDATE SET weight_kg=excluded.weight_kg,
                  fat_pct=excluded.fat_pct,estimated_fat_pct=excluded.estimated_fat_pct,
                  estimate_method=excluded.estimate_method""", data)
    return data


def update_profile(db, member, req):
    limits = {"height_cm": 300, "target_weight_kg": 1500, "target_fat_pct": 100,
              "target_kcal": 100000, "target_protein_g": 10000}
    keys = set(limits) | {"timezone", "goal", "age_years", "sex"}
    fields(req, keys | {"day", "replace", "weight_kg", "fat_pct"})
    for key in req.keys() & keys:
        value = req[key]
        if value is not None:
            if key in limits:
                value = number(value, key, limits[key])
            elif key == "age_years":
                require(type(value) is int and 0 <= value <= 130, "年龄请输入周岁")
            elif key == "sex":
                require(value in ("男", "女"), "sex 请用男、女或留空")
            elif key == "timezone":
                value = string(value, key, 64)
                try:
                    ZoneInfo(value)
                except (ZoneInfoNotFoundError, ValueError):
                    raise ValueError("时区无效，请使用 Asia/Shanghai 等时区名") from None
            else:
                value = string(value, key)
        db.execute(f"UPDATE profile SET {key}=? WHERE id=?", (value, member))
    if req.keys() & {"target_weight_kg", "target_fat_pct"}:
        db.execute("UPDATE profile SET target_basis=NULL WHERE id=?", (member,))
    today, zone = clock(db, member)
    if "age_years" in req:
        db.execute("UPDATE profile SET age_as_of=? WHERE id=?",
                   (today.isoformat() if req["age_years"] is not None else None, member))
    result = {"today": today.isoformat(), "zone": zone}
    if req.keys() & {"weight_kg", "fat_pct", "day", "replace"}:
        result["body"] = record_body(db, member, req, today)
    result["profile"] = profile(db, member)
    return result


def set_share(item, share):
    """A correction refers to the original plate, never to the last fraction."""
    require(isinstance(share, list) and len(share) == 2
            and all(type(n) is int for n in share)
            and 0 < share[0] <= share[1] <= 100000, "份额请用 [分子,分母]，如 [1,2]")
    served = item.setdefault("served", item["amount"])
    item["amount"] = number(round(served * share[0] / share[1], 8), "实吃量")


def set_amount(item, amount):
    amount = number(amount, "amount")
    item["served"] = max(item.get("served", item["amount"]), amount)
    item["amount"] = amount


def normalize(items):
    require(isinstance(items, list) and 1 <= len(items) <= 100, "每餐需要 1 至 100 个食物条目")
    normalized = []
    for item in items:
        fields(item, (*NUTRIENTS, "kj", "name", "amount", "unit", "basis",
                      "source", "note", "share", "served"))
        amount = number(item.get("amount"), "amount")
        result = {"name": string(item.get("name"), "name"), "amount": amount,
                  "unit": string(item.get("unit"), "unit", 12),
                  "basis": number(item.get("basis", amount), "basis")}
        if "served" in item:
            result["served"] = number(item["served"], "served")
            require(result["served"] >= amount, "原始份量不能小于实吃量")
        if "share" in item:
            require("served" not in item, "份额按原始 amount 计算，不应同时传 served")
            set_share(result, item["share"])
        require(item.get("kj") is None or item.get("kcal") is None, "能量只需提供 kj 或 kcal 之一")
        for key in (*NUTRIENTS, "kj"):
            value = item.get(key)
            if value is not None:
                result[key] = number(value, key, zero=True)
        known = any(key in result for key in (*NUTRIENTS, "kj"))
        source = item.get("source", "估算" if known else "未知")
        require(source in ("估算", "包装标示", "用户提供", "食物库", "未知"), "来源不支持")
        require((source != "未知") == known, "营养数据和来源不一致")
        result["source"] = source
        if "note" in item:
            result["note"] = string(item["note"], "note", 200)
        normalized.append(result)
    return normalized


def nutrient_value(item, key):
    if key == "kcal" and "kj" in item:
        base = Decimal(str(item["kj"])) / Decimal("4.184")
    elif key in item:
        base = Decimal(str(item[key]))
    else:
        return None
    return base * Decimal(str(item["amount"])) / Decimal(str(item["basis"]))


def totals(items):
    """Calculate from the original basis. Round only at output; never impute zero."""
    result = {}
    for key in NUTRIENTS:
        values = [v for item in items if (v := nutrient_value(item, key)) is not None]
        result[key] = float(sum(values).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)) if values else None
        if len(values) < len(items):
            result.setdefault("missing_items", {})[key] = len(items) - len(values)
    result["estimated_items"] = sum(i["source"] == "估算" for i in items)
    return result


def nutrition(items):
    return {"items": items, "per_item": [totals([item]) for item in items], "totals": totals(items)}


def read_meal(row):
    meal = dict(row)
    meal.update(nutrition(json.loads(row["items"])))
    return meal


def adjust_items(items, changes):
    """Resolve every selector against the original list; commit the edit once."""
    require(isinstance(changes, list) and 1 <= len(changes) <= 200, "请提供要改的条目")
    updated = [dict(item) for item in items]
    touched = set()
    for change in changes:
        fields(change, ("name", "index", "amount", "share", "remove", "add", "replace"))
        if "add" in change:
            require(len(change) == 1 and isinstance(change["add"], dict), "add 需要完整的新食物条目")
            updated.append(change["add"])
            continue
        if "index" in change:
            index = change["index"]
            require(type(index) is int and 1 <= index <= len(items), "食物序号超出原餐范围")
            pos = index - 1
            require("name" not in change or items[pos]["name"] == change["name"], "食物序号与名称不一致")
        else:
            matches = [i for i, item in enumerate(items) if item["name"] == change.get("name")]
            require(len(matches) == 1, "没有唯一匹配的食物，请核对原餐并指定 index")
            pos = matches[0]
        require(pos not in touched, "同一食物请一次给出最终改动")
        touched.add(pos)
        require(len(change.keys() & {"amount", "share", "remove", "replace"}) == 1,
                "每项只选一种更改方式")
        if "amount" in change:
            set_amount(updated[pos], change["amount"])
        elif "share" in change:
            set_share(updated[pos], change["share"])
        elif "replace" in change:
            require(isinstance(change["replace"], dict), "replace 需要完整的新食物条目")
            updated[pos] = change["replace"]
        else:
            require(change["remove"] is True, "remove 必须是 true")
            updated[pos] = None
    return normalize([item for item in updated if item is not None])


def get_meal(db, member, key):
    require(type(key) is int and 0 < key < 2**63, "请指定餐食 id")
    row = db.execute("SELECT * FROM meals WHERE id=? AND member_id=?", (key, member)).fetchone()
    require(row, "没有找到该餐食")
    return read_meal(row)


def recipe_from_meal(db, member, req):
    source = get_meal(db, member, req["meal_id"])
    require(source["state"] == "saved", "仅可复用已确认的餐食")
    require(type(req.get("meal_version")) is int and req["meal_version"] == source["version"],
            "原餐版本不匹配，请重新核对")
    items = source["items"]
    if "index" in req:
        i = req["index"]
        require(type(i) is int and 1 <= i <= len(items), "请核对原餐中的食物序号")
        items = [items[i-1]]
    return source["meal"], items


def recipe_serving(items):
    # A saved half-plate becomes one normal serving when used on a new day.
    return [{k: v for k, v in item.items() if k != "served"} for item in items]


def portion_for(items, target):
    fields(target, NUTRIENTS)
    require(len(target) == 1, "一次按一项营养值倒推")
    key, amount = next(iter(target.items()))
    amount = number(amount, key)
    values = [nutrient_value(i, key) for i in items]
    require(None not in values and sum(values) > 0, "该项营养数据缺失或为零，无法按比例倒推")
    factor = Decimal(str(amount)) / sum(values)
    scaled = recipe_serving(items)
    for i in scaled:
        i["amount"] = number(round(float(Decimal(str(i["amount"])) * factor), 8), "换算后份量")
    return {"state": "preview", "target": target, "servings": round(float(factor), 6),
            **nutrition(scaled)}


def library(db, member, op, req, today):
    if op == "favorites":
        fields(req, ("query",))
        q = string(req["query"], "query").casefold() if "query" in req else ""
        results = []
        for row in db.execute("SELECT * FROM favorites WHERE member_id=? ORDER BY id DESC", (member,)):
            items = json.loads(row["items"])
            if any(q in name.casefold() for name in [row["name"], *(i["name"] for i in items)]):
                results.append({**dict(row), "items": items, "totals": totals(items)})
        return {"favorites": results}

    if op == "reuse":
        fields(req, ("favorite", "version", "meal_id", "meal_version", "index",
                     "changes", "day", "meal", "repeat"))
        require(("favorite" in req) != ("meal_id" in req), "请选择一份收藏或一条已确认餐食")
        if "meal_id" in req:
            require("version" not in req, "原餐请传 meal_version")
            slot, items = recipe_from_meal(db, member, req)
            items = recipe_serving(items)
        else:
            require(not req.keys() & {"meal_version", "index"}, "收藏不使用原餐参数")
            entry = get_favorite(db, member, req)
            slot, items = entry["meal"], json.loads(entry["items"])
        if "changes" in req:
            items = adjust_items(items, req["changes"])
        return change_meal(db, member, "meal", {
            "items": items, "meal": req.get("meal", slot),
            "day": req.get("day", "今天"), "repeat": req.get("repeat", False)}, today)

    if op == "portion":
        fields(req, ("favorite", "version", "target"))
        entry = get_favorite(db, member, req)
        return portion_for(json.loads(entry["items"]), req.get("target"))

    if op == "remove_favorite":
        fields(req, ("favorite", "version"))
        entry = get_favorite(db, member, req)
        db.execute("DELETE FROM favorites WHERE member_id=? AND id=?", (member, entry["id"]))
        return {"removed": entry["name"]}

    fields(req, ("name", "items", "meal", "meal_id", "meal_version", "index", "favorite", "version"))
    require(("items" in req) != ("meal_id" in req), "请选择 items 或 meal_id 作为唯一来源")
    if "meal_id" in req:
        slot, items = recipe_from_meal(db, member, req)
    else:
        require(not req.keys() & {"index", "meal_version"}, "仅原餐可指定序号和版本")
        slot, items = None, normalize(req["items"])
    slot = req.get("meal", slot)
    require(slot is None or slot in MEALS, "餐次无效")
    items = recipe_serving(items)
    encoded = json.dumps(items, ensure_ascii=False)
    name = string(req.get("name"), "name", 60)
    previous = get_favorite(db, member, req) if "favorite" in req else None
    same = db.execute("SELECT id FROM favorites WHERE member_id=? AND name=?", (member, name)).fetchone()
    require(not same or previous and same["id"] == previous["id"], "已存在同名收藏，请核对后更新或另起名称")
    if previous:
        key = previous["id"]
        db.execute("UPDATE favorites SET name=?,items=?,meal=?,version=version+1 WHERE member_id=? AND id=?",
                   (name, encoded, slot, member, key))
    else:
        require("version" not in req, "新增收藏无需传版本")
        key = db.execute("INSERT INTO favorites(member_id,name,items,meal) VALUES (?,?,?,?)",
                         (member, name, encoded, slot)).lastrowid
    return {"favorite": key, "name": name, "meal": slot,
            "version": previous["version"]+1 if previous else 1, **nutrition(items)}


def get_favorite(db, member, req):
    key = req.get("favorite")
    require(type(key) is int and 0 < key < 2**63, "请指定收藏编号")
    row = db.execute("SELECT * FROM favorites WHERE member_id=? AND id=?", (member, key)).fetchone()
    require(row, "该成员没有此收藏")
    require(type(req.get("version")) is int and req["version"] == row["version"],
            "请重新核对收藏及其版本")
    return row


def change_meal(db, member, op, req, today):
    if op == "meal":
        fields(req, ("day", "meal", "input", "items", "repeat"))
        day = day_of(req.get("day", "today"), today)
        slot = req.get("meal")
        origin = req.get("input", "文字")
        require(slot in MEALS, "餐次请用早餐、午餐、晚餐、加餐或其他")
        require(origin in ("文字", "照片"), "input 请用文字或照片")
        items = normalize(req.get("items"))
        # Match by food and quantity even if a second estimate differs.
        def portions(entries):
            return sorted((i["name"], i["amount"], i["unit"]) for i in entries)
        if req.get("repeat") is not True:
            for row in db.execute("SELECT * FROM meals WHERE member_id=? AND day=? AND meal=?", (member, day, slot)):
                if portions(json.loads(row["items"])) == portions(items):
                    return {"possible_duplicate": row["id"], "existing": read_meal(row)}
        cursor = db.execute("INSERT INTO meals(member_id,day,meal,input,items,state) VALUES(?,?,?,?,?,'draft')",
                            (member, day, slot, origin, json.dumps(items, ensure_ascii=False)))
        return get_meal(db, member, cursor.lastrowid)

    edits = {"day", "meal", "items", "index", "amount", "changes"}
    fields(req, {"id", "version"} | (edits if op == "edit" else set()))
    current = get_meal(db, member, req.get("id"))
    key = current["id"]
    if op == "show":
        return current
    require(type(req.get("version")) is int and current["version"] == req["version"],
            "版本已变化或缺少 version，请先用 show 重新核对")
    if op == "confirm":
        if current["state"] == "draft":
            db.execute("UPDATE meals SET state='saved',version=version+1 WHERE id=? AND member_id=?", (key, member))
    elif op == "discard":
        require(current["state"] == "draft", "只能取消未确认的草稿")
        db.execute("DELETE FROM meals WHERE id=? AND member_id=?", (key, member))
        return {"discarded": key}
    elif op == "edit":
        require(req.keys() & edits, "请指定修改内容")
        day = day_of(req.get("day", current["day"]), today)
        slot = req.get("meal", current["meal"])
        require(slot in MEALS, "餐次无效")
        items = current["items"]
        if "changes" in req:
            require(not req.keys() & {"items", "index", "amount"}, "changes 请勿与整餐替换或单项修改混用")
            items = adjust_items(items, req["changes"])
        elif "index" in req or "amount" in req:
            index = req.get("index")
            require("items" not in req and type(index) is int and 1 <= index <= len(items),
                    "修改份量时仅提供从 1 开始的 index 和新 amount")
            set_amount(items[index - 1], req.get("amount"))
        else:
            items = normalize(req.get("items", items))
        db.execute("UPDATE meals SET day=?,meal=?,items=?,version=version+1 WHERE id=? AND member_id=?",
                   (day, slot, json.dumps(items, ensure_ascii=False), key, member))
    return get_meal(db, member, key)


def diary(db, member, req, today):
    fields(req, ("day", "start", "end"))
    require("day" not in req or "start" not in req and "end" not in req, "单日和区间不能混用")
    start = day_of(req.get("start", req.get("day", "today")), today)
    end = day_of(req.get("end", "today" if "start" in req else start), today)
    require(start <= end, "开始日期不能晚于结束日期")
    days = {}
    for row in db.execute("SELECT * FROM body WHERE member_id=? AND day BETWEEN ? AND ? ORDER BY day", (member, start, end)):
        days[row["day"]] = {"body": dict(row), "meals": []}
    all_items = []
    for row in db.execute("""SELECT * FROM meals WHERE member_id=? AND state='saved' AND day BETWEEN ? AND ?
                             ORDER BY day,id""", (member, start, end)):
        meal = read_meal(row)
        days.setdefault(meal["day"], {"meals": []})["meals"].append(meal)
        all_items.extend(meal["items"])
    for entry in days.values():
        entry["totals"] = totals([i for meal in entry["meals"] for i in meal["items"]])
    return {"start": start, "end": end, "days": dict(sorted(days.items())),
            "days_with_meals": sum(bool(v["meals"]) for v in days.values()), "totals": totals(all_items)}


# FAO/WHO/UNU, Human energy requirements, Table 5.3. These describe habitual
# activity, not exercise calories to add to a watch's total expenditure.
PAL_RANGES = {"轻": (1.40, 1.69), "中": (1.70, 1.99), "高": (2.00, 2.40)}


def energy(db, member, req, today, log=None):
    """Preview only. One diary snapshot, and no weigh-ins after the requested day."""
    fields(req, ("day", "activity", "pal", "total_kcal", "intake_complete"))
    day = day_of(req.get("day", "今天"), today)
    complete = req.get("intake_complete", False)
    require(type(complete) is bool, "intake_complete 需要布尔值")
    require(len(req.keys() & {"activity", "pal", "total_kcal"}) <= 1,
            "活动等级、活动系数和全天总消耗只能提供一项")
    if "activity" in req:
        require(isinstance(req["activity"], str) and req["activity"] in PAL_RANGES,
                "活动等级请用轻、中或高")
    if "pal" in req:
        require(number(req["pal"], "pal", 2.4) >= 1.4, "活动系数须在 1.4 至 2.4 之间")
    if log is None:
        log = diary(db, member, {"day": day}, today)
    total = log["totals"]
    pending = db.execute("""SELECT count(*) FROM meals
                          WHERE member_id=? AND day=? AND state='draft'""", (member, day)).fetchone()[0]
    missing = total.get("missing_items", {}).get("kcal", 0)
    needs = []
    out = {"state": "preview", "day": day, "logged_kcal": total["kcal"],
           "missing_kcal_items": missing, "pending_meals": pending,
           "estimated_items": total["estimated_items"], "intake_complete": complete,
           "resting_kcal": None, "expenditure_kcal": None, "deficit_kcal": None,
           "needs": needs, "note": "仅估算。缺口为全天总消耗减全天摄入，负数为盈余。"}
    if total["kcal"] is None or missing:
        needs.append("补齐已确认餐食的热量" if missing else "没有已确认餐食")
    if pending:
        needs.append("先处理当天待确认餐食")
    if not complete:
        needs.append("确认已记全天饮食，含饮料、零食")

    if "total_kcal" in req:
        spent = number(req["total_kcal"], "total_kcal")
        out.update(method="用户提供的全天总消耗（含静息）", expenditure_kcal=spent)
    else:
        p = db.execute("SELECT age_years,age_as_of,sex,height_cm FROM profile WHERE id=?",
                       (member,)).fetchone()
        weight = db.execute("""SELECT day,weight_kg FROM body WHERE member_id=? AND day<=?
                             AND weight_kg IS NOT NULL ORDER BY day DESC LIMIT 1""",
                            (member, day)).fetchone()
        out.update(profile=dict(p), weight=dict(weight) if weight else None)
        age = p["age_years"]
        if age is None or not p["age_as_of"] or abs(
                (date.fromisoformat(day) - date.fromisoformat(p["age_as_of"])).days) >= 365:
            needs.append("核对该日期的周岁年龄")
        elif not 19 <= age <= 78:
            needs.append("超出静息能耗公式研究年龄范围（19 至 78 岁）")
        elif not p["sex"] or not p["height_cm"] or not weight:
            needs.append("补齐性别、身高和查询日或之前的体重")
        else:
            # Simplified Mifflin–St Jeor (PMID 2305711). REE approximates
            # basal expenditure here, so REE × PAL is only a rough estimate.
            resting = (10 * weight["weight_kg"] + 6.25 * p["height_cm"] - 5 * age
                       + (5 if p["sex"] == "男" else -161))
            if resting <= 0:
                needs.append("核对档案数据及单位")
                return out
            out.update(resting_kcal=round(resting), method="Mifflin-St Jeor 静息能耗 × 活动系数粗估")
            if "pal" in req:
                out.update(pal=req["pal"], expenditure_kcal=round(resting * req["pal"]))
            elif "activity" in req:
                factors = PAL_RANGES[req["activity"]]
                out.update(activity=req["activity"], pal_range=list(factors),
                           expenditure_range_kcal=[round(resting * x) for x in factors])
            else:
                needs.append("提供活动量（轻、中、高）或全天总消耗，运动消耗不能单独代替总消耗")
    if not needs:
        if "expenditure_range_kcal" in out:
            out["deficit_range_kcal"] = [round(x - total["kcal"], 1) for x in out["expenditure_range_kcal"]]
        else:
            out["deficit_kcal"] = round(out["expenditure_kcal"] - total["kcal"], 1)
    return out


def bmi_reference(db, member, req, today):
    """Adult Deurenberg et al. (PMID 2043597), not a measured fat percentage."""
    fields(req, ("estimate", "targets"))
    require(all(type(v) is bool for v in req.values()), "estimate 和 targets 需要布尔值")
    info = profile(db, member)
    age, sex = info["age_years"], info["sex"]
    require(age is not None and age >= 18 and sex and info["height_cm"], "需要成人年龄、性别和身高")
    require((today - date.fromisoformat(info["age_as_of"])).days < 365, "请先更新年龄")
    height_sq = (info["height_cm"] / 100) ** 2
    last = info["latest_weight_kg"]
    require(last and last["day"] == today.isoformat(), "需要今天的体重")
    bmi = last["weight_kg"] / height_sq
    midpoint = (18.5 + 24) / 2  # 国家卫健委《体重管理指导原则（2024 年版）》
    def fat(index):
        return round(1.2 * index + .23 * age - 10.8 * (sex == "男") - 5.4, 1)
    estimate = fat(bmi)
    require(0 < estimate < 100, "该数据不适合用此公式估算")
    method = f"Deurenberg 1991，{sex}，{age}岁，身高{info['height_cm']}cm"
    result = {"day": last["day"], "bmi": round(bmi, 2), "estimated_fat_pct": estimate,
              "reference_bmi": midpoint, "reference_weight_kg": round(midpoint * height_sq, 1),
              "reference_fat_pct": fat(midpoint), "method": method}
    if req.get("estimate"):
        cursor = db.execute("""UPDATE body SET estimated_fat_pct=?,estimate_method=?
                            WHERE member_id=? AND day=? AND fat_pct IS NULL""",
                            (estimate, method, member, last["day"]))
        require(cursor.rowcount == 1, "当天已有实测体脂，保留实测")
        result["saved_estimate"] = True
    if req.get("targets"):
        db.execute("""UPDATE profile SET target_weight_kg=?,target_fat_pct=?,target_basis=?
                      WHERE id=?""", (result["reference_weight_kg"], result["reference_fat_pct"],
                      f"中国成人正常 BMI 区间中点 {midpoint}，体脂为估算；{method}", member))
        result["saved_targets"] = True
    return result


def member_row(db, who):
    if type(who) is int and 0 < who < 2**63:
        row = db.execute("SELECT id,name FROM profile WHERE id=?", (who,)).fetchone()
    else:
        name = string(who, "member", 40)
        row = db.execute("SELECT id,name FROM profile WHERE name=?", (name,)).fetchone()
    require(row, "找不到成员，请核对昵称或先建档")
    return row


def weight_gap(latest, target, basis):
    if latest is None or target is None:
        return None
    return {"day": latest["day"], "weight_kg": latest["weight_kg"], "target_kg": target,
            "difference_kg": round(latest["weight_kg"] - target, 3),
            "reference_only": bool(basis)}


def execute(db, request):
    require(isinstance(request, dict), "请求应为 JSON 对象")
    req = request.copy()
    op = req.pop("op", None)
    if op == "preview":
        fields(req, ("items",))
        return {"state": "preview", **nutrition(normalize(req.get("items")))}
    with db:
        db.execute("BEGIN IMMEDIATE")
        if op == "members":
            fields(req, ())
            return [dict(row) for row in db.execute("SELECT id,name FROM profile ORDER BY id")]
        if op == "add_member":
            fields(req, ("name",))
            name = string(req.get("name"), "name", 40)
            require(name not in ("我", "自己", "本人") and not name.isdecimal(), "请用可区分的昵称")
            require(not db.execute("SELECT 1 FROM profile WHERE name=?", (name,)).fetchone(),
                    "成员已存在，请核对昵称")
            cursor = db.execute("INSERT INTO profile(name) VALUES(?)", (name,))
            return {"id": cursor.lastrowid, "name": name}
        # No global active member: concurrent conversations cannot change each other's default.
        who = req.pop("member", 1)
        row = member_row(db, who)
        result = run_for_member(db, row["id"], op, req)
        if isinstance(result, dict):
            result["member"] = dict(row)
        return result


def run_for_member(db, member, op, req):
    today, zone = clock(db, member)
    if op == "status":
        fields(req, ())
        return {"version": VERSION, "today": today.isoformat(), "zone": zone,
                "profile_set": any(value is not None for value in profile(db, member).values()),
                "body_days": db.execute("SELECT count(*) FROM body WHERE member_id=?", (member,)).fetchone()[0],
                "meals": dict(db.execute("SELECT state,count(*) FROM meals WHERE member_id=? GROUP BY state", (member,)))}
    if op == "profile":
        return update_profile(db, member, req)
    if op == "energy":
        return energy(db, member, req, today)
    if op == "bmi_reference":
        return bmi_reference(db, member, req, today)
    if op == "goal_gap":
        fields(req, ("target_kg",))
        info = profile(db, member)
        custom = "target_kg" in req
        target = number(req["target_kg"], "target_kg", 1500) if custom else info["target_weight_kg"]
        return {"state": "preview", "custom": custom,
                "gap": weight_gap(info["latest_weight_kg"], target, not custom and info["target_basis"])}
    if op in ("favorites", "save_favorite", "remove_favorite", "reuse", "portion"):
        return library(db, member, op, req, today)
    if op == "body":
        fields(req, ("weight_kg", "fat_pct", "day", "replace"))
        return record_body(db, member, req, today)
    if op in ("meal", "show", "confirm", "discard", "edit"):
        return change_meal(db, member, op, req, today)
    if op == "pending":
        fields(req, ())
        return [dict(row) for row in db.execute(
            """SELECT id,member_id,version,day,meal,input FROM meals
               WHERE member_id=? AND state='draft' ORDER BY id DESC""", (member,))]
    if op == "diary":
        return diary(db, member, req, today)
    raise ValueError("不支持的操作，请参阅 AGENTS.md")


def main():
    try:
        portable = sys.argv[1:] == ["--workspace"]
        if len(sys.argv) == 1 or portable:
            request = json.load(sys.stdin)
        else:
            require(len(sys.argv) == 2 and sys.argv[1] in ("status", "pending", "profile", "diary", "members"),
                    "参数请通过标准输入传递 JSON")
            request = {"op": sys.argv[1]}
        if isinstance(request, dict) and request.get("op") == "preview":
            result = execute(None, request)
        else:
            path = Path.cwd() / "healthm-data" / "health.db" if portable else DB
            with closing(connect(path)) as db:
                result = execute(db, request)
        print(json.dumps(result, ensure_ascii=False))
    except (sqlite3.Error, OSError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
