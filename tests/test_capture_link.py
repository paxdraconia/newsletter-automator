"""
The capture link: ?page=capture opens the app straight on Add Content.

The first tests check the small helpers in page_links.py. The last ones run
the whole app with Streamlit's AppTest against an in-memory sheet, so they
need no Google account and touch no live data.
"""

import sys
import textwrap
from pathlib import Path

import pytest

from constants import (
    ALL_PAGES,
    PAGE_ADD_CONTENT,
    PAGE_CLUSTER_DRAFT,
    PAGE_DASHBOARD,
    PAGE_SETTINGS,
)
from page_links import capture_url, page_from_slug, slug_for_page

REPO_ROOT = Path(__file__).resolve().parent.parent


# --- page_links helpers ------------------------------------------------------


@pytest.mark.parametrize(
    "value, page",
    [
        ("capture", PAGE_ADD_CONTENT),
        ("add", PAGE_ADD_CONTENT),
        (" Capture ", PAGE_ADD_CONTENT),
        ("dashboard", PAGE_DASHBOARD),
        ("draft", PAGE_CLUSTER_DRAFT),
        ("settings", PAGE_SETTINGS),
        (["dashboard", "capture"], PAGE_ADD_CONTENT),
    ],
)
def test_page_from_slug_names_a_page(value, page):
    assert page_from_slug(value) == page


@pytest.mark.parametrize("value", [None, "", "nope", [], 7])
def test_page_from_slug_ignores_anything_else(value):
    assert page_from_slug(value) is None


def test_every_page_has_a_slug_that_leads_back_to_it():
    for page in ALL_PAGES:
        assert page_from_slug(slug_for_page(page)) == page
    assert slug_for_page(PAGE_ADD_CONTENT) == "capture"


@pytest.mark.parametrize(
    "current, expected",
    [
        ("https://nerdout.streamlit.app/", "https://nerdout.streamlit.app/?page=capture"),
        ("https://nerdout.streamlit.app/?page=settings", "https://nerdout.streamlit.app/?page=capture"),
        ("https://nerdout.streamlit.app/~/+/?page=settings#top", "https://nerdout.streamlit.app/?page=capture"),
        ("http://localhost:8501", "http://localhost:8501/?page=capture"),
    ],
)
def test_capture_url_from_the_current_address(current, expected):
    assert capture_url(current) == expected


@pytest.mark.parametrize("current", [None, "", "not a url"])
def test_capture_url_without_an_address(current):
    assert capture_url(current) is None


# --- The whole app, with a fake sheet ---------------------------------------

_WRAPPER = textwrap.dedent(
    """
    import sys
    sys.path.insert(0, {root!r})
    sys.path.insert(0, {tests!r})
    import config, sheets
    from conftest import FakeSpreadsheet, FakeWorksheet

    _sheet = FakeSpreadsheet()
    _sheet._tabs[sheets.CONFIG_TAB] = FakeWorksheet(sheets.CONFIG_HEADERS)
    _sheet.id = "fake-sheet"
    config.get_gspread_client = lambda: object()
    config.get_sheet_id = lambda name: None
    sheets.list_publications = lambda client: ["NerdOut"]
    sheets.open_spreadsheet = lambda client, name, sheet_id=None: _sheet
    sheets.ensure_tabs = lambda spreadsheet: None

    with open({app!r}, encoding="utf-8") as f:
        exec(compile(f.read(), {app!r}, "exec"), {{"__name__": "__main__", "__file__": {app!r}}})
    """
)


@pytest.fixture
def app_test(tmp_path):
    streamlit_testing = pytest.importorskip("streamlit.testing.v1")
    wrapper = tmp_path / "run_app.py"
    wrapper.write_text(
        _WRAPPER.format(
            root=str(REPO_ROOT),
            tests=str(REPO_ROOT / "tests"),
            app=str(REPO_ROOT / "app.py"),
        ),
        encoding="utf-8",
    )
    return streamlit_testing.AppTest.from_file(str(wrapper), default_timeout=30)


def _headers(at):
    return [h.value for h in at.header]


def test_capture_link_opens_add_content(app_test):
    app_test.query_params["page"] = "capture"
    app_test.run()
    assert not app_test.exception
    assert app_test.sidebar.radio[0].value == PAGE_ADD_CONTENT
    assert _headers(app_test) == ["Add Content"]
    assert [t.label for t in app_test.text_area] == ["Reflection"]
    assert app_test.text_input(key="ingest_url").label == "URL"
    assert len(app_test.get("audio_input")) == 1


def test_no_page_in_the_address_still_opens_the_dashboard(app_test):
    app_test.run()
    assert not app_test.exception
    assert app_test.sidebar.radio[0].value == PAGE_DASHBOARD
    assert app_test.query_params["page"] in ("dashboard", ["dashboard"])


def test_an_unknown_page_falls_back_to_the_dashboard(app_test):
    app_test.query_params["page"] = "somewhere"
    app_test.run()
    assert not app_test.exception
    assert app_test.sidebar.radio[0].value == PAGE_DASHBOARD


def test_sidebar_still_moves_between_pages_after_a_capture_link(app_test):
    app_test.query_params["page"] = "capture"
    app_test.run()
    app_test.sidebar.radio[0].set_value(PAGE_SETTINGS).run()
    assert not app_test.exception
    assert app_test.sidebar.radio[0].value == PAGE_SETTINGS
    assert app_test.query_params["page"] in ("settings", ["settings"])
    assert "Capture Link" in [s.value for s in app_test.subheader]


def test_capture_page_saves_a_reflection(app_test):
    app_test.query_params["page"] = "capture"
    app_test.run()
    app_test.text_input(key="ingest_url").input("https://example.com/piece")
    app_test.text_area(key="ingest_reflection").input("My own thought first.")
    app_test.button[0].click().run()
    assert not app_test.exception
    assert any("Added" in s.value or "added" in s.value for s in app_test.success)
    assert app_test.text_area(key="ingest_reflection").value == ""
