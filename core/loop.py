"""core/loop.py — 修复循环控制（≤N 轮 · 每轮可 best-of-k）

generate → judge → (fail: 根因反馈 → fix) → … → 交卷。

两个可调实验变量：
    style       反馈风格 raw / root_cause / guided / repair（A/B/C/D 的唯一变量）
    candidates  每轮候选数 k（借鉴 AutoChip 的树搜索：采 k 个候选，按 testbench
                通过率排序选优再反馈，避免"第一版就错得离谱、后面修不回来"）

k=1 时行为与最小闭环完全一致。每轮失败追加一条跨会话根因画像事件。
"""
from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from core.feedback import analyze, build_feedback
from core.judge import JudgeResult, run_judge
from core.llm_client import LLMConfig, fix_rtl, generate_rtl, load_config
from core.profile import record_failure


@dataclass
class Round:
    index: int                  # 第几轮，1 起
    code: str                   # 本轮送判的 Verilog（k>1 时为选中的最优候选）
    result: JudgeResult
    feedback: str               # 本轮产出的反馈（下一轮的输入）
    candidates: list[dict] = field(default_factory=list)  # k 个候选的判卷摘要
    best: int = 0               # 选中候选的下标


def _score(res: JudgeResult) -> tuple:
    """候选排序：先看全过，再看通过数，再看失败数，最后看用时。"""
    return (res.ok, res.passed, -res.failed, -res.duration_s)


def _save_history(task_dir: Path, rounds: list[Round], style: str, k: int) -> None:
    """闭环轨迹落盘：UI 首屏直接读这份存档，不必先跑一遍才有内容。"""
    hist = {
        "task": task_dir.name, "style": style, "candidates": k,
        "final_ok": rounds[-1].result.ok,
        "rounds": [{"index": r.index, "code": r.code, "feedback": r.feedback,
                    "candidates": r.candidates, "best": r.best,
                    "result": asdict(r.result)} for r in rounds],
    }
    (task_dir / "runs" / "loop_history.json").write_text(
        json.dumps(hist, ensure_ascii=False, indent=2), encoding="utf-8")


def run_loop(task_dir: Path | str, spec_text: str | None = None,
             cfg: LLMConfig | None = None, max_rounds: int = 5,
             style: str = "root_cause", timeout_s: int = 120,
             temperature: float = 0.2, candidates: int = 1,
             on_round: Callable[[Round], None] | None = None) -> tuple[str, list[Round]]:
    """返回 (最后一版 Verilog, 每轮记录)。任一轮判卷通过即提前收工。"""
    task_dir = Path(task_dir)
    cfg = cfg or load_config()
    if spec_text is None:
        spec_text = (task_dir / "spec.md").read_text(encoding="utf-8")
    tb_file = task_dir / "tb_cocotb.py"
    tb_code = tb_file.read_text(encoding="utf-8") if tb_file.exists() else None
    runs = task_dir / "runs"
    runs.mkdir(exist_ok=True)
    k = max(1, int(candidates))
    sid = uuid.uuid4().hex[:8]

    rounds: list[Round] = []
    code = ""
    for i in range(1, max_rounds + 1):
        # 1) 采样 k 个候选：首轮生成，后续轮基于上一轮最优代码 + 错题本修复
        samples: list[str] = []
        for j in range(k):
            temp = min(1.0, temperature + (0.15 * j if k > 1 else 0.0))
            if i == 1:
                samples.append(generate_rtl(spec_text, cfg, temperature=temp))
            else:
                samples.append(fix_rtl(spec_text, code, rounds[-1].feedback, cfg,
                                       temperature=temp))

        # 2) 逐个真判卷，按通过率选优（AutoChip 式树搜索的一层）
        judged: list[tuple[str, JudgeResult]] = []
        for j, cand in enumerate(samples):
            rtl = runs / (f"r{i}_c{j}.v" if k > 1 else f"r{i}.v")
            rtl.write_text(cand, encoding="utf-8")
            judged.append((cand, run_judge(task_dir, rtl_file=str(rtl), timeout_s=timeout_s)))
        best_idx = max(range(len(judged)), key=lambda j: _score(judged[j][1]))
        code, result = judged[best_idx]
        if k > 1:
            (runs / f"r{i}.v").write_text(code, encoding="utf-8")

        feedback = build_feedback(result, style=style, rtl_code=code, tb_code=tb_code,
                                  task=task_dir.name)
        rd = Round(index=i, code=code, result=result, feedback=feedback,
                   candidates=[{"index": j, "ok": r.ok, "passed": r.passed,
                                "failed": r.failed, "compiled": r.compiled,
                                "duration_s": r.duration_s}
                               for j, (_, r) in enumerate(judged)],
                   best=best_idx)
        rounds.append(rd)
        if on_round:
            on_round(rd)
        if not result.ok:
            record_failure(task_dir.name,
                           sorted({t for ts, _, _ in analyze(result) for t in ts}),
                           source="loop", session=sid)
        if result.ok:
            _save_history(task_dir, rounds, style, k)
            return code, rounds

        # 3) k 个候选全都原样退回上一版 = 模型没看懂反馈，再转圈只是烧 token
        prev = rounds[-2].code if i > 1 else None
        if prev is not None and all(c.strip() == prev.strip() for c in samples):
            rounds.append(Round(i + 1, code, result, "[提前终止] 模型未做任何修改"))
            _save_history(task_dir, rounds, style, k)
            return code, rounds

    _save_history(task_dir, rounds, style, k)
    return code, rounds