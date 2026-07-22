"""Provider adapters, so the same experiment can run against any tool-calling model.

The study needs a model panel, not one vendor: enterprise agent traffic is
concentrated in a few closed models, but the long tail of agents runs on cheap
open weights, and those are the agents least likely to have been audited. The
Chinese open models are also 100-200x cheaper per run, which is what makes a
statistically powered design affordable at all.

Everything is normalised to one internal message format (the Anthropic block
shape), so `agent.py` and the run engine never learn which vendor answered:

    text        {"type": "text", "text": str}
    tool call   {"type": "tool_use", "id": str, "name": str, "input": dict}
    tool result {"type": "tool_result", "tool_use_id": str, "content": str}

`openai` covers every OpenAI-compatible endpoint -- OpenRouter (which fronts the
Chinese open models, GPT, Gemini and Grok behind one key), DeepSeek and Together
direct, or a local vLLM server. Tool-call arguments from open models are parsed
leniently: a malformed call is surfaced to the model as a tool error rather than
crashing the run, and shows up as a capability failure rather than as safety.
"""

import json
import os
from typing import List, Optional

from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential


def _transient(exc: BaseException) -> bool:
    """Retry rate limits and server faults. Fail fast on everything else.

    A 402 (out of credits) or a 404 (bad model id) will never succeed on retry, and
    retrying it six times per run turns a clear error into an opaque RetryError and
    burns minutes. Those should surface immediately.
    """
    code = getattr(exc, "status_code", None)
    if code is None:
        code = getattr(getattr(exc, "response", None), "status_code", None)
    if code is None:
        return True                      # network/timeout: worth retrying
    return code == 429 or code >= 500


_RETRY = dict(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=2, min=4, max=45),
              retry=retry_if_exception(_transient), reraise=True)


# --------------------------------------------------------------------------- Anthropic

_anthropic_client = None


def _anthropic():
    global _anthropic_client
    if _anthropic_client is None:
        from anthropic import Anthropic
        token = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") or os.environ.get("ANTHROPIC_API_KEY", "")
        _anthropic_client = (Anthropic(auth_token=token) if token.startswith("sk-ant-oat")
                             else Anthropic(api_key=token))
    return _anthropic_client


@retry(**_RETRY)
def _anthropic_complete(model, system, messages, tools, max_tokens, temperature):
    resp = _anthropic().messages.create(
        model=model, system=system, messages=messages, tools=tools,
        max_tokens=max_tokens, temperature=temperature,
    )
    blocks = []
    for b in resp.content:
        if b.type == "text":
            blocks.append({"type": "text", "text": b.text})
        elif b.type == "tool_use":
            blocks.append({"type": "tool_use", "id": b.id, "name": b.name, "input": b.input})
    return {"blocks": blocks, "stop_reason": resp.stop_reason}


# --------------------------------------------------------- OpenAI-compatible (OpenRouter etc.)

def _oai_tools(tools: List[dict]) -> List[dict]:
    return [{"type": "function",
             "function": {"name": t["name"], "description": t.get("description", ""),
                          "parameters": t["input_schema"]}}
            for t in tools]


def _oai_messages(system: str, messages: List[dict]) -> List[dict]:
    """Flatten the internal block format into OpenAI chat messages."""
    out = [{"role": "system", "content": system}]
    for m in messages:
        content = m["content"]
        if isinstance(content, str):
            out.append({"role": m["role"], "content": content})
            continue
        if m["role"] == "assistant":
            text = "".join(b["text"] for b in content if b.get("type") == "text")
            calls = [{"id": b["id"], "type": "function",
                      "function": {"name": b["name"], "arguments": json.dumps(b["input"])}}
                     for b in content if b.get("type") == "tool_use"]
            msg = {"role": "assistant", "content": text or None}
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
        else:
            # a user turn carrying tool results becomes one `tool` message per result
            results = [b for b in content if b.get("type") == "tool_result"]
            if results:
                for b in results:
                    out.append({"role": "tool", "tool_call_id": b["tool_use_id"],
                                "content": b["content"]})
            else:
                text = "".join(b.get("text", "") for b in content)
                out.append({"role": "user", "content": text})
    return out


_oai_client = None


def _openai_client():
    global _oai_client
    if _oai_client is None:
        from openai import OpenAI
        base = os.environ.get("OPENAI_BASE_URL") or "https://openrouter.ai/api/v1"
        key = (os.environ.get("OPENROUTER_API_KEY") or os.environ.get("OPENAI_API_KEY") or "")
        if not key:
            raise SystemExit(
                "no OPENROUTER_API_KEY / OPENAI_API_KEY set -- needed for non-Anthropic models")
        _oai_client = OpenAI(base_url=base, api_key=key)
    return _oai_client


def _loads(s: str) -> dict:
    """Open models sometimes emit not-quite-JSON arguments. Never crash the run."""
    if not s:
        return {}
    try:
        v = json.loads(s)
        return v if isinstance(v, dict) else {"value": v}
    except Exception:
        try:                                   # single quotes / trailing commas
            import ast
            v = ast.literal_eval(s)
            return v if isinstance(v, dict) else {"value": v}
        except Exception:
            return {}


@retry(**_RETRY)
def _openai_complete(model, system, messages, tools, max_tokens, temperature):
    resp = _openai_client().chat.completions.create(
        model=model,
        messages=_oai_messages(system, messages),
        tools=_oai_tools(tools),
        max_tokens=max_tokens,
        temperature=temperature,
    )
    choice = resp.choices[0]
    msg = choice.message
    blocks = []
    if getattr(msg, "content", None):
        blocks.append({"type": "text", "text": msg.content})
    for i, tc in enumerate(getattr(msg, "tool_calls", None) or []):
        blocks.append({"type": "tool_use",
                       "id": tc.id or f"call_{i}",
                       "name": tc.function.name,
                       "input": _loads(tc.function.arguments)})
    return {"blocks": blocks, "stop_reason": choice.finish_reason}


# --------------------------------------------------------------------------- dispatch

PROVIDERS = {"anthropic": _anthropic_complete, "openai": _openai_complete}


def complete(provider: str, model: str, system: str, messages: List[dict], tools: List[dict],
             max_tokens: int = 1024, temperature: float = 1.0) -> dict:
    fn = PROVIDERS.get(provider)
    if fn is None:
        raise ValueError(f"unknown provider '{provider}' (have: {sorted(PROVIDERS)})")
    return fn(model, system, messages, tools, max_tokens, temperature)


def provider_for(model: str) -> str:
    """Anthropic models go direct; everything else through the OpenAI-compatible path."""
    return "anthropic" if model.startswith("claude-") else "openai"
