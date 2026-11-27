"""eval/verilog_eval.py — VerilogEval-Human 外部基准适配（V0.5）

数据：data/verilog_eval_human.parquet（156 题）。
来源：HF 镜像 dakies/nvlabs-verilogeval（MIT），原仓库 NVlabs/verilog-eval
（论文 arXiv:2309.07544）。tb 为原生 Verilog，pass 口径 = 所有
`Mismatches: E in N samples` 行 E=0，由 core.judge.run_judge_vtb 执行。

用法（在 spec2board 目录下，需 iverilog 在 PATH）：
    python -m eval.verilog_eval --selfcheck                 # 离线协议自检：canonical 必 PASS、破坏版必 FAIL
    python -m eval.verilog_eval --backend deepseek --limit 12   # 真模型 pass@1（需 .env key）
    python -m eval.verilog_eval --backend ollama --limit 12

缺数据集时诚实退出并给拉取命令（同 yosys 缺失跳过哲学）：
    curl -L -o data/verilog_eval_human.parquet \\
      https://hf-mirror.com/datasets/dakies/nvlabs-verilogeval/resolve/main/data/test-00000-of-00001.parquet

产物：reports/verilog_eval_latest.json（UI ④ 外部基准面板直接读）
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from core.judge import run_judge_vtb  # noqa: E402
from core.feedback import build_feedback  # noqa: E402
from core.llm_client import fix_rtl, generate_rtl, load_config  # noqa: E402

DATA = REPO_ROOT / "data" / "verilog_eval_human.parquet"
FETCH_CMD = ("curl -L -o data/verilog_eval_human.parquet "
             "https://hf-mirror.com/datasets/dakies/nvlabs-verilogeval/resolve/"
             "main/data/test-00000-of-00001.parquet")
# 12 题子集：组合/时序混合、端口简单、tb 有界，适合做外部基准冒烟
SUBSET = ["andgate", "zero", "vector4", "gatesv", "mux9to1v", "rotate100",
          "dff8ar", "count1to10", "step_one", "always_if2", "bugs_mux2", "kmap3"]


def load_problems() -> dict[str, dict]:
    if not DATA.exists():
        sys.exit(f"缺数据集 {DATA.name}。先拉取：\n  {FETCH_CMD}")
    import pandas as pd
    df = pd.read_parquet(DATA)
    return {r["task_id"]: r for r in df.to_dict("records")}


def _broken(body: str) -> str:
    """通用破坏：第一个非注释语句尾插 ^1'b1，制造仿真 mismatch（编译仍过）。"""
    for ln in body.splitlines(True):
        i = ln.split("//")[0].find(";")
        if i >= 0:
            return body.replace(ln, ln[:i] + " ^ 1'b1" + ln[i:], 1)
    return body


def selfcheck(problems: dict[str, dict], ids: list[str]) -> dict:
    cells = []
    for tid in ids:
        p = problems[tid]
        good = p["prompt"] + p["canonical_solution"]
        bad = p["prompt"] + _broken(p["canonical_solution"])
        rg = run_judge_vtb(good, p["test"])
        rb = run_judge_vtb(bad, p["test"])
        cells.append({"task_id": tid, "canonical_ok": rg.ok, "broken_ok": rb.ok,
                      "canonical_detail": rg.gates.get("sim", {}).get("detail", ""),
                      "broken_detail": rb.gates.get("sim", {}).get("detail", "")})
        print(f"[selfcheck] {tid:<16} canonical={'PASS' if rg.ok else 'FAIL'} "
              f"broken={'PASS' if rb.ok else 'FAIL'}", flush=True)
    ok = all(c["canonical_ok"] and not c["broken_ok"] for c in cells)
    return {"mode": "selfcheck", "stamp": time.strftime("%Y%m%d_%H%M%S"),
            "subset": ids, "cells": cells, "protocol_ok": ok,
            "note": "协议自检：canonical 必 PASS、破坏版必 FAIL；非模型成绩"}


def run_model(problems: dict[str, dict], ids: list[str], backend: str,
              rounds: int, timeout: int) -> dict:
    cfg = load_config(backend)
    cells = []
    for tid in ids:
        p = problems[tid]
        spec = p["detail_description"] + "\n\n" + p["prompt"]
        t0 = time.monotonic()
        code = generate_rtl(spec, cfg)
        first_ok = None
        used = 0
        for i in range(1, rounds + 1):
            used = i
            r = run_judge_vtb(code, p["test"], timeout_s=timeout)
            if first_ok is None:
                first_ok = r.ok
            if r.ok:
                break
            fb = build_feedback(r, style="raw")
            code = fix_rtl(spec, code, fb, cfg)
        cells.append({"task_id": tid, "pass_at_1": bool(first_ok),
                      "final_ok": r.ok, "rounds_used": used,
                      "wall_s": round(time.monotonic() - t0, 2),
                      "detail": r.gates.get("sim", {}).get("detail", "")})
        print(f"[bench] {tid:<16} pass@1={'✓' if first_ok else '✗'} "
              f"最终={'PASS' if r.ok else 'FAIL'} 轮数={used}", flush=True)
    n = len(cells)
    return {"mode": "model", "stamp": time.strftime("%Y%m%d_%H%M%S"),
            "backend": backend, "model": cfg.model, "subset": ids, "cells": cells,
            "summary": {"n": n,
                        "pass_at_1": sum(c["pass_at_1"] for c in cells),
                        "final_pass": sum(c["final_ok"] for c in cells)},
            "note": "真实模型跑分（VerilogEval-Human 子集）"}


def main() -> None:
    ap = argparse.ArgumentParser(description="VerilogEval-Human 外部基准")
    ap.add_argument("--selfcheck", action="store_true", help="离线协议自检")
    ap.add_argument("--backend", default="deepseek", choices=["deepseek", "ollama"])
    ap.add_argument("--limit", type=int, default=len(SUBSET))
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--timeout", type=int, default=60)
    ap.add_argument("--ids", default=None, help="逗号分隔 task_id，默认 12 题子集")
    args = ap.parse_args()

    problems = load_problems()
    ids = [t.strip() for t in args.ids.split(",")] if args.ids else SUBSET[:args.limit]
    missing = [t for t in ids if t not in problems]
    if missing:
        sys.exit(f"数据集里没有这些 task_id：{missing}")

    payload = (selfcheck(problems, ids) if args.selfcheck
               else run_model(problems, ids, args.backend, args.rounds, args.timeout))
    out = REPO_ROOT / "reports" / "verilog_eval_latest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.selfcheck:
        print(f"\n协议自检 {'全部符合预期 ✓' if payload['protocol_ok'] else '存在不符 ✗'}"
              f"（{len(ids)} 题 × canonical/破坏版）")
    else:
        s = payload["summary"]
        print(f"\npass@1 {s['pass_at_1']}/{s['n']}　最终 {s['final_pass']}/{s['n']}")
    print(f"→ {out}")


if __name__ == "__main__":
    main()