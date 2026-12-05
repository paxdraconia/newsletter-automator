"""
gemini.py - Gemini AI operations for clustering and draft generation.

This module handles all interactions with the Gemini API. The Streamlit UI
(app.py) calls these functions instead of talking to Gemini directly.

How it works:
- We send the user's collected links and reflections to Gemini
- Gemini groups them into topic clusters (semantic similarity)
- For each link in a draft, Gemini writes a short reminder of what the
  source was about (summary + key points). It never writes the draft itself:
  see draft_format.py.
"""

import json
import logging
import requests
from bs4 import BeautifulSoup
from google import genai
from config import get_gemini_api_key
from constants import GEMINI_MODEL

logger = logging.getLogger(__name__)


def _call_gemini(client, prompt, response_schema, result_key):
    """Call Gemini with structured JSON output.

    Shared wrapper for all Gemini API calls in this module. Handles
    error logging and JSON parsing in one place.

    Args:
        client: The genai Client instance
        prompt: The prompt string to send
        response_schema: JSON schema dict for structured output
        result_key: The top-level key to extract from the JSON response

    Returns:
        A tuple of (result, error_message). On success, result is the parsed
        list or dict and error_message is None. On failure, result is None
        and error_message is a string describing the error.
    """
    try:
        response = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=prompt,
            config={
                "response_mime_type": "application/json",
                "response_schema": response_schema,
            },
        )
        result = json.loads(response.text)
        return result[result_key], None
    except Exception as e:
        logger.error("Gemini API error (%s): %s", result_key, e)
        return None, str(e)


def get_gemini_client():
    """
    Creates and returns a Gemini API client.

    Returns the client, or None if the API key is not configured.
    """
    api_key = get_gemini_api_key()
    if not api_key:
        return None
    return genai.Client(api_key=api_key)


# Gemini takes audio inline up to about 20 MB per request. The recorder
# saves 16 kHz WAV, about 2 MB a minute, so this is roughly nine minutes.
AUDIO_INLINE_LIMIT = 18 * 1024 * 1024


def transcribe_audio(audio_bytes, mime_type="audio/wav"):
    """
    Types out what was said in a voice recording, for the reflection box.

    Gemini is asked for the words as spoken and nothing else: no summary,
    no tidying into prose, no added text. Alyn edits the transcript himself.

    Returns (text, error). (None, None) if no API key is configured.
    """
    if not audio_bytes:
        return None, "The recording was empty."
    if len(audio_bytes) > AUDIO_INLINE_LIMIT:
        return None, "That recording is too long to send in one go. Try a shorter one."
    client = get_gemini_client()
    if not client:
        return None, None
    from google.genai import types

    prompt = (
        "Transcribe this voice note word for word, in the speaker's own words. "
        "Return only the transcript. Do not summarize, rephrase, add a title, "
        "or add anything that wasn't said. Add normal punctuation and "
        "paragraph breaks where the speaker pauses between thoughts. Leave out "
        "filler sounds like um and uh. If nothing intelligible was said, "
        "return an empty string."
    )
    try:
        response = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=[prompt, types.Part.from_bytes(data=audio_bytes, mime_type=mime_type)],
        )
        return (response.text or "").strip(), None
    except Exception as e:
        logger.error("Gemini API error (transcribe): %s", e)
        return None, str(e)


# How much page text to send Gemini per link. Enough for the gist of an
# article or a podcast's show notes, small enough to keep one call cheap.
PAGE_TEXT_LIMIT = 6000


def fetch_page(url):
    """
    Fetches a page's <title> and its readable text.

    Returns {"title": str|None, "text": str}. Never raises: a timeout, a
    non-HTML page or a blocked request just gives {"title": None, "text": ""}.
    """
    empty = {"title": None, "text": ""}
    try:
        response = requests.get(
            url,
            timeout=8,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0.0.0 Safari/537.36"
                )
            },
            allow_redirects=True,
        )
        response.raise_for_status()
        if "html" not in response.headers.get("Content-Type", ""):
            return empty

        soup = BeautifulSoup(response.text, "html.parser")
        title = None
        if soup.find("title"):
            # get_text, not .string: .string is None when <title> has
            # nested elements (common on YouTube and news sites).
            title = soup.find("title").get_text(strip=True) or None

        description = ""
        meta = soup.find("meta", attrs={"name": "description"}) or soup.find(
            "meta", attrs={"property": "og:description"}
        )
        if meta and meta.get("content"):
            description = meta["content"].strip()

        for tag in soup(["script", "style", "noscript", "nav", "header", "footer", "aside", "form"]):
            tag.decompose()
        body = soup.find("article") or soup.find("main") or soup.body or soup
        text = " ".join(body.get_text(" ", strip=True).split())
        if description and description not in text:
            text = f"{description} {text}"
        return {"title": title, "text": text[:PAGE_TEXT_LIMIT]}
    except Exception:
        return empty


def fetch_url_title(url):
    """The page's <title>, or None. Kept for callers that only need the title."""
    return fetch_page(url)["title"]


def fetch_all_pages(entries_lookup):
    """
    Fetches title and text for every distinct URL in the entries, in parallel.

    Returns {url: {"title": str|None, "text": str}}.
    """
    urls = []
    for entry in entries_lookup.values():
        url = str(entry.get("URL", "") or "").strip()
        if url and url not in urls:
            urls.append(url)
    if not urls:
        return {}

    # Parallel: one at a time meant a draft with a dozen slow sites waited
    # a minute before anything else happened.
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=min(8, len(urls))) as pool:
        pages = list(pool.map(fetch_page, urls))
    return dict(zip(urls, pages))


def fetch_all_titles(entries_lookup):
    """{url: title or None} for every URL in the entries."""
    return {url: page["title"] for url, page in fetch_all_pages(entries_lookup).items()}


UNCLUSTERED_NAME = "Unclustered"


def reconcile_clusters(clusters, entries):
    """
    Checks Gemini's clusters against the entries it was given.

    Gemini is told every entry belongs to exactly one cluster, but nothing
    enforced it: an entry it skipped silently vanished from the page, and an
    entry in two clusters was queued and published twice. This:
      * drops IDs that weren't in the input,
      * keeps an entry only in the first cluster that lists it,
      * collects skipped entries into an "Unclustered" group, and
      * makes cluster names unique (they become section names).

    IDs are matched as strings but returned with the type used in `entries`.

    Returns (clusters, missing_ids) where missing_ids are the entries Gemini
    left out (now in the Unclustered group).
    """
    by_key = {str(e["ID"]): e["ID"] for e in entries}
    seen = set()
    used_names = set()
    cleaned = []
    for cluster in clusters or []:
        ids = []
        for raw_id in cluster.get("entry_ids", []):
            key = str(raw_id)
            if key in by_key and key not in seen:
                seen.add(key)
                ids.append(by_key[key])
        if not ids:
            continue
        name = str(cluster.get("cluster_name") or "Untitled").strip() or "Untitled"
        base, n = name, 2
        while name in used_names:
            name = f"{base} ({n})"
            n += 1
        used_names.add(name)
        cleaned.append({
            "cluster_name": name,
            "description": cluster.get("description", ""),
            "entry_ids": ids,
        })

    missing = [by_key[k] for k in by_key if k not in seen]
    if missing:
        name = UNCLUSTERED_NAME
        n = 2
        while name in used_names:
            name = f"{UNCLUSTERED_NAME} ({n})"
            n += 1
        cleaned.append({
            "cluster_name": name,
            "description": "Entries Gemini didn't put in any theme.",
            "entry_ids": missing,
        })
    return cleaned, missing


def cluster_entries(entries, publication_name="Nerd Out"):
    """
    Takes a list of backlog entries and asks Gemini to group them into
    topic clusters.

    Args:
        entries: A list of dicts, each with keys: ID, URL, Reflection, Category
                 (filtered to New/Reviewed status entries)

    Returns:
        A list of cluster dicts on success:
        [
            {
                "cluster_name": "AI in Education",
                "description": "Articles about how AI is changing learning...",
                "entry_ids": [1, 3, 7]
            },
            ...
        ]
        Returns (result, error) tuple. On failure, result is None and error
        is a string. Returns (None, None) if the API key is not configured.
    """
    client = get_gemini_client()
    if not client:
        return None, None

    # Build the prompt with the user's entries
    entries_text = ""
    for entry in entries:
        entries_text += (
            f"- ID: {entry['ID']}\n"
            f"  URL: {entry['URL']}\n"
            f"  Category: {entry['Category']}\n"
            f"  Reflection: {entry['Reflection']}\n\n"
        )

    prompt = f"""You are helping organize links for a newsletter called "{publication_name}."

Here are the collected links and the curator's reflections on each:

{entries_text}

Your task: Group these entries into 3-6 topic clusters based on thematic
similarity. Each cluster should have a clear, catchy name that could work
as a newsletter section heading.

Rules:
- Every entry must belong to exactly one cluster.
- Aim for 3-6 clusters. If there are fewer than 6 entries, use fewer clusters.
- The cluster name should be engaging (like a newsletter section title).
- The description should be 1-2 sentences explaining the common thread.
- Return the entry IDs (as integers) for each cluster.
"""

    # JSON schema for structured output — forces Gemini to return valid,
    # parseable JSON matching this exact structure. No fragile text parsing needed.
    response_schema = {
        "type": "object",
        "properties": {
            "clusters": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "cluster_name": {
                            "type": "string",
                            "description": "A catchy section heading for this cluster",
                        },
                        "description": {
                            "type": "string",
                            "description": "1-2 sentences on the common thread",
                        },
                        "entry_ids": {
                            "type": "array",
                            "items": {"type": "integer"},
                            "description": "The IDs of entries in this cluster",
                        },
                    },
                    "required": ["cluster_name", "description", "entry_ids"],
                },
            }
        },
        "required": ["clusters"],
    }

    return _call_gemini(client, prompt, response_schema, "clusters")


def suggest_affiliate_books(clusters, book_ledger_entries, publication_name="Nerd Out"):
    """
    Asks Gemini to score each book in the Book Ledger for relevance to the
    episode's topic clusters. Returns a ranked list of suggestions.

    Gemini only handles relevance scoring. Recency weighting (how recently a
    book was used) is applied separately in app.py using the Last_Used and
    Times_Used fields from the Book Ledger.

    Args:
        clusters: List of selected cluster dicts with cluster_name, description
        book_ledger_entries: List of dicts from read_book_ledger() — each has
                            Title, Link, Categories, Description, Store,
                            Last_Used, Times_Used

    Returns:
        A list of suggestion dicts on success, sorted by relevance:
        [
            {"title": "Book Title", "relevance_score": 0.92,
             "reasoning": "Directly relates to..."},
            ...
        ]
        Returns (result, error) tuple. On failure, result is None and error
        is a string. Returns (None, None) if the API key is not configured.
    """
    client = get_gemini_client()
    if not client:
        return None, None

    # Build cluster context for the prompt
    clusters_text = ""
    for cluster in clusters:
        clusters_text += (
            f"- {cluster['cluster_name']}: {cluster['description']}\n"
        )

    # Build book catalog for the prompt (exclude usage stats — that's handled
    # in Python, not by Gemini, to keep the scoring purely about relevance)
    books_text = ""
    for book in book_ledger_entries:
        books_text += (
            f"- Title: {book.get('Title', 'Untitled')}\n"
            f"  Category: {book.get('Categories', 'N/A')}\n"
            f"  Description: {book.get('Description', 'N/A')}\n\n"
        )

    prompt = f"""You are helping select affiliate book recommendations for a newsletter
called "{publication_name}" — a curated digest about tech, learning, design, and culture.

The current episode covers these themes:
{clusters_text}

Here is the book catalog:
{books_text}

Score each book from 0.0 to 1.0 on how relevant it is to THIS episode's themes.
- 0.8-1.0: Directly related to a cluster topic
- 0.5-0.7: Somewhat related, tangential connection
- 0.2-0.4: Loosely related at best
- 0.0-0.1: No meaningful connection

For each book, provide:
- title: The exact book title as given
- relevance_score: A float from 0.0 to 1.0
- reasoning: A brief 1-sentence explanation of why this score

Return ALL books, even those with low relevance scores.
"""

    response_schema = {
        "type": "object",
        "properties": {
            "suggestions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {
                            "type": "string",
                            "description": "The exact book title",
                        },
                        "relevance_score": {
                            "type": "number",
                            "description": "Relevance score 0.0-1.0",
                        },
                        "reasoning": {
                            "type": "string",
                            "description": "Brief explanation of the score",
                        },
                    },
                    "required": ["title", "relevance_score", "reasoning"],
                },
            }
        },
        "required": ["suggestions"],
    }

    return _call_gemini(client, prompt, response_schema, "suggestions")


def summarize_entries(entries, pages, publication_name="Nerd Out"):
    """
    Asks Gemini for a short reminder of what each linked article or podcast
    was about: one or two sentences, then two or three key points.

    These are reminders for Alyn while he writes. They are shown beside the
    draft and never become part of it. Gemini gets the page text we fetched
    (it can't open links itself) and is told to report only what the source
    says, with no commentary. The reflection is deliberately not sent, so the
    reminder can't drift into rewriting his take.

    Args:
        entries: list of backlog entry dicts (ID, URL, ...)
        pages: {url: {"title": str|None, "text": str}} from fetch_all_pages()

    Returns (result, error). result is
        {str(entry_id): {"summary": str, "key_points": [str], "read_page": bool}}
    Entries with no URL are skipped. (None, None) if no API key.
    """
    with_urls = [e for e in entries if str(e.get("URL", "") or "").strip()]
    if not with_urls:
        return {}, None

    client = get_gemini_client()
    if not client:
        return None, None

    blocks = []
    for entry in with_urls:
        url = str(entry["URL"]).strip()
        page = pages.get(url) or {}
        text = (page.get("text") or "").strip()
        blocks.append(
            f"### ID {entry['ID']}\n"
            f"URL: {url}\n"
            f"Title: {page.get('title') or '(unknown)'}\n"
            f"Page text:\n{text if text else '(the page could not be read)'}\n"
        )

    prompt = f"""You are helping the writer of a newsletter called "{publication_name}"
remember what each source he saved was about. He writes all of the newsletter
himself. Your notes are private reminders for him, shown next to his draft.

For each source below, write:
- summary: one or two plain sentences on what the article or podcast is about.
- key_points: two or three short points the source itself makes.

Rules:
- Report only what the source says. No opinions, no commentary, no advice,
  no "why this matters", no hype, no calls to action.
- Plain, neutral wording. No em dashes.
- If the page text says "(the page could not be read)" or is too thin to tell,
  set read_page to false, base the summary on the title only, start it with
  "From the title only:", and give no key points.
- Return one item per source, using its ID.

Sources:

{chr(10).join(blocks)}
"""

    response_schema = {
        "type": "object",
        "properties": {
            "reminders": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "integer"},
                        "summary": {"type": "string"},
                        "key_points": {"type": "array", "items": {"type": "string"}},
                        "read_page": {"type": "boolean"},
                    },
                    "required": ["id", "summary", "key_points", "read_page"],
                },
            }
        },
        "required": ["reminders"],
    }

    reminders, error = _call_gemini(client, prompt, response_schema, "reminders")
    if reminders is None:
        return None, error
    wanted = {str(e["ID"]) for e in with_urls}
    result = {}
    for item in reminders:
        if str(item.get("id")) not in wanted:
            continue
        result[str(item.get("id"))] = {
            "summary": str(item.get("summary", "")).strip(),
            "key_points": [str(p).strip() for p in item.get("key_points", []) if str(p).strip()],
            "read_page": bool(item.get("read_page", True)),
        }
    return result, None
