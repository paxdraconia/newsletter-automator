"""
app.py - Main Streamlit application for the Newsletter Automator.

This is the entry point. Run it with: streamlit run app.py

How Streamlit works (important for understanding this code):
- Streamlit re-runs this ENTIRE file from top to bottom every time you
  interact with any widget (click a button, change a dropdown, etc.)
- That's why we use caching (@st.cache_resource, @st.cache_data) to avoid
  re-doing expensive work (like authenticating with Google) on every rerun.
- st.session_state persists values across reruns (like a global variable
  that survives page refreshes).
"""

import json
import os
import streamlit as st
import pandas as pd
from config import (
    get_gspread_client,
    get_corpus_github_config,
    get_credentials_diagnostics,
    get_sheet_id,
    DEFAULT_PUBLICATION,
)
from constants import (
    APP_TITLE,
    DEFAULT_CATEGORIES,
    VALID_STATUSES,
    ALL_PAGES,
    PAGE_DASHBOARD,
    PAGE_ADD_CONTENT,
    PAGE_CLUSTER_DRAFT,
    PAGE_SETTINGS,
    SECTION_CLOSING,
    SECTION_FOOTER,
    SECTION_AFFILIATE,
    SK_CLUSTERS,
    SK_CLUSTER_ENTRIES,
    SK_SELECTED_CLUSTERS,
    SK_DRAFT_SECTIONS,
    SK_SECTION_ENTRY_MAP,
    SK_DRAFT_ENTRIES_LOOKUP,
    SK_DRAFT_ENTRY_IDS,
    SK_SHOW_PREVIEW,
    SK_CONFIRM_PUBLISH,
    SK_AFFILIATE_SUGGESTIONS,
    SK_AFFILIATE_BOOK_TITLES,
    SK_JUST_PUBLISHED,
    SK_DRAFT_CLUSTERS,
    SK_CLUSTER_MISSING,
    SK_DRAFT_VERSION,
    SK_CLUSTER_RUN,
    SK_AFFILIATE_RUN,
    SK_DRAFT_REMINDERS,
    SK_DRAFT_TITLES,
    DRAFT_SESSION_KEYS,
)
from item_types import (
    ITEM_TYPES, TYPE_ARTICLE, TYPE_LABELS, TYPE_RESEARCH,
    describe_counts, infer_type, type_counts, with_types,
)
from page_links import PAGE_PARAM, capture_url, page_from_slug, slug_for_page
from draft_format import (
    build_draft, entry_label, entry_link, fallback_title, format_affiliate,
    join_sections, md_escape, summary_hook,
)

# Navigation intent key — set by buttons to navigate on the next render
_SK_NAVIGATE_TO = "_navigate_to"

# Add Content boxes. Streamlit drops a widget's value when you switch pages,
# so these are copied back into session state on every run (see below) and a
# half-written reflection survives a trip to another page.
_SK_INGEST_URL = "ingest_url"
_SK_INGEST_REFLECTION = "ingest_reflection"
_SK_INGEST_CATEGORY = "ingest_category"
_SK_INGEST_RESEARCH = "ingest_needs_research"
_SK_INGEST_TYPE = "ingest_type"
_SK_INGEST_MIC_RUN = "ingest_mic_run"
_SK_INGEST_FLASH = "ingest_flash"
_INGEST_PERSISTED_KEYS = (
    _SK_INGEST_URL, _SK_INGEST_REFLECTION, _SK_INGEST_CATEGORY, _SK_INGEST_RESEARCH,
    _SK_INGEST_TYPE,
)

# Starter books loaded from an optional JSON file (gitignored — personal data).
# See starter_books.json.template for the expected format.
_STARTER_BOOKS_PATH = os.path.join(os.path.dirname(__file__), "starter_books.json")
if os.path.exists(_STARTER_BOOKS_PATH):
    with open(_STARTER_BOOKS_PATH, encoding="utf-8") as _f:
        STARTER_BOOKS = json.load(_f)
else:
    STARTER_BOOKS = []
import gspread
from sheets import (
    get_or_create_spreadsheet,
    open_spreadsheet,
    release_entries,
    release_stranded_queued,
    archive_entries,
    add_backlog_entry,
    save_draft_meta,
    read_draft_meta,
    find_book_row,
    ensure_tabs,
    read_backlog,
    add_to_backlog,
    list_publications,
    save_draft,
    read_draft,
    clear_draft,
    batch_update_backlog_statuses,
    update_backlog_types,
    diff_backlog_edits,
    read_config,
    save_config,
    publish_episode,
    compute_fallback_title,
    update_corpus_substack_url,
    read_published_episodes,
    read_book_ledger,
    add_to_book_ledger,
    update_book_ledger_entry,
    delete_book_ledger_entry,
)

# --- Page Configuration ---
# This MUST be the first Streamlit command in the file.
st.set_page_config(
    page_title=APP_TITLE,
    page_icon="📰",
    layout="wide",
)


# --- Cached Data Loading ---
# The underscore prefix (_spreadsheet) tells Streamlit "don't try to hash this
# parameter" — gspread objects can't be hashed. We pass spreadsheet_id as the
# actual cache key instead.
@st.cache_data(ttl=30)
def load_backlog(_spreadsheet, spreadsheet_id):
    """Load backlog data with a 30-second cache to avoid hitting the API too often."""
    return read_backlog(_spreadsheet)


@st.cache_data(ttl=60)
def load_publications(_client, _client_id="default"):
    """Cache publication list for 60 seconds — avoids re-listing spreadsheets on every rerun."""
    return list_publications(_client)


@st.cache_data(ttl=60)
def load_config(_spreadsheet, spreadsheet_id):
    """Cache config for 60 seconds — categories and settings rarely change mid-session."""
    return read_config(_spreadsheet)


@st.cache_data(ttl=30)
def load_book_ledger(_spreadsheet, spreadsheet_id):
    """Cache book ledger for 30 seconds — same pattern as load_backlog."""
    return read_book_ledger(_spreadsheet)


@st.cache_resource(ttl=3000)
def open_publication_cached(_client, publication_name, sheet_id):
    """
    Opens the publication's sheet once and reuses it, instead of searching
    Drive for it on every click. Never creates a sheet.
    """
    return open_spreadsheet(_client, publication_name, sheet_id)


@st.cache_resource(ttl=300)
def ensure_tabs_cached(_spreadsheet, spreadsheet_id):
    """Ensure tabs exist, cached for 5 minutes. Tabs only need creating once."""
    ensure_tabs(_spreadsheet)
    return True  # cache_resource needs a return value


# --- Authentication ---
# This runs once and is cached. If it fails, config.py shows an error and stops.
client = get_gspread_client()

# --- Navigation Intent ---
for _k in _INGEST_PERSISTED_KEYS:
    if _k in st.session_state:
        st.session_state[_k] = st.session_state[_k]

# Buttons can't directly modify page_nav (the widget key), but they can set
# _navigate_to. We check it here and apply it to page_nav before rendering the sidebar.
if _SK_NAVIGATE_TO in st.session_state:
    st.session_state["page_nav"] = st.session_state.pop(_SK_NAVIGATE_TO)

# --- Sidebar ---
st.sidebar.title(APP_TITLE)

# Publication selector
# First, discover what publications exist (sheets ending in _DB)
available_publications = load_publications(client)

# If no publications exist yet, start with the default
if not available_publications:
    available_publications = [DEFAULT_PUBLICATION]

selected_pub = st.sidebar.selectbox(
    "Publication",
    options=available_publications,
    index=0,
    help="Each publication has its own Google Sheet database.",
)

# Page navigation. Bound via key="page_nav" so other flows can navigate
# programmatically: a button sets _navigate_to and reruns.
# A link can name the page to open on, as in ?page=capture (see
# page_links.py). It's read only when a visit starts, so the sidebar
# works as usual after that.
if "page_nav" not in st.session_state:
    st.session_state["page_nav"] = (
        page_from_slug(st.query_params.get_all(PAGE_PARAM)) or ALL_PAGES[0]
    )

page = st.sidebar.radio(
    "Navigate",
    options=ALL_PAGES,
    key="page_nav",
)

# The address bar follows the page you're on, so a refresh keeps you there
# and the address can be bookmarked from any page.
_page_slug = slug_for_page(page)
if _page_slug and st.query_params.get(PAGE_PARAM) != _page_slug:
    st.query_params[PAGE_PARAM] = _page_slug

# Manage Publications (expandable section in sidebar)
with st.sidebar.expander("Manage Publications"):
    new_pub_name = st.text_input(
        "New Publication Name",
        placeholder="e.g., TechDigest",
        help="Letters, numbers, and underscores only.",
    )
    if st.button("Create Publication"):
        if new_pub_name:
            # Clean the name: remove spaces, keep alphanumeric + underscore
            clean_name = "".join(
                c if c.isalnum() or c == "_" else "" for c in new_pub_name
            )
            if clean_name:
                ensure_tabs(get_or_create_spreadsheet(client, clean_name))
                st.sidebar.success(f"Created '{clean_name}_DB'!")
                # Clear caches so the dropdown refreshes
                st.cache_data.clear()
                st.rerun()
            else:
                st.sidebar.error("Name must contain letters or numbers.")
        else:
            st.sidebar.error("Please enter a name.")


# --- Initialize the selected publication's sheet ---
# Wrapped in try/except: if the Google auth token has expired (happens after ~1 hour),
# the first API call will fail. We catch that, clear the cached client so it
# re-authenticates, and retry once. This makes the app self-healing.
#
# This never creates a sheet. If the sheet can't be found (not shared with the
# service account, renamed, or a wrong ID), the app stops with a message
# instead of quietly starting a new empty database.
_sheet_id = get_sheet_id(selected_pub)


def _open_selected_publication():
    sheet = open_publication_cached(client, selected_pub, _sheet_id)
    ensure_tabs_cached(sheet, sheet.id)
    return sheet


try:
    try:
        spreadsheet = _open_selected_publication()
    except gspread.SpreadsheetNotFound:
        raise
    except Exception:
        st.cache_resource.clear()
        client = get_gspread_client()
        spreadsheet = _open_selected_publication()
except gspread.SpreadsheetNotFound:
    where = f"with ID {_sheet_id}" if _sheet_id else f"named '{selected_pub}_DB'"
    st.error(
        f"Couldn't find the Google Sheet {where}. Check that it exists and is "
        "shared with the service account's email address. Nothing was created."
    )
    st.stop()


# --- Page: Add Content ---
def render_ingest_form():
    """The manual content ingest form — paste a URL and/or your reflection."""
    st.header("Add Content")
    st.caption(
        "Paste a URL and/or your reflection to add it to the backlog. "
        "URL is optional — you can submit a reflection-only entry."
    )

    # Load categories from config (custom categories managed in Settings)
    # Uses cached version to avoid API calls on every rerun
    config = load_config(spreadsheet, spreadsheet.id)
    cat_json = config.get("categories", "")
    categories = json.loads(cat_json) if cat_json else DEFAULT_CATEGORIES

    # No st.form here: a form holds every input until it's submitted, so a
    # recording couldn't land in the Reflection box for editing first. A
    # text box only reruns the page when you click out of it, not per key.
    flash = st.session_state.pop(_SK_INGEST_FLASH, None)
    if flash:
        getattr(st, flash[0])(flash[1])

    st.text_input(
        "URL",
        key=_SK_INGEST_URL,
        placeholder="https://example.com/interesting-article",
        help="Optional. Leave blank for reflection-only entries.",
    )
    st.text_area(
        "Reflection",
        key=_SK_INGEST_REFLECTION,
        placeholder="Why is this interesting? Key takeaways, your thoughts...",
        height=150,
    )
    # The mic sits right under the box. Each recording is typed out and
    # added to the end of what's already in the box, then the recorder
    # resets for the next one.
    st.audio_input(
        "Or say it: record, and the words are added to the box above",
        key=f"ingest_mic_{st.session_state.get(_SK_INGEST_MIC_RUN, 0)}",
        on_change=_transcribe_into_reflection,
    )
    if st.session_state.get(_SK_INGEST_CATEGORY) not in categories:
        st.session_state.pop(_SK_INGEST_CATEGORY, None)
    st.selectbox("Category", options=categories, key=_SK_INGEST_CATEGORY)
    st.selectbox(
        "What is it?",
        options=[""] + list(ITEM_TYPES),
        format_func=_type_option_label,
        key=_SK_INGEST_TYPE,
        help="Cluster & Draft builds each episode around an episode idea. "
        "Leave it on guess and the app works it out from the link and "
        "your words. You can change it later on the Dashboard.",
    )
    st.checkbox(
        "I need to research this",
        key=_SK_INGEST_RESEARCH,
        help="Flags this entry for the research agent. Independent of "
        "whether a URL is present.",
    )
    st.button("Add to Backlog", type="primary", on_click=_submit_ingest)


def _type_option_label(value):
    """Selectbox label for an item type; "" means let the app guess."""
    return TYPE_LABELS.get(value, value) if value else "Let the app guess"


def _transcribe_into_reflection():
    """on_change for the Add Content mic."""
    _transcribe_into(
        "ingest_mic", _SK_INGEST_MIC_RUN, _SK_INGEST_REFLECTION, _SK_INGEST_FLASH
    )


def _transcribe_into(mic_prefix, run_key, text_key, flash_key):
    """
    on_change for a mic: transcribe, append to the text box at text_key.

    The recorder's key is f"{mic_prefix}_{run}". Bumping the run after a
    good recording gives a fresh recorder for the next clip.
    """
    run = st.session_state.get(run_key, 0)
    audio = st.session_state.get(f"{mic_prefix}_{run}")
    if audio is None:
        return  # recording cleared
    from gemini import transcribe_audio
    text, error = transcribe_audio(audio.getvalue(), audio.type or "audio/wav")
    if text:
        current = (st.session_state.get(text_key) or "").rstrip()
        st.session_state[text_key] = f"{current}\n\n{text}" if current else text
        st.session_state[run_key] = run + 1
    elif error:
        st.session_state[flash_key] = (
            "error", f"Couldn't type out the recording: {error}"
        )
    elif text is None:
        st.session_state[flash_key] = (
            "error", "Gemini isn't set up (no API key), so recordings can't be typed out."
        )
    else:
        st.session_state[flash_key] = (
            "warning", "Gemini didn't hear any words in that recording."
        )


def _submit_ingest():
    """on_click for Add to Backlog. Runs before the page redraws, so it can
    clear the boxes after a successful save."""
    url_clean = (st.session_state.get(_SK_INGEST_URL) or "").strip()
    reflection_clean = (st.session_state.get(_SK_INGEST_REFLECTION) or "").strip()

    # Must provide at least a URL or a reflection
    if not url_clean and not reflection_clean:
        st.session_state[_SK_INGEST_FLASH] = (
            "error", "Please enter a URL, a reflection, or both."
        )
        return
    if url_clean and not url_clean.startswith(("http://", "https://")):
        st.session_state[_SK_INGEST_FLASH] = (
            "error", "URL must start with http:// or https://"
        )
        return

    success, message = add_to_backlog(
        spreadsheet, url_clean, reflection_clean,
        st.session_state.get(_SK_INGEST_CATEGORY),
        needs_research=bool(st.session_state.get(_SK_INGEST_RESEARCH)),
        entry_type=st.session_state.get(_SK_INGEST_TYPE) or "",
    )
    if success:
        if url_clean and not reflection_clean:
            message += " Tip: adding a reflection helps you remember why you saved this!"
        st.session_state[_SK_INGEST_FLASH] = ("success", message)
        st.session_state[_SK_INGEST_URL] = ""
        st.session_state[_SK_INGEST_REFLECTION] = ""
        st.session_state[_SK_INGEST_RESEARCH] = False
        st.session_state[_SK_INGEST_TYPE] = ""
        st.session_state[_SK_INGEST_MIC_RUN] = (
            st.session_state.get(_SK_INGEST_MIC_RUN, 0) + 1
        )
        # Clear the cache so the dashboard shows the new entry immediately
        st.cache_data.clear()
    else:
        st.session_state[_SK_INGEST_FLASH] = ("warning", message)


# --- Page: Dashboard ---
def render_dashboard():
    """The main dashboard with inline status editing via st.data_editor."""
    st.header(f"Dashboard: {selected_pub}")

    # Load data (cached for 30 seconds to avoid hammering the API)
    backlog_data = load_backlog(spreadsheet, spreadsheet.id)

    if not backlog_data:
        st.info(
            "No entries in the backlog yet. "
            "Go to **Add Content** in the sidebar to get started!"
        )
        return

    # Convert to a pandas DataFrame for easy filtering and display.
    # Type shows what Cluster & Draft treats each row as: the Type cell if
    # you set one, otherwise the app's guess. Changing it here saves it.
    df = pd.DataFrame(with_types(backlog_data))

    # --- Filters ---
    col1, col2 = st.columns(2)

    with col1:
        all_statuses = df["Status"].unique().tolist()
        status_filter = st.multiselect(
            "Filter by Status",
            options=all_statuses,
            default=all_statuses,
        )

    with col2:
        all_categories = df["Category"].unique().tolist()
        category_filter = st.multiselect(
            "Filter by Category",
            options=all_categories,
            default=all_categories,
        )

    # Apply filters
    filtered_df = df[
        (df["Status"].isin(status_filter)) & (df["Category"].isin(category_filter))
    ]

    # --- Metrics ---
    met1, met2, met3 = st.columns(3)
    met1.metric("Total Entries", len(df))
    met2.metric("Showing", len(filtered_df))
    met3.metric("New", len(df[df["Status"] == "New"]))

    _render_stranded_queued(df)

    # --- Valid statuses for the dropdown ---
    valid_statuses = VALID_STATUSES

    # --- Editable Data Table ---
    # st.data_editor replaces the old st.dataframe + separate status form.
    # Every column except Status and Type is locked: only those are saved, so
    # an edit anywhere else would look saved and silently vanish.
    # The editor's key includes the filters, so changing a filter starts a
    # fresh edit session. (Edits are tracked by row position, and a pending
    # edit would otherwise land on whichever entry moved into that position.)
    editor_key = "backlog_editor_" + str(abs(hash(
        (tuple(sorted(map(str, status_filter))), tuple(sorted(map(str, category_filter))))
    )))
    # Summary sits next to Category, so ideas with no URL or a short
    # Reflection (book gap rows, for example) show their hook, not just
    # their Category. It used to be the last column, off screen.
    leading = ["ID", "Date", "Category", "Type", "Summary", "Status"]
    column_order = [c for c in leading if c in filtered_df.columns] + [
        c for c in filtered_df.columns if c not in leading
    ]
    edited_df = st.data_editor(
        filtered_df,
        key=editor_key,
        width="stretch",
        hide_index=True,
        column_order=column_order,
        disabled=[c for c in filtered_df.columns if c not in ("Status", "Type")],
        column_config={
            "Summary": st.column_config.TextColumn(
                "Summary", width="large",
                help="What the idea is. Open a cell to read all of it.",
            ),
            "URL": st.column_config.LinkColumn("URL"),
            "ID": st.column_config.NumberColumn("ID", width="small"),
            "Date": st.column_config.TextColumn("Date", width="medium"),
            "Reflection": st.column_config.TextColumn("Reflection", width="large"),
            "Status": st.column_config.SelectboxColumn(
                "Status",
                options=valid_statuses,
                required=True,
                help="Click to change the status of this entry.",
            ),
            "Type": st.column_config.SelectboxColumn(
                "Type",
                options=list(ITEM_TYPES),
                required=True,
                width="small",
                help="What Cluster & Draft treats this as. Each episode is "
                "built around an Idea. Change a wrong guess here.",
            ),
        },
        num_rows="fixed",
    )

    # --- Detect and Save Edits ---
    # Compare the edited table with what was shown, row by row, and save each
    # changed Status and Type against its entry ID (not its row position).
    if st.button("Save Changes", type="primary"):
        changes_by_status, type_changes = diff_backlog_edits(
            filtered_df.to_dict("records"), edited_df.to_dict("records")
        )

        if not changes_by_status and not type_changes:
            st.info("No changes to save.")
        else:
            save_count = 0
            for new_status, entry_ids in changes_by_status.items():
                batch_update_backlog_statuses(spreadsheet, entry_ids, new_status)
                save_count += len(entry_ids)
            if type_changes:
                saved = update_backlog_types(spreadsheet, type_changes)
                if len(saved) < len(type_changes):
                    st.warning(
                        "Some types weren't saved: the sheet has no Type column. "
                        "Reload the app to add it, then try again."
                    )
                save_count += len(saved)

            st.success(f"Updated {save_count} entry(ies)!")
            st.cache_data.clear()
            st.session_state.pop(editor_key, None)
            st.rerun()


def _current_draft_entry_ids():
    """Entry IDs in the draft in progress, from this session or Draft_Meta."""
    ids = list(st.session_state.get(SK_DRAFT_ENTRY_IDS) or [])
    if not ids:
        ids = list(read_draft_meta(spreadsheet).get("entry_ids") or [])
    return ids


def _render_stranded_queued(df):
    """
    Offers to put Queued entries back to New when no draft is using them.

    Entries flip to Queued when a draft is generated. Before this fix,
    clearing or regenerating a draft left them Queued forever, hidden from
    clustering. Clearing and regenerating now release them automatically;
    this button cleans up the ones stranded earlier.
    """
    queued = df[df["Status"] == "Queued"]
    if queued.empty:
        return
    in_draft = {str(i) for i in _current_draft_entry_ids()}
    stranded = [str(i) for i in queued["ID"].tolist() if str(i) not in in_draft]
    if not stranded:
        return
    with st.expander(f"{len(stranded)} Queued entries aren't in any draft"):
        st.write(
            "These are marked Queued but aren't part of the current draft, "
            "so clustering skips them. Releasing sets them back to New. "
            f"IDs: {', '.join(stranded)}"
        )
        if st.button("Release to New", key="release_stranded_queued"):
            released = release_stranded_queued(spreadsheet, keep_ids=in_draft)
            st.success(f"Released {len(released)} entries back to New.")
            st.cache_data.clear()
            st.rerun()


# --- Page: Cluster & Draft (helper functions) ---

def _set_entry_boxes(cluster_key, entry_keys):
    """on_change for a cluster checkbox: copy its value to its article boxes."""
    value = bool(st.session_state.get(cluster_key))
    for key in entry_keys:
        st.session_state[key] = value


def _draft_widget_key(index):
    """Widget key for one draft text box, tied to the current draft version."""
    return f"draft_section_{st.session_state.get(SK_DRAFT_VERSION, 0)}_{index}"


def _set_draft_sections(sections):
    """
    Replaces the whole draft (new draft, resumed draft, affiliate insert).

    Bumping the version gives every text box a new key, so the boxes show the
    new text. Before this, a regenerated draft kept showing the old, edited
    text because a keyed text_area ignores a new value= once it exists.
    """
    st.session_state[SK_DRAFT_VERSION] = st.session_state.get(SK_DRAFT_VERSION, 0) + 1
    st.session_state[SK_DRAFT_SECTIONS] = [
        {"section": s["section"], "content": s["content"]} for s in sections
    ]


def _current_sections():
    """The draft as currently shown, including edits not yet autosaved."""
    return [
        {
            "section": s["section"],
            "content": st.session_state.get(_draft_widget_key(i), s["content"]),
        }
        for i, s in enumerate(st.session_state.get(SK_DRAFT_SECTIONS) or [])
    ]


def _draft_meta_from_session():
    return {
        "entry_ids": list(st.session_state.get(SK_DRAFT_ENTRY_IDS) or []),
        "section_entry_map": dict(st.session_state.get(SK_SECTION_ENTRY_MAP) or {}),
        "affiliate_titles": list(st.session_state.get(SK_AFFILIATE_BOOK_TITLES) or []),
        "clusters": list(st.session_state.get(SK_DRAFT_CLUSTERS) or []),
        "reminders": dict(st.session_state.get(SK_DRAFT_REMINDERS) or {}),
        "titles": dict(st.session_state.get(SK_DRAFT_TITLES) or {}),
    }


def _persist_draft(sections):
    """Saves the draft text and its entry list, so it can be resumed anywhere."""
    save_draft(spreadsheet, sections)
    save_draft_meta(spreadsheet, _draft_meta_from_session())


def _restore_draft_from_sheet(backlog_data):
    """
    Loads a saved draft, with the entries it was built from.

    Before Draft_Meta existed only the text came back, so a draft resumed on
    another device (or after a reload) published with no entries attached:
    nothing was marked Used and they stayed Queued forever.
    """
    existing_draft = read_draft(spreadsheet)
    if not existing_draft:
        return
    _set_draft_sections([
        {"section": row["Section"], "content": row["Content"]}
        for row in existing_draft
    ])
    meta = read_draft_meta(spreadsheet)
    entry_ids = list(meta.get("entry_ids") or [])
    st.session_state[SK_DRAFT_ENTRY_IDS] = entry_ids
    st.session_state[SK_SECTION_ENTRY_MAP] = dict(meta.get("section_entry_map") or {})
    st.session_state[SK_AFFILIATE_BOOK_TITLES] = list(meta.get("affiliate_titles") or [])
    st.session_state[SK_DRAFT_CLUSTERS] = list(meta.get("clusters") or [])
    st.session_state[SK_DRAFT_REMINDERS] = dict(meta.get("reminders") or {})
    st.session_state[SK_DRAFT_TITLES] = dict(meta.get("titles") or {})
    wanted = {str(i) for i in entry_ids}
    st.session_state[SK_DRAFT_ENTRIES_LOOKUP] = {
        e["ID"]: e for e in backlog_data if str(e.get("ID")) in wanted
    }


# Cluster & Draft: the "add a link" box and the won't-use action.
_SK_CD_URL = "cd_add_url"
_SK_CD_REFLECTION = "cd_add_reflection"
_SK_CD_TYPE = "cd_add_type"
_SK_CD_CATEGORY = "cd_add_category"
_SK_CD_TARGET = "cd_add_target"
_SK_CD_MIC_RUN = "cd_add_mic_run"
_SK_CD_FLASH = "cd_flash"
_NEXT_RUN = -1   # "Put it in" choice for "the next clustering run"


def _categories():
    config = load_config(spreadsheet, spreadsheet.id)
    cat_json = config.get("categories", "")
    return json.loads(cat_json) if cat_json else DEFAULT_CATEGORIES


def _entry_box_key(run, cluster_index, entry_id):
    return f"entry_checkbox_{run}_{cluster_index}_{entry_id}"


def _submit_cluster_add():
    """on_click for "Add it" in the Cluster & Draft add box."""
    url = (st.session_state.get(_SK_CD_URL) or "").strip()
    reflection = (st.session_state.get(_SK_CD_REFLECTION) or "").strip()
    item_type = st.session_state.get(_SK_CD_TYPE) or TYPE_ARTICLE
    if not url and not reflection:
        st.session_state[_SK_CD_FLASH] = (
            "error", "Please enter a link, a reflection, or both."
        )
        return
    if url and not url.startswith(("http://", "https://")):
        st.session_state[_SK_CD_FLASH] = (
            "error", "The link must start with http:// or https://"
        )
        return

    success, message, entry = add_backlog_entry(
        spreadsheet, url, reflection, st.session_state.get(_SK_CD_CATEGORY),
        needs_research=(item_type == TYPE_RESEARCH), entry_type=item_type,
    )
    if not success:
        st.session_state[_SK_CD_FLASH] = ("warning", message)
        return

    entry["Type"] = item_type
    target = st.session_state.get(_SK_CD_TARGET, _NEXT_RUN)
    clusters = st.session_state.get(SK_CLUSTERS) or []
    if target is not None and 0 <= target < len(clusters):
        # Into the cluster he's working on, ticked, so it's in the draft.
        clusters[target]["entry_ids"].append(entry["ID"])
        st.session_state[SK_CLUSTER_ENTRIES] = (
            list(st.session_state.get(SK_CLUSTER_ENTRIES) or []) + [entry]
        )
        run = st.session_state.get(SK_CLUSTER_RUN, 0)
        st.session_state[_entry_box_key(run, target, entry["ID"])] = True
        message += f", in {clusters[target]['cluster_name']}."
    else:
        message += ". It'll be in the next clustering run."
    st.session_state[_SK_CD_FLASH] = ("success", message)
    st.session_state[_SK_CD_URL] = ""
    st.session_state[_SK_CD_REFLECTION] = ""
    st.session_state[_SK_CD_MIC_RUN] = st.session_state.get(_SK_CD_MIC_RUN, 0) + 1
    st.cache_data.clear()


def _transcribe_into_cluster_add():
    _transcribe_into("cd_add_mic", _SK_CD_MIC_RUN, _SK_CD_REFLECTION, _SK_CD_FLASH)


def _render_add_link_box():
    """A small capture box on Cluster & Draft, for links found mid-draft."""
    clusters = st.session_state.get(SK_CLUSTERS) or []
    with st.expander("Add a link or note you just found"):
        st.text_input(
            "Link", key=_SK_CD_URL, placeholder="https://...",
            help="Optional. Leave blank for a note, idea or story.",
        )
        st.text_area(
            "Reflection", key=_SK_CD_REFLECTION, height=100,
            placeholder="Why it's worth using...",
        )
        st.audio_input(
            "Or say it: record, and the words are added to the box above",
            key=f"cd_add_mic_{st.session_state.get(_SK_CD_MIC_RUN, 0)}",
            on_change=_transcribe_into_cluster_add,
        )
        col1, col2 = st.columns(2)
        with col1:
            st.selectbox(
                "What is it?", options=ITEM_TYPES, index=ITEM_TYPES.index(TYPE_ARTICLE),
                format_func=lambda t: TYPE_LABELS[t], key=_SK_CD_TYPE,
            )
        with col2:
            categories = _categories()
            if st.session_state.get(_SK_CD_CATEGORY) not in categories:
                st.session_state.pop(_SK_CD_CATEGORY, None)
            st.selectbox("Category", options=categories, key=_SK_CD_CATEGORY)
        options = [_NEXT_RUN] + list(range(len(clusters)))
        if st.session_state.get(_SK_CD_TARGET) not in options:
            st.session_state.pop(_SK_CD_TARGET, None)
        st.selectbox(
            "Put it in",
            options=options,
            format_func=lambda i: (
                "The next clustering run" if i == _NEXT_RUN
                else clusters[i]["cluster_name"]
            ),
            key=_SK_CD_TARGET,
        )
        st.button("Add it", type="primary", on_click=_submit_cluster_add)


def _set_aside(entry_id, reason_key):
    """on_click for "Set it aside": archive the entry and drop it from view."""
    reason = st.session_state.get(reason_key) or ""
    archived = archive_entries(spreadsheet, [entry_id], reason)
    if not archived:
        st.session_state[_SK_CD_FLASH] = (
            "error", f"Couldn't find entry #{entry_id} in the sheet."
        )
        return
    key = str(entry_id)
    st.session_state[SK_CLUSTERS] = [
        dict(c, entry_ids=[e for e in c["entry_ids"] if str(e) != key])
        for c in st.session_state.get(SK_CLUSTERS) or []
    ]
    st.session_state[SK_CLUSTER_MISSING] = [
        e for e in st.session_state.get(SK_CLUSTER_MISSING) or [] if str(e) != key
    ]
    st.session_state[SK_CLUSTER_ENTRIES] = [
        e for e in st.session_state.get(SK_CLUSTER_ENTRIES) or [] if str(e["ID"]) != key
    ]
    st.session_state[_SK_CD_FLASH] = (
        "success",
        f"Set aside entry #{entry_id}. It's Archived now, so clustering skips "
        "it. To bring it back, set it to New on the Dashboard.",
    )
    st.cache_data.clear()


def _render_entry(entry, run, cluster_index, is_anchor):
    """One item in a cluster: tick box, link, reflection, won't-use."""
    entry_id = entry["ID"]
    item_type = infer_type(entry)
    # Labelled by the Summary's opening sentence (the idea's hook), else
    # the site, else the reflection. Its type comes first.
    category = md_escape(entry.get("Category") or "N/A")
    label = md_escape(entry_label(entry))
    prefix = "**Episode idea:**" if is_anchor else f"*{TYPE_LABELS[item_type]}:*"
    checked = st.checkbox(
        f"{prefix} {label}  ({category})",
        key=_entry_box_key(run, cluster_index, entry_id),
    )
    link = entry_link(entry)
    if link:
        st.caption(link)
    reflection = str(entry.get("Reflection") or "").strip()
    if reflection:
        st.caption(md_escape(reflection))
    with st.popover("Won't use"):
        reason_key = f"wont_use_reason_{run}_{entry_id}"
        st.text_input(
            "Why? (optional, saved with the entry)", key=reason_key,
            placeholder="Duplicate, didn't hold up on a reread...",
        )
        st.button(
            "Set it aside", key=f"wont_use_{run}_{entry_id}",
            on_click=_set_aside, args=(entry_id, reason_key),
        )
    return checked


def _render_clustering_step(backlog_data):
    """Steps 1-2: Run Gemini clustering and display the episode clusters."""
    df = pd.DataFrame(backlog_data)

    # Filter to only New and Reviewed entries (ready for clustering)
    clusterizable = df[df["Status"].isin(["New", "Reviewed"])]

    flash = st.session_state.pop(_SK_CD_FLASH, None)
    if flash:
        getattr(st, flash[0])(flash[1])

    if clusterizable.empty:
        st.info(
            "No entries with status 'New' or 'Reviewed' to cluster. "
            "Update entry statuses on the Dashboard first."
        )
    else:
        records = clusterizable.to_dict("records")
        st.write(
            f"**{len(clusterizable)} items** ready: "
            f"{describe_counts(type_counts(records))}."
        )

        if st.button("Cluster Links", type="primary"):
            with st.spinner("Asking Gemini to build episodes around your ideas..."):
                from gemini import cluster_entries

                entries_for_clustering = with_types(records)
                clusters, error = cluster_entries(entries_for_clustering)

                if clusters is None:
                    msg = "Clustering failed."
                    if error:
                        msg += f"\n\n**Error:** `{error}`"
                    else:
                        msg += (
                            " Check that your Gemini API key is configured "
                            "in .env (locally) or Streamlit Secrets (cloud)."
                        )
                    st.error(msg)
                else:
                    from gemini import reconcile_clusters

                    clusters, missing = reconcile_clusters(
                        clusters, entries_for_clustering
                    )
                    # New run number = fresh checkbox keys, so nothing stays
                    # ticked from the previous clustering run.
                    st.session_state[SK_CLUSTER_RUN] = (
                        st.session_state.get(SK_CLUSTER_RUN, 0) + 1
                    )
                    st.session_state[SK_CLUSTERS] = clusters
                    st.session_state[SK_CLUSTER_ENTRIES] = entries_for_clustering
                    st.session_state[SK_CLUSTER_MISSING] = missing

    _render_add_link_box()

    # --- Display Clusters (if they exist in session state) ---
    if SK_CLUSTERS in st.session_state:
        clusters = st.session_state[SK_CLUSTERS]
        entries_lookup = {
            e["ID"]: e for e in st.session_state[SK_CLUSTER_ENTRIES]
        }

        st.divider()
        st.subheader("Step 2: Pick Episodes & Items")
        st.caption(
            "Each cluster is one possible episode, built around one of your "
            "episode ideas. Tick the ones you want. Open a cluster to pick "
            "items, or set one aside with Won't use."
        )
        missing = st.session_state.get(SK_CLUSTER_MISSING) or []
        if missing:
            st.info(
                f"{len(missing)} items didn't fit any episode idea this "
                "time. They're in Not paired yet at the bottom."
            )

        run = st.session_state.get(SK_CLUSTER_RUN, 0)
        selected_clusters = []

        for i, cluster in enumerate(clusters):
            entries = [
                entries_lookup[e] for e in cluster["entry_ids"] if e in entries_lookup
            ]
            if not entries:
                continue
            entry_keys = [
                _entry_box_key(run, i, entry_id) for entry_id in cluster["entry_ids"]
            ]
            anchor = cluster.get("anchor_id")
            with st.container(border=True):
                # Ticking a cluster ticks (or unticks) all of its items.
                description = md_escape(cluster.get("description") or "")
                st.checkbox(
                    f"**{md_escape(cluster['cluster_name'])}**"
                    + (f": {description}" if description else ""),
                    key=f"cluster_checkbox_{run}_{i}",
                    on_change=_set_entry_boxes,
                    args=(f"cluster_checkbox_{run}_{i}", entry_keys),
                )
                support = [e for e in entries if e["ID"] != anchor]
                counts = describe_counts(type_counts(support))
                st.caption(
                    f"With: {counts}." if counts and anchor is not None
                    else (counts + "." if counts else "Nothing paired with it yet.")
                )

                with st.expander(f"View items ({len(entries)})"):
                    selected_entry_ids = []
                    for entry in entries:
                        if _render_entry(entry, run, i, entry["ID"] == anchor):
                            selected_entry_ids.append(entry["ID"])

                prompt = (cluster.get("research_prompt") or "").strip()
                if prompt:
                    with st.expander("Research prompt"):
                        st.caption("Copy this into your research tool to fill the gaps.")
                        st.code(prompt, language=None, wrap_lines=True)

            if selected_entry_ids:
                selected_clusters.append({
                    "cluster_name": cluster["cluster_name"],
                    "description": cluster.get("description", ""),
                    "entry_ids": selected_entry_ids,
                })

        st.session_state[SK_SELECTED_CLUSTERS] = selected_clusters
        return entries_lookup
    return None


def _render_draft_generation_step(entries_lookup):
    """Step 3: Generate a newsletter draft from selected clusters."""
    selected_clusters = st.session_state.get(SK_SELECTED_CLUSTERS, [])

    st.divider()
    st.subheader("Step 3: Generate Newsletter Draft")

    if not selected_clusters:
        st.info("Select at least one cluster and article above to generate a draft.")
        return

    total_articles = sum(len(c["entry_ids"]) for c in selected_clusters)
    st.write(
        f"**{len(selected_clusters)} "
        f"{'cluster' if len(selected_clusters) == 1 else 'clusters'}** with "
        f"**{total_articles} {'item' if total_articles == 1 else 'items'}** selected."
    )

    if st.button("Generate Draft", type="primary"):
        # The draft is built from your own reflections, in your issue format.
        # Gemini doesn't write any of it; it only writes the reminders shown
        # under each box (what each source was about, and its key points).
        draft_entries = {}
        for cluster in selected_clusters:
            for eid in cluster["entry_ids"]:
                if eid in entries_lookup:
                    draft_entries[eid] = entries_lookup[eid]

        with st.spinner("Fetching the linked pages..."):
            from gemini import fetch_all_pages
            pages = fetch_all_pages(draft_entries)
        url_titles = {url: page.get("title") for url, page in pages.items()}

        config = load_config(spreadsheet, spreadsheet.id)
        draft_sections = build_draft(
            selected_clusters, entries_lookup, url_titles,
            intro=config.get("default_intro", ""),
            footer=config.get("default_footer", ""),
        )

        # Reminders. An entry that already has a Summary in the sheet (for
        # example from the research agent) keeps it; Gemini covers the rest.
        reminders = {}
        needs_summary = []
        for eid, entry in draft_entries.items():
            existing = str(entry.get("Summary", "") or "").strip()
            if existing:
                reminders[str(eid)] = {
                    "summary": existing, "key_points": [], "read_page": True,
                }
            elif str(entry.get("URL", "") or "").strip():
                needs_summary.append(entry)
        reminder_error = None
        if needs_summary:
            with st.spinner("Gemini is writing reminders for each link..."):
                from gemini import summarize_entries
                summaries, reminder_error = summarize_entries(needs_summary, pages)
            if summaries:
                reminders.update(summaries)
            elif reminder_error is None:
                reminder_error = "Gemini isn't configured (no API key)."

        all_entry_ids = list(draft_entries.keys())

        # Entries from the draft this one replaces go back to New
        # (they used to stay Queued forever).
        previous_ids = _current_draft_entry_ids()
        new_keys = {str(e) for e in all_entry_ids}
        released = release_entries(
            spreadsheet,
            [e for e in previous_ids if str(e) not in new_keys],
        )

        _set_draft_sections(draft_sections)
        st.session_state[SK_SECTION_ENTRY_MAP] = {
            c["cluster_name"]: c["entry_ids"]
            for c in selected_clusters
        }
        st.session_state[SK_DRAFT_ENTRIES_LOOKUP] = draft_entries
        st.session_state[SK_DRAFT_ENTRY_IDS] = all_entry_ids
        st.session_state[SK_DRAFT_CLUSTERS] = selected_clusters
        st.session_state[SK_DRAFT_REMINDERS] = reminders
        st.session_state[SK_DRAFT_TITLES] = url_titles
        # A new draft has no affiliate section yet.
        st.session_state.pop(SK_AFFILIATE_BOOK_TITLES, None)
        st.session_state.pop(SK_AFFILIATE_SUGGESTIONS, None)

        batch_update_backlog_statuses(spreadsheet, all_entry_ids, "Queued")
        # Save right away, so the draft and its entry list survive a reload
        # even if nothing is edited.
        _persist_draft(draft_sections)
        st.cache_data.clear()
        msg = "Draft ready. Your reflections are in the boxes below."
        if released:
            msg += (
                f" {len(released)} entries from the previous draft "
                "went back to New."
            )
        st.success(msg)
        if reminder_error:
            st.warning(
                "The draft is fine, but the reminders under each box couldn't "
                f"be written: {reminder_error}"
            )


def _autosave_draft():
    """on_change callback for draft text areas: persist every section to Sheets.

    Streamlit commits a text area's value on blur or Ctrl+Enter, then runs this
    before the rerun, so session_state already holds the new text. A failure
    here only toasts a warning; it never blocks editing.
    """
    if not st.session_state.get(SK_DRAFT_SECTIONS):
        return
    current = _current_sections()
    try:
        save_draft(spreadsheet, current)
        st.session_state[SK_DRAFT_SECTIONS] = current
        st.toast("Draft autosaved")
    except Exception as e:  # noqa: BLE001 - autosave must never break editing
        st.toast(f"Autosave failed: {e}", icon="⚠️")


def _render_reminders(entry_ids, draft_entries):
    """Collapsed panel of per-link reminders under a section's box."""
    reminders = st.session_state.get(SK_DRAFT_REMINDERS) or {}
    titles = st.session_state.get(SK_DRAFT_TITLES) or {}
    # Every entry with a link or a Summary. Entries with no link (book gap
    # ideas, for example) used to be left out, so their hook never showed.
    shown = []
    for eid in entry_ids:
        entry = draft_entries.get(eid) or {}
        url = str(entry.get("URL", "") or "").strip()
        if url or summary_hook(entry.get("Summary")) or reminders.get(str(eid)):
            shown.append(eid)
    if not shown:
        return
    with st.expander(f"Reminders: what these {len(shown)} items were about"):
        for eid in shown:
            entry = draft_entries[eid]
            url = str(entry.get("URL", "") or "").strip()
            if url:
                title = titles.get(url) or fallback_title(url)
                st.markdown(f"**[{title}]({url})**")
            else:
                # No link to show, so no dead link: just the idea's hook.
                st.markdown(f"**{md_escape(entry_label(entry))}**")
            note = reminders.get(str(eid))
            if not note:
                st.caption("No reminder for this one.")
                continue
            if note.get("summary"):
                # A bare $ starts math in markdown ("$20 million ... $300,000").
                st.write(str(note["summary"]).replace("$", "\\$"))
            for point in note.get("key_points") or []:
                st.markdown(f"- {point}")


def _render_draft_editor():
    """Step 4: Show editable text areas for each draft section.

    Returns the list of edited sections (needed by save/publish).
    """
    st.divider()
    st.subheader("Step 4: Edit Your Draft")
    st.caption(
        "Edit each section below. Changes autosave to Google Sheets when you "
        "click out of a box or press Ctrl+Enter, so you can come back later "
        "and pick up where you left off. 'Save Draft' still works as a manual save."
    )

    draft_sections = st.session_state[SK_DRAFT_SECTIONS]
    edited_sections = []

    section_entry_map = st.session_state.get(SK_SECTION_ENTRY_MAP, {})
    draft_entries = st.session_state.get(SK_DRAFT_ENTRIES_LOOKUP, {})

    for i, section in enumerate(draft_sections):
        st.markdown(f"### {section['section']}")
        # Keyed by draft version and position (not section name), so two
        # sections with the same name can't collide, and a replaced draft
        # gets fresh boxes showing its own text.
        edited_content = st.text_area(
            label=f"Edit: {section['section']}",
            value=section["content"],
            height=200,
            key=_draft_widget_key(i),
            label_visibility="collapsed",
            on_change=_autosave_draft,
        )
        edited_sections.append({
            "section": section["section"],
            "content": edited_content,
        })

        # Reminders: what each linked source was about, written by Gemini
        # (or taken from the sheet's Summary column). They sit under your
        # writing, collapsed, and never go into the draft.
        entry_ids_for_section = section_entry_map.get(section["section"], [])
        if entry_ids_for_section and draft_entries:
            _render_reminders(entry_ids_for_section, draft_entries)

    return edited_sections


def _render_affiliate_step():
    """Step 5: Suggest and insert affiliate book picks."""
    st.divider()
    st.subheader("Step 5: Affiliate Book Picks")
    st.caption(
        "Suggest a book recommendation to include in this episode. "
        "Gemini scores each book for relevance to the episode's themes, "
        "and books that haven't been used recently get a boost."
    )

    # The clusters this draft was built from (saved with the draft, so this
    # works on a resumed draft too), falling back to the current selection.
    selected_clusters_for_aff = (
        st.session_state.get(SK_DRAFT_CLUSTERS)
        or st.session_state.get(SK_SELECTED_CLUSTERS, [])
    )

    if st.button("Suggest Affiliate Books", key="suggest_affiliate_btn"):
        aff_books = load_book_ledger(spreadsheet, spreadsheet.id)
        if not aff_books:
            st.warning(
                "No books in the Book Ledger. "
                "Add books in Settings first."
            )
        elif not selected_clusters_for_aff:
            st.warning(
                "No cluster context available. Generate a draft first "
                "so Gemini knows what topics to match against."
            )
        else:
            with st.spinner("Gemini is scoring book relevance..."):
                from gemini import suggest_affiliate_books
                suggestions, error = suggest_affiliate_books(
                    selected_clusters_for_aff, aff_books
                )

            if suggestions is None:
                msg = "Affiliate suggestion failed."
                if error:
                    msg += f"\n\n**Error:** `{error}`"
                else:
                    msg += " Check your Gemini API key."
                st.error(msg)
            else:
                # Apply recency weighting in Python
                book_meta = {b["Title"]: b for b in aff_books}
                from datetime import datetime, timedelta
                from sheets import local_now
                now = local_now().replace(tzinfo=None)
                recency_cutoff = now - timedelta(days=60)

                for s in suggestions:
                    meta = book_meta.get(s["title"], {})
                    times_used = int(meta.get("Times_Used", 0) or 0)
                    last_used_str = str(meta.get("Last_Used", ""))

                    if times_used == 0:
                        s["recency_adj"] = 0.1
                        s["recency_flag"] = "Never used"
                    elif last_used_str:
                        try:
                            last_used_date = datetime.strptime(
                                last_used_str, "%Y-%m-%d"
                            )
                            if last_used_date > recency_cutoff:
                                s["recency_adj"] = -0.15
                                s["recency_flag"] = "Used recently"
                            else:
                                s["recency_adj"] = 0.0
                                s["recency_flag"] = "Not used recently"
                        except ValueError:
                            s["recency_adj"] = 0.0
                            s["recency_flag"] = "Unknown"
                    else:
                        s["recency_adj"] = 0.0
                        s["recency_flag"] = "Not used recently"

                    raw = float(s.get("relevance_score", 0))
                    s["final_score"] = min(1.0, max(0.0, raw + s["recency_adj"]))

                    s["store"] = meta.get("Store", "")
                    s["link"] = meta.get("Link", "")
                    s["description"] = meta.get("Description", "")
                    s["times_used"] = times_used

                suggestions.sort(key=lambda x: x["final_score"], reverse=True)
                st.session_state[SK_AFFILIATE_SUGGESTIONS] = suggestions
                # Fresh checkbox keys so earlier picks don't carry over to
                # whichever book now sits in that position.
                st.session_state[SK_AFFILIATE_RUN] = (
                    st.session_state.get(SK_AFFILIATE_RUN, 0) + 1
                )

    # Display suggestions if they exist
    if SK_AFFILIATE_SUGGESTIONS in st.session_state:
        suggestions = st.session_state[SK_AFFILIATE_SUGGESTIONS]
        aff_run = st.session_state.get(SK_AFFILIATE_RUN, 0)
        st.write(f"**{len(suggestions)} books** scored. Select 1\u20133 to include:")

        for idx, s in enumerate(suggestions):
            score_pct = int(s["final_score"] * 100)
            store_badge = f" [{s['store']}]" if s["store"] else ""
            recency_label = f" \u2014 {s['recency_flag']}"
            if s["times_used"] > 0:
                recency_label += f" ({s['times_used']}x)"

            st.checkbox(
                f"**{s['title']}**{store_badge} \u2014 "
                f"Score: {score_pct}%{recency_label}",
                key=f"affiliate_pick_{aff_run}_{idx}",
            )

            with st.expander(f"Details: {s['title']}", expanded=False):
                st.caption(f"Gemini says: {s['reasoning']}")
                if s["description"]:
                    st.markdown(f"**Your blurb:** {s['description'][:200]}...")
                if s["link"]:
                    st.markdown(f"Link: {s['link']}")
                else:
                    st.caption("No affiliate link set \u2014 add one in Settings > Book Ledger")

        # Insert button
        if st.button("Insert Affiliate Section", key="insert_affiliate_btn"):
            picked = []
            for idx, s in enumerate(suggestions):
                if st.session_state.get(f"affiliate_pick_{aff_run}_{idx}", False):
                    picked.append(s)
                if len(picked) >= 3:
                    break

            if not picked:
                st.warning("Select at least one book to insert.")
            else:
                affiliate_titles = [book["title"] for book in picked]
                affiliate_content = format_affiliate(picked)

                # Start from the text as shown, so edits made just before
                # clicking Insert are kept.
                sections = [
                    s for s in _current_sections()
                    if s["section"] != SECTION_AFFILIATE
                ]
                # The pick goes after your items, ahead of the Closing and
                # Footer boxes.
                footer_idx = next(
                    (i for i, s in enumerate(sections)
                     if s["section"] in (SECTION_CLOSING, SECTION_FOOTER)),
                    None
                )
                new_section = {
                    "section": SECTION_AFFILIATE,
                    "content": affiliate_content,
                }
                if footer_idx is not None:
                    sections.insert(footer_idx, new_section)
                else:
                    sections.append(new_section)

                _set_draft_sections(sections)
                st.session_state[SK_AFFILIATE_BOOK_TITLES] = affiliate_titles
                try:
                    _persist_draft(sections)
                except Exception as e:  # noqa: BLE001
                    st.warning(f"Inserted, but saving the draft failed: {e}")
                st.success(
                    f"Inserted {len(picked)} affiliate pick(s) above the Closing box."
                )
                st.rerun()


def _render_draft_actions(edited_sections):
    """Step 6: Save, Preview, Clear, and Publish buttons."""
    btn_col1, btn_col2, btn_col3, btn_col4 = st.columns(4)

    with btn_col1:
        if st.button("Save Draft", type="primary"):
            _persist_draft(edited_sections)
            st.session_state[SK_DRAFT_SECTIONS] = edited_sections
            st.success("Draft saved to Google Sheets!")

    with btn_col2:
        if st.button("Preview as Markdown"):
            st.session_state[SK_SHOW_PREVIEW] = not st.session_state.get(
                SK_SHOW_PREVIEW, False
            )

    with btn_col3:
        if st.button("Clear Draft"):
            # Put this draft's entries back to New so they can be clustered
            # again (they used to stay Queued forever).
            released = release_entries(spreadsheet, _current_draft_entry_ids())
            clear_draft(spreadsheet)
            for key in DRAFT_SESSION_KEYS:
                st.session_state.pop(key, None)
            st.cache_data.clear()
            st.toast(
                f"Draft cleared. {len(released)} entries went back to New."
                if released else "Draft cleared. You can start fresh!"
            )
            st.rerun()

    with btn_col4:
        draft_entry_ids = st.session_state.get(SK_DRAFT_ENTRY_IDS, [])
        if st.button(
            "Publish",
            help="Mark entries as Used, record the episode, and clear the draft."
            if draft_entry_ids else
            "Record the episode and clear the draft. No backlog entries to "
            "mark \u2014 this is a freehand episode.",
        ):
            st.session_state[SK_CONFIRM_PUBLISH] = True

    # --- Publish Confirmation ---
    if st.session_state.get(SK_CONFIRM_PUBLISH, False):
        episode_title = st.text_input(
            "Episode title",
            key="publish_episode_title",
            help="The real title. Used for the archive filename and Published_Episodes.",
        )
        if not episode_title or not episode_title.strip():
            st.warning(
                "Title is blank — will fall back to "
                f"**\"{compute_fallback_title(edited_sections)}\"** for the "
                "archive filename and Published_Episodes."
            )

        aff_titles = st.session_state.get(SK_AFFILIATE_BOOK_TITLES, [])
        aff_note = ""
        if aff_titles:
            aff_note = (
                f" Affiliate book(s) will be tracked: "
                f"**{', '.join(aff_titles)}**."
            )
        st.warning(
            "Are you sure you want to publish? This will mark all included "
            f"entries as **Used** and record the episode.{aff_note}"
        )
        conf_col1, conf_col2 = st.columns(2)
        with conf_col1:
            if st.button("Yes, Publish"):
                publish_warnings = []
                episode_id = publish_episode(
                    spreadsheet,
                    edited_sections,
                    st.session_state.get(SK_DRAFT_ENTRY_IDS, []),
                    affiliate_book_titles=st.session_state.get(
                        SK_AFFILIATE_BOOK_TITLES, []
                    ),
                    episode_title=episode_title,
                    section_entry_map=st.session_state.get(SK_SECTION_ENTRY_MAP, {}),
                    corpus_github=get_corpus_github_config(),
                    warnings=publish_warnings,
                )
                for key in DRAFT_SESSION_KEYS:
                    st.session_state.pop(key, None)
                # Flash payload, read on the next render of Cluster & Draft.
                st.session_state[SK_JUST_PUBLISHED] = {
                    "episode_id": episode_id,
                    "warnings": publish_warnings,
                }
                st.cache_data.clear()
                st.rerun()
        with conf_col2:
            if st.button("Cancel"):
                st.session_state.pop(SK_CONFIRM_PUBLISH, None)
                st.rerun()

    # --- Markdown Preview ---
    if st.session_state.get(SK_SHOW_PREVIEW, False):
        st.divider()
        st.subheader("Preview")
        # Same text that gets published: empty boxes (like a blank Closing)
        # are left out.
        st.markdown(join_sections(edited_sections))


def _render_substack_link_form(key_prefix, default_episode=None):
    """
    Link a published episode to its Substack post. This writes the post's
    URL into the archive copy in the corpus repo (the substack_url field).
    It used to happen only as a side effect of cross-posting.
    """
    options = {}
    try:
        for ep in read_published_episodes(spreadsheet):
            try:
                eid = int(ep.get("Episode_ID"))
            except (TypeError, ValueError):
                continue
            # Newest first; if an ID was ever used twice, keep the newest.
            options.setdefault(eid, f"#{eid}: {str(ep.get('Title', ''))[:70]}")
    except Exception as e:  # noqa: BLE001
        st.caption(f"Couldn't load your episodes: {e}")
        return
    if not options:
        st.caption("No published episodes yet.")
        return

    ids = list(options)
    index = ids.index(default_episode) if default_episode in ids else 0
    episode_id = st.selectbox(
        "Episode", ids, index=index, format_func=options.get,
        key=f"{key_prefix}_substack_episode",
    )
    url = st.text_input(
        "Substack post link", key=f"{key_prefix}_substack_url",
        placeholder="https://alyn.substack.com/p/...",
    )
    if st.button("Save link", key=f"{key_prefix}_substack_save",
                 disabled=not url.strip()):
        try:
            outcome = update_corpus_substack_url(
                spreadsheet, episode_id, url.strip(),
                get_corpus_github_config(),
            )
        except Exception as e:  # noqa: BLE001
            st.error(f"Saving the link failed: {e}")
            return
        messages = {
            "updated": ("success", "Link saved to the archive copy."),
            "not_configured": (
                "warning",
                "The corpus repo isn't set up in secrets, so there's nowhere "
                "to save the link.",
            ),
            "no_episode": ("warning", "That episode isn't in Published_Episodes."),
            "no_file": (
                "warning",
                "There's no archive copy for that episode in the corpus repo.",
            ),
        }
        kind, text = messages.get(outcome, ("info", "Nothing changed."))
        getattr(st, kind)(text)


# --- Page: Cluster & Draft (main coordinator) ---
def render_cluster_and_draft():
    """The AI-powered clustering and draft generation page.

    Workflow:
    1. Click "Cluster Links" → Gemini builds episodes around your ideas
    2. Review clusters, uncheck any you want to skip
    3. Click "Generate Draft" → the draft is built from your reflections,
       with Gemini's reminders about each link underneath
    4. Edit the draft sections, save to Google Sheets
    5. Come back later (even on a different device) to resume editing
    """
    st.header("Cluster & Draft")

    # --- Post-publish flash, with the Substack link step ---
    just_pub = st.session_state.get(SK_JUST_PUBLISHED)
    if just_pub:
        st.success(
            f"Published episode #{just_pub['episode_id']}! "
            "Entries marked as Used."
        )
        for warning in just_pub.get("warnings") or []:
            st.error(warning)
        with st.container(border=True):
            st.markdown(
                "**Once it's live on Substack, paste the post's link here** "
                "so the archive copy points to it. You can also do this later "
                "in Settings."
            )
            _render_substack_link_form(
                "flash", default_episode=just_pub["episode_id"]
            )
            if st.button("Dismiss", key="just_published_dismiss"):
                st.session_state.pop(SK_JUST_PUBLISHED, None)
                st.rerun()

    # --- Step 1: Clustering ---
    st.subheader("Step 1: Cluster Your Links")
    st.caption(
        "Takes your New and Reviewed items and builds possible episodes, "
        "each around one of your episode ideas, with the articles and "
        "stories that fit it and a research prompt for the gaps."
    )

    backlog_data = load_backlog(spreadsheet, spreadsheet.id)

    if not backlog_data:
        st.info("No entries in the backlog. Add some content first!")
        return

    entries_lookup = _render_clustering_step(backlog_data)

    if entries_lookup and SK_SELECTED_CLUSTERS in st.session_state:
        _render_draft_generation_step(entries_lookup)

    # --- Step 4: Edit & Save Draft ---
    # Check for an existing saved draft if we don't have one in session state.
    # This enables cross-device persistence: start on PC, finish on phone.
    if SK_DRAFT_SECTIONS not in st.session_state:
        _restore_draft_from_sheet(backlog_data)

    if SK_DRAFT_SECTIONS in st.session_state:
        edited_sections = _render_draft_editor()
        _render_affiliate_step()
        _render_draft_actions(edited_sections)


# --- Page: Settings (helper functions) ---

def _render_boilerplate_settings():
    """Boilerplate settings: intro, footer, categories, and save button."""
    st.caption(
        "Configure default text that gets added to every newsletter draft. "
        "These values are saved to Google Sheets and persist across sessions."
    )

    st.info(
        "**Tip:** You can use Markdown links in these fields! "
        "Format: `[Link Text](https://url)` — for example: "
        "`[Nerd Out Gear](https://your-merch-link.com)`"
    )

    config = load_config(spreadsheet, spreadsheet.id)

    default_intro = st.text_area(
        "Default Intro",
        value=config.get("default_intro", "Happy Wednesday!"),
        height=100,
        help="This text is prepended to every new draft's Intro section.",
    )

    default_footer = st.text_area(
        "Default Footer",
        value=config.get("default_footer", ""),
        height=200,
        placeholder="Paste your recurring footer here — social links, book links, etc.",
        help="This text is appended as a Footer section at the end of every new draft.",
    )

    if default_intro or default_footer:
        st.divider()
        st.subheader("Preview")
        if default_intro:
            st.markdown("**Intro:**")
            st.markdown(default_intro)
        if default_footer:
            st.markdown("**Footer:**")
            st.markdown(default_footer)
        st.divider()

    # --- Manage Categories ---
    st.divider()
    st.subheader("Manage Categories")
    st.caption("Add, remove, or reorder the categories used in the Add Content form.")

    cat_json = config.get("categories", "")
    current_categories = json.loads(cat_json) if cat_json else list(DEFAULT_CATEGORIES)

    for i, cat in enumerate(current_categories):
        cat_col1, cat_col2 = st.columns([4, 1])
        with cat_col1:
            st.write(cat)
        with cat_col2:
            if st.button("\u274c", key=f"del_cat_{i}"):
                current_categories.pop(i)
                full_config = load_config(spreadsheet, spreadsheet.id)
                full_config["categories"] = json.dumps(current_categories)
                save_config(spreadsheet, full_config)
                st.cache_data.clear()
                st.rerun()

    new_cat_col1, new_cat_col2 = st.columns([3, 1])
    with new_cat_col1:
        new_cat = st.text_input("New category", key="new_cat_input",
                                placeholder="e.g., Health, Design, Education")
    with new_cat_col2:
        st.write("")  # Spacer to align button
        if st.button("Add", key="add_cat_btn"):
            if new_cat and new_cat.strip():
                clean_cat = new_cat.strip()
                if clean_cat not in current_categories:
                    current_categories.append(clean_cat)
                    full_config = load_config(spreadsheet, spreadsheet.id)
                    full_config["categories"] = json.dumps(current_categories)
                    save_config(spreadsheet, full_config)
                    st.cache_data.clear()
                    st.rerun()
                else:
                    st.warning(f"'{clean_cat}' already exists.")

    st.divider()

    if st.button("Save Settings", type="primary"):
        save_config(spreadsheet, {
            "default_intro": default_intro,
            "default_footer": default_footer,
            "categories": json.dumps(current_categories),
        })
        st.cache_data.clear()
        st.success("Settings saved!")

def _render_book_ledger():
    """Book Ledger management: view, edit, delete, add, and import books."""
    st.divider()
    st.header("Book Ledger")
    st.caption(
        "Manage your affiliate book recommendations. These books are suggested "
        "during draft generation based on relevance to the episode's topics. "
        "Last Used and Times Used are updated automatically when you publish."
    )

    books = load_book_ledger(spreadsheet, spreadsheet.id)

    if books:
        books_df = pd.DataFrame(books)

        # Ensure all expected columns exist (handles migration edge cases)
        for col in ["Description", "Store"]:
            if col not in books_df.columns:
                books_df[col] = ""

        edited_books = st.data_editor(
            books_df,
            key="book_ledger_editor",
            width="stretch",
            hide_index=True,
            disabled=["Last_Used", "Times_Used"],
            column_config={
                "Title": st.column_config.TextColumn("Title", width="medium"),
                "Link": st.column_config.LinkColumn("Affiliate Link", width="medium"),
                "Categories": st.column_config.TextColumn("Category", width="small"),
                "Description": st.column_config.TextColumn("Blurb", width="large"),
                "Store": st.column_config.SelectboxColumn(
                    "Store",
                    options=["", "AZ", "BS"],
                    help="AZ = Amazon, BS = Bookstore.org",
                    width="small",
                ),
                "Last_Used": st.column_config.TextColumn(
                    "Last Used", width="small",
                ),
                "Times_Used": st.column_config.NumberColumn(
                    "Times Used", width="small",
                ),
            },
            num_rows="fixed",
        )

        # Save book edits
        book_col1, book_col2 = st.columns(2)
        with book_col1:
            if st.button("Save Book Changes", key="save_books_btn"):
                editor_state = st.session_state.get("book_ledger_editor", {})
                edited_rows = editor_state.get("edited_rows", {})

                if not edited_rows:
                    st.info("No book changes to save.")
                else:
                    save_count = 0
                    missing = []
                    for row_index_str, changes in edited_rows.items():
                        original = books[int(row_index_str)]
                        # Find the book's current row by its link (or title),
                        # not by its position when the page loaded.
                        sheet_row = find_book_row(
                            spreadsheet, original.get("Title", ""),
                            original.get("Link", ""),
                        )
                        if sheet_row is None:
                            missing.append(original.get("Title", "?"))
                            continue
                        update_book_ledger_entry(spreadsheet, sheet_row, changes)
                        save_count += 1
                    if missing:
                        st.warning(
                            "Couldn't find these in the sheet any more, so "
                            f"they weren't changed: {', '.join(missing)}"
                        )
                    st.success(f"Updated {save_count} book(s)!")
                    st.cache_data.clear()
                    st.rerun()

        with book_col2:
            # Delete selected book. Options are positions in `books`, so two
            # books with the same title can't be confused, and the row is
            # looked up fresh before deleting.
            delete_selection = st.selectbox(
                "Delete a book",
                options=[None] + list(range(len(books))),
                format_func=lambda i: "(select a book)" if i is None else (
                    books[i].get("Title") or f"Row {i + 2}"
                ),
                key="delete_book_select",
                label_visibility="collapsed",
            )
            if st.button("Delete Selected Book", key="delete_book_btn"):
                if delete_selection is not None:
                    book = books[delete_selection]
                    sheet_row = find_book_row(
                        spreadsheet, book.get("Title", ""), book.get("Link", ""),
                    )
                    if sheet_row is None:
                        st.warning("That book isn't in the sheet any more.")
                    else:
                        delete_book_ledger_entry(spreadsheet, sheet_row)
                        st.success(f"Deleted '{book.get('Title', '')}'")
                    st.cache_data.clear()
                    st.rerun()
    else:
        st.info("No books in the ledger yet. Add one below or import starter books.")

    # --- Add a single book ---
    with st.expander("Add a Book"):
        with st.form(key="add_book_form", clear_on_submit=True):
            book_title = st.text_input("Title", placeholder="e.g., Atomic Habits")
            book_link = st.text_input(
                "Affiliate Link", placeholder="https://amzn.to/..."
            )
            book_category = st.text_input(
                "Category", placeholder="e.g., Leadership, AI, Philosophy"
            )
            book_store = st.selectbox(
                "Store", options=["", "AZ", "BS"],
                help="AZ = Amazon, BS = Bookstore.org"
            )
            book_description = st.text_area(
                "Description / Blurb",
                placeholder="Your personal recommendation text...",
                height=100,
            )
            if st.form_submit_button("Add Book", type="primary"):
                if book_title:
                    success, msg = add_to_book_ledger(
                        spreadsheet, book_title.strip(), book_link.strip(),
                        book_category.strip(), book_description.strip(),
                        book_store,
                    )
                    if success:
                        st.success(msg)
                        st.cache_data.clear()
                    else:
                        st.warning(msg)
                else:
                    st.error("Title is required.")

    # --- Import starter books from JSON file ---
    with st.expander("Import Starter Books"):
        if not STARTER_BOOKS:
            st.info(
                "No `starter_books.json` found. To enable bulk import, create one "
                "in the project root. See `starter_books.json.template` for the format."
            )
        else:
            st.caption(
                f"Import {len(STARTER_BOOKS)} pre-configured books. Titles, categories, "
                "descriptions, and store indicators are pre-filled. **You'll need to "
                "paste in the actual affiliate URLs** via the edit table above after importing."
            )

            preview_df = pd.DataFrame(STARTER_BOOKS)[
                ["Title", "Categories", "Store"]
            ]
            st.dataframe(preview_df, hide_index=True, width=600)

            if st.button("Import All Starter Books", key="import_starter_btn"):
                added = 0
                skipped = 0
                for book in STARTER_BOOKS:
                    success, _ = add_to_book_ledger(
                        spreadsheet,
                        book["Title"], book["Link"], book["Categories"],
                        book["Description"], book["Store"],
                    )
                    if success:
                        added += 1
                    else:
                        skipped += 1
                st.success(
                    f"Imported {added} books! "
                    + (f"({skipped} skipped as duplicates)" if skipped else "")
                )
                st.cache_data.clear()
                st.rerun()


# --- Page: Settings (main coordinator) ---
def _render_credentials_status():
    """Diagnostic: which credentials the app can actually see. No values shown."""
    st.divider()
    with st.expander("Credentials status (troubleshooting)"):
        st.caption(
            "Shows which credentials this app can resolve right now. Values are "
            "never displayed — only whether each one resolved and how many "
            "characters it is, which is enough to tell 'set' from 'empty' or "
            "'truncated'."
        )
        top_level, rows = get_credentials_diagnostics()

        st.dataframe(rows, hide_index=True, use_container_width=True)

        st.markdown("**Top-level keys visible in Streamlit secrets**")
        if top_level:
            st.code("\n".join(top_level))
            st.caption(
                "If a credential above shows Resolved = False but you've added "
                "it to Secrets, check that it appears in this list. Bare "
                "`KEY = \"value\"` entries must come *before* the first "
                "`[section]` header (like `[gcp_service_account]`) — anything "
                "after one gets nested inside that section instead of staying "
                "top-level."
            )
        else:
            st.info(
                "No Streamlit secrets found — the app is falling back to a "
                "local .env file. Expected when running locally; on Streamlit "
                "Cloud it means the Secrets panel is empty or failed to parse."
            )


def _render_capture_link():
    """The address that opens straight on Add Content, to save to a phone."""
    st.subheader("Capture Link")
    st.caption(
        "Save this address to your phone's home screen and one tap opens "
        "Add Content, with the link box, the Reflection box and the record "
        "button ready."
    )
    link = capture_url(getattr(st.context, "url", None))
    if link:
        st.code(link, language=None)
    else:
        st.code(f"<this app's address>/?{PAGE_PARAM}=capture", language=None)
    st.markdown(
        "On Android: open the link in Chrome, tap the three dots menu, then "
        "**Add to Home screen**, and tap **Add**."
    )


def render_settings():
    """Settings page for configuring newsletter defaults and book ledger."""
    st.header("Settings")
    _render_capture_link()
    st.divider()
    _render_boilerplate_settings()
    st.divider()
    st.subheader("Link an Episode to Its Substack Post")
    st.caption(
        "Saves the post's link into that episode's archive copy in the "
        "corpus repo."
    )
    _render_substack_link_form("settings")
    _render_book_ledger()
    _render_credentials_status()


# --- Page Routing ---
# This is where we decide which page to show based on the sidebar selection.
if page == PAGE_DASHBOARD:
    render_dashboard()
elif page == PAGE_ADD_CONTENT:
    render_ingest_form()
elif page == PAGE_CLUSTER_DRAFT:
    render_cluster_and_draft()
elif page == PAGE_SETTINGS:
    render_settings()
