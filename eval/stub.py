"""eval/stub.py — 离线桩模型（机制演示用，不是真实模型成绩）

用途：没有 API key / 没起 Ollama 时，依然能把"生成→判卷→根因反馈→修复"整条
闭环跑通，验证循环控制、best-of-k 选优、反馈 A/B/C 管线本身是否正确。

桩模型的行为是**确定性且可解释**的：它模拟一个"只能利用反馈里显式写出来的信息"
的弱模型——
    · 首轮交一个注入 bug 版（k>1 时轮流交不同的 bug 版，让树搜索选优可见）；
    · 修复轮：只有当反馈文本里出现了该 bug 的 ground-truth 根因标签时才修好，
      否则原样退回（模拟"看不懂报错"）。
所以 raw 臂会失败、root_cause / guided / repair 臂会修好——这演示的是**反馈信息量决定
可修性**这条机制，不是任何真实模型的性能。repair 臂的标签来自检索到的历史案例，
检索错案例就修不好——D 臂度量的是检索质量。真实成绩必须接 DeepSeek / Ollama 跑。

判卷、根因分析、代码定位、循环控制全部走真实代码，一行都不假。
"""
from __future__ import annotations

import re
import sys
from contextlib import contextmanager
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

import core.loop as _loop_mod  # noqa: E402
from eval.inject_bugs import MUTANTS  # noqa: E402


class StubModel:
    def __init__(self, task_dir: Path | str):
        self.task_dir = Path(task_dir)
        task = self.task_dir.name
        mdir = REPO_ROOT / "reports" / "mutants"
        files = sorted(mdir.glob(f"{task}__*.v"),
                       key=lambda p: ("compile_error" in p.name, p.name))
        if not files:
            raise RuntimeError("缺少注入样本：先跑 python -m eval.inject_bugs")
        self.mutants = [(p.stem.split("__", 1)[1], p.read_text(encoding="utf-8"))
                        for p in files]
        self.tags = {bug: tags for bug, _, tags, _ in MUTANTS.get(task, [])}
        self.good = (self.task_dir / "golden.v").read_text(encoding="utf-8")
        self.by_code = {code.strip(): bug for bug, code in self.mutants}
        self.gen_calls = 0
        self.fix_calls = 0

    def generate_rtl(self, spec_text, cfg=None, temperature=0.2) -> str:
        bug, code = self.mutants[self.gen_calls % len(self.mutants)]
        self.gen_calls += 1
        return code

    def fix_rtl(self, spec_text, current_code, feedback, cfg=None, temperature=0.2) -> str:
        self.fix_calls += 1
        bug = self.by_code.get(current_code.strip())
        if bug is None:
            return self.good
        tags = self.tags.get(bug, [])
        # 只认错题本里显式声明的〔根因标签〕。raw 报文没有标签（test 名里偶然
        # 出现的同名字符串不算），所以桩模型在 raw 臂下"看不懂报错"、原样退回。
        declared = {t.strip() for grp in re.findall(r"〔([^〕]*)〕", feedback)
                    for t in grp.split(",")}
        if declared & set(tags):
            return self.good
        return current_code


@contextmanager
def stub_model(task_dir: Path | str):
    """把 core.loop 里的两个 LLM 入口临时换成桩模型，退出时还原。"""
    stub = StubModel(task_dir)
    g, f = _loop_mod.generate_rtl, _loop_mod.fix_rtl
    _loop_mod.generate_rtl = stub.generate_rtl
    _loop_mod.fix_rtl = stub.fix_rtl
    try:
        yield stub
    finally:
        _loop_mod.generate_rtl, _loop_mod.fix_rtl = g, f