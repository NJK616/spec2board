"""core/llm_client.py — LLM 客户端（模型不可知）

OpenAI 兼容接口，DeepSeek API / 本地 Ollama 改一处配置即可切换。
模型升级是免费红利：换 model 名重跑基准，pass@1 自动更新。
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()  # 读取仓库根目录 .env（真 key 不入库）


@dataclass
class LLMConfig:
    backend: str = "ollama"                    # "deepseek" | "ollama"
    model: str = "qwen2.5-coder:7b"
    base_url: str = "http://localhost:11434/v1"  # deepseek 改 https://api.deepseek.com/v1
    api_key: str = "ollama"                    # deepseek 时从环境变量 DEEPSEEK_API_KEY 读


def load_config(backend: str = "ollama") -> LLMConfig:
    if backend == "deepseek":
        return LLMConfig(
            backend="deepseek",
            model="deepseek-chat",
            base_url="https://api.deepseek.com/v1",
            api_key=os.environ.get("DEEPSEEK_API_KEY", ""),
        )
    base = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
    return LLMConfig(base_url=f"{base}/v1")


SYSTEM_PROMPT = "你是资深数字 IC 设计工程师，只输出符合规格的 Verilog-2001 代码，不要任何解释。"


def generate(prompt: str, cfg: LLMConfig | None = None,
             system: str = SYSTEM_PROMPT, temperature: float = 0.2) -> str:
    """调用 OpenAI 兼容 /chat/completions，返回模型原始文本。"""
    cfg = cfg or load_config()
    if not cfg.api_key:
        raise RuntimeError(f"backend={cfg.backend} 缺少 API key（检查 .env / DEEPSEEK_API_KEY）")
    from openai import OpenAI

    client = OpenAI(base_url=cfg.base_url, api_key=cfg.api_key, timeout=180)
    resp = client.chat.completions.create(
        model=cfg.model,
        messages=([{"role": "system", "content": system}] if system else [])
        + [{"role": "user", "content": prompt}],
        temperature=temperature,
    )
    return resp.choices[0].message.content or ""


def extract_verilog(text: str) -> str:
    """从模型回复中提取 Verilog 源码（优先取 ``` 围栏，兜底取 module...endmodule）。"""
    m = re.search(r"```(?:verilog|systemverilog|v)?\s*\n(.*?)```", text, re.S)
    if m:
        return m.group(1).strip()
    m = re.search(r"(module\b.*\bendmodule\b)", text, re.S | re.I)
    return m.group(1).strip() if m else text.strip()


def generate_rtl(spec_text: str, cfg: LLMConfig | None = None,
                 temperature: float = 0.2) -> str:
    """输入中文规格文本，返回提取好的 Verilog 源码。"""
    prompt = (
        "请根据以下中文规格编写一个 Verilog 模块。\n"
        "要求：\n"
        "1. 只输出一个代码块；模块名、端口名称/方向/位宽严格按规格；\n"
        "2. Verilog-2001 语法，可综合风格，不得出现锁存器；\n"
        "3. 除代码块外不要输出任何解释。\n\n"
        f"## 规格书\n\n{spec_text}\n"
    )
    return extract_verilog(generate(prompt, cfg, temperature=temperature))


def fix_rtl(spec_text: str, current_code: str, feedback: str,
            cfg: LLMConfig | None = None, temperature: float = 0.2) -> str:
    """把错题本 + 上一版代码喂回去，返回修复后的完整 Verilog 源码。"""
    prompt = (
        "你上一版 Verilog 没通过 iverilog + cocotb 仿真判卷。"
        "请根据判卷反馈修到通过，然后输出完整模块。\n"
        "要求：只输出一个代码块；给出完整模块（不要片段、不要省略）；"
        "模块名与端口定义保持不变；已通过的用例所对应的行为不要改坏。\n\n"
        f"## 规格书\n\n{spec_text}\n\n"
        f"## 你的上一版实现\n\n```verilog\n{current_code}\n```\n\n"
        f"## 判卷反馈\n\n{feedback}\n"
    )
    return extract_verilog(generate(prompt, cfg, temperature=temperature))
