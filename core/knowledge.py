"""core/knowledge.py — 专家指导库（RAG-lite，借鉴 NVlabs/RTLFixer）

RTLFixer 的做法：把编译/仿真报错归类，再按类别检索"人工专家指导"喂回模型，
比单纯转发报错的修复率高得多。这里把同一思路搬到功能级根因上：
每条根因标签挂一段专家经验 + 一段正确写法片段，命中即检索拼接。

与 feedback.py 的分工：
    feedback.RULES   说"这是什么病"（分类 + 结论）
    knowledge.GUIDANCE 说"这类病该怎么治"（可抄的正确写法 + 易错点）

纯本地字典，零依赖、断网可用；条目的 source 字段标注经验出处，便于答辩引用。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Guidance:
    tag: str
    title: str
    points: tuple[str, ...]
    snippet: str
    source: str


GUIDANCE: dict[str, Guidance] = {
    "compile_error": Guidance(
        "compile_error", "编译期错误：先让代码能跑起来",
        ("iverilog 的 `文件:行号:` 是唯一可信坐标，逐条修，不要凭印象重写整块。",
         "本项目判卷器只收 Verilog-2001：`logic` / `always_ff` / `always_comb` / 接口"
         "一律换成 `reg` / `wire` / `always @(posedge clk)`。",
         "参数化实例 `#(.W(8))` 的括号、`endmodule`、每个 `begin` 配对的 `end` 是三大高频漏项。"),
        "module counter4 (\n"
        "    input  wire clk,\n"
        "    input  wire rst_n,\n"
        "    output reg [3:0] count\n"
        ");\n"
        "    always @(posedge clk or negedge rst_n) begin\n"
        "        if (!rst_n) count <= 4'd0;\n"
        "        else        count <= count + 4'd1;\n"
        "    end\n"
        "endmodule",
        "RTLFixer（NVlabs, DAC'24）：约 55% 的 LLM Verilog 错误是语法错，RAG+ReAct 修掉 98.5%"),
    "timeout": Guidance(
        "timeout", "仿真被硬超时击杀",
        ("先分清是 testbench 在等一个永远不来的信号，还是 DUT 自己锁死。",
         "状态机必须有可达的退出分支：检查每个状态的转移条件是否覆盖了所有输入组合。",
         "组合环自查：`assign a = b; assign b = a;` 这类互相依赖会让仿真时间停住。"),
        "// 状态机退出条件要可达：忙等必须有超时或结束标志\n"
        "always @(posedge clk) begin\n"
        "    if (done) state <= IDLE;   // 不能只写 if (start) state <= RUN;\n"
        "end",
        "AutoChip（TODAES'25）：反馈循环需配硬超时，否则死循环会吃掉整轮预算"),
    "reset": Guidance(
        "reset", "异步复位没做成异步",
        ("敏感表必须同时含时钟沿与复位沿：`always @(posedge clk or negedge rst_n)`。",
         "复位分支要给**所有**输出寄存器赋初值，漏一个就会在复位期间留下 X。",
         "复位分支里不要写使能条件，`if (!rst_n)` 必须是最高优先级、无条件生效。"),
        "always @(posedge clk or negedge rst_n) begin\n"
        "    if (!rst_n) begin\n"
        "        count <= 4'd0;\n"
        "        busy  <= 1'b0;\n"
        "    end else if (en) begin\n"
        "        count <= count + 4'd1;\n"
        "    end\n"
        "end",
        " Understanding and Mitigating Errors of LLM-Generated RTL Code（arXiv 2508.05266）：电路概念误解类错误"),
    "enable": Guidance(
        "enable", "使能没有真正门控",
        ("en=0 时寄存器必须**保持原值**：不写 else 分支才是保持，写了 else 就是改写。",
         "使能要门控的是“操作”，不是“输出显示”——把 en 放进 `else if (en)` 而不是输出级。",
         "多信号联动时，en 要同时门控计数器与派生标志，否则会出现 count 不动但 full 乱跳。"),
        "always @(posedge clk or negedge rst_n) begin\n"
        "    if (!rst_n)   count <= 4'd0;\n"
        "    else if (en)  count <= count + 4'd1;  // en=0 时什么都不写 = 保持\n"
        "end",
        "CraftRTL（ICLR'25）：定向错误注入 + 修复配对数据里最高频的一类功能错"),
    "wrap": Guidance(
        "wrap", "边界回绕 vs 饱和",
        ("定宽寄存器加法天然回绕：`count <= count + 4'd1;` 在 15 之后自动回 0，不需要任何 if。",
         "看到 `if (count == MAX) count <= MAX;` 就是饱和语义，与“回绕”规格直接冲突。",
         "位宽是回绕的模：4 位模 16、5 位模 32。要改回绕点只能改位宽，不能加钳位。"),
        "reg [3:0] count;\n"
        "always @(posedge clk) count <= count + 4'd1;  // 15 -> 0 自动回绕\n"
        "// 错误写法：count <= (count == 4'd15) ? 4'd15 : count + 4'd1;  // 这是饱和",
        "VerilogEval / HDLBits 计数器题族：wrap 与 saturate 是两种必须区分的规格语义"),
    "read_pointer": Guidance(
        "read_pointer", "FWFT 读口取错地址",
        ("FWFT（First-Word-Fall-Through）要求 rdata **组合输出当前队头**：`assign rdata = mem[rd_ptr];`。",
         "rd_ptr 只在真正弹出那一拍加 1；先加再输出等于永远读下一个，整队错位一格。",
         "读口不要打到写指针上，也不要在读口加寄存器打拍（那就变成 standard read 了）。"),
        "assign rdata = mem[rd_ptr];        // 组合输出队头，rd_en 来之前就已有效\n"
        "always @(posedge clk) begin\n"
        "    if (do_rd) rd_ptr <= rd_ptr + 4'd1;   // 只在弹出那拍推进\n"
        "end",
        "VerilogCoder（NVlabs, AAAI'25）：AST 波形回溯定位到的典型“取错源”功能错"),
    "concurrent_rw": Guidance(
        "concurrent_rw", "同拍读写的 count 更新",
        ("把 `{do_wr, do_rd}` 当 2 位状态穷举：10→+1、01→-1、11→不变、00→不变。",
         "“弹一写一”是 FIFO 满时仍能吞吐的关键：满 && 同拍在读 → 允许写入，count 守恒。",
         "漏掉 11 分支（落到 default 减 1）会让 count 单调下溢，后续 full/empty 全错。"),
        "case ({do_wr, do_rd})\n"
        "    2'b10:   count <= count + 5'd1;\n"
        "    2'b01:   count <= count - 5'd1;\n"
        "    default: count <= count;      // 2'b11 弹一写一 / 2'b00 都不动\n"
        "endcase",
        "RTLLM（HKUST）FIFO 题族：并发读写守恒是区分“能跑”与“正确”的分水岭"),
    "overflow": Guidance(
        "overflow", "满时写入必须被拦截",
        ("写使能要被满标志门控：`do_wr = wr_en && !full`，否则新数据覆盖旧数据。",
         "若规格允许“满时同拍在读也收”，条件应是 `wr_en && (!full || do_rd)`。",
         "full 是组合标志 `assign full = (count == DEPTH);`，不要打拍，否则慢一拍会多收一个。"),
        "wire do_rd = rd_en && (count != 5'd0);\n"
        "wire do_wr = wr_en && (count != 5'd16 || do_rd);  // 满时同拍在读 → 弹一写一\n"
        "assign full  = (count == 5'd16);",
        "Understanding and Mitigating Errors…（arXiv 2508.05266）：规格误解类错误的代表"),
    "underflow": Guidance(
        "underflow", "空读必须被忽略",
        ("读使能要被空标志门控：`do_rd = rd_en && !empty`，空队列弹出会让指针/count 下溢。",
         "无符号 count 减到 0 以下会回绕成最大值，full/empty 随之全乱，错误会放大到整队。",
         "空读时 rdata 可以是任意值，但 count 与指针必须纹丝不动。"),
        "wire do_rd = rd_en && (count != 5'd0);\n"
        "assign empty = (count == 5'd0);\n"
        "// 错误写法：wire do_rd = rd_en;  // 空读也弹 → count 下溢",
        "CraftRTL（ICLR'25）：边界条件（空/满）是合成修复数据的主力来源"),
    "bit_order": Guidance(
        "bit_order", "串行位序：LSB first",
        ("UART 是 LSB first：先发 shifter[0]，再右移 `{1'b1, shifter[8:1]}`。",
         "移位方向与取位必须配套：取 [0] 配右移，取 [最高] 配左移；混搭就是位序反了。",
         "移入的填充位要与空闲电平一致（UART 空闲为 1，所以补 1'b1）。"),
        "tx      <= shifter[0];                  // LSB first\n"
        "shifter <= {1'b1, shifter[8:1]};        // 右移，高位补 1\n"
        "// 错误写法：tx <= shifter[8]; shifter <= {shifter[7:0], 1'b1};  // 这是 MSB first",
        "VerilogEval-Human UART 题族：位序错在波形上表现为整帧镜像"),
    "baud_rate": Guidance(
        "baud_rate", "波特率分频差一拍",
        ("计数从 0 开始，数到 BIT_CLKS-1 才是满一位：`if (baud_cnt == BIT_CLKS - 1)`。",
         "比较用 BIT_CLKS 会让每位多占一个时钟，误差沿整帧累积，最后一位偏得最多。",
         "命中那一拍必须同时清 0 计数器并推进位索引，两件事不能分拍做。"),
        "if (baud_cnt == BIT_CLKS - 1) begin\n"
        "    baud_cnt <= 0;\n"
        "    bit_idx  <= bit_idx + 4'd1;\n"
        "end else begin\n"
        "    baud_cnt <= baud_cnt + 1;\n"
        "end",
        "RTLFixer（NVlabs）：off-by-one 属“知识不足”类，检索专家指导比转发报错有效"),
    "start_bit": Guidance(
        "start_bit", "起始位没拉低",
        ("接受发送请求那一拍就要 `tx <= 1'b0`，起始位与 busy 置位同拍发生。",
         "空闲分支里的默认 `tx <= 1'b1` 优先级若高于起始位赋值，会把刚拉低的线又盖回去。",
         "自查方法：看波形上 tx_start 后第一个位周期是不是低电平，不是就是被覆盖了。"),
        "if (tx_start && !busy) begin\n"
        "    busy    <= 1'b1;\n"
        "    tx      <= 1'b0;      // 立即进入起始位\n"
        "    shifter <= tx_data;\n"
        "end",
        "VerilogCoder（NVlabs, AAAI'25）：把“某周期电平与预期不符”翻译成自然语言再修"),
    "handshake": Guidance(
        "handshake", "busy 不释放，后续请求被吃掉",
        ("停止位结束的同一拍 `busy <= 1'b0`，状态机回空闲，才能接下一帧。",
         "busy 的置位与清零必须在互斥分支里，否则会出现“永远忙”或“永远闲”。",
         "握手类 bug 的典型症状：第一帧全对、第二帧全错——先查退出条件而不是数据通路。"),
        "STOP: begin\n"
        "    tx   <= 1'b1;        // 停止位\n"
        "    busy <= 1'b0;        // 同拍释放，回空闲\n"
        "    state <= IDLE;\n"
        "end",
        "AutoChip（TODAES'25）：状态机退出条件是反馈循环里最难自修的一类"),
    "latch": Guidance(
        "latch", "组合进程推断出 latch",
        ("组合 always 块里每个分支都要给输出赋值：漏 else 就会推断出电平敏感锁存。",
         "寄存器请用 `always @(posedge clk or negedge rst_n)`；`always @*` 只写纯组合。",
         "latch 在仿真里可能碰巧对，但上板后透明锁存会放大毛刺，综合关必须拦下。"),
        "// 错误：always @* if (en) q <= d;   // 漏 else → latch\n"
        "always @* begin\n"
        "    q = d;          // 默认赋值兜底\n"
        "    if (en) q = d;\n"
        "end\n"
        "// 或干脆时序化：always @(posedge clk) if (en) q <= d;",
        "yosys proc_dlatch 的 Latch inferred 告警；可综合编码规范的第一条红线"),
    "synth_error": Guidance(
        "synth_error", "综合关报错：不可综合/多驱动",
        ("一个 reg 只能在一个 always 块里赋值，多驱动会让综合器报冲突网络。",
         "`#延时`、`initial` 赋初值、`force/release` 是仿真专用写法，综合不接受。",
         "先跑 `yosys -p 'read_verilog x.v; synth -top m; check'` 自查，再交判卷。"),
        "// 错误：两个 always 块都给 q 赋值\n"
        "always @(posedge clk) q <= a;\n"
        "// 正确：单一驱动源\n"
        "always @(posedge clk or negedge rst_n)\n"
        "    if (!rst_n) q <= 0; else q <= a;",
        "yosys check -assert 的多驱动/冲突网络诊断；RTL-CLAW 工具链可换但综合语义不变"),
    "width_mismatch": Guidance(
        "width_mismatch", "位宽不匹配被静默截断",
        ("比较/拼接/赋值两侧位宽要对齐：iverilog -Wall 会报 width 类警告。",
         "截位要显式写 `sig[7:0]`，扩位要显式 `{2'b0, sig}`，别靠隐式规则。",
         "未声明就用的信号会被当 1 位隐式 wire，高位全丢——先补声明。"),
        "wire [8:0] sum9 = {1'b0, a8} + {1'b0, b8};  // 显式扩位再相加\n"
        "assign overflow = sum9[8];               // 显式取进位位",
        "iverilog -Wall 静态警告；VerilogEval 错误分析里位宽类占显著比例"),
    "msb_first": Guidance(
        "msb_first", "MSB first 协议被发成 LSB first",
        ("SPI 默认 MSB first：先送 sh[7]，左移 `{sh[6:0], 1'b0}`。",
         "取位与移位方向配套：取 [7] 配左移、取 [0] 配右移；混搭即镜像。",
         "UART 才是 LSB first——协议不同位序不同，先看清规格再写移位器。"),
        "mosi  <= tx_sh[7];               // MSB first\n"
        "tx_sh <= {tx_sh[6:0], 1'b0};     // 左移\n"
        "// 错误：mosi <= tx_sh[0]; tx_sh <= {1'b0, tx_sh[7:1]};  // 这是 LSB first",
        "VerilogEval-Human SPI 题族：位序错在波形上表现为整字节镜像"),
    "stop_bit": Guidance(
        "stop_bit", "停止位必须复核",
        ("8N1 的停止位为高是帧合法的必要条件，中点复核 rx==1 才收帧。",
         "坏帧（停止位=0）直接丢弃回空闲，不得产生 data_valid。",
         "起始位中点复核防毛刺、停止位中点复核防坏帧，两道复核缺一不可。"),
        "STOP: if (cnt == BIT_CLKS - 1) begin\n"
        "    state <= IDLE;\n"
        "    if (rx == 1'b1) begin data <= sh; data_valid <= 1'b1; end\n"
        "end",
        "UART 8N1 帧格式规范；CraftRTL 帧格式类注入的代表"),
    "valid_pulse": Guidance(
        "valid_pulse", "成功标志要单周期脉冲",
        ("时序进程顶部默认 `flag <= 1'b0;`，成功分支只置 1 一拍。",
         "保持高电平会让下游把一次事件重复计数（FIFO 写多次、中断重复触发）。",
         "默认赋值写在 else 分支开头，复位分支里也要清 0。"),
        "always @(posedge clk or negedge rst_n) begin\n"
        "    if (!rst_n) data_valid <= 1'b0;\n"
        "    else begin\n"
        "        data_valid <= 1'b0;      // 默认单周期\n"
        "        if (frame_ok) data_valid <= 1'b1;\n"
        "    end\n"
        "end",
        "AutoChip（TODAES'25）：握手标志类错误靠反馈循环最难自修，需显式提示"),
    "cs_flag": Guidance(
        "cs_flag", "片选收尾必须释放",
        ("传输结束同拍 `cs_n <= 1'b1;`，从设备靠 cs 上升沿界定帧边界。",
         "cs_n 一直低会让从设备把下一次传输误认为同一帧的延续。",
         "cs 的拉低与拉高分别放在接受请求与收尾两个互斥分支。"),
        "FIN: begin\n"
        "    cs_n    <= 1'b1;      // 收尾释放片选\n"
        "    done    <= 1'b1;\n"
        "    rx_data <= rx_sh;\n"
        "    state   <= IDLE;\n"
        "end",
        "SPI 协议帧形规范；RTLLM 外设题族的握手类错误"),
    "done_flag": Guidance(
        "done_flag", "done 脉冲是上游的唯一完成信号",
        ("收尾状态 `done <= 1'b1;`，配合顶部默认 0 形成单周期脉冲。",
         "done 从不拉高时上游会死等——仿真表现为超时而非数据错。",
         "第一帧对、第二帧死等：先查 done/busy 的退出条件，再查数据通路。"),
        "always @(posedge clk) begin\n"
        "    done <= 1'b0;             // 默认\n"
        "    if (state == FIN) done <= 1'b1;\n"
        "end",
        "AutoChip（TODAES'25）：状态机退出条件是反馈循环里最难自修的一类"),
    "spi_mode": Guidance(
        "spi_mode", "SPI Mode 0 的两沿分工",
        ("CPOL=0：sclk 空闲低；CPHA=0：上升沿采样、下降沿切换。",
         "主设备上升沿采 miso，从设备就在下降沿换 miso——两边沿分工互补。",
         "采样沿写反时接收字节整体错一位，波形上 miso 与采样点错半格。"),
        "if (ph == HALF - 1) begin          // 上升沿：采样\n"
        "    sclk  <= 1'b1;\n"
        "    rx_sh <= {rx_sh[6:0], miso};\n"
        "end else if (ph == 2 * HALF - 1) begin  // 下降沿：切换\n"
        "    sclk <= 1'b0;\n"
        "    mosi <= next_bit;\n"
        "end",
        "SPI Mode 0/1/2/3 规范；VerilogCoder 波形回溯可定位到错沿采样"),
    "duty_cycle": Guidance(
        "duty_cycle", "占空比比较是 < 不是 <=",
        ("`cnt < duty`：duty=0 全低、duty=255 时 256 拍里 255 拍高。",
         "`cnt <= duty` 每周期多一拍高，duty=0 时也会漏出一拍高电平。",
         "周期 256 与 8 位 duty 配套：高电平拍数恰好等于 duty 值。"),
        "assign pwm_out = en && (cnt < duty);   // 不是 <=\n"
        "// duty=0 → 恒低；duty=255 → 255/256 高",
        "RTLLM PWM 题族：边界差一是占空比类错误的主力"),
    "period": Guidance(
        "period", "周期靠位宽自然回绕",
        ("8 位计数器 255→0 自然回绕，周期严格 256，不需要任何 if。",
         "看到 `cnt == 254 ? 0 : cnt+1` 就是周期 255，与规格差一拍。",
         "要改周期只能改位宽或加分频，不能靠钳位比较值。"),
        "always @(posedge clk or negedge rst_n)\n"
        "    if (!rst_n) cnt <= 8'd0;\n"
        "    else if (en) cnt <= cnt + 8'd1;   // 255 -> 0 自动回绕",
        "VerilogEval 计数器题族：wrap 与 saturate/clamp 是必须区分的语义"),
    "polarity": Guidance(
        "polarity", "输出极性核对",
        ("高有效还是低有效先看规格：PWM 高电平拍数 = duty。",
         "比较方向 `<` 写成 `>=` 就是极性反：duty=1 时几乎全高。",
         "极性错的波形特征是占空比互补（high% = 100% - 期望%）。"),
        "assign pwm_out = en && (cnt < duty);    // 高有效\n"
        "// 错误：assign pwm_out = en && (cnt >= duty);  // 极性反",
        "Understanding and Mitigating Errors…（arXiv 2508.05266）：规格误解类"),
    "debounce": Guidance(
        "debounce", "消抖三件套：同步、计数、回跳清零",
        ("异步输入先过两级触发器同步，再参与判定（防亚稳态传播）。",
         "连续 STABLE 拍与当前输出不一致才翻转；中途任何回跳清零计数。",
         "阈值减半或不清零时，短毛刺会累积成误翻转——毛刺用例必炸。"),
        "if (btn_d2 == btn_out) cnt <= 0;          // 回跳清零\n"
        "else if (cnt == STABLE - 1) begin\n"
        "    btn_out <= btn_d2;\n"
        "    cnt     <= 0;\n"
        "end else cnt <= cnt + 1;",
        "按键消抖经典结构；CraftRTL 边界/阈值类注入的代表"),
    "overlap": Guidance(
        "overlap", "重叠匹配的回退状态",
        ("序列检测允许重叠时，匹配成功后回退到\"最长既是后缀又是前缀\"的状态。",
         "\"1011\" 的后缀 \"1\" 是前缀 → 回 S1；归零 S0 会漏掉重叠的第二次匹配。",
         "KMP 失效函数思想：回退点只取决于已匹配串本身，与输入无关。"),
        "S3: if (din) begin\n"
        "    detect <= 1'b1;      // 匹配 \"1011\"\n"
        "    state  <= S1;        // 重叠后缀 \"1\"\n"
        "end else state <= S2;",
        "HDLBits 序列检测题族：overlap 与 non-overlap 是两种规格语义"),
    "fsm_transition": Guidance(
        "fsm_transition", "状态转移表逐条核对",
        ("每个状态的 0/1 两个分支都要落在正确的前缀进度上，漏一条就漏配。",
         "前缀进度含义：S1=\"1\"、S2=\"10\"、S3=\"101\"；跳错状态=进错前缀。",
         "自查法：把规格转移表抄成 case 骨架再填分支，不要凭印象写。"),
        "S0: state <= din ? S1 : S0;\n"
        "S1: state <= din ? S1 : S2;\n"
        "S2: state <= din ? S3 : S0;   // \"10\"+1 → \"101\"\n"
        "S3: state <= din ? S1 : S2;   // 匹配后重叠回退",
        "VerilogEval FSM 题族：转移表错是状态机类错误的第一大类"),
    "unknown": Guidance(
        "unknown", "未能自动归类",
        ("回到规格逐条核对：端口名/方向/位宽、复位极性、时钟沿、边界语义。",
         "把失败用例的输入序列在纸上跑一遍，对比期望输出，定位第一个分叉的周期。",
         "全线失败先怀疑框架级问题（模块名、端口、时钟复位），局部失败再查具体逻辑。"),
        "// 自查清单：\n"
        "// 1) 模块名与端口是否与 spec 完全一致\n"
        "// 2) 复位是异步低有效吗\n"
        "// 3) 边界（满/空/回绕）语义是否与规格一致",
        "本项目 feedback.RULES 未命中时的兜底指导"),
}


def retrieve(tags: list[str] | set[str]) -> list[Guidance]:
    """按根因标签检索专家指导，去重且保持标签顺序；未命中给兜底条目。"""
    seen: list[str] = []
    for t in tags:
        if t in GUIDANCE and t not in seen:
            seen.append(t)
    if not seen:
        seen = ["unknown"]
    return [GUIDANCE[t] for t in seen]


def build_guidance_block(tags: list[str] | set[str]) -> str:
    """拼成可直接塞进 prompt 的"专家指导"段落（RAG-lite 的检索结果）。"""
    items = retrieve(tags)
    lines = ["## 专家指导（按根因检索，含可抄的正确写法）"]
    for g in items:
        lines += [f"### {g.title}　〔{g.tag}〕",
                  *[f"- {p}" for p in g.points],
                  "正确写法参考：", "```verilog", g.snippet, "```",
                  f"经验出处：{g.source}", ""]
    return "\n".join(lines)