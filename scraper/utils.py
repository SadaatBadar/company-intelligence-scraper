"""
utils.py
Small shared helpers used across the scraper.
"""

import functools
import random
import re
import socket
import time
from urllib.parse import urlparse

from .config import CONFIG


def parse_count(text: str):
    """'12.5K' / '5.2M' / '1.3B' / '4,567' -> int, or None if unparseable."""
    if not text:
        return None
    text = text.replace(",", "").strip().upper()
    m = re.match(r"([\d.]+)\s*([KMB]?)", text)
    if not m:
        return None
    number, suffix = m.groups()
    try:
        value = float(number)
    except ValueError:
        return None
    multiplier = {"K": 1_000, "M": 1_000_000, "B": 1_000_000_000}.get(suffix, 1)
    return int(value * multiplier)


def is_online(timeout: float = 3.0) -> bool:
    """Cheap connectivity check - opens a TCP connection to a well-known
    host rather than fetching a full page."""
    try:
        socket.setdefaulttimeout(timeout)
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.connect((CONFIG.connectivity_check_host, CONFIG.connectivity_check_port))
        s.close()
        return True
    except OSError:
        return False


# --- Transient vs. permanent error classification ---
# A DNS resolution failure means the domain doesn't exist / can't be found
# right now - retrying the same request a moment later essentially never
# helps. A timeout or connection reset is often just a momentary network
# blip and IS worth retrying. Treating both the same either wastes time
# retrying hopeless requests, or gives up too early on ones that would
# have succeeded on a second attempt.
def is_transient_error(exc: Exception) -> bool:
    """True if retrying this exact request again is likely to help."""
    text = str(exc).lower()
    permanent_signals = (
        "nodename nor servname", "name or service not known",
        "getaddrinfo failed", "temporary failure in name resolution",
        "ssl", "certificate verify failed", "invalid url", "no scheme supplied",
    )
    if any(sig in text for sig in permanent_signals):
        return False
    # Timeouts, connection resets, and generic connection errors are
    # generally worth one more try.
    return True


def retry_with_backoff(max_retries=None, base_delay=None, exceptions=(Exception,)):
    """Decorator: retries the wrapped function on failure with exponential
    backoff PLUS jitter (a small random +/- adjustment), so that many
    parallel workers hitting the same kind of failure at once don't all
    retry in lockstep. Stops retrying immediately (no wasted attempts) on
    an exception classified as permanent - see is_transient_error()."""
    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            retries = max_retries if max_retries is not None else CONFIG.max_retries
            delay = base_delay if base_delay is not None else CONFIG.retry_base_delay
            last_exc = None
            for attempt in range(1, retries + 1):
                try:
                    return func(*args, **kwargs)
                except exceptions as e:
                    last_exc = e
                    if not is_transient_error(e):
                        break  # permanent failure - retrying won't help
                    if attempt == retries:
                        break
                    jitter = delay * CONFIG.retry_jitter_fraction
                    time.sleep(max(0.1, delay + random.uniform(-jitter, jitter)))
                    delay *= 2
            raise last_exc
        return wrapper
    return decorator


# --- Per-domain failure tracking ---
# If a domain has already failed CONFIG.per_domain_failure_limit times this
# run (e.g. it's genuinely down or doesn't exist), stop spending time
# retrying/probing it further for the rest of the run - both in website
# discovery and in contact scraping, which otherwise don't know about each
# other's failures on the same domain.
_domain_failure_counts = {}


def _domain_of(url: str) -> str:
    try:
        return urlparse(url if url.startswith("http") else "https://" + url).netloc.lower()
    except Exception:
        return url


def record_domain_failure(url: str):
    domain = _domain_of(url)
    _domain_failure_counts[domain] = _domain_failure_counts.get(domain, 0) + 1


def is_domain_given_up_on(url: str) -> bool:
    domain = _domain_of(url)
    return _domain_failure_counts.get(domain, 0) >= CONFIG.per_domain_failure_limit


def reset_domain_failures():
    """Call periodically on very long runs so a domain that failed early
    (e.g. a temporary outage) isn't permanently blacklisted for the rest
    of a 10,000+ row run."""
    _domain_failure_counts.clear()
