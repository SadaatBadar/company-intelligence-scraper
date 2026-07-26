"""
search.py
Finds candidate Instagram profile URLs for a company using DuckDuckGo's
HTML search (much more tolerant of automated traffic than Google, no API
key needed). Tries several query phrasings in turn until enough candidates
turn up. Does NOT decide which one is correct - that verification (does it
exist? does it match the company?) happens in pipeline.py.
"""

from urllib.parse import quote_plus, urlparse, parse_qs, unquote
import re

from selenium.webdriver.common.by import By

from .browser import human_delay, search_engine_blocked

DUCKDUCKGO_URL = "https://html.duckduckgo.com/html/?q={query}"

IGNORE_PATTERNS = ("/p/", "/explore/", "/reel/", "/accounts/", "/about/",
                    "/directory/", "/developer/", "/legal/")


def _query_variants(company_name: str, website: str = ""):
    return [
        f"{company_name} instagram official",
        f"{company_name} instagram",
    ]


def _unwrap_duckduckgo_redirect(href: str) -> str:
    if "duckduckgo.com/l/" not in href:
        return href
    parsed = urlparse(href if href.startswith("http") else "https:" + href)
    qs = parse_qs(parsed.query)
    target = qs.get("uddg")
    if target:
        return unquote(target[0])
    return href


def _clean_instagram_link(href: str):
    href = _unwrap_duckduckgo_redirect(href)
    if "instagram.com" not in href:
        return None
    if any(bad in href for bad in IGNORE_PATTERNS):
        return None
    m = re.search(r"instagram\.com/([A-Za-z0-9_.]+)", href)
    if not m:
        return None
    username = m.group(1)
    if username.lower() in ("p", "reel", "explore", "accounts", ""):
        return None
    return f"https://www.instagram.com/{username}/"


def _search_once(driver, query: str, existing: list, max_candidates: int):
    driver.get(DUCKDUCKGO_URL.format(query=quote_plus(query)))
    human_delay(2, 4)

    if search_engine_blocked(driver):
        return None  # signals "blocked" to caller

    for selector in ("a.result__a, a.result__url", None):
        links = (driver.find_elements(By.CSS_SELECTOR, selector) if selector
                 else driver.find_elements(By.TAG_NAME, "a"))
        for link in links:
            href = link.get_attribute("href") or ""
            cleaned = _clean_instagram_link(href)
            if cleaned and cleaned not in existing:
                existing.append(cleaned)
            if len(existing) >= max_candidates:
                return existing
    return existing


def find_instagram_candidates(driver, company_name: str, website: str = "", max_candidates: int = 4):
    """
    Tries several query phrasings in turn, stopping once max_candidates is
    reached or the query variants are exhausted.
    Returns (candidate_urls_list, blocked_bool). Does not verify them.
    """
    candidates = []
    for query in _query_variants(company_name, website):
        result = _search_once(driver, query, candidates, max_candidates)
        if result is None:
            return candidates, True
        if len(candidates) >= max_candidates:
            break
    return candidates, False
