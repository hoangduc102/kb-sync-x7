from kbsync.markdown import LocalArticle, filename, to_markdown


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
        "> **Note:** The Video Wall option will only appear if an OptiSigns "
        "Pro Player is attached to the screen."
    ) in md


def test_label_row_callout_keeps_spacing_between_bold_words(load_article):
    md = to_markdown(load_article("callout_edge_cases"))

    assert (
        "> **Note:** **4 Screens** are only available using the "
        "**OptiSigns ProMax Player.** The regular Pro Player can handle 2 or 3 screens."
    ) in md


def test_one_column_table_without_label_word_is_quoted_unlabelled(load_article):
    md = to_markdown(load_article("callout_edge_cases"))

    assert "> Once created, Feeds:\n>\n> - Can be used like any other assets" in md
    assert "**Once created, Feeds:**" not in md


def test_one_column_table_rows_stay_separate_paragraphs(load_article):
    md = to_markdown(load_article("callout_edge_cases"))

    assert (
        "> **Remove:** This option will delete selected asset(s) from the playlist.\n"
        ">\n"
        "> **Edit Duration:** You will be able to customize"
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


def test_ref_is_only_stripped_from_help_center_links():
    article = {
        "html_url": "https://support.optisigns.com/hc/en-us/articles/1-x",
        "title": "x",
        "body": '<p><a href="https://support.optisigns.com/hc/en-us/articles/2?ref=related#Setup">a</a> '
        '<a href="https://www.facebook.com/groups/x?ref=share&amp;a=1">b</a></p>',
    }

    md = to_markdown(article)

    assert "[a](https://support.optisigns.com/hc/en-us/articles/2#Setup)" in md
    assert "[b](https://www.facebook.com/groups/x?ref=share&a=1)" in md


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


def test_local_article_is_read_back_from_its_file(tmp_path):
    path = tmp_path / "123-x.md"
    path.write_bytes(
        b"Article URL: https://support.optisigns.com/hc/en-us/articles/123-x\n\n# T\n\nbody\n"
    )

    article = LocalArticle.from_file(path)

    assert article.article_id == "123"
    assert article.url == "https://support.optisigns.com/hc/en-us/articles/123-x"
    assert article.content_hash == "634cbf70858837a09ba54a3f4d620d0ea28e9131aaf400f971611ede40ac4778"
    assert article.path == path
    assert article.display_name == "123-x.md"
