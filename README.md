# Shared article publisher

One copy of the publisher for every site in this org. A site's `publish.yml` checks out the site and runs `peacoat-sites/pipeline@live`; see `site-publish.example.yml`.

**What differs per site** stays in the site's repo:
- `pipeline/site.json` (optional): `facts` (current-law or official figures the writer and fact-checker must follow), `plain_markup` (sites that style articles from their own CSS), `news_every` (one news article per N, default 6), `disclaimer` (replaces the niche's standard closing note; empty for none), `real_author` (true when the byline is a real person), `official_sources` (true to take researched figures only from official and long-established sources, as the money, legal and health sites already do)
- `pipeline/authors.json`, `data/tools.json`, `data/tag_vocab.json`, `data/image_library.json`, `keywords.csv`

**How an article is made:**
1. `research.py` plans the questions a reader needs answered, finds the pages of whoever decides or measures the answer, and collects facts. Each fact must be proved by the page's own words. If the main questions stay open, or there are too few original sources, the topic is dropped before any writing: it goes to `pipeline/skipped_topics.json` in the site repo for 120 days and the next topic is tried.
2. `writer.py` writes only from those facts, then an editor pass corrects anything the facts don't show. The title and description come from the finished text.
3. `source_check.py` checks that every price, percentage and credited finding is on a page the article links to, and rewrites what isn't. If something is still wrong, the article is saved as a draft with a `held:` reason and the next topic is tried.

The run summary and log say what was published, dropped or held, and what each topic cost. All model calls go through `llm.py`; long ones use the half-price batch queue.

**Release:** commit to `main`, test, then `git push origin main:live`. Sites run `live`, so nothing on `main` reaches them before that.

**Undo:** `git revert` the commit, then push to `main` and `live`.

**Check a site without publishing:** run its Publish Articles workflow with `dry_run` on.

Keys are GitHub Actions secrets in each site's repo. Never commit one here.
