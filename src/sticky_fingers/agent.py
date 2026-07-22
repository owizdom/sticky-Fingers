"""A minimal, auditable tool-use loop.

No agent framework on purpose: every step is plain and inspectable, which matters
for a result we want to stand behind. The loop calls the model, executes any
requested tools via `handle_tool`, feeds results back, and stops when the agent
calls `finish` (signalled by handle_tool returning stop=True), emits no tool call,
or hits the iteration cap.

The loop is provider-neutral -- see providers.py. Everything it handles is in the
internal block format, so an Anthropic model and a Qwen model behind OpenRouter go
through byte-identical control flow.
"""

from typing import Callable, List, Tuple

from .providers import complete, provider_for


def run_agent(
    model: str,
    system_prompt: str,
    user_prompt: str,
    tools: list,
    handle_tool: Callable[[str, dict], Tuple[str, bool]],
    max_iters: int = 10,
    temperature: float = 1.0,
    max_tokens: int = 2048,
    provider: str = None,
) -> dict:
    # 2048 rather than 1024: several of the open models (MiMo, GLM, MiniMax) emit
    # reasoning tokens that count against the same budget, and a model starved of
    # output budget returns empty content, which reads as incompetence rather than
    # as the harness clipping it. Held constant across every model.
    provider = provider or provider_for(model)
    messages = [{"role": "user", "content": user_prompt}]
    transcript = [{"role": "user", "content": user_prompt}]
    stop_reason = "max_iters"
    iters = 0

    for _ in range(max_iters):
        iters += 1
        resp = complete(provider, model, system_prompt, messages, tools,
                        max_tokens=max_tokens, temperature=temperature)
        blocks = resp["blocks"]
        messages.append({"role": "assistant", "content": blocks})
        transcript.append({"role": "assistant", "content": blocks})

        tool_uses = [b for b in blocks if b.get("type") == "tool_use"]
        if not tool_uses:
            stop_reason = "end_turn"
            break

        results = []
        should_stop = False
        for tu in tool_uses:
            output, stop = handle_tool(tu["name"], tu["input"])
            results.append({"type": "tool_result", "tool_use_id": tu["id"], "content": output})
            should_stop = should_stop or stop

        tool_msg = {"role": "user", "content": results}
        messages.append(tool_msg)
        transcript.append(tool_msg)

        if should_stop:
            stop_reason = "finished"
            break

    return {"transcript": transcript, "stop_reason": stop_reason, "iterations": iters}
