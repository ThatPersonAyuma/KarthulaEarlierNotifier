
# scripts/merge_nasa.py

from pathlib import Path
import pandas as pd

INPUT_DIR = Path("data/raw/nasa_power")
OUTPUT_FILE = INPUT_DIR / "nasa_power_indonesia.csv"

files = list(INPUT_DIR.glob("lat_*_lon_*.csv"))

if not files:
    raise FileNotFoundError("No NASA CSV files found")

frames = []

for file in files:

    try:
        df = pd.read_csv(file)
        frames.append(df)

    except Exception as error:
        print(f"Failed: {file.name} - {error}")

result = pd.concat(
    frames,
    ignore_index=True,
)

result["date"] = pd.to_datetime(
    result["date"],
    errors="coerce",
)

result = result.drop_duplicates(
    subset=["grid_id", "date"],
)

result = result.sort_values(
    ["grid_id", "date"],
)

result.to_csv(
    OUTPUT_FILE,
    index=False,
)

print("Total rows:", len(result))
print("Total grids:", result["grid_id"].nunique())
print("Date range:", result["date"].min(), "-", result["date"].max())
print("Saved:", OUTPUT_FILE)
