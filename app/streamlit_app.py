"""app/streamlit_app.py — Spec2Board Web UI（V0.5 · 15 题库 + 外部基准 + pass@k）

① 闭环生产：中文规格 → LLM 生成（best-of-k）→ 沙箱判卷 → 根因错题本 → 修复
② 陪练判卷：学生 RTL 走同一套判卷器 + 判卷协议公开 + 行号级代码定位
③ 根因看板：60 个真实注入样本 · 根因命中率 · 定位命中率 · 专家指导库 · 修复配对语料
④ 对比实验：raw / root_cause / guided / repair 四臂 A/B/C/D，pass@1 + 修复轮数 + 反馈信息量

整合来源：AutoChip（best-of-k 树搜索）、RTLFixer（专家指导检索 + 反馈风格开关）、
VerilogCoder（信号级行号回溯）、CraftRTL（错误注入造修复配对数据）、
RTLLM/VerilogEval（跑分协议）、AutoBench（testbench 即判卷协议）。

API key 只存本机 .env（已 gitignore）。②③④ 均可离线运行（④ 用桩模型干跑）。
"""
from __future__ import annotations

import csv
import html
import io
import json
import os
import re
import sys
import time
import urllib.request
import uuid
from contextlib import nullcontext
from dataclasses import asdict
from pathlib import Path

import pandas as pd
import streamlit as st
from dotenv import set_key

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.feedback import RULES, STYLES, analyze, build_feedback  # noqa: E402
from core.judge import JudgeResult, run_judge  # noqa: E402
from core.knowledge import GUIDANCE  # noqa: E402
from core.llm_client import load_config  # noqa: E402
from core.loop import run_loop  # noqa: E402
from core.profile import aggregate, record_failure  # noqa: E402
from core.taxonomy import CATEGORIES  # noqa: E402
from core.trace import trace_all  # noqa: E402
from eval.pass_at_k import build_payload, collect_samples  # noqa: E402
from eval.run_bench import run_cell, summary  # noqa: E402
from eval.stub import stub_model  # noqa: E402

st.set_page_config(page_title="Spec2Board · AI 硬件原型工具", page_icon="⚡",
                   layout="wide", initial_sidebar_state="expanded")

# ---------- 调色板：深空蓝底 + 青/紫主色 + 琥珀/酸绿/品红语义色 ----------
CSS = """
<style>
:root{
  --bg:#070b14; --surface:#0d1424; --surface2:#111a2e; --line:rgba(0,229,255,.16);
  --cyan:#00e5ff; --violet:#7c4dff; --magenta:#ff3b8d; --amber:#ffb020;
  --green:#22e58c; --red:#ff3b6b; --blue:#4aa3ff;
  --text:#e6edf7; --muted:#8ba0bb;
}
[data-testid="stApp"], .stApp, body{
  background:
    radial-gradient(1100px 520px at 82% -8%, rgba(124,77,255,.16), transparent 60%),
    radial-gradient(900px 480px at 8% 4%, rgba(0,229,255,.10), transparent 62%),
    var(--bg) !important;
  color:var(--text) !important; color-scheme:dark;
}
[data-testid="stHeader"]{background:transparent !important;}
[data-testid="stSidebar"]{
  background:linear-gradient(180deg,#0b1120 0%,#0a0f1c 100%) !important;
  border-right:1px solid var(--line);
}
[data-testid="stSidebar"] *{color-scheme:dark;}
.block-container{padding-top:2.2rem; max-width:1500px;}

/* 滚动条走本主题的青紫渐变，不留浏览器默认灰 */
*::-webkit-scrollbar{width:10px;height:10px}
*::-webkit-scrollbar-track{background:#080d18}
*::-webkit-scrollbar-thumb{
  background:linear-gradient(180deg,rgba(0,229,255,.55),rgba(124,77,255,.55));
  border-radius:8px;border:2px solid #080d18}
*::-webkit-scrollbar-thumb:hover{background:linear-gradient(180deg,var(--cyan),var(--violet))}

[data-testid="stTextInput"] input,[data-testid="stTextArea"] textarea,
[data-testid="stNumberInput"] input{
  background:var(--surface2) !important;color:var(--text) !important;
  border:1px solid rgba(0,229,255,.22) !important;border-radius:8px}
[data-testid="stTextInput"] input:focus,[data-testid="stTextArea"] textarea:focus{
  border-color:var(--cyan) !important;box-shadow:0 0 0 3px rgba(0,229,255,.12)}
[data-baseweb="select"] > div{background-color:var(--surface2) !important;
  border-color:rgba(0,229,255,.22) !important;color:var(--text) !important}
.react-aria-ComboBox > div{background:var(--surface2) !important;
  border:1px solid rgba(0,229,255,.22) !important}
.react-aria-ComboBox input{background:transparent !important;color:var(--text) !important}
.react-aria-ComboBox button{color:#9feaf9 !important}
[role="listbox"],.react-aria-Popover{background:var(--surface2) !important;
  border:1px solid rgba(0,229,255,.3) !important}
[role="option"]{color:var(--text) !important;background:var(--surface2) !important}
[role="option"]:hover,[role="option"][aria-selected="true"]{
  background:rgba(0,229,255,.12) !important;color:var(--cyan) !important}
[data-baseweb="radio"] > div{border-color:rgba(0,229,255,.7) !important}
[data-baseweb="radio"] svg{fill:var(--cyan) !important}
[data-testid="stSlider"] [role="slider"]{background:var(--cyan) !important;
  box-shadow:0 0 10px rgba(0,229,255,.6)}
[data-testid="stSlider"] div[data-baseweb="slider"] > div > div{background:var(--cyan) !important}
[data-testid="stMultiSelect"] [data-tag]{background:rgba(0,229,255,.10) !important;
  border:1px solid rgba(0,229,255,.40) !important;border-radius:6px !important;
  transition:background .15s ease,border-color .15s ease}
[data-testid="stMultiSelect"] [data-tag]:hover{background:rgba(0,229,255,.20) !important;
  border-color:var(--cyan) !important}
[data-testid="stMultiSelect"] [data-tag] span{color:#bfefff !important}
[data-testid="stMultiSelect"] [data-tag] button{color:#7fd8ea !important}
[data-testid="stMultiSelect"] [data-tag] button:hover{color:#fff !important}

.stApp p,.stApp li,.stApp td,.stApp th,.stApp strong{color:#dbe4f0 !important}
.stApp label,[data-testid="stCaptionContainer"],.stApp small{color:var(--muted) !important}
[data-testid="stMetricLabel"],[data-testid="stMetricValue"]{color:#eef3fa !important}
[data-testid="stMetricValue"]{font-family:Consolas,monospace}
[data-testid="stHelp"]{color:#9fb3cc !important}
[data-testid="stExpander"]{background:rgba(13,20,36,.6) !important;
  border:1px solid var(--line) !important;border-radius:10px}
[data-testid="stExpander"] summary{color:#cfe0f2 !important}
[data-testid="stFileUploaderDropzone"]{background:var(--surface2) !important;
  border:1px dashed rgba(0,229,255,.35) !important}
[data-testid="stStatusWidget"],[data-testid="stStatus"]{
  background:rgba(13,20,36,.75) !important;border:1px solid var(--line) !important}
[data-testid="stDataFrame"]{border:1px solid var(--line);border-radius:10px}
[data-testid="stAlert"]{border-radius:10px}
code{color:#9feaf9 !important;background:rgba(0,229,255,.08) !important}
pre{background:#050810 !important;border:1px solid rgba(0,229,255,.14);border-radius:10px}
hr{border-color:var(--line) !important}

h1,h2,h3,h4{font-family:"Cascadia Code",Consolas,monospace !important}
h1{background:linear-gradient(90deg,var(--cyan) 0%,var(--violet) 55%,var(--magenta) 100%);
  -webkit-background-clip:text;-webkit-text-fill-color:transparent;letter-spacing:4px}
h2,h3{color:#eef3fa !important}
[data-testid="stTabs"] [data-baseweb="tab"]{color:#8aa0b8 !important;font-weight:600}
[data-testid="stTabs"] [data-baseweb="tab"][aria-selected="true"]{color:var(--cyan) !important}
[data-testid="stTabs"] [data-baseweb="tab-highlight"]{background:var(--cyan) !important}
[data-testid="stBaseButton-secondary"],[data-testid="stFormSubmitButton"] > button{
  background:rgba(17,24,39,.9) !important;color:var(--text) !important;
  border:1px solid rgba(0,229,255,.3) !important}
.stButton > button[kind="primary"]{
  border:1px solid rgba(0,229,255,.6);
  background:linear-gradient(180deg,rgba(0,229,255,.18),rgba(124,77,255,.10));
  color:#eafaff;box-shadow:0 0 16px rgba(0,229,255,.22);letter-spacing:2px;font-weight:700}
.stButton > button[kind="primary"]:hover{border-color:var(--cyan);
  box-shadow:0 0 26px rgba(0,229,255,.5)}
.stButton > button:disabled{opacity:.4 !important;box-shadow:none !important}
.stDownloadButton > button{border:1px solid rgba(124,77,255,.45) !important;
  color:#d9ccff !important;background:rgba(124,77,255,.10) !important}

.sb-badge{display:inline-block;font-family:Consolas,monospace;font-size:12px;
  color:var(--cyan);border:1px solid rgba(0,229,255,.45);border-radius:999px;
  padding:3px 12px;letter-spacing:1px;white-space:nowrap}
.sb-chip{display:inline-block;font:600 12px/1.5 Consolas,monospace;padding:3px 9px;
  border-radius:6px;letter-spacing:.4px;margin:2px 4px 2px 0}
.sb-pass{color:var(--green);background:rgba(34,229,140,.10);border:1px solid rgba(34,229,140,.42)}
.sb-fail{color:#ff7a9c;background:rgba(255,59,107,.10);border:1px solid rgba(255,59,107,.45)}
.sb-warn{color:var(--amber);background:rgba(255,176,32,.10);border:1px solid rgba(255,176,32,.42)}
.sb-info{color:var(--blue);background:rgba(74,163,255,.10);border:1px solid rgba(74,163,255,.42)}
.sb-tag{color:#c9b6ff;background:rgba(124,77,255,.12);border:1px solid rgba(124,77,255,.45)}
.sb-term{font-family:Consolas,monospace;font-size:13px;background:#050810;
  border:1px solid rgba(0,229,255,.18);border-radius:8px;padding:12px 14px;
  color:#9feaf9;white-space:pre-wrap;line-height:1.55;max-height:520px;overflow:auto}
.sb-round{border-left:3px solid rgba(0,229,255,.4);padding:10px 14px;margin:10px 0;
  background:linear-gradient(90deg,rgba(0,229,255,.06),transparent 70%);
  border-radius:0 10px 10px 0}
.sb-round.ok{border-left-color:var(--green);
  background:linear-gradient(90deg,rgba(34,229,140,.09),transparent 70%)}
.sb-round.bad{border-left-color:var(--red);
  background:linear-gradient(90deg,rgba(255,59,107,.08),transparent 70%)}
.sb-kicker{font:700 11px/1 Consolas,monospace;letter-spacing:2px;color:var(--muted);
  text-transform:uppercase;margin-bottom:6px}
.sb-panel{background:linear-gradient(180deg,rgba(17,26,46,.85),rgba(13,20,36,.6));
  border:1px solid var(--line);border-radius:12px;padding:16px 18px}
.sb-dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px}
.sb-flow{display:flex;flex-wrap:wrap;gap:8px;align-items:stretch;margin:6px 0 14px}
.sb-stage{flex:1 1 150px;min-width:150px;padding:10px 12px;border-radius:10px;
  border:1px solid var(--line);background:linear-gradient(160deg,rgba(17,26,46,.9),rgba(10,15,28,.7));
  position:relative}
.sb-stage b{display:block;font:700 13px/1.4 Consolas,monospace;color:#eaf6ff;letter-spacing:.5px}
.sb-stage span{font:11px/1.5 Consolas,monospace;color:var(--muted)}
.sb-stage i{position:absolute;top:-1px;left:12px;right:12px;height:2px;border-radius:2px}
.sb-stage:nth-child(1) i{background:var(--cyan)}
.sb-stage:nth-child(2) i{background:var(--blue)}
.sb-stage:nth-child(3) i{background:var(--amber)}
.sb-stage:nth-child(4) i{background:var(--green)}
.sb-stage:nth-child(5) i{background:var(--violet)}

/* 行号级代码定位：命中行点亮琥珀色 */
.sb-code{font-family:Consolas,monospace;font-size:12.5px;background:#050810;
  border:1px solid rgba(0,229,255,.18);border-radius:10px;padding:10px 0;
  margin:8px 0;max-height:460px;overflow:auto;line-height:1.6}
.sb-code span{display:block;padding:0 12px 0 0;white-space:pre;color:#c6d6e8;
  border-left:3px solid transparent}
.sb-code em{display:inline-block;width:44px;text-align:right;padding-right:12px;
  color:#4d6480;font-style:normal;user-select:none}
.sb-code span.sb-hit{background:linear-gradient(90deg,rgba(255,176,32,.20),rgba(255,176,32,.04));
  border-left-color:var(--amber);color:#ffe6b8}
.sb-code span.sb-hit em{color:var(--amber);font-weight:700}
.sb-trace{border:1px solid rgba(255,176,32,.28);border-radius:10px;padding:10px 14px;
  margin:8px 0;background:linear-gradient(120deg,rgba(255,176,32,.07),rgba(13,20,36,.5))}
.sb-trace b{font:700 13px Consolas,monospace;color:#ffd489}
.sb-trace code{background:rgba(255,176,32,.10) !important;color:#ffe6b8 !important}
.sb-src{font:12px/1.7 Consolas,monospace;color:var(--muted)}
.sb-arm{display:inline-block;font:700 12px Consolas,monospace;padding:4px 10px;
  border-radius:6px;margin-right:6px}
.sb-arm.raw{color:#ff7a9c;background:rgba(255,59,107,.12);border:1px solid rgba(255,59,107,.45)}
.sb-arm.root_cause{color:var(--cyan);background:rgba(0,229,255,.10);border:1px solid rgba(0,229,255,.45)}
.sb-arm.guided{color:#c9b6ff;background:rgba(124,77,255,.14);border:1px solid rgba(124,77,255,.5)}
.sb-arm.repair{color:#7cf0b6;background:rgba(34,229,140,.12);border:1px solid rgba(34,229,140,.5)}

/* 首屏证据带：各题 golden 四关判卷实况 + 库容量 */
.sb-ev{display:flex;flex-wrap:wrap;gap:10px;margin:4px 0 16px}
.sb-evcard{flex:1 1 240px;min-width:230px;padding:12px 14px;border-radius:12px;
  border:1px solid var(--line);position:relative;overflow:hidden;
  background:linear-gradient(150deg,rgba(17,26,46,.92),rgba(9,14,26,.75));
  transition:transform .18s ease,border-color .18s ease,box-shadow .18s ease}
.sb-evcard:hover{transform:translateY(-3px);border-color:rgba(0,229,255,.5);
  box-shadow:0 10px 30px rgba(0,229,255,.12)}
.sb-evcard i{position:absolute;top:0;left:0;right:0;height:2px}
.sb-evcard.g i{background:linear-gradient(90deg,var(--green),var(--cyan))}
.sb-evcard.b i{background:linear-gradient(90deg,var(--red),var(--amber))}
.sb-evcard b{display:block;font:700 14px/1.4 Consolas,monospace;color:#eaf6ff}
.sb-evcard span{font:11.5px/1.7 Consolas,monospace;color:var(--muted)}
.sb-evcard .num{font:700 22px/1.2 Consolas,monospace;color:var(--green)}
.sb-evcard.b .num{color:var(--red)}
.sb-counts{flex:1 1 200px;min-width:190px;display:flex;flex-direction:column;gap:6px;
  justify-content:center;padding:10px 14px;border-radius:12px;
  border:1px dashed rgba(124,77,255,.4);background:rgba(124,77,255,.06)}
.sb-counts div{font:12px/1.5 Consolas,monospace;color:#c9b6ff}
.sb-counts b{color:#fff;font-size:15px;margin-right:6px}

/* 判卷协议行 */
.sb-proto{display:flex;flex-wrap:wrap;gap:8px;align-items:baseline;padding:9px 12px;
  border-radius:9px;margin:6px 0;border:1px solid rgba(74,163,255,.25);
  background:linear-gradient(90deg,rgba(74,163,255,.08),transparent 80%);
  transition:border-color .15s ease,background .15s ease}
.sb-proto:hover{border-color:rgba(74,163,255,.6);background:rgba(74,163,255,.12)}
.sb-proto b{font:700 13px Consolas,monospace;color:#9fd0ff}
.sb-proto span{font:12px/1.6 Consolas,monospace;color:var(--muted);flex:1 1 260px}

/* 反馈臂卡片 */
.sb-armcard{flex:1 1 220px;min-width:210px;padding:14px 16px;border-radius:12px;
  border:1px solid var(--line);border-left-width:4px;position:relative;
  transition:transform .18s ease,box-shadow .18s ease}
.sb-armcard:hover{transform:translateY(-3px)}
.sb-armcard.raw{border-left-color:var(--red);
  background:linear-gradient(160deg,rgba(255,59,107,.10),rgba(13,20,36,.7))}
.sb-armcard.root_cause{border-left-color:var(--cyan);
  background:linear-gradient(160deg,rgba(0,229,255,.10),rgba(13,20,36,.7))}
.sb-armcard.guided{border-left-color:var(--violet);
  background:linear-gradient(160deg,rgba(124,77,255,.14),rgba(13,20,36,.7))}
.sb-armcard.repair{border-left-color:#22e58c;
  background:linear-gradient(160deg,rgba(34,229,140,.12),rgba(13,20,36,.7))}
.sb-armcard.raw:hover{box-shadow:0 10px 28px rgba(255,59,107,.16)}
.sb-armcard.root_cause:hover{box-shadow:0 10px 28px rgba(0,229,255,.16)}
.sb-armcard.guided:hover{box-shadow:0 10px 28px rgba(124,77,255,.2)}
.sb-armcard.repair:hover{box-shadow:0 10px 28px rgba(34,229,140,.18)}
.sb-armcard .big{font:800 38px/1.1 Consolas,monospace;letter-spacing:1px}
.sb-armcard.raw .big{color:#ff7a9c;text-shadow:0 0 22px rgba(255,59,107,.45)}
.sb-armcard.root_cause .big{color:var(--cyan);text-shadow:0 0 22px rgba(0,229,255,.45)}
.sb-armcard.guided .big{color:#c9b6ff;text-shadow:0 0 22px rgba(124,77,255,.5)}
.sb-armcard.repair .big{color:#7cf0b6;text-shadow:0 0 22px rgba(34,229,140,.45)}
.sb-armcard .sub{font:12px/1.8 Consolas,monospace;color:var(--muted)}
.sb-armcard .sub b{color:#e6edf7}
.sb-arms{display:flex;flex-wrap:wrap;gap:10px;margin:6px 0 14px}

.sb-stage{transition:transform .18s ease,border-color .18s ease,box-shadow .18s ease}
.sb-stage:hover{transform:translateY(-3px);border-color:rgba(0,229,255,.45);
  box-shadow:0 10px 26px rgba(0,229,255,.10)}
.sb-chip{transition:filter .15s ease,transform .15s ease}
.sb-chip:hover{filter:brightness(1.25);transform:translateY(-1px)}

/* 电路网格底纹 + 缓慢漂移的极光层 */
[data-testid="stApp"]::before{content:"";position:fixed;inset:0;pointer-events:none;z-index:0;
  background-image:linear-gradient(rgba(0,229,255,.04) 1px,transparent 1px),
    linear-gradient(90deg,rgba(0,229,255,.04) 1px,transparent 1px);
  background-size:46px 46px;
  -webkit-mask-image:radial-gradient(1000px 640px at 72% -4%,#000 0%,transparent 78%);
  mask-image:radial-gradient(1000px 640px at 72% -4%,#000 0%,transparent 78%)}
[data-testid="stApp"]::after{content:"";position:fixed;inset:-20%;pointer-events:none;z-index:0;
  background:radial-gradient(620px 320px at 18% 82%,rgba(255,59,141,.07),transparent 70%),
    radial-gradient(700px 360px at 86% 24%,rgba(0,229,255,.06),transparent 70%);
  animation:sb-drift 26s ease-in-out infinite alternate}
@keyframes sb-drift{from{transform:translate3d(-2%,-1%,0) scale(1)}
  to{transform:translate3d(2%,2%,0) scale(1.06)}}
[data-testid="stAppViewBlockContainer"]{position:relative;z-index:1}
/* 移动端抽屉必须盖过工具栏（z=999990），否则抽屉顶部的收起按钮点不到 */
[data-testid="stSidebar"]{z-index:999995 !important}
@media (prefers-reduced-motion:reduce){
  [data-testid="stApp"]::after{animation:none}
  .sb-stage,.sb-evcard,.sb-armcard,.sb-chip{transition:none}
}
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)

TASK_META = {
    "t01_counter4": ("带使能的 4 位计数器", "counter4", "异步复位 · 使能门控 · 15→0 回绕"),
    "t02_fifo": ("同步 FIFO 16 深 × 8 宽", "fifo16x8", "FWFT 读 · 满丢弃 · 弹一写一"),
    "t03_uart_tx": ("UART 发送器 8N1", "uart_tx", "LSB first · 波特率分频 · busy 握手"),
    "t04_uart_rx": ("UART 接收器 8N1", "uart_rx", "起始位中点复核 · 坏帧丢弃 · 单周期 data_valid"),
    "t05_spi_master": ("SPI 主控制器 Mode 0", "spi_master", "MSB first · 上升沿采样/下降沿切换 · cs 帧形"),
    "t06_pwm": ("PWM 发生器 8 位占空比", "pwm", "周期 256 自然回绕 · cnt < duty · 使能门控"),
    "t07_debounce": ("按键消抖", "debounce", "两级同步 · STABLE 连拍翻转 · 回跳清零"),
    "t08_seq_detect": ("序列检测器 1011", "seq_detect", "允许重叠 · 前缀回退 · 单周期 detect"),
    "t09_edge_detect": ("边沿检测器", "edge_detect", "d1 打拍 · 升/降沿单周期脉冲 · 复位强制无输出"),
    "t10_gray_counter": ("4 位格雷码计数器", "gray_counter", "cnt^(cnt>>1) · 使能门控 · 15→0 回绕"),
    "t11_clk_div": ("4 分频器 50% 占空比", "clk_div", "奇数拍翻转 · 周期 4 拍 · 使能冻结"),
    "t12_arbiter": ("4 路固定优先级仲裁器", "arbiter", "req0 最高 · grant 独热 · valid=|grant"),
    "t13_barrel_shift": ("8 位桶形移位器", "barrel_shift", "逻辑补 0 / 循环回补 · dir 双向 · shamt=0 直通"),
    "t14_lfsr": ("8 位 LFSR", "lfsr", "taps 8/6/5/4 异或 · 左移入 fb · 复位种子 0x01"),
    "t15_seg7": ("hex→七段译码器", "seg7", "共阳低有效 · 16 项真值表 · default 全灭防 latch"),
}
TASKS = list(TASK_META)
ARM_COLOR = {"raw": "#ff3b6b", "root_cause": "#00e5ff", "guided": "#7c4dff",
             "repair": "#22e58c"}

# 整合来源对照：每项能力借鉴了哪个开源工作、落在本仓库哪个文件
INTEGRATIONS = [
    {"开源工作": "AutoChip（TODAES'25）", "借鉴能力": "best-of-k 候选树搜索",
     "落点": "core/loop.py · candidates", "作用": "每轮采 k 个候选，按 testbench 通过率选优再反馈"},
    {"开源工作": "RTLFixer（NVlabs, DAC'24）", "借鉴能力": "专家指导检索 + 反馈风格开关",
     "落点": "core/knowledge.py · guided 臂", "作用": "按根因标签检索专家经验与可抄的正确写法"},
    {"开源工作": "VerilogCoder（NVlabs, AAAI'25）", "借鉴能力": "信号级回溯定位",
     "落点": "core/trace.py", "作用": "失败断言 → 观测信号 → RTL 驱动行 + 控制信号"},
    {"开源工作": "CraftRTL（ICLR'25）", "借鉴能力": "错误注入造修复配对数据",
     "落点": "eval/inject_bugs.py", "作用": "60 条错码/正码 + 双风格错题本，可直接当微调语料"},
    {"开源工作": "CraftRTL（ICLR'25）· 推理期用法", "借鉴能力": "错题本修复检索（D 臂）",
     "落点": "core/retrieval.py · repair 臂", "作用": "按失败相似度检索历史修复配对，案例标签+改法喂回 LLM"},
    {"开源工作": "RTLLM / VerilogEval", "借鉴能力": "pass@1 + 修复轮数跑分协议",
     "落点": "eval/run_bench.py", "作用": "题目 × 反馈臂 × 后端 网格，统一口径出表"},
    {"开源工作": "VerilogEval-Human（NVIDIA）", "借鉴能力": "外部公开基准 + 原生 Verilog tb 判卷",
     "落点": "eval/verilog_eval.py · core/judge.run_judge_vtb",
     "作用": "156 题取 12 题子集，Mismatches 统计行判仿真，与内部题库共用四关口径"},
    {"开源工作": "HumanEval（Chen et al. 2021）", "借鉴能力": "pass@k 无偏估计",
     "落点": "eval/pass_at_k.py", "作用": "n 样本 c 通过 → 1 − C(n−c,k)/C(n,k)，裸能力与修复上限分开报"},
    {"开源工作": "BugHub / 数字设计缺陷分类", "借鉴能力": "bug 分类学",
     "落点": "core/taxonomy.py", "作用": "38 条根因标签归 10 大类，供统计与后续检索复用"},
    {"开源工作": "AutoBench / CorrectBench", "借鉴能力": "testbench 即判卷协议",
     "落点": "② 陪练判卷 · 判卷协议", "作用": "公开每题用例数与覆盖的规格条款"},
    {"开源工作": "RTL-CLAW（同济×港中文）", "借鉴能力": "中文入口 + 可替换工具链",
     "落点": "判卷器 / LLM 双后端", "作用": "iverilog+cocotb 判卷，DeepSeek/Ollama 一处切换"},
]


def chip(text: str, kind: str = "info") -> str:
    return f'<span class="sb-chip sb-{kind}">{html.escape(str(text))}</span>'


def term(text: str) -> str:
    """终端风文本块；报文里可能带 < > &，必须转义后再进 unsafe_allow_html。
    行内代码与 fenced 代码块除外：markdown 代码 span 按字面显示，
    提前转义会把 && 变成读者可见的 &amp;。"""
    parts = re.split(r"(```.*?```|`[^`]*`)", text, flags=re.S)
    esc = "".join(p if p.startswith("`") else html.escape(p) for p in parts)
    return f'<div class="sb-term">{esc}</div>'


def arm_chip(style: str) -> str:
    return f'<span class="sb-arm {style}">{html.escape(STYLES.get(style, style))}</span>'


GATE_LABELS = (("compile", "编译"), ("lint", "lint"), ("sim", "仿真"), ("synth", "综合"))


def gate_chips(gates: dict) -> str:
    """四关判卷状态 chip：跳过（如无 yosys）不算失败，单独灰色标注。"""
    out = []
    for key, label in GATE_LABELS:
        g = gates.get(key)
        if not g:
            continue
        if g.get("skipped"):
            out.append(chip(f"{label}·跳过", "tag"))
        else:
            out.append(chip(f"{label}{'✓' if g.get('ok') else '✗'}",
                            "pass" if g.get("ok") else "fail"))
    return "".join(out)


def gate_text(gates: dict) -> str:
    parts = []
    for key, label in GATE_LABELS:
        g = gates.get(key)
        if not g:
            continue
        mark = "–" if g.get("skipped") else ("✓" if g.get("ok") else "✗")
        parts.append(f"{label}{mark}")
    return " ".join(parts) or "—"


def highlight_code(code: str, lines: set[int]) -> str:
    """带行号的代码视图，定位命中的行点亮琥珀色。"""
    rows = []
    for i, ln in enumerate(code.splitlines(), 1):
        cls = ' class="sb-hit"' if i in lines else ""
        rows.append(f"<span{cls}><em>{i}</em>{html.escape(ln) or '&nbsp;'}</span>")
    return f'<div class="sb-code">{"".join(rows)}</div>'


def fmt_task(t: str) -> str:
    return f"{t} · {TASK_META[t][0]}"


def tb_protocol(task_dir: Path) -> list[dict]:
    """解析 testbench，公开判卷协议（AutoBench 式：用例即规格条款）。"""
    src = (task_dir / "tb_cocotb.py").read_text(encoding="utf-8")
    out = []
    for chunk in src.split("@cocotb.test()")[1:]:
        m = re.search(r"async def (\w+)\(dut\):", chunk)
        if not m:
            continue
        doc = re.search(r'"""(.*?)"""', chunk, re.S)
        out.append({"用例": m.group(1),
                    "覆盖的规格条款": (doc.group(1).strip().replace("\n", " ") if doc else "—"),
                    "断言数": chunk.count("assert")})
    return out


def render_protocol(task_dir: Path) -> None:
    proto = tb_protocol(task_dir)
    for p in proto:
        st.markdown(
            f'<div class="sb-proto"><b>{html.escape(p["用例"])}</b>'
            f'{chip(f"{p["断言数"]} 条断言", "info")}'
            f'<span>{html.escape(p["覆盖的规格条款"])}</span></div>',
            unsafe_allow_html=True)
    st.caption(f"共 {len(proto)} 个用例 / {sum(p['断言数'] for p in proto)} 条断言 · "
               "借鉴 AutoBench：testbench 本身就是可公开的判卷协议")


def library_counts() -> list[tuple[str, int]]:
    n_samples = n_pairs = 0
    sp = ROOT / "reports" / "failure_samples.json"
    pp = ROOT / "reports" / "repair_pairs.jsonl"
    if sp.exists():
        n_samples = len(json.loads(sp.read_text(encoding="utf-8")))
    if pp.exists():
        n_pairs = sum(1 for ln in pp.read_text(encoding="utf-8").splitlines() if ln.strip())
    return [("题目", len(TASKS)), ("根因规则", len(RULES)),
            ("bug 分类", len(CATEGORIES)), ("专家指导", len(GUIDANCE)),
            ("注入样本", n_samples), ("修复配对", n_pairs)]


def render_evidence() -> None:
    """首屏证据带：全部题目 golden 的真实四关判卷存证 + 库容量，打开即有内容。"""
    cards = []
    for t in TASKS:
        build = ROOT / "tasks" / t / "sim_build"
        f = build / "judge_result_golden.json"
        src = "golden 存证"
        if not f.exists():
            f = build / "judge_result.json"
            src = "最近判卷"
        name, top, feat = TASK_META[t]
        if f.exists():
            d = json.loads(f.read_text(encoding="utf-8"))
            ok = bool(d.get("ok"))
            cards.append(
                f'<div class="sb-evcard {"g" if ok else "b"}"><i></i>'
                f'<b>{html.escape(name)}</b>'
                f'<span>顶层 {html.escape(top)} · {html.escape(feat)}</span><br>'
                f'<span class="num">{"PASS" if ok else "FAIL"}</span> '
                f'{chip(f"{d.get('passed', 0)}✓/{d.get('failed', 0)}✗", "pass" if ok else "fail")}'
                f'{chip(f"{d.get('duration_s', 0):.1f}s", "info")}'
                f'{gate_chips(d.get("gates", {}))}'
                f'{chip(src, "tag")}'
                f'{chip("波形已存证", "info") if d.get("vcd") else ""}</div>')
        else:
            cards.append(f'<div class="sb-evcard b"><i></i><b>{html.escape(name)}</b>'
                         f'<span>尚未判卷 · 点右侧按钮存证</span></div>')
    counts = "".join(f"<div><b>{n}</b>{html.escape(label)}</div>"
                     for label, n in library_counts())
    kc, kb = st.columns([5, 1])
    kc.markdown('<div class="sb-kicker">判卷引擎实况 · 各题参考实现沙箱判卷存证</div>',
                unsafe_allow_html=True)
    if kb.button("重判 golden 存证", width="stretch",
                 help=f"对 {len(TASKS)} 题 golden.v 各跑一次真实四关判卷，刷新上面的基线证据"):
        with st.spinner(f"iverilog + cocotb + yosys 重判 {len(TASKS)} 题 golden …"):
            for t in TASKS:
                run_judge(ROOT / "tasks" / t, timeout_s=timeout_s)
        st.rerun()
    st.markdown(f'<div class="sb-ev">{"".join(cards)}'
                f'<div class="sb-counts">{counts}</div></div>', unsafe_allow_html=True)


def render_arm_cards(summ: list[dict]) -> None:
    cards = []
    for s in summ:
        cards.append(
            f'<div class="sb-armcard {s["style"]}">'
            f'<div class="sb-kicker">{html.escape(s["label"])} · 最终通过率</div>'
            f'<div class="big">{s["pass_rate"]:.0%}</div>'
            f'<div class="sub">通过 <b>{s["final_pass"]}/{s["n"]}</b> · '
            f'pass@1 <b>{s["pass_at_1"]}/{s["n"]}</b></div>'
            f'<div class="sub">平均 <b>{s["avg_rounds"]}</b> 轮 · '
            f'反馈 <b>{s["avg_fb_chars"]}</b> 字符</div>'
            f'<div class="sub">行号定位覆盖 <b>{s["line_loc_rate"]:.0%}</b></div></div>')
    st.markdown(f'<div class="sb-arms">{"".join(cards)}</div>', unsafe_allow_html=True)


def render_result(res: JudgeResult, key_prefix: str = "") -> None:
    m = st.columns(4)
    m[0].metric("用例", f"{res.passed}/{res.passed + res.failed}")
    m[1].metric("编译", "通过" if res.compiled else "失败")
    m[2].metric("耗时", f"{res.duration_s:.1f}s")
    m[3].metric("判定", "PASS" if res.ok else "FAIL")
    st.markdown('<div class="sb-kicker">四关判卷 · 编译 → lint → 仿真 → 综合</div>'
                + gate_chips(res.gates), unsafe_allow_html=True)
    st.markdown("".join(chip(n, "pass") for n in res.passes)
                + "".join(chip(f.split("]")[0] + "]" if f.startswith(("[lint]", "[synth]"))
                               else f.split(":")[0], "fail") for f in res.failures),
                unsafe_allow_html=True)
    if res.failures:
        st.markdown("**失败明细**")
        st.markdown(term("\n".join(res.failures)), unsafe_allow_html=True)
    if res.vcd and (ROOT / res.vcd).exists():
        p = ROOT / res.vcd
        st.download_button(f"下载波形证据 {p.name}（GTKWave 打开）", p.read_bytes(),
                           file_name=p.name, key=f"{key_prefix}wave")
    elif res.vcd:
        st.caption(f"波形证据：{res.vcd}")


def render_trace(res: JudgeResult, rtl_code: str, tb_code: str,
                 key_prefix: str = "") -> None:
    """行号级代码定位面板（VerilogCoder 式回溯的可视化）。"""
    if res.ok or not res.compiled:
        return
    traces = trace_all(rtl_code, tb_code, res.failures)
    located = {ln for t in traces for ln in t.lines}
    if not located:
        return
    st.markdown('<div class="sb-kicker">代码定位 · 失败断言 → 观测信号 → RTL 驱动行</div>',
                unsafe_allow_html=True)
    st.markdown(chip(f"点亮 {len(located)} 行", "warn")
                + chip(f"tb 断言命中 {sum(1 for t in traces if t.assert_line)} 处", "info")
                + chip(f"追溯 {len(traces)} 条失败", "info"), unsafe_allow_html=True)
    st.markdown(highlight_code(rtl_code, located), unsafe_allow_html=True)
    for i, tr in enumerate(traces[:3]):
        bits = [chip(tr.test, "fail")]
        if tr.assert_line:
            bits.append(chip(f"tb 断言 L{tr.assert_line}", "warn"))
        for s in tr.signals:
            kind = "tag" if s.role == "观测" else "info"
            bits.append(chip(f"{s.role} {s.name} @L{s.drivers[0].line}", kind))
        st.markdown("".join(bits), unsafe_allow_html=True)
        if tr.assert_text:
            st.markdown(f'<div class="sb-trace"><b>tb L{tr.assert_line}</b>　'
                        f'<code>{html.escape(tr.assert_text)}</code></div>',
                        unsafe_allow_html=True)
        rows = [{"信号": s.name, "角色": s.role, "来历": s.via,
                 "RTL 行": d.line, "类型": d.kind, "驱动语句": d.text,
                 "上游": "/".join(d.deps) or "—",
                 "门控条件行": "/".join(f"L{x}" for x in d.cond_lines) or "—"}
                for s in tr.signals for d in s.drivers[:2]]
        if rows:
            st.dataframe(rows, width="stretch", hide_index=True,
                         key=f"{key_prefix}trace{i}")


def render_feedback(res: JudgeResult, style_now: str, key_prefix: str = "",
                    rtl_code: str | None = None, tb_code: str | None = None,
                    task: str | None = None) -> None:
    if res.ok:
        st.success("全部用例通过，无需修复。")
        return
    fb = build_feedback(res, style=style_now, rtl_code=rtl_code, tb_code=tb_code,
                        task=task)
    tags = sorted({t for ts, _, _ in analyze(res) for t in ts})
    st.markdown(arm_chip(style_now) + "".join(chip(t, "tag") for t in tags),
                unsafe_allow_html=True)
    with st.expander("错题本全文（喂回 LLM 的原文）", expanded=True):
        st.markdown(term(fb), unsafe_allow_html=True)
    others = [s for s in STYLES if s != style_now]
    for s in others:
        with st.expander(f"对照臂：{STYLES[s]}"):
            st.markdown(term(build_feedback(res, style=s, rtl_code=rtl_code,
                                            tb_code=tb_code, task=task)),
                        unsafe_allow_html=True)


# ---------- 侧边栏控制台 ----------
with st.sidebar:
    st.markdown('<div class="sb-kicker">LLM 后端</div>', unsafe_allow_html=True)
    backend = st.selectbox("后端", ["deepseek", "ollama"],
                           format_func=lambda b: "DeepSeek 云端 API" if b == "deepseek"
                           else "Ollama 本地（免费/断网）",
                           label_visibility="collapsed")
    cfg = load_config(backend)
    model = st.text_input("模型", value=cfg.model, help="模型不可知：换名字即可重跑基准")

    if backend == "deepseek":
        api_key = st.text_input("DeepSeek API Key", type="password",
                                value=os.environ.get("DEEPSEEK_API_KEY", ""),
                                help="只写本机 spec2board/.env，已被 .gitignore 排除")
        k1, k2 = st.columns(2)
        if k1.button("本次使用", width="stretch"):
            os.environ["DEEPSEEK_API_KEY"] = api_key.strip()
            st.toast("本次会话已生效")
        if k2.button("存入 .env", width="stretch"):
            set_key(ROOT / ".env", "DEEPSEEK_API_KEY", api_key.strip())
            os.environ["DEEPSEEK_API_KEY"] = api_key.strip()
            st.toast("已写入 .env")
        cfg.api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip() or api_key.strip()
        ready = bool(cfg.api_key)
        status = ("就绪", "green") if ready else ("缺 API key", "amber")
    else:
        @st.cache_data(ttl=20, show_spinner=False)
        def ollama_alive(base: str) -> bool:
            try:
                with urllib.request.urlopen(f"{base}/api/tags", timeout=2) as r:
                    return r.status == 200
            except Exception:
                return False

        base = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
        ready = ollama_alive(base)
        status = ("服务在线", "green") if ready else ("服务未启动", "amber")
        st.caption(f"{base} · 需先 `ollama serve` 并 pull 模型")

    cfg.model = model.strip() or cfg.model
    dot = {"green": "#22e58c", "amber": "#ffb020"}[status[1]]
    st.markdown(f'<span class="sb-dot" style="background:{dot};box-shadow:0 0 8px {dot}"></span>'
                f'<span style="color:{dot};font:600 12px Consolas">{status[0]}</span>',
                unsafe_allow_html=True)

    st.divider()
    st.markdown('<div class="sb-kicker">闭环参数</div>', unsafe_allow_html=True)
    max_rounds = st.slider("最大修复轮数", 1, 8, 5, help="判卷通过即提前收工")
    style = st.radio("反馈风格（A/B/C/D 唯一变量）", list(STYLES), index=1,
                     format_func=STYLES.get,
                     help="raw=只转发报错；root_cause=根因+行号定位；guided=再加专家指导检索")
    candidates = st.slider("每轮候选数 k（best-of-k）", 1, 4, 1,
                           help="借鉴 AutoChip 树搜索：采 k 个候选，按通过率选优再反馈")
    temperature = st.slider("生成温度", 0.0, 1.0, 0.2, 0.05)
    timeout_s = st.slider("判卷硬超时（秒）", 30, 300, 120, 10,
                          help="超时击杀子进程，防死循环锁死")
    st.divider()
    if st.button("重置会话", width="stretch"):
        for k in list(st.session_state):
            del st.session_state[k]
        st.rerun()
    st.caption("判卷引擎：iverilog 12 + cocotb 2.1 · 沙箱子进程隔离")
    with st.expander("整合了哪些开源能力"):
        for r in INTEGRATIONS:
            st.markdown(f'<div class="sb-src">▸ <b style="color:#9feaf9">'
                        f'{html.escape(r["开源工作"])}</b><br>　{html.escape(r["借鉴能力"])}'
                        f' → {html.escape(r["落点"])}</div>', unsafe_allow_html=True)

# ---------- 顶栏 ----------
top_l, top_r = st.columns([5, 1])
with top_l:
    st.markdown("# SPEC2BOARD")
    st.caption("AI 硬件原型工具 · 中文规格 → Verilog → 仿真器判卷 → 根因反馈 → 自动修复")
with top_r:
    st.markdown("&nbsp;", unsafe_allow_html=True)
    st.markdown('<span class="sb-badge">V0.5 · 15 题库 + 外部基准 + pass@k</span>', unsafe_allow_html=True)

tab_prod, tab_train, tab_board, tab_bench = st.tabs(
    ["① 闭环生产", "② 陪练判卷", "③ 根因看板", "④ 对比实验"])


# ---------- ① 闭环生产 ----------
with tab_prod:
    render_evidence()
    c1, c2 = st.columns([3, 1])
    with c1:
        task_name = st.selectbox("选择任务", TASKS, format_func=fmt_task, key="prod_task")
    with c2:
        st.markdown("&nbsp;", unsafe_allow_html=True)
        st.caption(f"顶层 `{TASK_META[task_name][1]}`")
    task_dir = ROOT / "tasks" / task_name
    st.caption(TASK_META[task_name][2])
    with st.expander("规格书（LLM 只看得到这份 spec.md）"):
        st.markdown((task_dir / "spec.md").read_text(encoding="utf-8"))

    st.markdown(
        '<div class="sb-flow">'
        '<div class="sb-stage"><i></i><b>① 中文规格</b><span>spec.md · 唯一输入</span></div>'
        f'<div class="sb-stage"><i></i><b>② LLM 写 RTL</b><span>best-of-{candidates} 候选选优</span></div>'
        '<div class="sb-stage"><i></i><b>③ 沙箱判卷</b><span>编译→lint→仿真→综合 四关</span></div>'
        '<div class="sb-stage"><i></i><b>④ 根因错题本</b><span>根因 + 行号定位 + 专家指导</span></div>'
        '<div class="sb-stage"><i></i><b>⑤ 修复回炉</b><span>≤N 轮 · 通过即交卷</span></div>'
        '</div>', unsafe_allow_html=True)
    st.markdown(arm_chip(style) + chip(f"k={candidates}", "info")
                + chip(f"≤{max_rounds} 轮", "info"), unsafe_allow_html=True)

    run_btn = st.button("启动闭环：生成 → 判卷 → 根因修复", type="primary",
                        disabled=not ready, width="stretch")
    demo_btn = st.button("离线演示闭环（桩模型 · 无需 API · 走真实判卷与根因反馈）",
                         width="stretch")
    if not ready:
        st.info("闭环生产需要 LLM 后端：左侧填入 DeepSeek key，或启动本地 Ollama。"
                "上面的离线演示用桩模型替代 LLM，判卷/根因/修复循环全部是真的。"
                "**② 陪练判卷、③ 根因看板、④ 对比实验 不需要 API，现在就能用。**")

    if run_btn or demo_btn:
        st.session_state.pop("prod", None)
        with st.status("闭环执行中", expanded=True) as status:
            if demo_btn:
                st.write("**[演示]** 桩模型：首轮交注入 bug 版，修复轮只认错题本里显式声明的根因标签")
            else:
                st.write(f"**[生成]** {cfg.backend}/{cfg.model} 读规格写 Verilog …")

            def on_round(rd) -> None:
                r = rd.result
                kind = "ok" if r.ok else "bad"
                verdict = "PASS" if r.ok else "FAIL"
                st.markdown(
                    f'<div class="sb-round {kind}"><b>第 {rd.index} 轮</b> '
                    f'{chip(verdict, "pass" if r.ok else "fail")}'
                    f'{chip(f"{r.passed}✓ / {r.failed}✗", "info")}'
                    f'{chip(f"{r.duration_s:.1f}s", "info")}'
                    f'{gate_chips(r.gates)}'
                    f'{"" if r.compiled else chip("编译失败", "warn")}</div>',
                    unsafe_allow_html=True)
                if len(rd.candidates) > 1:
                    st.markdown("".join(
                        chip(f"候选{c['index']}{'★' if c['index'] == rd.best else ''} "
                             f"{c['passed']}✓/{c['failed']}✗",
                             "pass" if c["index"] == rd.best else "info")
                        for c in rd.candidates), unsafe_allow_html=True)
                if r.failures:
                    st.markdown(term("\n".join(r.failures)), unsafe_allow_html=True)
                if rd.feedback:
                    with st.expander(f"第 {rd.index} 轮错题本 → 喂回模型"):
                        st.markdown(term(rd.feedback), unsafe_allow_html=True)

            try:
                with (stub_model(task_dir) if demo_btn else nullcontext()):
                    code, rounds = run_loop(task_dir, cfg=cfg, max_rounds=max_rounds,
                                            style=style, timeout_s=timeout_s,
                                            temperature=temperature,
                                            candidates=candidates, on_round=on_round)
            except Exception as e:
                status.update(label="闭环中断", state="error", expanded=True)
                st.error(f"{type(e).__name__}: {e}")
                st.stop()
            last = rounds[-1].result
            status.update(label=("闭环完成：全部通过" if last.ok else "轮数用尽：仍未通过"),
                          state="complete" if last.ok else "error", expanded=False)
        st.session_state["prod"] = {
            "task": task_name, "code": code, "demo": bool(demo_btn), "style": style,
            "k": candidates,
            "rounds": [{"index": r.index, "code": r.code, "feedback": r.feedback,
                        "candidates": r.candidates, "best": r.best,
                        "result": asdict(r.result)} for r in rounds],
        }

    prod = st.session_state.get("prod")
    if prod is None and not (run_btn or demo_btn):
        hf = task_dir / "runs" / "loop_history.json"
        if hf.exists():
            h = json.loads(hf.read_text(encoding="utf-8"))
            prod = {"task": task_name, "code": h["rounds"][-1]["code"],
                    "style": h["style"], "k": h["candidates"],
                    "rounds": h["rounds"], "seeded": True}
    if prod:
        rounds = prod["rounds"]
        last = JudgeResult(**rounds[-1]["result"])
        st.divider()
        if prod.get("demo"):
            st.markdown(chip("离线演示 · 桩模型", "warn")
                        + chip("判卷/根因/循环均为真实代码", "info"), unsafe_allow_html=True)
        elif prod.get("seeded"):
            st.markdown(chip("历史存档 · 本机 runs/loop_history.json", "info")
                        + chip(f"反馈臂 {STYLES.get(prod['style'], prod['style'])}", "tag")
                        + chip(f"k={prod['k']}", "info"), unsafe_allow_html=True)
            st.caption("这是本机上一次的真实闭环轨迹；点上方按钮重跑即覆盖存档。")
        st.markdown("".join(
            chip(f"R{r['index']} " + (f"best#{r['best']}/{len(r['candidates'])}"
                                      if len(r["candidates"]) > 1
                                      else ("PASS" if JudgeResult(**r["result"]).ok else "FAIL")),
                 "pass" if JudgeResult(**r["result"]).ok else "fail")
            for r in rounds), unsafe_allow_html=True)
        m = st.columns(4)
        m[0].metric("最终判定", "PASS" if last.ok else "FAIL")
        m[1].metric("修复轮数", len(rounds))
        m[2].metric("pass@1", "是" if JudgeResult(**rounds[0]["result"]).ok else "否")
        m[3].metric("累计判卷用时",
                    f"{sum(sum(c['duration_s'] for c in r['candidates']) if r['candidates'] else r['result']['duration_s'] for r in rounds):.1f}s")
        render_result(last, key_prefix="prod_")
        st.subheader("最终交卷代码")
        st.code(prod["code"], language="verilog")
        st.download_button("下载 .v", prod["code"],
                           file_name=f"{prod['task']}_final.v", key="prod_dl")
        with st.expander(f"逐轮代码轨迹（{len(rounds)} 轮）"):
            for r in rounds:
                res = JudgeResult(**r["result"])
                st.markdown(f"**第 {r['index']} 轮** "
                            + chip("PASS" if res.ok else "FAIL",
                                   "pass" if res.ok else "fail")
                            + (chip(f"best-of-{len(r['candidates'])} 选中 #{r['best']}", "info")
                               if len(r["candidates"]) > 1 else ""),
                            unsafe_allow_html=True)
                st.code(r["code"], language="verilog")
                if r["feedback"]:
                    st.markdown(term(r["feedback"]), unsafe_allow_html=True)


# ---------- ② 陪练判卷 ----------
with tab_train:
    c1, c2 = st.columns([3, 1])
    with c1:
        t2 = st.selectbox("选择题目", TASKS, format_func=fmt_task, key="train_task")
    with c2:
        st.markdown("&nbsp;", unsafe_allow_html=True)
        st.caption("与生产模式共用同一套判卷器")
    td2 = ROOT / "tasks" / t2
    tb2 = (td2 / "tb_cocotb.py").read_text(encoding="utf-8")
    st.caption(TASK_META[t2][2] + " · 自己写 RTL，判卷器给根因错题本 + 行号级定位")

    with st.expander("判卷协议（本题 testbench 公开，用例即规格条款）"):
        render_protocol(td2)

    mutants = sorted((ROOT / "reports" / "mutants").glob(f"{t2}__*.v"))
    mc1, mc2, mc3 = st.columns([2, 1, 1])
    with mc1:
        pick = st.selectbox("载入一个带 bug 的示例（真实注入样本）",
                            ["（不载入）"] + [p.stem.split("__", 1)[1] for p in mutants],
                            key="mut_pick")
    with mc2:
        st.markdown("&nbsp;", unsafe_allow_html=True)
        if st.button("载入示例", width="stretch", disabled=pick == "（不载入）"):
            target = next(p for p in mutants if p.stem.split("__", 1)[1] == pick)
            st.session_state["student_code"] = target.read_text(encoding="utf-8")
            st.toast(f"已载入 {pick}")
    with mc3:
        st.markdown("&nbsp;", unsafe_allow_html=True)
        if st.button("载入 golden", width="stretch"):
            st.session_state["student_code"] = (td2 / "golden.v").read_text(encoding="utf-8")
            st.toast("已载入 golden 参考实现")

    up = st.file_uploader("或上传你的 .v 文件", type=["v", "sv"])
    if up is not None:
        st.session_state["student_code"] = up.getvalue().decode("utf-8", errors="replace")

    code_in = st.text_area("你的 Verilog 实现", height=300,
                           placeholder="module counter4 ( ... ); ... endmodule",
                           key="student_code")
    if st.button("判卷我的实现", type="primary", disabled=not code_in.strip(),
                 width="stretch"):
        student = td2 / "student.v"
        student.write_text(code_in, encoding="utf-8")
        with st.spinner("iverilog 编译 + cocotb 仿真中 …"):
            res = run_judge(td2, rtl_file=str(student), timeout_s=timeout_s)
        st.session_state["train"] = {"task": t2, "result": asdict(res), "code": code_in}
        if not res.ok:
            record_failure(t2, sorted({t for ts, _, _ in analyze(res) for t in ts}),
                           source="train", session=uuid.uuid4().hex[:8])

    tr = st.session_state.get("train")
    if tr:
        res = JudgeResult(**tr["result"])
        st.divider()
        render_result(res, key_prefix="train_")
        render_trace(res, tr["code"], tb2, key_prefix="train_")
        render_feedback(res, style, key_prefix="train_", rtl_code=tr["code"], tb_code=tb2,
                        task=tr["task"])
        with st.expander("对照 golden 参考实现（判卷通过的那一版）"):
            st.code((ROOT / "tasks" / tr["task"] / "golden.v").read_text(encoding="utf-8"),
                    language="verilog")


# ---------- ③ 根因看板 ----------
with tab_board:
    samples_path = ROOT / "reports" / "failure_samples.json"
    pairs_path = ROOT / "reports" / "repair_pairs.jsonl"
    if not samples_path.exists():
        st.warning("还没有失败样本。先跑 `python -m eval.inject_bugs` 注入 60 个真实 bug。")
    else:
        samples = json.loads(samples_path.read_text(encoding="utf-8"))
        rows = []
        for s in samples:
            res = JudgeResult(**s["result"])
            pred = sorted({t for ts, _, _ in analyze(res) for t in ts})
            gt = set(s["gt_tags"])
            hit = "完全命中" if gt <= set(pred) else ("部分命中" if gt & set(pred) else "漏判")
            rtl = (ROOT / s["rtl"]).read_text(encoding="utf-8")
            tb = (ROOT / "tasks" / s["task"] / "tb_cocotb.py").read_text(encoding="utf-8")
            traces = trace_all(rtl, tb, res.failures) if res.compiled else []
            rows.append({"题目": s["task"], "注入 bug": s["bug_id"], "病因": s["desc"],
                         "编译": "通过" if res.compiled else "失败",
                         "四关": gate_text(res.gates),
                         "用例": f"{res.passed}✓/{res.failed}✗",
                         "根因命中": hit, "代码定位": traces[0].locations if traces else "—",
                         "预测标签": ", ".join(pred),
                         "ground truth": ", ".join(sorted(gt)),
                         "_s": s, "_res": res, "_rtl": rtl, "_tb": tb, "_traces": traces})

        full = sum(r["根因命中"] == "完全命中" for r in rows)
        comp = sum(r["编译"] == "失败" for r in rows)
        located = sum(1 for r in rows if r["代码定位"] != "—")
        m = st.columns(4)
        m[0].metric("注入样本", len(rows))
        m[1].metric("根因完全命中", f"{full}/{len(rows)}")
        m[2].metric("命中率", f"{full / len(rows):.0%}" if rows else "—")
        m[3].metric("行号定位覆盖", f"{located}/{len(rows)}")
        st.caption("样本由 eval/inject_bugs.py 把 golden.v 故意改坏产生，每条带 ground-truth 标签；"
                   "根因命中率由 eval/score_rootcause.py 复核，行号定位命中率由 eval/score_trace.py 复核。")

        f1, f2, f3, f4 = st.columns([2, 1.4, 2, 1.4])
        with f1:
            f_task = st.multiselect("题目", sorted({r["题目"] for r in rows}),
                                    default=sorted({r["题目"] for r in rows}), key="b_task")
        with f2:
            f_hit = st.selectbox("命中状态", ["全部", "完全命中", "部分命中", "漏判"], key="b_hit")
        with f3:
            q = st.text_input("搜索（bug 名 / 病因 / 标签 / 信号）", key="b_q",
                              placeholder="如 overflow、波特率、复位、do_wr")
        with f4:
            sort_by = st.selectbox("排序", ["题目", "注入 bug", "根因命中", "用例"], key="b_sort")

        view = [r for r in rows if r["题目"] in f_task
                and (f_hit == "全部" or r["根因命中"] == f_hit)
                and (not q.strip() or q.lower() in
                     (r["注入 bug"] + r["病因"] + r["预测标签"] + r["ground truth"]
                      + r["代码定位"]).lower())]
        view.sort(key=lambda r: (r["题目"], r["注入 bug"]) if sort_by == "题目"
                  else -int(re.search(r"/(\d+)", r["用例"]).group(1)) if sort_by == "用例"
                  else r[sort_by])
        st.caption(f"显示 {len(view)} / {len(rows)} 条")
        st.dataframe([{k: v for k, v in r.items() if not k.startswith("_")} for r in view],
                     width="stretch", hide_index=True)

        d1, d2 = st.columns(2)
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=[k for k in rows[0] if not k.startswith("_")])
        w.writeheader()
        for r in view:
            w.writerow({k: v for k, v in r.items() if not k.startswith("_")})
        d1.download_button("导出当前视图 CSV", buf.getvalue().encode("utf-8-sig"),
                           file_name="rootcause_hits.csv", mime="text/csv")
        if pairs_path.exists():
            d2.download_button("导出修复配对语料 JSONL（CraftRTL 式）",
                               pairs_path.read_bytes(), file_name="repair_pairs.jsonl",
                               mime="application/json",
                               help="错码 + 正码 + 双风格错题本 + 行号定位，可直接做微调语料")

        prof = aggregate()
        with st.expander(f"跨会话根因画像（{prof['n']} 次失败事件 · "
                         f"{prof['sessions']} 个会话）", expanded=True):
            if not prof["n"]:
                st.caption("还没有跨会话记录：跑一次闭环或陪练判卷，失败根因会自动累积到这里。")
            else:
                m1, m2, m3 = st.columns(3)
                m1.metric("失败事件", prof["n"])
                m2.metric("会话数", prof["sessions"])
                m3.metric("根因种类", len(prof["tag_counts"]))
                st.bar_chart(dict(prof["tag_counts"]), height=220)
                st.dataframe(
                    [{"时间": e["ts"],
                      "来源": {"loop": "闭环", "train": "陪练判卷"}.get(e["source"], e["source"]),
                      "题目": e["task"], "根因标签": ", ".join(e["tags"])}
                     for e in prof["events"][-12:]][::-1],
                    width="stretch", hide_index=True)
                st.caption("画像源：runs/rootcause_profile.json · 闭环每轮失败 / 陪练判卷失败"
                           "逐条追加，跨会话聚合。单次错题本是反馈，跨会话画像才是资产。")

        st.subheader("逐条错题本 · 四臂对照 + 行号定位")
        for r in view:
            s, res = r["_s"], r["_res"]
            mark = {"完全命中": "pass", "部分命中": "warn", "漏判": "fail"}[r["根因命中"]]
            with st.expander(f"{s['task']} / {s['bug_id']} — {s['desc']}"):
                st.markdown(chip(r["根因命中"], mark) + chip(f"编译{r['编译']}", "info")
                            + chip(r["用例"], "info") + gate_chips(res.gates)
                            + chip(f"定位 {r['代码定位']}", "warn"), unsafe_allow_html=True)
                st.markdown(f"**ground truth**：{r['ground truth']}　|　"
                            f"**预测**：{r['预测标签']}")
                render_trace(res, r["_rtl"], r["_tb"], key_prefix=f"b_{s['bug_id']}_")
                a, b = st.columns(2)
                with a:
                    st.markdown('<div class="sb-kicker">根因错题本 + 代码定位</div>',
                                unsafe_allow_html=True)
                    st.markdown(term(build_feedback(res, style="root_cause",
                                                    rtl_code=r["_rtl"], tb_code=r["_tb"])),
                                unsafe_allow_html=True)
                with b:
                    st.markdown('<div class="sb-kicker">raw 对照（只转发报错）</div>',
                                unsafe_allow_html=True)
                    st.markdown(term(build_feedback(res, style="raw")), unsafe_allow_html=True)
                with st.expander("guided 臂（根因 + 专家指导检索）"):
                    st.markdown(term(build_feedback(res, style="guided",
                                                    rtl_code=r["_rtl"], tb_code=r["_tb"])),
                                unsafe_allow_html=True)
                with st.expander("repair 臂（错题本修复检索 · D 臂）"):
                    st.markdown(term(build_feedback(res, style="repair", task=s["task"],
                                                    rtl_code=r["_rtl"], tb_code=r["_tb"])),
                                unsafe_allow_html=True)
                with st.expander("注入的 RTL（改坏了哪一处）"):
                    st.code(r["_rtl"], language="verilog")

        with st.expander(f"根因规则库（{len(RULES)} 条，按具体→泛用排序）"):
            st.dataframe([{"序": i, "标签": ", ".join(t), "触发关键词": ", ".join(k),
                           "根因结论": v} for i, (t, k, v, _) in enumerate(RULES, 1)],
                         width="stretch", hide_index=True)

        with st.expander(f"专家指导库（{len(GUIDANCE)} 条 · RTLFixer 式检索源）"):
            gq = st.text_input("搜索指导（标签 / 关键词）", key="g_q",
                               placeholder="如 overflow、复位、波特率")
            gs = [g for g in GUIDANCE.values()
                  if not gq.strip() or gq.lower() in
                  (g.tag + g.title + " ".join(g.points) + g.source).lower()]
            st.caption(f"显示 {len(gs)} / {len(GUIDANCE)} 条")
            for g in gs:
                with st.expander(f"{g.title}　〔{g.tag}〕"):
                    for p in g.points:
                        st.markdown(f"- {p}")
                    st.code(g.snippet, language="verilog")
                    st.caption(f"经验出处：{g.source}")


# ---------- ④ 对比实验 ----------
with tab_bench:
    st.markdown("### 反馈风格 A/B/C/D · 同一批题、同一套判卷、只换反馈")
    st.caption("借鉴 RTLFixer 的 --agent_feedback 开关与 RTLLM/VerilogEval 的 pass@1 口径："
               "除反馈风格外所有参数完全相同，差异即反馈质量的因果贡献。"
               "D 臂（repair）不做当前根因分析，纯检索错题本历史修复配对——度量检索质量。")

    latest = ROOT / "reports" / "bench_latest.json"
    if "bench" not in st.session_state and latest.exists():
        st.session_state["bench"] = json.loads(latest.read_text(encoding="utf-8"))

    p1, p2, p3 = st.columns([1.2, 2, 2])
    with p1:
        b_backend = st.selectbox("跑分后端", ["stub", "deepseek", "ollama"],
                                 format_func=lambda b: {"stub": "桩模型（离线干跑）",
                                                        "deepseek": "DeepSeek 云端",
                                                        "ollama": "Ollama 本地"}[b],
                                 key="b_backend")
    with p2:
        b_tasks = st.multiselect("题目", TASKS, default=TASKS, format_func=fmt_task,
                                 key="b_tasks")
    with p3:
        b_styles = st.multiselect("反馈臂", list(STYLES), default=list(STYLES),
                                  format_func=STYLES.get, key="b_styles")
    p4, p5, p6 = st.columns(3)
    b_k = p4.slider("每轮候选数 k", 1, 4, 1, key="b_k")
    b_rounds = p5.slider("最大轮数", 1, 8, 5, key="b_rounds")
    b_temp = p6.slider("温度", 0.0, 1.0, 0.2, 0.05, key="b_temp")

    need_key = b_backend != "stub" and not ready
    go = st.button("跑对比实验", type="primary", width="stretch",
                   disabled=not b_tasks or not b_styles or need_key)
    if need_key:
        st.warning("真模型跑分需要后端就绪：左侧填 DeepSeek key 或启动 Ollama。"
                   "选「桩模型（离线干跑）」可立即验证整条跑分管线。")

    if go:
        cells = []
        total = len(b_tasks) * len(b_styles)
        with st.status(f"跑分中 0/{total}", expanded=True) as status:
            for task in b_tasks:
                for sty in b_styles:
                    st.write(f"**[{len(cells) + 1}/{total}]** {task} × {STYLES[sty]} …")
                    try:
                        c = run_cell(task, sty, b_backend,
                                     cfg.model if b_backend != "stub" else None,
                                     b_rounds, b_k, timeout_s, b_temp)
                    except Exception as e:
                        st.error(f"{task} × {sty} 失败：{type(e).__name__}: {e}")
                        continue
                    cells.append(c)
                    st.markdown(chip("PASS" if c["final_ok"] else "FAIL",
                                     "pass" if c["final_ok"] else "fail")
                                + chip(f"pass@1 {'✓' if c['pass_at_1'] else '✗'}", "info")
                                + chip(f"{c['rounds_used']} 轮", "info")
                                + chip(f"反馈 {c['fb_chars']} 字符", "info"),
                                unsafe_allow_html=True)
                    status.update(label=f"跑分中 {len(cells)}/{total}")
            status.update(label=f"跑分完成 {len(cells)}/{total}",
                          state="complete" if cells else "error", expanded=False)
        if cells:
            payload = {
                "stamp": time.strftime("%Y%m%d_%H%M%S"), "backend": b_backend,
                "candidates": b_k, "max_rounds": b_rounds, "temperature": b_temp,
                "is_stub": b_backend == "stub",
                "note": ("桩模型：只认反馈里显式声明的根因标签，用于验证闭环管线，非真实模型成绩"
                         if b_backend == "stub" else "真实模型跑分"),
                "cells": cells, "summary": summary(cells),
            }
            st.session_state["bench"] = payload
            (ROOT / "reports").mkdir(exist_ok=True)
            txt = json.dumps(payload, ensure_ascii=False, indent=2)
            (ROOT / "reports" / f"bench_{payload['stamp']}.json").write_text(txt, encoding="utf-8")
            latest.write_text(txt, encoding="utf-8")

    bench = st.session_state.get("bench")
    if not bench or not bench.get("cells"):
        st.info("还没有跑分结果。选「桩模型（离线干跑）」点上面的按钮即可立刻出表；"
                "接上 DeepSeek / Ollama 后同一张表就是真实模型成绩。")
    else:
        cells = bench["cells"]
        summ = bench["summary"]
        st.divider()
        if bench.get("is_stub"):
            st.markdown(chip("桩模型干跑 · 验证管线", "warn")
                        + chip("判卷/根因/定位/循环全为真实代码", "info")
                        + chip(f"k={bench['candidates']}", "info")
                        + (chip(f"best-of-{bench['candidates']} 选优", "tag")
                           if bench["candidates"] > 1 else ""), unsafe_allow_html=True)
            st.caption(bench.get("note", ""))
        else:
            st.markdown(chip(f"真实模型 · {bench['backend']}", "pass")
                        + chip(f"k={bench['candidates']}", "info")
                        + (chip(f"best-of-{bench['candidates']} 选优", "tag")
                           if bench["candidates"] > 1 else ""), unsafe_allow_html=True)

        render_arm_cards(summ)

        ch1, ch2 = st.columns(2)
        arms = [s["style"] for s in summ]
        shown_tasks = [t for t in TASKS if any(c["task"] == t for c in cells)]
        with ch1:
            st.markdown('<div class="sb-kicker">最终通过率（%）· 按题目 × 反馈臂</div>',
                        unsafe_allow_html=True)
            df = pd.DataFrame(
                [{"题目": t, **{a: (100 if next((c["final_ok"] for c in cells
                                                if c["task"] == t and c["style"] == a), False)
                                  else 0) for a in arms}}
                 for t in shown_tasks]).set_index("题目")
            st.bar_chart(df, color=[ARM_COLOR[a] for a in arms], width="stretch",
                         height=300, stack=False)
        with ch2:
            st.markdown('<div class="sb-kicker">反馈信息量（字符）· 按题目 × 反馈臂</div>',
                        unsafe_allow_html=True)
            df2 = pd.DataFrame(
                [{"题目": t, **{a: next((c["fb_chars"] for c in cells
                                         if c["task"] == t and c["style"] == a), 0)
                                for a in arms}}
                 for t in shown_tasks]).set_index("题目")
            st.bar_chart(df2, color=[ARM_COLOR[a] for a in arms], width="stretch",
                         height=300, stack=False)

        table = [{"题目": c["task"], "反馈臂": c["style"],
                  "pass@1": "✓" if c["pass_at_1"] else "✗",
                  "最终": "PASS" if c["final_ok"] else "FAIL",
                  "轮数": c["rounds_used"], "判卷s": c["judge_s"],
                  "反馈字符": c["fb_chars"],
                  "行号定位": "有" if c["fb_has_lines"] else "无",
                  "代码片段": "有" if c["fb_has_snippet"] else "无",
                  "提前终止": "是" if c["early_stop"] else "否"} for c in cells]
        st.dataframe(table, width="stretch", hide_index=True)

        e1, e2 = st.columns(2)
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=list(table[0]))
        w.writeheader()
        w.writerows(table)
        e1.download_button("导出跑分表 CSV", buf.getvalue().encode("utf-8-sig"),
                           file_name="bench_ab.csv", mime="text/csv")
        e2.download_button("导出完整跑分 JSON（含逐轮代码与错题本）",
                           json.dumps(bench, ensure_ascii=False, indent=2).encode("utf-8"),
                           file_name=f"bench_{bench['stamp']}.json", mime="application/json")

        # ---------- pass@k 无偏估计 ----------
        st.divider()
        st.subheader("pass@k 无偏估计 · 采样预算换通过率")
        st.caption("Chen et al. 2021（HumanEval）口径：每题采 n 个独立样本、其中 c 个通过，"
                   "pass@k = 1 − C(n−c,k)/C(n,k) 再按题取均值。它比「跑 n 次数通过」更稳，"
                   "且一个数同时回答「模型会不会」和「多给几次机会行不行」。")
        latest_k = ROOT / "reports" / "pass_at_k_latest.json"
        if "passk" not in st.session_state and latest_k.exists():
            st.session_state["passk"] = json.loads(latest_k.read_text(encoding="utf-8"))

        q1, q2, q3 = st.columns([2, 1, 1.7])
        pk_tasks = q1.multiselect("题目", TASKS, default=TASKS[:3],
                                  format_func=fmt_task, key="pk_tasks")
        pk_n = q2.slider("每题采样数 n", 2, 32, 6, key="pk_n")
        pk_mode = q3.radio("口径", ["纯生成", "闭环对照", "仅闭环"], horizontal=True,
                           key="pk_mode")
        pk_rounds = (st.slider("闭环口径：每样本最大修复轮数", 2, 8, 5, key="pk_rounds")
                     if pk_mode != "纯生成" else 1)
        pk_plan = {"纯生成": [1], "仅闭环": [pk_rounds], "闭环对照": [1, pk_rounds]}[pk_mode]
        pk_go = st.button("跑 pass@k 采样", width="stretch",
                          disabled=not pk_tasks or need_key, key="pk_go")
        st.caption(f"本轮预计判卷 ≈ {len(pk_tasks) * pk_n * len(pk_plan)} 次"
                   f"（后端 {b_backend} · 温度 0.8 · 反馈臂 root_cause）")
        if pk_go:
            total_pk = len(pk_plan) * len(pk_tasks) * pk_n
            done = [0]
            groups: dict[str, dict] = {}
            with st.status(f"pass@k 采样 0/{total_pk}", expanded=True) as pk_status:
                for rd in pk_plan:
                    label = "纯生成（每样本 1 次）" if rd == 1 else f"闭环 ≤{rd} 轮"

                    def _tick(t: str, i: int, n: int, _label: str = label) -> None:
                        done[0] += 1
                        pk_status.update(label=f"pass@k 采样 {done[0]}/{total_pk}"
                                         f" · {_label} · {t} 样本 {i}/{n}")

                    rows_pk = collect_samples(
                        pk_tasks, pk_n, b_backend,
                        cfg.model if b_backend != "stub" else None,
                        "root_cause", rd, timeout_s, 0.8, _tick)
                    if rows_pk:
                        groups[label] = build_payload(
                            rows_pk, backend=b_backend, style="root_cause",
                            rounds=rd, temperature=0.8, tasks=pk_tasks,
                            ks=[k for k in (1, 2, 4, 8, 16) if k <= pk_n])
                pk_status.update(label=f"pass@k 采样完成 · {len(groups)} 种口径",
                                 state="complete" if groups else "error",
                                 expanded=False)
            if groups:
                payload_pk = {"stamp": time.strftime("%Y%m%d_%H%M%S"),
                              "backend": b_backend, "is_stub": b_backend == "stub",
                              "groups": groups}
                st.session_state["passk"] = payload_pk
                txt = json.dumps(payload_pk, ensure_ascii=False, indent=2)
                (ROOT / "reports" / f"pass_at_k_{payload_pk['stamp']}.json").write_text(
                    txt, encoding="utf-8")
                latest_k.write_text(txt, encoding="utf-8")

        passk = st.session_state.get("passk")
        if passk:
            gsum = passk.get("groups") or {
                ("纯生成（每样本 1 次）" if passk.get("rounds", 1) == 1
                 else f"闭环 ≤{passk['rounds']} 轮"): passk}
            if passk.get("is_stub"):
                st.markdown(chip("桩模型干跑 · 验证采样与估计管线", "warn")
                            + chip("组合数估计/判卷/闭环全为真实代码", "info"),
                            unsafe_allow_html=True)
            else:
                st.markdown(chip(f"真实模型 · {passk.get('backend', '—')}", "pass"),
                            unsafe_allow_html=True)
            curve_rows = []
            for lab, g in gsum.items():
                row = {"口径": lab, "n/题": g["n_samples"]}
                row.update({f"pass@{k}": round(g["curve"][str(k)] * 100, 1)
                            for k in g["curve"]})
                curve_rows.append(row)
            cdf = pd.DataFrame(curve_rows).set_index("口径").drop(columns=["n/题"]).T
            cdf.index.name = "k"
            st.line_chart(cdf, width="stretch", height=260)
            st.dataframe(
                [{"口径": lab, "题目": p["task"], "通过": f"{p['c']}/{p['n']}",
                  "首轮编译率": f"{p['compile_rate']:.0%}", "平均轮数": p["avg_rounds"],
                  **{f"pass@{k}": f"{v:.2f}" for k, v in p["curve"].items()}}
                 for lab, g in gsum.items() for p in g["per_task"]],
                width="stretch", hide_index=True)
            st.caption("读法：纯生成口径的 pass@1 = 模型裸能力；同一条曲线的右端 = 只靠重复采样的上限。"
                       "闭环口径与四臂对照的差别在于——它给的是反馈驱动的修复，而非重新摇一次骰子。")

            # ---------- 外部基准：VerilogEval-Human ----------
            with st.expander("外部基准 · VerilogEval-Human（原生 Verilog tb + Mismatches 判定）"):
                from eval.verilog_eval import SUBSET, load_problems
                from eval.verilog_eval import selfcheck as vtb_check
                vfile = ROOT / "reports" / "verilog_eval_latest.json"
                vdat = (json.loads(vfile.read_text(encoding="utf-8"))
                        if vfile.exists() else None)
                st.caption("NVIDIA VerilogEval-Human 的题目自带 Verilog testbench，"
                           "打印 `Mismatches: E in N samples`。判卷走 core.judge.run_judge_vtb："
                           "四关语义与自研题库一致（编译/lint/综合管候选代码，仿真管候选+tb 组合体），"
                           "这样外部基准的分数才能和内部闭环直接对比。")
                vb1, vb2 = st.columns(2)
                if vb1.button("跑协议自检（离线，不需 key）", key="vtb_check",
                              width="stretch"):
                    with st.status(f"VerilogEval 协议自检 · {len(SUBSET)} 题 × "
                                   "官方参考解/破坏版（每题四关判卷两遍，约 1 分钟）",
                                   expanded=True):
                        vdat = vtb_check(load_problems(), SUBSET)
                    txt = json.dumps(vdat, ensure_ascii=False, indent=2)
                    vfile.write_text(txt, encoding="utf-8")
                if vb2.button("跑真实模型 pass@1 + 闭环", key="vtb_model",
                              width="stretch", disabled=not ready):
                    from eval.verilog_eval import run_model as vtb_run
                    with st.status(f"VerilogEval 外部基准 · {len(SUBSET)} 题 × ≤3 轮闭环",
                                   expanded=True):
                        vdat = vtb_run(load_problems(), SUBSET, b_backend, 3,
                                       timeout_s)
                    txt = json.dumps(vdat, ensure_ascii=False, indent=2)
                    vfile.write_text(txt, encoding="utf-8")
                if not vdat:
                    st.info("还没有外部基准结果。点左侧「跑协议自检」即可离线验证判卷协议；"
                            "接上后端后跑 `python -m eval.verilog_eval --backend deepseek` 得到真实分数。")
                else:
                    if vdat.get("mode") == "selfcheck":
                        st.markdown(
                            chip("协议自检 · 非模型成绩", "warn")
                            + chip("canonical 必过 · 破坏版必挂", "tag")
                            + chip("全部符合预期 ✓" if vdat["protocol_ok"] else "存在不符 ✗",
                                   "pass" if vdat["protocol_ok"] else "fail"),
                            unsafe_allow_html=True)
                        st.dataframe(
                            [{"题目": c["task_id"],
                              "官方参考解": "PASS" if c["canonical_ok"] else "FAIL",
                              "破坏版": "FAIL（应挂）" if not c["broken_ok"] else "PASS（异常）",
                              "仿真判定": c["canonical_detail"]} for c in vdat["cells"]],
                            width="stretch", hide_index=True)
                    else:
                        s = vdat["summary"]
                        st.markdown(chip(f"真实模型 · {vdat.get('model', '')}", "pass")
                                    + chip(f"pass@1 {s['pass_at_1']}/{s['n']}", "info")
                                    + chip(f"闭环后 {s['final_pass']}/{s['n']}", "tag"),
                                    unsafe_allow_html=True)
                        st.dataframe(
                            [{"题目": c["task_id"],
                              "pass@1": "✓" if c["pass_at_1"] else "✗",
                              "最终": "PASS" if c["final_ok"] else "FAIL",
                              "轮数": c["rounds_used"], "耗时s": c["wall_s"],
                              "仿真判定": c["detail"]} for c in vdat["cells"]],
                            width="stretch", hide_index=True)

        st.subheader("逐格明细 · 每轮判定与错题本")
        keys = [f"{c['task']} × {c['style']}" for c in cells]
        shown = st.multiselect(
            "展开哪些格子（每格要渲染逐轮错题本与代码，60 格全开会明显拖慢首屏）",
            keys, default=keys[:2], key="b_detail")
        for c in cells:
            if f"{c['task']} × {c['style']}" not in shown:
                continue
            mark = "pass" if c["final_ok"] else "fail"
            with st.expander(f"{c['task']} × {c['style']} — "
                             f"{'PASS' if c['final_ok'] else 'FAIL'} · {c['rounds_used']} 轮"):
                st.markdown(arm_chip(c["style"])
                            + chip("PASS" if c["final_ok"] else "FAIL", mark)
                            + chip(f"pass@1 {'✓' if c['pass_at_1'] else '✗'}", "info")
                            + chip(f"判卷 {c['judge_s']}s", "info")
                            + chip(f"根因标签 {', '.join(c['fb_tags']) or '—'}", "tag"),
                            unsafe_allow_html=True)
                for r in c["rounds"]:
                    st.markdown(f"**第 {r['index']} 轮** "
                                + chip("PASS" if r["ok"] else "FAIL",
                                       "pass" if r["ok"] else "fail")
                                + chip(f"{r['passed']}✓/{r['failed']}✗", "info")
                                + (chip(f"best-of-{len(r['candidates'])} 选中 #{r['best']}", "info")
                                   if len(r["candidates"]) > 1 else ""),
                                unsafe_allow_html=True)
                    if r["feedback"]:
                        st.markdown(term(r["feedback"]), unsafe_allow_html=True)
                st.code(c["final_code"], language="verilog")

        with st.expander("整合来源对照（这些能力借鉴了谁）"):
            st.dataframe(INTEGRATIONS, width="stretch", hide_index=True)
            st.caption("相关工作的完整清单见 PLAN.md；本项目不主张范式首创，"
                       "主张的是中文教学闭环 + 反馈质量的实证对照 + 本地可跑。")