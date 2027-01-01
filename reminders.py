"""Build a daily reminder plan offline. Never send notifications or write health data."""
import argparse
import json
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


SETTINGS = Path(__file__).resolve().parent / "data" / "reminders" / "settings.json"
TEMPLATES = {
    "weight": ("HealthM 称重提醒", "用一句简短中文提醒我称一下体重，称完可以在 HealthM 对话中发体重数值和单位。只提醒，不自动写入体重。"),
    "medication": ("HealthM 吃药提醒", "用一句简短中文提醒我按原定计划吃药。如果已经吃过，就忽略这条提醒。不要推测药名和剂量，也不要自动记录已服药。"),
}


def plan(settings):
    if not isinstance(settings, dict) or settings.keys() != TEMPLATES.keys():
        raise ValueError("请分别配置 weight 和 medication，停用时将 enabled 设为 false")
    tasks = []
    for key, (title, prompt) in TEMPLATES.items():
        row = settings[key]
        if not isinstance(row, dict) or row.keys() != {"time", "timezone", "enabled"}:
            raise ValueError(f"{key} 只接受 time、timezone 和 enabled 三个字段")
        at, zone, enabled = row["time"], row["timezone"], row["enabled"]
        if not isinstance(at, str) or not re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", at):
            raise ValueError(f"{key} 时间须为 24 小时制 HH:MM")
        if type(enabled) is not bool:
            raise ValueError(f"{key} 的 enabled 必须为 true 或 false")
        try:
            if not isinstance(zone, str):
                raise ValueError
            ZoneInfo(zone)
        except (ValueError, ZoneInfoNotFoundError):
            raise ValueError(f"{key} 需要有效的 IANA 时区") from None
        hour, minute = map(int, at.split(":"))
        rule = f"RRULE:FREQ=DAILY;BYHOUR={hour};BYMINUTE={minute};BYSECOND=0"
        tasks.append({"title": title, "prompt": prompt, "default_timezone": zone,
                      "is_enabled": enabled, "timing_mode": "exact_schedule",
                      "schedule": f"BEGIN:VEVENT\n{rule}\nEND:VEVENT"})
    return tasks


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="只预览提醒计划，不修改云端任务。")
    parser.add_argument("config", nargs="?", default=str(SETTINGS),
                        help="配置路径，默认读取个人配置，- 表示从标准输入读取")
    args = parser.parse_args()
    try:
        raw = sys.stdin.read() if args.config == "-" else Path(args.config).read_text(encoding="utf-8")
        print(json.dumps(plan(json.loads(raw)), ensure_ascii=False, indent=2))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
