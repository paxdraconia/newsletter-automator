"""
Cluster & Draft built around episode ideas, plus the in-screen add box and
the won't-use action.

Clustering used to weigh every backlog item the same, so it grouped several
episode ideas together with no evidence. Now each item has a type (Idea,
Article, Story, Research), each cluster holds one idea as its anchor, and
each cluster carries a research prompt.

Everything runs against fakes: no Google Sheets, no Gemini, nothing posts.
"""

import json

import gemini
from conftest import FakeWorksheet, seed_backlog
from gemini import UNCLUSTERED_NAME, cluster_entries, reconcile_clusters
from item_types import (
    TYPE_ARTICLE, TYPE_IDEA, TYPE_RESEARCH, TYPE_STORY,
    describe_counts, infer_type, type_counts, with_types,
)
from sheets import (
    BACKLOG_HEADERS, BACKLOG_TAB, add_backlog_entry, add_to_backlog,
    archive_entries, diff_backlog_edits, ensure_tabs, read_backlog,
    update_backlog_types,
)


# --- Item types (rows taken from the real backlog, Dec 12) -------------------


def test_reflection_with_no_link_is_an_idea():
    assert infer_type({"URL": "", "Reflection": "Writing is proof of thought "
                       "when it doesn't appear to have AI"}) == TYPE_IDEA
    assert infer_type({"URL": "", "Reflection": "The super worker is apparent. "
                       "If I can create a dashboard on my own why do I need IT?"}) \
        == TYPE_IDEA


def test_link_is_an_article_even_when_flagged_for_research():
    assert infer_type({"URL": "https://x.test/a", "Reflection": "More on cognitive debt"}) \
        == TYPE_ARTICLE
    assert infer_type({"URL": "https://x.test/b", "Reflection": "Talk about routing",
                       "Needs_Research": "TRUE"}) == TYPE_ARTICLE


def test_stories():
    assert infer_type({"URL": "", "Reflection": "Recount david story"}) == TYPE_STORY
    assert infer_type({"URL": "", "Reflection": "relate director development story"}) \
        == TYPE_STORY
    assert infer_type({"URL": "", "Reflection": "",
                       "Summary": "Story: the parking lot. Book: Ch 9."}) == TYPE_STORY
    # "tell a story" in the middle of a thought is not a story to recount.
    assert infer_type({"URL": "", "Reflection": "Queen's key changes tell a story "
                       "about building tension"}) == TYPE_IDEA


def test_research_questions():
    assert infer_type({"URL": "", "Reflection": "What is the efficacy of LMS that "
                       "claim to verify learning without tests"}) == TYPE_RESEARCH
    assert infer_type({"URL": "", "Reflection": "leadership enablement in the age of AI",
                       "Needs_Research": True}) == TYPE_RESEARCH
    assert infer_type({"URL": "https://x.test/c", "Reflection": "Research this "
                       "apprenticeship contract and how it changed"}) == TYPE_RESEARCH


def test_type_column_wins_when_present():
    assert infer_type({"URL": "https://x.test/a", "Type": "story"}) == TYPE_STORY
    assert infer_type({"URL": "", "Reflection": "An idea", "Type": "Episode idea"}) \
        == TYPE_IDEA
    # An unknown value falls back to the guess.
    assert infer_type({"URL": "https://x.test/a", "Type": "banana"}) == TYPE_ARTICLE


def test_counts_read_plainly():
    entries = [
        {"URL": "", "Reflection": "idea one"},
        {"URL": "https://x.test/1"}, {"URL": "https://x.test/2"},
        {"URL": "", "Reflection": "Recount the bank story"},
    ]
    assert describe_counts(type_counts(entries)) == "1 episode idea, 2 articles, 1 story"
    assert with_types(entries)[1]["Type"] == TYPE_ARTICLE
    assert "Type" not in entries[1]   # copies, not the originals


# --- One idea per cluster -----------------------------------------------------


def _typed(*pairs):
    return [{"ID": i, "Type": t, "URL": "", "Reflection": f"item {i}"} for i, t in pairs]


def test_cluster_keeps_one_idea_and_puts_it_first():
    entries = _typed((1, TYPE_IDEA), (2, TYPE_IDEA), (3, TYPE_ARTICLE), (4, TYPE_STORY))
    clusters = [{
        "cluster_name": "Two ideas", "description": "d", "anchor_id": 2,
        "entry_ids": [3, 1, 2, 4], "research_prompt": "Find studies on X.",
    }]
    cleaned, missing = reconcile_clusters(clusters, entries)
    assert cleaned[0]["entry_ids"] == [2, 3, 4]
    assert cleaned[0]["anchor_id"] == 2
    assert cleaned[0]["research_prompt"] == "Find studies on X."
    # Idea 1 was doubled up, so it gets its own cluster instead.
    assert cleaned[1]["entry_ids"] == [1] and cleaned[1]["anchor_id"] == 1
    assert missing == []


def test_bad_anchor_falls_back_to_the_clusters_idea():
    entries = _typed((1, TYPE_IDEA), (2, TYPE_ARTICLE))
    cleaned, _ = reconcile_clusters(
        [{"cluster_name": "A", "anchor_id": 2, "entry_ids": [2, 1]}], entries
    )
    assert cleaned[0]["anchor_id"] == 1 and cleaned[0]["entry_ids"] == [1, 2]


def test_skipped_ideas_get_their_own_cluster_and_the_rest_are_not_paired():
    entries = _typed((1, TYPE_IDEA), (2, TYPE_IDEA), (3, TYPE_ARTICLE), (4, TYPE_ARTICLE))
    cleaned, missing = reconcile_clusters(
        [{"cluster_name": "A", "anchor_id": 1, "entry_ids": [1, 3]}], entries
    )
    names = [c["cluster_name"] for c in cleaned]
    assert names == ["A", "item 2", UNCLUSTERED_NAME]
    assert cleaned[1]["anchor_id"] == 2 and cleaned[1]["research_prompt"] == ""
    assert cleaned[2]["entry_ids"] == [4] and cleaned[2]["anchor_id"] is None
    assert missing == [4]


def test_articles_only_cluster_is_allowed():
    entries = _typed((5, TYPE_ARTICLE), (6, TYPE_ARTICLE))
    cleaned, missing = reconcile_clusters(
        [{"cluster_name": "Theme", "anchor_id": 0, "entry_ids": [5, 6]}], entries
    )
    assert cleaned[0]["anchor_id"] is None and cleaned[0]["entry_ids"] == [5, 6]
    assert missing == []


class _FakeModels:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def generate_content(self, model, contents, config):
        self.calls.append({"contents": contents, "config": config})
        return type("R", (), {"text": json.dumps(self.payload)})()


def test_cluster_prompt_sends_types_and_asks_for_research_prompts(monkeypatch):
    models = _FakeModels({"clusters": []})
    client = type("C", (), {"models": models})()
    monkeypatch.setattr(gemini, "get_gemini_client", lambda: client)
    entries = with_types([
        {"ID": 95, "URL": "", "Reflection": "Writing is proof of thought", "Category": "X"},
        {"ID": 94, "URL": "https://x.test/a", "Reflection": "How you use AI", "Category": "X"},
    ])
    assert cluster_entries(entries) == ([], None)
    sent = models.calls[0]
    assert "Type: Idea" in sent["contents"] and "Type: Article" in sent["contents"]
    assert "Never put two Idea items in the same cluster" in sent["contents"]
    item = sent["config"]["response_schema"]["properties"]["clusters"]["items"]
    assert {"anchor_id", "research_prompt"} <= set(item["required"])


# --- Adding from Cluster & Draft ---------------------------------------------


def test_add_backlog_entry_returns_the_new_row(spreadsheet):
    # A sheet from before the Type column existed.
    spreadsheet._tabs[BACKLOG_TAB] = FakeWorksheet(BACKLOG_HEADERS[:-1])
    seed_backlog(spreadsheet, [{"ID": 7}])
    ok, msg, entry = add_backlog_entry(
        spreadsheet, "https://x.test/new", "Found it mid draft", "Tech",
        entry_type=TYPE_ARTICLE,
    )
    assert ok and msg == "Added entry #8"
    assert entry["ID"] == 8 and entry["URL"] == "https://x.test/new"
    assert entry["Status"] == "New" and entry["Reflection"] == "Found it mid draft"
    # No Type column in the sheet: nothing is written past the old columns.
    assert len(spreadsheet.worksheet(BACKLOG_TAB).rows[-1]) == len(BACKLOG_HEADERS) - 1
    assert not entry.get("Type")


def test_type_is_saved_in_the_type_column(spreadsheet):
    ok, _, entry = add_backlog_entry(
        spreadsheet, "", "Recount the bank story", "L&D", entry_type=TYPE_STORY,
    )
    assert ok and entry["Type"] == TYPE_STORY
    assert read_backlog(spreadsheet)[-1]["Type"] == TYPE_STORY


def test_add_to_backlog_still_returns_two_values(spreadsheet):
    assert add_to_backlog(spreadsheet, "https://x.test/z", "", "Tech") \
        == (True, "Added entry #1")
    ok, msg = add_to_backlog(spreadsheet, "https://x.test/z", "", "Tech")
    assert not ok and "already exists" in msg


# --- Won't use ------------------------------------------------------------------


def test_wont_use_archives_and_keeps_the_reason(spreadsheet):
    seed_backlog(spreadsheet, [
        {"ID": 1, "Reflection": "My take", "Status": "New"},
        {"ID": 2, "Reflection": "", "Status": "New"},
        {"ID": 3, "Reflection": "Keep me", "Status": "New"},
    ])
    assert archive_entries(spreadsheet, [1], "duplicate of 106") == [1]
    assert archive_entries(spreadsheet, [2], "=not a formula") == [2]
    rows = {r["ID"]: r for r in read_backlog(spreadsheet)}
    assert rows[1]["Status"] == "Archived"
    assert rows[1]["Reflection"].startswith("My take\n\nWon't use (")
    assert rows[1]["Reflection"].endswith("): duplicate of 106")
    # Stored as text, not turned into a formula.
    assert rows[2]["Reflection"].endswith("): =not a formula")
    assert rows[3]["Status"] == "New" and rows[3]["Reflection"] == "Keep me"
    assert spreadsheet.worksheet(BACKLOG_TAB).writes[-1] == "RAW"


def test_wont_use_without_a_reason_leaves_the_reflection(spreadsheet):
    seed_backlog(spreadsheet, [{"ID": 4, "Reflection": "Mine", "Status": "New"}])
    assert archive_entries(spreadsheet, ["4"]) == ["4"]
    row = read_backlog(spreadsheet)[0]
    assert row["Status"] == "Archived" and row["Reflection"] == "Mine"
    assert archive_entries(spreadsheet, [99], "gone") == []


# --- The Type column ------------------------------------------------------------


def test_type_column_is_the_last_backlog_column():
    assert BACKLOG_HEADERS[-1] == "Type"
    assert BACKLOG_HEADERS.index("Summary") == 8   # the old columns don't move


def test_set_types_and_clear_one(spreadsheet):
    seed_backlog(spreadsheet, [{"ID": 1, "Status": "New"}, {"ID": 2, "Status": "New"}])
    assert update_backlog_types(spreadsheet, {1: TYPE_STORY, 2: TYPE_IDEA, 9: TYPE_IDEA}) \
        == [1, 2]
    rows = {r["ID"]: r for r in read_backlog(spreadsheet)}
    assert rows[1]["Type"] == TYPE_STORY and rows[2]["Type"] == TYPE_IDEA
    update_backlog_types(spreadsheet, {1: ""})
    assert read_backlog(spreadsheet)[0]["Type"] == ""


def test_types_not_written_before_the_column_exists(spreadsheet):
    spreadsheet._tabs[BACKLOG_TAB] = FakeWorksheet(BACKLOG_HEADERS[:-1])
    seed_backlog(spreadsheet, [{"ID": 1}])
    assert update_backlog_types(spreadsheet, {1: TYPE_STORY}) == []


class _MigratingSheet:
    """Just enough of a worksheet for ensure_tabs' header check."""

    def __init__(self, headers):
        self.title = BACKLOG_TAB
        self.header = list(headers)
        self.col_count = len(headers)
        self.updates = []

    def row_values(self, n):
        return list(self.header)

    def resize(self, cols):
        self.col_count = cols

    def update(self, values, range_str):
        self.updates.append((values, range_str))
        self.header += values[0]


def test_ensure_tabs_adds_only_the_type_header():
    import sheets as sheets_module

    old = _MigratingSheet(BACKLOG_HEADERS[:-1])
    others = {
        name: _MigratingSheet(headers)
        for name, headers in sheets_module.ALL_TABS.items() if name != BACKLOG_TAB
    }

    class _Book:
        def worksheets(self):
            return [old] + [type("W", (), {"title": n})() for n in others]

        def worksheet(self, name):
            return old if name == BACKLOG_TAB else others[name]

    ensure_tabs(_Book())
    assert old.updates == [([["Type"]], "J1:J1")]
    assert old.header == BACKLOG_HEADERS


def test_dashboard_saves_only_real_edits():
    before = [
        {"ID": 1, "Status": "New", "Type": "Article"},
        {"ID": 2, "Status": "New", "Type": "Idea"},
        {"ID": 3, "Status": "New", "Type": "Story"},
    ]
    after = [
        {"ID": 1, "Status": "New", "Type": "Story"},      # a wrong guess fixed
        {"ID": 2, "Status": "Archived", "Type": "Idea"},
        {"ID": 3, "Status": "New", "Type": "Story"},      # untouched
    ]
    statuses, types = diff_backlog_edits(before, after)
    assert statuses == {"Archived": [2]}
    assert types == {1: "Story"}
