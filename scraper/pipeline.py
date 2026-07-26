"""
pipeline.py
Order of preference for finding a company's Instagram account:

  1. A link found directly on the company's own website (home/contact/
     about/careers/press/team/blog/privacy/terms pages, including a
     JavaScript-rendered fallback). If it scores at or above the
     "high confidence shortcut" (near-certain evidence, e.g. bio links
     back to the exact same domain), it's accepted immediately without
     checking anything else.
  2. Otherwise, EVERY candidate found (the website link plus all
     DuckDuckGo search results) is visited, scored, and the
     HIGHEST-scoring one is chosen - not just the first one to clear the
     minimum threshold. A single weak match no longer wins just because
     it happened to be checked first.

Returns a single structured dict (see find_and_verify_instagram) so the
caller has full detail for logging, reporting, and the output spreadsheet
- not just a pass/fail URL.
"""

from .config import CONFIG
from .confidence import score_candidate
from .instagram import visit_profile, get_post_captions
from .search import find_instagram_candidates
from .website_social import find_instagram_from_website, get_website_context


def _maybe_enrich_with_captions(driver, url: str, info: dict, log=None):
    """If enabled in config, fetches real post captions (only meaningful
    when logged into Instagram), folds them into match_text so both the
    name-word and industry-relevance checks can see them, AND stores them
    on info['post_captions'] so they show up in the output spreadsheet too
    - not just used invisibly for matching."""
    if not CONFIG.check_post_captions:
        return
    captions = get_post_captions(driver, url, max_posts=CONFIG.max_post_captions, log=log)
    if captions:
        info["match_text"] = f"{info.get('match_text', '')} {captions}"
        info["post_captions"] = captions


def _empty_result(status: str) -> dict:
    return {
        "instagram_url": None, "followers": None, "following": None, "posts": None,
        "bio": "", "verified": None, "category": "", "post_captions": "",
        "confidence": 0, "reasons": [], "verification_method": "none",
        "needs_review": False,
        "status": status, "blocked": False,
        "candidates_tried": [], "search_method": "none",
    }


def _result_from_info(url: str, info: dict, company_name: str, website: str,
                       search_method: str, website_title: str = "", website_text: str = "",
                       status: str = "ok") -> dict:
    score, reasons, method, needs_review = score_candidate(
        company_name, website, info, website_title=website_title, website_text=website_text
    )
    return {
        "instagram_url": url,
        "followers": info.get("followers"),
        "following": info.get("following"),
        "posts": info.get("posts"),
        "bio": info.get("bio", ""),
        "verified": info.get("verified"),
        "category": info.get("category", ""),
        "post_captions": info.get("post_captions", ""),
        "confidence": score,
        "reasons": reasons,
        "verification_method": method,
        "needs_review": needs_review,
        "status": status,
        "blocked": False,
        "candidates_tried": [url],
        "search_method": search_method,
    }


def find_and_verify_instagram(driver, company_name: str, website: str = "", log=None):
    """
    Returns a dict - see _empty_result / _result_from_info for the shape.
    `status` values: "ok", "login_wall", "blocked", "no_match",
    "no_candidates", "dead_link".
    """
    def _log(msg):
        if log:
            log(msg)

    candidates_tried = []
    evaluated = []  # every scored candidate, for final ranking

    website_ctx = get_website_context(website) if website else {"title": "", "text": ""}

    # --- Step 1: check the company's own website first ---
    site_url = find_instagram_from_website(website, driver=driver, log=log)
    if site_url:
        candidates_tried.append(site_url)
        info = visit_profile(driver, site_url, log=log)
        if info["blocked"]:
            return {**_empty_result("blocked"), "blocked": True, "candidates_tried": candidates_tried}
        if info["login_wall"]:
            result = _result_from_info(site_url, info, company_name, website, "website",
                                        website_ctx["title"], website_ctx["text"], status="login_wall")
            result["candidates_tried"] = candidates_tried
            return result
        if info["exists"]:
            _maybe_enrich_with_captions(driver, site_url, info, log=log)
            result = _result_from_info(site_url, info, company_name, website, "website",
                                        website_ctx["title"], website_ctx["text"])
            if result["confidence"] >= CONFIG.scoring.high_confidence_shortcut:
                result["candidates_tried"] = candidates_tried
                _log(f"        (accepted immediately: {site_url} scored "
                     f"{result['confidence']}/100 - near-certain match)")
                return result
            if CONFIG.website_only_discovery:
                # Website-only mode: no search fallback to compare against,
                # so just judge this one candidate against the normal
                # threshold instead of ranking it against alternatives.
                result["candidates_tried"] = candidates_tried
                if result["confidence"] >= CONFIG.confidence_threshold:
                    return result
                _log(f"        (website link found but confidence too low "
                     f"({result['confidence']}/100) - website-only mode, not falling back to search)")
                empty = _empty_result("no_match")
                empty["candidates_tried"] = candidates_tried
                return empty
            evaluated.append(result)
        else:
            if CONFIG.website_only_discovery:
                _log(f"        (link on website led to a dead/removed account: {site_url} - "
                     f"website-only mode, not falling back to search)")
                empty = _empty_result("dead_link")
                empty["candidates_tried"] = candidates_tried
                return empty
            _log(f"        (link on website led to a dead/removed account: {site_url}, checking search results too)")
    elif CONFIG.website_only_discovery:
        _log("        (no Instagram link found on the company's website - "
             "website-only mode, not falling back to search)")
        result = _empty_result("no_website_link")
        result["candidates_tried"] = candidates_tried
        return result

    # --- Step 2: DuckDuckGo search, evaluate every candidate ---
    candidates, blocked = find_instagram_candidates(
        driver, company_name, website=website, max_candidates=CONFIG.max_search_candidates
    )
    if blocked:
        return {**_empty_result("blocked"), "blocked": True, "candidates_tried": candidates_tried}

    for url in candidates:
        candidates_tried.append(url)
        info = visit_profile(driver, url, log=log)
        if info["blocked"]:
            return {**_empty_result("blocked"), "blocked": True, "candidates_tried": candidates_tried}
        if info["login_wall"]:
            _log(f"        (login wall hit on {url} - noted, but can't score it "
                 f"without seeing its content)")
            result = _result_from_info(url, info, company_name, website, "duckduckgo",
                                        website_ctx["title"], website_ctx["text"], status="login_wall")
            result["candidates_tried"] = candidates_tried
            evaluated.append(result)
            continue
        if not info["exists"]:
            _log(f"        (skipped {url} - account doesn't exist)")
            continue

        _maybe_enrich_with_captions(driver, url, info, log=log)
        result = _result_from_info(url, info, company_name, website, "duckduckgo",
                                    website_ctx["title"], website_ctx["text"])
        evaluated.append(result)

    if not evaluated:
        _log("        (no Instagram candidates found in search results)")
        result = _empty_result("no_candidates")
        result["candidates_tried"] = candidates_tried
        return result

    # --- Rank every evaluated candidate, pick the best ---
    best = max(evaluated, key=lambda r: r["confidence"])
    if len(evaluated) > 1:
        _log(f"        (ranked {len(evaluated)} candidates - best was "
             f"{best['instagram_url']} at {best['confidence']}/100)")

    if best["confidence"] >= CONFIG.confidence_threshold:
        best["candidates_tried"] = candidates_tried
        return best

    _log(f"        (no candidate cleared the confidence threshold - "
         f"best guess was {best['instagram_url']} at {best['confidence']}/100, "
         f"left blank rather than risk a wrong match)")
    result = _empty_result("no_match")
    result["candidates_tried"] = candidates_tried
    return result
