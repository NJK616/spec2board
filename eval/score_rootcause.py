"""eval/score_rootcause.py — 根因分析器命中率自检

拿 eval/inject_bugs.py 产出的失败样本（带 ground-truth 标签）喂给 core.feedback.analyze()，
统计根因命中率。这是"根因反馈"这块的核心质量指标，改规则后跑一遍防退化。

用法（在 spec2board 目录下）：
    python -m eval.score_rootcause                 # 只出命中率表
    python -m eval.score_rootcause --show t02_fifo/no_full_guard   # 看某条错题本全文
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
if hasattr(sys.stdout, "reconfigure"):  # Streamlit 会替换 stdout，无此方法
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from core.feedback import analyze, build_feedback, _matchable  # noqa: E402
from core.judge import JudgeResult  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description="根因命中率自检")
    ap.add_argument("--samples", default="reports/failure_samples.json")
    ap.add_argument("--show", default=None, help="打印某条（task/bug_id）的错题本全文")
    args = ap.parse_args()

    path = REPO_ROOT / args.samples
    samples = json.loads(path.read_text(encoding="utf-8"))
    if args.show:
        for s in samples:
            if f"{s['task']}/{s['bug_id']}" == args.show:
                res = JudgeResult(**s["result"])
                print(build_feedback(res, style="root_cause"))
                print("\n" + "=" * 30 + " raw 对照组 " + "=" * 30 + "\n")
                print(build_feedback(res, style="raw"))
                return
        sys.exit(f"样本里没有 {args.show}")

    # 反作弊自检：注入样本的文件名（task__bug_id.v）里写著 bug 名，判卷日志又会把该路径
    # 带进失败文本；规则一旦匹配到路径，命中率就是抄答案。测试用例名（tb_cocotb.py 公开
    # 协议的一部分，如 test_mode0_msb_first）属于合法证据，不在查处范围。
    leak = []
    for s in samples:
        ev = _matchable("\n".join(s["result"]["failures"]))
        if f"__{s['bug_id']}" in ev or "mutants" in ev:
            leak.append(f"{s['task']}/{s['bug_id']}")
    if leak:
        sys.exit(f"路径泄漏未清除，bug 文件名仍出现在匹配文本里：{leak[:5]}")
    print("反作弊自检：mutants 文件名进不了匹配文本（测试名属公开协议，不计）✓\n")

    print(f"{'样本':<38} {'命中':<6} {'预测标签'}")
    print("-" * 96)
    full = partial = miss = 0
    for s in samples:
        res = JudgeResult(**s["result"])
        pred = {t for tags, _, _ in analyze(res) for t in tags}
        gt = set(s["gt_tags"])
        got = gt & pred
        if gt <= pred:
            full += 1
            mark = "✓"
        elif got:
            partial += 1
            mark = "△"
        else:
            miss += 1
            mark = "✗"
        print(f"{s['task'] + '/' + s['bug_id']:<38} {mark:<6} {sorted(pred)}")

    n = len(samples)
    print("-" * 96)
    print(f"完全命中 {full}/{n}　部分命中 {partial}/{n}　漏判 {miss}/{n}"
          f"　命中率 {(full + partial) / n:.0%}" if n else "无样本")


if __name__ == "__main__":
    main()
