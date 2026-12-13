"""tools/check_text_hygiene.py: frontend source is ASCII-only; other text only rejects mojibake."""
from tools.check_text_hygiene import check_file


def test_frontend_source_rejects_non_ascii(tmp_path):
    (tmp_path / "frontend").mkdir()
    js = tmp_path / "frontend" / "page.js"
    js.write_text("const a = 1;\nconst dash = '\u2014';\n", encoding="utf-8")
    assert any("line 2: non-ASCII U+2014" in issue for issue in check_file(js))
    js.write_text("const dash = '\\u2014';\n", encoding="utf-8")
    assert check_file(js) == []


def test_other_text_may_hold_clean_unicode(tmp_path):
    doc = tmp_path / "notes.md"
    doc.write_text("Price: \u00a5450 \u2014 fine\n", encoding="utf-8")
    assert check_file(doc) == []
