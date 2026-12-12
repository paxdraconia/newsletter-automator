"""
draft_format.py - Builds a draft in the format Nerd Out actually ships.

No AI writes any of the draft text. The draft is assembled from what Alyn
already wrote (his reflections) plus link titles fetched from the pages, in
the layout of his published issues (checked against the Aug 26, Sep 2 and
Sep 9 2026 issues on alyn.substack.com):

    Happy Wednesday!

    > [Article title](https://...)

    His paragraph about it.

    > [Next article title](https://...)

    ...

    > Affiliate: [Book title](https://...)

    A line on why it matters.

    <footer from Settings>

No theme headings appear in the published text. The cluster names are only
labels for the editing boxes. Gemini's per-link summaries are reminders shown
beside the draft, never part of it.
"""

import re
from urllib.parse import urlparse

from constants import SECTION_INTRO, SECTION_CLOSING, SECTION_FOOTER


def _link_text(title):
    """Link text safe inside [...]: no newlines, square brackets escaped."""
    text = " ".join(str(title).split())
    return text.replace("[", "\\[").replace("]", "\\]")


def fallback_title(url):
    """The site name when a page title couldn't be fetched."""
    host = urlparse(url).netloc
    return host[4:] if host.startswith("www.") else (host or url)


# --- Labels for backlog ideas on the app's screens ---
#
# Backlog rows have no Title column. A row the research agent wrote (the
# book gap rows, for example) often has no URL and a short or empty
# Reflection, so the screens showed only its Category. Its hook is the
# opening sentence of its Summary, so that is what the screens show.

_MD_SPECIAL = re.compile(r"([\\`*_\[\]$~<>#|])")

# A sentence ends at . ? or ! (plus any closing quote or bracket) followed
# by a space. Ends that come too early ("R.S. Peters") are skipped.
_SENTENCE_END = re.compile(r"[.?!][\"'\u201d\u2019)\]]*(?=\s)")
_MIN_SENTENCE = 15


def _cell(value):
    """A sheet cell as stripped text; None and pandas' NaN become ""."""
    if value is None or (isinstance(value, float) and value != value):
        return ""
    return str(value).strip()


def md_escape(text):
    """Text shown as itself in Streamlit markdown ($ would start math)."""
    return _MD_SPECIAL.sub(r"\\\1", str(text))


def summary_hook(summary, limit=140):
    """
    The opening of a row's Summary: its first line, cut to the first
    sentence, and to `limit` characters at a word break. "" when empty.
    """
    text = _cell(summary)
    if not text:
        return ""
    line = " ".join(text.splitlines()[0].split())
    for match in _SENTENCE_END.finditer(line):
        if match.end() >= _MIN_SENTENCE:
            line = line[:match.end()]
            break
    if len(line) > limit:
        line = line[:limit].rsplit(" ", 1)[0].rstrip(" ,;:") + "\u2026"
    return line


def entry_label(entry):
    """
    What an idea is called on screen: its Summary hook, else the linked
    site's name, else the opening of its Reflection, else its ID. Plain
    text (escape it for markdown).
    """
    hook = summary_hook(entry.get("Summary"))
    if hook:
        return hook
    url = _cell(entry.get("URL"))
    if url:
        return fallback_title(url)
    hook = summary_hook(entry.get("Reflection"), limit=100)
    if hook:
        return hook
    return f"Entry {entry.get('ID', '?')}"


def entry_link(entry):
    """A markdown link to the row's URL, or "" when it has none (no dead link)."""
    url = _cell(entry.get("URL"))
    if not url:
        return ""
    return f"[{md_escape(fallback_title(url))}](<{url}>)"


def format_item(url, title, reflection):
    """
    One linked item: the title as a blockquoted link, then his reflection
    as the paragraph under it. A reflection-only entry is just the paragraph.
    """
    reflection = (str(reflection) if reflection is not None else "").strip()
    if not url:
        return reflection
    link = f"> [{_link_text(title or fallback_title(url))}]({url})"
    return f"{link}\n\n{reflection}" if reflection else link


def build_draft(selected_clusters, entries_lookup, url_titles=None,
                intro="", footer=""):
    """
    Returns the draft as a list of {"section", "content"} dicts:
    Intro (the Settings intro only, no generated text), one box per selected
    cluster with its items in order, an empty Closing, and the Settings
    footer if there is one.
    """
    url_titles = url_titles or {}
    sections = [{"section": SECTION_INTRO, "content": (intro or "").strip()}]
    for cluster in selected_clusters:
        items = []
        for eid in cluster["entry_ids"]:
            entry = entries_lookup.get(eid)
            if not entry:
                continue
            url = str(entry.get("URL", "") or "").strip()
            items.append(format_item(url, url_titles.get(url), entry.get("Reflection", "")))
        sections.append({
            "section": cluster["cluster_name"],
            "content": "\n\n".join(i for i in items if i),
        })
    sections.append({"section": SECTION_CLOSING, "content": ""})
    if footer and str(footer).strip():
        sections.append({"section": SECTION_FOOTER, "content": str(footer).strip()})
    return sections


def format_affiliate(books):
    """
    The affiliate pick(s), as in the Sep 9 issue: a blockquoted
    "Affiliate:" link, then his blurb for the book.
    """
    parts = []
    for book in books:
        title = book.get("title", "")
        link = book.get("link", "")
        desc = (book.get("description") or "").strip()
        if link:
            line = f"> Affiliate: [{_link_text(title)}]({link})"
        else:
            line = f"> Affiliate: **{title}** (add the affiliate link in Settings)"
        parts.append(f"{line}\n\n{desc}" if desc else line)
    return "\n\n".join(parts)


def join_sections(sections):
    """The publishable text: non-empty sections, a blank line apart."""
    return "\n\n".join(
        s["content"].strip() for s in sections if str(s.get("content", "")).strip()
    )
