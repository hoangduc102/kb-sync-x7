[![daily-sync](https://github.com/hoangduc102/kb-sync-x7/actions/workflows/daily-sync.yml/badge.svg)](https://github.com/hoangduc102/kb-sync-x7/actions/workflows/daily-sync.yml)

# kb-sync

Keeps a Gemini File Search store in sync with the OptiSigns Help Center. Once a day it pulls every published `en-us` article from `support.optisigns.com` through the Zendesk API, converts it to Markdown and uploads only what changed. `ask.py` answers support questions from that store and cites the article URLs.

## Setup

Python 3.11.

```bash
pip install -r requirements.txt
cp .env.sample .env   # set GEMINI_API_KEY; the other variables are optional
```

## Run locally

```bash
python main.py                    # one sync: fetch, upload the delta, delete removed articles
python main.py --dry-run          # print the plan, write nothing
MAX_ARTICLES=20 python main.py    # quick run on the first 20 articles (no orphan deletes)
python ask.py                     # "How do I add a YouTube video?"
python ask.py "How do I set up a video wall?"
GEMINI_MODEL=gemini-3.5-flash-lite python ask.py   # if the free daily quota of the default model is used up (429)
python -m pytest
```

Every sync ends with one line, e.g.
`SUMMARY source=github fetched=399 added=0 updated=0 skipped=399 deleted=0 dedup_removed=0 failed=0 files_uploaded=0 chunks_estimated=0 duration_s=7.7`.
Exit code 0 means the run was clean; 1 a failed upload or delete, an incomplete fetch, a tripped safety guard or a crash; 2 a config error.

## Docker

```bash
docker build -t kbsync . && docker run --rm --env-file .env kbsync
```

Runs one sync and exits. Keep values in `.env` unquoted (Docker keeps quotes), or pass `-e GEMINI_API_KEY=...` instead.

## Daily job and logs

GitHub Actions runs the image every day at 02:00 UTC. The run list is public; the logs themselves can be read by anyone signed in to GitHub:
**https://github.com/hoangduc102/kb-sync-x7/actions/workflows/daily-sync.yml**

Each run also keeps its output as a `run-log` artifact for 30 days (downloading it needs a GitHub login).

## Example answer

![ask.py answering "How do I add a YouTube video?" with the cited article URL](docs/screenshots/ask-youtube.png)

Shown with `ask.py` rather than Google AI Studio: AI Studio's playground has no File Search tool and cannot pick a store created through the API.

## Chunking

Every upload uses white-space chunking with at most 400 words per chunk and 40 words of overlap. The API does not report chunk counts, so `chunks_estimated` in the log is an **estimate** from the same settings: 1 chunk up to 400 words, else `ceil((words - 40) / 360)`. More on this, the delta logic and the safety guards in [DECISIONS.md](DECISIONS.md).
