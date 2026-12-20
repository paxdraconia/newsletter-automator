# Newsletter Automator

A Streamlit app for managing newsletter content using Google Sheets as a database. Gemini groups your saved links and writes short reminders of what each one was about; the draft itself is built from your own reflections.

## Features

- **Episodes built around your ideas** — Each backlog item is an episode idea, an article, a story or a research question. Gemini builds one cluster per episode idea, pairs it with the articles and stories that fit, and suggests a research prompt for the gaps. It never puts two ideas in one cluster. The app guesses each item's type; the Type column (set on Add Content or the Dashboard) fixes a wrong guess
- **Add or set aside while you draft** — Cluster & Draft has a box for a link you just found (straight into the cluster you're working on) and a Won't use button that archives an item, with your reason if you give one
- **Drafts built from your reflections** — Each link becomes a quoted title link with your reflection under it, in the Nerd Out issue format. No AI-written commentary, intro or closing
- **Reminders, not rewrites** — Gemini writes a one or two sentence summary and key points for each link, shown in a collapsed panel under your writing
- **Say your reflection** — A record button sits right under the Reflection box on Add Content. Gemini types out what you said and adds it to whatever is already in the box, for you to edit before saving
- **Affiliate book recommendations** — Gemini scores your book catalog for relevance, with recency weighting
- **Cross-device persistence** — Start a draft on your PC, finish on your phone (Google Sheets as backend)
- **Multi-publication support** — Manage multiple newsletters from one app
- **One-click Streamlit Cloud deployment** — Works locally and in the cloud with zero code changes

## Prerequisites

- **Python 3.10+**
- **A Google account** (your regular Gmail/Google account)
- **A Google AI Studio account** (for Gemini AI features) — get a key at [aistudio.google.com/apikey](https://aistudio.google.com/apikey)

## Setup Guide

### Step 1: Install Python Dependencies

```bash
pip install -r requirements.txt
```

### Step 2: Set Up Google Cloud (Service Account)

A "service account" is like a robot Google account that your app uses to read/write Google Sheets.

1. Go to [Google Cloud Console](https://console.cloud.google.com/)
2. Click **Select a project** > **New Project**
3. Name it something like `newsletter-automator` and click **Create**

#### Enable the APIs

4. Go to **APIs & Services** > **Library**
5. Search for **Google Sheets API** and click **Enable**
6. Search for **Google Drive API** and click **Enable**

#### Create the Service Account

7. Go to **APIs & Services** > **Credentials**
8. Click **+ Create Credentials** > **Service Account**
9. Name it `newsletter-bot` and click **Create and Continue**
10. Skip the "Grant access" steps — click **Done**

#### Download the JSON Key

11. Click on the service account email in the list
12. Go to the **Keys** tab > **Add Key** > **Create new key** > **JSON** > **Create**
13. **Keep this file safe** — move it somewhere secure, NOT inside this project folder

#### Note the Service Account Email

14. Copy the service account email (e.g., `newsletter-bot@your-project.iam.gserviceaccount.com`)

### Step 3: Create Your Google Sheet

1. Go to [Google Sheets](https://sheets.google.com/) and create a new spreadsheet
2. Name it exactly: **NerdOut_DB** (or `YourName_DB` for a custom publication)
3. Click **Share** > paste the service account email > set to **Editor** > **Share**

The app will automatically create the required tabs on first run.

### Step 4: Configure Local Development

1. Copy the template:
   ```bash
   cp .env.template .env
   ```

2. Fill in your values:
   ```
   GOOGLE_SERVICE_ACCOUNT_FILE=C:/Users/yourname/path/to/your-key.json
   GEMINI_API_KEY=your-gemini-api-key-here
   ```

### Step 5: Run the App

```bash
streamlit run app.py
```

## Deploying to Streamlit Community Cloud

1. **Push to GitHub** (make sure `.gitignore` is committed first!)
2. Go to [share.streamlit.io](https://share.streamlit.io/) > **New app** > connect your repo
3. Set the main file to `app.py`
4. Go to **Settings** > **Secrets** and paste values following `.streamlit/secrets.toml.template`

### Capture link for your phone

Add `?page=capture` to the app's address and it opens straight on Add Content.
The Settings page shows the full address to copy. To put it on an Android home
screen, open it in Chrome, tap the three dots menu, tap **Add to Home screen**,
then **Add**. The other pages have short names too: `dashboard`, `draft` and
`settings`. The link can't speed up the app waking after Streamlit Cloud puts
it to sleep.

## Project Structure

| File | Purpose |
|---|---|
| `app.py` | Streamlit UI — page rendering and user interaction |
| `config.py` | Authentication — credential loading for local + cloud |
| `sheets.py` | Data layer — all Google Sheets CRUD operations |
| `gemini.py` | AI layer — Gemini API for clustering, per-link reminders, and book suggestions |
| `item_types.py` | Works out whether a backlog item is an episode idea, article, story or research question |
| `draft_format.py` | Builds the draft from your reflections in the issue format (no AI) |
| `kinney-voice/SKILL.md` | The kinney-voice style guide (the Claude skill's source; the app no longer reads it) |
| `page_links.py` | Links that open a chosen page, like the `?page=capture` link |
| `constants.py` | Shared constants — session keys, section names, defaults |
| `tests/` | Pytest suite for the data layer (see Running Tests) |
| `requirements.txt` | Python dependencies |
| `.env.template` | Template for local development secrets |
| `.streamlit/secrets.toml.template` | Template for Streamlit Cloud secrets |
| `starter_books.json.template` | Template for bulk book import (optional) |

## Running Tests

```bash
pytest
```

The suite covers the data layer — the publish path, the nerdout-corpus write,
and the `substack_url` backfill — against in-memory fakes. **No test touches
Google Sheets, GitHub, or any network**, so it's safe to run against a working
copy at any time. The load-bearing case is `test_corpus_failure_never_breaks_the_publish`:
publishing must survive a corpus write failure, since a half-published episode
isn't recoverable the way a missing archive file is.

## Starter Books (Optional)

To use the bulk book import feature, create a `starter_books.json` file in the project root. See `starter_books.json.template` for the expected format. This file is gitignored since it contains personal content.

## Troubleshooting

**"Could not authenticate with Google Sheets"**
- Make sure your `.env` file exists and `GOOGLE_SERVICE_ACCOUNT_FILE` points to the right JSON file

**"Couldn't find the Google Sheet"**
- The app never creates a sheet on its own (only the Create Publication button does), so a sharing or naming problem stops with this message instead of starting an empty database.
- Make sure your Google Sheet is named exactly `NerdOut_DB` (or `YourPublication_DB`), or set `NERDOUT_SHEET_ID` in Secrets to open it by ID
- Make sure you shared it with the service account email (Editor permission)

**"APIError: PERMISSION_DENIED"**
- Make sure you enabled both the Google Sheets API AND Google Drive API in Google Cloud

## Design Decisions

Key decisions made during development and the reasoning behind them:

| Decision | Why |
|---|---|
| **Google Sheets as database** | Cross-device access with zero infrastructure — start a draft on your PC, finish on your phone. No database server to manage. |
| **Gemini for AI** | Free tier is generous for hobby projects. Structured JSON output mode eliminates fragile text parsing. |
| **`google-genai` SDK** | The newer SDK replaces the deprecated `google-generativeai` package. |
| **Pre-written affiliate blurbs** | AI-generated blurbs lack the curator's authentic voice. Blurbs are stored in the Book Ledger and inserted verbatim. |
| **Recency weighting in Python** | Gemini scores books on topical relevance only. Recency (how recently a book was featured) is a deterministic formula applied in Python, not an AI judgment call. |
| **Versioned widget keys** | Draft boxes are keyed by draft version and position (`draft_section_<version>_<i>`), so a new or regenerated draft always shows its own text and two sections with the same name can't collide. |
| **No AI-written draft text** | The newsletter is the writing. Gemini's job is to remind you what each source said; your reflection is the start of the issue. |
| **Cross-Poster removed (Dec 2026)** | It never posted the way it was meant to. The code is in git history; the CrossPost sheet tabs are left as they were. The Substack link step it used to handle now lives in the post-publish message and in Settings. |
| **Service account auth** | Simpler than OAuth — no user login flow. The bot account gets Editor access to one spreadsheet. |
| **`starter_books.json` gitignored** | Contains personal book recommendations. A `.json.template` is provided for forks. |

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup and code conventions.

## License

MIT License — see [LICENSE](LICENSE) for details.
