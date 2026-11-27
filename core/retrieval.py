"""core/retrieval.py — 错题本修复检索（D 臂检索源，CraftRTL 式配对语料）

不对当前失败做根因分析：纯按"失败文本相似度 + 同题加权"从
reports/repair_pairs.jsonl 检索最相似的历史修复配对，把案例的根因标签与
改法原样喂回 LLM。检索质量决定可修性——这正是 D 臂要度量的因果变量：
    raw        只转发报错（模型自己悟）
    root_cause 当前失败的根因分析 + 行号定位
    guided     根因 + 专家指导检索（RTLFixer）
    repair     历史修复配对检索（本模块，CraftRTL 语料的推理期用法）
"""
from __future__ import annotations

import difflib
import json
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PAIRS = REPO_ROOT / "reports" / "repair_pairs.jsonl"
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# 历史错题本里只有"现象"行与当前报错同源；已通过用例列表/追溯信号会引入共享噪声
PHEN = re.compile(r"- 现象：(.*?)(?=\n- |\n## |\Z)", re.S)
FIX = re.compile(r"- 修改方向：(.*)")


def load_pairs() -> list[dict]:
    if not PAIRS.exists():
        return []
    return [json.loads(ln) for ln in PAIRS.read_text(encoding="utf-8").splitlines()
            if ln.strip()]


def _tokens(text: str) -> set[str]:
    return {t.lower() for t in IDENT.findall(text) if len(t) > 2}


def retrieve_repairs(task: str, failures: list[str], top_k: int = 2) -> list[dict]:
    """失败报文 vs 历史错题本现象行的标识符 Jaccard，同题加 0.25。"""
    cur = _tokens("\n".join(failures))
    scored: list[tuple[float, dict]] = []
    for p in load_pairs():
        past = _tokens("\n".join(PHEN.findall(p.get("feedback_root_cause", ""))))
        inter = len(cur & past)
        if not inter:
            continue
        score = inter / len(cur | past) + (0.25 if p["task"] == task else 0.0)
        scored.append((score, p))
    scored.sort(key=lambda sp: -sp[0])
    return [p for _, p in scored[:top_k]]


def _diff_snippet(buggy: str, fixed: str, max_lines: int = 8) -> str:
    d = difflib.unified_diff(buggy.splitlines(), fixed.splitlines(), lineterm="", n=0)
    kept = [ln for ln in d
            if ln.startswith(("+", "-")) and not ln.startswith(("+++", "---"))]
    return "\n".join(kept[:max_lines])


def build_repair_block(cases: list[dict]) -> str:
    if not cases:
        return ("## 修复检索\n错题本里还没有相似历史案例，只能凭报错自行修复。\n")
    lines = ["## 修复检索：错题本里最相似的历史修复配对",
             "以下案例来自 reports/repair_pairs.jsonl（定向注入的真实失败 + 修复配对）。",
             "先对照案例的根因标签与当前报错，再按案例改法修改当前代码：", ""]
    for i, p in enumerate(cases, 1):
        m = FIX.search(p.get("feedback_root_cause", ""))
        fix = m.group(1).strip() if m else p["desc"]
        lines += [f"### 案例 {i} · {p['task']} / {p['bug_id']} 〔{', '.join(p['gt_tags'])}〕",
                  f"- 历史失败：{p['desc']}",
                  f"- 改法：{fix}",
                  "- 关键改动（错码 → 正码）：",
                  "```diff", _diff_snippet(p["buggy_code"], p["fixed_code"]), "```", ""]
    return "\n".join(lines)