"""eval/run_bench.py — 标准跑分协议（借鉴 RTLLM / VerilogEval 的 pass@k 口径）

一张表回答两个问题：
    1. 模型能不能一次写对（pass@1）、修几轮能修对（repair rounds）；
    2. **反馈风格是不是真的有用**——raw / root_cause / guided / repair 四臂对照，
       除 style 外所有参数完全相同（借鉴 RTLFixer 的 --agent_feedback 开关）。

用法（在 spec2board 目录下，需 iverilog 在 PATH）：
    python -m eval.run_bench --backend stub                    # 离线验证管线（桩模型）
    python -m eval.run_bench --backend deepseek                # 真模型，需 .env 里的 key
    python -m eval.run_bench --backend ollama --candidates 3   # 本地模型 + best-of-3
    python -m eval.run_bench --styles raw,guided --tasks t02_fifo

产物：reports/bench_<时间戳>.json 与 reports/bench_latest.json（UI ④ 对比实验直接读）
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from contextlib import nullcontext
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
if hasattr(sys.stdout, "reconfigure"):  # Streamlit 会替换 stdout，无此方法
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from core.feedback import STYLES, analyze  # noqa: E402
from core.llm_client import load_config  # noqa: E402
from core.loop import run_loop  # noqa: E402
from eval.stub import stub_model  # noqa: E402

TASKS = sorted(p.name for p in (REPO_ROOT / "tasks").iterdir()
               if (p / "task.json").exists())


def run_cell(task: str, style: str, backend: str, model: str | None,
             rounds: int, candidates: int, timeout: int,
             temperature: float) -> dict:
    task_dir = REPO_ROOT / "tasks" / task
    cfg = load_config(backend) if backend != "stub" else None
    if cfg is not None and model:
        cfg.model = model
    ctx = stub_model(task_dir) if backend == "stub" else nullcontext()
    t0 = time.monotonic()
    with ctx:
        code, rds = run_loop(task_dir, cfg=cfg, max_rounds=rounds, style=style,
                             timeout_s=timeout, temperature=temperature,
                             candidates=candidates)
    wall = time.monotonic() - t0
    first = rds[0].result
    last = rds[-1].result
    fb = rds[0].feedback
    return {
        "task": task, "style": style, "backend": backend,
        "model": (cfg.model if cfg else "stub（桩模型）"),
        "candidates": candidates, "max_rounds": rounds,
        "pass_at_1": first.ok, "final_ok": last.ok,
        "rounds_used": len(rds),
        "judge_s": round(sum(sum(c["duration_s"] for c in r.candidates)
                             if r.candidates else r.result.duration_s for r in rds), 2),
        "wall_s": round(wall, 2),
        "fb_chars": len(fb),
        "fb_has_lines": "RTL L" in fb,
        "fb_has_snippet": "```verilog" in fb,
        "fb_tags": sorted({t for ts, _, _ in analyze(first) for t in ts}),
        "early_stop": any(r.feedback.startswith("[提前终止]") for r in rds),
        "rounds": [{"index": r.index, "ok": r.result.ok, "passed": r.result.passed,
                    "failed": r.result.failed, "compiled": r.result.compiled,
                    "duration_s": r.result.duration_s, "best": r.best,
                    "candidates": r.candidates, "feedback": r.feedback,
                    "code": r.code} for r in rds],
        "final_code": code,
    }


def markdown_table(cells: list[dict]) -> str:
    head = ("| 题目 | 反馈臂 | pass@1 | 最终 | 轮数 | 判卷s | 反馈字符 | 行号定位 | 代码片段 |\n"
            "|---|---|---|---|---|---|---|---|---|\n")
    rows = []
    for c in cells:
        rows.append(f"| {c['task']} | {c['style']} | {'✓' if c['pass_at_1'] else '✗'} "
                    f"| {'PASS' if c['final_ok'] else 'FAIL'} | {c['rounds_used']} "
                    f"| {c['judge_s']} | {c['fb_chars']} "
                    f"| {'有' if c['fb_has_lines'] else '无'} "
                    f"| {'有' if c['fb_has_snippet'] else '无'} |")
    return head + "\n".join(rows)


def summary(cells: list[dict]) -> list[dict]:
    out = []
    for style in dict.fromkeys(c["style"] for c in cells):
        arm = [c for c in cells if c["style"] == style]
        n = len(arm)
        out.append({
            "style": style, "label": STYLES.get(style, style), "n": n,
            "final_pass": sum(c["final_ok"] for c in arm),
            "pass_rate": round(sum(c["final_ok"] for c in arm) / n, 3) if n else 0.0,
            "pass_at_1": sum(c["pass_at_1"] for c in arm),
            "avg_rounds": round(sum(c["rounds_used"] for c in arm) / n, 2) if n else 0.0,
            "avg_fb_chars": round(sum(c["fb_chars"] for c in arm) / n) if n else 0,
            "line_loc_rate": round(sum(c["fb_has_lines"] for c in arm) / n, 3) if n else 0.0,
        })
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="闭环跑分：题目 × 反馈臂 × 后端")
    ap.add_argument("--tasks", default=",".join(TASKS))
    ap.add_argument("--styles", default="raw,root_cause,guided,repair")
    ap.add_argument("--backend", default="stub", choices=["stub", "deepseek", "ollama"])
    ap.add_argument("--model", default=None)
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--candidates", type=int, default=1, help="每轮 best-of-k（AutoChip 式）")
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--temperature", type=float, default=0.2)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    tasks = [t.strip() for t in args.tasks.split(",") if t.strip()]
    styles = [s.strip() for s in args.styles.split(",") if s.strip()]
    for s in styles:
        if s not in STYLES:
            sys.exit(f"未知反馈风格 {s}（可选：{', '.join(STYLES)}）")

    cells: list[dict] = []
    for task in tasks:
        for style in styles:
            print(f"[bench] {task} × {style} × {args.backend} (k={args.candidates})",
                  flush=True)
            try:
                c = run_cell(task, style, args.backend, args.model, args.rounds,
                             args.candidates, args.timeout, args.temperature)
            except Exception as e:
                print(f"        失败：{type(e).__name__}: {e}", flush=True)
                continue
            cells.append(c)
            print(f"        pass@1={'✓' if c['pass_at_1'] else '✗'} "
                  f"最终={'PASS' if c['final_ok'] else 'FAIL'} 轮数={c['rounds_used']} "
                  f"判卷={c['judge_s']}s 反馈={c['fb_chars']}字符", flush=True)

    if not cells:
        sys.exit("没有跑出任何结果")

    stamp = time.strftime("%Y%m%d_%H%M%S")
    payload = {
        "stamp": stamp, "backend": args.backend, "candidates": args.candidates,
        "max_rounds": args.rounds, "temperature": args.temperature,
        "is_stub": args.backend == "stub",
        "note": ("桩模型：只认反馈里显式给出的根因标签，用于验证闭环管线，非真实模型成绩"
                 if args.backend == "stub" else "真实模型跑分"),
        "cells": cells, "summary": summary(cells),
    }
    out = REPO_ROOT / (args.out or f"reports/bench_{stamp}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (REPO_ROOT / "reports" / "bench_latest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n" + markdown_table(cells))
    print("\n按反馈臂汇总：")
    for s in payload["summary"]:
        print(f"  {s['style']:<12} 最终通过 {s['final_pass']}/{s['n']}"
              f"（{s['pass_rate']:.0%}） pass@1 {s['pass_at_1']}/{s['n']}"
              f" 平均轮数 {s['avg_rounds']} 平均反馈 {s['avg_fb_chars']} 字符")
    print(f"\n→ {out}")
    if args.backend == "stub":
        print("注意：这是桩模型干跑，只证明管线正确；真实成绩请接 --backend deepseek/ollama。")


if __name__ == "__main__":
    main()