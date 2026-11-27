"""eval/golden_evidence.py — 重判全部题目的 golden，生成四关存证

首屏证据带读的是 tasks/*/sim_build/judge_result_golden.json。判卷器或题库改过之后
跑一遍即可刷新；安装包会把这份存证一起打进去，新机器 clone 后不必先跑判卷。

用法（在 spec2board 目录下）：
    python -m eval.golden_evidence              # 全部题目
    python -m eval.golden_evidence t01 t02      # 只重判指定题
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from core.judge import run_judge  # noqa: E402


def main() -> int:
    want = tuple(sys.argv[1:])
    tasks = sorted(p for p in (REPO_ROOT / "tasks").iterdir() if (p / "golden.v").exists())
    if want:
        tasks = [t for t in tasks if t.name.startswith(want)]
    bad = []
    for t in tasks:
        res = run_judge(t)
        gates = " ".join(f"{k}:{'✓' if g['skipped'] else ('✓' if g['ok'] else '✗')}"
                         for k, g in res.gates.items())
        print(f"{'✓' if res.ok else '✗'} {t.name:<20} {gates}  "
              f"{res.passed}✓/{res.failed}✗  {res.duration_s:.1f}s", flush=True)
        if not res.ok:
            bad.append(t.name)
    print(f"\n{len(tasks) - len(bad)}/{len(tasks)} 题 golden 四关全绿"
          + (f"，未过：{bad}" if bad else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
