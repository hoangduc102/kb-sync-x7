"""Convert Zendesk Help Center articles to clean Markdown files."""

import re
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup, NavigableString, Tag
from markdownify import markdownify

URL_ATTRS = {"a": "href", "img": "src", "iframe": "src", "video": "src", "source": "src"}

YOUTUBE_EMBED_RE = re.compile(r"^https?://(?:www\.)?youtube(?:-nocookie)?\.com/embed/([\w-]+)")
VIDEO_HOSTS = ("youtube.com", "youtube-nocookie.com", "youtu.be", "wistia.com", "vimeo.com")

ZERO_WIDTH_RE = re.compile("[\u200b\u200c\u200d\ufeff]")

# A callout's first row is a short label such as "NOTE" or "IMPORTANT NOTE".
# Longer first rows are real content, so the whole box is quoted unlabelled.
MAX_CALLOUT_LABEL_LEN = 40


MAX_SLUG_LEN = 80


def filename(article: dict) -> str:
    """`<id>-<slug>.md`, slug from the title, else from the article URL."""
    url_slug = (article.get("html_url") or "").rstrip("/").rsplit("/", 1)[-1]
    url_slug = url_slug.split("-", 1)[1] if "-" in url_slug else ""
    slug = _slugify(article.get("title") or "") or _slugify(url_slug)
    return f"{article['id']}-{slug}.md" if slug else f"{article['id']}.md"


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:MAX_SLUG_LEN].rstrip("-")


def to_markdown(article: dict) -> str:
    soup = BeautifulSoup(article.get("body") or "", "html.parser")
    for tag in soup.find_all(["script", "style", "noscript"]):
        tag.decompose()
    _absolutise_urls(soup, article["html_url"])
    _convert_callouts(soup)
    _convert_embeds(soup)
    body = _tidy(markdownify(str(soup), heading_style="ATX", bullets="-"))
    return f"Article URL: {article['html_url']}\n\n# {article['title']}\n\n{body}\n"


def _tidy(text: str) -> str:
    """Normalise whitespace: no nbsp/zero-width chars, no trailing spaces, at
    most one blank line in a row."""
    text = text.replace("\xa0", " ")
    text = ZERO_WIDTH_RE.sub("", text)
    text = "\n".join(line.rstrip() for line in text.splitlines())
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _absolutise_urls(soup: BeautifulSoup, base_url: str) -> None:
    """Resolve relative and protocol-relative URLs against the article URL.

    Links lose their `ref` tracking parameter. In-page anchors (`#...`) are left alone so they keep pointing at the same
    article.
    """
    for tag_name, attr in URL_ATTRS.items():
        for tag in soup.find_all(tag_name):
            url = tag.get(attr)
            if url and not url.startswith("#"):
                url = urljoin(base_url, url.strip())
                tag[attr] = _strip_ref(url) if tag_name == "a" else url


def _strip_ref(url: str) -> str:
    """Drop the `ref` tracking parameter (e.g. `?ref=related`), keep the rest."""
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "ref"]
    return urlunsplit(parts._replace(query=urlencode(query)))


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
    """Turn one-column tables into blockquotes.

    The Help Center editor renders NOTE/TIP/IMPORTANT boxes as a one-column
    table (usually inside `figure.wysiwyg-table`) with a label row followed by
    the text. Tables with more columns are data tables and are left for
    markdownify to render as Markdown tables.
    """
    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        cells = [row.find_all(["td", "th"]) for row in rows]
        if not rows or any(len(row_cells) != 1 for row_cells in cells):
            continue
        box = table.parent if table.parent and table.parent.name == "figure" else table
        cells = [row_cells[0] for row_cells in cells]

        label = None
        if len(cells) >= 2:
            first = cells[0].get_text(" ", strip=True)
            if len(first) <= MAX_CALLOUT_LABEL_LEN:
                label = _normalise_label(first)
                cells = cells[1:]

        quote = soup.new_tag("blockquote")
        for cell in cells:
            for child in list(cell.contents):
                quote.append(child.extract())
        if label:
            _prepend_label(soup, quote, label)
        box.replace_with(quote)


def _normalise_label(text: str) -> str:
    text = text.rstrip(":").strip()
    return text.capitalize() if text.isupper() else text


def _prepend_label(soup: BeautifulSoup, quote: Tag, label: str) -> None:
    target = quote
    for child in quote.contents:
        if isinstance(child, NavigableString) and not child.strip():
            continue
        if isinstance(child, Tag) and child.name == "p":
            target = child
        break
    strong = soup.new_tag("strong")
    strong.string = f"{label}:"
    target.insert(0, NavigableString(" "))
    target.insert(0, strong)


def write_article(article: dict, out_dir: Path) -> Path:
    """Write the article's Markdown to `out_dir/<id>-<slug>.md`."""
    path = out_dir / filename(article)
    path.write_text(to_markdown(article), encoding="utf-8", newline="\n")
    return path
