
# scripts/download_nasa.py

import json
import time
import logging
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
import math
import requests
import pandas as pd
import geopandas as gpd

from shapely.geometry import box
from tqdm import tqdm


# =========================================================
# CONFIGURATION
# =========================================================

BASE_URL = (
    "https://power.larc.nasa.gov/"
    "api/temporal/daily/point"
)

START_DATE = "20190101"
END_DATE = "20251231"

COMMUNITY = "AG"

PARAMETERS = [
    "T2M",
    "T2M_MAX",
    "T2M_MIN",
    "RH2M",
    "PRECTOTCORR",
    "WS10M",
    "ALLSKY_SFC_SW_DWN",
]

GRID_SIZE = 0.5

MAX_WORKERS = 3
REQUEST_DELAY = 0.3
MAX_RETRIES = 5

OUTPUT_DIR = Path("data/raw/nasa_power")
BOUNDARY_FILE = Path(
    "data/raw/boundaries/indonesia_adm1.geojson"
)

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)


# =========================================================
# SESSION
# =========================================================

session = requests.Session()

session.headers.update({
    "User-Agent": "ForestFireAnalytics/1.0",
    "Accept": "application/json",
})


# =========================================================
# GENERATE NASA GRID POINTS
# =========================================================

def generate_grid(boundary_file, resolution=0.5):

    gdf = gpd.read_file(boundary_file)

    if gdf.crs is None:
        raise ValueError("Boundary CRS is missing")

    gdf = gdf.to_crs("EPSG:4326")

    indonesia = gdf.geometry.union_all()

    minx, miny, maxx, maxy = indonesia.bounds

    # NASA POWER regular half-degree grid centers.


    half = resolution / 2

    lon_start = math.ceil(
        (minx + 180 - half) / resolution
    )

    lon_end = math.floor(
        (maxx + 180 - half) / resolution
    )

    lat_start = math.ceil(
        (miny + 90 - half) / resolution
    )

    lat_end = math.floor(
        (maxy + 90 - half) / resolution
    )

    lons = [
        -180 + half + i * resolution
        for i in range(lon_start, lon_end + 1)
    ]

    lats = [
        -90 + half + i * resolution
        for i in range(lat_start, lat_end + 1)
    ]

    points = []

    for lat in lats:
        for lon in lons:

            if not (
                miny <= lat <= maxy
                and minx <= lon <= maxx
            ):
                continue

            point = box(
                lon - 0.000001,
                lat - 0.000001,
                lon + 0.000001,
                lat + 0.000001,
            )

            if indonesia.intersects(point):

                points.append({
                    "latitude": round(lat, 4),
                    "longitude": round(lon, 4),
                })

    df = pd.DataFrame(points).drop_duplicates()

    df["grid_id"] = (
        "lat_"
        + df["latitude"].astype(str)
        + "_lon_"
        + df["longitude"].astype(str)
    )

    return df.reset_index(drop=True)


# =========================================================
# DOWNLOAD ONE GRID
# =========================================================

def download_grid(grid):

    lat = grid["latitude"]
    lon = grid["longitude"]
    grid_id = grid["grid_id"]

    output_file = OUTPUT_DIR / f"{grid_id}.csv"

    # Skip completed files.
    if output_file.exists() and output_file.stat().st_size > 0:
        return "skipped"

    params = {
        "parameters": ",".join(PARAMETERS),
        "community": COMMUNITY,
        "longitude": lon,
        "latitude": lat,
        "start": START_DATE,
        "end": END_DATE,
        "format": "JSON",
        "time-standard": "UTC",
    }

    for attempt in range(MAX_RETRIES):

        try:
            response = session.get(
                BASE_URL,
                params=params,
                timeout=180,
            )

            response.raise_for_status()

            data = response.json()

            values = data["properties"]["parameter"]

            df = pd.DataFrame(values)

            df.index.name = "date"

            df = df.reset_index()

            df["date"] = pd.to_datetime(
                df["date"],
                format="%Y%m%d",
                errors="coerce",
            )

            df["latitude"] = lat
            df["longitude"] = lon
            df["grid_id"] = grid_id

            # NASA missing value sentinel.
            df[PARAMETERS] = df[PARAMETERS].replace(
                -999,
                float("nan"),
            )

            df.to_csv(
                output_file,
                index=False,
            )

            return "success"

        except Exception as error:

            wait = 2 ** attempt

            logging.warning(
                "Failed %s: %s. Retry in %s seconds",
                grid_id,
                error,
                wait,
            )

            time.sleep(wait)

    logging.error("Failed permanently: %s", grid_id)

    return "failed"


# =========================================================
# MAIN
# =========================================================

def main():

    logging.info("Generating Indonesia grid...")

    grids = generate_grid(
        BOUNDARY_FILE,
        GRID_SIZE,
    )

    grids.to_csv(
        OUTPUT_DIR / "grid_index.csv",
        index=False,
    )

    logging.info(
        "Total grid points: %s",
        len(grids),
    )

    results = {
        "success": 0,
        "skipped": 0,
        "failed": 0,
    }

    with ThreadPoolExecutor(
        max_workers=MAX_WORKERS
    ) as executor:

        futures = {
            executor.submit(download_grid, row): row
            for row in grids.to_dict("records")
        }

        for future in tqdm(
            as_completed(futures),
            total=len(futures),
            desc="NASA POWER",
        ):

            try:
                result = future.result()
                results[result] += 1

            except Exception as error:
                logging.exception(error)
                results["failed"] += 1

            time.sleep(REQUEST_DELAY)

    logging.info("Download completed: %s", results)


if __name__ == "__main__":
    main()
