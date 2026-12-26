# Shared article publisher

One copy of the publisher for every site in this org. A site's `publish.yml` checks out the site and runs `peacoat-sites/pipeline@live`; see `site-publish.example.yml`.

**What differs per site** stays in the site's repo:
- `pipeline/site.json` (optional): `facts` (current-law or official figures the writer and fact-checker must follow), `plain_markup` (sites that style articles from their own CSS), `news_every` (one news article per N, default 6), `disclaimer` (replaces the niche's standard closing note; empty for none), `real_author` (true when the byline is a real person), `official_sources` (true to take researched figures only from official and long-established sources, as the money, legal and health sites already do)
- `pipeline/authors.json`, `data/tools.json`, `data/tag_vocab.json`, `data/image_library.json`, `keywords.csv`

**Source check (`source_check.py`):** every price, percentage and credited finding must appear on a page the article links to. Cost and statistics topics get their figures researched before the draft. Unsupported claims are rewritten once or twice; if any are left, the article is saved as a draft with a `held:` reason, the next topic is tried, and the run summary says why. To release a held article, fix the claims, add an image, remove `held:` and set `draft: false`. A normal article costs about a cent more, a cost topic 4 to 5 cents.

**Release:** commit to `main`, test, then `git push origin main:live`. Sites run `live`, so nothing on `main` reaches them before that.

**Undo:** `git revert` the commit, then push to `main` and `live`.

**Check a site without publishing:** run its Publish Articles workflow with `dry_run` on.

Keys are GitHub Actions secrets in each site's repo. Never commit one here.
