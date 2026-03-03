import csv
import os
import random
import re
import time
from collections import defaultdict
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from webdriver_manager.chrome import ChromeDriverManager

# ---------------------------------------------------------------------------
# Rating weights (must total 100)
# ---------------------------------------------------------------------------
WEIGHT_VIEWS = 50
WEIGHT_LIKES = 20
WEIGHT_SHARES = 20
WEIGHT_COMMENTS = 5
WEIGHT_REPOSTS = 5

SCROLL_COUNT = 10

# Pause range (seconds) between scrolls — randomised each time
SCROLL_PAUSE_MIN = 4
SCROLL_PAUSE_MAX = 8

# Pause range when loading individual reel / profile pages
PAGE_LOAD_MIN = 3
PAGE_LOAD_MAX = 6

OUTPUT_FILE = "instagram_reels_data.csv"
SCREENSHOTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "screenshots")
PROFILE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "chrome_profile")

# A real Chrome 124 user-agent to avoid the default Selenium UA fingerprint
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

# JS: find the poster's username from the visible reel overlay.
# The poster link has href="/{username}/reels/" with aria-label="{username} reels".
FIND_USERNAME_JS = """
var links = document.querySelectorAll('a[role="link"][href$="/reels/"]');
for (var i = 0; i < links.length; i++) {
    var h = links[i].getAttribute('href');
    var m = h.match(/^\\/([a-zA-Z0-9._]+)\\/reels\\/$/);
    if (m) {
        var r = links[i].getBoundingClientRect();
        if (r.width > 0 && r.height > 0 && r.top > 0 && r.top < window.innerHeight)
            return m[1];
    }
}
return '';
"""

# JS: read view count from a profile reel thumbnail (works even if CSS-hidden)
VIEW_FROM_PROFILE_JS = """
var link = document.querySelector('a[href*="/reel/' + arguments[0] + '/"]');
if (!link) return '';
var svg = link.querySelector('svg[aria-label="View Count Icon"]');
if (!svg) return '';
var container = svg.closest('div').parentElement;
if (!container) return '';
var spans = container.querySelectorAll('span');
for (var i = 0; i < spans.length; i++) {
    var t = spans[i].textContent.trim();
    if (t && /^[\\d,.]+[KkMmBb]?$/.test(t)) return t;
}
return '';
"""


# JS: extract the audio/song name from the reel page overlay
FIND_SONG_JS = """
var audioLink = document.querySelector('a[href*="/reels/audio/"]');
if (audioLink) {
    var text = audioLink.textContent.trim();
    if (text) return text;
}
var songSpan = document.querySelector('span[class*="audio"] span');
if (songSpan) return songSpan.textContent.trim();
return '';
"""


def human_pause(lo: float = PAGE_LOAD_MIN, hi: float = PAGE_LOAD_MAX) -> None:
    """Sleep for a random duration between lo and hi seconds."""
    time.sleep(random.uniform(lo, hi))


def human_move(driver: webdriver.Chrome) -> None:
    """Move the mouse to a random spot on screen to mimic natural cursor drift."""
    try:
        width = driver.execute_script("return window.innerWidth;") or 1200
        height = driver.execute_script("return window.innerHeight;") or 800
        x = random.randint(int(width * 0.2), int(width * 0.8))
        y = random.randint(int(height * 0.2), int(height * 0.8))
        ActionChains(driver).move_by_offset(x // 10, y // 10).perform()
    except Exception:
        pass


def parse_metric(text: str) -> int:
    """Turn Instagram shorthand like '1.2M', '45.3K', '320' into an integer."""
    if not text:
        return 0
    text = text.strip().replace(",", "")
    multipliers = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000}
    match = re.match(r"^([\d.]+)\s*([kmb])?", text, re.IGNORECASE)
    if not match:
        return 0
    number = float(match.group(1))
    suffix = (match.group(2) or "").lower()
    return int(number * multipliers.get(suffix, 1))


def setup_browser() -> webdriver.Chrome:
    options = webdriver.ChromeOptions()
    options.add_argument("--start-maximized")
    options.add_argument("--disable-notifications")
    options.add_argument(f"--user-agent={USER_AGENT}")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)

    Path(PROFILE_DIR).mkdir(exist_ok=True)
    options.add_argument(f"--user-data-dir={PROFILE_DIR}")

    service = Service(ChromeDriverManager().install())
    driver = webdriver.Chrome(service=service, options=options)

    # Hide the navigator.webdriver property that Instagram can detect
    driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {
        "source": "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
    })
    return driver


def wait_for_login(driver: webdriver.Chrome) -> None:
    driver.get("https://www.instagram.com/")
    human_pause(4, 6)

    logged_in = driver.execute_script("""
        return document.querySelector('a[href*="/direct/"]') !== null
            || document.querySelector('svg[aria-label="Home"]') !== null
            || document.querySelector('a[href*="/accounts/activity/"]') !== null
            || document.querySelector('span[aria-label="Profile"]') !== null;
    """)

    if logged_in:
        print("\n[*] Already logged in (session restored from previous run).")
    else:
        input(
            "\n>>> Please log in to Instagram in the browser window.\n"
            ">>> Once you are logged in, come back here and press ENTER to continue... "
        )


# ---------------------------------------------------------------------------
# Phase 1: Scroll Reels feed — collect shortcode + username only
# ---------------------------------------------------------------------------

def collect_reels(driver: webdriver.Chrome) -> list[dict]:
    """Scroll the Reels feed and collect shortcode + poster username.

    Shortcode comes from the URL bar (/reels/CODE/).
    Username comes from the visible poster link (/{username}/reels/).
    """
    driver.get("https://www.instagram.com/reels/")
    human_pause(5, 8)

    # Dismiss pop-ups
    try:
        WebDriverWait(driver, 5).until(
            EC.element_to_be_clickable(
                (By.XPATH, "//button[contains(text(), 'Not Now')]")
            )
        ).click()
        human_pause(1, 2)
    except Exception:
        pass

    # Click the page to give it focus so Arrow Down works
    driver.find_element(By.TAG_NAME, "body").click()
    human_pause(1, 2)

    collected: dict[str, dict] = {}

    print(f"[*] Scrolling {SCROLL_COUNT} times...\n")
    for i in range(SCROLL_COUNT):
        url = driver.current_url
        match = re.search(r"/reels?/([A-Za-z0-9_-]{6,})/", url)
        if match:
            code = match.group(1)
            if code not in collected:
                username = driver.execute_script(FIND_USERNAME_JS) or ""
                collected[code] = {
                    "code": code,
                    "link": f"https://www.instagram.com/reel/{code}/",
                    "username": username,
                    "views": 0,
                    "likes": 0,
                    "comments": 0,
                    "shares": 0,
                    "reposts": 0,
                    "song": "",
                    "screenshot": "",
                }
                print(f"  Scroll {i + 1}/{SCROLL_COUNT} -> "
                      f"{code} @{username} ({len(collected)} total)")
            else:
                print(f"  Scroll {i + 1}/{SCROLL_COUNT} -> "
                      f"{code} (seen) ({len(collected)} total)")
        else:
            print(f"  Scroll {i + 1}/{SCROLL_COUNT} -> no reel in URL")

        # Occasional human hesitation: scroll back up slightly before moving on
        if random.random() < 0.2:
            driver.find_element(By.TAG_NAME, "body").send_keys(Keys.ARROW_UP)
            human_pause(0.4, 1.0)

        human_move(driver)
        driver.find_element(By.TAG_NAME, "body").send_keys(Keys.ARROW_DOWN)

        # Randomised watch time — feels like a real viewer
        human_pause(SCROLL_PAUSE_MIN, SCROLL_PAUSE_MAX)

        # Occasionally add a short extra pause (15% chance) to simulate re-watching
        if random.random() < 0.15:
            print(f"  [~] Lingering a moment...")
            human_pause(2, 5)

    return list(collected.values())


# ---------------------------------------------------------------------------
# Phase 2: Visit each reel page for likes + comments
# ---------------------------------------------------------------------------

def fetch_reel_metrics(driver: webdriver.Chrome, reels: list[dict]) -> None:
    """Visit each reel's individual page and extract likes, comments, and song
    from the page source JSON + DOM."""
    print(f"\n[*] Phase 2: Fetching likes/comments/song for {len(reels)} reels...")

    for i, reel in enumerate(reels):
        code = reel["code"]
        print(f"  [{i + 1}/{len(reels)}] /reel/{code}/ ...", end="", flush=True)
        try:
            driver.get(f"https://www.instagram.com/reel/{code}/")
            human_pause(PAGE_LOAD_MIN, PAGE_LOAD_MAX)
            human_move(driver)
            source = driver.page_source

            like_matches = re.findall(r'"like_count"\s*:\s*(\d+)', source)
            if like_matches:
                reel["likes"] = max(int(m) for m in like_matches)

            comment_matches = re.findall(r'"comment_count"\s*:\s*(\d+)', source)
            if comment_matches:
                reel["comments"] = max(int(m) for m in comment_matches)

            # Song: try the DOM first, fall back to page source JSON
            song = driver.execute_script(FIND_SONG_JS) or ""
            if not song:
                song_match = re.search(
                    r'"music_info".*?"title"\s*:\s*"([^"]+)"', source
                )
                if song_match:
                    song = song_match.group(1)
                else:
                    song_match = re.search(
                        r'"original_sound_info".*?"original_audio_title"\s*:\s*"([^"]+)"',
                        source,
                    )
                    if song_match:
                        song = song_match.group(1)
            reel["song"] = song

            if not reel["username"]:
                user_match = re.search(r'"username"\s*:\s*"([^"]+)"', source)
                if user_match:
                    reel["username"] = user_match.group(1)

            print(f" likes={reel['likes']} comments={reel['comments']}"
                  f" song=\"{song[:40]}\"")
        except Exception as exc:
            print(f" error: {exc}")


# ---------------------------------------------------------------------------
# Phase 3: Fetch missing view counts from profile Reels tabs
# ---------------------------------------------------------------------------

def fetch_view_counts(driver: webdriver.Chrome, reels: list[dict]) -> None:
    """For reels still missing views, visit the poster's profile Reels tab
    and read the view count from the thumbnail overlay via JavaScript."""
    by_user: defaultdict[str, list[dict]] = defaultdict(list)
    for reel in reels:
        if reel["views"] == 0 and reel["username"]:
            by_user[reel["username"]].append(reel)

    if not by_user:
        print("\n[*] Phase 3: All reels already have view counts.")
        return

    total = sum(len(r) for r in by_user.values())
    print(f"\n[*] Phase 3: Fetching view counts for {total} reels "
          f"from {len(by_user)} profiles...")

    for username, user_reels in by_user.items():
        print(f"  @{username} ({len(user_reels)} reels)...", end="", flush=True)
        try:
            driver.get(f"https://www.instagram.com/{username}/reels/")
            human_pause(PAGE_LOAD_MIN, PAGE_LOAD_MAX)
            human_move(driver)

            for reel in user_reels:
                code = reel["code"]
                for _scroll in range(3):
                    text = driver.execute_script(VIEW_FROM_PROFILE_JS, code)
                    if text:
                        reel["views"] = parse_metric(text)
                        print(f" {code}={text}", end="", flush=True)
                        break
                    driver.execute_script("window.scrollBy(0, 600);")
                    human_pause(0.8, 1.8)

            print(" done")
        except Exception as exc:
            print(f" error: {exc}")


# ---------------------------------------------------------------------------
# Phase 4: Screenshot the video element for top-rated reels
# ---------------------------------------------------------------------------

def screenshot_top_reels(driver: webdriver.Chrome, sorted_reels: list[dict]) -> None:
    """Visit and screenshot the video element for the top 10% of reels."""
    count = max(1, len(sorted_reels) // 10)
    top = sorted_reels[:count]

    Path(SCREENSHOTS_DIR).mkdir(exist_ok=True)
    print(f"\n[*] Phase 4: Screenshotting top {count} reels (top 10%)...")

    for i, reel in enumerate(top):
        code = reel["code"]
        filename = os.path.join(SCREENSHOTS_DIR, f"{code}.png")
        print(f"  [{i + 1}/{count}] /reel/{code}/ ...", end="", flush=True)
        try:
            driver.get(f"https://www.instagram.com/reel/{code}/")
            human_pause(PAGE_LOAD_MIN, PAGE_LOAD_MAX)

            video_el = WebDriverWait(driver, 10).until(
                EC.presence_of_element_located((By.TAG_NAME, "video"))
            )
            human_pause(1, 2)
            video_el.screenshot(filename)
            reel["screenshot"] = f"screenshots/{code}.png"
            print(f" saved")
        except Exception as exc:
            reel["screenshot"] = ""
            print(f" error: {exc}")


# ---------------------------------------------------------------------------
# Rating + CSV export
# ---------------------------------------------------------------------------

def calculate_rating(data: dict) -> float:
    return (
        data["views"] * WEIGHT_VIEWS
        + data["likes"] * WEIGHT_LIKES
        + data["shares"] * WEIGHT_SHARES
        + data["comments"] * WEIGHT_COMMENTS
        + data["reposts"] * WEIGHT_REPOSTS
    ) / 100


def save_to_csv(records: list[dict], filename: str) -> None:
    headers = [
        "Instagram Link", "Views", "Likes", "Shares",
        "Comments", "Reposts", "Rating", "Song", "Screenshot",
    ]
    with open(filename, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        for rec in records:
            writer.writerow([
                rec["link"],
                rec["views"],
                rec["likes"],
                rec["shares"],
                rec["comments"],
                rec["reposts"],
                f"{rec['rating']:.1f}",
                rec.get("song", ""),
                rec.get("screenshot", ""),
            ])


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    print("=" * 60)
    print("  Instagram Reels Scraper")
    print("=" * 60)

    driver = setup_browser()

    try:
        wait_for_login(driver)

        # ---- Phase 1: Scroll feed, collect shortcode + username only --------
        print("\n[*] Phase 1: Scrolling Reels feed...")
        reels = collect_reels(driver)
        print(f"\n[*] Phase 1 complete: {len(reels)} unique reels collected.")

        if not reels:
            print("[!] No reels found. The Reels page structure may have changed.")
            return

        # ---- Phase 2: Visit each reel page for likes + comments + song -----
        fetch_reel_metrics(driver, reels)

        # ---- Phase 3: Visit profiles for view counts ------------------------
        fetch_view_counts(driver, reels)

        # ---- Calculate ratings before Phase 4 so we can rank ---------------
        print("\n[*] Calculating ratings...")
        for data in reels:
            data["rating"] = calculate_rating(data)
            data.setdefault("song", "")
            data.setdefault("screenshot", "")

        sorted_records = sorted(reels, key=lambda r: r["rating"], reverse=True)

        # ---- Phase 4: Screenshot the video for top 10% --------------------
        screenshot_top_reels(driver, sorted_records)

        # ---- Export --------------------------------------------------------
        print("\n[*] Exporting...")
        save_to_csv(sorted_records, OUTPUT_FILE)
        print(f"[*] Saved {len(sorted_records)} reels to {OUTPUT_FILE}")

        print("\n" + "-" * 140)
        print(f"{'#':<4} {'Views':<12} {'Likes':<10} {'Comments':<10} "
              f"{'Shares':<10} {'Reposts':<10} {'Rating':<12} {'Song':<30} Link")
        print("-" * 140)
        for idx, rec in enumerate(sorted_records, start=1):
            song_short = (rec["song"][:27] + "...") if len(rec["song"]) > 30 else rec["song"]
            screenshot_mark = " [screenshot]" if rec["screenshot"] else ""
            print(f"{idx:<4} {rec['views']:<12} {rec['likes']:<10} "
                  f"{rec['comments']:<10} {rec['shares']:<10} "
                  f"{rec['reposts']:<10} {rec['rating']:<12.1f} "
                  f"{song_short:<30} {rec['link']}{screenshot_mark}")
        print("-" * 140)

    finally:
        driver.quit()
        print("\n[*] Browser closed. Done.")


if __name__ == "__main__":
    main()
