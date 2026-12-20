"""
page_links.py - Links that open the app on a chosen page.

Add ?page=capture to the app's address and it opens straight on Add Content,
so a home screen shortcut skips the menu. The other pages have their own
short names too, and the address bar follows the page you're on, so a
refresh keeps you where you were.
"""

from urllib.parse import urlsplit, urlunsplit

from constants import (
    PAGE_ADD_CONTENT,
    PAGE_CLUSTER_DRAFT,
    PAGE_DASHBOARD,
    PAGE_SETTINGS,
)

# The query parameter that names the page, as in ?page=capture.
PAGE_PARAM = "page"

# Short name in the address for each page. The first name listed for a page
# is the one the app writes into the address bar.
_SLUGS = {
    "dashboard": PAGE_DASHBOARD,
    "capture": PAGE_ADD_CONTENT,
    "add": PAGE_ADD_CONTENT,
    "draft": PAGE_CLUSTER_DRAFT,
    "settings": PAGE_SETTINGS,
}
CAPTURE_SLUG = "capture"


def page_from_slug(value):
    """
    The page a ?page= value names, or None when it names no page.

    Case and stray spaces are ignored. A list (a repeated parameter) uses
    its last value, the way Streamlit reads query parameters.
    """
    if isinstance(value, (list, tuple)):
        value = value[-1] if value else None
    if not isinstance(value, str):
        return None
    return _SLUGS.get(value.strip().lower())


def slug_for_page(page):
    """The short name the app writes into the address bar for a page."""
    for slug, name in _SLUGS.items():
        if name == page:
            return slug
    return None


def capture_url(current_url):
    """
    The address to save to a home screen: the app's own address with
    ?page=capture and nothing else after it.

    Streamlit Community Cloud runs the app inside a frame whose address ends
    in /~/+/, so that part is taken off to give the address you'd type.
    Returns None when there is no address to work from.
    """
    if not current_url:
        return None
    parts = urlsplit(current_url)
    if not parts.scheme or not parts.netloc:
        return None
    path = parts.path or "/"
    marker = path.find("/~/+")
    if marker != -1:
        path = path[:marker] or "/"
    if not path.endswith("/"):
        path += "/"
    return urlunsplit((parts.scheme, parts.netloc, path, f"{PAGE_PARAM}={CAPTURE_SLUG}", ""))
