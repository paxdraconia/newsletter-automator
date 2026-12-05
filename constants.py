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

# Counters that are bumped (never reset) so widgets get fresh keys when their
# content is replaced. A keyed Streamlit widget ignores a new value= once its
# key exists, which is why a regenerated draft used to show the old text and
# a new clustering run kept the previous run's checkbox ticks.
SK_DRAFT_VERSION = "_draft_version"
SK_CLUSTER_RUN = "_cluster_run"
SK_AFFILIATE_RUN = "_affiliate_run"

# Cross-poster session keys
SK_XP_SOURCE = "xp_source_content"
SK_XP_SUBSTACK_URL = "xp_substack_url"
SK_XP_LINKEDIN_DRAFT = "xp_linkedin_draft"
SK_XP_THREADS_DRAFT = "xp_threads_draft"
SK_XP_FROM_EPISODE = "xp_from_episode"   # True when arrived via post-publish button
SK_XP_EPISODE_ID = "xp_episode_id"       # Episode_ID of the source episode
SK_XP_DRY_RUN = "xp_dry_run"
SK_XP_LAST_RESULT = "xp_last_result"     # Last post_now result for inline feedback
SK_XP_WRITE_MODE = "xp_write_mode"       # XP_MODE_AI or XP_MODE_FREEHAND
SK_XP_POST_LINKEDIN = "xp_post_linkedin"  # Channel opt-in checkbox
SK_XP_POST_THREADS = "xp_post_threads"    # Channel opt-in checkbox
SK_XP_POSTED_FINGERPRINT = "xp_posted_fingerprint"  # What was last really posted

# Cross-post widget keys whose text should survive switching pages. Streamlit
# deletes a widget's state when the page that draws it isn't shown, which is
# how drafted posts vanished after a trip to another page.
XP_PERSISTED_WIDGET_KEYS = [
    SK_XP_SOURCE,
    SK_XP_SUBSTACK_URL,
    SK_XP_LINKEDIN_DRAFT,
    SK_XP_THREADS_DRAFT,
    SK_XP_WRITE_MODE,
    SK_XP_POST_LINKEDIN,
    SK_XP_POST_THREADS,
]

# Cross-post content authoring modes. Freehand skips Gemini entirely so
# writing your own post doesn't burn tokens.
XP_MODE_AI = "Generate with AI"
XP_MODE_FREEHAND = "Write my own"

# Flash state set by publish, read by the next Cluster & Draft render.
# Holds {"episode_id": int, "source_content": str} so we can offer a
# "Cross-Post This Episode" handoff once on the success screen.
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
]

# Keys to clear when resetting a cross-post draft
XP_SESSION_KEYS = [
    SK_XP_SOURCE,
    SK_XP_SUBSTACK_URL,
    SK_XP_LINKEDIN_DRAFT,
    SK_XP_THREADS_DRAFT,
    SK_XP_FROM_EPISODE,
    SK_XP_EPISODE_ID,
    SK_XP_LAST_RESULT,
    SK_XP_WRITE_MODE,
    SK_XP_POSTED_FINGERPRINT,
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
PAGE_CROSS_POST = "Cross-Post"
PAGE_SETTINGS = "Settings"
ALL_PAGES = [
    PAGE_DASHBOARD,
    PAGE_ADD_CONTENT,
    PAGE_CLUSTER_DRAFT,
    PAGE_CROSS_POST,
    PAGE_SETTINGS,
]

# --- Cross-poster ---
CHANNEL_LINKEDIN = "linkedin"
CHANNEL_THREADS = "threads"
CROSS_POST_CHANNELS = [CHANNEL_LINKEDIN, CHANNEL_THREADS]

# Status enum for Pending_CrossPosts rows (per channel)
XP_STATUS_PENDING = "pending"
XP_STATUS_PROCESSING = "processing"
XP_STATUS_POSTED = "posted"
XP_STATUS_FAILED = "failed"
XP_STATUS_CANCELLED = "cancelled"

# Hard cap on a single Threads segment (per Threads docs)
THREADS_CHAR_LIMIT = 500
THREADS_SEGMENT_DELIMITER = "---THREAD---"

# LinkedIn target word band (soft, enforced via prompt + UI hint, not API)
LINKEDIN_TARGET_MIN_WORDS = 150
LINKEDIN_TARGET_MAX_WORDS = 250
