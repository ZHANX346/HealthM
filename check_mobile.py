"""HealthM V0.1: only store a short receipt and test timestamps on this Mac."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import secrets
import tempfile


STATE = Path(__file__).resolve().parent / ".healthm-mobile.json"


def check(action, path=STATE):
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    if action == "text":
        state = {"receipt": "HM-" + secrets.token_hex(3).upper(), "text": now}
    elif path.exists():
        state = json.loads(path.read_text(encoding="utf-8"))
    else:
        return "还没有文字回执。请从手机发送「手机测试」。"

    if action == "photo":
        state["photo"] = now
        state.pop("confirmed", None)
    elif action == "confirm":
        if "photo" not in state:
            return "尚未读取测试图片，请从手机附图发送「图片测试」。"
        state["confirmed"] = now

    if action != "status":
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
            json.dump(state, tmp)
        Path(tmp.name).replace(path)

    message = "Mac · healthM · " + state["receipt"]
    if "confirmed" in state:
        return message + "｜手机端已核对文字和图片，联调完成。"
    if "photo" in state:
        return message + "｜已读取图片，待手机端核对。"
    return message + "｜文字已到达项目，待测试图片。"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["text", "photo", "confirm", "status"])
    print(check(parser.parse_args().action))
