"""Convert Zendesk Help Center articles to clean Markdown files."""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable
from urllib.parse import urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup, NavigableString, Tag
from markdownify import markdownify

MAX_SLUG_LEN = 80
ARTICLE_URL_PREFIX = "Article URL: "
ARTICLE_FILE_RE = re.compile(r"^\d+(-[a-z0-9-]+)?\.md$")  # `<id>-<slug>.md`

URL_ATTRS = {"a": "href", "img": "src", "iframe": "src", "video": "src", "source": "src"}

YOUTUBE_EMBED_RE = re.compile(r"^https?://(?:www\.)?youtube(?:-nocookie)?\.com/embed/([\w-]+)")
VIDEO_HOSTS = ("youtube.com", "youtube-nocookie.com", "youtu.be", "wistia.com", "vimeo.com")

ZERO_WIDTH_RE = re.compile("[\u200b\u200c\u200d\ufeff]")

# Callout boxes are one-column tables. The first row is a label ("NOTE",
# "IMPORTANT NOTE", "Use Case") when it is short and either all caps or starts
# with a known callout word; otherwise the box is quoted unlabelled.
MAX_CALLOUT_LABEL_LEN = 40
LABEL_WORD_RE = re.compile(
    r"^(?:note|tip|important|warning|caution|use case|plan required|for example)\b", re.I
)
# Single-cell boxes often start their text with the label: "NOTE: ...".
INLINE_LABEL_RE = re.compile(r"^\s*(note|tip|important(?: note)?|warning|caution)\s*:\s*", re.I)
BLOCK_TAGS = {"p", "div", "ul", "ol", "pre", "blockquote", "table", "figure", "hr",
              "h1", "h2", "h3", "h4", "h5", "h6"}
INLINE_WRAPPERS = {"strong", "b", "em", "i", "u", "span"}


@dataclass(frozen=True)
class LocalArticle:
    """A Markdown file written by `write_article`, as uploaded to the store."""

    article_id: str
    url: str
    content_hash: str  # sha256 hex of the file's bytes
    path: Path

    @property
    def display_name(self) -> str:
        return self.path.name

    @classmethod
    def from_file(cls, path: Path) -> "LocalArticle":
        data = path.read_bytes()
        first_line = data.split(b"\n", 1)[0].decode("utf-8")
        if not first_line.startswith(ARTICLE_URL_PREFIX):
            raise ValueError(f"{path.name}: first line is not '{ARTICLE_URL_PREFIX}<url>'")
        return cls(
            article_id=path.name.split("-", 1)[0].removesuffix(".md"),
            url=first_line[len(ARTICLE_URL_PREFIX):].strip(),
            content_hash=hashlib.sha256(data).hexdigest(),
            path=path,
        )


def filename(article: dict) -> str:
    """`<id>-<slug>.md`, slug from the title, else from the article URL."""
    url_slug = (article.get("html_url") or "").rstrip("/").rsplit("/", 1)[-1]
    url_slug = url_slug.split("-", 1)[1] if "-" in url_slug else ""
    slug = _slugify(article.get("title") or "") or _slugify(url_slug)
    return f"{article['id']}-{slug}.md" if slug else f"{article['id']}.md"


def to_markdown(article: dict) -> str:
    soup = BeautifulSoup(article.get("body") or "", "html.parser")
    for tag in soup.find_all(["script", "style", "noscript"]):
        tag.decompose()
    # markdownify trims a trailing nbsp inside <strong> without moving it out,
    # gluing the bold text to the next word, so turn nbsp into spaces first.
    for text in soup.find_all(string=lambda s: "\xa0" in s):
        text.replace_with(text.replace("\xa0", " "))
    _absolutise_urls(soup, article["html_url"])
    _convert_callouts(soup)
    _convert_embeds(soup)
    body = _tidy(markdownify(str(soup), heading_style="ATX", bullets="-"))
    return f"{ARTICLE_URL_PREFIX}{article['html_url']}\n\n# {article['title']}\n\n{body}\n"


def write_article(article: dict, out_dir: Path) -> Path:
    """Write the article's Markdown to `out_dir/<id>-<slug>.md`."""
    path = out_dir / filename(article)
    path.write_text(to_markdown(article), encoding="utf-8", newline="\n")
    return path


def write_articles(articles: Iterable[dict], out_dir: Path) -> list[Path]:
    """Replace the article files in `out_dir` with one file per article.

    Only files this module wrote (`<id>-<slug>.md`) are removed first, so a
    stale article never lingers in the export.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.md"):
        if ARTICLE_FILE_RE.match(stale.name):
            stale.unlink()
    return [write_article(article, out_dir) for article in articles]


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:MAX_SLUG_LEN].rstrip("-")


def _tidy(text: str) -> str:
    """Normalise whitespace: no nbsp/zero-width chars, no trailing spaces, at
    most one blank line in a row."""
    text = text.replace("\xa0", " ")
    text = ZERO_WIDTH_RE.sub("", text)
    text = "\n".join(line.rstrip() for line in text.splitlines())
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _absolutise_urls(soup: BeautifulSoup, base_url: str) -> None:
    """Resolve relative and protocol-relative URLs against the article URL.

    Help Center links also lose their `ref` tracking parameter. In-page
    anchors (`#...`) are left alone so they keep pointing at the same article.
    """
    help_host = urlsplit(base_url).hostname
    for tag_name, attr in URL_ATTRS.items():
        for tag in soup.find_all(tag_name):
            url = tag.get(attr)
            if not url or url.startswith("#"):
                continue
            url = urljoin(base_url, url.strip())
            parts = urlsplit(url)
            if tag_name == "a" and parts.hostname == help_host and parts.path.startswith("/hc/"):
                url = _strip_ref(url)
            tag[attr] = url


def _strip_ref(url: str) -> str:
    """Drop the `ref` query parameter (e.g. `?ref=related`), keep the rest as is."""
    parts = urlsplit(url)
    query = "&".join(p for p in parts.query.split("&") if p and not p.startswith("ref="))
    return urlunsplit(parts._replace(query=query))


def _convert_embeds(soup: BeautifulSoup) -> None:
    """Replace iframes and videos with plain links so the media is not lost."""
    for tag in soup.find_all(["iframe", "video"]):
        src = tag.get("src")
        if not src and (source := tag.find("source")):
            src = source.get("src")
        if not src:
            tag.decompose()
            continue
        if match := YOUTUBE_EMBED_RE.match(src):
            src = f"https://www.youtube.com/watch?v={match.group(1)}"
        host = urlsplit(src).hostname or ""
        is_video = tag.name == "video" or host.endswith(VIDEO_HOSTS)
        link = soup.new_tag("a", href=src)
        link.string = "Embedded video" if is_video else "Embedded content"
        tag.replace_with(link)


def _convert_callouts(soup: BeautifulSoup) -> None:
    """Turn one-column tables into blockquotes, `> **Note:** ...`.

    The Help Center editor renders NOTE/TIP/IMPORTANT boxes as a one-column
    table (usually inside `figure.wysiwyg-table`). Tables with more columns
    are data tables and are left for markdownify to render as Markdown tables.
    """
    for table in soup.find_all("table"):
        rows = [row.find_all(["td", "th"]) for row in table.find_all("tr")]
        if not rows or any(len(row) != 1 for row in rows):
            continue
        cells = [row[0] for row in rows]

        label = None
        first = cells[0].get_text(" ", strip=True)
        if len(cells) >= 2 and _is_label(first):
            label = _normalise_label(first)
            cells = cells[1:]

        quote = soup.new_tag("blockquote")
        for cell in cells:
            quote.append(_cell_as_block(soup, cell))
            quote.append(NavigableString("\n"))
        label = label or _take_inline_label(quote)
        if label:
            _prepend_label(soup, quote, label)

        box = table.parent if table.parent and table.parent.name == "figure" else table
        box.replace_with(quote)


def _is_label(text: str) -> bool:
    return 0 < len(text) <= MAX_CALLOUT_LABEL_LEN and (
        text.isupper() or bool(LABEL_WORD_RE.match(text))
    )


def _normalise_label(text: str) -> str:
    text = text.rstrip(":").strip()
    return text.capitalize() if text.isupper() else text


def _cell_as_block(soup: BeautifulSoup, cell: Tag) -> Tag:
    """Move a cell's content into a block: the cell's own blocks are kept in a
    div, inline content is wrapped in a paragraph so rows stay separate."""
    has_blocks = any(isinstance(c, Tag) and c.name in BLOCK_TAGS for c in cell.children)
    block = soup.new_tag("div" if has_blocks else "p")
    for child in list(cell.contents):
        block.append(child.extract())
    return block


def _first_text(node: Tag) -> NavigableString | None:
    for text in node.find_all(string=True):
        if text.strip():
            return text
    return None


def _take_inline_label(quote: Tag) -> str | None:
    """Remove a leading "NOTE:" from the quote's text and return it as a label."""
    text = _first_text(quote)
    match = INLINE_LABEL_RE.match(text) if text else None
    if not match:
        return None
    wrapper = text.parent
    text.replace_with(text[match.end():])
    # Drop the now-empty <strong>NOTE: </strong> (and any wrappers around it).
    while wrapper.name in INLINE_WRAPPERS and not wrapper.get_text(strip=True):
        parent = wrapper.parent
        wrapper.decompose()
        wrapper = parent
    return _normalise_label(match.group(1))


def _prepend_label(soup: BeautifulSoup, quote: Tag, label: str) -> None:
    target = quote
    while True:
        first = next((c for c in target.children if not _is_blank(c)), None)
        if not (isinstance(first, Tag) and first.name in {"p", "div"}):
            break
        target = first
    while target.contents and _is_blank(target.contents[0]):
        target.contents[0].extract()
    if (text := _first_text(target)) is not None:
        text.replace_with(text.lstrip())
    strong = soup.new_tag("strong")
    strong.string = f"{label}:"
    target.insert(0, NavigableString(" "))
    target.insert(0, strong)


def _is_blank(node) -> bool:
    return isinstance(node, NavigableString) and not node.strip()
