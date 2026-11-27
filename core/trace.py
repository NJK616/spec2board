"""core/trace.py — 失败断言 → 观测信号 → RTL 驱动行（借鉴 NVlabs/VerilogCoder）

VerilogCoder 用 AST 回溯波形，把"哪个信号在哪一拍不对"翻译成自然语言再修。
这里做等价但零依赖的轻量版，三步定位：

    1. tb 侧：拿失败报文匹配 testbench 的 assert 语句（f-string 模板转正则），
       定位"哪一行断言炸了"，并解析它观测的信号（含 got = int(dut.rdata) 别名、
       got = await read_one(dut) 这类辅助函数返回值）。
    2. RTL 侧：扫出每个信号的驱动语句（assign / 时序 / 组合）+ 行号 + 所在 always
       块的敏感表行 +  governing if/case 条件行 + 复位分支标记。
    3. 依赖闭包：观测信号 → 其驱动的上游信号与控制信号 → 再取一层驱动行。
       功能错往往不在被观测信号本身，而在门控它的控制信号上（如 do_wr 漏了 !full）。

产物直接进错题本，让模型拿到"改第几行"而不是"哪里错了"。纯文本解析，零第三方依赖。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

IDENT = r"[A-Za-z_]\w*"
KEYWORDS = {
    "if", "else", "case", "casex", "casez", "endcase", "begin", "end", "assign",
    "always", "always_ff", "always_comb", "always_latch", "initial", "module",
    "endmodule", "input", "output", "inout", "wire", "reg", "logic", "integer",
    "parameter", "localparam", "genvar", "generate", "endgenerate", "for", "while",
    "posedge", "negedge", "or", "and", "not", "default", "function", "endfunction",
    "task", "endtask", "return", "signed", "unsigned",
}
COND_RE = re.compile(r"\b(if|else\s+if|case|casex|casez|while|for)\s*\((.*)\)\s*(begin)?\s*$")
COND_ANY = re.compile(r"\b(?:if|case|casex|casez|while|for)\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\)")
ASSIGN_RE = re.compile(rf"^\s*assign\s+({IDENT})\s*(?:\[[^\]]*\])?\s*=(?!=)")
PROC_RE = re.compile(rf"(?<![\w.])({IDENT})\s*(?:\[[^\]]*\])?\s*(<=|=(?!=))")
DECL_RE = re.compile(r"^\s*(?:input|output|inout|wire|reg|logic|integer|genvar)\b")
PORT_RE = re.compile(rf"\b(input|output|inout)\b\s*(?:wire|reg|logic)?\s*(?:signed\s*)?"
                     rf"(?:\[[^\]]*\]\s*)?({IDENT})")
NAMES_RE = re.compile(rf"({IDENT})")
BEGIN_RE = re.compile(r"\bbegin\b")
END_RE = re.compile(r"\bend\b(?!case|module|function|task|generate)")
RESET_RE = re.compile(r"(!\s*rst|~\s*rst|rst\w*\s*==\s*(1'b0|0)|!\s*reset)")


@dataclass
class Driver:
    line: int
    kind: str                      # assign / 时序 / 组合
    text: str
    deps: tuple[str, ...] = ()
    block_line: int | None = None  # 所在 always 块敏感表行
    cond_lines: tuple[int, ...] = ()   # governing if/case 条件行
    cond_exprs: tuple[str, ...] = ()
    in_reset: bool = False


@dataclass
class SignalTrace:
    name: str
    via: str = ""
    role: str = "观测"             # 观测 / 上游 / 控制
    drivers: list[Driver] = field(default_factory=list)


@dataclass
class FailureTrace:
    test: str
    assert_line: int | None = None
    assert_text: str = ""
    signals: list[SignalTrace] = field(default_factory=list)

    @property
    def lines(self) -> list[int]:
        out: list[int] = []
        for s in self.signals:
            for d in s.drivers:
                out.append(d.line)
                out.extend(d.cond_lines)
                if d.block_line:
                    out.append(d.block_line)
        return sorted(set(out))

    @property
    def locations(self) -> str:
        """紧凑定位串，供看板表格用：rdata@L24; do_wr@L20"""
        out = []
        for s in self.signals:
            for d in s.drivers[:1]:
                out.append(f"{s.name}@L{d.line}")
        return "; ".join(dict.fromkeys(out)) or "—"


def _strip_comments(code: str) -> list[str]:
    return [re.sub(r"//.*$", "", ln) for ln in code.splitlines()]


def parse_signals(code: str) -> set[str]:
    names: set[str] = set()
    for ln in _strip_comments(code):
        for m in PORT_RE.finditer(ln):
            names.add(m.group(2))
        if DECL_RE.match(ln):
            body = DECL_RE.sub("", ln)
            body = re.sub(r"\[[^\]]*\]", "", body).split("=")[0]
            for part in body.split(","):
                m = NAMES_RE.search(part)
                if m and m.group(1) not in KEYWORDS:
                    names.add(m.group(1))
    return names


def _deps(rhs: str, known: set[str], self_name: str) -> tuple[str, ...]:
    # 上限 6：组合多路选择（如 dir?rot? 四选一）的分支信号全都在同一行 RHS 里，
    # 截到 4 个会把靠后的驱动信号挤掉，根因行就丢了。
    toks = [t for t in NAMES_RE.findall(rhs) if t in known and t != self_name]
    return tuple(dict.fromkeys(toks))[:6]


def parse_drivers(code: str) -> dict[str, list[Driver]]:
    """信号 → 驱动语句（行号 / 类型 / 上游 / 块敏感表 / 条件行 / 是否复位分支）。"""
    lines = _strip_comments(code)
    known = parse_signals(code)
    raw: dict[str, list[Driver]] = {}
    depth = 0
    block_line: int | None = None
    block_kind = "组合"
    conds: list[dict] = []

    def pop_if() -> None:
        for j in range(len(conds) - 1, -1, -1):
            if conds[j]["kind"] == "if" and conds[j]["level"] == depth:
                conds.pop(j)
                return

    for i, ln in enumerate(lines, 1):
        stripped = ln.strip()
        if not stripped or stripped.startswith("`"):
            continue
        # 离开作用域的条件弹出；单行条件（无 begin）只作用于紧接着的一行
        conds = [c for c in conds
                 if (c["kind"] == "case" or depth >= c["level"])
                 and not (c["oneshot"] and c["age"] >= 1)]
        for c in conds:
            c["age"] += 1
        if "endcase" in ln:
            conds = [c for c in conds if c["kind"] != "case"]
        if "always" in ln:
            block_line = i
            block_kind = "时序" if re.search(r"\b(posedge|negedge)\b", ln) else "组合"
            conds = []
        if re.search(r"\belse\b", ln):
            pop_if()

        m = ASSIGN_RE.match(ln)
        if m:
            rhs = ln.split("=", 1)[1]
            raw.setdefault(m.group(1), []).append(
                Driver(i, "assign", stripped, _deps(rhs, known, m.group(1))))
        elif not re.match(r"^\s*(module|endmodule|parameter|localparam)\b", ln) \
                and not (DECL_RE.match(ln) and "=" not in ln):
            scan = COND_ANY.sub(" ", ln)      # 去掉条件表达式，避免把比较当赋值
            for pm in PROC_RE.finditer(scan):
                sig, op = pm.group(1), pm.group(2)
                if sig in KEYWORDS or sig not in known:
                    continue
                rhs = scan[pm.end():]
                raw.setdefault(sig, []).append(Driver(
                    line=i, kind=block_kind if op == "<=" else "组合", text=stripped,
                    deps=_deps(rhs, known, sig), block_line=block_line,
                    cond_lines=tuple(c["line"] for c in conds),
                    cond_exprs=tuple(c["expr"] for c in conds),
                    in_reset=any(c["reset"] for c in conds)))

        depth = max(depth + len(BEGIN_RE.findall(ln)) - len(END_RE.findall(ln)), 0)
        cm = COND_RE.search(ln)
        if cm:
            head, expr = cm.group(1), cm.group(2)
            kind = "case" if head.startswith("case") else "if"
            conds.append({"line": i, "expr": expr, "level": depth, "kind": kind,
                          "oneshot": kind == "if" and "begin" not in ln,
                          "reset": bool(RESET_RE.search(expr)), "age": 0})
        elif re.search(r"\belse\b", ln) and "begin" in ln:
            conds.append({"line": i, "expr": "else", "level": depth, "kind": "if",
                          "oneshot": False, "reset": False, "age": 0})
        elif re.search(r"\belse\b", ln):
            conds.append({"line": i, "expr": "else", "level": depth, "kind": "if",
                          "oneshot": True, "reset": False, "age": 0})
    return raw


def _join_continuations(lines: list[str]) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    buf, start = "", 0
    for i, ln in enumerate(lines, 1):
        if not buf:
            start = i
        if ln.rstrip().endswith("\\"):
            buf += ln.rstrip()[:-1] + " "
            continue
        buf += ln
        if buf.strip():
            out.append((start, buf.strip()))
        buf = ""
    if buf.strip():
        out.append((start, buf.strip()))
    return out


def _tb_aliases(tb_code: str) -> dict[str, tuple[str, str]]:
    """变量 → (信号, 来历)：覆盖 dut 直读、int() 包裹、辅助函数返回值。"""
    alias: dict[str, tuple[str, str]] = {}
    helper_ret: dict[str, str] = {}
    funcs = re.split(rf"\nasync def ({IDENT})\s*\(", tb_code)
    for idx in range(1, len(funcs), 2):
        fname, body = funcs[idx], funcs[idx + 1]
        local: dict[str, tuple[str, str]] = {}
        for m in re.finditer(rf"({IDENT})\s*\+?=\s*(?:int\()?dut\.({IDENT})", body):
            local[m.group(1)] = (m.group(2), f"dut.{m.group(2)}")
        for m in re.finditer(rf"({IDENT})\s*=\s*await\s+({IDENT})\s*\(", body):
            if m.group(2) in helper_ret:
                sig = helper_ret[m.group(2)]
                local[m.group(1)] = (sig, f"{m.group(2)}() → {sig}")
        rm = re.search(rf"\breturn\s+({IDENT})", body)
        if rm and rm.group(1) in local:
            helper_ret[fname] = local[rm.group(1)][0]
        alias.update(local)
    return alias


def _assert_index(tb_code: str) -> list[tuple[int, str, re.Pattern[str]]]:
    idx = []
    for lineno, stmt in _join_continuations(_strip_comments(tb_code)):
        if "assert" not in stmt:
            continue
        msgs = re.findall(r'f?"([^"]*)"', stmt)
        if not msgs:
            continue
        tmpl = max(msgs, key=len)
        if len(tmpl) < 6:
            continue
        pat = re.sub(r"\\?\{[^{}]*\\?\}", ".*?", re.escape(tmpl))
        try:
            idx.append((lineno, stmt, re.compile(pat)))
        except re.error:
            continue
    return idx


def _signals_of(stmt: str, alias: dict[str, tuple[str, str]],
                known: set[str]) -> list[SignalTrace]:
    out: list[SignalTrace] = []
    for m in re.finditer(rf"dut\.({IDENT})", stmt):
        if m.group(1) in known:
            out.append(SignalTrace(m.group(1), f"dut.{m.group(1)}"))
    for tok in NAMES_RE.findall(stmt):
        if tok in alias and alias[tok][0] in known:
            sig, via = alias[tok]
            out.append(SignalTrace(sig, f"{tok} ← {via}"))
    dedup: dict[str, SignalTrace] = {}
    for s in out:
        dedup.setdefault(s.name, s)
    return list(dedup.values())


def _rank(drivers: list[Driver]) -> list[Driver]:
    """非复位分支优先（复位赋值几乎从不是功能错的根因），再按行号。"""
    return sorted(drivers, key=lambda d: (d.in_reset, d.line))


def trace_failure(rtl_code: str, tb_code: str, failure: str,
                  drivers: dict[str, list[Driver]] | None = None,
                  outputs: set[str] | None = None) -> FailureTrace:
    test, _, msg = failure.partition(":")
    test, msg = test.strip(), msg.strip() or failure
    drivers = drivers if drivers is not None else parse_drivers(rtl_code)
    known = set(drivers) | parse_signals(rtl_code)
    outputs = outputs if outputs is not None else {
        m.group(2) for m in PORT_RE.finditer(rtl_code) if m.group(1) == "output"}
    alias = _tb_aliases(tb_code)

    hit_line, hit_stmt, primary = None, "", []
    for lineno, stmt, pat in _assert_index(tb_code):
        if pat.search(msg):
            hit_line, hit_stmt = lineno, stmt
            primary = _signals_of(stmt, alias, known)
            break
    if not primary:
        named = [t for t in NAMES_RE.findall(msg)
                 if t in known and t not in ("clk", "rst_n")]
        primary = [SignalTrace(t, "报文点名") for t in dict.fromkeys(named)]
    if not primary:
        primary = [SignalTrace(t, "模块输出口") for t in sorted(outputs & known)][:3]
    if not any(drivers.get(s.name) for s in primary):
        # 断言语句只读局部变量时（got/want），回落到整个测试体里的 dut 读取
        m = re.search(rf"async def {re.escape(test)}\(.*?(?=\n@|\nasync def |\Z)",
                      tb_code, re.S)
        if m:
            body = _signals_of(m.group(0), alias, known)
            if body:
                primary = body
    if not any(drivers.get(s.name) for s in primary):
        # dut 读取藏在 helper 函数里时，回落到有驱动行的模块输出口
        primary = [SignalTrace(t, "模块输出口") for t in sorted(outputs & known)
                   if drivers.get(t)][:2]

    traced: list[SignalTrace] = []
    extra: dict[str, str] = {}
    case_vals = re.findall(r"(?:hex|digit|val|state)\s*=\s*([0-9a-fA-F]+)", msg)
    for s in primary[:2]:
        ds = drivers.get(s.name, [])
        if case_vals or ds:
            def key(d: Driver) -> tuple:
                # 报文点名的 case 表项优先（译码表错在某一行的表项）；
                # 其次 case 之后的无条件覆盖赋值（极性反常在这里）
                if any(re.match(rf"\s*(?:\d+'[hH])?{v}\s*:", d.text) for v in case_vals):
                    bucket = 0
                elif d.text.strip().startswith(f"{s.name} =") and ":" not in d.text.split("=")[0]:
                    bucket = 1
                else:
                    bucket = 2
                return (bucket, d.in_reset, d.line)
            ds = sorted(ds, key=key)
        s.drivers = _rank(ds)[:5] if not case_vals else ds[:5]
        if not s.drivers:
            continue
        traced.append(s)
        for d in s.drivers:
            for dep in d.deps:
                extra.setdefault(dep, "上游")
            for expr in d.cond_exprs:
                for tok in NAMES_RE.findall(expr):
                    if tok in known and tok not in KEYWORDS and tok != s.name \
                            and not tok.startswith("rst"):
                        extra.setdefault(tok, "控制")
    cand = [(n, r) for n, r in sorted(extra.items(), key=lambda kv: kv[1] != "控制")
            if drivers.get(n)]   # 无驱动行的输入端口不占名额
    for name, role in cand[:6]:
        ds = _rank(drivers.get(name, []))[:6]
        if ds:
            traced.append(SignalTrace(name, role, role, ds))
    return FailureTrace(test=test, assert_line=hit_line,
                        assert_text=hit_stmt[:160], signals=traced)


def trace_all(rtl_code: str, tb_code: str, failures: list[str]) -> list[FailureTrace]:
    drivers = parse_drivers(rtl_code)
    outputs = {m.group(2) for m in PORT_RE.finditer(rtl_code) if m.group(1) == "output"}
    return [trace_failure(rtl_code, tb_code, f, drivers, outputs) for f in failures]


def render_trace(traces: list[FailureTrace], max_items: int = 2) -> str:
    """拼成错题本里的"代码定位"段落（行号级，控制信号标为优先核查）。"""
    lines: list[str] = []
    for tr in traces[:max_items]:
        if not tr.signals:
            continue
        head = f"- 代码定位（{tr.test}）："
        head += f"tb 第 {tr.assert_line} 行断言失败" if tr.assert_line else "未能匹配到 tb 断言"
        lines.append(head)
        for s in tr.signals:
            for d in s.drivers[:2 if s.role == "观测" else 1]:
                extra = ""
                if d.block_line and d.kind == "时序":
                    extra += f"，敏感表 L{d.block_line}"
                if d.cond_lines:
                    extra += f"，受 L{'/L'.join(str(x) for x in d.cond_lines)} 门控"
                if d.deps:
                    extra += f"，上游 {'/'.join(d.deps)}"
                mark = "　← 优先核查" if s.role == "控制" else ""
                role = "" if s.role == "观测" else f"[{s.role}] "
                lines.append(f"  · {role}{s.name}：RTL L{d.line} `{d.text}`（{d.kind}{extra}）{mark}")
    return "\n".join(lines)