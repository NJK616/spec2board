"""eval/pass_at_k.py — pass@k 无偏估计（Chen et al. 2021，HumanEval 口径）

为什么不用「跑 n 次看几次通过」：那是 pass@1 的经验均值，随 n 抖动且无法横向
比较不同采样预算。业界口径是对同一题采 n 个独立样本、其中 c 个通过，再用组合数
无偏估计任意 k ≤ n 时的通过率：

    pass@k = E_题目[ 1 - C(n-c, k) / C(n, k) ]

一个数同时给出「模型会不会」（k=1）与「有没有救」（k 增大）两条信息，
也正好对上本项目的另一条主张：反馈闭环把 pass@1 不够的题修到通过。

样本定义（--rounds）：
    rounds=1  每个样本 = 一次独立生成 + 四关判卷 → 纯模型能力的 pass@k
    rounds>1  每个样本 = 完整闭环（含 ≤R 轮修复）→ 反馈加持后的 pass@k
两种口径分开报，别混着比。

用法（需 iverilog 在 PATH）：
    python -m eval.pass_at_k --backend stub --tasks t01_counter4 --n 8
    python -m eval.pass_at_k --backend deepseek --n 16 --ks 1,2,4,8 --temperature 0.8
产物：reports/pass_at_k_<时间戳>.json 与 reports/pass_at_k_latest.json（UI ④ 读）
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from math import comb
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from eval.run_bench import TASKS, run_cell  # noqa: E402


def pass_at_k(n: int, c: int, k: int) -> float:
    """单题无偏估计：n 个样本里 c 个通过时，任取 k 个至少中 1 个的概率。"""
    if k <= 0 or n <= 0 or k > n:
        return 0.0
    if n - c < k:            # 取不出 k 个全失败样本 → 必然命中
        return 1.0
    return 1.0 - comb(n - c, k) / comb(n, k)


def estimate(rows: list[dict], ks: list[int]) -> dict[int, float]:
    """按题聚合：先算每题的 pass@k，再对题目取均值。"""
    per_task: dict[str, list[int]] = {}
    correct: dict[str, int] = {}
    for r in rows:
        per_task.setdefault(r["task"], []).append(1 if r["ok"] else 0)
        correct[r["task"]] = correct.get(r["task"], 0) + (1 if r["ok"] else 0)
    out = {}
    for k in ks:
        vals = [pass_at_k(len(v), correct[t], k) for t, v in per_task.items()]
        out[k] = round(sum(vals) / len(vals), 4) if vals else 0.0
    return out


def collect_samples(tasks: list[str], n: int, backend: str, model: str | None,
                    style: str, rounds: int, timeout: int, temperature: float,
                    on_sample=None) -> list[dict]:
    """每题独立采 n 个样本（每样本 = 一次 ≤rounds 轮的闭环），返回明细行。"""
    rows: list[dict] = []
    for task in tasks:
        for i in range(n):
            if on_sample:
                on_sample(task, i + 1, n)
            try:
                c = run_cell(task, style, backend, model, rounds, 1, timeout,
                             temperature)
            except Exception as e:
                print(f"[pass@k] {task} 样本 {i + 1} 失败：{type(e).__name__}: {e}",
                      flush=True)
                continue
            first = c["rounds"][0] if c["rounds"] else {}
            rows.append({
                "task": task, "sample": i + 1, "rounds": rounds,
                "ok": bool(c["final_ok"]),
                "pass_at_1": bool(c["pass_at_1"]),
                "rounds_used": c["rounds_used"], "judge_s": c["judge_s"],
                "fb_tags": c["fb_tags"],
                "first_compile_ok": bool(first.get("compiled", c["pass_at_1"])),
            })
            print(f"[pass@k] {task} 样本 {i + 1}/{n} "
                  f"{'PASS' if rows[-1]['ok'] else 'FAIL'} "
                  f"首轮={'✓' if rows[-1]['pass_at_1'] else '✗'} "
                  f"{rows[-1]['rounds_used']} 轮 {rows[-1]['judge_s']}s", flush=True)
    return rows


def build_payload(rows: list[dict], *, backend: str, style: str, rounds: int,
                  temperature: float, ks: list[int], tasks: list[str]) -> dict:
    per_task = []
    for t in dict.fromkeys(r["task"] for r in rows):
        mine = [r for r in rows if r["task"] == t]
        n, c = len(mine), sum(r["ok"] for r in mine)
        per_task.append({
            "task": t, "n": n, "c": c,
            "empirical_pass_at_1": round(c / n, 4),
            "compile_rate": round(sum(r["first_compile_ok"] for r in mine) / n, 4),
            "avg_rounds": round(sum(r["rounds_used"] for r in mine) / n, 2),
            "curve": {str(k): pass_at_k(n, c, k) for k in ks},
        })
    return {
        "stamp": time.strftime("%Y%m%d_%H%M%S"),
        "backend": backend, "style": style, "rounds": rounds,
        "temperature": temperature, "is_stub": backend == "stub",
        "n_samples": max({p["n"] for p in per_task}), "ks": ks, "tasks": tasks,
        "estimator": "pass@k = E_task[1 - C(n-c,k)/C(n,k)]（Chen et al. 2021）",
        "curve": {str(k): v for k, v in estimate(rows, ks).items()},
        "per_task": per_task, "rows": rows,
        "note": ("桩模型：只验证采样与估计管线，非真实模型能力" if backend == "stub"
                 else ("纯生成口径（每样本 1 次生成）" if rounds == 1
                       else f"反馈闭环口径（每样本 ≤{rounds} 轮修复）")),
    }


def save(payload: dict, out_rel: str | None = None) -> Path:
    out = REPO_ROOT / (out_rel or f"reports/pass_at_k_{payload['stamp']}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    txt = json.dumps(payload, ensure_ascii=False, indent=2)
    out.write_text(txt, encoding="utf-8")
    (REPO_ROOT / "reports" / "pass_at_k_latest.json").write_text(txt, encoding="utf-8")
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="pass@k 无偏估计（n 样本 × ≤R 轮闭环）")
    ap.add_argument("--tasks", default=",".join(TASKS))
    ap.add_argument("--backend", default="stub", choices=["stub", "deepseek", "ollama"])
    ap.add_argument("--model", default=None)
    ap.add_argument("--style", default="root_cause")
    ap.add_argument("--n", type=int, default=8, help="每题独立采样数")
    ap.add_argument("--ks", default="1,2,4,8")
    ap.add_argument("--rounds", type=int, default=1,
                    help="每个样本内的最大修复轮数（1=纯生成口径）")
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--temperature", type=float, default=0.8)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    tasks = [t.strip() for t in args.tasks.split(",") if t.strip()]
    ks = sorted({int(x) for x in args.ks.split(",") if x.strip()})
    rows = collect_samples(tasks, args.n, args.backend, args.model, args.style,
                           args.rounds, args.timeout, args.temperature)
    if not rows:
        sys.exit("没有跑出任何样本")

    payload = build_payload(rows, backend=args.backend, style=args.style,
                            rounds=args.rounds, temperature=args.temperature,
                            ks=ks, tasks=tasks)
    out = save(payload, args.out)
    curve = {int(k): v for k, v in payload["curve"].items()}
    per_task = payload["per_task"]

    naive = sum(p["empirical_pass_at_1"] for p in per_task) / len(per_task)
    print("\n| k | 无偏 pass@k | 朴素均值 |")
    print("|---|---|---|")
    for k in ks:
        print(f"| {k} | {curve[k]:.3f} | {('%.3f' % naive) if k == 1 else '—'} |")
    print("\n按题明细：")
    for p in per_task:
        print(f"  {p['task']:<18} 通过 {p['c']}/{p['n']} "
              f"编译率 {p['compile_rate']:.0%} 平均轮数 {p['avg_rounds']} "
              + " ".join(f"pass@{k}={v:.2f}" for k, v in p["curve"].items()))
    print(f"\n→ {out}")
    if args.backend == "stub":
        print("注意：桩模型干跑，只证明采样+无偏估计管线正确。")


if __name__ == "__main__":
    main()
