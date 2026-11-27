"""core/feedback.py — 根因分析 + 错题本构造（核心技术）

判卷器只说"哪里错了"，根因分析要说清"为什么错、该改哪一处"。
喂给 LLM 的反馈质量直接决定修复率，这张对比表是本项目"不是 harness"的证据，
所以四种风格都保留，跑 A/B/C/D 时唯一变化的就是这一个参数：

    build_feedback(result, style="root_cause")  # 根因错题本 + 行号级代码定位
    build_feedback(result, style="guided")      # 再加专家指导检索（借鉴 RTLFixer）
    build_feedback(result, style="repair")      # 错题本历史修复配对检索（借鉴 CraftRTL）
    build_feedback(result, style="raw")         # 对照组：原样转发报错

规则表由 eval/inject_bugs.py 注入的 12 个真实失败样本反推而来，
命中率可用 eval/score_rootcause.py 对着 ground-truth 标签自动打分；
代码定位的行号命中率可用 eval/score_trace.py 对着注入行自动打分。
"""
from __future__ import annotations

import re

from core.judge import JudgeResult
from core.knowledge import build_guidance_block
from core.retrieval import build_repair_block, retrieve_repairs
from core.trace import render_trace, trace_all

STYLES: dict[str, str] = {
    "raw": "raw 对照（只转发报错）",
    "root_cause": "根因错题本 + 代码定位",
    "guided": "根因 + 专家指导检索",
    "repair": "修复检索（错题本 D 臂）",
}

# (标签…, 触发关键词…, 根因结论, 修法提示)。按顺序匹配，每条失败只取第一条命中规则。
RULES: list[tuple[tuple[str, ...], tuple[str, ...], str, str]] = [
    (("syntax", "compile_error"), ("编译失败", "syntax error", "error:"),
     "代码没通过 iverilog 编译，仿真一行都没跑起来。此时谈不上功能对错。",
     "对着报文里的 `文件名:行号:` 逐条修：漏 endmodule / 漏分号 / 参数化模块 "
     "`#(...)` 括号不匹配 / 用了 `logic`、`always_ff` 等 SV 语法。"),
    (("timeout", "combinational_loop"), ("超时击杀", "TIMEOUT"),
     "仿真被硬超时击杀：要么 testbench 在等一个 DUT 永远不会驱动的信号，"
     "要么存在组合逻辑环 / 时钟停跳。",
     "先查状态机有没有走不到退出条件的分支，再查 assign 语句是否自我依赖。"),
    (("reset", "async_reset_missing"), ("异步复位", "复位期间", "立即清", "复位必须", "复位种子"),
     "复位做成了同步复位，或敏感表漏了 `negedge rst_n`，"
     "导致复位不是“立刻”生效而与 clk 挂钩。",
     "写成 `always @(posedge clk or negedge rst_n)`，并在 `if (!rst_n)` 分支里给"
     "所有输出寄存器赋初值。"),
    (("enable", "condition_missing"), ("en=0", "使能"),
     "使能信号没有真正门控住操作，模块在 en=0 时仍然在动。",
     "把 en 放进条件分支 `else if (en)`，en=0 时保持原值（不要隐式写进 else）。"),
    (("wrap", "boundary"), ("回绕", "wrap", "15→0"),
     "计数到边界被钳位/饱和，而不是按位宽自然溢出回绕。",
     "定宽寄存器直接 `count <= count + 1` 就会 15→0；删掉 `if (count == MAX)` 的钳位。"),
    (("read_pointer", "off_by_one", "fwft"), ("顺序错乱", "读出应为", "混入队列"),
     "读口取的不是当前队头：指针先推进了才输出，或输出打到了写指针上。",
     "FWFT 读应组合输出 `assign rdata = mem[rd_ptr]`，rd_ptr 只在弹出那拍加 1。"),
    (("concurrent_rw", "count_update"), ("弹一写一", "守恒", "同时读"),
     "同一拍既读又写的分支被漏掉，count 只按单写/单读两种情况更新。",
     "按 `{do_wr, do_rd}` 三态讨论：`2'b10`→+1、`2'b01`→-1、`2'b11`→不变。"),
    (("overflow", "full_flag"), ("满时", "必须被丢弃", "full"),
     "写使能没被满标志拦截，满状态下写入覆盖了旧数据。",
     "`do_wr = wr_en && !full`；注意若规格要求满时同拍在读要“"
     "弹一写一”，条件应写成 `wr_en && (!full || do_rd)`。"),
    (("underflow", "empty_flag"), ("空读", "下溢", "empty"),
     "读使能没被空标志拦截，空队列仍在弹出，读指针/count 下溢。",
     "`do_rd = rd_en && !empty`，count 用无符号比较兜住 0。"),
    (("bit_order", "msb_first"), ("MSB",),
     "移位输出方向反了：MSB first 的协议（如 SPI）被按 LSB first 发出。",
     "MSB first：`mosi <= sh[7]; sh <= {sh[6:0], 1'b0};` 取位与移位方向必须配套。"),
    (("bit_order", "lsb_first"), ("LSB", "位序", "高位先发"),
     "移位方向反了，先发最高位而不是最低位。",
     "LSB first：`tx <= shifter[0]; shifter <= {1'b1, shifter[8:1]};`"),
    (("baud_rate", "off_by_one"), ("波特率", "个位宽"),
     "波特率分频差一拍：位宽比较用成了 BIT_CLKS 而非 BIT_CLKS-1，"
     "每位多占一个时钟，误差会沿整帧累积。",
     "`if (baud_cnt == BIT_CLKS - 1)` 才算一位结束，并在该拍把 baud_cnt 清 0。"),
    (("start_bit", "frame_format"), ("起始位", "一直为高"),
     "起始位没拉低：接受发送请求的那一拍没把 tx 置 0，"
     "或空闲分支里的 `tx <= 1'b1` 又把它盖回去了。",
     "在 `tx_start` 生效那拍同时置 `tx <= 1'b0` 与 `busy <= 1'b1`，"
     "并保证空闲态的默认赋值不覆盖起始位。"),
    (("handshake", "busy_flag"), ("busy", "第二帧", "重复请求"),
     "握手标志位状态机退出条件错，busy 一直不释放，后续请求全被吃掉。",
     "在最后一位（停止位）结束的同一拍 `busy <= 1'b0`，回空闲态。"),
    (("stop_bit", "frame_format"), ("停止位",),
     "停止位没检查：停止位为 0 的坏帧也被当成好帧收下。",
     "停止位中点复核 `rx == 1'b1` 才产生 data_valid；坏帧直接丢弃回空闲。"),
    (("overlap", "state_transition"), ("重叠",),
     "重叠匹配被漏：匹配成功后状态归零，而不是回退到最长重叠前缀。",
     "\"1011\" 匹配后后缀 \"1\" 仍是前缀：状态应回 S1 而不是 S0。"),
    (("fsm_transition", "state_skip"), ("状态转移",),
     "状态机转移表错：某个前缀分支跳错状态，导致漏配或误配。",
     "逐条对照规格转移表：每个状态的 0/1 分支都要落在正确的前缀进度上。"),
    (("cs_flag", "handshake"), ("cs_n",),
     "片选没释放：传输结束 cs_n 仍保持低，从设备会以为还被选中。",
     "收尾状态同拍 `cs_n <= 1'b1;` 并回空闲态。"),
    (("done_flag", "handshake"), ("done",),
     "完成标志没脉冲：传输做完了但 done 从不拉高，上游永远等不到。",
     "收尾状态 `done <= 1'b1;`，进程顶部默认 0 保证单周期。"),
    # "detect 应" 而非裸 "detect"：避免撞上模块名 edge_detect 的报文行
    (("valid_pulse", "handshake"), ("data_valid", "detect 应", "脉冲"),
     "成功标志没按单周期脉冲释放：拉高后保持，下游会重复采样同一次事件。",
     "时序进程顶部默认 `flag <= 1'b0;`，只在成功分支置 1 一拍。"),
    (("spi_mode", "cpha"), ("采样沿", "CPHA", "mode"),
     "SPI mode 错：miso 在错误的时钟沿采样（CPHA），收字节整体错一位。",
     "Mode 0 在 sclk 上升沿采 miso、下降沿切 mosi；两个沿的分工不能混搭。"),
    (("latch", "synth_latch"), ("Latch inferred",),
     "组合进程里有分支没赋值，综合器推断出 latch（电平敏感锁存）而非寄存器："
     "仿真可能碰巧对，但上板会因毛刺/透明锁存出错。",
     "时序逻辑改用 `always @(posedge clk or negedge rst_n)`；组合逻辑补全 else "
     "或在进程开头给默认赋值。"),
    (("synth_error", "unsynthesizable"), ("[synth]",),
     "综合关报错：不可综合结构、多驱动或冲突网络，仿真过了也上不了板。",
     "按报文里的信号名查驱动源：一个寄存器只能在一个 always 块里赋值；"
     "删掉 `#延时`、`initial` 赋值等仿真专用写法。"),
    (("width_mismatch", "lint"), ("[lint]",),
     "静态检查报位宽/隐式声明类警告：比较或拼接两侧位宽不一致，高位被静默截断。",
     "对齐两侧位宽（显式扩位或截位），未声明信号补 wire/reg 声明。"),
    (("period", "boundary"), ("检查周期",),
     "PWM 周期不是 256：计数器被钳位提前回绕，每周期少一拍。",
     "8 位计数器 `cnt <= cnt + 8'd1;` 在 255→0 自然回绕，不要加钳位。"),
    (("duty_cycle", "off_by_one"), ("占空比",),
     "占空比比较差一：`cnt <= duty` 会让每周期多一拍高电平。",
     "高电平条件是 `cnt < duty`：duty=0 全低、duty=255 时 255 拍高。"),
    (("polarity", "inverted"), ("极性",),
     "输出极性接反：高低电平与规格相反。",
     "核对比较方向 `<`/`>=` 与输出取反是否写反。"),
    (("debounce", "glitch", "threshold"), ("消抖", "毛刺"),
     "消抖缺失或阈值错：毛刺传到了输出，或稳定判定窗口太短。",
     "连续 STABLE 拍不一致才翻转输出；任何回跳清零计数；输入先过两级同步。"),
    (("edge_missing", "fall"), ("下降沿",),
     "下降沿检测缺失：fall 恒 0，降沿分支没写或被门控掉。",
     "查 fall 赋值：`fall = rst_n & ~sig_in & d1`，不得恒接 0。"),
    (("gray_code",), ("Gray",),
     "输出不是格雷码：直接发了二进制，相邻码字多位跳变。",
     "`gray = cnt ^ (cnt >> 1)`；二进制与格雷码不得混发。"),
    (("priority",), ("优先级",),
     "仲裁优先级顺序错：固定优先级链与规格次序不符或漏分支。",
     "if/else 链按规格优先级次序写（本题 req0 最高），不得反序或跳分支。"),
    (("onehot",), ("独热",),
     "授权非独热：多位同时授权或把 req 直透到 grant。",
     "grant 至多 1 位置 1：优先级链选一位，不得 `grant = req`。"),
    (("valid_level",), ("grant_valid",),
     "grant_valid 不跟随 grant：无请求时仍为 1。",
     "`assign grant_valid = |grant;`，不得恒接 1。"),
    (("shift_amount", "off_by_one"), ("移位量",),
     "移位量差一或补位错：逻辑右移用了算术右移、移位量被加减 1。",
     "逻辑右移用 `>>` 补 0；移位量直接用 shamt，shamt=0 必须直通。"),
    (("rotate",), ("循环",),
     "循环移位回补错：移出位没有回补，退化成逻辑移位。",
     "循环左移 `(data << shamt) | (data >> (8-shamt))`，右移对称；回补项不得丢。"),
    (("lfsr_taps",), ("多项式",),
     "LFSR 多项式 taps 错：反馈异或项与规格不符。",
     "对照 taps 逐项：fb = q[7]^q[5]^q[4]^q[3]，左移入 fb。"),
    (("lfsr_seed",), ("种子",),
     "复位种子错：装了全 0，LFSR 锁死在全 0 状态。",
     "复位装非零种子（本题 0x01）；全 0 是 LFSR 的禁态。"),
    (("decode_table",), ("真值表",),
     "译码真值表表项错：个别数字段码与共阳表不符。",
     "逐条对照共阳低有效表（0=0x40 … F=0x0E），不得凭印象写个别表项。"),
]

NOISE = re.compile(r"^\s*\+\s*(where|info|error).*")
# 判卷日志里会带上被判定文件的路径（如 reports/mutants/t01_counter4__sync_reset_only.v），
# 而注入样本的文件名里写著 bug 名——规则若匹配到它，命中率就是自己抄自己答案。
PATHISH = re.compile(
    r"[^\s\"'()]*[/\\][^\s\"'()]*\.(?:v|sv|py|vvp)\b[^\s\"'()]*"
    r"|[A-Za-z0-9_]+__[A-Za-z0-9_]+\.(?:v|sv)\b[^\s\"'()]*")


def _matchable(text: str) -> str:
    """剥掉源码文件路径引用，只留断言本身的可读证据，防止规则从 bug 文件名偷到答案。

    只删「含路径分隔符且带 .v/.sv/.py 扩展名」的 token：`8/16`、`MSB/LSB`、
    `t_ready/t_valid` 这类真证据里没有扩展名，不能一并抹掉。
    """
    return PATHISH.sub(" ", text)



def _clean(text: str, max_lines: int = 4) -> str:
    """压掉 cocotb 的 `+ where LogicArray(...)` 之类噪声，只留人话。"""
    kept = [ln.rstrip() for ln in text.splitlines()
            if ln.strip() and not NOISE.match(ln)]
    return "\n".join(kept[:max_lines])


def _num_diff(text: str) -> str | None:
    """从"期望 X，实际 Y"里提取数值差，给一条通用推断。"""
    m = re.search(r"(?:期望|应为|保持|应)\s*(0x)?([0-9a-fA-F]+)[，,].{0,8}?实际\s*(0x)?([0-9a-fA-F]+)", text)
    if not m:
        return None
    base = 16 if m.group(1) or m.group(3) else 10
    exp, got = int(m.group(2), base), int(m.group(4), base)
    if exp == got:
        return None
    if abs(exp - got) == 1:
        return f"期望 {exp} / 实际 {got} 只差 1 —— 典型的指针或计数器起点差一，先查 `+1` 的时机。"
    if (exp ^ got) == (1 << max(exp.bit_length(), got.bit_length())) - 1:
        return f"期望 {exp} / 实际 {got} 按位相反 —— 某个标志或取反逻辑接反了。"
    return f"期望 {exp} / 实际 {got} —— 数值系统性偏离，多半是数据通路取错源或提前/滞后一拍。"


def analyze(result: JudgeResult) -> list[tuple[list[str], str, str]]:
    """逐条失败给出 (根因标签, 结论, 修法)，供错题本与命中率打分共用。

    每条失败可命中多条规则：标签取并集（打分用 gt ⊆ pred，多命中不判错），
    结论/修法取第一条命中的规则（展示保持唯一）。
    """
    hits: list[tuple[list[str], str, str]] = []
    for raw in result.failures:
        fail = _matchable(raw)
        matched = [r for r in RULES if any(k in fail for k in r[1])]
        if matched:
            tags, verdict, fix = matched[0][0], matched[0][2], matched[0][3]
            all_tags = list(dict.fromkeys(t for r in matched for t in r[0]))
            hits.append((all_tags, verdict, fix))
        else:
            hits.append((["unknown"],
                         "未能自动归类，需人工比对规格。",
                         "逐条核对该用例覆盖的规格条款（端口时序/边界/复位行为）。"))
    return hits


def build_feedback(result: JudgeResult, style: str = "root_cause",
                   passed_names: list[str] | None = None,
                   rtl_code: str | None = None,
                   tb_code: str | None = None,
                   task: str | None = None) -> str:
    """把失败信息压缩成精准错题本；全过时返回空串。

    rtl_code / tb_code 提供时追加行号级代码定位（VerilogCoder 式信号回溯）；
    style="guided" 再追加按根因检索到的专家指导与正确写法片段（RTLFixer 式 RAG）；
    style="repair" 不做当前根因分析，改检索错题本历史修复配对（CraftRTL 式 D 臂），
    此时 task 用于同题加权。
    """
    if result.ok:
        return ""

    if style == "raw":  # 对照组：通用 Agent 的转发式反馈
        return "仿真没通过，报错如下，请修复：\n" + "\n".join(
            _clean(f) for f in result.failures)

    if style == "repair":  # D 臂：报错原样 + 历史修复配对检索，不含当前根因分析
        cases = retrieve_repairs(task or "", result.failures)
        return "\n".join(
            ["# 判卷未通过 —— 错题本修复检索（D 臂）", "",
             "当前报错（原样转发）：",
             *[_clean(f) for f in result.failures], "",
             build_repair_block(cases), "",
             "## 输出要求", "只输出修改后的**完整** Verilog 模块，不要解释、不要省略原有正确逻辑；"
             "模块名、端口名、端口方向与位宽必须与规格完全一致。"])

    lines = ["# 判卷未通过 —— 错题本", ""]
    static = [f for f in result.failures if f.startswith(("[lint]", "[synth]"))]
    if not result.compiled:
        lines += ["**阶段：编译失败**（仿真未运行）", ""]
    elif result.failed:
        stage = f"**阶段：仿真失败**（{result.passed} 过 / {result.failed} 败）"
        if static:
            stage += " + 静态关未过"
        lines += [stage, ""]
    else:
        lines += ["**阶段：仿真全过但静态关未过**（lint/综合，上板会出问题）", ""]

    hits = analyze(result)
    traces = (trace_all(rtl_code, tb_code, result.failures)
              if rtl_code and tb_code and result.compiled else [])
    for i, (fail, (tags, verdict, fix)) in enumerate(zip(result.failures, hits), 1):
        is_static = fail.startswith(("[lint]", "[synth]"))
        head = (fail.split("]")[0] + "]") if is_static else fail.split(":")[0]
        label = "静态关" if is_static else "失败用例"
        lines += [f"## {i}. {label} `{head}`  〔{', '.join(tags)}〕",
                  f"- 现象：{_clean(fail)}"]
        diff = _num_diff(fail)
        if diff:
            lines.append(f"- 数值线索：{diff}")
        lines += [f"- 推断根因：{verdict}", f"- 修改方向：{fix}"]
        if i - 1 < len(traces):
            loc = render_trace([traces[i - 1]])
            if loc:
                lines.append(loc)
        lines.append("")

    if passed_names is None:
        passed_names = result.passes
    if passed_names:
        lines += ["## 已通过（改动时不得破坏）",
                  "这些用例现在是绿的，修 bug 时别把它们带崩（回归）：",
                  *[f"- {n}" for n in passed_names], ""]

    if result.compiled and len(result.failures) >= 3:
        lines += ["## 提示", "全线失败通常不是局部逻辑错，"
                  "先怀疑模块名/端口/时钟复位这类框架级问题是否对上了规格。", ""]

    if style == "guided":
        tags = [t for ts, _, _ in hits for t in ts]
        lines += [build_guidance_block(tags), ""]

    lines += ["## 输出要求", "只输出修改后的**完整** Verilog 模块，不要解释、不要省略原有正确逻辑；"
              "模块名、端口名、端口方向与位宽必须与规格完全一致。"]
    return "\n".join(lines)
