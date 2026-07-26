"""
browser.py
Handles the visible Chrome window used for search + Instagram lookups.
Kept as ONE real browser (not headless) so that if a captcha/verification
page shows up, the user can solve it by hand in the same window and the
script simply resumes using the same session/cookies.
"""

import os
import random
import time

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from webdriver_manager.chrome import ChromeDriverManager

# Multiplies every human_delay() call. GUI speed setting adjusts this:
# 1.0 = Safe (default), 0.5 = Balanced, 0.2 = Fast.
DELAY_MULTIPLIER = 1.0

PROFILE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "chrome_profile")


def make_driver(headless: bool = False):
    """Create a visible Chrome window. headless=False on purpose -
    the whole point is the user can see + solve captchas in it."""
    options = Options()
    if headless:
        options.add_argument("--headless=new")
    options.add_argument("--start-maximized")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)
    options.add_argument(f"--user-data-dir={PROFILE_DIR}")
    options.add_argument(
        "user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )

    service = Service(ChromeDriverManager().install())
    driver = webdriver.Chrome(service=service, options=options)

    # Small extra step to look less like a bare automation session.
    try:
        driver.execute_cdp_cmd(
            "Page.addScriptToEvaluateOnNewDocument",
            {
                "source": """
                Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
                """
            },
        )
    except Exception:
        pass

    return driver


def human_delay(a: float = 1.5, b: float = 4.0):
    """Random pause so requests don't fire at a robotic constant rate.
    Scaled by DELAY_MULTIPLIER so the GUI's speed setting affects every
    call site without threading a parameter through everything."""
    time.sleep(random.uniform(a, b) * DELAY_MULTIPLIER)


def search_engine_blocked(driver) -> bool:
    """Check specifically for a DuckDuckGo/search-engine bot wall.
    Scoped to just this context so it doesn't false-positive on other sites."""
    try:
        text = driver.page_source.lower()
        title = driver.title.lower()
    except Exception:
        return False
    signals = ["unusual traffic", "verify you are human",
               "enter the characters you see", "are you a robot"]
    return any(s in text for s in signals) or any(s in title for s in signals)


def instagram_blocked(driver) -> bool:
    """Genuine captcha / account-challenge wall - the kind that actually
    needs a human to solve something. Does NOT include a plain login wall,
    since there's nothing to 'solve' there (see instagram_login_wall)."""
    try:
        url = driver.current_url.lower()
    except Exception:
        return False
    if any(p in url for p in ("/challenge/", "/accounts/suspended")):
        return True
    try:
        from selenium.webdriver.common.by import By
        captcha_frames = driver.find_elements(
            By.CSS_SELECTOR, "iframe[src*='captcha'], iframe[title*='recaptcha']"
        )
        if captcha_frames:
            return True
    except Exception:
        pass
    return False


def instagram_login_wall(driver) -> bool:
    """A plain 'please log in to continue' redirect. Common for logged-out
    automated traffic after a handful of profile views. Not something
    'Resume' can fix - only logging into a real account avoids it."""
    try:
        url = driver.current_url.lower()
    except Exception:
        return False
    return "/accounts/login" in url
