"""scripts/make_dist.py — 打「一键安装包」（V0.5）

产出一个 zip：解压后双击 install.bat（六步环境自检）→ 双击 启动网页版.bat 上界面。
题库、判卷器、错题本资产、自带 yosys 全都在包里，收件人不需要联网装综合工具。

排除项是硬要求，不是整洁偏好：
    .env            —— 真 API key 只留本机，绝不进包
    sim_build/ runs/ __pycache__/ *.vcd vtb_build/ —— 编译产物、会话记录、波形缓存
写完后包内做两条自检：必备入口文件齐全、包里没有任何 .env。

用法：
    python scripts/make_dist.py                 # → dist/Spec2Board-v0.5.zip
    python scripts/make_dist.py --no-yosys      # 瘦身包（收件人自己装 yosys）
"""
from __future__ import annotations

import argparse
import sys
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
VERSION = "0.5"
OUT_DIR = REPO_ROOT / "dist"

# 目录名黑名单：任意层级命中即整棵跳过
SKIP_DIRS = {"sim_build", "runs", "__pycache__", ".git", ".venv", "venv",
             "node_modules", "dist", "vtb_build", ".pytest_cache", ".idea"}
# 文件名黑名单（含扩展名规则见 SKIP_SUFFIXES）
SKIP_FILES = {".env", ".env.example.local", "wave.vcd"}
SKIP_SUFFIXES = (".vcd", ".fst", ".pyc", ".log", ".bak")
# 必须打进包里的入口与资产，缺一即判失败
MUST_HAVE = ["install.bat", "install.py", "启动网页版.bat", "requirements.txt",
             "README.md", "app/streamlit_app.py", "core/judge.py", "core/loop.py",
             "core/feedback.py", "core/retrieval.py", "core/taxonomy.py",
             "eval/run_bench.py", "eval/pass_at_k.py", "eval/verilog_eval.py",
             "eval/inject_bugs.py", "reports/failure_samples.json",
             "reports/repair_pairs.jsonl", "data/verilog_eval_human.parquet",
             "LICENSE"]


def included(rel: Path, no_yosys: bool) -> bool:
    if any(part in SKIP_DIRS for part in rel.parts[:-1]):
        # 唯一例外：golden 四关存证随包发布，新机器首屏就能看到绿色基线证据
        if not (rel.name == "judge_result_golden.json" and rel.parts[-2] == "sim_build"):
            return False
    if rel.name in SKIP_FILES or rel.suffix in SKIP_SUFFIXES:
        return False
    if rel.parts and rel.parts[0] == "tasks" and len(rel.parts) > 1:
        return rel.parts[-1] in {"golden.v", "tb_cocotb.py", "spec.md", "task.json",
                                 "judge_result_golden.json"}
    if no_yosys and rel.parts and rel.parts[0] == "tools":
        return False
    if rel.parts and rel.parts[0] == "reports":
        # 只带资产（样本/配对/跑分），不带临时输出、历史快照与单题调试存档
        return (rel.suffix in {".json", ".jsonl", ".v"} and "bench_20" not in rel.name
                and not rel.name.startswith("once_"))
    if rel.parts and rel.parts[0] == "data":
        return rel.suffix == ".parquet"
    return True


def build(out: Path | None = None, no_yosys: bool = False) -> Path:
    suffix = "-lite" if no_yosys else ""
    out = out or OUT_DIR / f"Spec2Board-v{VERSION}{suffix}.zip"
    out.parent.mkdir(parents=True, exist_ok=True)
    names: list[str] = []
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in sorted(REPO_ROOT.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(REPO_ROOT)
            if not included(rel, no_yosys):
                continue
            zf.write(path, Path(out.stem) / rel.as_posix())
            names.append(rel.as_posix())

    # 自检 1：必备文件一个都不能少
    got = set(names)
    missing = [m for m in MUST_HAVE if m not in got]
    # 自检 1b：每题的 golden 都要带四关存证，否则收件人首屏看不到绿色基线
    missing_ev = [(rel.relative_to(REPO_ROOT) / "sim_build" / "judge_result_golden.json"
                   ).as_posix()
                  for rel in (REPO_ROOT / "tasks").iterdir()
                  if (rel / "golden.v").exists()
                  and f"{(rel.relative_to(REPO_ROOT)).as_posix()}/sim_build/judge_result_golden.json"
                  not in got]
    # 自检 2：隐私红线——包里不能出现任何 .env / key 文件
    leaked = [n for n in names if Path(n).name in {".env"} or n.endswith(".key")]
    # 自检 2b：文本资产里不能残留本机仓库路径（判卷文本已统一脱敏成 candidate.v/<repo>）
    local_forms = {str(REPO_ROOT), str(REPO_ROOT).replace("\\", "/")}
    with_local_path = [n for n in names
                       if n.endswith((".json", ".jsonl", ".md", ".py", ".v"))
                       and any(f in (REPO_ROOT / n).read_text(encoding="utf-8", errors="ignore")
                               for f in local_forms)]
    if missing:
        sys.exit("缺少必备文件，包不可用：" + ", ".join(missing))
    if missing_ev:
        sys.exit("golden 四关存证缺失，先跑 python -m eval.golden_evidence："
                 + ", ".join(missing_ev))
    if with_local_path:
        sys.exit("文本资产残留本机路径，公开会泄漏目录结构：" + ", ".join(with_local_path[:6]))
    if leaked:
        out.unlink(missing_ok=True)
        sys.exit("检测到敏感文件已进入安装包，已销毁该包：" + ", ".join(leaked))
    if not names:
        sys.exit("没有打包任何文件，检查排除规则")
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="生成 Spec2Board 一键安装包")
    ap.add_argument("--out", default=None)
    ap.add_argument("--no-yosys", action="store_true",
                    help="不打入自带 yosys（体积从 ~35MB 降到 ~1MB，综合关需收件人自装）")
    args = ap.parse_args()

    out = build(Path(args.out) if args.out else None, args.no_yosys)
    with zipfile.ZipFile(out) as zf:
        names = zf.namelist()
    top: dict[str, int] = {}
    for n in names:
        parts = Path(n).parts
        key = parts[1] if len(parts) > 2 else "（根目录）"
        top[key] = top.get(key, 0) + 1
    size_mb = out.stat().st_size / 1024 / 1024
    print(f"打包完成：{out}")
    print(f"  文件数 {len(names)} · 体积 {size_mb:.1f} MB"
          f"{'（不含自带 yosys）' if args.no_yosys else ''}")
    for k, v in sorted(top.items(), key=lambda kv: -kv[1]):
        print(f"  {v:>4} 个 · {k}")
    print(f"\n收件人用法：解压 → 双击 install.bat（自检 + 装依赖）→ 双击 启动网页版.bat")
    if not args.no_yosys:
        print("已带 yosys：综合关开箱即用；若只想要轻量包，加 --no-yosys 重新打。")


if __name__ == "__main__":
    main()
