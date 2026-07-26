"""
instagram.py
Visits a real Instagram profile page (in the actual browser session, not a
bare HTTP request - Instagram serves a login wall to plain requests
regardless of whether the account is real, so existence can only be
checked reliably from the rendered page) and extracts everything we can
realistically get from a logged-out view:
    - whether the account actually exists
    - display name / username / bio-ish text for matching
    - follower / following / post counts
    - bio text, external (website) link
    - verified badge + business category, WHEN Instagram happens to leak
      them into server-rendered page data (not guaranteed - this is not
      the official Graph API, so these two fields are best-effort only)

Important nuance: Instagram often shows a "please log in" overlay WITHOUT
navigating away from the profile URL - the visible page gets blocked but
document.title stays as a generic "Instagram". Relying on document.title
alone wrongly reads that as "account doesn't exist" for real accounts. So
existence is checked primarily from the og:title/meta description tags
(which Instagram still renders server-side for SEO even behind that
overlay), and we only conclude "doesn't exist" on an explicit, specific
not-found message - never on an ambiguous/generic title alone.
"""

import re

from selenium.webdriver.common.by import By

from .browser import human_delay, instagram_blocked, instagram_login_wall
from .utils import parse_count

# Specific enough that it's very unlikely to appear as unrelated JS bundle
# noise (unlike generic single words such as "challenge" or "captcha").
NOT_FOUND_PHRASES = (
    "sorry, this page isn't available",
    "the link you followed may be broken",
)

NAME_HANDLE_RE = re.compile(r"^(.*?)\s*\(@([\w.]+)\)")


def _get_meta(driver, selector: str) -> str:
    try:
        el = driver.find_element("css selector", selector)
        return el.get_attribute("content") or ""
    except Exception:
        return ""


def _extract_from_page_source(page_source: str) -> dict:
    """Best-effort extraction of fields Instagram sometimes embeds in
    server-rendered JSON. Every field here can legitimately come back
    None/empty - that's expected and handled gracefully, not an error."""
    out = {"following": None, "posts": None, "bio": "", "verified": None,
           "category": "", "is_business_account": None}

    m = re.search(r'"edge_follow"\s*:\s*{\s*"count"\s*:\s*(\d+)', page_source)
    if m:
        out["following"] = int(m.group(1))

    m = re.search(r'"edge_owner_to_timeline_media"\s*:\s*{\s*"count"\s*:\s*(\d+)', page_source)
    if m:
        out["posts"] = int(m.group(1))

    m = re.search(r'"is_verified"\s*:\s*(true|false)', page_source)
    if m:
        out["verified"] = (m.group(1) == "true")

    m = re.search(r'"is_business_account"\s*:\s*(true|false)', page_source)
    if m:
        out["is_business_account"] = (m.group(1) == "true")

    m = re.search(r'"category_name"\s*:\s*"([^"]*)"', page_source)
    if m:
        out["category"] = m.group(1)

    m = re.search(r'"biography"\s*:\s*"((?:[^"\\]|\\.)*)"', page_source)
    if m:
        try:
            out["bio"] = m.group(1).encode().decode("unicode_escape", errors="ignore")
        except Exception:
            out["bio"] = m.group(1)

    return out


def get_post_captions(driver, profile_url: str, max_posts: int = 2, log=None) -> str:
    """
    Fetches captions from the account's most recent posts, for a deeper
    check of what the account actually posts about (not just its bio).
    Only works well when logged in via the app's "Log into Instagram"
    button - anonymous browsing usually can't open individual posts at all,
    so calling this while logged out will mostly just come back empty.
    Costs one extra page load per post checked, so it's opt-in
    (CONFIG.check_post_captions) rather than always-on.
    """
    def _log(msg):
        if log:
            log(msg)

    try:
        post_links = driver.find_elements(By.CSS_SELECTOR, "a[href*='/p/'], a[href*='/reel/']")
        post_urls = []
        for link in post_links:
            href = link.get_attribute("href") or ""
            if href and href not in post_urls:
                post_urls.append(href)
            if len(post_urls) >= max_posts:
                break
    except Exception:
        return ""

    captions = []
    for post_url in post_urls:
        try:
            driver.get(post_url)
            human_delay(1.5, 3)
            content = _get_meta(driver, 'meta[name="description"]')
            # Typical format: "12 likes, 3 comments - user on Month Day: "Caption text""
            m = re.search(r':\s*"(.*)"', content)
            caption = m.group(1) if m else content
            if caption:
                captions.append(caption)
        except Exception:
            continue

    if not captions:
        _log("        (couldn't read post captions - likely needs an active Instagram login)")

    return " ".join(captions)


def visit_profile(driver, url: str, log=None):
    """
    Returns a dict:
        {
            "exists": bool,
            "blocked": bool,
            "login_wall": bool,
            "followers": int or None,
            "following": int or None,
            "posts": int or None,
            "bio": str,
            "verified": bool or None,
            "category": str,
            "display_name": str,
            "username": str,
            "match_text": str,   # combined text to run name-matching against
            "bio_link": str,     # the "website" link shown in the bio, if any
        }
    """
    def _log(msg):
        if log:
            log(msg)

    driver.get(url)
    human_delay(2, 5)

    result = {
        "exists": False, "blocked": False, "login_wall": False,
        "followers": None, "following": None, "posts": None,
        "bio": "", "verified": None, "category": "", "is_business_account": None,
        "display_name": "", "username": "", "match_text": "", "bio_link": "",
    }

    if instagram_blocked(driver):
        result["blocked"] = True
        return result

    if instagram_login_wall(driver):
        result["login_wall"] = True
        _log("        (Instagram is showing a login wall for logged-out browsing - "
             "log in via the 'Log into Instagram' button to avoid this)")
        return result

    try:
        title = driver.title or ""
    except Exception:
        title = ""

    og_title = _get_meta(driver, 'meta[property="og:title"]')
    description = _get_meta(driver, 'meta[name="description"]')

    try:
        page_source = driver.page_source
    except Exception:
        page_source = ""

    # --- Existence: trust og:title / description / document title if ANY
    # of them contain a "(@handle)" pattern - that's a real rendered profile.
    for source_text in (og_title, description, title):
        m = NAME_HANDLE_RE.search(source_text)
        if m:
            result["display_name"], result["username"] = m.group(1), m.group(2)
            result["exists"] = True
            break

    if not result["exists"]:
        page_lower = page_source.lower()
        if any(phrase in page_lower for phrase in NOT_FOUND_PHRASES):
            _log(f"        (no such account - Instagram shows a not-found message for {url})")
            return result  # exists stays False
        # Ambiguous case (e.g. a soft overlay with no clear signal either
        # way): assume it exists rather than silently discarding a real
        # account, and say so in the log for transparency.
        _log(f"        (couldn't fully confirm {url}, but no not-found message either - keeping it)")
        result["exists"] = True

    extra = _extract_from_page_source(page_source)
    result.update({k: v for k, v in extra.items() if v not in (None, "")})

    result["match_text"] = (f"{result['display_name']} {result['username']} "
                             f"{description} {og_title} {title} {result['bio']} {result['category']}")

    m = re.search(r'"external_url"\s*:\s*"([^"]+)"', page_source)
    if m:
        result["bio_link"] = m.group(1)

    for source_text in (description, og_title, page_source):
        m = re.search(r"([\d.,]+[KMB]?)\s+Followers", source_text, re.IGNORECASE)
        if m:
            result["followers"] = parse_count(m.group(1))
            break

    if result["followers"] is None:
        jm = re.search(r'"edge_followed_by"\s*:\s*{\s*"count"\s*:\s*(\d+)', page_source)
        if jm:
            result["followers"] = int(jm.group(1))

    if result["followers"] is None:
        _log("        (account exists but follower count not visible - likely needs login)")

    return result
