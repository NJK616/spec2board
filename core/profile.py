"""core/profile.py — 跨会话根因画像（错题本资产化）

闭环每轮失败、陪练判卷失败都追加一条事件到 runs/rootcause_profile.json；
UI 根因看板跨会话聚合：哪些根因反复犯、哪些题是弱点、累计多少会话。
单次会话的错题本是反馈，跨会话的画像才是资产。
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PROFILE = REPO_ROOT / "runs" / "rootcause_profile.json"


def load() -> dict:
    if PROFILE.exists():
        try:
            return json.loads(PROFILE.read_text(encoding="utf-8"))
        except ValueError:
            pass
    return {"events": []}


def record_failure(task: str, tags: list[str], source: str, session: str) -> None:
    data = load()
    data["events"].append({"ts": datetime.now().isoformat(timespec="seconds"),
                           "task": task, "tags": tags,
                           "source": source, "session": session})
    PROFILE.parent.mkdir(parents=True, exist_ok=True)
    PROFILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def aggregate() -> dict:
    ev = load()["events"]
    return {"events": ev, "n": len(ev),
            "sessions": len({e["session"] for e in ev}),
            "tag_counts": Counter(t for e in ev for t in e["tags"]).most_common(),
            "task_counts": Counter(e["task"] for e in ev).most_common(),
            "sources": Counter(e["source"] for e in ev)}