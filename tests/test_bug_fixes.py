"""
Regression tests for the December 2026 bug-fix pass.

Each test pins one bug that was found in the live app: IDs repeated after a
deleted row, statuses written to the wrong row, drafts that lost their
entries, entries stuck in Queued, free text turned into formulas, evening
timestamps dated tomorrow, and a Threads chain that failed halfway without
saying which posts were already public.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

import gspread
import pytest

import cross_post
import sheets
from conftest import FakeSpreadsheet, seed_backlog, seed_published_episode
from gemini import reconcile_clusters
from sheets import (
    BACKLOG_TAB,
    BOOK_TAB,
    DRAFT_META_TAB,
    DRAFT_TAB,
    EPISODES_TAB,
    PENDING_XP_TAB,
    add_to_backlog,
    add_to_book_ledger,
    batch_update_backlog_statuses,
    clear_draft,
    find_book_row,
    next_numeric_id,
    open_spreadsheet,
    publish_episode,
    read_backlog,
    read_draft,
    read_draft_meta,
    release_entries,
    release_stranded_queued,
    save_draft,
    save_draft_meta,
    update_corpus_substack_url,
)


def _status(spreadsheet, entry_id):
    for row in read_backlog(spreadsheet):
        if str(row["ID"]) == str(entry_id):
            return row["Status"]
    raise AssertionError(f"no entry {entry_id}")


# --- IDs ---------------------------------------------------------------------


def test_next_id_is_largest_plus_one_not_row_count():
    # Rows 27 deleted and 29 duplicated: row count would hand out 29 again.
    values = [["ID"]] + [[i] for i in range(1, 27)] + [[28], [29], [29]]
    assert next_numeric_id(values) == 30


def test_next_id_ignores_blank_and_text_ids():
    assert next_numeric_id([["ID"], [""], ["abc"], ["4"]]) == 5
    assert next_numeric_id([["ID"]]) == 1


def test_backlog_id_after_a_deleted_row(spreadsheet):
    seed_backlog(spreadsheet, [{"ID": 1}, {"ID": 3}])  # 2 was deleted
    ok, msg = add_to_backlog(spreadsheet, "https://x.test/a", "note", "Tech")
    assert ok and msg == "Added entry #4"


def test_publish_does_not_reuse_an_episode_id(spreadsheet):
    for eid in (1, 2, 4):  # 3 deleted; row count would give 4 again
        seed_published_episode(spreadsheet, eid, "2026-01-01", f"Ep {eid}")
    episode_id = publish_episode(spreadsheet, [{"section": "Intro", "content": "Hi"}], [])
    assert episode_id == 5


def test_crosspost_ids_are_largest_plus_one(spreadsheet):
    ws = spreadsheet.worksheet(PENDING_XP_TAB)
    ws.append_row([7] + [""] * 17)
    new_id = sheets.add_pending_crosspost(
        spreadsheet, source_content="s", substack_url="", linkedin_content="li",
        linkedin_scheduled_at_utc="", threads_content="", threads_scheduled_at_utc="",
    )
    assert new_id == 8


# --- Row lookups by ID -------------------------------------------------------


def test_status_update_finds_rows_by_id_when_sheet_is_sorted(spreadsheet):
    # Sorted newest first: ID 3 is on row 2, so "row = ID + 1" hits the wrong row.
    seed_backlog(spreadsheet, [
        {"ID": 3, "Status": "New"}, {"ID": 2, "Status": "New"}, {"ID": 1, "Status": "New"},
    ])
    batch_update_backlog_statuses(spreadsheet, [1], "Queued")
    assert _status(spreadsheet, 1) == "Queued"
    assert _status(spreadsheet, 3) == "New"


def test_status_update_skips_unknown_ids(spreadsheet):
    seed_backlog(spreadsheet, [{"ID": 1, "Status": "New"}])
    batch_update_backlog_statuses(spreadsheet, [1, 99], "Queued")
    assert _status(spreadsheet, 1) == "Queued"
    assert len(spreadsheet.worksheet(BACKLOG_TAB).rows) == 2  # nothing written past the end


def test_find_book_row_by_link_then_title(spreadsheet):
    add_to_book_ledger(spreadsheet, "Same Title", "https://a.test", "AI")
    add_to_book_ledger(spreadsheet, "Same Title", "https://b.test", "AI")
    add_to_book_ledger(spreadsheet, "No Link", "", "AI")
    assert find_book_row(spreadsheet, "Same Title", "https://b.test") == 3
    assert find_book_row(spreadsheet, "No Link", "") == 4
    assert find_book_row(spreadsheet, "Gone", "https://gone.test") is None


def test_substack_backfill_uses_the_newest_duplicate(spreadsheet, github, github_config):
    seed_published_episode(spreadsheet, 29, "2026-10-21", "Fix the Process Map")
    seed_published_episode(spreadsheet, 29, "2026-12-05", "Train People to Break The Rules")
    update_corpus_substack_url(spreadsheet, 29, "https://x.substack.com/p/y", github_config)
    assert github.gets[0]["url"].endswith(
        "issues/2026-12-05-train-people-to-break-the-rules.md"
    )


# --- Draft entries survive a resume; Queued gets released ---------------------


def test_draft_meta_round_trip_and_cleared_with_draft(spreadsheet):
    meta = {
        "entry_ids": [3, 5],
        "section_entry_map": {"AI at Work": [3], "Learning": [5]},
        "affiliate_titles": ["Atomic Habits"],
    }
    save_draft(spreadsheet, [{"section": "Intro", "content": "Hi"}])
    save_draft_meta(spreadsheet, meta)
    assert read_draft_meta(spreadsheet) == meta

    clear_draft(spreadsheet)
    assert read_draft(spreadsheet) == []
    assert read_draft_meta(spreadsheet) == {}


def test_draft_meta_missing_tab_is_harmless(spreadsheet):
    del spreadsheet._tabs[DRAFT_META_TAB]
    save_draft_meta(spreadsheet, {"entry_ids": [1]})
    assert read_draft_meta(spreadsheet) == {}
    clear_draft(spreadsheet)  # must not raise


def test_publish_clears_draft_meta(spreadsheet):
    save_draft_meta(spreadsheet, {"entry_ids": [1]})
    publish_episode(spreadsheet, [{"section": "Intro", "content": "Hi"}], [])
    assert read_draft_meta(spreadsheet) == {}


def test_release_entries_only_touches_queued(spreadsheet):
    seed_backlog(spreadsheet, [
        {"ID": 1, "Status": "Queued"}, {"ID": 2, "Status": "Used"}, {"ID": 3, "Status": "Queued"},
    ])
    released = release_entries(spreadsheet, [1, 2])
    assert released == [1]
    assert [_status(spreadsheet, i) for i in (1, 2, 3)] == ["New", "Used", "Queued"]


def test_release_stranded_keeps_the_current_draft(spreadsheet):
    seed_backlog(spreadsheet, [
        {"ID": 10, "Status": "Queued"}, {"ID": 11, "Status": "Queued"}, {"ID": 12, "Status": "New"},
    ])
    released = release_stranded_queued(spreadsheet, keep_ids=["11"])
    assert released == [10]
    assert [_status(spreadsheet, i) for i in (10, 11, 12)] == ["New", "Queued", "New"]


# --- Text is stored as typed ------------------------------------------------


def test_reflection_starting_with_a_dash_stays_text(spreadsheet):
    add_to_backlog(spreadsheet, "", "- first point\n= not a formula", "Tech")
    ws = spreadsheet.worksheet(BACKLOG_TAB)
    assert ws.rows[-1][3] == "- first point\n= not a formula"
    assert ws.writes[-1] == "USER_ENTERED"  # still real dates and checkboxes


def test_entry_id_list_is_not_read_as_a_number(spreadsheet, monkeypatch):
    # With USER_ENTERED, "1,234" (entries 1 and 234) is parsed as 1234.
    # The value must be sent marked as text.
    seed_backlog(spreadsheet, [{"ID": 1}, {"ID": 234}])
    ws = spreadsheet.worksheet(EPISODES_TAB)
    sent = []
    original = ws.append_row
    monkeypatch.setattr(
        ws, "append_row",
        lambda row, value_input_option=None: (sent.append(row), original(row, value_input_option)),
    )
    publish_episode(spreadsheet, [{"section": "Intro", "content": "Hi"}], [1, 234])
    assert sent[0][3] == "'1,234"
    assert ws.rows[-1][3] == "1,234"


def test_draft_and_config_are_written_raw(spreadsheet):
    save_draft(spreadsheet, [{"section": "Intro", "content": "=SUM(A1)"}])
    ws = spreadsheet.worksheet(DRAFT_TAB)
    assert ws.writes[-1] == "RAW"
    assert read_draft(spreadsheet)[0]["Content"] == "=SUM(A1)"


def test_read_draft_keeps_number_like_text(spreadsheet):
    save_draft(spreadsheet, [{"section": "Year", "content": "2026"}])
    assert read_draft(spreadsheet)[0]["Content"] == "2026"


# --- Time zone ----------------------------------------------------------------


def test_timestamps_use_pacific_time_by_default(monkeypatch):
    monkeypatch.delenv("APP_TIMEZONE", raising=False)
    assert sheets.local_now().tzinfo == ZoneInfo("America/Los_Angeles")


def test_timezone_can_be_overridden(monkeypatch):
    monkeypatch.setenv("APP_TIMEZONE", "Europe/London")
    assert sheets.local_now().tzinfo == ZoneInfo("Europe/London")


def test_bad_timezone_falls_back(monkeypatch):
    monkeypatch.setenv("APP_TIMEZONE", "Not/AZone")
    assert sheets.local_now().tzinfo == ZoneInfo("America/Los_Angeles")


def test_evening_entry_gets_the_local_date(spreadsheet, monkeypatch):
    # 8:30 PM Pacific on Dec 4 is already Dec 5 in UTC.
    evening = datetime(2026, 12, 4, 20, 30, tzinfo=ZoneInfo("America/Los_Angeles"))
    monkeypatch.setattr(sheets, "local_now", lambda: evening)
    add_to_backlog(spreadsheet, "https://x.test/e", "", "Tech")
    assert spreadsheet.worksheet(BACKLOG_TAB).rows[-1][1] == "2026-12-04 20:30"


# --- Opening the sheet never creates one ----------------------------------------


class _Client:
    def __init__(self):
        self.created = []
        self.opened_by_key = []

    def open(self, name):
        raise gspread.SpreadsheetNotFound(name)

    def open_by_key(self, key):
        self.opened_by_key.append(key)
        return FakeSpreadsheet()

    def create(self, name):
        self.created.append(name)


def test_open_spreadsheet_never_creates():
    client = _Client()
    with pytest.raises(gspread.SpreadsheetNotFound):
        open_spreadsheet(client, "NerdOut")
    assert client.created == []


def test_open_spreadsheet_prefers_the_sheet_id():
    client = _Client()
    open_spreadsheet(client, "NerdOut", sheet_id="abc123")
    assert client.opened_by_key == ["abc123"]


# --- Failures are reported, not just logged ---------------------------------------


def test_corpus_failure_is_reported_to_the_caller(spreadsheet, github, github_config):
    github.put_fails = True
    warnings = []
    episode_id = publish_episode(
        spreadsheet, [{"section": "Intro", "content": "Hi"}], [],
        episode_title="T", corpus_github=github_config, warnings=warnings,
    )
    assert episode_id == 1
    assert len(warnings) == 1 and "corpus" in warnings[0]


def test_corpus_date_matches_publish_date(spreadsheet, github, github_config, monkeypatch):
    evening = datetime(2026, 12, 4, 20, 30, tzinfo=ZoneInfo("America/Los_Angeles"))
    monkeypatch.setattr(sheets, "local_now", lambda: evening)
    publish_episode(
        spreadsheet, [{"section": "Intro", "content": "Hi"}], [],
        episode_title="Late Night", corpus_github=github_config,
    )
    assert github.puts[0]["url"].endswith("issues/2026-12-04-late-night.md")
    assert spreadsheet.worksheet(EPISODES_TAB).rows[-1][1].startswith("2026-12-04")


def test_threads_partial_failure_names_the_live_segments(monkeypatch):
    calls = []

    def fake_segment(text, *, token, user_id, reply_to_id=None):
        calls.append(text)
        if len(calls) == 3:
            raise cross_post.CrossPostError("boom")
        return f"id{len(calls)}", f"https://threads.test/{len(calls)}"

    monkeypatch.setattr(cross_post, "_post_threads_segment", fake_segment)
    monkeypatch.setattr(
        cross_post, "get_threads_credentials",
        lambda: {"long_lived_token": "t", "user_id": "u"},
    )
    content = "one\n---THREAD---\ntwo\n---THREAD---\nthree"
    with pytest.raises(cross_post.CrossPostError) as exc:
        cross_post._post_to_threads_real(content)
    msg = str(exc.value)
    assert "Segments 1 to 2 of 3 are already live" in msg
    assert "https://threads.test/1" in msg


# --- Clusters ------------------------------------------------------------------------


def test_reconcile_clusters_collects_skipped_entries():
    entries = [{"ID": 1}, {"ID": 2}, {"ID": 3}, {"ID": 4}]
    clusters = [
        {"cluster_name": "A", "description": "", "entry_ids": [1, 2, 99]},
        {"cluster_name": "A", "description": "", "entry_ids": [2, 3]},
    ]
    cleaned, missing = reconcile_clusters(clusters, entries)
    assert missing == [4]
    assert [c["cluster_name"] for c in cleaned] == ["A", "A (2)", "Unclustered"]
    assert [c["entry_ids"] for c in cleaned] == [[1, 2], [3], [4]]


def test_reconcile_clusters_matches_string_ids():
    cleaned, missing = reconcile_clusters(
        [{"cluster_name": "A", "entry_ids": ["7"]}], [{"ID": 7}]
    )
    assert cleaned[0]["entry_ids"] == [7] and missing == []
