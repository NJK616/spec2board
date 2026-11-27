"""core/taxonomy.py — bug 分类学（V0.5）

把根因标签归到 10 个工程类别：看板按类过滤、按类统计命中率，
回答"模型/学生哪一类错误最常犯"，而不是只看散点标签。
"""
from __future__ import annotations

CATEGORIES: list[tuple[str, str]] = [
    ("structure_syntax", "结构/语法"),
    ("reset_clock", "复位/时钟"),
    ("enable_gating", "使能门控"),
    ("boundary_timing", "边界/时序"),
    ("datapath_fifo", "数据通路/队列"),
    ("protocol_frame", "协议/帧形"),
    ("comb_decode", "组合/译码"),
    ("static_synth", "静态/综合"),
    ("timeout_sim", "超时/锁死"),
    ("unknown", "未归类"),
]
CAT_LABEL = dict(CATEGORIES)

TAG2CAT = {
    "syntax": "structure_syntax", "compile_error": "structure_syntax",
    "reset": "reset_clock", "async_reset_missing": "reset_clock",
    "enable": "enable_gating", "condition_missing": "enable_gating",
    "wrap": "boundary_timing", "boundary": "boundary_timing",
    "period": "boundary_timing", "duty_cycle": "boundary_timing",
    "off_by_one": "boundary_timing", "baud_rate": "boundary_timing",
    "overflow": "datapath_fifo", "full_flag": "datapath_fifo",
    "underflow": "datapath_fifo", "empty_flag": "datapath_fifo",
    "read_pointer": "datapath_fifo", "concurrent_rw": "datapath_fifo",
    "count_update": "datapath_fifo",
    "bit_order": "protocol_frame", "msb_first": "protocol_frame",
    "lsb_first": "protocol_frame", "spi_mode": "protocol_frame",
    "cpha": "protocol_frame", "start_bit": "protocol_frame",
    "stop_bit": "protocol_frame", "frame_format": "protocol_frame",
    "handshake": "protocol_frame", "busy_flag": "protocol_frame",
    "cs_flag": "protocol_frame", "done_flag": "protocol_frame",
    "valid_pulse": "protocol_frame",
    "polarity": "comb_decode", "inverted": "comb_decode",
    "gray_code": "comb_decode", "decode_table": "comb_decode",
    "onehot": "comb_decode", "priority": "comb_decode",
    "valid_level": "comb_decode", "shift_amount": "comb_decode",
    "rotate": "comb_decode", "edge_missing": "comb_decode",
    "fall": "comb_decode", "overlap": "comb_decode",
    "fsm_transition": "comb_decode", "state_transition": "comb_decode",
    "state_skip": "comb_decode", "lfsr_taps": "comb_decode",
    "lfsr_seed": "reset_clock",
    "latch": "static_synth", "synth_latch": "static_synth",
    "synth_error": "static_synth", "unsynthesizable": "static_synth",
    "width_mismatch": "static_synth", "lint": "static_synth",
    "timeout": "timeout_sim", "combinational_loop": "timeout_sim",
    "debounce": "boundary_timing", "glitch": "boundary_timing",
    "threshold": "boundary_timing",
}


def category_of(tags: list[str]) -> str:
    for t in tags:
        if t in TAG2CAT:
            return TAG2CAT[t]
    return "unknown"