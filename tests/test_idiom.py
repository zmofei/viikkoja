from newsbot.generate.idiom import _meanings_too_similar


def test_rejects_identical_meanings():
    assert _meanings_too_similar("好日子", "好日子") is True


def test_rejects_subset_meanings():
    """Regression: 2026-03-21 idiom 'vähän aikaa sitten' had near-identical meanings."""
    assert _meanings_too_similar("不久之前", "不久前") is True


def test_rejects_high_overlap():
    assert _meanings_too_similar("一点时间以前", "一点时间之前") is True


def test_accepts_truly_idiomatic():
    assert _meanings_too_similar("把豌豆拉进鼻子", "生气") is False


def test_accepts_different_meanings():
    assert _meanings_too_similar("扔掉曲柄", "发疯") is False


def test_accepts_hand_is_long():
    assert _meanings_too_similar("手很长", "乞讨要钱") is False


def test_empty_strings():
    assert _meanings_too_similar("", "something") is False
    assert _meanings_too_similar("something", "") is False
