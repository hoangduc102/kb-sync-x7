"""Chunking settings for File Search uploads and the chunk-count estimate.

The API does not report how many chunks a document was split into, so the
count is estimated from the same settings that are sent with every upload.
White-space chunking counts tokens as whitespace-split words.
"""

import math

CHUNK_MAX_TOKENS = 400
CHUNK_OVERLAP_TOKENS = 40


def estimate_chunks(text: str) -> int:
    """Estimated chunk count: one chunk up to the limit, then every further
    chunk adds `max - overlap` new words."""
    n = len(text.split())
    if n <= CHUNK_MAX_TOKENS:
        return 1
    step = CHUNK_MAX_TOKENS - CHUNK_OVERLAP_TOKENS
    return math.ceil((n - CHUNK_OVERLAP_TOKENS) / step)
