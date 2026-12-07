# src/download_sipongi.py

import json
import logging
import re
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import requests
from playwright.sync_api import (
    Browser,
    Locator,
    Page,
    Playwright,
    sync_playwright,
)
from playwright.sync_api import (
    Error as PlaywrightError,
)
from playwright.sync_api import (
    TimeoutError as PlaywrightTimeoutError,
)

# =========================================================
# CONFIGURATION
# =========================================================

BASE_URL = "https://sipongi.gakkum.kehutanan.go.id"
HOTSPOT_URL = f"{BASE_URL}/sebaran-titik-panas"
OUTPUT_DIR = Path("data/raw/sipongi")
FORMATS: tuple[str, ...] = ("XLSX", "TXT", "KMZ")
HEADLESS = True

IGNORED_PERIOD_VALUES: frozenset[str] = frozenset({"custom"})
IGNORED_PERIOD_LABELS: frozenset[str] = frozenset({
    "pilih",
    "select",
    "-- pilih --",
    "periode",
    "pilih tanggal",
})
SAFE_VALUE_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")

REQUEST_TIMEOUT_SEC = 60
PAGE_LOAD_TIMEOUT_MS = 120_000
DOWNLOAD_TIMEOUT_MS = 90_000
POST_NAV_WAIT_MS = 5_000
RELOAD_WAIT_MS = 3_000
FILTER_SETTLE_WAIT_MS = 3_000
DROPDOWN_VISIBLE_TIMEOUT_MS = 5_000
POST_DOWNLOAD_WAIT_MS = 1_000

logger = logging.getLogger(__name__)


# =========================================================
# PATH & REQUESTS HELPERS
# =========================================================


def _safe_output_path(value: str, fmt: str) -> Path:
    """Build and validate a hotspot output path inside OUTPUT_DIR."""
    if not SAFE_VALUE_PATTERN.fullmatch(value):
        raise ValueError(f"Unsafe period value for filename: {value!r}")

    output_root = OUTPUT_DIR.resolve()
    candidate = (output_root / f"hotspot_{value}.{fmt.lower()}").resolve()
    if not candidate.is_relative_to(output_root):
        raise ValueError(f"Resolved output path escapes OUTPUT_DIR: {candidate}")
    return candidate


def inspect_sipongi() -> list[str]:
    """Fetch the SiPongi hotspot HTML page and return detected download links."""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 "
            "(Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 "
            "Chrome/120.0 Safari/537.36"
        )
    }

    with requests.Session() as session:
        session.headers.update(headers)
        response = session.get(HOTSPOT_URL, timeout=REQUEST_TIMEOUT_SEC)
        response.raise_for_status()

    logger.info("SiPongi status: %s", response.status_code)
    (OUTPUT_DIR / "sipongi_page.html").write_text(
        response.text,
        encoding="utf-8",
    )

    links = re.findall(
        r'href=["\']([^"\']+)["\']',
        response.text,
        flags=re.IGNORECASE,
    )
    download_links = [
        urljoin(BASE_URL, link)
        for link in links
        if any(fmt.lower() in link.lower() for fmt in FORMATS)
    ]
    logger.info("Detected download links: %s", download_links)
    return download_links


# =========================================================
# PLAYWRIGHT HELPERS
# =========================================================


def _launch_browser(playwright: Playwright) -> Browser:
    """Launch Chrome when available, otherwise fall back to Playwright Chromium."""
    try:
        return playwright.chromium.launch(channel="chrome", headless=HEADLESS)
    except (PlaywrightError, OSError) as error:
        logger.warning(
            "Chrome channel unavailable (%s); falling back to Playwright Chromium.",
            error,
        )
        return playwright.chromium.launch(headless=HEADLESS)


def _extract_dropdowns(page: Page) -> list[dict[str, Any]]:
    """Inspect all <select> dropdowns on the page and persist dropdown_options.json."""
    selects = page.locator("select").all()
    logger.info("Found %s select elements", len(selects))

    dropdown_info: list[dict[str, Any]] = []
    for index, select in enumerate(selects):
        option_data = [
            {
                "value": option.get_attribute("value"),
                "text": option.inner_text().strip(),
            }
            for option in select.locator("option").all()
        ]
        dropdown_info.append({"index": index, "options": option_data})

    options_path = OUTPUT_DIR / "dropdown_options.json"
    options_path.write_text(
        json.dumps(dropdown_info, indent=4, ensure_ascii=False),
        encoding="utf-8",
    )
    logger.info("Dropdown information saved.")
    return dropdown_info


def _extract_period_options(
    dropdown_info: list[dict[str, Any]],
) -> list[dict[str, str]]:
    """Extract selectable period options from the first collected dropdown."""
    if not dropdown_info:
        raise RuntimeError("No dropdown detected. Check the page structure.")

    raw_options = dropdown_info[0]["options"]
    return [
        {"value": str(opt["value"]), "label": str(opt["text"])}
        for opt in raw_options
        if opt.get("value") and opt.get("text")
    ]


def _ensure_unduh_menu_open(page: Page) -> Locator | None:
    """Ensure the Bootstrap Unduh dropdown is expanded and return its menu."""
    dropdown = page.locator("div.dropdown", has=page.locator("button:has-text('Unduh')")).first
    if dropdown.count() == 0:
        return None

    button = dropdown.locator("button:has-text('Unduh')").first
    menu = dropdown.locator(".dropdown-menu").first
    if button.is_visible() and button.get_attribute("aria-expanded") != "true":
        button.click()
        menu.wait_for(state="visible", timeout=DROPDOWN_VISIBLE_TIMEOUT_MS)
    return menu


def _download_format(page: Page, value: str, label: str, fmt: str) -> None:
    """Download one hotspot format for a selected period into OUTPUT_DIR."""
    output_file = _safe_output_path(value, fmt)
    if output_file.exists() and output_file.stat().st_size > 0:
        return

    logger.info("Downloading %s for %s", fmt, label)
    menu = _ensure_unduh_menu_open(page)
    search_root: Page | Locator = menu if menu is not None else page

    pattern = re.compile(rf"(?:Download|Unduh)\s+{re.escape(fmt)}", re.IGNORECASE)
    item = search_root.get_by_text(pattern, exact=False).first
    if item.count() == 0 or not item.is_visible():
        logger.warning("Download %s not found or not visible", fmt)
        return

    temp_file = output_file.with_suffix(f"{output_file.suffix}.part")
    try:
        with page.expect_download(timeout=DOWNLOAD_TIMEOUT_MS) as download_info:
            item.click()
        download = download_info.value
        download.save_as(str(temp_file))
        if temp_file.stat().st_size == 0:
            temp_file.unlink(missing_ok=True)
            logger.warning("Empty download discarded for %s", fmt)
            return
        temp_file.replace(output_file)
        logger.info("Saved: %s", output_file)
    except PlaywrightTimeoutError:
        temp_file.unlink(missing_ok=True)
        logger.warning("No download event for %s", fmt)

    page.wait_for_timeout(POST_DOWNLOAD_WAIT_MS)


def _download_period(page: Page, period: dict[str, str]) -> None:
    """Select one period, apply filters, and download every configured format."""
    value = period["value"]
    label = period["label"]

    if (
        value.lower() in IGNORED_PERIOD_VALUES
        or label.lower() in IGNORED_PERIOD_LABELS
    ):
        return

    logger.info("Selecting period: %s", label)
    period_select = page.locator("#periode")
    if period_select.count() == 0:
        period_select = page.locator("select").nth(0)

    period_select.select_option(value=value)
    apply_button = page.locator("button:has-text('Pilih')").first
    if apply_button.count() > 0 and apply_button.is_visible():
        apply_button.click()
    page.wait_for_timeout(FILTER_SETTLE_WAIT_MS)

    for fmt in FORMATS:
        _download_format(page, value, label, fmt)

    page.goto(HOTSPOT_URL, wait_until="domcontentloaded", timeout=PAGE_LOAD_TIMEOUT_MS)
    page.wait_for_timeout(RELOAD_WAIT_MS)


def download_with_playwright() -> None:
    """Open the SiPongi hotspot page with Playwright and download all periods."""
    with (
        sync_playwright() as playwright,
        _launch_browser(playwright) as browser,
        browser.new_context(accept_downloads=True) as context,
    ):
        page = context.new_page()
        logger.info("Opening SiPongi...")
        page.goto(
            HOTSPOT_URL,
            wait_until="domcontentloaded",
            timeout=PAGE_LOAD_TIMEOUT_MS,
        )
        page.wait_for_timeout(POST_NAV_WAIT_MS)

        dropdown_info = _extract_dropdowns(page)
        period_options = _extract_period_options(dropdown_info)
        logger.info("Available periods: %s", period_options)

        for period in period_options:
            try:
                _download_period(page, period)
            except (PlaywrightError, OSError, ValueError):
                logger.exception("Period failed: %s", period["label"])

        page.screenshot(
            path=str(OUTPUT_DIR / "sipongi_debug.png"),
            full_page=True,
        )


# =========================================================
# MAIN
# =========================================================


def main() -> None:
    """Run SiPongi HTTP inspection followed by Playwright hotspot downloads."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    logger.info("Checking requests access...")
    try:
        links = inspect_sipongi()
        if links:
            logger.info(
                "Direct download links detected. "
                "Inspect sipongi_page.html before using them."
            )
    except (requests.RequestException, OSError) as error:
        logger.warning("Requests inspection failed: %s", error)

    logger.info("Starting Playwright download...")
    download_with_playwright()
    logger.info("SiPongi download process completed.")


if __name__ == "__main__":
    main()
