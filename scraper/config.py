"""
config.py
Central place for every tunable value in the scraper. Change behavior here
instead of hunting through individual modules.
"""

from dataclasses import dataclass, field


@dataclass
class ScoringWeights:
    """Every point value the confidence scorer uses. Tune matching
    behavior by editing these numbers - no code changes needed."""
    bio_link_domain_match: int = 55
    name_word_per_word: int = 15
    name_word_max: int = 30
    industry_match: int = 20
    industry_contradiction: int = -25
    verified_badge: int = 15
    followers_visible: int = 5
    business_account_bonus: int = 10
    personal_account_penalty: int = -35
    personal_handle_style_penalty: int = -35
    no_business_indicator_penalty: int = -40

    # Newer similarity-based signals (continuous 0-1 ratios, scaled by
    # these max point values rather than fixed all-or-nothing bonuses)
    username_similarity_max: int = 20
    display_name_similarity_max: int = 20
    website_title_similarity_max: int = 15
    address_location_match: int = 10

    # Only applied when the "India only" checkbox is on
    india_marker_bonus: int = 10
    foreign_marker_penalty: int = -30

    # A candidate scoring at/above this is accepted immediately without
    # evaluating every remaining candidate - reserved for near-certain
    # evidence (currently: bio_link_domain_match alone already clears it).
    high_confidence_shortcut: int = 70


@dataclass
class Config:
    # --- Retries / network resilience ---
    max_retries: int = 3
    retry_base_delay: float = 2.0       # seconds; doubles each retry (exponential backoff)
    retry_jitter_fraction: float = 0.3  # +/- randomness applied to each backoff delay
    per_domain_failure_limit: int = 2   # stop retrying a domain after this many permanent failures this run
    http_timeout: int = 6               # seconds, for plain requests calls
    page_scan_timeout: int = 4          # seconds, per candidate page when scanning many per site
    connectivity_check_interval: float = 5.0   # seconds between online/offline checks
    connectivity_check_host: str = "8.8.8.8"
    connectivity_check_port: int = 53

    # --- Matching / confidence ---
    confidence_threshold: int = 40      # 0-100, minimum score to accept a candidate
    high_follower_flag: int = 50_000    # flag accounts above this as worth double-checking
    low_follower_flag: int = 10         # flag accounts below this as possibly a placeholder/fake account
    review_confidence_margin: int = 15  # accepted matches within this many points of the threshold get tagged for review
    india_only: bool = False            # toggle: penalize candidates that look like a non-Indian business
    website_only_discovery: bool = False  # toggle: only accept Instagram links found on the company's own website, skip search fallback entirely
    scoring: ScoringWeights = field(default_factory=ScoringWeights)

    # --- Performance ---
    contact_scrape_workers: int = 8     # parallel threads for website/contact scraping
    max_search_candidates: int = 3      # how many DuckDuckGo results to try per company
    check_post_captions: bool = False   # opt-in: adds real post captions to matching (needs login, slower)
    max_post_captions: int = 2          # how many recent posts to check when enabled

    # --- Resume / autosave ---
    autosave_every_n_rows: int = 20
    force_refresh: bool = False         # if True, re-scrape rows that already have data

    # --- Long-run memory management (10,000+ companies) ---
    browser_recycle_every_n_rows: int = 200   # restart the Chrome session periodically
    gc_every_n_rows: int = 50                 # force a garbage-collection pass periodically
    website_cache_max_entries: int = 2000     # cap on in-memory website/instagram lookup cache


CONFIG = Config()
