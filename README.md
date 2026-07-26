# Company Instagram & Contact Finder

A Windows desktop tool that reads an Excel sheet of companies and fills in
Instagram account details (followers, following, posts, bio, category)
plus contact info (phone, mobile, email, WhatsApp) - with confidence
scoring, resume support, retries, structured logging, and a final report.

## How discovery works

1. **Company's own website first** - checks home/contact/about pages
   (including a JavaScript-rendered fallback for sites that build their
   footer with JS). Shortened links (bit.ly etc.) are resolved to their
   real destination first. If it scores at/above the "high confidence
   shortcut" (near-certain evidence, e.g. bio links back to the exact
   same domain), it's accepted immediately.
2. **DuckDuckGo search fallback** - tries two query phrasings if the
   website has no link.
3. **Every candidate found (website link + all search results) is scored
   and RANKED** - the highest-scoring candidate wins, not just the first
   one to clear the minimum. Signals used, all weighted in
   `scraper/config.py`'s `ScoringWeights` (tune matching behavior there,
   no code changes needed):
   - Bio "website" link matching the company's website exactly (strongest)
   - Distinctive company-name words appearing on the account (generic
     sector words like "construction"/"auto"/"technologies" are excluded
     from this - otherwise two unrelated companies in the same trade both
     "match" on that one shared word)
   - Industry/category relevance (does the account's bio/category content
     match the type of business the company name implies)
   - Username similarity, display-name similarity, website-title
     similarity (fuzzy ratios against the DISTINCTIVE part of the name,
     for the same reason as above)
   - Same city/region mentioned on both the website and the account
   - Verified badge, follower-count sanity flag for unusually high counts

**Honest limitations**: Instagram does not reliably expose verified-badge
status, business category, or address/email/phone data to logged-out
scraping - that requires official Meta Graph API access with the
business's permission. Those fields are extracted only when Instagram
happens to leak them into server-rendered page data, and are never
*required* for a match. Logo/profile-picture similarity is NOT
implemented - it would need downloading and perceptually hashing an image
per candidate, a real speed/complexity cost for a signal that's rarely
decisive on its own; noted here as a possible future addition rather than
faked.

## Resilience features

- **Resume / skip-completed rows**: rows that already have data are
  skipped on a re-run unless you tick "Force Refresh".
- **Autosave** every N rows to `autosave.xlsx`.
- **Internet disconnect handling**: pauses (browser stays open, nothing
  crashes, progress autosaved) on disconnect, resumes automatically.
- **Smarter retries**: the single most important request per site (the
  homepage) retries with exponential backoff PLUS jitter on transient
  failures (timeouts, connection resets) - but a permanent failure (DNS
  not found, SSL error) is detected and does NOT waste time retrying,
  since trying the exact same broken thing again essentially never helps.
  A domain that fails repeatedly in one run is temporarily given up on
  (shared between website discovery and contact scraping, so they don't
  each separately re-discover the same dead site) - see
  `CONFIG.per_domain_failure_limit`.
- **Captchas vs. login walls**: genuine captchas pause the run for you to
  solve by hand; plain login walls do NOT pause (there's nothing to
  solve) - see the "Log into Instagram" button.

## Long-run memory management (10,000+ companies)

- The Chrome session is **recycled every `CONFIG.browser_recycle_every_n_rows`
  rows** (default 200) - quit and reopened fresh, login profile preserved -
  to stop a single browser session's memory footprint from growing
  unbounded across a very long run.
- A **garbage-collection pass** runs every `CONFIG.gc_every_n_rows` rows.
- A **website result cache** avoids re-scraping the exact same website
  twice if it appears on more than one row (duplicate/near-duplicate
  company entries); bounded by `CONFIG.website_cache_max_entries` so it
  can't grow unbounded either.
- Per-domain failure tracking is reset each time the browser recycles, so
  a site that was down early in a long run gets a fresh chance later
  rather than being permanently blacklisted for the rest of it.

- **Personal vs. business account detection**: name-matching alone can't
  tell a company's real page apart from someone's personal profile that
  happens to share the name (e.g. "Suresh Chand" the company vs. a person
  named Suresh Chand). Two new checks: (1) Instagram sometimes exposes an
  `is_business_account` flag in page data - when it's explicitly `false`,
  that's a strong, direct signal and drops the score hard. (2) Real
  business accounts almost never pad their handle with extra leading/
  trailing underscores (`_suresh_chand_`, `____vibha__`) - that styling is
  far more typical of a personal profile, so it's penalized even when the
  business-account flag isn't available. Verified against the exact
  accounts that surfaced this problem.

- **No-business-indicator check (broadened)**: initially this only fired
  when the company name gave no industry clue at all. Your test data
  caught a gap: "Vibha Auto Engineering" DOES imply an industry
  ("engineering"), but matched to an account (`viibch`, display name
  literally "vibha") that confirmed neither that industry nor any other -
  a genuinely blank, generic profile. The check now also fires whenever
  industry relevance is completely unconfirmed either way (not just when
  the company name implies nothing), as long as there's also no generic
  business indicator on the account. Verified against your exact case:
  55 → 15, now correctly rejected, with no regressions on previously
  confirmed matches.

## Excel file corruption fix

Two real bugs were causing this, both fixed:
1. **Concurrent writes**: the connectivity-monitor thread and the main
   scraping loop could both autosave at the same moment, with no
   coordination - since an `.xlsx` is a zip archive that must be written
   as one complete unit, two threads writing it at once could corrupt it.
   Fixed with a lock serializing all saves, PLUS the save function itself
   now writes to a uniquely-named temp file and atomically swaps it into
   place - stress-tested with 4 threads hammering the same file
   concurrently with zero corruption or errors.
2. **Illegal characters**: scraped bio text occasionally contains stray
   control characters that are invalid in Excel's underlying XML format -
   previously this would throw partway through saving, potentially
   leaving a corrupted file. Now sanitized before writing.
3. If the output file is open in Excel when a save is attempted, you'll
   now get a clear log message telling you to close it, instead of a
   silent failure.

## Website-only discovery mode

New checkbox: **"Only take Instagram from website (no search fallback)"**.
When on, a company only gets a match if its own website actually links to
an Instagram account - the DuckDuckGo search fallback is skipped entirely.
This means far more rows will come back blank, but every match that IS
found is backed by the company's own site linking it, not a search-engine
guess - useful when you want maximum trust over maximum coverage.

## Bug fixes worth knowing about

- **Word-boundary matching (critical fix)**: every keyword-membership check
  (location, industry, India-only markers, name-word overlap) used to do a
  raw substring check, which caused false positives from completely
  unrelated text - e.g. "agra" (a real Indian city) is literally *inside*
  the word "paragraph", so nearly every page falsely triggered an "India
  markers found: agra" match regardless of the actual company. Similarly
  "auto" matched inside "autocomplete", "car" inside "carousel", "press"
  inside "wordpress" - all extremely common in ordinary page boilerplate.
  Every such check now requires the keyword to appear as a genuine whole
  word (`scraper/matching.py`'s `_word_in_text`), verified against both
  the original bug cases and legitimate matches.
- A few industry keywords were also removed even as whole words, since
  they're too generic on their own regardless of substring issues:
  "shipping" (every e-commerce site's shipping policy), "solutions"/
  "digital" (nearly every business's marketing copy), "press"/"print"
  (WordPress footer credits, generic print buttons), "capital" (city/
  registered-capital mentions), "auto"/"car" as bare words (still kept
  as "automobile"/"automotive"/"motors"/"vehicle" etc., which are safer).
- **Low-follower flag**: an account with only a handful of followers is
  often a placeholder, abandoned, or newly-created account rather than
  the real company page - this now gets tagged `needs_review` too (not
  just unusually *high* follower counts, which was already flagged).

## India-only filter & manual-review tagging

- **"India-only businesses" checkbox**: when on, candidates get a small
  bonus for Indian markers (`.in` domain, city names, "India"/"Bharat",
  `+91`) and a real penalty if their bio/content clearly points to another
  country (mentions of USA, UK, Canada, etc.) - tested: an otherwise-good
  match dropped from 81 to 61 when a stray "USA" mention appeared, while a
  genuinely Indian one rose to 91. Off by default, since it's a red flag
  for this specific use case, not a universal truth about any account.
- **`needs_review` column**: every accepted match gets flagged `REVIEW` if
  it's borderline (within `CONFIG.review_confidence_margin` points of the
  threshold), hit a login wall (couldn't fully verify), had an unusually
  high follower count, showed an industry mismatch note, or tripped the
  India-only foreign-marker penalty. It does NOT block acceptance - it's
  a "glance at this one" flag, not a rejection. The app also logs a ⚑ note
  for each one as it happens.

## Logging & reporting

Every run writes:
- `scrape_log_<timestamp>.jsonl` - one JSON line per company (timestamp,
  search method, candidates tried, selected account, confidence, status,
  runtime, retries) next to your loaded Excel file.
- `scrape_log_<timestamp>_report.txt` - end-of-run summary (companies
  processed, found, failed, success rate, average confidence, retries,
  duplicates skipped, total runtime), also printed in the app's log panel.

## Setup (on Windows)

1. Install Python 3.11+ from python.org (check "Add to PATH" during install).
2. Install Google Chrome if not already installed.
3. Open a terminal in this folder and run:

   ```
   pip install -r requirements.txt
   ```

## Running it

```
python main.py
```

1. Click **Load Excel...** and pick your `.xlsx` file. Missing columns are
   created automatically - see `scraper/excel_io.py` for the full column list.
2. Tick which rows to scrape and which fields to fetch. Tick **Force
   Refresh** if you want to re-scrape rows that already have data.
3. Pick a **Speed** preset.
4. Click **Start Scraping**.
5. If the log shows a captcha warning, solve it in the Chrome window, then
   click **Resume**. Login-wall messages do NOT need Resume.
6. Watch the status line for processed/success/failed counts and ETA.
7. When finished (or after stopping early), click **Save As...** to
   export results. An `autosave.xlsx` is also kept up to date throughout.

## Configuration

Edit `scraper/config.py` to change: retry count/backoff/jitter, per-domain
failure limit, HTTP timeouts, confidence threshold, every individual
scoring weight (`ScoringWeights` - bio-link match, name-word overlap,
industry match/mismatch, username/display-name/title similarity,
location match, verified badge, follower visibility, high-confidence
shortcut), high-follower flag, contact-scraping concurrency, max search
candidates per company, autosave interval, connectivity check
interval/host, browser recycle interval, GC interval, website cache size.

## Building a standalone .exe (optional)

Once everything runs correctly with `python main.py`, package it:

```
pyinstaller --noconfirm --onefile --windowed --name "InstaContactFinder" main.py
```

The `.exe` will be created in the `dist/` folder.

## Notes & limitations

- Some accepted matches can still be a soft "best guess" when a
  company's site links to a since-deleted account or when confidence is
  borderline - always worth a quick glance at the `match_reasons` column
  for anything that looks off.
- Please scrape at a reasonable pace and only for accounts/sites you have
  a legitimate business reason to look up - aggressive scraping is
  against Instagram's and Google's Terms of Service and can get your IP
  rate-limited regardless of the delays and retries built in here.

