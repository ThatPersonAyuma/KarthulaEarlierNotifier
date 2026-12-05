
# scripts/download_sipongi.py

import re
import json
import logging

from pathlib import Path
from urllib.parse import urljoin

import requests

from playwright.sync_api import (
    sync_playwright,
    TimeoutError as PlaywrightTimeoutError,
)


# =========================================================
# CONFIGURATION
# =========================================================

BASE_URL = (
    "https://sipongi.gakkum.kehutanan.go.id"
)

HOTSPOT_URL = (
    f"{BASE_URL}/sebaran-titik-panas"
)

OUTPUT_DIR = Path("data/raw/sipongi")

FORMATS = [
    "XLSX",
    "TXT",
    "KMZ",
]

HEADLESS = True

OUTPUT_DIR.mkdir(
    parents=True,
    exist_ok=True,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)


# =========================================================
# REQUESTS CHECK
# =========================================================

def inspect_sipongi():

    session = requests.Session()

    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 "
            "(Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 "
            "Chrome/120.0 Safari/537.36"
        )
    })

    response = session.get(
        HOTSPOT_URL,
        timeout=60,
    )

    response.raise_for_status()

    logging.info(
        "SiPongi status: %s",
        response.status_code,
    )

    # Save HTML for endpoint inspection.
    (OUTPUT_DIR / "sipongi_page.html").write_text(
        response.text,
        encoding="utf-8",
    )

    # Detect visible download links.
    links = re.findall(
        r'href=["\']([^"\']+)["\']',
        response.text,
        flags=re.IGNORECASE,
    )

    download_links = [
        urljoin(BASE_URL, link)
        for link in links
        if any(
            fmt.lower() in link.lower()
            for fmt in FORMATS
        )
    ]

    logging.info(
        "Detected download links: %s",
        download_links,
    )

    return download_links


# =========================================================
# BROWSER DOWNLOAD
# =========================================================

def download_with_playwright():

    with sync_playwright() as playwright:

        browser = playwright.chromium.launch(
            channel="chrome",
            headless=HEADLESS,
        )

        context = browser.new_context(
            accept_downloads=True,
        )

        page = context.new_page()

        logging.info("Opening SiPongi...")

        page.goto(
            HOTSPOT_URL,
            wait_until="domcontentloaded",
            timeout=120000,
        )

        page.wait_for_timeout(5000)

        # Inspect dropdowns.
        selects = page.locator("select")

        select_count = selects.count()

        logging.info(
            "Found %s select elements",
            select_count,
        )

        dropdown_info = []

        for index in range(select_count):

            select = selects.nth(index)

            options = select.locator("option")

            option_data = []

            for j in range(options.count()):

                option = options.nth(j)

                option_data.append({
                    "value": option.get_attribute("value"),
                    "text": (
                        option.inner_text().strip()
                    ),
                })

            dropdown_info.append({
                "index": index,
                "options": option_data,
            })

        # Save available filters for inspection.
        with open(
            OUTPUT_DIR / "dropdown_options.json",
            "w",
            encoding="utf-8",
        ) as file:

            json.dump(
                dropdown_info,
                file,
                indent=4,
                ensure_ascii=False,
            )

        logging.info(
            "Dropdown information saved."
        )

        # Identify the period dropdown.
        # On the current page, the first dropdown
        # corresponds to Periode. Verify this in JSON.
        if select_count == 0:
            raise RuntimeError(
                "No dropdown detected. "
                "Check the page structure."
            )

        period_select = selects.nth(0)

        period_options = []

        for j in range(
            period_select.locator("option").count()
        ):

            option = period_select.locator(
                "option"
            ).nth(j)

            value = option.get_attribute("value")
            label = option.inner_text().strip()

            if value and label:
                period_options.append({
                    "value": value,
                    "label": label,
                })

        logging.info(
            "Available periods: %s",
            period_options,
        )

        # Try to download each available period.
        # Other filters remain at their default,
        # which should represent the unfiltered selection.
        for period in period_options:

            value = period["value"]
            label = period["label"]

            # Ignore placeholder entries.
            if (
                label.lower() in [
                    "pilih",
                    "select",
                    "-- pilih --",
                    "periode",
                ]
            ):
                continue

            logging.info(
                "Selecting period: %s",
                label,
            )

            try:
                period_select.select_option(
                    value=value
                )

                page.wait_for_timeout(2000)

                for fmt in FORMATS:

                    filename = (
                        f"hotspot_{value}.{fmt.lower()}"
                    )

                    output_file = (
                        OUTPUT_DIR / filename
                    )

                    if output_file.exists():
                        continue

                    logging.info(
                        "Downloading %s for %s",
                        fmt,
                        label,
                    )

                    # Find download link/button by text.
                    locator = page.get_by_text(
                        re.compile(
                            rf"Download\s+{fmt}",
                            re.IGNORECASE,
                        ),
                        exact=False,
                    )

                    if locator.count() == 0:
                        locator = page.get_by_text(
                            re.compile(
                                rf"Unduh\s+{fmt}",
                                re.IGNORECASE,
                            ),
                            exact=False,
                        )

                    if locator.count() == 0:

                        logging.warning(
                            "Download %s not found",
                            fmt,
                        )

                        continue

                    try:

                        with page.expect_download(
                            timeout=90000
                        ) as download_info:

                            locator.first.click()

                        download = (
                            download_info.value
                        )

                        download.save_as(
                            str(output_file)
                        )

                        logging.info(
                            "Saved: %s",
                            output_file,
                        )

                    except PlaywrightTimeoutError:

                        logging.warning(
                            "No download event for %s",
                            fmt,
                        )

                    page.wait_for_timeout(1000)

                # Reload page to avoid stale form state.
                page.goto(
                    HOTSPOT_URL,
                    wait_until="domcontentloaded",
                )

                page.wait_for_timeout(3000)

                period_select = (
                    page.locator("select").nth(0)
                )

            except Exception as error:

                logging.exception(
                    "Period failed: %s - %s",
                    label,
                    error,
                )

        # Save screenshot for debugging.
        page.screenshot(
            path=str(
                OUTPUT_DIR / "sipongi_debug.png"
            ),
            full_page=True,
        )

        browser.close()


# =========================================================
# MAIN
# =========================================================

def main():

    logging.info("Checking requests access...")

    try:
        links = inspect_sipongi()

        if links:
            logging.info(
                "Direct download links detected. "
                "Inspect sipongi_page.html before using them."
            )

    except Exception as error:

        logging.warning(
            "Requests inspection failed: %s",
            error,
        )

    logging.info(
        "Starting Playwright download..."
    )

    download_with_playwright()

    logging.info(
        "SiPongi download process completed."
    )


if __name__ == "__main__":
    main()
