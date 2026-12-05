
# scripts/download_boundaries.py

import requests
from pathlib import Path

OUTPUT_DIR = Path("data/raw/boundaries")
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

BASE_URL = "https://www.geoboundaries.org/api/current/gbOpen"

def download_boundary(adm):

    metadata_url = f"{BASE_URL}/IDN/{adm}/"

    response = requests.get(
        metadata_url,
        timeout=60,
    )
    response.raise_for_status()

    metadata = response.json()

    download_url = metadata["gjDownloadURL"]

    geojson = requests.get(
        download_url,
        timeout=180,
    )
    geojson.raise_for_status()

    output_file = OUTPUT_DIR / f"indonesia_{adm.lower()}.geojson"

    output_file.write_bytes(geojson.content)

    print(f"Downloaded: {output_file}")

    return output_file


if __name__ == "__main__":

    download_boundary("ADM1")
    download_boundary("ADM2")
