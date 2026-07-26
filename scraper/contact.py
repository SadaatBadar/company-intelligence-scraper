"""
contact.py
Scrapes a company's own website (home page + common contact/about/careers/
etc. pages) for a contact/landline number, a mobile number, an email
address, and a WhatsApp number. Phone numbers are normalized to
international format where the pattern is confidently recognizable
(Indian mobile numbers -> +91XXXXXXXXXX).
"""

import re

import requests
from bs4 import BeautifulSoup

from .config import CONFIG
from .utils import retry_with_backoff, record_domain_failure, is_domain_given_up_on
from .website_social import CANDIDATE_PATHS, HEADERS

# Indian mobile: starts 6-9, 10 digits, optional +91 / 0 prefix
MOBILE_RE = re.compile(r"(?:\+91[\-\s]?|0)?([6-9]\d{9})\b")
# Landline / general contact number: with STD code or toll-free
LANDLINE_RE = re.compile(
    r"(\b1800[\-\s]?\d{3}[\-\s]?\d{4}\b)"          # toll free
    r"|(\b0\d{2,4}[\-\s]?\d{6,8}\b)"                # STD code + number
)
# Basic email pattern, filtered against common false-positive/template domains
EMAIL_RE = re.compile(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+")
EMAIL_DOMAIN_BLOCKLIST = ("sentry.io", "wixpress.com", "godaddy.com",
                           "example.com", "yourdomain.com", "schema.org",
                           "w3.org", "gstatic.com", "googleapis.com")
WHATSAPP_RE = re.compile(r"(?:wa\.me/|api\.whatsapp\.com/send\?phone=)(\+?\d{10,15})")


def _fetch(url: str):
    """Single quick attempt, short timeout - used for secondary pages."""
    resp = requests.get(url, headers=HEADERS, timeout=CONFIG.page_scan_timeout)
    if resp.status_code == 200:
        return resp.text
    return None


@retry_with_backoff(exceptions=(requests.RequestException,))
def _fetch_homepage(url: str):
    """The one request worth retrying (see website_social._get_homepage
    for the reasoning) - transient blips get a second chance, permanent
    failures (DNS/SSL) don't waste time retrying at all."""
    resp = requests.get(url, headers=HEADERS, timeout=CONFIG.page_scan_timeout)
    if resp.status_code == 200:
        return resp.text
    return None


def _normalize_mobile(digits: str) -> str:
    """10-digit Indian mobile -> +91XXXXXXXXXX"""
    digits = re.sub(r"\D", "", digits)
    if len(digits) == 10 and digits[0] in "6789":
        return f"+91{digits}"
    if len(digits) == 12 and digits.startswith("91"):
        return f"+{digits}"
    return digits


def get_contact_info(website: str):
    """
    Returns dict:
        {
            "contact_number": str or None,
            "mobile_number": str or None,
            "email": str or None,
            "whatsapp_number": str or None,
        }
    Scans the home page and a wide set of likely contact/about/careers/
    press/team/blog pages (shared with website_social.py's page list,
    since footers with this info tend to appear on all of them).
    """
    result = {"contact_number": None, "mobile_number": None,
              "email": None, "whatsapp_number": None}
    if not website:
        return result
    if is_domain_given_up_on(website):
        return result

    base = website.rstrip("/")
    if not base.startswith("http"):
        base = "https://" + base

    for i, path in enumerate(CANDIDATE_PATHS):
        url = f"{base}/{path}".rstrip("/")
        try:
            html = _fetch_homepage(url) if i == 0 else _fetch(url)
        except requests.RequestException:
            if i == 0:
                # Homepage unreachable even after a retry - don't bother
                # trying the other candidate pages, and remember this
                # domain so website discovery doesn't repeat the same dead end.
                record_domain_failure(website)
                return result
            continue
        if not html:
            continue

        soup = BeautifulSoup(html, "html.parser")
        text = soup.get_text(" ", strip=True)

        for a in soup.find_all("a", href=True):
            href = a["href"]
            if href.lower().startswith("tel:"):
                number = href[4:].strip()
                normalized = _normalize_mobile(number)
                if normalized.startswith("+91") and not result["mobile_number"]:
                    result["mobile_number"] = normalized
                elif not result["contact_number"]:
                    result["contact_number"] = number
            elif href.lower().startswith("mailto:") and not result["email"]:
                result["email"] = href[7:].split("?")[0].strip()
            wm = WHATSAPP_RE.search(href)
            if wm and not result["whatsapp_number"]:
                result["whatsapp_number"] = _normalize_mobile(wm.group(1))

        if not result["mobile_number"]:
            m = MOBILE_RE.search(text)
            if m:
                result["mobile_number"] = _normalize_mobile(m.group(0))

        if not result["contact_number"]:
            m = LANDLINE_RE.search(text)
            if m:
                result["contact_number"] = m.group(0)

        if not result["email"]:
            for candidate in EMAIL_RE.findall(text):
                if not any(bad in candidate.lower() for bad in EMAIL_DOMAIN_BLOCKLIST):
                    result["email"] = candidate
                    break

        if all(result.values()):
            break

    return result
