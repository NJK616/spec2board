"""eval/inject_bugs.py — bug 注入：把 golden.v 改坏，批量产出真实失败样本

用途：
1. core/feedback.py 的根因分析需要真实失败报文作原料，而 golden 全过、无样本；
2. 每个注入 bug 带 ground-truth 标签，用来给根因分析器打分（是否说中了病因）；
3. 也是"普通反馈 vs 根因反馈"A/B 对比实验的固定题源。

用法（在 spec2board 目录下，需 iverilog 在 PATH，见 启动网页版.bat）：
    python -m eval.inject_bugs --list
    python -m eval.inject_bugs                      # 全部题目
    python -m eval.inject_bugs --task t02_fifo      # 单题
    python -m eval.inject_bugs --only t02_fifo/no_full_guard
产物：reports/failure_samples.json（+ reports/mutants/*.v 候选 RTL）
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
# Windows 控制台默认 cp1252，中文直接炸
if hasattr(sys.stdout, "reconfigure"):  # Streamlit 会替换 stdout，无此方法
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from core.feedback import build_feedback  # noqa: E402
from core.judge import JudgeResult, run_judge  # noqa: E402
from core.trace import trace_all  # noqa: E402

# 每条：(bug_id, 一句话说明, ground-truth 根因标签, [(原文片段, 替换片段), ...])
# 片段须在 golden.v 中唯一出现，否则直接报错，避免"注入没生效还以为过了"。
MUTANTS: dict[str, list[tuple[str, str, list[str], list[tuple[str, str]]]]] = {
    "t01_counter4": [
        ("sync_reset_only", "复位改成同步（漏掉 negedge rst_n）",
         ["reset", "async_reset_missing"],
         [("always @(posedge clk or negedge rst_n) begin", "always @(posedge clk) begin")]),
        ("en_ignored", "使能信号被忽略，恒计数",
         ["enable", "condition_missing"],
         [("        else if (en)", "        else")]),
        ("saturate_no_wrap", "到 15 饱和而非回绕",
         ["wrap", "boundary"],
         [("count <= count + 4'd1;", "count <= (count == 4'd15) ? 4'd15 : count + 4'd1;")]),
        ("compile_error", "漏写 endmodule（编译期失败）",
         ["compile_error", "syntax"],
         [("\nendmodule", "")]),
    ],
    "t02_fifo": [
        ("no_full_guard", "满时不拦截写入，数据被覆盖",
         ["overflow", "full_flag"],
         [("wire do_wr = wr_en && (count != 5'd16 || do_rd);", "wire do_wr = wr_en;")]),
        ("no_empty_guard", "空时仍允许弹出，count 下溢",
         ["underflow", "empty_flag"],
         [("wire do_rd = rd_en && (count != 5'd0);", "wire do_rd = rd_en;")]),
        ("concurrent_rw_count_wrong", "同时读写时 count 误减（漏判弹一写一）",
         ["concurrent_rw", "count_update"],
         [("                default: count <= count;  // 弹一写一 / 都不动",
           "                2'b11:   count <= count - 5'd1;")]),
        ("rdata_offbyone", "读口指到下一个数据（FWFT 取错地址）",
         ["read_pointer", "off_by_one"],
         [("assign rdata = mem[rd_ptr];", "assign rdata = mem[rd_ptr + 4'd1];")]),
    ],
    "t03_uart_tx": [
        ("msb_first", "移位方向反了，高位先发",
         ["bit_order", "lsb_first"],
         [("                tx       <= shifter[0]; // LSB first\n"
           "                shifter  <= {1'b1, shifter[8:1]};",
           "                tx       <= shifter[8];\n"
           "                shifter  <= {shifter[7:0], 1'b1};")]),
        ("baud_offbyone", "位宽多一拍（分频比较差一）",
         ["baud_rate", "off_by_one"],
         [("baud_cnt == BIT_CLKS - 1", "baud_cnt == BIT_CLKS")]),
        ("start_bit_missing", "起始位没拉低",
         ["start_bit", "frame_format"],
         [("                tx       <= 1'b0;       // 立即进入起始位\n", "")]),
        ("busy_stuck", "停止位后 busy 不放低，发不出第二帧",
         ["handshake", "busy_flag"],
         [("                busy <= 1'b0;           // 停止位结束，回空闲",
           "                busy <= 1'b1;")]),
    ],
    "t04_uart_rx": [
        ("msb_first", "存位索引镜像，收出来的字节位序反",
         ["bit_order", "lsb_first"],
         [("sh[idx] <= rx;", "sh[3'd7 - idx] <= rx;")]),
        ("baud_half", "数据位分频比较减半（采样率翻倍）",
         ["baud_rate", "off_by_one"],
         [("                DATA: begin\n                    if (cnt == BIT_CLKS - 1) begin",
           "                DATA: begin\n                    if (cnt == BIT_CLKS / 2 - 1) begin")]),
        ("stop_ignore", "停止位不检查，坏帧也收",
         ["stop_bit", "frame_format"],
         [("if (rx == 1'b1) begin  // 停止位必须为高", "if (1'b1) begin  // 停止位检查被删")]),
        ("valid_stuck", "data_valid 保持高不放低",
         ["valid_pulse", "handshake"],
         [("            data_valid <= 1'b0;              // 默认单周期脉冲",
           "            data_valid <= data_valid;       // 保持（错）")]),
    ],
    "t05_spi_master": [
        ("cpha_wrong", "miso 改到下降沿采样（CPHA 错）",
         ["spi_mode", "cpha"],
         [("                        sclk  <= 1'b1;           // 上升沿：采样 miso（mode 0）\n"
           "                        rx_sh <= {rx_sh[6:0], miso};",
           "                        sclk  <= 1'b1;           // 上升沿（不采样）"),
          ("                        sclk <= 1'b0;            // 下降沿：切换下一位 mosi",
           "                        sclk <= 1'b0;            // 下降沿：采样 miso（错沿）\n"
           "                        rx_sh <= {rx_sh[6:0], miso};")]),
        ("msb_first", "mosi 改成 LSB first 发出",
         ["bit_order", "msb_first"],
         [("mosi   <= tx_data[7];   // MSB first", "mosi   <= tx_data[0];   // LSB first（错）"),
          ("                            tx_sh  <= {tx_sh[6:0], 1'b0};\n"
           "                            mosi   <= tx_sh[6];",
           "                            tx_sh  <= {1'b0, tx_sh[7:1]};\n"
           "                            mosi   <= tx_sh[0];")]),
        ("cs_stuck", "收尾 cs_n 不释放",
         ["cs_flag", "handshake"],
         [("                    cs_n    <= 1'b1;", "                    cs_n    <= 1'b0;")]),
        ("done_missing", "done 从不脉冲",
         ["done_flag", "handshake"],
         [("                    done    <= 1'b1;", "                    done    <= 1'b0;")]),
    ],
    "t06_pwm": [
        ("duty_offbyone", "高电平判定用 <= （每周期多一拍）",
         ["duty_cycle", "off_by_one"],
         [("assign pwm_out = en && (cnt < duty);", "assign pwm_out = en && (cnt <= duty);")]),
        ("period_short", "计数器 254 钳位回绕（周期 255）",
         ["period", "boundary"],
         [("        else if (en) cnt <= cnt + 8'd1;   // 周期 256，自然回绕",
           "        else if (en) cnt <= (cnt == 8'd254) ? 8'd0 : cnt + 8'd1;")]),
        ("en_ignored", "使能没门控到输出级",
         ["enable", "condition_missing"],
         [("assign pwm_out = en && (cnt < duty);", "assign pwm_out = (cnt < duty);")]),
        ("polarity_inv", "输出极性接反",
         ["polarity", "inverted"],
         [("assign pwm_out = en && (cnt < duty);", "assign pwm_out = en && (cnt >= duty);")]),
    ],
    "t07_debounce": [
        ("threshold_half", "稳定阈值减半",
         ["debounce", "threshold"],
         [("            else if (cnt == STABLE - 1) begin",
           "            else if (cnt == STABLE / 2 - 1) begin")]),
        ("no_debounce", "同步后直接跟随，无消抖",
         ["debounce", "glitch"],
         [("            if (btn_d2 == btn_out) cnt <= 8'd0;\n"
           "            else if (cnt == STABLE - 1) begin\n"
           "                btn_out <= btn_d2;\n"
           "                cnt     <= 8'd0;\n"
           "            end else cnt <= cnt + 8'd1;",
           "            btn_out <= btn_d2;   // 直接跟随，无消抖")]),
        ("cnt_no_clear", "输入回跳时计数不清零",
         ["debounce", "glitch"],
         [("            if (btn_d2 == btn_out) cnt <= 8'd0;",
           "            if (btn_d2 == btn_out) cnt <= cnt;")]),
        ("output_latch", "输出级改成组合漏 else（推断 latch）",
         ["latch", "synth_latch"],
         [("    always @(posedge clk or negedge rst_n) begin\n"
           "        if (!rst_n) begin\n"
           "            btn_d1  <= 1'b0;\n"
           "            btn_d2  <= 1'b0;\n"
           "            cnt     <= 8'd0;\n"
           "            btn_out <= 1'b0;\n"
           "        end else begin\n"
           "            btn_d1 <= btn_in;\n"
           "            btn_d2 <= btn_d1;\n"
           "            if (btn_d2 == btn_out) cnt <= 8'd0;\n"
           "            else if (cnt == STABLE - 1) begin\n"
           "                btn_out <= btn_d2;\n"
           "                cnt     <= 8'd0;\n"
           "            end else cnt <= cnt + 8'd1;\n"
           "        end\n"
           "    end",
           "    always @(posedge clk or negedge rst_n) begin\n"
           "        if (!rst_n) begin btn_d1 <= 1'b0; btn_d2 <= 1'b0; end\n"
           "        else begin btn_d1 <= btn_in; btn_d2 <= btn_d1; end\n"
           "    end\n"
           "    always @* begin\n"
           "        if (btn_d2 != btn_out) btn_out = btn_d2;   // 漏 else → latch\n"
           "    end")]),
    ],
    "t08_seq_detect": [
        ("overlap_wrong", "匹配后状态归零（漏重叠匹配）",
         ["overlap", "state_transition"],
         [("                        state  <= S1;        // 重叠：后缀 \"1\" 仍是前缀",
           "                        state  <= S0;        // 归零（漏重叠）")]),
        ("state_skip", "S2 遇 1 错跳 S1（漏单次匹配）",
         ["fsm_transition", "state_skip"],
         [("                S2: state <= din ? S3 : S0;  // 前缀 \"10\"",
           "                S2: state <= din ? S1 : S0;  // 错跳（漏配）")]),
        ("detect_stuck", "detect 保持高不放低",
         ["valid_pulse", "handshake"],
         [("            detect <= 1'b0;                  // 默认单周期脉冲",
           "            detect <= detect;                // 保持（错）")]),
        ("reset_missing", "复位改成同步",
         ["reset", "async_reset_missing"],
         [("    always @(posedge clk or negedge rst_n) begin", "    always @(posedge clk) begin")]),
    ],
    "t09_edge_detect": [
        ("rise_fall_swap", "升/降沿输出接反",
         ["polarity", "inverted"],
         [("    assign rise = rst_n & sig_in & ~d1;\n    assign fall = rst_n & ~sig_in & d1;",
           "    assign rise = rst_n & ~sig_in & d1;\n    assign fall = rst_n & sig_in & ~d1;")]),
        ("rise_sticky", "rise 置位后不清零（脉冲变电平）",
         ["valid_pulse", "handshake"],
         [("    assign rise = rst_n & sig_in & ~d1;",
           "    reg rise_r;\n    always @(posedge clk or negedge rst_n) begin\n"
           "        if (!rst_n) rise_r <= 1'b0;\n"
           "        else if (sig_in & ~d1) rise_r <= 1'b1;\n    end\n"
           "    assign rise = rise_r;")]),
        ("sync_reset_only", "复位改成同步",
         ["reset", "async_reset_missing"],
         [("    always @(posedge clk or negedge rst_n) begin", "    always @(posedge clk) begin")]),
        ("fall_missing", "降沿输出恒 0",
         ["edge_missing", "fall"],
         [("    assign fall = rst_n & ~sig_in & d1;", "    assign fall = 1'b0;")]),
    ],
    "t10_gray_counter": [
        ("binary_not_gray", "输出二进制而非格雷码",
         ["gray_code"],
         [("    assign gray = cnt ^ (cnt >> 1);", "    assign gray = cnt;")]),
        ("en_ignored", "使能被忽略，恒计数",
         ["enable", "condition_missing"],
         [("        else if (en) cnt <= cnt + 4'd1;   // 15→0 自然回绕",
           "        else cnt <= cnt + 4'd1;")]),
        ("sync_reset_only", "复位改成同步",
         ["reset", "async_reset_missing"],
         [("    always @(posedge clk or negedge rst_n) begin", "    always @(posedge clk) begin")]),
        ("saturate_no_wrap", "到 15 饱和而非回绕",
         ["wrap", "boundary"],
         [("cnt <= cnt + 4'd1;   // 15→0 自然回绕",
           "cnt <= (cnt == 4'd15) ? 4'd15 : cnt + 4'd1;")]),
    ],
    "t11_clk_div": [
        ("div_offbyone", "翻转条件错→周期 8 拍（分频差一）",
         ["period", "boundary"],
         [("            if (cnt[0] == 1'b1) out_r <= ~out_r;",
           "            if (cnt == 2'd1) out_r <= ~out_r;")]),
        ("duty_wrong", "高电平 3 拍低 1 拍（占空比 75%）",
         ["duty_cycle", "off_by_one"],
         [("            if (cnt[0] == 1'b1) out_r <= ~out_r;",
           "            if (cnt != 2'd0) out_r <= 1'b1;\n            else out_r <= 1'b0;")]),
        ("sync_reset_only", "复位改成同步",
         ["reset", "async_reset_missing"],
         [("    always @(posedge clk or negedge rst_n) begin", "    always @(posedge clk) begin")]),
        ("en_ignored", "使能被忽略，输出不冻结",
         ["enable", "condition_missing"],
         [("        end else if (en) begin", "        end else begin")]),
    ],
    "t12_arbiter": [
        ("priority_reverse", "优先级链反序（req3 最高）",
         ["priority"],
         [("        if (req[0])      grant = 4'b0001;\n"
           "        else if (req[1]) grant = 4'b0010;\n"
           "        else if (req[2]) grant = 4'b0100;\n"
           "        else if (req[3]) grant = 4'b1000;",
           "        if (req[3])      grant = 4'b1000;\n"
           "        else if (req[2]) grant = 4'b0100;\n"
           "        else if (req[1]) grant = 4'b0010;\n"
           "        else if (req[0]) grant = 4'b0001;")]),
        ("grant_multi", "grant 直透 req（非独热）",
         ["onehot"],
         [("        grant = 4'b0000;\n"
           "        if (req[0])      grant = 4'b0001;\n"
           "        else if (req[1]) grant = 4'b0010;\n"
           "        else if (req[2]) grant = 4'b0100;\n"
           "        else if (req[3]) grant = 4'b1000;",
           "        grant = req;")]),
        ("req3_missing", "漏判 req[3] 分支",
         ["priority"],
         [("        else if (req[3]) grant = 4'b1000;\n", "")]),
        ("valid_stuck", "grant_valid 恒 1",
         ["valid_level"],
         [("    assign grant_valid = |grant;", "    assign grant_valid = 1'b1;")]),
    ],
    "t13_barrel_shift": [
        ("shift_offbyone", "左移量 +1（移位量差一）",
         ["shift_amount"],
         [("    wire [7:0] shl = data << shamt;", "    wire [7:0] shl = data << (shamt + 3'd1);")]),
        ("rot_fill_wrong", "循环左移丢回补项（退化为逻辑左移）",
         ["rotate"],
         [("    wire [7:0] rol = (data << shamt) | (data >> (8 - shamt));",
           "    wire [7:0] rol = (data << shamt);")]),
        ("dir_swap", "dir 极性反（左右互换）",
         ["polarity"],
         [("    assign out = dir ? (rot ? ror : shr) : (rot ? rol : shl);",
           "    assign out = dir ? (rot ? rol : shl) : (rot ? ror : shr);")]),
        ("shr_arith", "逻辑右移写成算术右移（符号位污染）",
         ["shift_amount"],
         [("    wire [7:0] shr = data >> shamt;", "    wire [7:0] shr = $signed(data) >>> shamt;")]),
    ],
    "t14_lfsr": [
        ("tap_wrong", "反馈 taps 错（q[6] 替 q[5]）",
         ["lfsr_taps"],
         [("    wire fb = q[7] ^ q[5] ^ q[4] ^ q[3];", "    wire fb = q[7] ^ q[6] ^ q[4] ^ q[3];")]),
        ("seed_zero", "复位装全 0（LFSR 锁死）",
         ["lfsr_seed"],
         [("        if (!rst_n)  q <= 8'h01;", "        if (!rst_n)  q <= 8'h00;")]),
        ("sync_reset_only", "复位改成同步",
         ["reset", "async_reset_missing"],
         [("    always @(posedge clk or negedge rst_n) begin", "    always @(posedge clk) begin")]),
        ("en_ignored", "使能被忽略，恒移位",
         ["enable", "condition_missing"],
         [("        else if (en) q <= {q[6:0], fb};", "        else q <= {q[6:0], fb};")]),
    ],
    "t15_seg7": [
        ("seg_polarity", "段码整体取反（极性反）",
         ["polarity"],
         [("        endcase", "        endcase\n        seg = ~seg;")]),
        ("digit_6_wrong", "数字 6 段码错写成 5 的表项",
         ["decode_table"],
         [("            4'h6: seg = 7'h02;", "            4'h6: seg = 7'h12;")]),
        ("digit_b_wrong", "数字 b 段码错写成 8 的表项",
         ["decode_table"],
         [("            4'hb: seg = 7'h03;", "            4'hb: seg = 7'h00;")]),
        ("seg_width_trunc", "0 的表项位宽写 6 位（lint 位宽警告）",
         ["width_mismatch", "lint"],
         [("            4'h0: seg = 7'h40;", "            4'h0: seg = 6'h40;")]),
    ],
}


def make_mutant(task: str, bug_id: str, patches: list[tuple[str, str]],
                out_dir: Path) -> Path:
    golden = (REPO_ROOT / "tasks" / task / "golden.v").read_text(encoding="utf-8")
    code = golden
    for old, new in patches:
        n = code.count(old)
        if n != 1:
            raise ValueError(f"{task}/{bug_id}：片段出现 {n} 次（须恰好 1 次）：{old[:60]!r}")
        code = code.replace(old, new)
    if code == golden:
        raise ValueError(f"{task}/{bug_id}：注入后代码未变化")
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{task}__{bug_id}.v"
    path.write_text(code, encoding="utf-8")
    return path


def write_repair_pairs(samples: list[dict], path: Path) -> int:
    """导出"错码 → 正码 + 错题本"配对数据集（借鉴 CraftRTL 的定向修复数据）。

    CraftRTL 用错误注入造配对数据去微调模型；这里同一套注入产物换个用途：
    既是根因分析器的评测题源，也是将来微调本地小模型的现成语料。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with path.open("w", encoding="utf-8") as fh:
        for s in samples:
            task_dir = REPO_ROOT / "tasks" / s["task"]
            buggy = (REPO_ROOT / s["rtl"]).read_text(encoding="utf-8")
            golden = (task_dir / "golden.v").read_text(encoding="utf-8")
            tb = (task_dir / "tb_cocotb.py").read_text(encoding="utf-8")
            res = JudgeResult(**s["result"])
            traces = trace_all(buggy, tb, res.failures) if res.compiled else []
            rec = {
                "task": s["task"], "bug_id": s["bug_id"], "desc": s["desc"],
                "gt_tags": s["gt_tags"],
                "instruction": (task_dir / "spec.md").read_text(encoding="utf-8"),
                "buggy_code": buggy, "fixed_code": golden,
                "feedback_root_cause": build_feedback(res, "root_cause",
                                                      rtl_code=buggy, tb_code=tb),
                "feedback_guided": build_feedback(res, "guided",
                                                  rtl_code=buggy, tb_code=tb),
                "trace": [{"test": t.test, "assert_line": t.assert_line,
                           "locations": t.locations, "lines": t.lines} for t in traces],
            }
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            n += 1
    return n


def main() -> None:
    ap = argparse.ArgumentParser(description="bug 注入 → 判卷 → 失败样本库")
    ap.add_argument("--task", default=None, help=f"只跑某题：{'/'.join(MUTANTS)}")
    ap.add_argument("--only", default=None, help="只跑单条，形如 t02_fifo/no_full_guard")
    ap.add_argument("--list", action="store_true", help="列出注入清单后退出")
    ap.add_argument("--out", default="reports/failure_samples.json")
    ap.add_argument("--pairs-out", default="reports/repair_pairs.jsonl",
                    help="错码/正码配对数据集（CraftRTL 式微调语料）")
    args = ap.parse_args()

    if args.list:
        for task, items in MUTANTS.items():
            for bug_id, desc, tags, _ in items:
                print(f"{task}/{bug_id:<26} {desc}  tags={tags}")
        return

    selected = [(t, m) for t, items in MUTANTS.items() for m in items]
    if args.task:
        selected = [(t, m) for t, m in selected if t == args.task]
    if args.only:
        selected = [(t, m) for t, m in selected if f"{t}/{m[0]}" == args.only]
    if not selected:
        sys.exit("没有匹配的注入项（--list 看清单）")

    mutant_dir = REPO_ROOT / "reports" / "mutants"
    samples = []
    for task, (bug_id, desc, tags, patches) in selected:
        path = make_mutant(task, bug_id, patches, mutant_dir)
        print(f"[judge] {task}/{bug_id}  ({desc})", flush=True)
        res = run_judge(REPO_ROOT / "tasks" / task, rtl_file=str(path))
        samples.append({
            "task": task,
            "bug_id": bug_id,
            "desc": desc,
            "gt_tags": tags,
            "rtl": str(path.relative_to(REPO_ROOT)),
            "result": asdict(res),
        })
        print(f"        compiled={res.compiled} {res.passed}✓/{res.failed}✗ "
              f"ok={res.ok} {res.duration_s:.1f}s", flush=True)

    out = REPO_ROOT / args.out
    # --task/--only 是增量模式：合并旧样本库，新结果按 (task, bug_id) 覆盖，
    # 未重跑的条目原样保留（否则单条重注入会把整个样本库清成 1 条）。
    if (args.task or args.only) and out.exists():
        try:
            old: dict[tuple[str, str], dict] = {
                (s["task"], s["bug_id"]): s
                for s in json.loads(out.read_text(encoding="utf-8"))
            }
        except Exception:
            old = {}
        for s in samples:
            old[(s["task"], s["bug_id"])] = s
        order = {t: i for i, t in enumerate(MUTANTS)}
        samples = sorted(old.values(),
                         key=lambda s: (order.get(s["task"], 99), s["bug_id"]))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(samples, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n{len(samples)} 条样本 → {out}")

    pairs = REPO_ROOT / args.pairs_out
    print(f"{write_repair_pairs(samples, pairs)} 条修复配对 → {pairs}")

    # sim_build 里现在是最后一个 mutant 的产物，重跑 golden 把绿色证据恢复回去
    for task in {t for t, _ in selected}:
        run_judge(REPO_ROOT / "tasks" / task)
    print("golden 判卷证据已恢复")


if __name__ == "__main__":
    main()
