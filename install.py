"""install.py — 一键安装与环境自检（V0.5）

双击 install.bat 或 python install.py，六步走完即认为环境就绪：
  1. Python 版本检查（>=3.10，cocotb 2.x 要求）
  2. pip 安装 requirements.txt（--skip-pip 可跳过）
  3. iverilog 探测（PATH 或常见安装位置，找到即自动临时加入 PATH）
  4. yosys 探测（仓库自带 tools/yosys，缺失时综合关会诚实跳过）
  5. 冒烟测试：t01 走四关判卷，必须全过
  6. 生成 .env 模板 + 就绪总结
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
IVERILOG_HINTS = [
    r"C:\iverilog\bin",
    r"C:\Program Files\iverilog\bin",
    r"C:\Program Files (x86)\iverilog\bin",
]
OK, BAD, WARN = "  OK ", " FAIL", " WARN"


def step(n: int, title: str) -> None:
    print(f"\n[{n}/6] {title}")


def main() -> int:
    skip_pip = "--skip-pip" in sys.argv
    results: list[tuple[str, str, str]] = []  # (状态, 项目, 说明)

    step(1, "Python 版本")
    v = sys.version_info
    if v >= (3, 10):
        print(f"{OK}  Python {v.major}.{v.minor}.{v.micro}")
        results.append((OK, "Python", f"{v.major}.{v.minor}.{v.micro}"))
    else:
        print(f"{BAD} 需要 >=3.10，当前 {v.major}.{v.minor}")
        results.append((BAD, "Python", f"{v.major}.{v.minor} 过旧"))
        return _summary(results)

    step(2, "pip 依赖（cocotb/streamlit/openai/python-dotenv）")
    if skip_pip:
        print(f"{WARN} 按要求跳过")
        results.append((WARN, "pip 依赖", "已跳过，未验证"))
    else:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "-q",
                            "-r", str(ROOT / "requirements.txt")])
        if r.returncode == 0:
            print(f"{OK}  依赖已就绪")
            results.append((OK, "pip 依赖", "已安装"))
        else:
            print(f"{BAD} pip 安装失败，检查网络后重试")
            results.append((BAD, "pip 依赖", "安装失败"))
            return _summary(results)

    step(3, "iverilog（仿真判卷引擎）")
    iv = shutil.which("iverilog")
    iv_dir = Path(iv).parent if iv else None
    note = "已在 PATH"
    if iv_dir is None:
        for hint in IVERILOG_HINTS:
            if (Path(hint) / "iverilog.exe").exists():
                iv_dir = Path(hint)
                note = "不在 PATH，已临时加入本次运行"
                os.environ["PATH"] = str(iv_dir) + os.pathsep + os.environ["PATH"]
                break
    if iv_dir is not None:
        print(f"{OK}  {iv_dir}（{note}）")
        results.append((OK, "iverilog", str(iv_dir)))
    else:
        print(f"{BAD} 未找到。请安装 Windows 版并加入 PATH")
        results.append((BAD, "iverilog", "未找到，判卷无法运行"))

    step(4, "yosys（综合关，仓库自带）")
    ys = ROOT / "tools" / "yosys" / "bin" / "yosys.exe"
    if ys.exists():
        print(f"{OK}  {ys}")
        results.append((OK, "yosys", "自带版本就绪"))
    else:
        print(f"{WARN} 未找到，判卷时综合关将诚实跳过（不影响其余三关）")
        results.append((WARN, "yosys", "缺失，综合关跳过"))

    step(5, "冒烟测试：t01_counter4 四关判卷")
    if iv_dir is None:
        print(f"{WARN} 跳过（没有 iverilog）")
        results.append((WARN, "冒烟测试", "缺 iverilog 未执行"))
    else:
        sys.path.insert(0, str(ROOT))
        from core.judge import run_judge  # noqa: E402
        res = run_judge(ROOT / "tasks" / "t01_counter4")
        if res.ok:
            print(f"{OK}  {res.passed}/{res.passed + res.failed} 用例通过，"
                  f"用时 {res.duration_s:.1f}s")
            results.append((OK, "冒烟测试", f"t01 判卷 {res.passed}/{res.passed + res.failed}"))
        else:
            print(f"{BAD} 未通过：{res.failures[:1]}")
            results.append((BAD, "冒烟测试", "t01 未通过，查 tasks/t01_counter4/sim_build"))

    step(6, "API key 配置（DeepSeek）")
    env_file = ROOT / ".env"
    if env_file.exists() and "DEEPSEEK_API_KEY=sk-" in env_file.read_text(encoding="utf-8"):
        print(f"{OK}  .env 已配置 key")
        results.append((OK, ".env", "key 已配置"))
    else:
        if not env_file.exists():
            env_file.write_text("# DeepSeek API key（sk- 开头），也可在 Web UI 侧边栏填\n"
                                "DEEPSEEK_API_KEY=\n", encoding="utf-8")
            print(f"{WARN} 已生成 .env 模板，key 留空——Web UI 侧边栏填入即可")
        else:
            print(f"{WARN} .env 存在但 key 未填——Web UI 侧边栏填入即可")
        results.append((WARN, ".env", "key 未填，真模型跑分/闭环不可用（判卷不受影响）"))

    return _summary(results)


def _summary(results: list[tuple[str, str, str]]) -> int:
    print("\n" + "=" * 62)
    print(" 环境就绪总结")
    print("=" * 62)
    fail = 0
    for status, item, note in results:
        if status == BAD:
            fail += 1
        print(f"{status}  {item:<12} {note}")
    print("-" * 62)
    if fail:
        print(f"{fail} 项未就绪：修好后重跑 python install.py")
        return 1
    print("全部就绪。启动方式：双击 启动网页版.bat（或 streamlit run app/streamlit_app.py）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
