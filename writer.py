"""Writes one article: plan the reader's questions, research them, write only from confirmed facts, then edit against those facts.

write() returns {"content", "title", "description", "image_query", "image_alt", "problems"}; an empty problems list means it may be published.
It raises research.NotEnough before any writing is paid for when the topic can't be sourced.
"""
import re

import llm
import research
import source_check

_WRITE = """You write for a U.S. website about {scope}. {tone}

Today is {today}. {year_rule}

TOPIC: {topic}
{news}{angle}
QUESTIONS THE READER HAS (answer every one marked MUST clearly and early; the others only if they help)
{questions}

FACT SHEET. Each line was confirmed on the page it names, today. S numbers are the sources.
{facts}
{site_facts}
WHAT TO WRITE
- Someone typed this topic because they have to decide or do something. After reading, they should know what to do without opening another tab.
- First two sentences: the direct answer, with its main condition. No warm-up.
- Then this block, once, with 3 to 5 specific takeaways under 20 words each:
```takeaways
- ...
```
- Then "## " sections in the order the reader needs them, with headings that say something. If the job has steps, give a numbered list in the order they're done. If the sheet has figures or options worth comparing, use one Markdown table.
- Use the details most articles miss: conditions, exceptions, deadlines, who it doesn't apply to, what goes wrong.
- End with "## FAQ" and 3 or 4 "### " questions, each with a 1 to 3 sentence answer, that add something the article hasn't said.
- As long as the facts carry it, usually 700 to 1,300 words. Never pad. No "Conclusion" and no "## Sources" (it's added for you).

FACTS
- Every rule, price, date, number, name and claim about how something works must come from the fact sheet{or_site}. Nothing from memory. What you may add is plain good sense: why a step matters, what order to do things in, what a fact means for the reader's choice, or a label or phrase to look for. If you aren't sure a tip is true, leave it out.
- Keep every limit in a fact: the state, the company, the year, "up to", "most". A rule from one state or one company is that state's or company's rule.
- Never tell the reader to look up, check or ask about something the sheet answers. If a question is marked NOT ANSWERED, spend one sentence on who decides it and exactly what to ask them.
- Link facts where you state them, on the words themselves, like [the deadline is 20 days](S3). Link every price, percentage, date rule and statistic, and each source you rely on at least once. Never write a web address or an S number any other way.
- Never write about the research itself: nothing like "the guidance used here", "sources don't say" or "no figure was found". Leave the point out instead.
- When a source sells the thing it describes, say whose claim it is.
- Any worked example starts with "**Example:**", says what's assumed, and uses arithmetic the reader can check by hand.

OTHER PAGES ON THIS SITE. Link to one of these where it truly helps, using its address exactly. Never mention a guide, tool or page that isn't listed.
{pages}

STYLE
- Plain, direct, friendly English at about an eighth-grade level. Contractions. Short paragraphs. Sentences of different lengths.
- Never first person, and never an invented reader, client, story or quote.{author}
- No dashes used as punctuation: use commas, colons, parentheses or a new sentence. US spelling.
- Don't use: {banned}.
- No "it's not X, it's Y", no rhetorical set-ups, no closing line that repeats the section, no bold label on every bullet.

Reply with only the article in Markdown, starting with a normal paragraph."""


_EDIT = """You are the last editor before an article goes live on a U.S. website about {scope}. Today is {today}.

QUESTIONS THE READER HAS
{questions}

FACT SHEET (everything the writer was allowed to rely on; S numbers are sources)
{facts}
{site_facts}
PAGES THAT EXIST ON THIS SITE
{pages}

ARTICLE
{article}

Compare the article with the fact sheet sentence by sentence, then fix what's wrong. Look for:
Knowing from memory that something is true isn't enough: if the sheet doesn't show it, cut it or narrow it to what the sheet shows.
1. A rule, number, date, name or claim about how something works that isn't in the sheet, or that says more than the sheet: a condition, state, company, year or "up to" dropped, "may" turned into "will", one company's rule given as everyone's.
2. A link on words its source doesn't support.
3. Wrong arithmetic, or two passages that contradict each other.
4. Advice that doesn't make sense in real life, could hurt or cost the reader, or is generic filler anyone could guess.
5. The reader sent off to look up something the sheet answers, or a MUST question left vague.
6. A sentence about the research itself ("the guidance used here", "sources don't give a figure"), or a table row or bullet with nothing to say.
7. A mention of a guide, tool or page that isn't in the list, first-person voice, or an invented person or story.
Sensible practical reasoning that follows from the facts is fine: leave it alone. Leave good sentences alone too, and don't restyle.

For each problem write:
<edit>
<find>the passage, copied exactly, a full sentence or line</find>
<replace>the corrected passage, or nothing to delete it</replace>
</edit>
Corrections use only the fact sheet, keep links in the same (S3) form, and use no dashes as punctuation.

Then decide whether the article, with your edits, deserves to be published. Hold it if a MUST question still has no real answer (unless it's marked NOT ANSWERED), if the main point can't be trusted, or if a reader would learn almost nothing.
<verdict>publish or hold</verdict>
<why>one sentence, only when holding</why>"""


_META = """Here is a finished article for a U.S. website about {scope}. The search topic was: {topic}

{article}

Reply with only JSON:
{{"title": "...", "description": "...", "image_query": "...", "image_alt": "..."}}

title: Title Case, 45 to 65 characters. Keep the words people search for. Say what the reader gets, or the answer itself. A number, place or date only if the article states it. No clickbait, no dash, no claim that a professional wrote or reviewed it.{news}
description: 140 to 155 characters, one or two full sentences that give the main answer in plain words.
image_query: 2 to 4 words for one concrete thing to show, such as an object, animal, room or place. If the topic is about an animal, start with that animal. No abstract words.
image_alt: under 12 words, describing a plain illustration of that thing."""


def _questions(qs):
    return "\n".join(f"- {'MUST' if q.get('must') else 'extra'}{' (NOT ANSWERED)' if q.get('open') else ''}: {q['q']}" for q in qs)


def _sheet(facts, qs):
    """The fact sheet as text, grouped by question, and the S-number of each source."""
    ids = {u: f"S{i}" for i, u in enumerate(dict.fromkeys(f["url"] for f in facts), 1)}
    out = []
    for i, q in enumerate(qs):
        rows = [f"- {ids[f['url']]} ({f['publisher']}): {f['fact']}" for f in facts if f["q"] == i]
        if rows:
            out.append(f"About \"{q['q']}\"\n" + "\n".join(rows))
    return "\n".join(out), ids


def _apply(content, reply, log):
    done = lost = 0
    for find, new in re.findall(r"<edit>\s*<find>\s*(.*?)\s*</find>\s*<replace>\s*(.*?)\s*</replace>\s*</edit>", reply, re.S):
        if find and content.count(find) == 1:
            content = content.replace(find, source_check.keep_marker(find, new))
            done += 1
        else:
            lost += 1
    log(f"    Editor: {done} fixes" + (f", {lost} couldn't be placed" if lost else ""))
    return re.sub(r"\n{3,}", "\n\n", content), lost


def _resolve(content, ids, allowed):
    """Turn (S3) links into real addresses, drop links to anything unknown, and list the sources used."""
    url_of = {v: k for k, v in ids.items()}
    used = []

    def one(m):
        words, to = m.group(1), research._tidy(m.group(2).strip())
        if to in url_of:
            used.append(url_of[to])
            return f"[{words}]({url_of[to]})"
        if to in url_of.values() or to in allowed:
            if to in url_of.values():
                used.append(to)
            return f"[{words}]({to})"
        return words
    content = re.sub(r"(?<!!)\[([^\]\n]+)\]\(((?:[^()\n]|\([^()\n]*\))+)\)", one, content)
    content = re.sub(r"\s*[\[(]S\d+(?:,\s*S\d+)*[\])]", "", content)
    return content, list(dict.fromkeys(used))


def _source_lines(urls, facts):
    pub = {f["url"]: f["publisher"] for f in facts}
    out, have = [], set()
    for u in urls:
        title = re.split(r"\s+[|–—]\s+|\s+-\s+(?=[A-Z][\w. ]+$)", source_check.page(u)[0])[0].strip()
        title = re.sub(r"[\[\]\n]", " ", title)[:110].strip()
        name = pub.get(u, research.host(u))
        if len(title) <= 8:
            words = re.sub(r"\.\w+$|[^A-Za-z]+", " ", u.rstrip("/").split("/")[-1]).split()
            title = " ".join(words).capitalize() if len(words) > 2 else ""
        if (title, name) in have:
            continue
        have.add((title, name))
        out.append(f"- [{title if len(title) > 8 else name}]({u})" + (f", {name}" if len(title) > 8 and name.lower() not in title.lower() else ""))
    return "\n".join(out)


def write(topic, ctx, news=None, log=print):
    """ctx: scope, tone, angle, today, year_rule, strict, site_facts, banned, real_author, pages [(title, address, note)]."""
    p = research.plan(topic, ctx["scope"], ctx["today"], ctx.get("angle", ""), news, log)
    facts = research.gather(topic, p, ctx["today"], ctx["strict"], news, log)
    sheet, ids = _sheet(facts, p["questions"])
    pages = "\n".join(f"- [{t}]({u})" + (f": {n}" if n else "") for t, u, n in ctx["pages"]) or "(none)"
    base = {"scope": ctx["scope"], "today": ctx["today"], "questions": _questions(p["questions"]), "facts": sheet, "pages": pages,
            "site_facts": f"\nCHECKED FIGURES FOR THIS SITE (also allowed; link the page they name when there is one)\n{ctx['site_facts']}\n" if ctx["site_facts"] else ""}
    story = (f"This is a news article. Say what happened and when, in the first paragraph, linked to the news report or a better source. Then spend most of the piece on what it means and what to do.\n"
             f"The story: {news['title']} ({news.get('published', '')})\n") if news else ""
    draft = llm.text(llm.ask(_WRITE.format(topic=topic, tone=ctx["tone"], year_rule=ctx["year_rule"], news=story, banned=ctx["banned"],
                                           angle=ctx["angle"] + "\n" if ctx.get("angle") else "", or_site=" or the checked figures" if ctx["site_facts"] else "",
                                           author=" The byline is a real person: never invent projects, employers, teams or opinions for them." if ctx["real_author"] else "", **base),
                             label="write", model=llm.WRITER, effort="low", max_tokens=16000, batch=True, log=log))
    draft = re.sub(r"^```(?:markdown)?\n(.*)\n```$", r"\1", draft, flags=re.S)
    review = llm.text(llm.ask(_EDIT.format(article=draft, **base), label="edit", model=llm.WRITER, effort="medium", max_tokens=16000, batch=True, log=log))
    content, lost = _apply(draft, review, log)
    problems = []
    if not re.search(r"<verdict>\s*publish\s*</verdict>", review, re.I):
        why = re.search(r"<why>\s*(.*?)\s*</why>", review, re.S)
        problems.append("The editor held it: " + (why.group(1) if why else "no verdict"))
    if lost > 1:
        problems.append(f"{lost} of the editor's corrections could not be applied")
    content, used = _resolve(content, ids, {u for _, u, _ in ctx["pages"]})
    content = re.split(r"(?m)^## Sources\s*$", content)[0].rstrip()
    faq = re.search(r"(?m)^## (?:FAQs?|Frequently Asked Questions)\s*$", content)
    at = faq.start() if faq else len(content)
    # a figure whose link was lost still gets its source listed
    used += [u for u in dict.fromkeys(f["url"] for f in facts if source_check.figures(f["fact"]) and set(source_check.figures(f["fact"])) <= set(source_check.figures(content))) if u not in used]
    if len(used) < 2 and len(facts) > 8:
        problems.append("The article links fewer than two of its sources")
    content = content[:at].rstrip() + "\n\n## Sources\n\n" + _source_lines(used, facts) + "\n\n" + content[at:]
    return {"content": content.rstrip() + "\n", "problems": problems}


def headline(topic, scope, content, news=False, log=print):
    """Title, description and picture for the finished text."""
    body = re.sub(r"\]\([^)]+\)", "]", content.split("\n## Sources")[0])
    got = llm.obj(llm.ask(_META.format(scope=scope, topic=topic, article=body[:14000], news=" Write a fresh headline, not the news outlet's." if news else ""),
                          label="title", max_tokens=3000, log=log))
    return {k: re.sub(r"\s+", " ", str(got.get(k, ""))).strip().strip('"') for k in ("title", "description", "image_query", "image_alt")}
