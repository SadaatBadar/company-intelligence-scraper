"""
website_social.py
Looks for an Instagram link directly on the company's own website. This is
the most reliable source available - it's the company itself linking its
account (typically a header/footer social icon), not a search-engine guess.

Checks a wide set of likely pages (home, contact, about, careers, press,
team, blog, privacy, terms - footer links usually repeat on all of these
since footers are shared across a site). Resolves shortened URLs (bit.ly
etc.) before deciding if a link is Instagram. If nothing turns up in the
plain HTML (some sites render their footer via JavaScript), and a live
browser session is passed in, falls back to checking the rendered page.
"""

from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from selenium.webdriver.common.by import By

from .browser import human_delay
from .config import CONFIG
from .search import _clean_instagram_link
from .utils import retry_with_backoff, record_domain_failure, is_domain_given_up_on

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )
}

CANDIDATE_PATHS = ["", "contact", "contact-us", "about"]

SHORTENER_DOMAINS = ("bit.ly", "tinyurl.com", "is.gd", "ow.ly", "buff.ly",
                      "cutt.ly", "lnkd.in", "t.co", "rebrand.ly")


def _get(url: str):
    """Single quick attempt, short timeout - used when scanning the
    secondary candidate pages per site (contact/about/etc.). No retry here
    on purpose: retrying every one of several candidate pages made a
    single unreachable website stall the whole run for minutes. See
    _get_homepage() below for the one request that DOES retry."""
    return requests.get(url, headers=HEADERS, timeout=CONFIG.page_scan_timeout)


@retry_with_backoff(exceptions=(requests.RequestException,))
def _get_homepage(url: str):
    """The homepage fetch is the one request worth retrying: if it's just
    a transient blip (timeout/connection reset), a second try often
    succeeds, and it's only ONE request, not thirteen. A permanent failure
    (DNS not found, SSL error) is detected by is_transient_error() and
    won't waste time retrying at all."""
    return requests.get(url, headers=HEADERS, timeout=CONFIG.page_scan_timeout)


def _resolve_shortened(href: str) -> str:
    """Follows known link-shortener redirects to their real destination
    before we decide whether a link is Instagram or not."""
    try:
        domain = urlparse(href).netloc.lower()
    except Exception:
        return href
    if not any(s in domain for s in SHORTENER_DOMAINS):
        return href
    try:
        resp = requests.head(href, headers=HEADERS, timeout=CONFIG.http_timeout, allow_redirects=True)
        return resp.url
    except requests.RequestException:
        return href


def get_website_context(website: str) -> dict:
    """
    Single quick homepage fetch to grab the <title> tag and visible text -
    used for the website-title-similarity and location-consistency
    confidence signals. Returns {"title": str, "text": str}, both empty on
    any failure (never raises - this is a best-effort bonus signal, not a
    required step).
    """
    if not website:
        return {"title": "", "text": ""}
    if is_domain_given_up_on(website):
        return {"title": "", "text": ""}
    base = website.rstrip("/")
    if not base.startswith("http"):
        base = "https://" + base
    try:
        resp = _get_homepage(base)
        if resp.status_code != 200:
            return {"title": "", "text": ""}
        soup = BeautifulSoup(resp.text, "html.parser")
        title = soup.title.string.strip() if soup.title and soup.title.string else ""
        text = soup.get_text(" ", strip=True)[:2000]  # cap - only need enough for a location mention
        return {"title": title, "text": text}
    except requests.RequestException:
        record_domain_failure(website)
        return {"title": "", "text": ""}


def find_instagram_from_website(website: str, driver=None, log=None):
    """Returns an instagram.com/username/ URL if one is linked anywhere on
    the company's own site, else None. Plain HTTP first (fast, low risk);
    only touches the real browser (if provided) as a JS-rendering fallback."""
    def _log(msg):
        if log:
            log(msg)

    if not website:
        return None
    if is_domain_given_up_on(website):
        _log(f"        (skipping {website} - already failed repeatedly this run)")
        return None

    base = website.rstrip("/")
    if not base.startswith("http"):
        base = "https://" + base

    for i, path in enumerate(CANDIDATE_PATHS):
        url = f"{base}/{path}".rstrip("/")
        try:
            resp = _get_homepage(url) if i == 0 else _get(url)
        except requests.RequestException:
            if i == 0:
                # Homepage itself is unreachable even after a retry - the
                # site is very likely down/DNS-broken entirely. Don't spend
                # time trying the other candidate pages one by one, and
                # remember this domain so contact scraping doesn't repeat
                # the same dead end.
                record_domain_failure(website)
                _log(f"        (website unreachable: {base} - skipping further page checks)")
                return None
            continue
        if resp.status_code != 200:
            continue

        soup = BeautifulSoup(resp.text, "html.parser")
        for a in soup.find_all("a", href=True):
            resolved = _resolve_shortened(a["href"])
            cleaned = _clean_instagram_link(resolved)
            if cleaned:
                _log(f"        (found Instagram link on the company's own website: {cleaned})")
                return cleaned

    if driver is not None:
        try:
            driver.get(base)
            human_delay(1, 2)
            for link in driver.find_elements(By.TAG_NAME, "a"):
                href = link.get_attribute("href") or ""
                cleaned = _clean_instagram_link(_resolve_shortened(href))
                if cleaned:
                    _log(f"        (found Instagram link rendered via JavaScript on the website: {cleaned})")
                    return cleaned
        except Exception:
            pass

    return None
