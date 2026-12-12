"""
sheets.py - Google Sheets CRUD operations.

This module is the "data layer" of the app. It handles all reading and writing
to Google Sheets. The Streamlit UI (app.py) calls these functions instead of
talking to Google Sheets directly. This separation makes the code easier to
understand, test, and modify.

Think of Google Sheets as a simple database with tabs (worksheets) as tables
and rows as records.
"""

import base64
import json
import logging
import os
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import gspread
import requests
import yaml
from draft_format import join_sections
from constants import (
    SECTION_INTRO, SECTION_FOOTER, SECTION_CLOSING, SECTION_AFFILIATE,
)

logger = logging.getLogger(__name__)


# --- Tab Definitions ---
# Each tab is like a database table. These constants define the tab names
# and their column headers. If you need to add a column later, add it here.

BACKLOG_TAB = "Inbound_Backlog"
BACKLOG_HEADERS = [
    "ID", "Date", "URL", "Reflection", "Category", "Status",
    "Needs_Research",   # TRUE/FALSE — set at capture. Independent of whether a URL exists.
    "Parent_ID",        # non-empty => derived by the research agent from that entry
    "Summary",          # machine-written one-liner. NEVER written to Reflection.
    "Type",             # Idea, Article, Story or Research (item_types.py). Blank = guessed.
]

BOOK_TAB = "Book_Ledger"
BOOK_HEADERS = ["Title", "Link", "Categories", "Last_Used", "Times_Used", "Description", "Store"]

DRAFT_TAB = "Draft_State"
DRAFT_HEADERS = ["Section", "Content", "Last_Modified"]

CONFIG_TAB = "Config"
CONFIG_HEADERS = ["Setting", "Value"]

EPISODES_TAB = "Published_Episodes"
EPISODES_HEADERS = ["Episode_ID", "Publish_Date", "Title", "Entry_IDs", "Affiliate_Books"]

# Everything about the in-progress draft that isn't section text: which
# backlog entries it was built from, which section each entry landed in, and
# which affiliate books were inserted. Stored as JSON values so a draft
# resumed on another device (or after a page reload) still publishes with
# its entries attached.
DRAFT_META_TAB = "Draft_Meta"
DRAFT_META_HEADERS = ["Key", "Value"]

# The Pending_CrossPosts, CrossPost_Log and CrossPost_Archive tabs belonged to
# the Cross-Post page, which was removed in December 2026. Existing tabs and
# their rows are left as they are; the app just no longer creates or uses them.

# All tabs and their headers, grouped for easy iteration
ALL_TABS = {
    BACKLOG_TAB: BACKLOG_HEADERS,
    BOOK_TAB: BOOK_HEADERS,
    DRAFT_TAB: DRAFT_HEADERS,
    CONFIG_TAB: CONFIG_HEADERS,
    EPISODES_TAB: EPISODES_HEADERS,
    DRAFT_META_TAB: DRAFT_META_HEADERS,
}


# --- Small shared helpers ---


def local_now():
    """
    The current time in the newsletter's time zone.

    Streamlit Cloud runs in UTC, so a bare datetime.now() stamped evening
    entries with tomorrow's date. APP_TIMEZONE (an env var, or a top-level
    Streamlit secret, which Streamlit also exposes as an env var) overrides
    the default.
    """
    tz_name = os.environ.get("APP_TIMEZONE") or "America/Los_Angeles"
    try:
        return datetime.now(ZoneInfo(tz_name))
    except Exception:
        return datetime.now(ZoneInfo("America/Los_Angeles"))


def _text(value):
    """
    Protects a free-text value written with USER_ENTERED.

    USER_ENTERED parses values as if typed into the sheet, so a reflection
    starting with "-" or "=" became a formula (or #ERROR!), and an Entry_IDs
    list like "1,234" became the number 1234. A leading apostrophe tells
    Sheets "this is text"; it is not stored as part of the value.
    """
    if isinstance(value, str) and value:
        return "'" + value
    return value


def _as_int(value):
    """int(value) for anything that looks like a whole number, else None."""
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def next_numeric_id(all_values):
    """
    Next ID for a tab whose column A is a numeric ID: the largest existing
    ID plus one.

    The old rule was "number of rows", which hands out an ID that is already
    taken as soon as any row is deleted. That is how Published_Episodes ended
    up with two episode 29s.
    """
    ids = [_as_int(row[0]) for row in all_values[1:] if row]
    ids = [i for i in ids if i is not None]
    return (max(ids) + 1) if ids else 1


def _row_numbers_by_id(worksheet):
    """{str(ID in column A): sheet row number}. Later duplicates win."""
    rows = {}
    for i, row in enumerate(worksheet.get_all_values()[1:], start=2):
        if row and str(row[0]).strip():
            key = _as_int(row[0])
            rows[str(key) if key is not None else str(row[0]).strip()] = i
    return rows


def _id_key(value):
    key = _as_int(value)
    return str(key) if key is not None else str(value).strip()


def _clear_and_write(worksheet, rows, num_columns):
    """Clear all data rows (row 2 onward), then write new rows.

    This is the shared helper for the clear-then-write pattern used by
    save_draft(), clear_draft(), and save_config().

    Args:
        worksheet: The gspread worksheet to operate on
        rows: A list of lists to write (can be empty to just clear)
        num_columns: Number of columns in the tab (for building cell ranges)
    """
    all_values = worksheet.get_all_values()
    if len(all_values) > 1:
        last_row = len(all_values)
        end_col = chr(ord("A") + num_columns - 1)
        worksheet.batch_clear([f"A2:{end_col}{last_row}"])

    if rows:
        end_col = chr(ord("A") + num_columns - 1)
        # RAW: these tabs hold free text (draft sections, settings, JSON).
        # USER_ENTERED would turn a line starting with "=" or "-" into a
        # formula, and reformat anything that looks like a date or number.
        worksheet.update(
            rows, f"A2:{end_col}{1 + len(rows)}", value_input_option="RAW"
        )


def open_spreadsheet(client, publication_name, sheet_id=None):
    """
    Opens an existing publication sheet. Never creates one.

    If sheet_id is given (the NERDOUT_SHEET_ID secret), the sheet is opened by
    its ID, which can't be confused with a copy or a same-named file. Otherwise
    it is opened by name ("NerdOut_DB").

    Raises gspread.SpreadsheetNotFound if it can't be found. The old behaviour
    was to silently create a new, empty sheet owned by the service account,
    so a sharing hiccup made the app look like all the data was gone.
    """
    if sheet_id:
        return client.open_by_key(sheet_id)
    return client.open(f"{publication_name}_DB")


def get_or_create_spreadsheet(client, publication_name):
    """
    Opens the Google Sheet for a publication, or creates it if it doesn't exist.

    Only the "Create Publication" button should call this. Everywhere else
    uses open_spreadsheet(), which never creates anything.

    Each publication gets its own sheet named like "NerdOut_DB".
    The "_DB" suffix is a naming convention that lets us auto-discover
    all publication sheets later (see list_publications).

    Args:
        client: An authenticated gspread client (from config.get_gspread_client)
        publication_name: e.g., "NerdOut"

    Returns:
        A gspread.Spreadsheet object you can read/write to.
    """
    sheet_name = f"{publication_name}_DB"
    try:
        return client.open(sheet_name)
    except gspread.SpreadsheetNotFound:
        # Create the sheet. Note: only the service account will own this sheet.
        # You'll need to share it with your personal Google account to see it
        # in Google Drive. The README explains how.
        return client.create(sheet_name)


def ensure_tabs(spreadsheet):
    """
    Makes sure all required tabs exist with the correct headers.

    This runs every time the app starts. If you've already set up the sheet,
    it does nothing (fast). If it's a brand new sheet, it creates all three
    tabs and adds the header row to each.

    Why we do this: It means you can just create an empty Google Sheet and
    the app will set up the structure automatically on first run.
    """
    existing_tabs = [ws.title for ws in spreadsheet.worksheets()]

    for tab_name, headers in ALL_TABS.items():
        if tab_name not in existing_tabs:
            # Create the tab with some room (1000 rows)
            worksheet = spreadsheet.add_worksheet(
                title=tab_name, rows=1000, cols=len(headers)
            )
            # Add the header row (row 1)
            worksheet.update([headers], "A1")
        else:
            # Tab exists — make sure it has headers
            worksheet = spreadsheet.worksheet(tab_name)
            first_row = worksheet.row_values(1)
            if not first_row:
                # Empty tab, add headers
                worksheet.update([headers], "A1")
            elif len(first_row) < len(headers):
                # Schema migration: tab has fewer columns than the current definition.
                # This happens when we add new columns (e.g., Description + Store to
                # Book_Ledger). We widen the sheet first, then append the missing headers.
                if worksheet.col_count < len(headers):
                    worksheet.resize(cols=len(headers))
                missing = headers[len(first_row):]
                start_col = chr(ord("A") + len(first_row))
                end_col = chr(ord("A") + len(headers) - 1)
                worksheet.update(
                    [missing], f"{start_col}1:{end_col}1"
                )

    # Clean up: remove the default "Sheet1" tab that Google creates
    # (only if our tabs exist, so we don't accidentally delete the only tab)
    if len(spreadsheet.worksheets()) > len(ALL_TABS):
        try:
            default_sheet = spreadsheet.worksheet("Sheet1")
            spreadsheet.del_worksheet(default_sheet)
        except gspread.WorksheetNotFound:
            pass  # Already deleted or doesn't exist


# --- Inbound Backlog Operations ---


def read_backlog(spreadsheet):
    """
    Returns all entries from the Inbound_Backlog tab as a list of dictionaries.

    Example return value:
    [
        {"ID": 1, "Date": "2026-03-09", "URL": "https://...", ...},
        {"ID": 2, "Date": "2026-03-09", "URL": "https://...", ...},
    ]

    Returns an empty list if there are no entries (only headers).
    """
    worksheet = spreadsheet.worksheet(BACKLOG_TAB)
    # get_all_records() uses row 1 as dictionary keys automatically
    return worksheet.get_all_records()


def add_to_backlog(spreadsheet, url, reflection, category, needs_research=False,
                   entry_type=""):
    """
    Adds a new entry to the Inbound_Backlog, after checking for duplicates.

    Returns (success, message). See add_backlog_entry() for the details.
    """
    success, message, _ = add_backlog_entry(
        spreadsheet, url, reflection, category,
        needs_research=needs_research, entry_type=entry_type,
    )
    return success, message


def add_backlog_entry(spreadsheet, url, reflection, category, needs_research=False,
                      entry_type=""):
    """
    Adds a new entry to the Inbound_Backlog, after checking for duplicates.

    The deduplication check looks at the URL column. If the same URL already
    exists, it won't add it again (prevents you from saving the same article
    twice).

    Args:
        spreadsheet: The active spreadsheet
        url: The article/content URL
        reflection: Your thoughts about why this is interesting
        category: Category like "Tech", "AI/ML", etc.
        needs_research: Whether this entry needs the research agent to
            investigate it (independent of whether a URL is present)
        entry_type: Idea, Article, Story or Research (see item_types.py).
            Blank leaves the Type cell empty, so the app guesses. Saved only
            if the sheet has a Type column (ensure_tabs adds it on start).

    Returns:
        A tuple of (success: bool, message: str, entry: dict or None)
        - (True, "Added entry #5", {"ID": 5, ...}) on success, where entry
          looks like a row from read_backlog()
        - (False, "URL already exists in row 3", None) if it's a duplicate
    """
    worksheet = spreadsheet.worksheet(BACKLOG_TAB)

    # Check for duplicates by searching the URL column (column 3)
    # Skip deduplication when URL is empty (reflection-only entries can't be deduped)
    if url:
        # find() returns None when there's no match — nothing is raised.
        cell = worksheet.find(url, in_column=3)
        if cell:
            return (False, f"This URL already exists (row {cell.row}). Skipping.", None)

    # Next ID = largest existing ID + 1, so a deleted row can never cause a
    # repeated ID.
    all_values = worksheet.get_all_values()
    next_id = next_numeric_id(all_values)
    header = [str(h).strip() for h in all_values[0]] if all_values else list(BACKLOG_HEADERS)

    # Timestamp in the newsletter's time zone (the server runs in UTC).
    date_str = local_now().strftime("%Y-%m-%d %H:%M")

    # New entries start with status "New"
    status = "New"

    needs_research_str = "TRUE" if needs_research else "FALSE"

    # Parent_ID and Summary are written only by the research agent (Sprint 2),
    # never at capture time.
    row = [
        next_id, date_str, _text(url), _text(reflection), _text(category), status,
        needs_research_str, "", "",
    ]
    entry = dict(zip(BACKLOG_HEADERS, [
        next_id, date_str, url, reflection, category, status,
        needs_research_str, "", "", "",
    ]))

    # A Type column, if the sheet has one, can sit anywhere after the
    # standard columns.
    if entry_type and "Type" in header:
        col = header.index("Type")
        if col >= len(row):
            row += [""] * (col + 1 - len(row))
        row[col] = _text(entry_type)
        entry["Type"] = entry_type

    # USER_ENTERED so the date and TRUE/FALSE are real date and checkbox
    # values. Free text goes through _text() so it is stored exactly as typed.
    worksheet.append_row(row, value_input_option="USER_ENTERED")

    return (True, f"Added entry #{next_id}", entry)


def update_backlog_status(spreadsheet, entry_id, new_status):
    """
    Updates the Status column for one backlog entry, found by its ID.

    (This used to take a sheet row number computed as ID + 1, which writes to
    the wrong row as soon as the sheet is sorted or a row is deleted.)
    """
    batch_update_backlog_statuses(spreadsheet, [entry_id], new_status)


def diff_backlog_edits(before_rows, after_rows):
    """
    Compares the Dashboard table before and after editing, row by row.

    Returns ({new_status: [ids]}, {id: new_type}) for the rows whose Status
    or Type changed. Rows are matched by position, and each change is saved
    against the entry's ID from the "before" row.
    """
    status_changes, type_changes = {}, {}
    for before, after in zip(before_rows, after_rows):
        if str(before.get("Status")) != str(after.get("Status")):
            status_changes.setdefault(after.get("Status"), []).append(before.get("ID"))
        if "Type" in before and str(before.get("Type")) != str(after.get("Type")):
            type_changes[before.get("ID")] = after.get("Type")
    return status_changes, type_changes


def update_backlog_types(spreadsheet, types_by_id):
    """
    Writes the Type column for the given entries: {entry_id: "Story", ...}.
    An empty value clears the cell, so the app goes back to guessing.

    Returns the list of IDs that were found and written.
    """
    worksheet = spreadsheet.worksheet(BACKLOG_TAB)
    header = [str(h).strip() for h in worksheet.row_values(1)]
    if "Type" not in header:
        logger.warning("Inbound_Backlog has no Type column; types not saved")
        return []
    type_col = header.index("Type") + 1
    rows_by_id = _row_numbers_by_id(worksheet)
    written, cells = [], []
    for entry_id, value in types_by_id.items():
        sheet_row = rows_by_id.get(_id_key(entry_id))
        if sheet_row is None:
            logger.warning("Backlog entry %s not found; type not changed", entry_id)
            continue
        written.append(entry_id)
        cells.append(gspread.Cell(row=sheet_row, col=type_col, value=str(value or "")))
    if cells:
        worksheet.update_cells(cells, value_input_option="RAW")
    return written


WONT_USE_PREFIX = "Won't use"


def archive_entries(spreadsheet, entry_ids, reason=""):
    """
    Sets entries aside: Status becomes Archived, so clustering skips them.

    If a reason is given ("duplicate", "didn't hold up on a reread"), it is
    added to the end of the entry's Reflection as a new line:

        Won't use (2026-12-12): duplicate

    The rest of the Reflection is left exactly as it was. To bring an entry
    back, set its Status to New on the Dashboard.

    Returns the list of IDs that were found and archived.
    """
    worksheet = spreadsheet.worksheet(BACKLOG_TAB)
    status_col = BACKLOG_HEADERS.index("Status") + 1
    reflection_col = BACKLOG_HEADERS.index("Reflection") + 1
    reason = " ".join(str(reason or "").split())

    all_values = worksheet.get_all_values()
    rows_by_id = _row_numbers_by_id(worksheet)
    archived = []
    cells = []
    for entry_id in entry_ids:
        sheet_row = rows_by_id.get(_id_key(entry_id))
        if sheet_row is None:
            logger.warning("Backlog entry %s not found; not archived", entry_id)
            continue
        archived.append(entry_id)
        cells.append(gspread.Cell(row=sheet_row, col=status_col, value="Archived"))
        if reason:
            row = all_values[sheet_row - 1]
            current = row[reflection_col - 1] if len(row) >= reflection_col else ""
            note = f"{WONT_USE_PREFIX} ({local_now():%Y-%m-%d}): {reason}"
            new_text = f"{current.rstrip()}\n\n{note}" if current.strip() else note
            cells.append(gspread.Cell(row=sheet_row, col=reflection_col, value=new_text))

    if cells:
        # RAW: free text stays exactly as typed (no formulas, no dates).
        worksheet.update_cells(cells, value_input_option="RAW")
    return archived


# --- Book Ledger Operations ---


def read_book_ledger(spreadsheet):
    """Returns all entries from the Book_Ledger tab as a list of dicts."""
    worksheet = spreadsheet.worksheet(BOOK_TAB)
    return worksheet.get_all_records()


def add_to_book_ledger(spreadsheet, title, link, categories,
                       description="", store=""):
    """
    Adds a book/resource to the Book_Ledger, after checking for duplicates.

    Deduplicates by the Link column (column 2).

    Args:
        spreadsheet: The active spreadsheet
        title: Book title
        link: Affiliate link URL
        categories: Category string (e.g., "Philosophy", "AI")
        description: Personal blurb/recommendation text
        store: Store indicator ("AZ" for Amazon, "BS" for Bookstore.org, or "")

    Returns:
        A tuple of (success: bool, message: str)
    """
    worksheet = spreadsheet.worksheet(BOOK_TAB)

    # Check for duplicate links
    if link:
        cell = worksheet.find(link, in_column=2)
        if cell:
            return (False, f"'{title}' already exists (row {cell.row}). Skipping.")

    # Last_Used starts empty (set only when used in an episode). Times_Used = 0.
    row = [
        _text(title), _text(link), _text(categories), "", 0,
        _text(description), _text(store),
    ]

    worksheet.append_row(row, value_input_option="USER_ENTERED")
    return (True, f"Added '{title}' to the Book Ledger.")


def find_book_row(spreadsheet, title, link=""):
    """
    Sheet row number of a book, matched by Link when it has one, else Title.

    Used instead of "position in the list + 2", which edits or deletes the
    wrong book once the sheet's order differs from what the page loaded.
    Returns None if the book isn't there any more.
    """
    worksheet = spreadsheet.worksheet(BOOK_TAB)
    values = worksheet.get_all_values()
    link_col = BOOK_HEADERS.index("Link")
    title_col = BOOK_HEADERS.index("Title")
    for i, row in enumerate(values[1:], start=2):
        row_link = row[link_col] if len(row) > link_col else ""
        row_title = row[title_col] if len(row) > title_col else ""
        if link and row_link == link:
            return i
        if not link and row_title == title:
            return i
    return None


def update_book_ledger_entry(spreadsheet, row_number, updated_fields):
    """
    Updates specific fields for a book at the given sheet row number.

    Args:
        spreadsheet: The active spreadsheet
        row_number: The actual row number in the sheet (1-based, including header)
        updated_fields: A dict of field names → new values.
                        Only Title, Link, Categories, Description, Store are editable.
    """
    worksheet = spreadsheet.worksheet(BOOK_TAB)
    editable = {"Title", "Link", "Categories", "Description", "Store"}

    for field_name, new_value in updated_fields.items():
        if field_name in editable:
            col_index = BOOK_HEADERS.index(field_name) + 1  # 1-based
            # update_cell parses like typing (USER_ENTERED); keep text as text.
            worksheet.update_cell(row_number, col_index, _text(new_value))


def delete_book_ledger_entry(spreadsheet, row_number):
    """
    Deletes a book row from the Book_Ledger tab.

    Args:
        spreadsheet: The active spreadsheet
        row_number: The actual row number in the sheet (1-based)
    """
    worksheet = spreadsheet.worksheet(BOOK_TAB)
    worksheet.delete_rows(row_number)


def update_book_usage(spreadsheet, book_titles):
    """
    Updates Last_Used and Times_Used for books that were included in a published episode.

    Called during publish to track which books have been recommended recently
    and how many times total.

    Args:
        spreadsheet: The active spreadsheet
        book_titles: List of book title strings to update
    """
    worksheet = spreadsheet.worksheet(BOOK_TAB)
    last_used_col = BOOK_HEADERS.index("Last_Used") + 1
    times_used_col = BOOK_HEADERS.index("Times_Used") + 1
    today = local_now().strftime("%Y-%m-%d")

    for title in book_titles:
        cell = worksheet.find(title, in_column=1)
        if cell:
            # Update Last_Used to today
            worksheet.update_cell(cell.row, last_used_col, today)
            # Increment Times_Used
            current_times = worksheet.cell(cell.row, times_used_col).value
            new_times = int(current_times or 0) + 1
            worksheet.update_cell(cell.row, times_used_col, new_times)
        # Not found — skip silently; find() returns None rather than raising.


# --- Publication Discovery ---


def list_publications(client):
    """
    Discovers all publications by listing spreadsheets that end with "_DB".

    This is how multi-newsletter support works: instead of a hardcoded list,
    the app scans for all sheets the service account can access that follow
    our naming convention.

    Returns:
        A list of publication names, e.g., ["NerdOut", "FutureNewsletter"]
    """
    all_sheets = client.list_spreadsheet_files()
    publications = []
    for sheet in all_sheets:
        name = sheet["name"]
        if name.endswith("_DB"):
            # Strip the "_DB" suffix to get the publication name
            publications.append(name[:-3])
    return sorted(publications)


# --- Draft State Operations ---
# These functions manage the newsletter draft stored in the Draft_State tab.
# The draft persists in Google Sheets so you can start editing on your PC
# and finish on your phone — same data, any device.


def save_draft(spreadsheet, sections):
    """
    Saves the newsletter draft to the Draft_State tab.

    This overwrites any existing draft (clears old data first, then writes
    the new sections). Each section becomes one row.

    Args:
        spreadsheet: The active spreadsheet
        sections: A list of dicts, each with keys: "section" and "content"
                  Example: [
                      {"section": "Intro", "content": "Welcome to this week's..."},
                      {"section": "AI Revolution", "content": "Three articles caught..."},
                  ]
    """
    worksheet = spreadsheet.worksheet(DRAFT_TAB)
    timestamp = local_now().strftime("%Y-%m-%d %H:%M")
    rows = [[s["section"], s["content"], timestamp] for s in sections]
    _clear_and_write(worksheet, rows, len(DRAFT_HEADERS))


def read_draft(spreadsheet):
    """
    Reads the current draft from the Draft_State tab.

    Returns:
        A list of dicts with keys: Section, Content, Last_Modified
        Returns an empty list if no draft exists.
    """
    worksheet = spreadsheet.worksheet(DRAFT_TAB)
    # get_all_values, not get_all_records: records turns a section that is
    # just "2026" into a number.
    values = worksheet.get_all_values()
    if len(values) < 2:
        return []
    headers = values[0]
    return [
        dict(zip(headers, row + [""] * (len(headers) - len(row))))
        for row in values[1:]
        if any(str(cell).strip() for cell in row)
    ]


def clear_draft(spreadsheet):
    """
    Deletes all draft content from the Draft_State tab (keeps headers),
    and the draft's entry list in Draft_Meta.

    Use this when you want to start a fresh draft.
    """
    worksheet = spreadsheet.worksheet(DRAFT_TAB)
    _clear_and_write(worksheet, [], len(DRAFT_HEADERS))
    clear_draft_meta(spreadsheet)


def _draft_meta_worksheet(spreadsheet):
    """The Draft_Meta tab, or None on a sheet that doesn't have it yet."""
    try:
        return spreadsheet.worksheet(DRAFT_META_TAB)
    except (gspread.WorksheetNotFound, KeyError):
        return None


def save_draft_meta(spreadsheet, meta):
    """
    Saves the draft's non-text state (entry IDs, section to entries map,
    affiliate titles) as JSON, one key per row. Replaces whatever was there.
    """
    worksheet = _draft_meta_worksheet(spreadsheet)
    if worksheet is None:
        return
    rows = [[key, json.dumps(value)] for key, value in meta.items()]
    _clear_and_write(worksheet, rows, len(DRAFT_META_HEADERS))


def read_draft_meta(spreadsheet):
    """Returns the saved draft meta as a dict ({} if none or unreadable)."""
    worksheet = _draft_meta_worksheet(spreadsheet)
    if worksheet is None:
        return {}
    meta = {}
    for row in worksheet.get_all_values()[1:]:
        if len(row) < 2 or not str(row[0]).strip():
            continue
        try:
            meta[row[0]] = json.loads(row[1])
        except (TypeError, ValueError):
            continue
    return meta


def clear_draft_meta(spreadsheet):
    worksheet = _draft_meta_worksheet(spreadsheet)
    if worksheet is not None:
        _clear_and_write(worksheet, [], len(DRAFT_META_HEADERS))


def batch_update_backlog_statuses(spreadsheet, entry_ids, new_status):
    """
    Updates the Status column for multiple entries at once.

    More efficient than calling update_backlog_status() in a loop because
    it uses a single batch update instead of one API call per row.

    Args:
        spreadsheet: The active spreadsheet
        entry_ids: A list of entry IDs (integers) to update
        new_status: The new status string (e.g., "Queued")
    """
    worksheet = spreadsheet.worksheet(BACKLOG_TAB)
    status_col = BACKLOG_HEADERS.index("Status") + 1

    # Find each entry's row by its ID in column A. (The old "row = ID + 1"
    # shortcut wrote to the wrong row once rows were sorted or deleted.)
    rows_by_id = _row_numbers_by_id(worksheet)
    cells_to_update = []
    for entry_id in entry_ids:
        sheet_row = rows_by_id.get(_id_key(entry_id))
        if sheet_row is None:
            logger.warning("Backlog entry %s not found; status not changed", entry_id)
            continue
        cells_to_update.append(
            gspread.Cell(row=sheet_row, col=status_col, value=new_status)
        )

    if cells_to_update:
        worksheet.update_cells(cells_to_update, value_input_option="RAW")


def release_entries(spreadsheet, entry_ids):
    """
    Puts entries that are still Queued back to New. Entries in any other
    status (Used, Reviewed, ...) are left alone.

    Called when a draft is cleared or regenerated, so its articles go back
    into the pool instead of being stuck as Queued forever.

    Returns the list of IDs that were released.
    """
    wanted = {_id_key(eid) for eid in entry_ids}
    if not wanted:
        return []
    released = [
        row.get("ID") for row in read_backlog(spreadsheet)
        if _id_key(row.get("ID")) in wanted and row.get("Status") == "Queued"
    ]
    if released:
        batch_update_backlog_statuses(spreadsheet, released, "New")
    return released


def release_stranded_queued(spreadsheet, keep_ids=()):
    """
    Puts every Queued entry that is not part of the current draft back to
    New. For cleaning up entries stranded by drafts that were cleared or
    regenerated before this was handled automatically.

    Returns the list of IDs that were released.
    """
    keep = {_id_key(eid) for eid in keep_ids}
    stranded = [
        row.get("ID") for row in read_backlog(spreadsheet)
        if row.get("Status") == "Queued" and _id_key(row.get("ID")) not in keep
    ]
    if stranded:
        batch_update_backlog_statuses(spreadsheet, stranded, "New")
    return stranded


# --- Config Operations ---
# These functions manage persistent settings in the Config tab.
# Settings are stored as key-value pairs (one per row).


def read_config(spreadsheet):
    """
    Reads all settings from the Config tab and returns them as a flat dict.

    Example return value:
        {"default_intro": "Happy Wednesday!", "default_footer": "Follow me on..."}

    Returns an empty dict if no settings have been saved yet.
    """
    worksheet = spreadsheet.worksheet(CONFIG_TAB)
    records = worksheet.get_all_records()
    # Convert list of {"Setting": key, "Value": val} dicts to a flat dict
    return {row["Setting"]: row["Value"] for row in records if row["Setting"]}


def save_config(spreadsheet, config_dict):
    """
    Saves settings to the Config tab, replacing any existing values.

    Uses the same clear-then-write pattern as save_draft().

    Args:
        spreadsheet: The active spreadsheet
        config_dict: A dict of settings, e.g. {"default_intro": "Happy Wednesday!"}
    """
    worksheet = spreadsheet.worksheet(CONFIG_TAB)
    rows = [[key, value] for key, value in config_dict.items()]
    _clear_and_write(worksheet, rows, len(CONFIG_HEADERS))


# --- Published Episodes Operations ---


def read_published_episodes(spreadsheet, limit=25):
    """
    Returns recent published episodes as a list of dicts, newest first.

    Used by the "Link an episode to its Substack post" picker, so the link
    can be added any time after publishing, not just in the browser session
    right after publishing.
    """
    worksheet = spreadsheet.worksheet(EPISODES_TAB)
    records = worksheet.get_all_records()
    return list(reversed(records))[:limit]


def compute_fallback_title(sections):
    """
    The title used when no editorial title is given: section names joined
    with " | ", skipping Intro/Closing/Footer/Affiliate Picks. Shared between
    publish_episode() and the app.py "title is blank" warning so they can
    never drift apart.
    """
    section_names = [
        s["section"] for s in sections
        if s["section"] not in (SECTION_INTRO, SECTION_CLOSING, SECTION_FOOTER, SECTION_AFFILIATE)
    ]
    return " | ".join(section_names) if section_names else "Newsletter"


def publish_episode(
    spreadsheet, sections, entry_ids, affiliate_book_titles=None,
    episode_title=None, section_entry_map=None, corpus_github=None,
    warnings=None,
):
    """
    Publishes the current draft as an episode.

    Records the episode in the Published_Episodes tab, updates all included
    entries from Queued to Used, updates affiliate book usage stats, writes
    the issue to the nerdout-corpus repo, and clears the draft.

    Args:
        spreadsheet: The active spreadsheet
        sections: List of section dicts ({"section": str, "content": str})
        entry_ids: List of entry IDs (ints) used in this episode. Empty for
                   a freehand episode with no backlog entries attached.
        affiliate_book_titles: Optional list of book title strings that were
                               included as affiliate recommendations
        episode_title: The real editorial title, captured at publish time.
                       Falls back to the joined section names when blank, so
                       an empty title never fails the publish.
        section_entry_map: Optional dict of {section_name: [entry_ids]},
                       used to annotate each corpus source with the section
                       it was published under.
        corpus_github: Optional dict of GitHub API credentials for the
                       corpus write. See config.get_corpus_github_config().
                       If not provided (or incomplete), the corpus write is
                       skipped entirely.
        warnings: Optional list. Problems that don't stop the publish (the
                       corpus write failing) are appended here as strings,
                       so the page can show them instead of only logging.
    """
    worksheet = spreadsheet.worksheet(EPISODES_TAB)

    # Next episode ID = largest existing ID + 1 (row counting repeated an ID
    # after a row was deleted).
    all_values = worksheet.get_all_values()
    next_id = next_numeric_id(all_values)

    fallback_title = compute_fallback_title(sections)
    title = episode_title.strip() if episode_title and episode_title.strip() else fallback_title

    published_at = local_now()
    date_str = published_at.strftime("%Y-%m-%d %H:%M")
    entry_ids_str = ",".join(str(eid) for eid in entry_ids)
    affiliate_str = ",".join(affiliate_book_titles) if affiliate_book_titles else ""

    # _text() keeps "1,234" (entries 1 and 234) from being read as a number.
    row = [next_id, date_str, _text(title), _text(entry_ids_str), _text(affiliate_str)]
    worksheet.append_row(row, value_input_option="USER_ENTERED")

    # Mark entries as Used (freehand episodes have no entries to mark)
    if entry_ids:
        batch_update_backlog_statuses(spreadsheet, entry_ids, "Used")

    # Update affiliate book usage stats (Last_Used + Times_Used)
    if affiliate_book_titles:
        update_book_usage(spreadsheet, affiliate_book_titles)

    # Corpus write — must never be able to fail a publish. The episode above
    # is already recorded and entries already flipped to Used by this point;
    # a bad corpus_issues_dir or a filesystem error here just gets logged.
    try:
        _write_corpus_issue(
            spreadsheet, next_id, title, sections, entry_ids,
            affiliate_book_titles, section_entry_map, corpus_github,
            date_str=published_at.strftime("%Y-%m-%d"),
        )
    except Exception as e:
        logger.error("Corpus write failed for episode %s: %s", next_id, e)
        if warnings is not None:
            warnings.append(
                f"Episode {next_id} was published, but saving it to the "
                f"corpus repo failed: {e}"
            )

    # Clear the draft
    clear_draft(spreadsheet)

    # Return the episode ID so the success screen can offer to add the
    # episode's Substack link.
    return next_id


def _slugify(text):
    """Kebab-case a title for use as a corpus filename slug."""
    text = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return text or "untitled"


def _write_corpus_issue(
    spreadsheet, episode_id, title, sections, entry_ids,
    affiliate_book_titles, section_entry_map, corpus_github, date_str=None,
):
    """
    Commits the published issue to the nerdout-corpus repo as a markdown file
    with SCHEMA.md-shaped frontmatter, via GitHub's Contents API (this app
    runs on Streamlit Cloud, which has no local filesystem access to a
    corpus repo checkout). See SCHEMA.md in that repo for the field
    contract this must match.
    """
    corpus_github = corpus_github or {}
    token = corpus_github.get("token")
    repo = corpus_github.get("repo")
    branch = corpus_github.get("branch", "master")
    if not token or not repo:
        return  # Corpus GitHub credentials not configured — nothing to do.

    # Map each entry_id to the section it was published under.
    entry_to_section = {}
    for section_name, ids in (section_entry_map or {}).items():
        for eid in ids:
            entry_to_section[str(eid)] = section_name

    # Join entry_ids against the backlog for URL/Reflection/Category.
    backlog_by_id = {}
    if entry_ids:
        backlog_by_id = {str(row.get("ID")): row for row in read_backlog(spreadsheet)}

    sources = []
    for eid in entry_ids:
        backlog_row = backlog_by_id.get(str(eid), {})
        sources.append({
            "url": backlog_row.get("URL", ""),
            "section": entry_to_section.get(str(eid), ""),
            "reflection": backlog_row.get("Reflection", ""),
            "category": backlog_row.get("Category", ""),
        })

    # Same date as Published_Episodes.Publish_Date, which the substack_url
    # backfill uses to find this file again.
    date_str = date_str or local_now().strftime("%Y-%m-%d")
    slug = _slugify(title)

    frontmatter = {
        "title": title,
        "date": date_str,
        "slug": slug,
        "status": "published",
        "episode_id": episode_id,
        "substack_url": "",  # backfilled once the Substack link is added in the app
        "sources": sources,
        "affiliate_books": affiliate_book_titles or [],
        "tags": [],
        "positions": [],  # Sprint 2
    }
    fm_yaml = yaml.safe_dump(
        frontmatter, sort_keys=False, allow_unicode=True, default_flow_style=False
    )
    # Empty sections (a blank Closing, say) are skipped so they don't leave
    # stray blank lines in the archived issue.
    body = join_sections(sections)
    content = f"---\n{fm_yaml}---\n\n{body}\n"

    filename = f"{date_str}-{slug}.md"
    api_url = f"https://api.github.com/repos/{repo}/contents/issues/{filename}"
    payload = {
        "message": f"Publish: {title}",
        "content": base64.b64encode(content.encode("utf-8")).decode("ascii"),
        "branch": branch,
    }
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    response = requests.put(api_url, json=payload, headers=headers, timeout=15)
    if not response.ok:
        raise RuntimeError(
            f"GitHub API error ({response.status_code}) writing {filename}: "
            f"{response.text[:300]}"
        )


def update_corpus_substack_url(spreadsheet, episode_id, substack_url, corpus_github):
    """
    Backfills the substack_url frontmatter field on an already-published
    corpus issue, once the Substack link is added in the app.

    The corpus filename isn't stored anywhere — it's reconstructed from
    Published_Episodes' Title + Publish_Date, the same inputs
    _write_corpus_issue() used to build it in the first place, so no new
    state is needed to find the file again.

    Returns "updated", or why nothing changed: "not_configured",
    "no_episode" or "no_file".
    """
    corpus_github = corpus_github or {}
    token = corpus_github.get("token")
    repo = corpus_github.get("repo")
    branch = corpus_github.get("branch", "master")
    if not token or not repo or not episode_id or not substack_url:
        return "not_configured"  # Not configured, or nothing to backfill.

    episodes_ws = spreadsheet.worksheet(EPISODES_TAB)
    matching = [
        row for row in episodes_ws.get_all_records()
        if str(row.get("Episode_ID")) == str(episode_id)
    ]
    if not matching:
        return "no_episode"

    # If an ID was ever handed out twice, the newest row is the one just
    # published, so use the last match.
    title = matching[-1].get("Title", "")
    date_str = str(matching[-1].get("Publish_Date", ""))[:10]
    filename = f"{date_str}-{_slugify(title)}.md"

    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    api_url = f"https://api.github.com/repos/{repo}/contents/issues/{filename}"

    get_resp = requests.get(api_url, headers=headers, params={"ref": branch}, timeout=15)
    if get_resp.status_code == 404:
        return "no_file"  # Corpus file doesn't exist (e.g. corpus write wasn't configured at publish time).
    if not get_resp.ok:
        raise RuntimeError(
            f"GitHub API error ({get_resp.status_code}) fetching {filename}: "
            f"{get_resp.text[:300]}"
        )

    file_data = get_resp.json()
    current_content = base64.b64decode(file_data["content"]).decode("utf-8")
    m = re.match(r"^(---\n)(.*?\n)(---\n)(.*)$", current_content, re.S)
    if not m:
        raise RuntimeError(f"Could not parse frontmatter in {filename}")

    # Non-greedy match stops at the first "---\n", which is always the
    # legitimate closing delimiter even if the body later has a markdown
    # horizontal rule. group(4) is everything after it, preserved verbatim.
    frontmatter = yaml.safe_load(m.group(2))
    frontmatter["substack_url"] = substack_url
    new_fm_yaml = yaml.safe_dump(
        frontmatter, sort_keys=False, allow_unicode=True, default_flow_style=False
    )
    new_content = f"---\n{new_fm_yaml}---\n{m.group(4)}"

    payload = {
        "message": f"Backfill substack_url: {title}",
        "content": base64.b64encode(new_content.encode("utf-8")).decode("ascii"),
        "branch": branch,
        "sha": file_data["sha"],
    }
    put_resp = requests.put(api_url, json=payload, headers=headers, timeout=15)
    if not put_resp.ok:
        raise RuntimeError(
            f"GitHub API error ({put_resp.status_code}) updating {filename}: "
            f"{put_resp.text[:300]}"
        )
    return "updated"
