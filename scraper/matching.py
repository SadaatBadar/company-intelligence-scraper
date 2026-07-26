"""
matching.py
Simple, transparent heuristic for deciding whether a candidate Instagram
account plausibly belongs to a given company - to stop unrelated accounts
(e.g. an influencer who merely mentions the company) from being accepted.
"""

import difflib
import re

STOPWORDS = {
    "pvt", "ltd", "limited", "private", "llp", "inc", "co", "company",
    "group", "enterprises", "enterprise", "industries", "industry",
    "international", "the", "and", "&", "corp", "corporation",
}


def normalize_domain(url: str) -> str:
    """'http://www.RoyalHome.in/contact' -> 'royalhome.in'"""
    if not url:
        return ""
    url = url.lower().strip()
    url = re.sub(r"^https?://", "", url)
    url = re.sub(r"^www\.", "", url)
    url = url.split("/")[0]
    return url


def _word_in_text(word: str, text: str) -> bool:
    """Whole-word match, not a raw substring check. This matters a lot:
    a naive 'agra' in text also matches inside 'paragraph', 'auto' matches
    inside 'autocomplete', 'car' matches inside 'carousel', 'press' matches
    inside 'wordpress' - all things that show up on completely ordinary web
    pages regardless of the business's actual identity or industry. Every
    keyword-membership check in this module goes through this function.
    Uses a manual alphanumeric-boundary check rather than regex \\b, since
    \\b behaves oddly around markers containing punctuation like '+91'."""
    if not word or not text:
        return False
    start = 0
    while True:
        idx = text.find(word, start)
        if idx == -1:
            return False
        before_ok = idx == 0 or not text[idx - 1].isalnum()
        after_idx = idx + len(word)
        after_ok = after_idx == len(text) or not text[after_idx].isalnum()
        if before_ok and after_ok:
            return True
        start = idx + 1


# Curated, best-effort keyword clusters for common Indian SME sectors. Not
# exhaustive - this is a heuristic sanity check, not a business-category
# classifier. Used to catch cases where the company name only matches an
# account by a coincidental word, but the account's actual content (bio +
# business category - post captions aren't reachable without logging in)
# has nothing to do with the industry the company name implies.
INDUSTRY_KEYWORDS = {
    "interior": {"interior", "interiors", "decor", "furniture", "renovation",
                 "furnishing", "modular kitchen", "architect", "architecture", "woodwork"},
    "construction": {"construction", "builder", "builders", "contractor", "civil",
                      "infrastructure", "real estate", "realty", "developers"},
    "automobile": {"automobile", "automotive", "motors", "vehicle",
                    "bike", "garage", "spare parts"},
    "engineering": {"engineering", "industrial", "machinery", "manufacturing",
                      "fabrication", "mechanical", "equipment"},
    "pharma": {"pharma", "pharmaceutical", "medicine", "healthcare", "wellness",
                "ayurvedic", "medical"},
    "textile": {"textile", "textiles", "fabric", "garment", "garments",
                 "clothing", "apparel", "fashion", "boutique"},
    "electronics": {"electronics", "electrical", "appliance", "appliances", "gadget"},
    "food": {"restaurant", "cafe", "bakery", "catering",
              "cuisine", "snacks", "beverage"},
    "jewellery": {"jewellery", "jewelry", "diamond", "ornaments"},
    "chemical": {"chemical", "chemicals", "polymer", "plastic", "paints"},
    "education": {"education", "school", "college", "academy", "institute",
                   "coaching", "tuition"},
    "healthcare": {"hospital", "clinic", "healthcare", "diagnostic",
                    "physiotherapy", "dental"},
    "logistics": {"logistics", "courier", "freight", "cargo"},
    "technology": {"software", "it services"},
    "finance": {"finance", "financial", "insurance", "investment"},
    "printing": {"printing", "packaging"},
    "hospitality": {"hotel", "resort", "hospitality"},
}
# NOTE: some tempting keywords are deliberately left out even though they're
# genuinely related to an industry, because they're too generic on their
# own and show up constantly in unrelated boilerplate: "auto"/"car" (web
# carousels, "autocomplete"/"autoplay" HTML attributes), "shipping" (every
# e-commerce site's shipping policy, regardless of being a logistics
# company), "solutions"/"digital" (nearly every business site's marketing
# copy), "press"/"print" (WordPress footer credits, generic "print this
# page" buttons), "capital" (city names, registered-capital disclosures),
# "gold" (unrelated idioms). Word-boundary matching (see _word_in_text)
# already fixes the substring version of this problem; these are excluded
# because even as WHOLE words they're not a reliable industry signal.


def industry_signal(company_name: str, candidate_text: str) -> dict:
    """
    Checks whether the industry implied by the company's name (e.g. an
    "Interiors" company implies the interior-design/furniture industry)
    is actually reflected in the candidate account's bio/category text.

    Returns:
        {
            "implied": [industries the company name suggests],
            "matched": [implied industries confirmed in the account text],
            "contradicting": [different industries found instead, when
                               none of the implied ones matched at all],
        }
    If the company name doesn't clearly imply any industry, "implied" is
    empty and this signal simply doesn't apply (no bonus, no penalty).
    """
    name_lower = company_name.lower()
    text_lower = (candidate_text or "").lower()

    implied = [industry for industry, keywords in INDUSTRY_KEYWORDS.items()
               if any(_word_in_text(kw, name_lower) for kw in keywords)]

    if not implied:
        return {"implied": [], "matched": [], "contradicting": []}

    matched = [industry for industry in implied
               if any(_word_in_text(kw, text_lower) for kw in INDUSTRY_KEYWORDS[industry])]

    contradicting = []
    if not matched:
        contradicting = [industry for industry in INDUSTRY_KEYWORDS
                          if industry not in implied
                          and any(_word_in_text(kw, text_lower) for kw in INDUSTRY_KEYWORDS[industry])]

    return {"implied": implied, "matched": matched, "contradicting": contradicting}


# Every keyword across every industry cluster, flattened, PLUS extra
# generic sector words that were deliberately left out of INDUSTRY_KEYWORDS
# above (because they're too prone to substring/boilerplate false
# positives for the industry-relevance check specifically) but are STILL
# generic industry terms that must not count as a "distinctive" word
# identifying one particular company. Without EXTRA_GENERIC_WORDS here,
# removing "auto" from INDUSTRY_KEYWORDS to fix the "autocomplete"
# substring bug would accidentally make "auto" count as distinctive again,
# letting two unrelated companies both named "... Auto ..." match each
# other on that word alone - the same class of bug as the
# "Karsh Construction" vs "Kast Construction" case this module already
# guards against.
EXTRA_GENERIC_WORDS = {
    "auto", "car", "shipping", "solutions", "digital", "press", "print",
    "capital", "food", "foods", "gold", "drug", "workshop", "technology",
    "technologies",
}
GENERIC_INDUSTRY_WORDS = {kw for keywords in INDUSTRY_KEYWORDS.values() for kw in keywords} | EXTRA_GENERIC_WORDS


def significant_words(name: str):
    name = re.sub(r"[^a-z0-9\s]", " ", name.lower())
    words = [w for w in name.split() if w not in STOPWORDS and len(w) >= 3]
    return words


def distinctive_words(name: str):
    """Like significant_words, but also excludes generic industry/sector
    terms - what's left is what actually distinguishes THIS company from
    others in the same trade (e.g. 'karsh', 'royal', 'veer' rather than
    'construction', 'auto', 'plastic')."""
    return [w for w in significant_words(name) if w not in GENERIC_INDUSTRY_WORDS]


def looks_like_personal_handle(username: str) -> bool:
    """Real business accounts almost never pad their handle with extra
    leading/trailing underscores or dots (e.g. '_suresh_chand_',
    '____vibha__') - that styling is much more typical of a personal
    profile, or someone grabbing a name-adjacent handle, than an actual
    branded business page. A single separator between words (like
    'royal_home_interiors') is normal and NOT flagged - only decorative
    padding at the very start/end of the handle."""
    if not username:
        return False
    return bool(re.match(r"^[_.]{2,}", username) or re.search(r"[_.]{2,}$", username)
                or (username.startswith(("_", ".")) and username.endswith(("_", "."))))


# Generic signs that an account is presenting itself as SOME kind of
# business, regardless of which specific industry. Used when the company
# name itself doesn't imply a specific trade (e.g. a personal-name-style
# proprietorship like "Suresh Chand & Company") - in that case
# industry_signal() has nothing to check, so this is the only remaining
# way to tell "a business that happens to be named after a person" apart
# from "an actual person's personal profile that happens to share the name".
GENERIC_BUSINESS_INDICATORS = {
    "shop", "store", "enterprises", "enterprise", "pvt ltd", "private limited",
    "proprietor", "wholesale", "retail", "dealer", "distributor",
    "manufacturer", "supplier", "exporter", "importer", "order now",
    "contact us", "business hours", "est.", "call us", "whatsapp",
    "products", "services", "showroom",
}


def has_business_indicators(text: str) -> bool:
    text_lower = (text or "").lower()
    return any(_word_in_text(kw, text_lower) for kw in GENERIC_BUSINESS_INDICATORS)


def text_similarity(a: str, b: str) -> float:
    """0.0-1.0 fuzzy similarity ratio between two strings, ignoring case,
    spacing, and punctuation. Used for username/display-name/website-title
    comparisons where an exact word-overlap check is too rigid (e.g.
    'royalhomeinteriors' as a squashed username vs 'Royal Home Interiors')."""
    def _normalize_for_similarity(text: str) -> str:
        """Strips to bare alphanumerics for fuzzy comparison - so
        'Royal_Home.Interiors' and 'Royal Home Interiors Pvt Ltd' compare
        sensibly against each other."""
        return re.sub(r"[^a-z0-9]", "", (text or "").lower())

    a_norm, b_norm = _normalize_for_similarity(a), _normalize_for_similarity(b)
    if not a_norm or not b_norm:
        return 0.0
    return difflib.SequenceMatcher(None, a_norm, b_norm).ratio()


def username_similarity(company_name: str, username: str) -> float:
    """Compares the company's DISTINCTIVE name words (not the full name)
    against the username. Using the full name would let two unrelated
    companies score falsely high on this just because they share a long
    generic industry word (e.g. 'construction') - the same problem this
    module's distinctive_words() already solves for literal matching."""
    distinctive = " ".join(distinctive_words(company_name))
    if not distinctive:
        return 0.0
    return text_similarity(distinctive, username)


def display_name_similarity(company_name: str, display_name: str) -> float:
    distinctive = " ".join(distinctive_words(company_name))
    if not distinctive:
        return 0.0
    return text_similarity(distinctive, display_name)


def website_title_similarity(website_title: str, account_display_name: str) -> float:
    return text_similarity(website_title, account_display_name)


# Best-effort list of major Indian cities/regions for a lightweight
# location-consistency check. Not exhaustive - this is a bonus signal when
# it happens to fire, not a requirement, since most small business bios
# don't mention a city at all.
INDIAN_LOCATIONS = {
    "delhi", "new delhi", "mumbai", "bangalore", "bengaluru", "hyderabad",
    "chennai", "kolkata", "pune", "ahmedabad", "surat", "jaipur", "lucknow",
    "kanpur", "nagpur", "indore", "bhopal", "patna", "vadodara", "ludhiana",
    "agra", "nashik", "faridabad", "meerut", "rajkot", "varanasi", "srinagar",
    "amritsar", "noida", "gurgaon", "gurugram", "chandigarh", "coimbatore",
    "guwahati", "thane", "navi mumbai", "greater noida", "ghaziabad",
}


def location_signal(website_text: str, candidate_text: str) -> dict:
    """
    Checks whether the same Indian city/region is mentioned on both the
    company's own website content and the candidate account's bio/text.
    Returns {"matched": [...]} - empty if either side lacks a recognizable
    location mention, which is common and NOT treated as a red flag.
    """
    w = (website_text or "").lower()
    c = (candidate_text or "").lower()
    website_locations = {loc for loc in INDIAN_LOCATIONS if _word_in_text(loc, w)}
    candidate_locations = {loc for loc in INDIAN_LOCATIONS if _word_in_text(loc, c)}
    return {"matched": sorted(website_locations & candidate_locations)}


# Best-effort markers for the "India only" checkbox. Not a real country
# classifier - just a lightweight sanity check to catch a candidate whose
# own content clearly points somewhere else (e.g. an unrelated US company
# with a similar name), when the person scraping expects Indian businesses.
FOREIGN_COUNTRY_MARKERS = {
    "usa", "united states", "america", "new york", "los angeles", "chicago",
    "uk", "united kingdom", "london", "manchester",
    "canada", "toronto", "vancouver",
    "australia", "sydney", "melbourne",
    "singapore", "dubai", "united arab emirates",
}
INDIA_MARKERS = INDIAN_LOCATIONS | {"india", "bharat", "+91", "pvt ltd", "pvt. ltd"}


def india_relevance_signal(website: str, candidate_text: str) -> dict:
    """
    Returns {"indian_markers": [...], "foreign_markers": [...]}. Checks the
    website domain (.in), and both the website/account text, for markers
    of being an Indian vs. a non-Indian business. Only meaningful when the
    "India only" option is enabled - otherwise this signal isn't applied.
    """
    text_lower = (candidate_text or "").lower()

    indian_markers = [m for m in INDIA_MARKERS if _word_in_text(m, text_lower)]
    if normalize_domain(website).endswith(".in"):
        indian_markers.append(".in domain")

    foreign_markers = [m for m in FOREIGN_COUNTRY_MARKERS if _word_in_text(m, text_lower)]

    return {"indian_markers": indian_markers, "foreign_markers": foreign_markers}
