from kbsync.markdown import filename, to_markdown


def test_starts_with_article_url_then_title(load_article):
    article = load_article("youtube_article")

    lines = to_markdown(article).splitlines()

    assert lines[0] == (
        "Article URL: https://support.optisigns.com/hc/en-us/articles/"
        "360051014713-How-to-Use-YouTube-with-OptiSigns"
    )
    assert lines[1] == ""
    assert lines[2] == "# How to Use YouTube with OptiSigns"
    assert lines[3] == ""


def test_label_callout_tables_become_blockquotes(load_article):
    md = to_markdown(load_article("youtube_article"))

    assert (
        "> **Tip:** To show a stream that is live right now, paste its link into "
        "the YouTube app like any other video."
    ) in md
    # Label row without a wrapping <p> in the source.
    assert (
        "> **Note:** Playback Options does not appear for a live stream, "
        "as a live stream has no fixed length."
    ) in md
    assert "| **NOTE** |" not in md


def test_single_cell_note_box_becomes_blockquote(load_article):
    md = to_markdown(load_article("embed_and_single_cell_note"))

    assert (
        "> **NOTE:** The Video Wall option will only appear if an OptiSigns "
        "Pro Player is attached to the screen."
    ) in md


def test_multi_column_table_stays_a_markdown_table(load_article):
    md = to_markdown(load_article("data_table"))

    assert "| Permission | What it grants |" in md
    assert "| `Sites.Read.All` | Read any SharePoint site in the tenant. |" in md


def test_images_use_alt_text_and_absolute_urls(load_article):
    md = to_markdown(load_article("youtube_article"))

    assert (
        "![OptiSigns Files/Assets page with the Apps button highlighted]"
        "(https://support.optisigns.com/hc/article_attachments/56994997158675)"
    ) in md


def test_relative_image_src_is_made_absolute(load_article):
    md = to_markdown(load_article("relative_image"))

    assert (
        "![](https://support.optisigns.com/attachments/token/"
        "IZoaFRKd7k98GJXJ7VxJtvvd9/?name=inline-118732892.png)"
    ) in md


def test_article_links_drop_ref_query_and_stay_absolute(load_article):
    md = to_markdown(load_article("related_links"))

    assert (
        "[How to Upload & Manage Your Files/ Assets]"
        "(https://support.optisigns.com/hc/en-us/articles/360016247974)"
    ) in md
    assert "?ref=" not in md


def test_in_page_anchor_links_are_kept(load_article):
    md = to_markdown(load_article("youtube_article"))

    assert "[Playback Options](#PlaybackOptions)" in md


def test_inline_code_is_kept(load_article):
    md = to_markdown(load_article("youtube_article"))

    assert "such as `90`, `1:30` or `1m30s`." in md


def test_pre_blocks_become_fenced_code(load_article):
    md = to_markdown(load_article("code_block"))

    assert (
        "For **Callback URL**, enter exactly this:\n\n"
        "```\n"
        "https://smallapp.optisigns.com/api/salesforce/integration/user-auth/callback\n"
        "```\n"
    ) in md


def test_youtube_embed_becomes_a_watch_link(load_article):
    md = to_markdown(load_article("embed_and_single_cell_note"))

    assert "[Embedded video](https://www.youtube.com/watch?v=GyWZd10ure0)" in md


def test_other_embeds_become_links_to_their_source():
    article = {
        "html_url": "https://support.optisigns.com/hc/en-us/articles/1-x",
        "title": "x",
        "body": '<p><iframe src="https://www.canva.com/design/D/v/view?embed"></iframe></p>'
        '<video controls src="https://support.optisigns.com/hc/article_attachments/57"></video>',
    }

    md = to_markdown(article)

    assert "[Embedded content](https://www.canva.com/design/D/v/view?embed)" in md
    assert "[Embedded video](https://support.optisigns.com/hc/article_attachments/57)" in md


def test_noise_is_removed_and_blank_lines_collapsed():
    article = {
        "html_url": "https://support.optisigns.com/hc/en-us/articles/1-x",
        "title": "x",
        "body": "<script>track()</script><style>p{}</style>"
        "<p>First&nbsp;line\u200b</p><p>&nbsp;</p><p> </p><p><a name=\"Anchor\"></a></p>"
        "<br><br><p>Second line</p>",
    }

    md = to_markdown(article)

    assert md.endswith("# x\n\nFirst line\n\nSecond line\n")


def test_real_article_has_no_runs_of_blank_lines(load_article):
    md = to_markdown(load_article("youtube_article"))

    assert "\n\n\n" not in md
    assert all(line == line.rstrip() for line in md.splitlines())


def test_filename_is_id_and_title_slug(load_article):
    assert filename(load_article("youtube_article")) == (
        "360051014713-how-to-use-youtube-with-optisigns.md"
    )


def test_filename_slug_drops_punctuation():
    article = {"id": 42, "title": "How to Upload & Manage Your Files/ Assets?", "html_url": ""}

    assert filename(article) == "42-how-to-upload-manage-your-files-assets.md"


def test_filename_falls_back_to_url_slug_when_title_has_no_ascii_words():
    article = {
        "id": 7,
        "title": "\u65e5\u672c\u8a9e",
        "html_url": "https://support.optisigns.com/hc/en-us/articles/7-Japanese-Guide",
    }

    assert filename(article) == "7-japanese-guide.md"


def test_callout_in_a_table_without_figure_wrapper(load_article):
    md = to_markdown(load_article("plain_table_callout"))

    assert md.splitlines()[4].startswith(
        "> **Note:** These instructions mainly apply to Android Oreo, Pie, 9.0, or later."
    )
