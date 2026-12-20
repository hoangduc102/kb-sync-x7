"""Fetch the Help Center and write one Markdown file per article.

Usage: python -m kbsync [OUT_DIR]   (default: articles/; honours MAX_ARTICLES)
"""

import logging
import os
import sys
from pathlib import Path

from kbsync.markdown import write_articles
from kbsync.zendesk import fetch_articles


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stdout)
    out_dir = Path(argv[0] if argv else "articles")
    max_articles = int(os.environ["MAX_ARTICLES"]) if os.environ.get("MAX_ARTICLES") else None

    articles, complete, failed_pages = fetch_articles(max_articles=max_articles)

    write_articles(articles, out_dir)
    logging.info("wrote %d articles to %s", len(articles), out_dir)
    if not complete:
        logging.error("fetch incomplete: failed pages %s", failed_pages)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
