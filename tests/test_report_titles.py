from newsbot.distribute.report_titles import strip_markdown_links


def test_double_bracket_ref():
    assert strip_markdown_links("💰 **标题** [[1]](https://yle.fi/a/1)") == "💰 标题"


def test_triple_bracket_corrupted_ref():
    """Regression: link_refs() on LLM output that already had [1](url)."""
    text = "💰 **战争影响芬兰生活成本** [[[1]](https://yle.fi/a/1)](https://yle.fi/a/1)"
    assert strip_markdown_links(text) == "💰 战争影响芬兰生活成本"


def test_single_bracket_ref_link():
    assert strip_markdown_links("🏛️ **标题** [1](https://example.com)") == "🏛️ 标题"


def test_llm_generated_content_link():
    text = "[🇫🇮 **战争影响芬兰生活成本**](https://yle.fi/a/74-20216051)"
    assert strip_markdown_links(text) == "🇫🇮 战争影响芬兰生活成本"


def test_bold_wrapping_link():
    text = "🇫🇮 **[战争影响芬兰生活成本](https://yle.fi/a/1)**"
    assert strip_markdown_links(text) == "🇫🇮 战争影响芬兰生活成本"


def test_multiple_refs():
    text = "💰 **标题** [[2]](https://a.com)[[7]](https://b.com)"
    assert strip_markdown_links(text) == "💰 标题"


def test_plain_text_unchanged():
    assert strip_markdown_links("🏛️ **简单标题**") == "🏛️ 简单标题"


def test_bare_refs_stripped():
    assert strip_markdown_links("**标题** [1][2]") == "标题"


def test_no_markdown():
    assert strip_markdown_links("plain text") == "plain text"
