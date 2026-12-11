"""
How backlog ideas are labelled on the app's screens.

Backlog rows have no Title column, and rows the research agent wrote (the
book gap ideas) often have no URL and a short Reflection, so the cluster
step showed only "[]  (Finding vs. Knowing)". These check the labels that
replace that. No network, no sheet, nothing posts.
"""

from draft_format import entry_label, entry_link, md_escape, summary_hook


def test_hook_is_first_sentence_of_summary():
    summary = (
        'Where does "know what to look for" stop? Book: Ch 2 and 3. '
        "Background knowledge lets you know what to look for."
    )
    assert summary_hook(summary) == 'Where does "know what to look for" stop?'


def test_hook_keeps_a_closing_quote():
    summary = '"AI reasons, so this time is different." Book: Ch 1. More.'
    assert summary_hook(summary) == '"AI reasons, so this time is different."'


def test_hook_uses_first_line_only():
    assert summary_hook("Story: the parking lot\nBook: Ch 9.") == "Story: the parking lot"


def test_hook_skips_an_early_initial():
    summary = "R.S. Peters on knowledge for its own sake. Book: Ch 2."
    assert summary_hook(summary) == "R.S. Peters on knowledge for its own sake."


def test_long_hook_is_cut_at_a_word():
    hook = summary_hook("word " * 60, limit=40)
    assert len(hook) <= 41
    assert hook.endswith("…")
    assert "wor…" not in hook


def test_empty_summary_has_no_hook():
    assert summary_hook("") == ""
    assert summary_hook(None) == ""
    assert summary_hook(float("nan")) == ""


def test_label_prefers_summary_then_site_then_id():
    assert entry_label({"ID": 151, "URL": "", "Summary": "Story: the parking lot. Book: Ch 9."}) \
        == "Story: the parking lot."
    assert entry_label({"ID": 2, "URL": "https://www.nber.org/papers/w31161", "Summary": ""}) \
        == "nber.org"
    assert entry_label({"ID": 10, "URL": "", "Summary": ""}) == "Entry 10"


def test_no_url_means_no_link():
    assert entry_link({"URL": ""}) == ""
    assert entry_link({"URL": None}) == ""
    assert entry_link({}) == ""
    assert entry_link({"URL": "https://www.aft.org/node/7432"}) \
        == "[aft.org](<https://www.aft.org/node/7432>)"


def test_markdown_escape_keeps_dollars_as_text():
    # A bare $ starts math in Streamlit markdown ("$20 million ... $300,000").
    assert md_escape("$20 million") == "\\$20 million"
    assert md_escape("*bold* [x]") == "\\*bold\\* \\[x\\]"
