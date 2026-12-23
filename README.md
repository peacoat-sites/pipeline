# Shared article publisher

One copy of the publisher for every site in this org. A site's `publish.yml` checks out the site and runs `peacoat-sites/pipeline@live`; see `site-publish.example.yml`.

**What differs per site** stays in the site's repo:
- `pipeline/site.json` (optional): `facts` (current-law or official figures the writer and fact-checker must follow), `plain_markup` (sites that style articles from their own CSS), `news_every` (one news article per N, default 6), `disclaimer` (replaces the niche's standard closing note; empty for none), `real_author` (true when the byline is a real person)
- `pipeline/authors.json`, `data/tools.json`, `data/tag_vocab.json`, `data/image_library.json`, `keywords.csv`

**Release:** commit to `main`, test, then `git push origin main:live`. Sites run `live`, so nothing on `main` reaches them before that.

**Undo:** `git revert` the commit, then push to `main` and `live`.

**Check a site without publishing:** run its Publish Articles workflow with `dry_run` on.

Keys are GitHub Actions secrets in each site's repo. Never commit one here.
