"""One way to call the models: half-price batches when time allows, plain text back, and the real cost of every call."""
import os
import re
import json
import time

import anthropic

WRITER = "claude-sonnet-5-6"
FAST = "claude-haiku-5-5"
# dollars per million tokens (in, out); Haiku costs five times as much once a prompt passes 100K tokens
PRICE = {WRITER: (2.0, 10.0), FAST: (0.10, 0.50)}
SEARCH_FEE = 0.01
BATCH = os.environ.get("PUBLISH_BATCH", "1") == "1"
spent = {"usd": 0.0}
_cl = None


def client():
    global _cl
    if _cl is None:
        _cl = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"], max_retries=4)
    return _cl


def _batched(kw, log):
    global BATCH
    try:
        b = client().messages.batches.create(requests=[{"custom_id": "a", "params": kw}])
        stop = time.time() + 40 * 60
        while b.processing_status != "ended" and time.time() < stop:
            time.sleep(15)
            b = client().messages.batches.retrieve(b.id)
        if b.processing_status == "ended":
            for r in client().messages.batches.results(b.id):
                if r.result.type == "succeeded":
                    return r.result.message
        else:
            client().messages.batches.cancel(b.id)
            BATCH = False  # one slow wait per run is enough
        log("    [llm] batch slow or failed, using a standard call")
    except Exception as e:
        log(f"    [llm] batch unavailable ({e}), using a standard call")
    return None


def _count(msg, model, half, label, log):
    u = msg.usage
    a, b = PRICE.get(model, PRICE[WRITER])
    if model == FAST and u.input_tokens > 100_000:
        a, b = a * 5, b * 5
    n = getattr(getattr(u, "server_tool_use", None), "web_search_requests", 0) or 0
    usd = (u.input_tokens * a + u.output_tokens * b) / 1e6 * (0.5 if half else 1) + n * SEARCH_FEE
    spent["usd"] += usd
    log(f"    [llm] {label}: {model} in={u.input_tokens} out={u.output_tokens}" + (f" searches={n}" if n else "") + (" batch" if half else "") + f" ${usd:.4f}")


def ask(prompt, *, label, model=FAST, system=None, effort="low", max_tokens=8000, batch=False, tools=None, log=print):
    """The model's message. Raises when the reply is a refusal or has no text."""
    kw = {"model": model, "max_tokens": max_tokens, "output_config": {"effort": effort}, "messages": [{"role": "user", "content": prompt}]}
    if system:
        kw["system"] = system
    if tools:
        kw["tools"] = tools
    msg, half = None, False
    if batch and BATCH and not tools:
        msg = _batched(kw, log)
        half = msg is not None
    if msg is None:
        with client().messages.stream(**kw) as s:
            msg = s.get_final_message()
    _count(msg, model, half, label, log)
    if msg.stop_reason == "max_tokens" and max_tokens < 24000:
        log(f"    [llm] {label}: cut off, asking again with more room")
        return ask(prompt, label=label, model=model, system=system, effort=effort, max_tokens=24000, batch=batch, tools=tools, log=log)
    if msg.stop_reason == "refusal":
        raise RuntimeError(f"{label}: the model declined")
    return msg


def text(msg):
    return "".join(b.text for b in msg.content if b.type == "text").strip()


def obj(msg):
    """The JSON object in a reply, tolerating raw newlines inside strings and text around it."""
    t = text(msg)
    for at in [x.start() for x in re.finditer(r"\{", t)][:3]:
        try:
            got = json.JSONDecoder(strict=False).raw_decode(t[at:])[0]
            if isinstance(got, dict):
                return got
        except ValueError:
            pass
    return {}
