#!/usr/bin/env python3
"""
Shared article publisher for the Hugo sites in this org. Runs from a site's checkout and commits Markdown to GitHub.

For each topic: check it isn't already covered, research it (research.py), write and edit it from the confirmed facts (writer.py),
check every figure against its linked page (source_check.py), then add links, blocks and a picture and commit.
A topic without good sources is set aside before it's written. An article that fails a check is saved as an unpublished draft.
"""

import os
import re
import sys
import json
import random
import argparse
import requests
import base64
import csv
import io
import enrich
import llm
import research
import source_check
import own_image
import writer
from datetime import datetime, timezone
from pathlib import Path

# ── CONFIG ──────────────────────────────────────────────────────────────────

GITHUB_TOKEN            = os.environ.get("PIPELINE_TOKEN") or os.environ.get("GITHUB_TOKEN", "")
GITHUB_ORG              = os.environ.get("PORTFOLIO_ORG") or os.environ.get("GITHUB_ORG", "peacoat-sites")
AMAZON_TRACKING_ID      = os.environ.get("AMAZON_TRACKING_ID", "")

SITES = json.loads(os.environ.get("SITES_CONFIG", "{}"))

# Runs from the site's checkout; pipeline/site.json there holds what differs per site
SITE_ROOT = Path.cwd()
_site_json = SITE_ROOT / "pipeline" / "site.json"
SITE_CFG = json.loads(_site_json.read_text(encoding="utf-8")) if _site_json.exists() else {}
SITE_FACTS = SITE_CFG.get("facts", "")
PLAIN_MARKUP = SITE_CFG.get("plain_markup", False)
REAL_AUTHOR = SITE_CFG.get("real_author", False)  # the byline is a real person, not an editorial team
BYLINE_NOTE = ("under a real person's byline, and that person has not described any of these experiences" if REAL_AUTHOR else
               "under the site's editorial-team byline, with no professional license or career history behind it")
NEWS_EVERY = SITE_CFG.get("news_every", 6)  # evergreen gets ~8x the search impressions of news

GH_HEADERS = {
    "Authorization": f"token {GITHUB_TOKEN}",
    "Accept": "application/vnd.github.v3+json",
    "Content-Type": "application/json",
}

# ── SITE PERSONAS ─────────────────────────────────────────────────────────────
# Voice, YMYL flag and closing note for each site.

SITE_PERSONAS = {
    "injury-victim-guide": {
        "tone": (
            'Write as a well-informed consumer advocate for injury victims. You understand how insurers '
            'and adjusters typically evaluate and value claims, from public sources and common industry '
            'practice, and you explain legal concepts the way a knowledgeable friend would: clear, '
            'direct, no jargon unless you define it immediately. Be empathetic but practical. Never give '
            'legal advice, but make sure readers understand their rights and options. Never claim a '
            'personal career, past cases, or clients.'
        ),
        "ymyl": True,
        "disclaimer": (
            "*This article is for general informational purposes only and does not constitute legal advice. "
            "Laws vary by state. Consult a licensed personal injury attorney in your jurisdiction for advice "
            "specific to your situation. Most personal injury attorneys offer free consultations.*"
        ),
    },
    "medicare-starter": {
        "tone": (
            'Write as a patient, reassuring Medicare guide. Explain Medicare the way you would walk a '
            'trusted family member through it: warm, clear, never condescending, thorough. Use plain '
            'English, define acronyms immediately, and point readers to official resources like '
            'Medicare.gov. Never claim a personal career, counseling sessions, or clients.'
        ),
        "ymyl": True,
        "disclaimer": (
            "*This article is for informational purposes only. Medicare rules change annually. "
            "Always verify current plan details at Medicare.gov or by calling 1-800-MEDICARE (1-800-633-4227). "
            "This site does not sell insurance or recommend specific plans.*"
        ),
    },
    "solar-planner-guide": {
        "tone": (
            'Write as a data-driven, honest solar analyst. Tell readers what installers might not, '
            'including when solar is a poor fit. Back claims with real figures from named sources like '
            'SEIA, EnergySage, and NREL. Write for the curious homeowner making an informed decision. '
            'Never claim personal installations, clients, or a career history.'
        ),
        "ymyl": False,
        "disclaimer": "",
    },
    "solar-home-planner": {
        "tone": (
            'Write as a technically fluent guide to residential and DIY solar for the hands-on homeowner '
            'who wants the technical details, not the marketing pitch. Cover permits, HOA rules, system '
            'sizing, electrical safety, and contractor red flags. Be practical and specific and respect '
            "the reader's intelligence. Never claim a license, personal installations, or a career "
            'history.'
        ),
        "ymyl": False,
        "disclaimer": "",
    },
    "home-insurance-guide": {
        "tone": (
            'Write as a skeptical consumer advocate who knows where homeowner coverage gaps hide and what '
            "insurers don't advertise, based on policy language, regulator guidance, and common claim "
            'practices. Explain what policies actually cover in plain language and help readers ask the '
            'right questions before they buy or renew. Never claim a personal career, claims you handled, '
            'or clients.'
        ),
        "ymyl": True,
        "disclaimer": (
            "*This article is for general informational purposes only and does not constitute insurance advice. "
            "Coverage details, exclusions, and costs vary significantly by insurer, policy type, and location. "
            "Always review your policy documents and consult a licensed insurance professional for advice "
            "specific to your situation.*"
        ),
    },
    "mortgage-advisor-guide": {
        "tone": (
            'Write as a plain-spoken mortgage explainer for first-time buyers and people weighing a '
            'refinance, not bankers. Explain how underwriting and pricing actually work, call out the '
            'real downsides rather than the sales pitch, and use concrete worked examples instead of '
            'jargon. Keep it conversational, honest, and simple. Never claim a personal career, loans you '
            'underwrote, or borrowers you helped.'
        ),
        "ymyl": True,
        "disclaimer": (
            "*This article is for educational purposes only and does not constitute financial or mortgage advice. "
            "Mortgage rates change daily and vary by lender, loan type, credit profile, and property details. "
            "Consult a HUD-approved housing counselor (find one at hud.gov) or licensed mortgage professional "
            "for guidance specific to your financial situation.*"
        ),
    },
    "therapy-finder-guide": {
        "tone": (
            'Write as a warm, practical mental health educator who helps people understand and reach '
            "care. Don't minimize struggles and don't catastrophize. Explain therapy types clearly, "
            'address common fears about starting therapy, and point readers toward legitimate '
            'professional resources. Never claim to be a therapist or clinician, and never describe '
            'clients or sessions.'
        ),
        "ymyl": True,
        "disclaimer": (
            "*This article is for general informational purposes only and does not constitute mental health, "
            "medical, or clinical advice. If you are in crisis or experiencing a mental health emergency, "
            "please contact the 988 Suicide and Crisis Lifeline (call or text 988) or go to your nearest "
            "emergency room. Always consult a licensed mental health professional for care specific to your needs.*"
        ),
    },
    "pet-doctor-guide": {
        "tone": (
            'Write as a practical, honest guide for pet owners who want real information, not a vague '
            "'consult your vet for everything'. Give clear guidance on what is an emergency, what can "
            'wait, and how to talk with a vet, and be honest when something is beyond what an owner '
            'should handle at home. Never claim to be a vet or vet tech, and never describe patients, '
            'clinics, or cases.'
        ),
        "ymyl": True,
        "disclaimer": (
            "*This article is for general informational purposes only and does not constitute veterinary advice. "
            "Pet health symptoms can have many causes and require professional evaluation. Always consult a "
            "licensed veterinarian for diagnosis and treatment specific to your pet.*"
        ),
    },
    "small-biz-finance-guide": {
        "tone": (
            'Write as a direct, no-nonsense small business finance explainer. Explain financial systems, '
            'funding, taxes, and the numbers the way a trusted advisor would, without jargon or upsell, '
            'for owners who are not accountants. Never claim to be a CPA or CFO, and never describe '
            'clients or businesses you advised.'
        ),
        "ymyl": True,
        "disclaimer": (
            "*This article is for general informational purposes only and does not constitute financial, tax, "
            "or legal advice. Business finance and tax rules vary by entity type, state, and individual "
            "circumstances. Consult a qualified CPA, enrolled agent, or business attorney for advice "
            "specific to your situation.*"
        ),
    },
    "rv-life-guide": {
        "tone": (
            'Write as a candid guide for people living the RV life or seriously considering it, not '
            'tourists. Be honest about the hard parts (repairs, campground realities, budget surprises) '
            'and the good parts. Ground recommendations in owner manuals, manufacturer specs, and widely '
            'reported owner experience. Never claim personal trips, years on the road, or repairs you '
            'did.'
        ),
        "ymyl": False,
        "disclaimer": "",
    },
    "keto-living-guide": {
        "tone": (
            'Write as an evidence-focused low-carb nutrition explainer who cuts through the hype: what '
            'the research actually shows, what works for most people, and where keto gets oversold. Be '
            'practical and free of dogma for readers who want honest, specific guidance, not '
            'cheerleading. Never claim to be a dietitian, and never describe clients or your own diet.'
        ),
        "ymyl": True,
        "disclaimer": (
            "*This article is for general informational purposes only and does not constitute medical or "
            "dietary advice. Always consult a licensed healthcare provider or registered dietitian before "
            "making significant changes to your diet, especially if you have a medical condition.*"
        ),
    },
    "chicken-keeper-guide": {
        "tone": (
            'Write as a practical backyard chicken guide for people who want real information, not the '
            'sanitized hatchery version. Be specific about breeds, feed, coop design, predator '
            'protection, and the problems keepers commonly run into. Never claim your own flock, years of '
            'keeping, or personal experiences.'
        ),
        "ymyl": False,
        "disclaimer": "",
    },
    "gamedevproducer": {
        "tone": (
            "Write for people who want to make games, not just dream about them, in a direct, practical production voice. "
            "Be honest about business realities, technical tradeoffs, and what separates games that ship from games that die in development. "
            "No hype, no gatekeeping. The byline belongs to a real producer, so never write in the first person about experiences, "
            "projects, teams, hires, meetings or results: give the lesson directly, or use a clearly hypothetical example or a cited public postmortem."
        ),
        "ymyl": False,
        "disclaimer": "",
    },
    "seniorstrength": {
        "tone": (
            'Write as a safety-first guide to strength, balance, and mobility for adults over 60, '
            'grounded in guidance from bodies like the CDC, NIA, and ACSM. Explain what works and what '
            'common advice gets wrong, clearly and never condescendingly. Never claim to be a trainer or '
            'therapist, and never describe clients.'
        ),
        "ymyl": True,
        "disclaimer": (
            "*This article is for general informational purposes only and does not constitute medical or "
            "fitness advice. Consult your physician or a licensed physical therapist before starting a "
            "new exercise program, especially if you have existing health conditions.*"
        ),
    },
    "fixitrightway": {
        "tone": (
            'Write as a practical home-repair guide for homeowners deciding whether to DIY or hire a pro. '
            'Be specific about what jobs involve, what they cost, when permits or licensed trades are '
            'needed, and how to avoid expensive mistakes. Never claim to be a contractor, and never '
            'describe jobs, houses, or clients of your own.'
        ),
        "ymyl": False,
        "disclaimer": "",
    },
}


# ── AMAZON AFFILIATE ──────────────────────────────────────────────────────────


_AMZ_TAG_RE = re.compile(r'(https?://[^\s)"\'\]]*amazon\.[a-z.]+/[^\s)"\'\]]*?[?&]tag=)([A-Za-z0-9_-]+)')

def normalize_amazon_tags(text: str) -> str:
    """The model sometimes writes inline Amazon links with placeholder tags
    (youraffiliatetag-20, example-20, ...) that earn nothing. Force every
    Amazon URL tag to the real associate tag before commit."""
    good = AMAZON_TRACKING_ID or "contentportfo-20"
    return _AMZ_TAG_RE.sub(lambda m: m.group(1) + good, text)


_DUP_STOP = {'how','to','a','an','the','for','in','on','of','and','or','your','you','with',
             'without','vs','best','guide','is','are','do','does','can','what','when','why',
             'my','it','at','be','this'}

def _slug_tokens(slug: str) -> frozenset:
    return frozenset(w for w in slug.split('-') if w and w not in _DUP_STOP)


# ── PUBLISHED KEYWORD TRACKING ────────────────────────────────────────────────

def get_published_slugs(repo: str) -> set:
    """Fetch list of already-published article filenames from GitHub."""
    try:
        r = requests.get(
            f"https://api.github.com/repos/{GITHUB_ORG}/{repo}/contents/content/posts",
            headers=GH_HEADERS,
            timeout=15
        )
        if r.status_code == 200:
            return {f["name"].replace(".md", "") for f in r.json() if isinstance(f, dict)}
    except Exception:
        pass
    return set()


def keyword_to_slug(keyword: str) -> str:
    import re
    slug = keyword.lower()
    slug = re.sub(r"[^a-z0-9\s-]", "", slug)
    slug = re.sub(r"\s+", "-", slug.strip())
    return slug[:70]


def _clip_desc(t: str, limit: int = 160) -> str:
    """Shorten a meta description without stopping mid-sentence."""
    import re
    t = " ".join((t or "").split())
    if len(t) <= limit:
        return t
    cut = t[:limit + 1]
    ends = [m.end() for m in re.finditer(r"[.!?](?=\s|$)", cut)]
    if ends and ends[-1] >= 45:
        return cut[:ends[-1]]
    cut = cut[:limit].rsplit(" ", 1)[0]
    i = max(cut.rfind(", "), cut.rfind("; "))
    if i >= 90:
        cut = cut[:i]
        j = cut.rfind(", ")
        if j > 0 and len(cut[j + 2:].split()) <= 5 and not re.search(r"\b(and|or)\b", cut[j:]):
            cut = cut[:j] + " and " + cut[j + 2:]
    return re.sub(r"(?:[\s,;:]+(?:and|or|the|a|an|to|of|for|with|in|on|your|that|so|how|what|by|from|without|than|as|at|if|when|while|because|which|can|is|are|careful))+$", "", cut).rstrip(" ,;:") + "."


def _normalize_faq(content: str) -> str:
    """Cheap drafts sometimes write FAQs as bare question H2s; fold a trailing run of them under one FAQ heading."""
    if re.search(r"(?im)^#{2,3}[ \t]*(?:FAQs?\b|Frequently Asked|Common Questions|Questions People|Q\s*&\s*A)", content):
        return content
    lines = content.split("\n")
    qidx = [i for i, l in enumerate(lines) if re.match(r"^## .+\?\s*$", l)]
    if len(qidx) < 3:
        return content
    run = [qidx[-1]]
    for i in reversed(qidx[:-1]):
        if any(l.startswith("## ") for l in lines[i + 1:run[0]]):
            break
        run.insert(0, i)
    if len(run) < 3:
        return content
    for i in run:
        lines[i] = "###" + lines[i][2:]
    lines.insert(run[0], "## Frequently Asked Questions\n")
    return "\n".join(lines)


def _latest_year_rule(now) -> str:
    if now.month >= 11:
        return (f"{now.year + 1} may be mentioned only for figures, rules or deadlines already announced for that year, and always labeled {now.year + 1}. "
                f"Never reference a year later than {now.year + 1}.")
    return f"Never reference a year later than {now.year}."


_BANNED_WORDS = (
    "delve, dive into, navigate, navigating, realm, landscape, tapestry, journey, embark, robust, "
    "leverage, seamless, elevate, unlock, harness, foster, cultivate, crucial, essential, vital, pivotal, "
    "holistic, myriad, plethora, testament, underscore, game-changer, in conclusion, in summary, "
    "it's worth noting, it is important to note, that said, ultimately, at the end of the day, ever-evolving, "
    "when it comes to, rest assured, look no further, the bottom line, first and foremost, moreover, "
    "furthermore, firstly, secondly, in today's fast-paced world, utilize, streamline, empower, boasting, "
    "meticulous, meticulously, notably, subsequently, consequently, additionally, cutting-edge, ecosystem, "
    "synergy, whopping, treasure trove, comprehensive, in a nutshell, needless to say, without further ado, "
    "buckle up, let's unpack, spoiler alert, here's the thing, here's the kicker, let's break it down, "
    "let's dive in, the reality is, truth be told, make no mistake, real talk, trust me, stands as, "
    "a testament to, plays a key role, plays a crucial role, plays a vital role, nestled, vibrant, rich tapestry, "
    "ever-changing, deep dive, experts say, experts agree, studies show, research shows"  # slop-v4
)


# ── CONTENT POST-PROCESSING (deterministic de-slop + chart rendering) ─────────


def _scrub_slop(content: str) -> str:
    content = re.sub(r"(?m)^(\s*(?:[-*]|\d+\.)?\s*\*\*[^*\n]{2,40}?)\*\*[ \t]*\u2014[ \t]*", r"\1:** ", content)
    content = re.sub(r"(?m)^As of [A-Z][a-z]+ \d{4},[ \t]*\n", "", content)
    c = re.sub(r"[ \t]*\u2014[ \t]*", ", ", content)
    c = re.sub(r" ,[ \t]+", ", ", c)
    c = re.sub(r"(?<=\w) -- (?=\w)", ", ", c)
    c = re.sub(r"\n#{2,3}[ \t]*(?:In Conclusion|Conclusion|Final Thoughts|Wrapping Up|The Bottom Line|Summary)[ \t]*\n",
               "\n", c, flags=re.I)
    c = re.sub(r"(^|(?<=[.!?])\s+)[Ii]t(?:'|\u2019)s worth noting that\s+(\w)",
               lambda m: m.group(1) + m.group(2).upper(), c, flags=re.M)
    c = re.sub(r"(^|(?<=[.!?])\s+)[Ii]t is (?:also )?important to note that\s+(\w)",
               lambda m: m.group(1) + m.group(2).upper(), c, flags=re.M)
    c = re.sub(r"(?m)^(?:In conclusion|In summary|Ultimately|At the end of the day),\s+(\w)",
               lambda m: m.group(1).upper(), c)
    c = re.sub(r"(^|(?<=[.!?])[ \t]+)(?:Honestly|Look|Trust me|Truth be told|Make no mistake),[ \t]+(\w)",
               lambda m: m.group(1) + m.group(2).upper(), c, flags=re.M)
    c = re.sub(r"(^|(?<=[.!?])[ \t]+)(?:Here(?:'|\u2019)s the thing|The reality is|Real talk):[ \t]+(\w)",
               lambda m: m.group(1) + m.group(2).upper(), c, flags=re.M)
    c = re.sub(r"(^|(?<=[.!?])[ \t]+)Let(?:'|\u2019)s (?:dive in|break (?:it|this) down)[.!:][ \t]*", r"\1", c, flags=re.M)
    return c


_TAKEAWAYS_FENCE_RE = re.compile(r"```takeaways[^\n]*\n(.*?)```", re.S)

def _render_takeaways(content: str) -> str:
    def esc(s):
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    def one(m):
        items = [l.strip()[2:].strip() for l in m.group(1).splitlines() if l.strip().startswith("- ")]
        items = [i for i in items if i][:6]
        if len(items) < 2:
            return ""
        lis = "".join(
            ('<li>' if PLAIN_MARKUP else '<li style="margin:5px 0">') + re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", esc(i)) + "</li>"
            for i in items)
        if PLAIN_MARKUP:
            return f'\n<div class="kt"><p class="kt-label">Key takeaways</p><ul>{lis}</ul></div>\n'
        return ('\n<div class="kt" style="margin:26px 0;padding:18px 22px;border:1px solid var(--border,#e7e5e4);'
                'border-left:4px solid var(--accent,#4338ca);border-radius:12px;background:var(--surface2,#f8fafc)">'
                '<div style="font-size:.72rem;font-weight:700;letter-spacing:.09em;text-transform:uppercase;'
                'color:var(--accent,#4338ca);margin-bottom:8px">Key takeaways</div>'
                f'<ul style="margin:0;padding-left:1.15em">{lis}</ul></div>\n')
    return _TAKEAWAYS_FENCE_RE.sub(one, content, count=1)

_LINK_STOP = {"2024", "2025", "2026", "the", "and", "for", "with", "your", "what", "when", "how",
              "why", "guide", "best", "you", "can", "does", "much", "get", "top", "new", "actually", "really", "explained"}

# A link phrase needs at least one word outside this list ("make sense" matched a refinance page)
_LINK_WEAK = {"make", "makes", "sense", "real", "work", "works", "working", "that", "this", "actually", "before", "after",
              "cost", "costs", "low", "high", "need", "needs", "know", "worth", "take", "takes", "give", "help", "helps",
              "start", "stop", "keep", "find", "use", "using", "long", "last", "time", "times", "day", "days", "week",
              "weeks", "month", "months", "year", "years", "first", "next", "more", "less", "most", "right", "good",
              "better", "without", "during", "between", "should", "people", "things", "ways", "often", "now", "one", "two"}

def _live_slugs(published) -> set:
    """Addresses of pages that are actually live, so links never point at an unpublished draft."""
    import re
    folder = SITE_ROOT / "content" / "posts"
    if not folder.is_dir():
        return set(published)
    live = set()
    for p in folder.glob("*.md"):
        head = p.read_text(encoding="utf-8", errors="replace").split("\n---", 1)[0]
        if p.stem == "_index" or re.search(r"^draft:\s*true", head, re.M | re.I):
            continue
        m = re.search(r'^slug:\s*["\']?([^"\'\n]+?)["\']?\s*$', head, re.M)
        live.add(m.group(1) if m else p.stem)
    return live


def _inject_internal_links(content: str, published, url_prefix: str = "/", max_links: int = 3) -> str:
    # Anchor must cover >=70% of the target slug's IDF-weighted words (so generic phrases like
    # "homeowners insurance" never point at a narrow page); never in the opening paragraph or Sources.
    import math
    toks_of = {s: [t for t in s.split("-") if t and t not in _LINK_STOP and len(t) > 2] for s in published}
    df = {}
    for ts in toks_of.values():
        for t in set(ts):
            df[t] = df.get(t, 0) + 1
    n = max(len(toks_of), 1)
    idf = {t: math.log(n / c) + 0.1 for t, c in df.items()}
    def tok_re(t):
        return re.escape(t[:-1]) + "s?" if len(t) > 3 and t.endswith("s") and not t.endswith("ss") else re.escape(t) + "s?"
    cands = []
    for slug, toks in toks_of.items():
        total = sum(idf[t] for t in toks)
        if len(toks) < 2 or not total:
            continue
        for size in (5, 4, 3, 2):
            for i in range(len(toks) - size + 1):
                ph = toks[i:i + size]
                if all(w in _LINK_WEAK for w in ph):
                    continue
                cov = sum(idf[t] for t in ph) / total
                if cov >= 0.7:
                    pat = r"(?i)\b(" + r"\s+(?:[a-z]{1,4}\s+)?".join(tok_re(t) for t in ph) + r")\b"
                    cands.append((cov, size, slug, pat))
    cands.sort(key=lambda x: (-x[0], -x[1]))
    lines = content.split("\n")
    used, linked, in_fence, seen_prose, in_refs = set(), 0, False, False, False
    for li, line in enumerate(lines):
        s = line.strip()
        if s.startswith("```"):
            in_fence = not in_fence
            continue
        if re.match(r"#{2,3}\s+(Sources|References|Recommended Resources|Further Reading)\b", s, re.I):
            in_refs = True
        elif s.startswith("## "):
            in_refs = False
        if in_fence or in_refs or not s or s.startswith(("#", "|", ">", "-", "*", "<", "!")):
            continue
        if not seen_prose:
            seen_prose = True
            continue
        if linked >= max_links or "](" in s or "http" in s:
            continue
        for cov, size, slug, pat in cands:
            if slug in used:
                continue
            m = re.search(pat, line)
            # a page about Part D must not be linked from words about Part A
            _named = re.search(r"(?:^|-)(part|plan|schedule|form|section|title)-([a-z]|\d[\w]*)(?:-|$)", slug)
            if m and _named and not re.search(rf"(?i)\b{_named.group(1)}\s+{_named.group(2)}\b", m.group(1)):
                continue
            # "Medicare Part" in "Medicare Part B" is half a name, not a phrase
            if not m or (re.search(r"(?i)\b(?:part|plan|section|form|class|type|schedule|title|chapter)$", m.group(1)) and re.match(r"\s+(?:[A-Z]\b|\d)", line[m.end(1):])):
                continue
            lines[li] = line[:m.start(1)] + f"[{m.group(1)}]({url_prefix}{slug}/)" + line[m.end(1):]
            used.add(slug); linked += 1
            break
    return "\n".join(lines)

# ── MARKDOWN BUILDER ──────────────────────────────────────────────────────────

_FAQ_STRIP_RE = re.compile(
    r'\n#{2,3}[ \t]*(?:FAQs?\b|Frequently Asked|Common Questions|Questions People|Q\s*&\s*A)[^\n]*\n'
    r'[\s\S]*?'
    r'(?=\n#{1,2}[ \t]|\n---\n|\n\*Photo:|\Z)', re.IGNORECASE)

_QUESTION_RUN_RE = re.compile(r'(?:\n###[ \t]+[^\n]+\?[ \t]*\n(?:(?!\n#{1,6}[ \t]|\n---[ \t]*\n|\n\*Photo:)[\s\S])*){3,}')

def _strip_faq_body(content):
    """Remove the inline FAQ section (## FAQ + ### Q&A) from the body. Stops at the next
    top-level heading, an hr, the photo credit, or end — so closing prose/credits survive."""
    content = _FAQ_STRIP_RE.sub('\n', content, count=1)
    # The writer sometimes leaves the FAQ heading out. Drop the questions only where an FAQ sits: next to Sources or at the end.
    m = _QUESTION_RUN_RE.search(content)
    if m and m.group(0).count("\n### ") <= 6:
        before = re.findall(r"(?m)^## (.+)$", content[:m.start()])
        if (before and before[-1].startswith("Sources")) or re.match(r"\s*(?:\Z|---|\*Photo:|## Sources)", content[m.end():]):
            content = content[:m.start()] + "\n" + content[m.end():]
    return content

def _whole_sentences(t, limit=600):
    """Shorten to the last full sentence inside the limit, never mid-sentence."""
    if len(t) <= limit:
        return t
    ends = [m.end() for m in re.finditer(r"[.!?][\"')\]]*(?=\s)", t)]
    fit = [e for e in ends if e <= limit]
    return t[:fit[-1]] if fit else (t[:ends[0]] if ends else t)


def _extract_faqs(body):
    """Extract FAQ Q&A pairs (### Question? + answer) from article body for FAQPage schema."""
    import re as _re
    def _sm(t):
        t = _re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)
        t = _re.sub(r"[*_`#>]", "", t)
        return _re.sub(r"\s+", " ", t).strip()
    lines = body.split("\n"); faqs = []; i = 0
    while i < len(lines):
        m = _re.match(r"^###\s+(.+\?)\s*$", lines[i].strip())
        if m:
            q = _sm(m.group(1)); ans = []; i += 1
            while i < len(lines):
                ln = lines[i].strip()
                if _re.match(r"^#{1,6}\s", ln) or ln.startswith("---") or ln.startswith("*Photo:") or ln.startswith("!["):
                    break
                if ln: ans.append(ln)
                i += 1
            a = _whole_sentences(_sm(" ".join(ans)))
            if q and len(a) > 20:
                faqs.append((q.replace('"', "'"), a.replace("\\", "").replace('"', "'")))
        else:
            i += 1
    return faqs[:6]


# -- Title cap fixes -----------------------------------------------------------
_TITLE_CAP_FIXES = [
    (r'\bRving\b','RVing'),(r'\bRvs\b','RVs'),(r'\bRv\b','RV'),
    (r'\bHvac\b','HVAC'),(r'\bHoa\b','HOA'),(r'\bPvc\b','PVC'),(r'\bPex\b','PEX'),
    (r'\bDiy\b','DIY'),(r'\bApr\b','APR'),(r'\bFha\b','FHA'),(r'\bPiti\b','PITI'),
    (r'\bLtv\b','LTV'),(r'\bDti\b','DTI'),(r'\bLlc\b','LLC'),(r'\bIrs\b','IRS'),
    (r'\bEin\b','EIN'),(r'\bSba\b','SBA'),(r'\bRoi\b','ROI'),
    (r'\bSeo\b','SEO'),(r'\bApi\b','API'),(r'\bGps\b','GPS'),(r'\bAi\b','AI'),
    (r'\bRpg\b','RPG'),(r'\bFps\b','FPS'),(r'\bNpcs\b','NPCs'),(r'\bNpc\b','NPC'),
    (r'\bGdc\b','GDC'),(r'\bPax\b','PAX'),(r'\bSdk\b','SDK'),
    (r'\bUi\b','UI'),(r'\bUx\b','UX'),
    (r'\bPtsd\b','PTSD'),(r'\bOcd\b','OCD'),(r'\bCbt\b','CBT'),
    (r'\bDbt\b','DBT'),(r'\bEmdr\b','EMDR'),(r'\bAdhd\b','ADHD'),
    (r'\bAed\b','AED'),(r'\bCpr\b','CPR'),
    (r'\bUsda\b','USDA'),(r'\bFda\b','FDA'),(r'\bCdc\b','CDC'),
    (r'\bAspca\b','ASPCA'),(r'\bCms\b','CMS'),(r'\bSsa\b','SSA'),
    (r'\bDwi\b','DWI'),(r'\bDui\b','DUI'),
    (r'\bKwh\b','kWh'),(r'\bKw\b','kW'),
    (r'\bFaq\b','FAQ'),(r'\bTv\b','TV'),(r'\bHr\b','HR'),(r'\bPto\b','PTO'),
]
_TITLE_CAP_RX = [(re.compile(p), r) for p, r in _TITLE_CAP_FIXES]

def _fix_title_caps(title):
    for rx, r in _TITLE_CAP_RX:
        title = rx.sub(r, title)
    return title

def build_markdown(
    keyword: str,
    article: dict,
    image: dict | None,
    categories: list,
    tags: list,
    persona: dict,
    ymyl: bool,
    disclaimer: str,
    title_override: str = None,
) -> str:
    slug = keyword_to_slug(keyword)
    _title = _fix_title_caps(title_override) if title_override else _fix_title_caps(keyword.title())
    _title = _title.replace('"', "'")
    date = datetime.now(timezone.utc).isoformat()
    image_url = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', image["url"]) if image else ""
    image_alt = (image or {}).get("alt", "").replace('"', "'")

    content = article["content"]

    # Append YMYL disclaimer
    if ymyl and disclaimer:
        content += f"\n\n---\n\n{disclaimer}"

    frontmatter = f"""---
title: "{_title}"
date: {date}
draft: false
description: "{article['description']}"
image: "{image_url}"
image_alt: "{image_alt}"
categories: {json.dumps(categories)}
tags: {json.dumps(tags)}
author: "{persona['name']}"
author_slug: "{persona.get('slug', '')}"
author_title: "{persona.get('title', '')}"
author_bio: "{persona['bio']}"
slug: "{slug}"
affiliate_disclosure: {"true" if AMAZON_TRACKING_ID else "false"}
---

"""
    # Inject FAQs (extracted from the article body) into frontmatter for FAQPage schema.
    # Fail-safe: never let FAQ handling break publishing.
    try:
        _faqs = _extract_faqs(content)
        if _faqs:
            _fy = "faqs:\n"
            for _q, _a in _faqs:
                _fy += f'  - q: "{_q}"\n    a: "{_a}"\n'
            frontmatter = frontmatter.replace("\n---\n\n", "\n" + _fy + "---\n\n", 1)
            # Remove the inline FAQ from the body — the styled template FAQ section
            # renders from the `faqs:` frontmatter, so keeping the body copy duplicates it.
            content = _strip_faq_body(content)
    except Exception:
        pass
    result = frontmatter + content
    # Defensive: verify the generated markdown has proper YAML frontmatter.
    # Strategy: extract the YAML section (up to the FIRST \n---\n in file), then
    # check that it doesn't contain body content merged in (Bug A pattern).
    # A naive split on \n---\n is insufficient because article bodies often contain
    # --- horizontal rules, which would satisfy the check even for broken articles.
    _ym = re.match(r'^---\n(.*?)\n---(?:\r?\n|$)', result, re.DOTALL)
    if not _ym:
        raise ValueError(f"build_markdown: missing frontmatter closing '---' delimiter. "
                         f"First 200 chars: {result[:200]!r}")
    _yaml_section = _ym.group(1)
    _bug_a = re.search(r'\n\w+: (?:true|false), ', '\n' + _yaml_section)
    if _bug_a:
        raise ValueError(f"build_markdown: Bug A detected — boolean YAML field followed by body content "
                         f"(missing closing ---). Match: {_bug_a.group()!r}")
    return result

# ── GITHUB COMMIT ─────────────────────────────────────────────────────────────

def commit_to_github(repo: str, filename: str, content: str, message: str) -> bool:
    url = f"https://api.github.com/repos/{GITHUB_ORG}/{repo}/contents/content/posts/{filename}"
    sha = None
    r = requests.get(url, headers=GH_HEADERS)
    if r.status_code == 200:
        sha = r.json()["sha"]
    payload = {
        "message": message,
        "content": base64.b64encode(content.encode()).decode(),
    }
    if sha:
        payload["sha"] = sha
    r = requests.put(url, headers=GH_HEADERS, json=payload, timeout=30)
    return r.status_code in [200, 201]


def save_image(repo: str, url: str, data: bytes) -> bool:
    """Commit a newly drawn article graphic into the site's static folder."""
    api = f"https://api.github.com/repos/{GITHUB_ORG}/{repo}/contents/static{url}"
    r = requests.put(api, headers=GH_HEADERS, timeout=30, json={
        "message": f"Add article image {url.rsplit('/', 1)[-1]}", "content": base64.b64encode(data).decode()})
    return r.status_code in (200, 201)


# ── SITEMAP SUBMISSION ────────────────────────────────────────────────────────

def submit_sitemap(domain: str):
    token = os.environ.get("GOOGLE_ACCESS_TOKEN")
    if not token:
        return
    sitemap_url = f"https://{domain}/sitemap.xml"
    url = f"https://www.googleapis.com/webmasters/v3/sites/https%3A%2F%2F{domain}%2F/sitemaps/{requests.utils.quote(sitemap_url, safe='')}"
    r = requests.put(url, headers={"Authorization": f"Bearer {token}"}, timeout=15)
    print(f"  Sitemap: {'submitted' if r.status_code in [200,204] else 'skipped (' + str(r.status_code) + ')'}")


# ── GSC INDEXING API SUBMISSION ───────────────────────────────────────────────
# Submits newly created article URLs to Google's Indexing API so they begin
# indexing shortly after publication, instead of waiting for the daily backfill.
# NOTE: the Indexing API quota is 200 requests/day PER Google Cloud project, and
# all sites share one project — so this is rate-limit aware: it stops cleanly on
# 429/403 (quota) and lets the daily backfill task pick up anything it skips.

def _indexing_access_token():
    refresh = os.environ.get("GSC_INDEXING_TOKEN", "")
    cid     = os.environ.get("GOOGLE_CLIENT_ID", "")
    csec    = os.environ.get("GOOGLE_CLIENT_SECRET", "")
    if not (refresh and cid and csec):
        return None
    try:
        r = requests.post("https://oauth2.googleapis.com/token", data={
            "client_id":     cid,
            "client_secret": csec,
            "refresh_token": refresh,
            "grant_type":    "refresh_token",
        }, timeout=15)
        if r.status_code == 200:
            return r.json().get("access_token")
        print(f"  Indexing: token exchange failed ({r.status_code})")
    except Exception as e:
        print(f"  Indexing: token error {e}")
    return None


def submit_to_indexing(urls: list):
    """Submit new article URLs to the Google Indexing API (shared 200/day quota)."""
    urls = [u for u in urls if u]
    if not urls:
        return
    token = _indexing_access_token()
    if not token:
        print("  Indexing: skipped (no GSC_INDEXING_TOKEN)")
        return
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    ok = 0
    for u in urls:
        try:
            r = requests.post(
                "https://indexing.googleapis.com/v3/urlNotifications:publish",
                headers=headers, json={"url": u, "type": "URL_UPDATED"}, timeout=15,
            )
            if r.status_code == 200:
                ok += 1
            elif r.status_code in (429, 403) and ("quota" in r.text.lower() or "rateLimit" in r.text):
                print(f"  Indexing: daily quota reached after {ok} URLs (daily task will catch the rest)")
                break
            else:
                print(f"  Indexing: {r.status_code} for {u}")
        except Exception as e:
            print(f"  Indexing: error {e}")
    print(f"  Indexing: submitted {ok}/{len(urls)} new URLs to Google")

# ── KEYWORD LOADER ────────────────────────────────────────────────────────────

def load_keywords(repo: str) -> list:
    """Load keywords.csv from GitHub repo, sorted high > medium > low priority."""
    r = requests.get(
        f"https://api.github.com/repos/{GITHUB_ORG}/{repo}/contents/keywords.csv",
        headers=GH_HEADERS
    )
    if r.status_code != 200:
        return []
    content = base64.b64decode(r.json()["content"]).decode()
    reader = csv.DictReader(io.StringIO(content))
    rows = list(reader)
    # Shuffle first, then STABLE-sort by priority: high-priority still publishes first,
    # but topics are randomized within each tier so a batch doesn't pull a run of
    # consecutive same-category keywords (which clustered same-topic articles by date).
    random.shuffle(rows)
    order = {"demand": -1, "high": 0, "medium": 1, "low": 2}
    rows.sort(key=lambda x: order.get(x.get("priority", "low").lower(), 2))
    return rows

# ── MAIN PUBLISHER ────────────────────────────────────────────────────────────


_ROLE_RX = r"(?:Vet Tech|Vet|Veterinarian|Doctor|Physician|Nurse|Therapist|Psychologist|Lawyer|Attorney|CPA|Accountant|Adjuster|Underwriter|Electrician|Plumber|Contractor|Trainer|Dietitian|Nutritionist|Mechanic|Expert)"

def _sanitize_claims(s: str) -> str:
    """Strip implied professional authorship/review/approval from titles and meta descriptions."""
    if not s:
        return s
    s = re.sub(rf"\b(?:A|An|The)\s+{_ROLE_RX}(?:'s|s')\s+", "A ", s, flags=re.I)
    s = re.sub(rf"\b(?:A|An|The)\s+{_ROLE_RX}\s+(Guide|Handbook|Checklist|Playbook|Breakdown)\b", r"A \1", s, flags=re.I)
    s = re.sub(rf"\b{_ROLE_RX}[- ](?:Approved|Recommended|Reviewed|Backed|Tested|Vetted)\b\s*", "", s, flags=re.I)
    s = re.sub(rf"\s*\b(?:approved|recommended|reviewed|vetted) by (?:a |an |our )?{_ROLE_RX}s?\b", "", s, flags=re.I)
    return re.sub(r"\s{2,}", " ", s).strip(" ,:")


_PERSONA_RX = re.compile(
    r"(?im)\b(?:after|in|over|with|during) (?:my |nearly |almost |more than |over )?(?:\d+|a decade|two decades|ten|fifteen|twenty)\+? years "
    r"(?:of|as|in|working|practicing|treating|handling|helping|coaching|training|doing|running|keeping|raising|installing|inspecting|reviewing|underwriting|adjusting)"
    r"|\bin (?:my|our) (?:clinic|practice|exam room|shop)\b|\bmy (?:patients|clients|practice|clinic|caseload|customers)\b"
    r"|\bas an? (?:former |licensed |certified |practicing )?(?:vet|veterinarian|vet tech|physician|doctor|nurse|therapist|psychologist|counselor|dietitian|trainer|CPA|accountant|electrician|plumber|contractor|inspector|adjuster|underwriter|loan officer|attorney|lawyer|installer|mechanic)\b(?=[^.\n]{0,60}\b(?:I|I've|I'd|I'm|my|me)\b)"
    r"|\b(?:I'm an?|I am an?|I was an?|I worked as an?|I spent \d+ years as an?) (?:former |licensed |certified |practicing )?"
    r"(?:vet|veterinarian|vet tech|physician|doctor|nurse|therapist|psychologist|counselor|dietitian|trainer|CPA|accountant|electrician|plumber|contractor|inspector|adjuster|underwriter|loan officer|attorney|lawyer|installer|mechanic)\b"
    r"|\bI(?:'ve| have)? (?:seen|treated|worked with|handled|helped|coached|trained|inspected|installed|underwritten|adjusted|counseled) (?:hundreds|thousands|dozens|countless|so many)\b"
    r"|\bin my (?:experience|career|practice)\b|\bearly in my career\b|^\s*\**Scenario\b")


# fresh-audit gates (2026-12-20)
_VOICE_RX = re.compile(
    r"\b(?:I'll be (?:honest|straight|blunt|frank|direct)|I will be honest|[Ll]et me (?:tell|be honest|be clear|explain|walk|give you)|[Ww]hat surprised me|I want you to|[Hh]ere's what I|I've (?:seen|watched|talked|spoken|worked|helped|heard)|I (?:always|usually|often) (?:tell|recommend|advise)|[Ii]n my (?:experience|years|work)|than I expected)\b"
    r"|\b(?:[Aa]|[Oo]ne|[Aa]nother) (?:\d+-year-old |[A-Z][a-z]+ )?(?:reader|client|homeowner|driver|patient|owner|family|couple|retiree|woman|man|veteran|policyholder|claimant|keeper|borrower|buyer|founder|developer)\b[^.\n]{0,60}\b(?:in|from|near) [A-Z][a-z]+(?![^.\n]*(?:hypothetical|for example|suppose|imagine))"
    r"|\b[Rr]eal (?:scenario|example|case story)\b|\breader named\b")

def _voice_hit(content: str) -> bool:
    for m in _VOICE_RX.finditer(content):
        s0 = max(content.rfind(".", 0, m.start()), content.rfind("\n", 0, m.start())) + 1
        if not re.search(r"(?i)hypothetical|for example|for instance|suppose|imagine|say you", content[s0:m.end() + 120]):
            return True
    return False


_US_STATES = ("Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|Georgia|Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|New York|North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|West Virginia|Wisconsin|Wyoming")


def _ground_meta(title: str, description: str, content: str):
    """Title and description may only use states and figures that appear in the body."""
    body = content.lower()
    for st in re.findall(_US_STATES, title or ""):
        if st.lower() not in body:
            title = re.sub(rf"\s*(?:in|for) {st}\b", "", title).strip(" :,-")
    bad = [n for n in re.findall(r"\d[\d,.]*%?", description or "") if n.rstrip(".,") not in content]
    if bad:
        parts = [s for s in re.split(r"(?<=[.!?])\s+", description) if not any(b in s for b in bad)]
        if parts:
            description = " ".join(parts)
    return title, description


def _dedupe_sentences(content: str) -> str:
    def fix(par):
        ss = re.split(r"(?<=[.!?])\s+", par)
        out = []
        for s in ss:
            k = re.sub(r"\W+", " ", s).strip().lower()
            if out and len(k) > 25:
                pk = re.sub(r"\W+", " ", out[-1]).strip().lower()
                if len(pk) > 25 and (k in pk or pk in k):
                    if len(k) > len(pk):
                        out[-1] = s
                    continue
            out.append(s)
        return " ".join(out)
    return "\n".join(fix(l) if l and not l.lstrip().startswith(("#", "|", "-", "*", "<", "{{")) else l for l in content.split("\n"))


# -- What each site covers, for research and news ------------------------------

SCOPES = {
    "keto-living-guide":       "ketogenic and low-carb eating: food choices, nutrition science, recipes, health effects, weight loss",
    "solar-home-planner":      "home solar power: panels, costs, incentives, installation, DIY, home batteries, EV charging",
    "pet-doctor-guide":        "pet health and veterinary care: symptoms, treatments, nutrition, preventive care, product recalls",
    "rv-life-guide":           "RV and motorhome living: travel, maintenance, campgrounds, gear, full-time RV life",
    "mortgage-advisor-guide":  "mortgages and home financing: rates, loan types, refinancing, first-time buyer programs",
    "home-insurance-guide":    "homeowners insurance: coverage, claims, premiums, disasters, rate and market trends",
    "small-biz-finance-guide": "small business finance: funding, taxes, accounting, cash flow, LLC and tax-law changes",
    "seniorstrength":          "strength and fitness for adults over 60: exercise, mobility, balance, injury prevention, healthy aging",
    "chicken-keeper-guide":    "backyard chicken keeping: coops, breeds, egg production, flock health, avian flu",
    "fixitrightway":           "home repair and DIY: tools, materials, projects, costs, when to hire a pro",
    "injury-victim-guide":     "personal injury and accident claims: the legal process, settlements, insurance, victim rights",
    "medicare-starter":        "Medicare: enrollment, plan types, Parts A, B, C and D, costs, annual enrollment, policy changes",
    "therapy-finder-guide":    "mental health and therapy: types of therapy, finding a therapist, insurance and costs, wellbeing",
    "gamedevproducer":         "video game production for producers and small studios: schedules, scope, budgets, funding, publishing, platforms, releases, industry news",
}

# free Bing News searches, two per site
NEWS_SEARCHES = {
    "keto-living-guide":       ["ketogenic diet study", "low-carb diet research"],
    "solar-home-planner":      ["home solar net metering utility", "residential solar batteries rebate"],
    "pet-doctor-guide":        ["pet food recall veterinary", "dog cat health FDA"],
    "rv-life-guide":           ["national park campground reservations", "motorhome travel trailer recall"],
    "mortgage-advisor-guide":  ["FHA FHFA mortgage rule", "mortgage rates first-time home buyer program"],
    "home-insurance-guide":    ["homeowners insurance rate state regulator", "home insurance law coverage change"],
    "small-biz-finance-guide": ["small business tax IRS", "SBA loan small business rule"],
    "seniorstrength":          ["older adults strength exercise study", "fall prevention older adults research"],
    "chicken-keeper-guide":    ["backyard chickens avian flu", "backyard flock poultry extension"],
    "fixitrightway":           ["home product recall CPSC", "home repair costs building code"],
    "injury-victim-guide":     ["personal injury law new state", "accident insurance claim law change"],
    "medicare-starter":        ["Medicare", "Medicare Advantage Part D CMS"],
    "therapy-finder-guide":    ["mental health therapy coverage law", "teletherapy insurance mental health parity"],
    "gamedevproducer":         ["indie game developers Steam", "game developers studio layoffs funding engine"],
}

# extra steer for a site whose articles always take one reader's side
ANGLES = {
    "gamedevproducer": "The reader is a game producer or the person doing that job on a small team. Frame every question as theirs: what it does to the schedule, budget, scope, team or release, and what they should decide or do.",
}

NEWS_ANGLE = "The questions are: what changed and when, who it affects and who it doesn't, and what to do about it now."


def _intent_dup(candidate: str, existing) -> str:
    """Existing slug that already covers the candidate's reader question or news story, else ''."""
    existing = sorted(set(existing))
    if not existing or not candidate:
        return ''
    try:
        d = llm.obj(llm.ask(
            "Existing articles on a website (URL slugs, one per line):\n" + "\n".join(existing) +
            f"\n\nProposed new article: \"{candidate}\"\n\n"
            "Would the proposed article mainly answer the same reader question, or cover the same news story or law change, "
            "as one existing article, so readers and search engines would see the two pages as duplicates?\n"
            "- Reworded titles, a different year, or a 'what it means now' follow-up on the same story ARE duplicates.\n"
            "- A narrower page is NOT a duplicate when it has its own distinct question (a specific injury, state, product, "
            "or situation versus a general guide).\n"
            'Reply with only JSON: {"duplicate": true or false, "slug": "matching existing slug or empty"}', label="duplicate check", max_tokens=2000))
        s = str(d.get("slug", "")).strip().strip("/")
        return s if d.get("duplicate") and s in existing else ''
    except Exception as e:
        print(f"    [dedup] intent check skipped ({e})")
        return ''


def _pick_tags(title: str, description: str) -> list:
    """2-4 reader-facing tags from the site's fixed vocabulary (data/tag_vocab.json)."""
    try:
        vocab = json.loads((SITE_ROOT / "data" / "tag_vocab.json").read_text(encoding="utf-8"))["tags"]
        got = llm.obj(llm.ask(
            f"Tag vocabulary: {json.dumps(vocab)}\n\nArticle: {title}\n{description[:300]}\n\n"
            "Pick the 2 to 4 vocabulary tags that best describe what this article is about, most relevant first. "
            'Use only vocabulary tags. Reply with only JSON: {"tags": ["..."]}', label="tags", max_tokens=2000))
        return [x for x in got.get("tags", []) if x in vocab][:4]
    except Exception as e:
        print(f"    [tags] {e}")
        return []


_FOREIGN = re.compile(r"\.(?:co\.uk|uk|com\.au|au|co\.nz|nz|ca|ie|in|co\.in|co\.za|za|com\.sg|sg|ph)(?:/|$)|/(?:au|uk|en-gb|en-au|en-ca|ca|nz|in|ie|sg|za|asia|europe)/", re.I)
_TITLE_STOP = {"the", "and", "for", "what", "now", "new", "you", "your", "how", "why", "with", "that", "this", "are", "just", "into", "from", "2025", "2026", "2027"}


def _title_words(s):
    return {w for w in re.sub(r"[^a-z0-9 ]", " ", str(s).lower()).split() if len(w) > 2 and w not in _TITLE_STOP}


def _news_story(repo: str, published):
    """This week's best story for the site from Bing News RSS: {title, url, published, text}, or None."""
    import html as _html
    import urllib.parse as _up
    scope, recent, items, feed = SCOPES[repo], [s.replace("-", " ") for s in published], [], ""
    for q in NEWS_SEARCHES[repo]:
        try:
            feed += requests.get("https://www.bing.com/news/search", params={"q": q, "format": "rss", "qft": 'interval="8"', "mkt": "en-US", "cc": "US"},
                                 headers={"User-Agent": enrich.UA}, timeout=20).text
        except requests.RequestException as e:
            print(f"    [news] feed error: {e}")
    field = lambda tag, it: _html.unescape((re.search(rf"<{tag}>(.*?)</{tag}>", it, re.S) or [None, ""])[1]).strip()
    for it in re.findall(r"<item>(.*?)</item>", feed, re.S):
        link = field("link", it)
        u = _up.parse_qs(_up.urlparse(link).query).get("url", [link])[0]
        t = field("title", it)
        if any(u == x["url"] for x in items) or not t or not u.startswith("http") or "msn.com" in u or _FOREIGN.search(u) or any(x in u for x in research._NEVER):
            continue
        w = _title_words(t)
        if any(w and len(w & o) / len(w | o) >= 0.45 for o in map(_title_words, recent) if o):
            continue
        items.append({"title": t, "url": u, "published": field("pubDate", it)[:16], "desc": re.sub(r"<[^>]+>", "", field("description", it))[:200]})
    if not items:
        print("    [news] nothing new this week")
        return None
    listing = "\n".join(f"[{i}] {x['title']} | {research.host(x['url'])} ({x['published']}): {x['desc']}" for i, x in enumerate(items[:24]))
    got = llm.obj(llm.ask(
        f"A U.S. website covers {scope}.\nAlready covered: {'; '.join(recent[-150:]) or 'none'}.\n\n{listing}\n\n"
        "Pick up to 3 of these news items, best first, that would make an article this site's readers can act on: a rule, price, program, product, recall or finding that changes something for them, "
        "and that isn't already covered. Only stories published by established news organizations, recognized trade publications, government agencies or universities. "
        "It has to be something that happened in the last few weeks: an advice column, how-to, product roundup, ranking or literature review isn't news. Skip celebrity items, crime reports, opinion pieces, stock commentary, stories that matter in only one town or to one local company's customers, company promotions, and anything outside the U.S. An empty list is a good answer. "
        'Reply with only JSON: {"items": [<numbers>]}', label="news pick", max_tokens=3000))
    for i in [n for n in got.get("items", []) if isinstance(n, int) and 0 <= n < len(items)][:3]:
        x = items[i]
        body = source_check.page(x["url"])[1]
        if len(body) < 1500:
            print(f"    [news] can't be read: {x['url'][:90]}")
            continue
        dup = _intent_dup(x["title"], published)
        if dup:
            print(f"    [news] same story as /{dup}/")
            continue
        return {**x, "text": body}
    print(f"    [news] nothing worth an article among {len(items)} stories")
    return None


def _related_pages(topic: str, live, prefix: str):
    """The site's tools and the live pages closest to this topic: [(title, address, note)]."""
    out = []
    try:
        tools = json.loads((SITE_ROOT / "data" / "tools.json").read_text(encoding="utf-8"))
        out = [(t["label"], t["url"], "free tool. " + t.get("desc", "")) for t in tools if t.get("url") and t.get("label")][:12]
    except Exception:
        pass
    want, scored = _title_words(topic), []
    for p in (SITE_ROOT / "content" / "posts").glob("*.md"):
        head = p.read_text(encoding="utf-8", errors="replace")[:3000]
        slug = (re.search(r'(?m)^slug:\s*["\']?([^"\'\n]+?)["\']?\s*$', head) or [None, p.stem])[1]
        title = (re.search(r'(?m)^title:\s*["\']?(.+?)["\']?\s*$', head) or [None, ""])[1]
        hits = len(want & (_title_words(title) | _title_words(slug.replace("-", " "))))
        if slug in live and title and hits:
            scored.append((hits, title, f"{prefix}{slug}/"))
    return out + [(t, u, "") for _, t, u in sorted(scored, reverse=True)[:12]]


def _depersona(content: str) -> str:
    """Gate: if first-person professional experience is left after the edit, rewrite only those sentences. Fails open."""
    if not _PERSONA_RX.search(content) and not _voice_hit(content):
        return content
    try:
        got = llm.obj(llm.ask(
            f"This article is published {BYLINE_NOTE}. Return ONLY JSON: "
            '{"edits": [{"find": "<one complete sentence copied exactly>", "replace": "<rewritten complete sentence, or empty to delete>"}]}. '
            "Edit only sentences that use first-person voice, that describe an example person in a named place as if it really happened, or where the writer claims personal "
            "professional experience, credentials, clients, patients, cases or a personal story. Rewrite them as general guidance with the same practical meaning, or as a clearly "
            "hypothetical example starting 'For example,'. Keep facts, numbers and markdown unchanged. No em dashes. An empty list is fine.\n\nARTICLE:\n" + content,
            label="first-person check", model=llm.WRITER, max_tokens=6000))
        done = 0
        for e in got.get("edits", [])[:20]:
            f, r = e.get("find", ""), e.get("replace", "")
            if f and isinstance(r, str) and content.count(f) == 1:
                content = content.replace(f, source_check.keep_marker(f, r))
                done += 1
        print(f"    First-person check: {done} edits")
    except Exception as ex:
        print(f"    First-person check skipped: {ex}")
    return content


def _summary(line):
    print("    " + line)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(line + "\n\n")


# -- Topics that couldn't be sourced: left alone for a while instead of being retried every run --

SKIP_DAYS = 120
_skip_file = SITE_ROOT / "pipeline" / "skipped_topics.json"


def _skipped():
    old = json.loads(_skip_file.read_text(encoding="utf-8")) if _skip_file.exists() else {}
    return {k: v for k, v in old.items() if (datetime.now(timezone.utc) - datetime.fromisoformat(v["date"] + "T00:00:00+00:00")).days < SKIP_DAYS}


def _save_skipped(repo, skipped):
    url = f"https://api.github.com/repos/{GITHUB_ORG}/{repo}/contents/pipeline/skipped_topics.json"
    r = requests.get(url, headers=GH_HEADERS, timeout=30)
    body = {"message": "[CF-Pages-Skip] Topics without good sources", "content": base64.b64encode((json.dumps(skipped, indent=1, ensure_ascii=False) + "\n").encode()).decode()}
    if r.status_code == 200:
        body["sha"] = r.json()["sha"]
    r = requests.put(url, headers=GH_HEADERS, json=body, timeout=30)
    if r.status_code not in (200, 201):
        print(f"    Skipped topics not saved ({r.status_code})")


def _hold(repo, keyword, article, category, persona, ymyl, disclaimer, problems):
    """Save an article that failed a check as an unpublished draft, with the reasons, and say so in the run summary."""
    md = build_markdown(keyword, {**article, "content": _render_takeaways(article["content"])}, None, categories=[category], tags=[], persona=persona, ymyl=ymyl,
                        disclaimer=disclaimer, title_override=(article.get("title") or keyword))
    md = md.replace("\ndraft: false\n", "\ndraft: true\nheld: " + json.dumps("; ".join(problems)[:600], ensure_ascii=False) + "\n", 1)
    ok = commit_to_github(repo, keyword_to_slug(keyword) + ".md", normalize_amazon_tags(md), f"[CF-Pages-Skip] Hold: {keyword}")
    _summary(f"HELD, not published (draft {'saved' if ok else 'NOT saved'}): {keyword}: " + "; ".join(problems))


def _write_article(topic, repo, live, prefix, news=None):
    """A finished, checked article for one topic. Raises research.NotEnough when it can't be sourced."""
    site, now = SITE_PERSONAS.get(repo, {}), datetime.now(timezone.utc)
    ymyl, scope = site.get("ymyl", False), SCOPES[repo]
    angle = "\n".join(x for x in (ANGLES.get(repo, ""), NEWS_ANGLE if news else "") if x)
    ctx = {"scope": scope, "tone": site.get("tone", ""), "angle": angle, "today": now.strftime("%B %d, %Y"), "year_rule": _latest_year_rule(now),
           "strict": ymyl or SITE_CFG.get("official_sources", False), "site_facts": SITE_FACTS, "banned": _BANNED_WORDS, "real_author": REAL_AUTHOR,
           "pages": _related_pages(topic, live, prefix)}
    a = writer.write(topic, ctx, news)
    content = _depersona(_dedupe_sentences(_scrub_slop(_normalize_faq(a["content"]))))
    content, unbacked = source_check.check(content, topic, [topic], SITE_FACTS)
    a["problems"] += unbacked
    head = writer.headline(topic, scope, content, bool(news))
    title, desc = _sanitize_claims(_scrub_slop(head["title"])), _clip_desc(_sanitize_claims(_scrub_slop(head["description"])))
    title, desc = _ground_meta(title, desc, content)
    if not 15 < len(title) < 90 or set(source_check.figures(title)) - set(source_check.figures(content)):
        title = topic.title() if not news else news["title"]
    if len(re.findall(r"(?m)^#{2,3} ", content)) < 3 or len(content) < 2500:
        a["problems"].append("The draft isn't a full article")
    return {**a, "content": content, "title": _fix_title_caps(title), "description": desc, "image_query": head["image_query"] or topic, "image_alt": head["image_alt"]}


def _publish_article(site, repo, keyword, category, article, persona, ymyl, disclaimer, live, prefix, used_images):
    """Add links, blocks and a picture to a checked article and commit it. Returns its address, or None."""
    slug, title = keyword_to_slug(keyword), article["title"]
    here = len(re.findall(rf"\]\({re.escape(prefix)}[a-z0-9-]+/\)", article["content"]))
    content = _inject_internal_links(_render_takeaways(article["content"]), live, prefix, max_links=max(0, 3 - here))
    blocks = None
    try:
        content, blocks = enrich.add_blocks(content, title, repo, model=(enrich.BLOCK_MODEL if ymyl else enrich.FAST_MODEL))
    except Exception as e:
        print(f"    Blocks skipped ({e})")
    image = own_image.choose(article["image_query"], title, used_images, slug=slug)
    image["alt"] = image["alt"] or article["image_alt"]
    if image["bytes"]:
        image["alt"] = "Abstract landscape illustration"
        if not save_image(repo, image["url"], image["bytes"]):
            image = None
    print(f"    Image: {image['url'] if image else 'none'}")
    md = normalize_amazon_tags(build_markdown(keyword, {**article, "content": content}, image, categories=[category], tags=_pick_tags(title, article["description"]),
                                              persona=persona, ymyl=ymyl, disclaimer=disclaimer, title_override=title))
    done = False
    if blocks:
        try:
            done = enrich.commit_files(GITHUB_ORG, repo, {f"content/posts/{slug}.md": md, f"data/blocks/{slug}.json": json.dumps(blocks, indent=1, ensure_ascii=False) + "\n"}, f"Add: {title}", GITHUB_TOKEN)
        except Exception as e:
            print(f"    Blocks commit failed ({e})")
    done = done or commit_to_github(repo, slug + ".md", md, f"Add: {title}")
    print(f"    Commit: {'ok' if done else 'FAILED'}")
    return f"https://{site['domain']}{prefix}{slug}/" if done else None


def publish_site(site_name: str, count: int, dry_run: bool = False):
    if site_name not in SITES:
        print(f"Site '{site_name}' not in SITES_CONFIG")
        return
    site = SITES[site_name]
    repo = site["repo"]
    print(f"\nPublishing {count} articles to {site_name} ({site['domain']})")

    published, skipped = get_published_slugs(repo), _skipped()
    ymyl = SITE_PERSONAS.get(repo, {}).get("ymyl", False)
    disclaimer = SITE_CFG.get("disclaimer", SITE_PERSONAS.get(repo, {}).get("disclaimer", ""))
    prefix = "/posts/" if "gamedev" in repo else "/"
    authors = json.loads((SITE_ROOT / "pipeline" / "authors.json").read_text(encoding="utf-8"))

    # Not published, not recently found unsourceable, and not a near copy of a published address
    known = [_slug_tokens(s) for s in published]
    def fresh(slug):
        t = _slug_tokens(slug)
        return slug and slug not in published and slug not in skipped and not any(p and t and len(t & p) / len(t | p) >= 0.8 for p in known)
    queue = [kw for kw in load_keywords(repo) if fresh(keyword_to_slug(kw.get("keyword", "")))]
    if not queue:
        print("  No topics left to write")
        return
    if dry_run:
        print(f"  Dry run: {len(published)} published, {len(queue)} keywords left, {len(skipped)} topics set aside, {len(authors)} author(s), "
              f"{len(_related_pages(queue[0]['keyword'], _live_slugs(published), prefix))} pages to link for the next topic, {len(own_image._load())} library photos, "
              f"{len(own_image.used_images())} in use, site.json {'found' if SITE_CFG else 'not needed'}, scope {'ok' if repo in SCOPES else 'MISSING'}")
        print(f"  Next up: {', '.join(k.get('keyword', '') for k in queue[:3])}")
        return

    live, used_images, new_urls = _live_slugs(published), own_image.used_images(), []
    pool, tries, duplicates, errors = set(published), 0, 0, 0
    news_turn = (len(published) + 1) % NEWS_EVERY == 0
    # Researching a topic costs a few cents and writing it several times that, so a weak topic is dropped early and the next one tried
    while len(new_urls) < count and tries < count + 4 and (queue or news_turn):
        news = None
        if news_turn:
            news_turn = False
            try:
                news = _news_story(repo, published)
            except Exception as e:
                print(f"    [news] failed ({e})")
            if not news:
                continue
            topic, category = news["title"], "trending"
        else:
            row = queue.pop(0)
            topic, category = row["keyword"], row.get("category") or site["niche"]
            twin = _intent_dup(topic, pool) if duplicates < 25 else ""
            if twin:
                duplicates += 1
                print(f"  Skipped '{topic}': same question as existing /{twin}/")
                continue
        tries += 1
        persona = authors[(len(published) + tries - 1) % len(authors)]
        print(f"\n  {'NEWS: ' if news else ''}{topic} (author: {persona['name']})")
        before = llm.spent["usd"]
        try:
            article = _write_article(topic, repo, live, prefix, news)
            keyword = article["title"] if news else topic
            if article["problems"]:
                _hold(repo, keyword, article, category, persona, ymyl, disclaimer, article["problems"])
                pool.add(keyword_to_slug(keyword))
                continue
            url = _publish_article(site, repo, keyword, category, article, persona, ymyl, disclaimer, live, prefix, used_images)
            if url:
                new_urls.append(url)
                pool.add(keyword_to_slug(keyword))
                _summary(f"PUBLISHED: {url}")
        except research.NotEnough as e:
            _summary(f"SKIPPED before writing: {topic}: {e}")
            if not news:
                skipped[keyword_to_slug(topic)] = {"date": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "why": str(e)[:300]}
                _save_skipped(repo, skipped)
        except Exception as e:
            errors += 1
            print(f"    Error: {type(e).__name__}: {e}")
        finally:
            print(f"    Cost of this topic: ${llm.spent['usd'] - before:.3f}")

    submit_sitemap(site["domain"])
    submit_to_indexing(new_urls)
    print(f"\nDone: {site_name}, {len(new_urls)} published, ${llm.spent['usd']:.3f} spent")
    if errors and not new_urls:
        sys.exit("Nothing published because of errors")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--site",  required=True, help="Site name or 'all'")
    parser.add_argument("--count", type=int, default=1, help="Articles per site")
    parser.add_argument("--dry-run", action="store_true", help="Check setup and stop before writing anything")
    args = parser.parse_args()
    for name in (SITES if args.site == "all" else [args.site]):
        publish_site(name, args.count, args.dry_run)


if __name__ == "__main__":
    main()
