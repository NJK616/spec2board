"""eval/score_trace.py — 代码定位命中率自检（行号级根因定位的质量指标）

根因标签说中"是什么病"还不够，还要说中"改哪一行"。本脚本拿注入 bug 的实际改动行
当 ground truth，检查 core/trace.py 给出的定位行是否覆盖它。

    python -m eval.score_trace                 # 命中率表
    python -m eval.score_trace --show t02_fifo/no_full_guard   # 看定位段落全文

纯删除型注入（如漏 endmodule）没有"改动行"可命中，单列不计入分母。
"""
from __future__ import annotations

import argparse
import difflib
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
if hasattr(sys.stdout, "reconfigure"):  # Streamlit 会替换 stdout，无此方法
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from core.trace import render_trace, trace_all  # noqa: E402


def changed_lines(golden: str, mutant: str) -> tuple[set[int], bool]:
    """mutant 侧被改动的行号；pure_delete=True 表示只有删除、无行可命中。"""
    lines: set[int] = set()
    pure_delete = True
    sm = difflib.SequenceMatcher(None, golden.splitlines(), mutant.splitlines())
    for tag, _i1, _i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        lines.update(range(j1 + 1, j2 + 1))
        if tag != "delete":
            pure_delete = False
    return lines, pure_delete and not lines


def main() -> None:
    ap = argparse.ArgumentParser(description="代码定位命中率自检")
    ap.add_argument("--samples", default="reports/failure_samples.json")
    ap.add_argument("--show", default=None, help="打印某条（task/bug_id）的定位段落")
    args = ap.parse_args()

    samples = json.loads((REPO_ROOT / args.samples).read_text(encoding="utf-8"))
    if args.show:
        for s in samples:
            if f"{s['task']}/{s['bug_id']}" == args.show:
                td = REPO_ROOT / "tasks" / s["task"]
                rtl = (REPO_ROOT / s["rtl"]).read_text(encoding="utf-8")
                tb = (td / "tb_cocotb.py").read_text(encoding="utf-8")
                print(render_trace(trace_all(rtl, tb, s["result"]["failures"]),
                                   max_items=99))
                return
        sys.exit(f"样本里没有 {args.show}")

    print(f"{'样本':<40} {'定位':<4} {'改动行':<14} {'定位行'}")
    print("-" * 100)
    hit = tot = skipped = 0
    for s in samples:
        td = REPO_ROOT / "tasks" / s["task"]
        rtl = (REPO_ROOT / s["rtl"]).read_text(encoding="utf-8")
        golden = (td / "golden.v").read_text(encoding="utf-8")
        tb = (td / "tb_cocotb.py").read_text(encoding="utf-8")
        changed, pure_delete = changed_lines(golden, rtl)
        traces = trace_all(rtl, tb, s["result"]["failures"])
        locs = sorted({ln for t in traces for ln in t.lines})
        name = f"{s['task']}/{s['bug_id']}"
        if pure_delete:
            skipped += 1
            print(f"{name:<40} {'–':<4} {'纯删除型':<14} {locs[:8]}")
            continue
        ok = bool(set(locs) & changed)
        tot += 1
        hit += ok
        print(f"{name:<40} {'✓' if ok else '✗':<4} {str(sorted(changed)):<14} {locs[:8]}")
    print("-" * 100)
    print(f"行号定位命中 {hit}/{tot}"
          f"（{hit / tot:.0%}）" if tot else "无可判定样本", end="")
    print(f"　另有 {skipped} 条纯删除型注入不计入分母")


if __name__ == "__main__":
    main()