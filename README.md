# Spec2Board — AI 硬件原型工具

一句中文需求 → LLM 写 Verilog → 仿真器自动判卷 → 根因反馈 → LLM 修复 → 循环直到通过。

## 定位（三个"不是"）

- **不是**通用编程 Agent：Verilog 错了也能编译通过，只有信号级仿真才暴露，判卷权在仿真器手里
- **不是**评测 harness：harness 回答"模型多强"，我们回答"帮用户把活干成"
- **不是**学习软件：教学陪练只是附带传播模式，主业是生产力工具

## 架构

```text
用户需求（中文一句话/规格书）
   → ① LLM 生成 Verilog（DeepSeek API / 本地 Ollama，OpenAI 兼容，模型不可知）
   → ② 沙箱四关判卷（编译 iverilog → lint -Wall → 仿真 cocotb → 综合 yosys，超时击杀）
   → 全过：交卷（代码 + 四关证据 + 波形）
   → 失败：③ 根因分析 + 行号级代码定位 + 专家指导检索 / 错题本修复检索 → 喂回 LLM 修复，循环 ≤5 轮
```

## 目录

```text
core/llm_client.py   # LLM 客户端（DeepSeek/Ollama 一处切换）
core/judge.py        # 沙箱四关判卷：编译 + lint + 仿真 + 综合 + 超时击杀（结果统一脱敏）
core/feedback.py     # 根因分析 + 错题本构造（核心技术，38 条规则；匹配前剔除文件路径）
core/trace.py        # 失败断言 → 观测信号 → RTL 驱动行（行号级定位）
core/taxonomy.py     # bug 分类学（60 条注入样本的标签体系）
core/knowledge.py    # 专家指导库（29 条，RAG-lite 检索源）
core/retrieval.py    # 错题本修复检索（D 臂：60 配对语料按失败相似度检索）
core/profile.py      # 跨会话根因画像（失败事件落盘 + 聚合）
core/loop.py         # 修复循环控制（≤5 轮 · best-of-k 候选选优）
tasks/t01~t15/       # 十五题题库：spec.md + golden.v + tb_cocotb.py（判卷协议公开）
eval/inject_bugs.py  # 定向注入 60 个真实 bug → 失败样本 + 修复配对语料（支持 --only 增量）
eval/score_rootcause.py  # 根因命中率自检（当前 60/60，含反作弊自检：bug 文件名进不了匹配文本）
eval/score_trace.py      # 行号定位命中率自检（当前 57/57，纯删除型注入不计入分母）
eval/golden_evidence.py  # 重判 15 题 golden 四关存证（tasks/*/sim_build/judge_result_golden.json，随包发布）
eval/run_bench.py    # N题×M臂跑分 → CSV + Markdown 报告（四臂 A/B/C/D 对照）
eval/pass_at_k.py    # pass@k 无偏估计（Chen et al. 2021，n 样本 × ≤R 轮两种口径）
eval/verilog_eval.py # VerilogEval 外部基准适配（HF 镜像 156 题，协议自检 12/12）
scripts/make_dist.py # 一键安装包：dist/Spec2Board-v0.5.zip（排除 .env，含自带 yosys）
tools/yosys/         # 自带 Windows 版 yosys（综合关，缺失时该关诚实跳过）
reports/             # 评测产物（failure_samples / bench_* / repair_pairs 等）
app/streamlit_app.py # Web UI：①闭环生产 ②陪练判卷 ③根因看板 ④对比实验
```

## 指标可信度与隐私红线

- **反作弊自检**：注入样本的文件名里写着 bug 名（`t02_fifo__no_full_guard.v`），而判卷日志会把
  被判定文件的路径带进失败文本——规则一旦匹配到路径，命中率就是抄自己的答案。`core/feedback.py`
  在匹配前只删「含路径分隔符且带 `.v/.sv/.py` 的 token」，`8/16`、`MSB/LSB`、`t_ready/t_valid`
  这类真证据保留；`python -m eval.score_rootcause` 开头硬检查这一点，泄漏未清除直接失败退出。
- **判卷文本脱敏**：`core/judge.py` 落盘前把候选文件路径改写成 `candidate.v`、仓库根改成 `<repo>`，
  波形路径转仓库相对。错题本与资产里不留本机目录，可直接公开。
- **安装包自检**：`scripts/make_dist.py` 四条硬检查——必备入口齐全、每题 golden 存证齐全、
  包内无 `.env`/`.key`、文本资产无本机路径残留；命中隐私项即销毁该包。

## 快速开始

```bash
# 一键安装与环境自检（推荐新机器/队友 clone 后第一步）
install.bat                            # 或 python install.py
# 六步自检：Python>=3.10 → pip 依赖 → iverilog 探测 → 自带 yosys → t01 冒烟判卷 → .env 模板
启动网页版.bat                          # 装好后一键起 Web UI（自动配 PATH）
```

### 发给队友（一键安装包）

```bash
python scripts/make_dist.py            # → dist/Spec2Board-v0.5.zip（约 11MB，含自带 yosys）
python scripts/make_dist.py --no-yosys # 轻量包（约 0.4MB，综合关需收件人自装 yosys）
```

包里带题库、判卷器、错题本资产与 `install.bat`；`make_dist.py` 收尾做两条硬自检——
必备入口文件齐全、包内不得出现 `.env`（真 key 只留本机，泄漏即销毁该包）。

### 命令行逐项验证

```bash
python -m core.judge tasks/t01_counter4      # t01 走四关判卷（任何 tasks/t* 都可）
python -m eval.golden_evidence               # 重判 15 题 golden，刷新首屏四关存证
python -m eval.inject_bugs                   # 重建 60 条失败样本与修复配对（增量可用 --only 题/bug）
python -m eval.score_rootcause               # 根因命中率自检（当前 60/60）
python -m eval.score_trace                   # 行号定位命中率自检（当前 57/57）
python -m eval.verilog_eval --selfcheck      # VerilogEval 协议自检（12/12）
python -m eval.pass_at_k --backend stub --tasks t01_counter4 --n 6 --rounds 1 \
        --ks 1,2,4,8                         # pass@k 无偏估计（换 deepseek 即真模型口径）
python -m eval.run_bench --tasks t01_counter4,t02_fifo,t03_uart_tx \
        --styles raw,root_cause,guided,repair --backend deepseek \
        --rounds 5 --candidates 3            # 真模型四臂对照 + pass@k
```

### Web UI 四个页签

| 页签 | 用途 |
|---|---|
| ① 闭环生产 | 选题 → LLM 生成 → 四关判卷 → 失败自动喂根因反馈循环修复（≤5 轮），全程证据可查 |
| ② 陪练判卷 | 自己粘 Verilog，同一套判卷器给逐条错题本（含根因标签与修法建议） |
| ③ 根因看板 | 查看根因画像与历史失败聚类（profile.py 跨会话落盘） |
| ④ 对比实验 | A/B/C/D 反馈风格同题对照 + pass@k 无偏采样 + VerilogEval 外部基准（当前为桩模型验证管线，接真模型见下） |

### DeepSeek key 配置

侧边栏粘贴 key → 点「存入 .env」（只存本机 spec2board/.env，已被 .gitignore 排除）。
没填 key 时跑分用 stub 桩模型，只验证管线结构，成绩不代表真实模型水平。

## 路线图

| 版本 | 内容 |
|---|---|
| V0.1 | 3 题闭环（计数器/FIFO/UART TX）+ 根因反馈 + 跑分表 + Streamlit 界面 |
| V0.2 | 开源能力整合：best-of-k（AutoChip）、专家指导检索+三臂对照（RTLFixer）、行号回溯（VerilogCoder）、修复配对（CraftRTL）、判卷协议公开（AutoBench） |
| V0.3 | 8 题库（+UART RX/SPI/PWM/消抖/序列检测）+ 四关判卷（+lint/综合）+ 32 注入样本；根因命中 32/32、行号定位 30/30 |
| V0.4 | 错题本资产化：修复检索 D 臂（检索标签命中 32/32）+ 跨会话根因画像 + 四臂 A/B/C/D 对照 |
| V0.5 | 已交付：题库扩到 15 题（+边沿/格雷码/分频/仲裁/移位/LFSR/七段译码）· 注入样本 32→60 条（根因命中 60/60、行号定位 57/57）· VerilogEval-Human 外部基准接入（协议自检 12/12）· pass@k 无偏估计面板 · 一键安装包 `scripts/make_dist.py` |
| V0.6 | 真模型成绩入库（四臂 + pass@k + 外部基准全量）、bug 分类学接入看板筛选与聚类、错题本按班级/年级出报告 |
| V1.0 | 真烧板（Tang Nano 9K）+ 用户上传模块 + 案例库 RAG + 开源发布 |

## Related work

- [AutoChip](https://github.com/shailja-thakur/AutoChip)：LLM + iverilog 反馈循环（2023），反馈构造方式的学习对象，引用为 related work，不吹首创
- RTLFixer（NVlabs, DAC'24）：报错归类 + 专家指导检索，本项目 knowledge.py 的同思路轻量实现
- VerilogCoder（NVlabs, AAAI'25）：AST 波形回溯定位，本项目 trace.py 的零依赖等价版
- CraftRTL（ICLR'25）：定向错误注入造修复配对数据，本项目 inject_bugs.py 的方法来源；repair 检索 D 臂是其语料的推理期用法
- VerilogEval / RTLLM：NVIDIA 等基准题库，V0.5 接入当外部基准
- 命名避开 Spec2（海外商业闭源同名产品）；候选名：VeriCoach / ChipBuddy / 电路陪练

## License

MIT（见 [LICENSE](LICENSE)）。题库、判卷器、错题本资产随仓库公开，欢迎在此基础上做真板子。
