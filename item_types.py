"""
item_types.py - What kind of thing each backlog item is.

The backlog holds four kinds of items, and Cluster & Draft treats them
differently:

    Idea      an episode idea, usually a reflection with no link
    Article   a link: supporting evidence or an interesting read
    Story     a personal story to weave into an episode
    Research  a question that needs more research before it's usable

Clustering used to weigh every item the same, so it often grouped several
episode ideas together with no evidence. Now each cluster is built around
one idea, and the type decides which item is the anchor.

The sheet has no Type column yet. If one is added, its value wins.
Otherwise the type is worked out from the row:

    * a Summary or Reflection that starts with "Story", or a Reflection
      that opens like "recount the ... story", is a Story
    * no link and Needs_Research ticked, a Reflection that starts with
      "Research", or a Reflection whose first sentence is a question,
      is Research
    * anything else with no link is an Idea
    * anything with a link is an Article
"""

import re

TYPE_IDEA = "Idea"
TYPE_ARTICLE = "Article"
TYPE_STORY = "Story"
TYPE_RESEARCH = "Research"

# Order used on screen: the idea first, then what supports it.
ITEM_TYPES = [TYPE_IDEA, TYPE_ARTICLE, TYPE_STORY, TYPE_RESEARCH]

# How each type is named on screen.
TYPE_LABELS = {
    TYPE_IDEA: "Episode idea",
    TYPE_ARTICLE: "Article",
    TYPE_STORY: "Story",
    TYPE_RESEARCH: "Needs research",
}

# Words a Type cell might hold, mapped to a type.
_TYPE_WORDS = {
    "idea": TYPE_IDEA,
    "episode idea": TYPE_IDEA,
    "episode": TYPE_IDEA,
    "article": TYPE_ARTICLE,
    "evidence": TYPE_ARTICLE,
    "link": TYPE_ARTICLE,
    "story": TYPE_STORY,
    "personal story": TYPE_STORY,
    "research": TYPE_RESEARCH,
    "needs research": TYPE_RESEARCH,
    "question": TYPE_RESEARCH,
}

_STORY_START = re.compile(r"^\s*story\b", re.IGNORECASE)
_STORY_ASK = re.compile(
    r"^\s*(recount|retell|relate|tell|share)\b.{0,60}\bstory\b", re.IGNORECASE
)
_RESEARCH_START = re.compile(r"^\s*research\b", re.IGNORECASE)
_QUESTION_START = re.compile(
    r"^\s*(what|how|why|does|do|is|are|can|could|should|where|when|who|which)\b",
    re.IGNORECASE,
)
_FIRST_SENTENCE = re.compile(r"^(.*?[.?!])(\s|$)", re.DOTALL)


def _cell(value):
    """A sheet cell as stripped text; None and pandas' NaN become ""."""
    if value is None or (isinstance(value, float) and value != value):
        return ""
    return str(value).strip()


def _is_ticked(value):
    """Needs_Research comes back as TRUE, "TRUE", True or "true"."""
    return _cell(value).lower() in ("true", "yes", "1")


def _first_sentence(text):
    line = text.splitlines()[0] if text else ""
    match = _FIRST_SENTENCE.match(line)
    return match.group(1) if match else line


def normalize_type(value):
    """A Type cell's value as one of ITEM_TYPES, or "" if it isn't one."""
    return _TYPE_WORDS.get(" ".join(_cell(value).lower().split()), "")


def infer_type(entry):
    """The item's type: the Type column if it has a known value, else a guess."""
    stated = normalize_type(entry.get("Type"))
    if stated:
        return stated

    url = _cell(entry.get("URL"))
    reflection = _cell(entry.get("Reflection"))
    summary = _cell(entry.get("Summary"))

    if _STORY_START.match(summary) or _STORY_START.match(reflection) \
            or _STORY_ASK.search(reflection):
        return TYPE_STORY

    first = _first_sentence(reflection)
    if _RESEARCH_START.match(reflection):
        return TYPE_RESEARCH
    if not url and (
        _is_ticked(entry.get("Needs_Research"))
        or first.rstrip().endswith("?")
        or (_QUESTION_START.match(first) and not first.rstrip().endswith("."))
    ):
        return TYPE_RESEARCH

    return TYPE_ARTICLE if url else TYPE_IDEA


def with_types(entries):
    """Copies of the entries with "Type" set to each one's (inferred) type."""
    return [dict(e, Type=infer_type(e)) for e in entries]


def type_counts(entries):
    """{type: count} in ITEM_TYPES order, leaving out types with none."""
    counts = {t: 0 for t in ITEM_TYPES}
    for e in entries:
        counts[infer_type(e)] += 1
    return {t: n for t, n in counts.items() if n}


def describe_counts(counts):
    """{"Idea": 5, "Article": 16} as "5 episode ideas, 16 articles"."""
    names = {
        TYPE_IDEA: ("episode idea", "episode ideas"),
        TYPE_ARTICLE: ("article", "articles"),
        TYPE_STORY: ("story", "stories"),
        TYPE_RESEARCH: ("research question", "research questions"),
    }
    parts = []
    for t in ITEM_TYPES:
        n = counts.get(t, 0)
        if n:
            parts.append(f"{n} {names[t][0] if n == 1 else names[t][1]}")
    return ", ".join(parts)
