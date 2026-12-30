import json
import re
import time

import requests

import llm

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
SEARCH_MODEL = "claude-sonnet-5-5"
FAST_MODEL = "claude-haiku-5-5"
_STOP = set("the and for with from that this your their guide guidance about into over under page official national american association institute center centre department federal state services resource resources".split())


def _create(log=print, **kw):
    """One model call in the batch lane, with its cost logged and added up."""
    msg = llm._batched(kw, log) if llm.BATCH else None
    half = msg is not None
    if not half:
        msg = llm.client().messages.create(**kw)
    llm._count(msg, kw["model"], half, "enrich", log)
    return msg


def _sources_span(content):
    m = re.search(r"(?im)^## Sources[ \t]*\n", content)
    if not m:
        return None
    pos = end = m.end()
    for line in content[m.end():].splitlines(keepends=True):
        s = line.strip()
        if not s or s.startswith("- ") or (line[:1] in (" ", "\t") and end > m.end()) or (end == m.end() and s.endswith(":") and len(s) < 80):
            pos += len(line)
            if s:
                end = pos
            continue
        break
    return m.start(), m.end(), end


def _json(text):
    try:
        return json.loads(text[text.index("{"):text.rindex("}") + 1])
    except Exception:
        return None


# ── interactive blocks v1 (2026-12) ──────────────────────────────────────────
BLOCK_MODEL = "claude-sonnet-5-5"
DECIDE_SITES = {"fixitrightway", "chicken-keeper-guide", "rv-life-guide", "solar-home-planner", "home-insurance-guide", "gamedevproducer"}
_NUM = re.compile(r"^\s*(?:about|around|approx\.?|~)?\s*(\$)?\s*(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?(?!\d)\s*([kK](?![a-zA-Z]))?(?:\s*(?:to|-|–|—)\s*(\$)?\s*(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?\s*([kK](?![a-zA-Z]))?)?\s*(\+)?")
_ITEM = re.compile(r"^\d+[.)]\s+\S")


def parse_cell(text):
    m = _NUM.match(text.replace("**", ""))
    if not m:
        return None
    f = lambda i, d, k: float(i.replace(",", "") + ("." + d if d else "")) * (1000 if k else 1)
    lo = f(m.group(2), m.group(3), m.group(4))
    hi = f(m.group(6), m.group(7), m.group(8)) if m.group(6) else lo
    return (min(lo, hi), max(lo, hi), bool(m.group(9)), bool(m.group(1) or m.group(5)))


def _heading_before(lines, i):
    for j in range(i - 1, -1, -1):
        if re.match(r"^#{2,3} ", lines[j]):
            return lines[j].lstrip("#").strip()
    return ""


def _lists(lines):
    out, i, fence = [], 0, False
    while i < len(lines):
        if lines[i].startswith("```"):
            fence = not fence
        if fence or not _ITEM.match(lines[i]):
            i += 1
            continue
        s, items, j = i, [], i
        while j < len(lines):
            if _ITEM.match(lines[j]):
                items.append(lines[j])
                j += 1
            elif not lines[j].strip() and j + 1 < len(lines) and _ITEM.match(lines[j + 1]):
                j += 1
            else:
                break
        nums = [int(re.match(r"\d+", x).group()) for x in items]
        ok = nums == list(range(1, len(items) + 1)) and not any("{{" in x for x in items)
        if ok and len(items) >= 4 and (j >= len(lines) or not lines[j].startswith(("   ", "\t"))):
            out.append({"start": s, "end": j, "items": [re.sub(r"^\d+[.)]\s+", "", x) for x in items], "heading": _heading_before(lines, s)})
        i = j
    return out


def _tables(lines):
    out, i = [], 0
    while i < len(lines):
        if not lines[i].startswith("|") or i + 1 >= len(lines) or not re.match(r"^\|[\s:|-]+\|?\s*$", lines[i + 1]):
            i += 1
            continue
        j = i + 2
        while j < len(lines) and lines[j].startswith("|"):
            j += 1
        rows = [[c.strip() for c in l.strip().strip("|").split("|")] for l in [lines[i]] + lines[i + 2:j]]
        if len(rows) >= 4 and all(len(r) == len(rows[0]) for r in rows) and not any("\\|" in l or "{{" in l for l in lines[i:j]):
            numeric = []
            for c in range(1, len(rows[0])):
                vals = [parse_cell(r[c]) for r in rows[1:]]
                if all(vals) and len({(v[0], v[1]) for v in vals}) > 1:
                    numeric.append(c)
            if numeric:
                out.append({"start": i, "end": j, "rows": rows, "numeric": numeric, "heading": _heading_before(lines, i)})
        i = j
    return out


_S = {"type": "string"}
_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["steps", "ranges", "decide"], "properties": {
    "steps": {"type": "object", "additionalProperties": False, "required": ["use", "list", "title", "titles", "watch"], "properties": {
        "use": {"type": "boolean"}, "list": {"type": "integer"}, "title": _S, "titles": {"type": "array", "items": _S},
        "watch": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["step", "text"], "properties": {"step": {"type": "integer"}, "text": _S}}}}},
    "ranges": {"type": "object", "additionalProperties": False, "required": ["use", "table", "title", "cols"], "properties": {
        "use": {"type": "boolean"}, "table": {"type": "integer"}, "title": _S, "cols": {"type": "array", "items": {"type": "integer"}}}},
    "decide": {"type": "object", "additionalProperties": False, "required": ["use", "after_heading", "title", "intro", "start", "nodes"], "properties": {
        "use": {"type": "boolean"}, "after_heading": _S, "title": _S, "intro": _S, "start": _S,
        "nodes": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                  "required": ["id", "q", "hint", "options", "tone", "tag", "title", "text", "cost"], "properties": {
                      "id": _S, "q": _S, "hint": _S, "tone": {"type": "string", "enum": ["", "ok", "warn", "stop"]}, "tag": _S, "title": _S, "text": _S, "cost": _S,
                      "options": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["label", "next"], "properties": {"label": _S, "next": _S}}}}}}}}}}

_PLAN = """You add interactive blocks to a published article. Blocks only restructure what the article already says. They never add facts.

ARTICLE TITLE: {title}

CANDIDATE NUMBERED LISTS (for a "steps" checklist the reader can tick off):
{lists}

CANDIDATE TABLES (for "ranges": the table stays, with bars drawn in its numeric columns):
{tables}

SECTION HEADINGS: {headings}

{decide_rule}

Decide:
1. steps: use=true only for a numbered list that is a procedure the reader carries out, in order (not a ranking, not a list of facts or options). Pick the best one. "titles": for every item, in order, a 2 to 6 word imperative summary of that item using only its own words and facts ("Dry the area thoroughly"). "title": a short name for the procedure ("Regrout a small section"). "watch": up to 3 cautions copied word for word from article text OUTSIDE the list (a warning or "what can go wrong" passage elsewhere), each tied to the step it applies to; never repeat text that is already inside a list item; leave empty when there is none.
2. ranges: use=true only for a table whose numeric columns compare costs, amounts, times or sizes across rows, where bars make the comparison faster to read. "cols": the numeric column indexes to draw (from the candidate's numeric list, same unit, at most 3). "title": the finding the table shows, in plain words, with no number the table lacks.
3. decide: see the rule above.

Set use=false and leave other fields empty ("" or [] or 0) for any block that does not clearly help. Plain words, short sentences, sentence case, no em dashes, no hype.

ARTICLE:
{article}"""

_DECIDE_ON = """DECIDE (allowed for this site): use=true only when the article gives guidance that depends on the reader's situation (diagnosing a problem, or choosing between options). Build a short decision tree: 2 to 4 questions, each with 2 to 4 answer options, ending in 3 to 6 outcomes. Questions are things the reader can check or knows ("Where is the crack?"). Each outcome restates guidance the article actually gives, in 1 to 3 short sentences; never add a fact, number, cost, product or claim the article does not state. "cost" only when the article gives that figure for that outcome, otherwise "". Outcome "tone": ok (safe to handle yourself), warn (go carefully, or a specific fix), stop (get a professional or act urgently); questions use tone "". "tag" is a 2 to 4 word label for the outcome ("Weekend job", "Call a pro"). Ids: short lowercase words with underscores. "start" is the first question's id. "after_heading" is the exact text of the section heading the tree should follow (it is placed at the end of that section). Questions set q (one short question, under 15 words), hint (optional, one short line for details such as a list of signs) and options; outcomes set tag, title, text, cost and have no options."""
_DECIDE_OFF = "DECIDE: not used on this site. Set decide.use=false."


def _nums(s):
    return {n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", s)}


def _clean(s, n):
    s = re.sub(r"\s*—\s*", ", ", str(s or "")).strip()
    if len(s) <= n:
        return s
    cut = s[:n].rsplit(". ", 1)[0]
    return cut + "." if len(cut) > n // 3 else s[:n].rsplit(" ", 1)[0]


def _norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[*_`]", "", s)).strip().lower()


def _check_decide(d, article, headings):
    nodes = {}
    for n in d.get("nodes", []):
        nid = str(n.get("id", ""))
        if not re.fullmatch(r"[a-z0-9_]{1,24}", nid) or nid in nodes:
            return None, "bad id"
        nodes[nid] = n
    start = d.get("start")
    if start not in nodes or not 3 <= len(nodes) <= 14:
        return None, "bad size/start"
    qs = [k for k, n in nodes.items() if n.get("options")]
    outs = [k for k, n in nodes.items() if not n.get("options")]
    if not 1 <= len(qs) <= 5 or not 2 <= len(outs) <= 7:
        return None, "bad shape"
    seen, stack = set(), [(start, ())]
    while stack:
        k, path = stack.pop()
        if k in path:
            return None, "cycle"
        seen.add(k)
        for o in nodes[k].get("options", []):
            if o.get("next") not in nodes:
                return None, "dangling"
            stack.append((o["next"], path + (k,)))
    if seen != set(nodes):
        return None, "unreachable"
    art = _nums(article)
    texts = [d.get("title", ""), d.get("intro", "")]
    for k, n in nodes.items():
        if n.get("options"):
            if not 2 <= len(n["options"]) <= 4 or not n.get("q"):
                return None, "bad options"
            texts += [n["q"], n.get("hint", "")] + [o.get("label", "") for o in n["options"]]
        else:
            if n.get("tone") not in ("ok", "warn", "stop") or not n.get("title") or not n.get("text"):
                return None, "bad outcome"
            texts += [n.get("tag", ""), n["title"], n["text"], n.get("cost", "")]
    extra = _nums(" ".join(texts)) - art
    if extra:
        return None, f"numbers not in article: {sorted(extra)[:4]}"
    h = next((x for x in headings if _norm(x) == _norm(d.get("after_heading", ""))), None)
    if not h:
        return None, "heading not found"
    out = {"title": _clean(d.get("title"), 90), "intro": _clean(d.get("intro"), 200), "start": start, "nodes": {}}
    for k, n in nodes.items():
        if n.get("options"):
            out["nodes"][k] = {"q": _clean(n["q"], 220), "hint": _clean(n.get("hint"), 240), "options": [{"label": _clean(o["label"], 90), "next": o["next"]} for o in n["options"]]}
        else:
            out["nodes"][k] = {"tone": n["tone"], "tag": _clean(n.get("tag"), 40), "title": _clean(n["title"], 120), "text": _clean(n["text"], 420), "cost": _clean(n.get("cost"), 140)}
    return (out, h), ""


def add_blocks(content, title, repo, log=print, model=BLOCK_MODEL):
    """Pick and spec interactive blocks for an article. Returns (new_content, spec) or (content, None)."""
    lines = content.split("\n")
    lists, tables = _lists(lines), _tables(lines)
    headings = [l[3:].strip() for l in lines if l.startswith("## ") and not re.match(r"## (Sources|Frequently Asked|FAQ)", l, re.I)]
    allow_decide = repo in DECIDE_SITES
    if not lists and not tables and not allow_decide:
        return content, None
    ls = "\n".join(f"[{n}] under \"{c['heading']}\":\n" + "\n".join(f"   {k + 1}. {x}" for k, x in enumerate(c["items"])) for n, c in enumerate(lists)) or "(none)"
    ts = "\n".join(f"[{n}] under \"{c['heading']}\": header {c['rows'][0]}, numeric columns {c['numeric']}, first row {c['rows'][1]}" for n, c in enumerate(tables)) or "(none)"
    prompt = _PLAN.format(title=title, lists=ls, tables=ts, headings=json.dumps(headings), decide_rule=_DECIDE_ON if allow_decide else _DECIDE_OFF, article=content[:24000])
    m = _create(log, model=model, max_tokens=8000, output_config={"effort": "low", "format": {"type": "json_schema", "schema": _SCHEMA}},
                           messages=[{"role": "user", "content": prompt}])
    plan = _json("".join(b.text for b in m.content if b.type == "text")) or {}
    spec, edits, notes = {}, [], []
    st = plan.get("steps") or {}
    if st.get("use") and 0 <= st.get("list", -1) < len(lists):
        c = lists[st["list"]]
        titles = [_clean(t, 60) for t in st.get("titles", [])]
        if len(titles) == len(c["items"]) and all(titles):
            art = _norm(content)
            items = [_norm(x) for x in c["items"]]
            titles = ["" if items[k].startswith(_norm(x).rstrip(".")) else x for k, x in enumerate(titles)]
            if titles.count("") * 2 >= len(titles):
                titles = [""] * len(titles)
            watch = {str(w["step"]): (lambda s: s[:1].upper() + s[1:])(_clean(w["text"], 220)) for w in st.get("watch", [])[:3]
                     if 1 <= w.get("step", 0) <= len(titles) and len(w.get("text", "")) > 12 and _norm(w["text"]).rstrip(".") in art
                     and _norm(w["text"]).rstrip(".") not in " ".join(items)}
            spec["steps"] = {"title": _clean(st.get("title"), 90) or "Step by step", "sub": "Tick steps off as you go. Your progress stays on this device.", "titles": titles, "watch": watch}
            edits.append((c["start"], c["end"], "steps"))
        else:
            notes.append("steps: title count mismatch")
    rg = plan.get("ranges") or {}
    if rg.get("use") and 0 <= rg.get("table", -1) < len(tables):
        c = tables[rg["table"]]
        cols = [x for x in rg.get("cols", []) if x in c["numeric"]][:3]
        if cols and len({parse_cell(c["rows"][1][x])[3] for x in cols}) == 1:
            spec["ranges"] = {"title": _clean(rg.get("title"), 110) or c["heading"], "cols": cols}
            edits.append((c["start"], c["end"], "ranges"))
        else:
            notes.append("ranges: bad cols")
    dc = plan.get("decide") or {}
    if allow_decide and dc.get("use"):
        res, why = _check_decide(dc, content, headings)
        if res:
            spec["decide"], h = res
            hi = next(i for i, l in enumerate(lines) if l.startswith("## ") and _norm(l[3:]) == _norm(h))
            end = next((i for i in range(hi + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
            while end > hi + 1 and not lines[end - 1].strip():
                end -= 1
            if not any(s < end <= e for s, e, _ in edits):
                edits.append((end, end, "decide"))
        else:
            notes.append(f"decide rejected: {why}")
    for s, e, kind in sorted(edits, reverse=True):
        if kind == "decide":
            lines[s:e] = ["", '{{< ib "decide" />}}', ""]
        else:
            lines[s:e] = ["", f'{{{{< ib "{kind}" >}}}}'] + lines[s:e] + [f"{{{{< /ib >}}}}", ""]
    log(f"    Blocks: {', '.join(spec) or 'none'}" + (f" ({'; '.join(notes)})" if notes else ""))
    if not spec:
        return content, None
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)), spec


def commit_files(org, repo, files, message, token):
    """One commit with several files via the Git Data API (one Cloudflare build instead of several)."""
    api = f"https://api.github.com/repos/{org}/{repo}"
    h = {"Authorization": f"token {token}", "Accept": "application/vnd.github+json"}
    for attempt in range(4):
        head = requests.get(f"{api}/git/ref/heads/main", headers=h, timeout=30).json()["object"]["sha"]
        base = requests.get(f"{api}/git/commits/{head}", headers=h, timeout=30).json()["tree"]["sha"]
        tree = requests.post(f"{api}/git/trees", headers=h, timeout=60, json={"base_tree": base, "tree": [
            {"path": p, "mode": "100644", "type": "blob", "content": c} for p, c in files.items()]}).json()["sha"]
        commit = requests.post(f"{api}/git/commits", headers=h, timeout=30, json={"message": message, "tree": tree, "parents": [head]}).json()["sha"]
        r = requests.patch(f"{api}/git/refs/heads/main", headers=h, timeout=30, json={"sha": commit})
        if r.status_code == 200:
            return True
        time.sleep(3 * (attempt + 1))
    return False


# ── homepage how-to player (2026-12) ─────────────────────────────────────────
_HOME = """Turn this article into a short animated how-to for the website's homepage. Visitors watch it play step by step, then click through to the full article.

ARTICLE TITLE: {title}

Return:
- "title": "How to ..." naming the task the article teaches, at most 60 characters, sentence case.
- "steps": 4 or 5 steps in the order a reader does them. Each step has:
  - "icon": one name from this list that best pictures the step: {icons}
  - "title": 2 to 5 words, imperative ("Shut off the power").
  - "text": one plain sentence, at most 22 words, restating what the article says to do in that step.
Use only what the article states. No number, product, cost or claim the article lacks. No em dashes. No hype.

ARTICLE:
{article}"""
_HOME_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["title", "steps"], "properties": {
    "title": _S, "steps": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["icon", "title", "text"],
                                                      "properties": {"icon": _S, "title": _S, "text": _S}}}}}


def home_howto(content, title, icons, api_key, model=BLOCK_MODEL):
    m = _create(print, model=model, max_tokens=3000, output_config={"effort": "low", "format": {"type": "json_schema", "schema": _HOME_SCHEMA}},
                           messages=[{"role": "user", "content": _HOME.format(title=title, icons=", ".join(icons), article=content[:24000])}])
    d = _json("".join(b.text for b in m.content if b.type == "text")) or {}
    steps = d.get("steps") or []
    if not 4 <= len(steps) <= 5:
        return None, "step count"
    if any(s.get("icon") not in icons for s in steps):
        return None, "bad icon"
    extra = _nums(" ".join([d.get("title", "")] + [s["title"] + " " + s["text"] for s in steps])) - _nums(content)
    if extra:
        return None, f"numbers not in article: {sorted(extra)}"
    if any(len(s["text"].split()) > 26 or len(s["title"].split()) > 6 for s in steps):
        return None, "too long"
    return {"title": _clean(d["title"], 70), "steps": [{"icon": s["icon"], "title": _clean(s["title"], 50), "text": _clean(s["text"], 200)} for s in steps]}, ""
