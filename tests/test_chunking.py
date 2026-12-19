from kbsync.chunking import estimate_chunks


def words(n: int) -> str:
    return " ".join(["word"] * n)


def test_file_up_to_400_words_is_one_chunk():
    assert estimate_chunks(words(400)) == 1


def test_one_word_over_the_limit_needs_a_second_chunk():
    assert estimate_chunks(words(401)) == 2


def test_large_file_counts_overlapping_chunks():
    # 760 words: chunks cover 0-400 and 360-760 -> exactly 2.
    assert estimate_chunks(words(760)) == 2
    # 5000 words: (5000 - 40) / 360 = 13.8 -> 14.
    assert estimate_chunks(words(5000)) == 14


def test_words_are_split_on_any_whitespace():
    text = "Article URL: https://x\n\n# Title\n\n" + "a\tb\n" * 200  # 405 words
    assert estimate_chunks(text) == 2
