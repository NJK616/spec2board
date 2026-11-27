"""eval/run_once.py — 闭环演示：一题 × 一模型，生成 → 判卷 → 根因修复 → 交卷

用法（在 spec2board 目录下，iverilog 需在 PATH，见 启动网页版.bat）：
    python -m eval.run_once tasks/t01_counter4                    # 现场 LLM 生成 + 闭环修复
    python -m eval.run_once tasks/t02_fifo --rtl xx.v             # 只判已有 RTL 并给错题本
    python -m eval.run_once tasks/t03_uart_tx --backend ollama --rounds 3
    python -m eval.run_once tasks/t02_fifo --style raw            # A/B 对照组
产物：reports/once_<task>_<时间戳>.json（每轮代码/判定/反馈，可回放）
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
if hasattr(sys.stdout, "reconfigure"):  # Streamlit 会替换 stdout，无此方法
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from core.feedback import build_feedback  # noqa: E402
from core.judge import run_judge  # noqa: E402
from core.llm_client import load_config  # noqa: E402
from core.loop import run_loop  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description="生成 → 判卷 → 根因修复 闭环演示")
    ap.add_argument("task_dir", help="题目目录，如 tasks/t01_counter4")
    ap.add_argument("--rtl", default=None, help="只判已有 RTL；不传则现场调 LLM 生成并闭环修复")
    ap.add_argument("--backend", default="deepseek", choices=["deepseek", "ollama"])
    ap.add_argument("--rounds", type=int, default=5, help="最大修复轮数")
    ap.add_argument("--style", default="root_cause",
                    choices=["root_cause", "raw", "guided", "repair"])
    ap.add_argument("--timeout", type=int, default=120, help="单轮判卷硬超时（秒）")
    args = ap.parse_args()

    task_dir = Path(args.task_dir)
    if not task_dir.is_absolute():
        task_dir = REPO_ROOT / task_dir
    stamp = time.strftime("%Y%m%d_%H%M%S")

    if args.rtl:
        rtl_path = Path(args.rtl)
        if not rtl_path.is_absolute():
            rtl_path = REPO_ROOT / rtl_path
        print(f"[判卷] {rtl_path.name}")
        res = run_judge(task_dir, rtl_file=str(rtl_path), timeout_s=args.timeout)
        print(f"判定 {'PASS ✓' if res.ok else 'FAIL ✗'} | {res.passed}✓/{res.failed}✗ "
              f"| 编译{'通过' if res.compiled else '失败'} | {res.duration_s:.1f}s")
        if not res.ok:
            print("\n" + build_feedback(res, style=args.style, task=task_dir.name))
        report = {"mode": "judge_only", "rtl": str(rtl_path), "result": asdict(res)}
    else:
        cfg = load_config(args.backend)
        print(f"[闭环] {cfg.backend}/{cfg.model} · 最多 {args.rounds} 轮 · 反馈={args.style}")

        def on_round(rd) -> None:
            r = rd.result
            print(f"  轮{rd.index}: {'PASS ✓' if r.ok else 'FAIL ✗'} "
                  f"{r.passed}✓/{r.failed}✗ 编译{'OK' if r.compiled else 'NG'} "
                  f"{r.duration_s:.1f}s")
            if r.failures:
                for f in r.failures:
                    print("      ✗", f.splitlines()[0])

        code, rounds = run_loop(task_dir, cfg=cfg, max_rounds=args.rounds,
                                style=args.style, timeout_s=args.timeout,
                                on_round=on_round)
        last = rounds[-1].result
        print(f"\n最终 {'PASS ✓' if last.ok else 'FAIL ✗'} · 共 {len(rounds)} 轮 "
              f"· pass@1={'是' if rounds[0].result.ok else '否'}")
        print(f"交卷代码：{task_dir / 'runs' / f'r{len(rounds)}.v'}")
        if last.vcd:
            print(f"波形证据：{last.vcd}")
        report = {"mode": "loop", "backend": cfg.backend, "model": cfg.model,
                  "style": args.style,
                  "rounds": [{"index": r.index, "code": r.code, "feedback": r.feedback,
                              "result": asdict(r.result)} for r in rounds]}

    out = REPO_ROOT / "reports" / f"once_{task_dir.name}_{stamp}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"记录已存 {out.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
