# Decisions

Short notes on why the sync works the way it does.

## Source: Zendesk Help Center API

Articles come from `GET https://support.optisigns.com/api/v2/help_center/en-us/articles.json?per_page=100`, following `next_page`. Drafts are skipped. The API returns the article body as clean HTML with the title, URL and edit time, so there is no site navigation, ads or theme markup to strip, and no HTML scraping that breaks when the theme changes.

Each page is retried up to 3 times (network errors, 429, 5xx) with backoff. If a page still fails, the run keeps what it fetched, marks the fetch incomplete and exits 1 (see guards below).

## Markdown format

One file per article, `<id>-<slug>.md`:

```
Article URL: <html_url>

# <title>

<body>
```

The `Article URL:` line comes first so the model always has the URL to cite, even from a chunk near the top of the file. The body is converted with `markdownify`, plus a few fixes: NOTE/TIP callout tables become `> **Note:** ...` blockquotes, code blocks are fenced, image and link URLs are made absolute, video embeds become plain links, and empty paragraphs and `&nbsp;` are removed. See [`samples/`](samples/) for real output.

**Links stay absolute.** The article bodies contain no relative links to other articles, so there is nothing to rewrite, and the bot needs full URLs to cite. The only change is dropping the `?ref=...` tracking query. In-page `#anchors` are kept as they are.

## Chunking and the chunk estimate

Every upload sends the same `chunking_config`:

```python
white_space_config = {"max_tokens_per_chunk": 400, "max_overlap_tokens": 40}
```

For white-space chunking the API counts tokens as words split by whitespace, not tokenizer tokens, with an upper limit of 512 words per chunk ([upload-to-file-search-store reference](https://aistudio.google.com/api-reference/file-search/file-search-stores/upload-to-file-search-store)). 400 words keeps a chunk to roughly one section of a help article, and 40 words of overlap keeps a step list readable across a chunk boundary.

The API does not return how many chunks a document was split into, so `chunks_estimated` in the log is an **estimate** from the same constants (`kbsync/chunking.py`), with `n` = whitespace-split word count of the uploaded file:

- `n <= 400` -> 1 chunk
- otherwise `ceil((n - 40) / 360)` (each chunk after the first adds 400 - 40 new words)

The real count can differ if the service splits differently at the edges.

## Delta: content hash in the store

The sync state lives in the File Search store itself, not in the container (which is thrown away after each run). Each document carries `custom_metadata`:

- `article_id`
- `content_hash`: sha256 of the Markdown file
- `article_url`: used by `ask.py` to turn citations into URLs

A run lists the store's documents and compares by `article_id`:

| Store has | Action |
|---|---|
| no doc for the id | `added` |
| a doc with the same hash | `skipped` |
| docs, none with the same hash | `updated` |
| a doc whose id was not fetched | `deleted` (if the guards allow it) |

Hashing the Markdown, not the Zendesk `updated_at`, means a change to the converter also re-uploads the affected articles. `FORCE_UPDATE_IDS` sends listed articles through the `updated` path even when unchanged.

## Upload first, then delete

For an updated article the new version is uploaded and the upload operation is polled until done. Only then is the old document deleted (`force=True`, which also removes its chunks). If the upload fails, the old version stays, so the bot never loses an article. If the delete fails, the next run cleans it up (below).

Uploads run on 2 threads, with up to 3 retries and backoff on 429/5xx.

## Duplicate cleanup

If a failed delete or an interrupted run leaves two documents with the same `article_id`, the next run keeps one: the doc whose hash matches the current article, or if none matches, the newest by `update_time` (and the article is re-uploaded as `updated`). The extras are deleted and counted as `dedup_removed`. This runs for every fetched article, also in a `MAX_ARTICLES` run.

## Safety guards and exit codes

Deleting orphans is the only step that can wipe the store, so it is guarded, in this order:

1. `MAX_ARTICLES` set: no orphan deletes (`deletion skipped: limited run`). Not an error.
2. Zendesk fetch incomplete: no orphan deletes, exit 1.
3. Fetched fewer than 90% of the store's distinct article ids: no orphan deletes, exit 1. Skipped when the store is empty (first run).

| Situation | Exit |
|---|---|
| Normal run, no failures (also a `MAX_ARTICLES` run) | 0 |
| An upload or delete failed after retries | 1 |
| Zendesk fetch incomplete | 1 |
| 90% guard tripped | 1 |
| Unexpected crash | 1 |
| `--dry-run` with a complete fetch and the store readable (even if a guard would trip) | 0 |
| Missing `GEMINI_API_KEY` or bad config | 2 |

A non-zero exit turns the scheduled job red, so a skipped deletion is visible rather than silent. The API key is never logged: a logging filter redacts its value from every record, tracebacks included.

## One daily schedule on GitHub Actions

The job runs once a day (`cron: "0 2 * * *"`, 02:00 UTC) on a GitHub-hosted runner, plus manual `workflow_dispatch`. It builds the Docker image and runs it once; the image is not pushed anywhere. Reasons:

- Logs are on the [workflow page](https://github.com/hoangduc102/kb-sync-x7/actions/workflows/daily-sync.yml): the run list is public, reading a log needs any GitHub login. `run.log` is also kept as an artifact for 30 days.
- The API key is a repository secret.
- No server to keep running for a job that takes seconds to minutes a day.
- `concurrency` with `cancel-in-progress: false` stops two runs from writing to the store at once.

There is only one scheduler, so the store has a single writer.
