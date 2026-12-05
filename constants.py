"""
constants.py - Shared constants for the Newsletter Automator.

All magic strings, session state keys, and repeated values live here.
Import what you need instead of scattering string literals across files.
"""

# --- App ---
APP_TITLE = "Newsletter Automator"

# --- Gemini AI ---
# The "-latest" alias rather than a pinned version: a pinned gemini-2.5-pro
# was retired for new API keys mid-2026 and started returning 404, and a
# pinned flash will age out the same way. Publishing failing because a model
# name expired is a bad way to discover that.
GEMINI_MODEL = "gemini-flash-latest"

# --- Draft section names ---
# Used when building, editing, and publishing newsletter drafts.
SECTION_INTRO = "Intro"
SECTION_FOOTER = "Footer"
SECTION_CLOSING = "Closing"
SECTION_AFFILIATE = "Affiliate Picks"

# --- Session state keys ---
# Centralised here so a typo becomes an ImportError instead of a silent bug.
SK_CLUSTERS = "clusters"
SK_CLUSTER_ENTRIES = "cluster_entries"
SK_SELECTED_CLUSTERS = "selected_clusters"
SK_DRAFT_SECTIONS = "draft_sections"
SK_SECTION_ENTRY_MAP = "section_entry_map"
SK_DRAFT_ENTRIES_LOOKUP = "draft_entries_lookup"
SK_DRAFT_ENTRY_IDS = "draft_entry_ids"
SK_SHOW_PREVIEW = "show_preview"
SK_CONFIRM_PUBLISH = "confirm_publish"
SK_AFFILIATE_SUGGESTIONS = "affiliate_suggestions"
SK_AFFILIATE_BOOK_TITLES = "affiliate_book_titles"
SK_DRAFT_CLUSTERS = "draft_clusters"     # Clusters the current draft was built from
SK_CLUSTER_MISSING = "cluster_missing"   # Entry IDs Gemini left out of every cluster
SK_DRAFT_REMINDERS = "draft_reminders"   # {str(entry_id): {"summary", "key_points", "read_page"}}
SK_DRAFT_TITLES = "draft_titles"         # {url: page title} for the reminder panel

# Counters that are bumped (never reset) so widgets get fresh keys when their
# content is replaced. A keyed Streamlit widget ignores a new value= once its
# key exists, which is why a regenerated draft used to show the old text and
# a new clustering run kept the previous run's checkbox ticks.
SK_DRAFT_VERSION = "_draft_version"
SK_CLUSTER_RUN = "_cluster_run"
SK_AFFILIATE_RUN = "_affiliate_run"

# Flash state set by publish, read by the next Cluster & Draft render.
# Holds {"episode_id": int, "warnings": [str]} for the success screen, where
# the Substack link for the new episode can be added.
SK_JUST_PUBLISHED = "just_published"

# Keys to clear when resetting a draft (Clear Draft + after Publish)
DRAFT_SESSION_KEYS = [
    SK_DRAFT_SECTIONS,
    SK_CLUSTERS,
    SK_CLUSTER_ENTRIES,
    SK_SELECTED_CLUSTERS,
    SK_SHOW_PREVIEW,
    SK_SECTION_ENTRY_MAP,
    SK_DRAFT_ENTRIES_LOOKUP,
    SK_DRAFT_ENTRY_IDS,
    SK_CONFIRM_PUBLISH,
    SK_AFFILIATE_SUGGESTIONS,
    SK_AFFILIATE_BOOK_TITLES,
    SK_DRAFT_CLUSTERS,
    SK_CLUSTER_MISSING,
    SK_DRAFT_REMINDERS,
    SK_DRAFT_TITLES,
]

# --- Content categories ---
DEFAULT_CATEGORIES = [
    "Tech", "Science", "Culture", "Business", "AI/ML",
    "Programming", "L&D", "Fun", "Other",
]

# --- Backlog statuses ---
VALID_STATUSES = ["New", "Reviewed", "Queued", "Used", "Archived"]

# --- Page navigation ---
PAGE_DASHBOARD = "Dashboard"
PAGE_ADD_CONTENT = "Add Content"
PAGE_CLUSTER_DRAFT = "Cluster & Draft"
PAGE_SETTINGS = "Settings"
ALL_PAGES = [
    PAGE_DASHBOARD,
    PAGE_ADD_CONTENT,
    PAGE_CLUSTER_DRAFT,
    PAGE_SETTINGS,
]
