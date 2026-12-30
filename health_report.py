"""HealthM 0.5: read-only snapshots. Render plain HTML with no remote dependencies."""
import argparse
from collections import defaultdict
from contextlib import closing
from datetime import date, timedelta
from html import escape
import json
import math
import os
from pathlib import Path
import sqlite3
import sys
import tempfile

import healthm as hm

ROOT = Path(__file__).resolve().parent
PERIODS = {"day": (1, "日报"), "week": (7, "周报"), "month": (30, "月报"),
           "quarter": (90, "90 天"), "year": (365, "年度")}
LABELS = {"weight_kg": "体重", "fat_pct": "实测体脂", "kcal": "热量",
          "protein_g": "蛋白质", "fat_g": "脂肪", "carbs_g": "碳水"}
SLOTS = dict(zip(hm.MEALS, ("#e2a14a", "#168472", "#547bb0", "#c98279", "#8c9694")))


def average(values):
    return round(math.fsum(values) / len(values), 2) if values else None


def fmt(value, places=1):
    if value is None:
        return "—"
    return f"{value:,.{places}f}".rstrip("0").rstrip(".") if places else f"{value:,.0f}"


def windows(period, end, start=None):
    if start is not None:
        hm.require(period == "custom" and start <= end, "请用 custom，并确保起始日期不晚于结束日期")
        return {"custom": (start, end)}
    hm.require(period in (*PERIODS, "overview"), "请选择报告周期，指定区间请提供 --start")
    keys = ("day", "week", "month", "quarter", "year") if period == "overview" else (period,)
    return {k: (end - timedelta(days=PERIODS[k][0] - 1), end) for k in keys}


def extract(db, member, start, end, today):
    diary = hm.diary(db, member, {"start": start.isoformat(), "end": end.isoformat()}, today)
    return {date.fromisoformat(day): entry for day, entry in diary["days"].items()}


def series(days):
    # Distinguish a missing nutrient from a known zero. Never mix predicted and measured fat.
    out = {k: {} for k in LABELS}
    for day, row in sorted(days.items()):
        for key, points in out.items():
            if key in hm.NUTRIENTS:
                t = row["totals"]
                value = None if key in t.get("missing_items", {}) else t[key]
            else:
                value = row.get("body", {}).get(key)
            if value is not None:
                points[day] = value
    return out


def summarize(days, previous, start, end):
    current = series(days)
    prior = series(previous)
    metrics = {}
    for key, values in current.items():
        mean = average(values.values())
        old = average(prior[key].values())
        last = max(values, default=None)
        metrics[key] = {"n": len(values), "mean": mean, "previous_n": len(prior[key]),
                        "previous_mean": old, "latest": values.get(last),
                        "latest_day": last.isoformat() if last else None,
                        "delta": round(mean - old, 2) if None not in (mean, old) else None}
    meals = [m for row in days.values() for m in row["meals"]]
    items = [i for m in meals for i in m["items"]]
    by_slot = {slot: hm.totals([i for m in meals if m["meal"] == slot for i in m["items"]])["kcal"]
               for slot in SLOTS}
    return {"start": start.isoformat(), "end": end.isoformat(), "span": (end - start).days + 1,
            "meal_days": sum(bool(r["meals"]) for r in days.values()), "meal_count": len(meals),
            "totals": hm.totals(items), "by_slot": by_slot, "metrics": metrics}


def review(days, summary, targets, saved_names):
    """Compare two disjoint weeks, and count each food just once per calendar day."""
    points = series(days)["weight_kg"]
    end = date.fromisoformat(summary["end"])
    start = date.fromisoformat(summary["start"])
    dates = defaultdict(set)
    for day, entry in days.items():
        for meal in entry["meals"]:
            for item in meal["items"]:
                dates[item["name"]].add(day)
    frequent = [{"name": name, "days": len(seen), "saved": name in saved_names}
                for name, seen in dates.items() if len(seen) >= 2]
    frequent.sort(key=lambda r: (-r["days"], r["name"]))
    first = min(points, default=start)
    last_start = end - timedelta(days=6)
    stats = {"frequent": frequent[:5], "weeks": [], "change_kg": None, "gap": None}
    if targets and points:
        latest = max(points)
        stats["gap"] = hm.weight_gap({"day": latest.isoformat(), "weight_kg": points[latest]},
                                      targets["target_weight_kg"], targets["target_basis"])
    if points and first + timedelta(days=6) < last_start:
        for a in (first, last_start):
            b = a + timedelta(days=6)
            samples = [v for d, v in points.items() if a <= d <= b]
            stats["weeks"].append({"start": a.isoformat(), "end": b.isoformat(),
                                   "n": len(samples), "mean": average(samples)})
        early, late = stats["weeks"]
        if min(early["n"], late["n"]) >= 3:
            stats["change_kg"] = round(late["mean"] - early["mean"], 2)

    notes = []
    if stats["change_kg"] is not None:
        change = stats["change_kg"]
        movement = ("高" if change > 0 else "低") + f" {fmt(abs(change), 2)} kg" if change else "持平"
        notes.append(f"末周称重均值与起始周相比{movement}。两周分别记录了 {early['n']} 天和 {late['n']} 天。")
    elif not points:
        notes.append("这段时间没有称重记录。记录一次体重后就有了对照起点。")
    elif len(points) == 1:
        notes.append("目前只有一次称重。后续可以在相近时段记录，方便比较。")
    elif summary["span"] >= 14:
        notes.append("尚无两段可比较的称重记录。起始周和末周各记录至少 3 天后再对比。")
    else:
        notes.append(f"这段时间共称重 {len(points)} 天。打开近 30 天报告可查看跨周变化。")
    if not summary["meal_days"]:
        notes.append("可先记一顿常吃的早餐。确认后说“存为工作日早餐”，下次就能直接复用。")
    elif summary["totals"].get("missing_items"):
        missing = summary["totals"]["missing_items"]
        field = max(missing, key=missing.get)
        notes.append(f"有 {missing[field]} 项食物缺少{LABELS[field]}数据。可以补拍包装上的营养成分表。")
    elif summary["meal_days"] * 2 < summary["span"]:
        notes.append(f"这段时间有 {summary['span'] - summary['meal_days']} 天未记餐，先补记能确认的餐食再比较日均。")
    else:
        candidate = next((r for r in frequent if not r["saved"]), None)
        if candidate:
            notes.append(f"有 {candidate['days']} 天吃过「{candidate['name']}」。如果份量相近，可以存为常吃食物。")
        else:
            notes.append(f"这段时间已确认 {summary['meal_count']} 条餐食。可展开每日明细，核对份量和漏记情况。")
    stats["notes"] = notes
    return stats


def review_panel(stats):
    gap = stats["gap"]
    badge = ""
    if gap:
        diff = gap["difference_kg"]
        relative = ("高于" if diff > 0 else "低于") if diff else "达到"
        label = "BMI 参考值" if gap["reference_only"] else "个人目标"
        distance = f'，相差 {fmt(abs(diff), 2)} kg' if diff else ""
        badge = (f'<p class="gap">{gap["day"][5:]} 的体重{relative}{label} '
                 f'{fmt(gap["target_kg"],2)} kg{distance}。</p>')
    rows = []
    for week in stats["weeks"]:
        rows.append(f'<div class="weekrow"><span>{week["start"][5:]} 至 {week["end"][5:]}</span>'
                    f'<b>{fmt(week["mean"],2)} kg</b><small>{week["n"]} 天称重</small></div>')
    tips = "".join(f'<p>{escape(text)}</p>' for text in stats["notes"])
    foods = []
    for item in stats["frequent"]:
        tag = '<small>已收藏</small>' if item["saved"] else ""
        scale = item["days"] / stats["frequent"][0]["days"] * 100
        foods.append(f'<div class="freq"><span>{escape(item["name"])} {tag}</span>'
                     f'<b>{item["days"]} 天</b><i style="width:{scale:.2f}%"></i></div>')
    rank = "".join(foods) or '<div class="empty">同一食物在两天及以上出现后，会在这里列出。</div>'
    return f"""<div class="pair review">
      <section><div class="caption"><h2>本期回顾</h2><small>基于已记录数据</small></div>
      {badge}{"".join(rows)}<div class="tips">{tips}</div></section>
      <section><div class="caption"><h2>常吃食物</h2><small>按出现天数 · 最多 5 种</small></div>
      {rank}</section></div>"""


def snapshot(db, who=1, period="overview", end=None, start=None):
    owner = dict(hm.member_row(db, who))
    member = owner["id"]
    today, zone = hm.clock(db, member)
    stop = date.fromisoformat(hm.day_of(end or "today", today))
    first = date.fromisoformat(hm.day_of(start, today)) if start else None
    spans = windows(period, stop, first)
    earliest = min(a for a, b in spans.values())
    length = (stop - earliest).days + 1
    records = extract(db, member, earliest - timedelta(days=length), stop, today)
    # Current settings must not be presented as historical targets.
    targets = None
    saved_names = set()
    if stop == today:
        targets = db.execute("SELECT target_weight_kg,target_basis FROM profile WHERE id=?", (member,)).fetchone()
        if db.execute("PRAGMA user_version").fetchone()[0] >= 3:
            for row in db.execute("SELECT items FROM favorites WHERE member_id=?", (member,)):
                for item in json.loads(row["items"]):
                    saved_names.add(item["name"])
    views = {}
    for key, (a, b) in spans.items():
        prev = a - timedelta(days=(b - a).days + 1)
        days = {d: r for d, r in records.items() if a <= d <= b}
        before = {d: r for d, r in records.items() if prev <= d < a}
        summary = summarize(days, before, a, b)
        summary["review"] = review(days, summary, targets, saved_names)
        views[key] = (summary, days)
    return {"member": owner, "zone": zone, "views": views, "period": period}


def chart(points, start, span, key):
    # Long windows use non-overlapping buckets, aligned to the beginning of this report.
    if not points:
        hint = {"fat_pct": "仅显示实测体脂率，估算值单独列在明细里。",
                "weight_kg": "本期还没有称重记录。", "kcal": "暂无热量信息完整的记餐日。"}
        return f'<div class="empty">{hint[key]}</div>'
    size = max(1, math.ceil(span / 52))
    n = math.ceil(span / size)
    groups = defaultdict(list)
    for d, value in points.items():
        groups[(d-start).days // size].append(value)
    vals = {i: average(v) for i, v in groups.items()}
    bars = key == "kcal"
    low, high = min(vals.values()), max(vals.values())
    pad = max(0.3, (high-low)*0.18)
    bottom, top = (0, max(1, high*1.1)) if bars else (max(0, low-pad), high+pad)
    width = 500
    step = width / n
    def x(i):
        return 68 + (i+0.5)*step
    def y(value):
        return 178 - (value-bottom)*150/(top-bottom)
    elements = []
    for fraction in (0, .5, 1):
        value = bottom + (top-bottom)*fraction
        elements.append(f'<path d="M62 {y(value)}h514" class="gridline"/><text x="54" y="{y(value)+6}" text-anchor="end">{fmt(value, 0 if bars and top>20 else 1)}</text>')
    # Break the line wherever no data was recorded.
    for i, val in vals.items():
        day = start + timedelta(days=i*size)
        label = f'{day:%m/%d} · {fmt(val,2)}'
        if bars:
            w = min(46, step*.68)
            elements.append(f'<rect x="{x(i)-w/2}" y="{min(176,y(val))}" width="{w}" height="{max(2,178-y(val))}" rx="{min(6,w/3)}" fill="#168472"><title>{label}</title></rect>')
        else:
            if i-1 in vals:
                elements.append(f'<path d="M{x(i-1)} {y(vals[i-1])} L{x(i)} {y(val)}" fill="none" stroke="#13816e" stroke-width="3.5"/>')
            elements.append(f'<circle cx="{x(i)}" cy="{y(val)}" r="{4 if n>15 else 6}" fill="#13816e" stroke="white" stroke-width="1.5"><title>{label}</title></circle>')
        if len(vals) == 1:
            elements.append(f'<text class="value" text-anchor="middle" x="{x(i)}" y="{y(val)-11}">{fmt(val,2)}</text>')
    for i in sorted({0, n-1, *([n//2] if n>2 else [])}):
        day = start + timedelta(days=i*size)
        elements.append(f'<text x="{x(i)}" y="209" text-anchor="middle">{day:%m/%d}</text>')
    note = "空白表示缺少记录"
    if size > 1:
        note = f'每 {size} 天一组，取有记录日的均值'
    if len(points) == 1:
        note = "仅 1 天有记录，暂不判断趋势"
    return (f'<svg role="img" aria-label="{LABELS[key]}，共 {len(points)} 天有记录" viewBox="0 0 604 226">'
            + ''.join(elements) + f'</svg><small>{note}</small>')


def compare(metric, unit):
    diff = metric["delta"]
    if diff is None:
        return "暂无可比均值"
    arrow = "+" if diff > 0 else ""
    return f'较前期均值（{metric["previous_n"]} 天） {arrow}{fmt(diff,2)} {unit}'


def details(days):
    if not days:
        return '<div class="empty">这段时间还没有已确认的记录。</div>'
    rows = []
    for d, entry in sorted(days.items(), reverse=True):
        body, total = entry.get("body", {}), entry["totals"]
        weight = body.get("weight_kg")
        kcal = total["kcal"]
        missing = "kcal" in total.get("missing_items", {})
        parts = []
        if weight is not None:
            parts.append(f'{fmt(weight,2)} kg')
        for key, name in (("fat_pct","体脂实测"), ("estimated_fat_pct","体脂估算")):
            if body.get(key) is not None:
                parts.append(f'{name} {fmt(body[key])}%')
        line = " · ".join(parts) or "未称重"
        energy = ("已知 " if missing else "") + fmt(kcal) + " 千卡" if kcal is not None else ("热量未知" if entry["meals"] else "未记餐")
        foods = []
        for meal in sorted(entry["meals"], key=lambda m: hm.MEALS.index(m["meal"])):
            for item, portion in zip(meal["items"], meal["per_item"]):
                calories = fmt(portion["kcal"])+" 千卡" if portion["kcal"] is not None else "热量未知"
                foods.append(f'<div class="dish"><span>{escape(meal["meal"])}</span><span>{escape(item["name"])} · {fmt(item["amount"],2)} {escape(item["unit"])}</span><span>{calories}<small>{escape(item["source"])}</small></span></div>')
        if foods:
            macro = "　".join(f'{LABELS[k]} {fmt(total[k])} g' for k in hm.NUTRIENTS[1:] if total[k] is not None)
            if macro:
                foods.append(f'<p class="note">已知部分　{macro}</p>')
        day_title = f'<span>{d:%m/%d} <small>周{"一二三四五六日"[d.weekday()]}</small></span>'
        content = f'{day_title}<span>{line}</span><b>{energy}</b>'
        if foods:
            opened = " open" if len(days)==1 else ""
            rows.append(f'<details{opened}><summary>{content}</summary>{"".join(foods)}</details>')
        else:
            rows.append(f'<div class="plain">{content}</div>')
    return ''.join(rows)


def composition(summary):
    slots = summary["by_slot"]
    total = sum(v or 0 for v in slots.values())
    if not total:
        return '<div class="empty">记录餐食热量后，可查看各餐次的占比。</div>'
    bars, legend = [], []
    for slot, color in SLOTS.items():
        if slots[slot] is None:
            continue
        percent = 100*slots[slot]/total
        bars.append(f'<i style="width:{percent}%;background:{color}"></i>')
        legend.append(f'<div class="slot"><span><i style="background:{color}"></i>{slot}</span><span>{fmt(slots[slot])} 千卡</span><b>{fmt(percent)}%</b></div>')
    return f'<div class="strip">{"".join(bars)}</div>{"".join(legend)}'


def render_period(key, summary, days):
    span = summary["span"]
    start = date.fromisoformat(summary["start"])
    m = summary["metrics"]
    w = m["weight_kg"]
    points = series(days)
    measured = m["fat_pct"]
    last_w = f'{w["latest_day"][5:]} 测量' if w["latest_day"] else "暂无测量"
    weight_change = compare(w, "kg")
    if w["n"] and not w["previous_n"]:
        weight_change = f'暂无前期体重可比较'
    latest_est = [(d, r["body"]["estimated_fat_pct"]) for d, r in days.items()
                  if r.get("body", {}).get("estimated_fat_pct") is not None]
    fat_note = f'{measured["latest_day"][5:]} 测量 · {measured["n"]} 天记录' if measured["n"] else "暂无实测记录"
    if not measured["n"] and latest_est:
        d, val = latest_est[-1]
        fat_note = f'{d:%m/%d} 估算 {fmt(val)}% · 未实测'
    title = {"day":"健康日报", "week":"健康周报", "month":"健康月报",
             "quarter":"近 90 天趋势", "year":"近 365 天趋势", "custom":"区间报告"}[key]
    tabs = []
    for k, label in (("weight_kg","体重 · kg"), ("fat_pct","体脂 · %")):
        tab = key + k
        tabs.append(f'<input class="switch" type="radio" name="body-{key}" id="{tab}" {"checked" if k=="weight_kg" else ""}><label for="{tab}">{label}</label><div class="plot">{chart(points[k],start,span,k)}</div>')
    def coverage(n):
        return f'计入 {n} 天' if n else "暂无数据"
    nutrient_rows = []
    for k in hm.NUTRIENTS[1:]:
        stat = m[k]
        nutrient_rows.append(f'<div class="macro"><span>{LABELS[k]}</span><strong>{fmt(stat["mean"])} <em>g</em></strong><small>{coverage(stat["n"])}</small></div>')
    energy = m["kcal"]
    average_label = '记录日均热量' if span > 1 else '已记录热量'
    kcal_value = energy["mean"] if span > 1 else summary["totals"]["kcal"]
    all_energy = fmt(summary["totals"]["kcal"])
    energy_note = f'{coverage(energy["n"])} · {compare(energy,"千卡")}' if energy["n"] else "暂无完整记录"
    count = summary["meal_days"]
    n = summary["meal_count"]
    missing = summary["totals"].get("missing_items", {})
    warnings = []
    if missing:
        warnings.append("有食物缺少"+"、".join(LABELS[k] for k in missing)+"数据。合计只含已知部分，各项日均和图表跳过该项缺失的日期。")
    if summary["totals"]["estimated_items"]:
        warnings.append(f'其中 {summary["totals"]["estimated_items"]} 项食物使用了估算值。')
    if count == 0:
        warnings.append("暂时没有已确认的餐食。")
    period = summary["start"].replace("-", ".")
    if span > 1:
        period += " — " + summary["end"].replace("-", ".")
    if span == 1 and "kcal" in missing:
        average_label = "热量已知部分"
    return f"""
    <div class="headline"><div><h1>{title}</h1><div class="dates">{period}</div></div>
    <div class="coverage"><b>{count}</b> / {span} 天记餐　<b>{n}</b> 条餐食</div></div>
    <div class="metrics">
      <div class="stat main"><span>最新体重</span><strong>{fmt(w["latest"],2)} <em>kg</em></strong><small>{last_w} · {w["n"]} 天记录</small></div>
      <div class="stat"><span>实测体脂率</span><strong>{fmt(measured["latest"])} <em>%</em></strong><small>{fat_note}</small></div>
      <div class="stat"><span>{average_label}</span><strong>{fmt(kcal_value)} <em>千卡</em></strong><small>{energy_note}</small></div>
      <div class="stat"><span>平均体重</span><strong>{fmt(w["mean"],2)} <em>kg</em></strong><small>{weight_change}</small></div>
    </div>
    <div class="pair">
      <section><div class="caption"><h2>身体变化</h2></div><div class="plots">{''.join(tabs)}</div></section>
      <section><div class="caption"><h2>每日热量</h2><small>千卡</small></div>
        <div class="plot">{chart(points["kcal"],start,span,"kcal")}</div></section>
      <section><div class="caption"><h2>餐次分布</h2><small>已知合计 {all_energy} 千卡</small></div>{composition(summary)}</section>
      <section><div class="caption"><h2>营养素日均</h2><small>按有数据的日期</small></div>
        <div class="macros">{''.join(nutrient_rows)}</div>
        <p class="note">{"".join(warnings) or "只统计已确认的餐食。未记录的餐次不计入摄入量。"}</p></section>
    </div>
    {review_panel(summary["review"])}
    <section class="log"><div class="caption"><h2>每日明细</h2><small>有餐食的日期可展开</small></div>{details(days)}</section>
    """


def render(data, demo=False):
    name = escape(data["member"]["name"])
    zone = escape(data["zone"])
    badge = "模拟数据 · 仅供演示" if demo else "本地快照"
    selected = "week" if data["period"] == "overview" else data["period"]
    blocks = []
    for key, (summary, days) in data["views"].items():
        label = PERIODS[key][1] if key in PERIODS else "指定日期"
        if key == "year":
            label = "365 天"
        blocks.append(f'<input class="switch" type="radio" id="{key}" name="range" {"checked" if key==selected else ""}>'
                      f'<label for="{key}">{label}</label><article>{render_period(key, summary, days)}</article>')
    css = (ROOT / "health_report.css").read_text(encoding="utf-8")
    return f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>HealthM · {name} · {badge}</title><style>{css}</style></head><body><main>
<header><div class="brand"><svg width="34" height="34" viewBox="0 0 34 34" aria-hidden="true"><rect width="34" height="34" rx="11" fill="#11665a"/><path d="M6 18h6l4-9 4 16 3-7h5" fill="none" stroke="#d9f7c2" stroke-linejoin="round" stroke-linecap="round" stroke-width="2.6"/></svg>HealthM</div>
<div class="user">{name} <span class="badge">{badge}</span></div></header>
<div class="periods">{"".join(blocks)}</div>
<footer>统计到 {next(iter(data["views"].values()))[0]["end"]} · {zone}　／　前期为紧邻的等长时段。未记录的日期不按零计算，记录日均不一定代表全天摄入。<br>报告为本地文件，更新记录后请重新生成。分享文件会一同分享其中所有时段的明细。</footer>
</main></body></html>'''


def save(data, directory, demo=False):
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    key = data["period"]
    summary = data["views"]["week" if key == "overview" else key][0]
    owner = "demo" if demo else "member-" + str(data["member"]["id"])
    stamp = (summary["start"] + "_" if key == "custom" else "") + summary["end"]
    target = directory / f"{owner}-{key}-{stamp}.html"
    content = render(data, demo)
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, encoding="utf-8", delete=False) as f:
        f.write(content)
    os.replace(f.name, target)
    return target


def generate(path, directory, **options):
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        hm.require(db.execute("PRAGMA user_version").fetchone()[0] in (2, hm.SCHEMA_VERSION), "请先用 HealthM 初始化家庭库")
        data = snapshot(db, **options)
    output = save(data, directory)
    key = "week" if data["period"] == "overview" else data["period"]
    return {"member": data["member"], "file": str(output), "summary": data["views"][key][0]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("period", nargs="?", default="overview", choices=["overview", *PERIODS, "custom"])
    parser.add_argument("--member", default="1", help="成员编号")
    parser.add_argument("--end", help="截止日，默认今天，含当天")
    parser.add_argument("--start", help="指定区间的起始日，仅用于 custom")
    parser.add_argument("--workspace", action="store_true", help="读取独立记餐包在当前项目生成的健康库")
    args = parser.parse_args()
    parent = Path.cwd() / "healthm-data" if args.workspace else ROOT
    path = parent / "health.db" if args.workspace else hm.DB
    try:
        hm.require(args.member.isdecimal(), "请使用成员编号")
        print(json.dumps(generate(path, parent / "reports", who=int(args.member),
                                  period=args.period, start=args.start, end=args.end), ensure_ascii=False))
    except (ValueError, OverflowError, OSError, sqlite3.Error) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
