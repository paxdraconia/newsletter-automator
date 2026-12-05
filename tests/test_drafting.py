"""
The second round of changes: the draft is built from Alyn's own reflections
in his issue format, and Gemini only writes reminders shown beside it.
"""

import gemini
from draft_format import (
    build_draft,
    fallback_title,
    format_affiliate,
    format_item,
    join_sections,
)

ENTRIES = {
    1: {"ID": 1, "URL": "https://example.com/a", "Reflection": "My take on A."},
    2: {"ID": 2, "URL": "", "Reflection": "A thought with no link."},
    3: {"ID": 3, "URL": "https://www.site.org/b", "Reflection": "My take on B."},
}
CLUSTERS = [
    {"cluster_name": "Theme One", "entry_ids": [1, 2]},
    {"cluster_name": "Theme Two", "entry_ids": [3]},
]


def test_item_is_blockquoted_title_link_then_reflection():
    assert format_item("https://x.com/p", "A [Big] Title", " His words. ") == (
        "> [A \\[Big\\] Title](https://x.com/p)\n\nHis words."
    )


def test_item_without_url_is_just_the_reflection():
    assert format_item("", "ignored", "Just me.") == "Just me."


def test_item_without_title_uses_the_site_name():
    assert format_item("https://www.site.org/b", None, "x").startswith("> [site.org](")
    assert fallback_title("https://www.site.org/b") == "site.org"


def test_draft_uses_his_reflections_word_for_word():
    sections = build_draft(CLUSTERS, ENTRIES, {"https://example.com/a": "Article A"})
    text = join_sections(sections)
    for entry in ENTRIES.values():
        assert entry["Reflection"] in text
    assert "> [Article A](https://example.com/a)\n\nMy take on A." in text


def test_draft_has_no_theme_headings_and_blank_intro_and_closing():
    sections = build_draft(CLUSTERS, ENTRIES)
    names = [s["section"] for s in sections]
    assert names == ["Intro", "Theme One", "Theme Two", "Closing"]
    assert sections[0]["content"] == ""
    assert sections[-1]["content"] == ""
    text = join_sections(sections)
    assert "Theme One" not in text and "#" not in text


def test_draft_intro_and_footer_come_only_from_settings():
    sections = build_draft(CLUSTERS, ENTRIES, intro="Happy Wednesday!", footer="Footer row")
    assert sections[0] == {"section": "Intro", "content": "Happy Wednesday!"}
    assert sections[-1] == {"section": "Footer", "content": "Footer row"}
    assert join_sections(sections).startswith("Happy Wednesday!\n\n> [")


def test_affiliate_matches_the_issue_format():
    text = format_affiliate([
        {"title": "Make It Stick", "link": "https://amzn.to/x", "description": "Why it helps."},
        {"title": "No Link", "link": "", "description": ""},
    ])
    assert text.startswith("> Affiliate: [Make It Stick](https://amzn.to/x)\n\nWhy it helps.")
    assert "> Affiliate: **No Link**" in text


def test_published_text_skips_empty_sections():
    sections = build_draft(CLUSTERS, ENTRIES, intro="Happy Wednesday!")
    joined = join_sections(sections)
    assert not joined.endswith("\n")
    assert "\n\n\n" not in joined


# --- Gemini reminders ---------------------------------------------------------


def _fake_client(monkeypatch, reply, captured):
    monkeypatch.setattr(gemini, "get_gemini_client", lambda: object())

    def fake_call(client, prompt, schema, key):
        captured["prompt"] = prompt
        captured["key"] = key
        return reply, None

    monkeypatch.setattr(gemini, "_call_gemini", fake_call)


def test_reminders_are_keyed_by_entry_and_never_see_the_reflection(monkeypatch):
    captured = {}
    _fake_client(monkeypatch, [
        {"id": 1, "summary": " About A. ", "key_points": ["one", " ", "two"], "read_page": True},
        {"id": 99, "summary": "Not asked for", "key_points": [], "read_page": True},
    ], captured)
    pages = {"https://example.com/a": {"title": "Article A", "text": "Body of A"}}
    result, error = gemini.summarize_entries(list(ENTRIES.values()), pages)
    assert error is None
    assert result == {
        "1": {"summary": "About A.", "key_points": ["one", "two"], "read_page": True},
    }
    assert "My take on A." not in captured["prompt"]
    assert "Body of A" in captured["prompt"]
    assert "(the page could not be read)" in captured["prompt"]  # entry 3, no page
    assert "ID 2" not in captured["prompt"]  # no URL, nothing to summarize
    assert captured["key"] == "reminders"


def test_reminders_without_api_key(monkeypatch):
    monkeypatch.setattr(gemini, "get_gemini_client", lambda: None)
    assert gemini.summarize_entries([ENTRIES[1]], {}) == (None, None)


def test_reminders_skip_entries_without_links(monkeypatch):
    monkeypatch.setattr(gemini, "get_gemini_client", lambda: (_ for _ in ()).throw(AssertionError))
    assert gemini.summarize_entries([ENTRIES[2]], {}) == ({}, None)


def test_no_draft_writing_function_is_left():
    assert not hasattr(gemini, "generate_draft")
    assert not hasattr(gemini, "generate_linkedin_preview")


# ---------- transcribe_audio ----------

def test_transcribe_empty_recording(monkeypatch):
    text, err = gemini.transcribe_audio(b"")
    assert text is None and "empty" in err


def test_transcribe_too_long(monkeypatch):
    big = b"x" * (gemini.AUDIO_INLINE_LIMIT + 1)
    text, err = gemini.transcribe_audio(big)
    assert text is None and "too long" in err


def test_transcribe_without_api_key(monkeypatch):
    monkeypatch.setattr(gemini, "get_gemini_client", lambda: None)
    assert gemini.transcribe_audio(b"RIFF") == (None, None)


def test_transcribe_returns_trimmed_text(monkeypatch):
    calls = {}

    class FakeModels:
        def generate_content(self, model, contents):
            calls["contents"] = contents
            return type("R", (), {"text": "  Hello there.  \n"})()

    class FakeClient:
        models = FakeModels()

    monkeypatch.setattr(gemini, "get_gemini_client", lambda: FakeClient())
    text, err = gemini.transcribe_audio(b"RIFF", "audio/wav")
    assert (text, err) == ("Hello there.", None)
    assert "word for word" in calls["contents"][0]


def test_transcribe_reports_api_error(monkeypatch):
    class FakeModels:
        def generate_content(self, model, contents):
            raise RuntimeError("quota exceeded")

    class FakeClient:
        models = FakeModels()

    monkeypatch.setattr(gemini, "get_gemini_client", lambda: FakeClient())
    assert gemini.transcribe_audio(b"RIFF") == (None, "quota exceeded")
