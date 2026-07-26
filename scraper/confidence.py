"""
confidence.py
Turns every verification signal we can actually obtain from logged-out
Instagram scraping into a 0-100 confidence score, plus human-readable
reasons and the method that produced the match. All point values live in
config.py's ScoringWeights - tune matching behavior there, not here.

Signals used:
  - Bio "website" link matching the company's own website (strongest)
  - Distinctive company-name words appearing on the account
  - Industry/category relevance (does the account's content match the
    trade the company name implies)
  - Username similarity, display-name similarity, website-title
    similarity (fuzzy ratios, not just exact word overlap)
  - Same city/region mentioned on both the website and the account
  - Verified badge, follower-count sanity check

Honest limitation: Instagram does not reliably expose verified-badge
status, business category, or address/email/phone data to logged-out
scraping - that requires official Meta Graph API access with the
business's permission. Those signals are used ONLY when we happen to see
them leak into server-rendered page data, and are never required for a
match to be accepted. Logo/profile-picture similarity is NOT implemented -
it would require downloading and perceptually hashing images for every
candidate, which is a meaningful speed/complexity cost for a signal that's
rarely decisive; flagged here as a possible future addition rather than
faked.
"""

from .config import CONFIG
from .matching import (
    distinctive_words, normalize_domain, industry_signal,
    username_similarity, display_name_similarity, website_title_similarity,
    location_signal, india_relevance_signal, _word_in_text, looks_like_personal_handle,
    has_business_indicators,
)


def score_candidate(company_name: str, website: str, info: dict,
                     website_title: str = "", website_text: str = ""):
    """
    info: the dict returned by instagram.visit_profile()
    website_title/website_text: from website_social.get_website_context(),
        optional - signals that need them simply don't fire if omitted.
    Returns (score_0_to_100, reasons_list, verification_method, needs_review)
    needs_review flags borderline/uncertain accepts worth a manual glance -
    it does NOT gate acceptance, just marks it for your attention.
    """
    w = CONFIG.scoring
    reasons = []
    score = 0
    method = "none"
    flag_industry_contradiction = False
    flag_foreign_marker = False

    bio_link = info.get("bio_link", "")
    if website and bio_link and normalize_domain(website) == normalize_domain(bio_link):
        score += w.bio_link_domain_match
        reasons.append(f"bio website link matches the company's own website ({website})")
        method = "bio_link_domain_match"

    # Only DISTINCTIVE words count here (generic sector words like
    # "construction"/"auto"/"technologies" are excluded) - otherwise a
    # company matches any other business in the same trade that happens to
    # share that one generic word, and the industry-relevance check below
    # would then double-credit the very same word a second time.
    words = distinctive_words(company_name)
    text = (info.get("match_text") or "").lower()
    matched_words = [word for word in words if _word_in_text(word, text)]
    if matched_words:
        score += min(w.name_word_max, w.name_word_per_word * len(matched_words))
        reasons.append(f"company name words found on the account: {', '.join(matched_words)}")
        if method == "none":
            method = "name_word_match"

    # Industry/category relevance
    industry = industry_signal(company_name, text)
    if industry["matched"]:
        score += w.industry_match
        reasons.append(f"industry match: account content relates to "
                        f"{', '.join(industry['matched'])} as the company name implies")
    elif industry["contradicting"]:
        score += w.industry_contradiction
        flag_industry_contradiction = True
        reasons.append(f"industry mismatch: company name suggests "
                        f"{', '.join(industry['implied'])}, but the account's content "
                        f"looks like {', '.join(industry['contradicting'])} instead")

    # When there's no positive industry confirmation - either because the
    # company name implies nothing (e.g. "Suresh Chand & Company"), or it
    # DOES imply an industry but the account shows zero content relating
    # to ANY industry at all (neither confirming nor contradicting - a
    # bare, generic profile) - the only remaining way to tell a real
    # business account apart from an unrelated same-name account is
    # whether it shows ANY generic sign of being a business at all.
    flag_no_business_signal = False
    industry_unconfirmed = not industry["matched"] and not industry["contradicting"]
    if industry_unconfirmed and info.get("is_business_account") is not True:
        if not has_business_indicators(text):
            score += w.no_business_indicator_penalty
            flag_no_business_signal = True
            reasons.append("no confirmed industry match and no business indicators "
                            "(shop/order/contact/etc.) found on the account - "
                            "could well be an unrelated or personal profile, not the company's page")

    # Fuzzy similarity signals - continuous ratios rather than all-or-nothing
    u_sim = username_similarity(company_name, info.get("username", ""))
    if u_sim > 0.3:
        gained = round(u_sim * w.username_similarity_max)
        score += gained
        reasons.append(f"username is {u_sim:.0%} similar to the company name")

    d_sim = display_name_similarity(company_name, info.get("display_name", ""))
    if d_sim > 0.3:
        gained = round(d_sim * w.display_name_similarity_max)
        score += gained
        reasons.append(f"account display name is {d_sim:.0%} similar to the company name")

    if website_title:
        t_sim = website_title_similarity(website_title, info.get("display_name", ""))
        if t_sim > 0.3:
            gained = round(t_sim * w.website_title_similarity_max)
            score += gained
            reasons.append(f"website title is {t_sim:.0%} similar to the account's display name")

    if website_text:
        loc = location_signal(website_text, text)
        if loc["matched"]:
            score += w.address_location_match
            reasons.append(f"same location mentioned on both website and account: "
                            f"{', '.join(loc['matched'])}")

    # India-only check - only applied when the option is enabled
    if CONFIG.india_only:
        india = india_relevance_signal(website, text)
        if india["indian_markers"]:
            score += w.india_marker_bonus
            reasons.append(f"India markers found: {', '.join(india['indian_markers'][:3])}")
        if india["foreign_markers"]:
            score += w.foreign_marker_penalty
            flag_foreign_marker = True
            reasons.append(f"looks non-Indian: mentions {', '.join(india['foreign_markers'][:3])} "
                            f"- India-only filter is on")

    if info.get("verified") is True:
        score += w.verified_badge
        reasons.append("account shows a verified badge")

    flag_personal_account = False
    is_biz = info.get("is_business_account")
    if is_biz is True:
        score += w.business_account_bonus
        reasons.append("account is set up as a business account")
    elif is_biz is False:
        score += w.personal_account_penalty
        flag_personal_account = True
        reasons.append("this is a personal account, not a business account - "
                        "probably not the company's actual page")

    if looks_like_personal_handle(info.get("username", "")):
        score += w.personal_handle_style_penalty
        flag_personal_account = True
        reasons.append("username has personal-profile-style padding "
                        "(extra leading/trailing underscores), atypical for a real business page")

    flag_high_followers = False
    flag_low_followers = False
    if info.get("followers") is not None:
        score += w.followers_visible
        reasons.append("follower count was visible (looks like an active account)")
        if info["followers"] > CONFIG.high_follower_flag:
            flag_high_followers = True
            reasons.append(
                f"note: {info['followers']:,} followers is unusually high for a "
                f"small/local business - worth a manual double-check"
            )
        elif info["followers"] < CONFIG.low_follower_flag:
            flag_low_followers = True
            reasons.append(
                f"note: only {info['followers']} follower(s) - could be a placeholder, "
                f"abandoned, or newly-created account rather than the real company page"
            )

    flag_login_wall = bool(info.get("login_wall"))
    if flag_login_wall:
        score = min(score, 60)
        reasons.append("could not fully verify - Instagram showed a login wall during the check")

    score = max(0, min(100, score))
    if not reasons:
        reasons.append("no supporting signals found")

    borderline = CONFIG.confidence_threshold <= score < (CONFIG.confidence_threshold + CONFIG.review_confidence_margin)
    needs_review = (borderline or flag_login_wall or flag_high_followers or flag_low_followers
                     or flag_industry_contradiction or flag_foreign_marker or flag_personal_account
                     or flag_no_business_signal)

    return score, reasons, method, needs_review
