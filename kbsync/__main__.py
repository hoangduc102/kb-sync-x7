"""Fetch the Help Center and write one Markdown file per article.

Usage: python -m kbsync [OUT_DIR]   (default: articles/; honours MAX_ARTICLES)
"""

import logging
import os
import re
import sys
from pathlib import Path

from kbsync.markdown import write_article
from kbsync.zendesk import fetch_articles

# Only files this command wrote (`<id>-<slug>.md`) are removed before a run.
ARTICLE_FILE_RE = re.compile(r"^\d+(-[a-z0-9-]+)?\.md$")


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stdout)
    out_dir = Path(argv[0] if argv else "articles")
    max_articles = int(os.environ["MAX_ARTICLES"]) if os.environ.get("MAX_ARTICLES") else None

    articles, complete, failed_pages = fetch_articles(max_articles=max_articles)

    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.md"):
        if ARTICLE_FILE_RE.match(stale.name):
            stale.unlink()
    for article in articles:
        write_article(article, out_dir)
    logging.info("wrote %d articles to %s", len(articles), out_dir)
    if not complete:
        logging.error("fetch incomplete: failed pages %s", failed_pages)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
