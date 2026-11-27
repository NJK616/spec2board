"""core/judge.py — 沙箱判卷（V0.1 最小版）

职责：四关判卷 —— 编译（iverilog）→ lint（-Wall 静态警告）→ 仿真（cocotb）→
综合（yosys synth + latch 检查）；解析 results.xml 与综合日志 → 判定。
对外接口 run_judge() 通过子进程调用自身实现硬超时击杀；仿真内部卡死由
cocotb 测试用例自身有界（有限等待）兜底。

CLI 用法：
    python -m core.judge <task_dir> [rtl_file]
不传 rtl_file 时默认判 tasks/<task>/golden.v；判 LLM 候选代码时传候选文件路径。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
HARD_TIMEOUT_S = 120  # 硬超时击杀（秒），覆盖 编译+仿真 全程


@dataclass
class JudgeResult:
    ok: bool                    # 最终判定：全部用例通过且编译成功
    compiled: bool              # 编译是否通过
    passed: int = 0             # 通过用例数
    failed: int = 0             # 失败用例数
    failures: list[str] = field(default_factory=list)  # 失败用例+报错（根因分析原料）
    passes: list[str] = field(default_factory=list)    # 通过用例名（反馈里用来防回归）
    vcd: str | None = None      # 波形文件路径（仿真证据）
    duration_s: float = 0.0
    log_tail: str = ""          # 日志末尾，用于定位环境/编译问题
    gates: dict = field(default_factory=dict)  # 四关明细 {名: {ok, skipped, detail}}


def _parse_results_xml(xml_path: Path) -> tuple[int, int, list[str], list[str]]:
    """解析 cocotb 的 xunit 风格 results.xml，返回 (passed, failed, failures, passes)。"""
    passed = failed = 0
    failures: list[str] = []
    passes: list[str] = []
    root = ET.parse(xml_path).getroot()
    for tc in root.iter("testcase"):
        name = tc.get("name", "?")
        fail_el = tc.find("failure")
        err_el = tc.find("error")
        skipped = tc.find("skipped") is not None
        if fail_el is not None or err_el is not None or skipped:
            failed += 1
            el = fail_el if fail_el is not None else err_el
            msg = (el.get("message") or "").strip() if el is not None else "skipped"
            failures.append(f"{name}: {msg}")
        else:
            passed += 1
            passes.append(name)
    return passed, failed, failures, passes


def _read_log(path: Path, max_lines: int = 40) -> str:
    if not path.exists():
        return ""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return "\n".join(lines[-max_lines:])


def _compile_report(build_log: Path, exc: BaseException) -> str:
    """编译失败报文：iverilog 自己的诊断在前，runner 的笼统报错在后。"""
    raw = _read_log(build_log)
    errs = [ln for ln in raw.splitlines()
            if ln.startswith(("error:", "warning:")) or ".v:" in ln]
    head = "\n".join(errs[:15]) if errs else raw
    return f"[iverilog 编译失败]\n{head}\n({type(exc).__name__}: {exc})"


def _precheck_compile(rtl_path: Path) -> str | None:
    """直连 iverilog 做语法检查，返回报错文本（None=通过）。

    必须先过这一关：cocotb 的 build.log 会把错误归到它自动生成的
    cocotb_iverilog_dump.v 上，报错行号指不回候选代码，LLM 拿到也没法改。
    """
    if shutil.which("iverilog") is None:
        return None  # 环境缺失交给外层判卷报错，不在这里误判语法
    proc = subprocess.run(
        ["iverilog", "-g2012", "-t", "null", str(rtl_path)],
        capture_output=True, text=True)
    if proc.returncode == 0:
        return None
    text = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()
    return text or "iverilog 预编译失败（无输出）"


YOSYS_LOCAL = REPO_ROOT / "tools" / "yosys" / "bin" / "yosys.exe"
# -Wall 里与代码质量无关的环境性警告，不算 lint 关问题
LINT_BENIGN = re.compile(r"warning: (timescale|macro |unknown module|no explicit)")


def _yosys_bin() -> str | None:
    found = shutil.which("yosys")
    if found:
        return found
    return str(YOSYS_LOCAL) if YOSYS_LOCAL.exists() else None


def _lint_gate(rtl_path: Path) -> dict:
    """lint 关：iverilog -Wall 静态警告（位宽/隐式线网/敏感表等）。"""
    if shutil.which("iverilog") is None:
        return {"ok": None, "skipped": True, "detail": "iverilog 缺失，lint 关跳过"}
    proc = subprocess.run(["iverilog", "-g2012", "-Wall", "-t", "null", str(rtl_path)],
                          capture_output=True, text=True, timeout=60)
    warns = [ln.strip() for ln in (proc.stderr or "").splitlines()
             if "warning:" in ln and not LINT_BENIGN.search(ln)]
    ok = proc.returncode == 0 and not warns
    return {"ok": ok, "skipped": False,
            "detail": "\n".join(warns[:6]) or ("无静态警告" if ok else "编译错误"),
            "issues": warns[:6]}


def _synth_gate(rtl_path: Path, top: str, build_dir: Path) -> dict:
    """综合关：yosys synth + check；latch 推断/多驱动等直接判负。"""
    yosys = _yosys_bin()
    if yosys is None:
        return {"ok": None, "skipped": True, "detail": "yosys 未安装，综合关跳过"}
    src = str(rtl_path).replace("\\", "/")
    script = f"read_verilog -sv {src}; synth -top {top}; check -assert; stat"
    try:
        # cwd 指到 build_dir：yosys-abc 会在 cwd 写 abc.history，别污染仓库根
        proc = subprocess.run([yosys, "-p", script], capture_output=True,
                              text=True, timeout=90, cwd=str(build_dir))
    except subprocess.TimeoutExpired:
        return {"ok": False, "skipped": False, "detail": "综合超过 90s 被 kill",
                "issues": ["综合超时"]}
    log = (proc.stdout or "") + (proc.stderr or "")
    bad = [ln.strip() for ln in log.splitlines()
           if "Latch inferred" in ln or "ERROR:" in ln]
    ok = proc.returncode == 0 and not bad
    if bad:
        detail = bad[0]
    elif proc.returncode != 0:
        detail = f"综合退出码 {proc.returncode}（日志无 ERROR 行）"
    else:
        m = re.search(r"Number of cells:\s+(\d+)", log)
        detail = f"综合通过（{m.group(1)} cells）" if m else "综合通过"
    return {"ok": ok, "skipped": False, "detail": detail, "issues": bad[:4]}


def _judge_once(task_dir: Path, rtl_path: Path, build_dir: Path) -> dict:
    """子进程内执行：build + test + 解析，返回可 JSON 化的 dict。"""
    try:
        from cocotb_tools.runner import get_runner  # cocotb >= 2.1
    except ImportError:  # cocotb <= 2.0
        from cocotb.runner import get_runner

    # 顶层模块名由 task.json 提供，缺省兼容 t01 的 counter4
    top = "counter4"
    cfg_file = task_dir / "task.json"
    if cfg_file.exists():
        top = json.loads(cfg_file.read_text(encoding="utf-8")).get("top", top)

    pre = _precheck_compile(rtl_path)
    if pre:
        first = next((ln for ln in pre.splitlines() if ln.startswith("error:")),
                     pre.splitlines()[0])
        return {
            "ok": False,
            "compiled": False,
            "passed": 0,
            "failed": 0,
            "failures": [first, f"[iverilog 编译失败]\n{pre}"],
            "vcd": None,
            "gates": {"compile": {"ok": False, "skipped": False, "detail": first},
                      **{g: {"ok": None, "skipped": True, "detail": "编译失败，后续关跳过"}
                         for g in ("lint", "sim", "synth")}},
        }

    build_log = build_dir / "build.log"
    runner = get_runner("icarus")
    try:
        runner.build(
            verilog_sources=[str(rtl_path)],
            hdl_toplevel=top,
            always=True,
            build_dir=str(build_dir),
            timescale=("1ns", "1ps"),  # iverilog 默认精度 1s，cocotb 的 ns 级 Clock 需要它
            waves=True,
            log_file=str(build_log),  # 不指定则 iverilog 的诊断被吞进黑洞
        )
    except BaseException as e:  # runner 编译失败抛 RuntimeError/SystemExit
        report = _compile_report(build_log, e)
        return {
            "ok": False,
            "compiled": False,
            "passed": 0,
            "failed": 0,
            "failures": [report.splitlines()[0], report],
            "vcd": None,
            "gates": {"compile": {"ok": False, "skipped": False,
                                  "detail": report.splitlines()[0]},
                      **{g: {"ok": None, "skipped": True, "detail": "编译失败，后续关跳过"}
                         for g in ("lint", "sim", "synth")}},
        }

    lint = _lint_gate(rtl_path)
    synth = _synth_gate(rtl_path, top, build_dir)
    gates = {
        "compile": {"ok": True, "skipped": False, "detail": "iverilog 编译通过"},
        "lint": lint,
        "synth": synth,
    }
    static = [f"[lint] {w}" for w in lint.get("issues", [])] + \
             [f"[synth] {w}" for w in synth.get("issues", [])]

    test_log = build_dir / "test.log"
    try:
        results = runner.test(
            hdl_toplevel=top,
            test_module="tb_cocotb",
            build_dir=str(build_dir),
            test_dir=str(task_dir),  # tb_cocotb.py 所在目录，vvp 需要能 import 它
            waves=True,  # 导出波形作仿真证据
            log_file=str(test_log),
        )
    except TypeError:  # 旧版 runner 无 test_dir/waves/log_file 参数
        results = runner.test(hdl_toplevel=top, test_module="tb_cocotb",
                              build_dir=str(build_dir))
    except BaseException as e:  # 仿真期崩了（$stop / 缺端口 / vvp 起不来）
        detail = _read_log(test_log) or f"{type(e).__name__}: {e}"
        gates["sim"] = {"ok": False, "skipped": False, "detail": "仿真器异常终止"}
        return {
            "ok": False,
            "compiled": True,
            "passed": 0,
            "failed": 0,
            "failures": [f"[仿真器异常终止] {str(e)}", detail] + static,
            "vcd": None,
            "gates": gates,
        }

    xml_path = Path(results) if results else build_dir / "results.xml"
    passed, failed, failures, passes = _parse_results_xml(xml_path)

    vcd = None
    for root in (build_dir, task_dir, Path.cwd()):
        for pattern in ("*.vcd", "*.fst"):
            hits = sorted(root.glob(pattern))
            if hits:
                vcd = str(hits[0])
                break
        if vcd:
            break

    sim_ok = failed == 0 and passed > 0
    gates["sim"] = {"ok": sim_ok, "skipped": False,
                    "detail": f"{passed} 过 / {failed} 败"}
    ok = sim_ok and all(g["ok"] for g in (lint, synth) if not g["skipped"])
    return {
        "ok": ok,
        "compiled": True,
        "passed": passed,
        "failed": failed,
        "failures": failures + static,
        "passes": passes,
        "vcd": vcd,
        "gates": gates,
    }


def _redact(text: str, rtl_path: Path | None = None) -> str:
    """判卷文本统一抹掉本机路径：候选文件写成 candidate.v，仓库根写成 <repo>。

    cocotb 的 `(at C:\\...)`、iverilog 诊断、yosys 的 $proc 名都会带上被判定文件的绝对
    路径——注入样本的文件名里写着 bug 名，留着它既泄漏本机目录，又让根因规则抄到答案。
    """
    if not text:
        return text
    keys: set[tuple[str, str]] = set()
    if rtl_path is not None:
        p = Path(rtl_path)
        for form in {str(p), str(p.resolve()), p.name}:
            keys.add((form.replace("\\", "/"), "candidate.v"))
            keys.add((form, "candidate.v"))
    keys.add((str(REPO_ROOT).replace("\\", "/"), "<repo>"))
    keys.add((str(REPO_ROOT), "<repo>"))
    out = text
    for find, sub in sorted(keys, key=lambda kv: -len(kv[0])):
        if find:
            out = out.replace(find, sub)
    return out


def _redact_result(data: dict, rtl_path: Path) -> dict:
    """判卷结果落盘前统一脱敏：失败文本、日志尾巴、四关 detail、波形路径转仓库相对。"""
    data["failures"] = [_redact(f, rtl_path) for f in data.get("failures") or []]
    data["log_tail"] = _redact(data.get("log_tail") or "", rtl_path)
    for gate in (data.get("gates") or {}).values():
        if not isinstance(gate, dict):
            continue
        for k, v in list(gate.items()):        # detail / issues / 其它文本字段
            if isinstance(v, str):
                gate[k] = _redact(v, rtl_path)
            elif isinstance(v, list):
                gate[k] = [_redact(x, rtl_path) if isinstance(x, str) else x for x in v]
    if data.get("vcd"):
        try:
            data["vcd"] = str(Path(data["vcd"]).resolve().relative_to(REPO_ROOT))
        except ValueError:
            pass
    return data


def _child_main(argv: list[str]) -> None:
    """子进程入口：跑判卷并把结果写进 sim_build/judge_result.json。"""
    task_dir = Path(argv[1]).resolve()
    rtl_path = Path(argv[2]).resolve() if len(argv) > 2 else task_dir / "golden.v"
    build_dir = task_dir / "sim_build"
    build_dir.mkdir(parents=True, exist_ok=True)
    try:
        data = _redact_result(_judge_once(task_dir, rtl_path, build_dir), rtl_path)
        data["duration_s"] = 0.0  # 由父进程统一计时
    except BaseException as e:  # 环境级崩溃（缺 iverilog / 缺 cocotb / 路径问题）
        data = {
            "ok": False,
            "compiled": False,
            "passed": 0,
            "failed": 0,
            "failures": [f"judge crashed: {type(e).__name__}: {e}"],
            "vcd": None,
            "duration_s": 0.0,
        }
    (build_dir / "judge_result.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    if rtl_path == (task_dir / "golden.v").resolve():
        # golden 存证单独留一份：学生提交/注入样本判卷会覆盖 judge_result.json，
        # 首屏证据带要展示的是参考实现的绿色基线，不能被覆盖掉。
        (build_dir / "judge_result_golden.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def run_judge(task_dir: Path | str, rtl_file: str | None = None,
              timeout_s: int = HARD_TIMEOUT_S) -> JudgeResult:
    """对外判卷接口：子进程隔离 + 硬超时击杀。

    task_dir: 题目目录（含 tb_cocotb.py）；rtl_file: 待判 RTL，默认 golden.v。
    """
    task_dir = Path(task_dir).resolve()
    cmd = [sys.executable, "-m", "core.judge", str(task_dir)]
    if rtl_file:
        cmd.append(str(rtl_file))
    t0 = time.monotonic()
    timed_out = False
    try:
        proc = subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True,
                              text=True, timeout=timeout_s)
        log_tail = "\n".join((proc.stdout or "").splitlines()[-15:])
        if proc.returncode != 0:
            log_tail += "\n" + "\n".join((proc.stderr or "").splitlines()[-15:])
    except subprocess.TimeoutExpired:
        timed_out = True
        log_tail = f"超时击杀：仿真超过 {timeout_s}s 被 kill（疑似死循环/锁死）"
    duration = time.monotonic() - t0

    result_file = task_dir / "sim_build" / "judge_result.json"
    if timed_out:
        return JudgeResult(ok=False, compiled=True, failures=["TIMEOUT"],
                           vcd=None, duration_s=duration, log_tail=log_tail)
    if result_file.exists():
        data = json.loads(result_file.read_text(encoding="utf-8"))
        data["duration_s"] = duration
        data["log_tail"] = log_tail
        return JudgeResult(**data)
    # 子进程早期崩溃（环境缺失等）：没写出结果文件
    return JudgeResult(ok=False, compiled=False, failures=["judge crashed early"],
                       duration_s=duration, log_tail=log_tail)


MISMATCH_RE = re.compile(r"Mismatches:\s*(\d+)\s+in\s+(\d+)\s+samples")


def run_judge_vtb(rtl_code: str, tb_code: str, top: str = "top_module",
                  timeout_s: int = HARD_TIMEOUT_S,
                  work_dir: Path | str | None = None) -> JudgeResult:
    """VerilogEval 式原生 Verilog tb 判卷（对外入口，结果统一脱敏后返回）。"""
    work = Path(work_dir) if work_dir else REPO_ROOT / "reports" / "vtb_build"
    res = _run_judge_vtb(rtl_code, tb_code, top, timeout_s, work)
    return JudgeResult(**_redact_result(asdict(res), work / "candidate.v"))


def _run_judge_vtb(rtl_code: str, tb_code: str, top: str = "top_module",
                   timeout_s: int = HARD_TIMEOUT_S,
                   work: Path = None) -> JudgeResult:
    """VerilogEval 式原生 Verilog tb 判卷：iverilog 编译组合体 + vvp 跑，
    解析 tb 打印的 `Mismatches: E in N samples` 行（全 0 才过）。

    四关语义与 cocotb 路径一致：compile/lint/synth 作用于候选代码单体，
    sim 关作用于 候选+tb 组合体；静态关问题以 [lint]/[synth] 前缀进 failures。
    """
    work.mkdir(parents=True, exist_ok=True)
    rtl = work / "candidate.v"
    rtl.write_text(rtl_code, encoding="utf-8")
    combined = work / "combined.v"
    combined.write_text(rtl_code + "\n" + tb_code, encoding="utf-8")
    t0 = time.monotonic()
    gates: dict = {}

    pre = _precheck_compile(rtl)
    gates["compile"] = {"ok": pre is None, "skipped": False,
                        "detail": pre or "编译通过"}
    if pre is not None:
        return JudgeResult(ok=False, compiled=False, failures=[pre],
                           duration_s=time.monotonic() - t0, log_tail=pre,
                           gates=gates)
    gates["lint"] = _lint_gate(rtl)
    gates["synth"] = _synth_gate(rtl, top, work)

    failures: list[str] = []
    for key, prefix in (("lint", "[lint] "), ("synth", "[synth] ")):
        g = gates[key]
        if not g.get("skipped") and not g["ok"]:
            failures.append(prefix + (g.get("detail") or "静态关未过"))

    exe = work / "sim.vvp"
    cp = subprocess.run(["iverilog", "-g2012", "-o", str(exe), str(combined)],
                        capture_output=True, text=True, timeout=60)
    if cp.returncode != 0:
        gates["sim"] = {"ok": False, "skipped": False, "detail": "tb 组合体编译失败"}
        failures.append("[vtb] tb 组合体编译失败：" + (cp.stderr or "")[:300])
        return JudgeResult(ok=False, compiled=True, failed=len(failures),
                           failures=failures, duration_s=time.monotonic() - t0,
                           log_tail=(cp.stderr or "")[-800:], gates=gates)
    try:
        proc = subprocess.run(["vvp", str(exe)], capture_output=True,
                              text=True, timeout=timeout_s)
        out = (proc.stdout or "") + (proc.stderr or "")
    except subprocess.TimeoutExpired:
        gates["sim"] = {"ok": False, "skipped": False, "detail": "超时击杀"}
        failures.append(f"超时击杀：vvp 超过 {timeout_s}s 被 kill")
        return JudgeResult(ok=False, compiled=True, failed=len(failures),
                           failures=failures, duration_s=time.monotonic() - t0,
                           gates=gates)
    ms = MISMATCH_RE.findall(out)
    if not ms:
        sim_ok = False
        gates["sim"] = {"ok": False, "skipped": False,
                        "detail": "tb 输出无 Mismatches 统计行"}
        failures.append("[vtb] tb 输出无 Mismatches 统计行（tb 结构异常或早崩）")
        passed = failed = 0
    else:
        errs = sum(int(a) for a, _ in ms)
        samples = sum(int(b) for _, b in ms)
        sim_ok = errs == 0
        gates["sim"] = {"ok": sim_ok, "skipped": False,
                        "detail": f"Mismatches {errs} / {samples} samples"}
        passed, failed = (1, 0) if sim_ok else (0, 1)
        if not sim_ok:
            failures.append(f"VerilogEval tb：Mismatches {errs} / {samples} samples")
    static_bad = sum(1 for f in failures if f.startswith(("[lint]", "[synth]")))
    return JudgeResult(ok=sim_ok and static_bad == 0, compiled=True,
                       passed=passed, failed=failed + static_bad,
                       failures=failures,
                       passes=["vtb_mismatches_zero"] if sim_ok else [],
                       duration_s=time.monotonic() - t0,
                       log_tail=out[-1200:], gates=gates)


if __name__ == "__main__":
    _child_main(sys.argv)
