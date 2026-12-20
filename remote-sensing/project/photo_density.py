#!/usr/bin/env python3
"""Deduplicate Flickr records and rasterise photo density on the embedding grid.

One record is kept per (user, day, place), where "place" is one pixel of the
AlphaEarth embedding export: Earth Engine, crs=EPSG:4326, scale=30.

Outputs in outputs/, per study area:
  <area>_dedup.pkl          deduplicated records
  photo_density_<area>.tif  band 1: records per pixel
                            band 2: Gaussian-smoothed density, records per km2
                            -1 (nodata) outside the country

Usage (from remote-sensing/project):
  ../.venv/bin/python photo_density.py
  ../.venv/bin/python photo_density.py --check-tif path/to/embedding_tile.tif
"""
import argparse
import math
import os
import pickle
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.features import geometry_mask
from rasterio.transform import from_origin
from scipy.ndimage import gaussian_filter
from shapely.geometry import shape

HERE = Path(__file__).resolve().parent
OUT = HERE / "outputs"

# Earth Engine turns scale=30 in EPSG:4326 into this pixel size (degrees), with
# pixel edges on integer multiples of it counted from (0, 0).
M_PER_DEG = 6378137 * math.pi / 180
PIX = 30 / M_PER_DEG

AREAS = {
    "portugal": {"state": "state_portugal.pkl", "lsib": "Portugal"},
    "serbia": {"state": "state_srb_.pkl", "lsib": "Serbia"},
}
NODATA = -1.0


def boundary(area):
    """LSIB boundary (the one used for the export), largest polygon only.

    For Portugal the largest polygon is the continental part. Fetched from
    Earth Engine once, then cached.
    """
    path = OUT / f"lsib_{area}.geojson"
    if not path.exists():
        import ee

        ee.Initialize(project=os.environ.get("GEE_PROJECT"))
        fc = ee.FeatureCollection("USDOS/LSIB_SIMPLE/2017").filter(
            ee.Filter.eq("country_na", AREAS[area]["lsib"])
        )
        parts = gpd.GeoSeries([shape(fc.geometry().getInfo())], crs=4326).explode()
        largest = parts.iloc[[int(np.argmax([p.area for p in parts]))]]
        largest.to_file(path, driver="GeoJSON")
    return gpd.read_file(path).geometry.iloc[0]


def grid_for(geom):
    """Transform and size of the embedding-aligned grid covering geom."""
    west, south, east, north = geom.bounds
    col0, col1 = math.floor(west / PIX), math.ceil(east / PIX)
    row0, row1 = math.floor(-north / PIX), math.ceil(-south / PIX)
    transform = from_origin(col0 * PIX, -row0 * PIX, PIX, PIX)
    return transform, row1 - row0, col1 - col0


def deduplicate(records, geom, transform, height, width):
    df = pd.DataFrame(records)
    n_raw = len(df)

    inside = gpd.points_from_xy(df.lon, df.lat).within(geom)
    df = df[inside].copy()
    n_inside = len(df)

    df["col"] = np.floor((df.lon - transform.c) / transform.a).astype(int)
    df["row"] = np.floor((df.lat - transform.f) / transform.e).astype(int)
    df["day"] = df.timestamp.dt.date
    df = df[df.col.between(0, width - 1) & df.row.between(0, height - 1)]
    df = df.sort_values("timestamp").drop_duplicates(["user_id", "day", "row", "col"])

    print(f"  {n_raw} raw -> {n_inside} inside the country -> {len(df)} user-day-pixel")
    return df


def write_raster(path, df, geom, transform, height, width, sigma_m):
    counts = np.zeros((height, width), dtype="float32")
    np.add.at(counts, (df.row.to_numpy(), df.col.to_numpy()), 1)

    # Pixels are 30 m north-south but only 30*cos(lat) m east-west.
    lats = transform.f + transform.e * (np.arange(height) + 0.5)
    cos = np.cos(np.radians(lats))
    pixel_km2 = (0.03 * 0.03 * cos).astype("float32")

    sigma_px = (sigma_m / 30, sigma_m / (30 * cos.mean()))
    density = gaussian_filter(counts, sigma_px, mode="constant")
    density /= pixel_km2[:, None]

    outside = geometry_mask([geom], (height, width), transform, all_touched=True)
    counts[outside] = NODATA
    density[outside] = NODATA

    profile = dict(
        driver="GTiff", height=height, width=width, count=2, dtype="float32",
        crs="EPSG:4326", transform=transform, nodata=NODATA, compress="deflate",
        predictor=3, tiled=True, blockxsize=512, blockysize=512, BIGTIFF="IF_SAFER",
    )
    with rasterio.open(path, "w", **profile) as dst:
        dst.write(counts, 1)
        dst.write(density, 2)
        dst.set_band_description(1, "records_per_pixel")
        dst.set_band_description(2, f"records_per_km2_gaussian_{sigma_m:g}m")
        dst.build_overviews([2, 4, 8, 16, 32], rasterio.enums.Resampling.average)


def check_alignment(tif):
    """Fail if a real embedding tile is not on the grid assumed here."""
    with rasterio.open(tif) as src:
        t = src.transform
        assert src.crs.to_epsg() == 4326, f"CRS is {src.crs}"
        assert math.isclose(t.a, PIX, rel_tol=1e-9), f"pixel size {t.a} != {PIX}"
        for edge in (t.c / PIX, t.f / PIX):
            assert abs(edge - round(edge)) < 1e-3, f"origin off grid by {edge % 1} px"
    print(f"{tif}: matches the grid")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sigma-m", type=float, default=150, help="smoothing for band 2")
    ap.add_argument("--year", type=int, help="keep only photos taken in this year")
    ap.add_argument("--check-tif", help="embedding tile to verify the grid against")
    args = ap.parse_args()

    if args.check_tif:
        check_alignment(args.check_tif)
        return

    OUT.mkdir(exist_ok=True)
    for area, cfg in AREAS.items():
        print(area)
        with open(HERE / cfg["state"], "rb") as f:
            records = pickle.load(f)["extracted"]
        if args.year:
            records = [r for r in records if r["timestamp"].year == args.year]

        geom = boundary(area)
        transform, height, width = grid_for(geom)
        df = deduplicate(records, geom, transform, height, width)

        clean = df[["user_id", "timestamp", "lat", "lon"]].to_dict("records")
        with open(OUT / f"{area}_dedup.pkl", "wb") as f:
            pickle.dump(clean, f, protocol=pickle.HIGHEST_PROTOCOL)

        tif = OUT / f"photo_density_{area}.tif"
        write_raster(tif, df, geom, transform, height, width, args.sigma_m)
        print(f"  {tif.name}: {width} x {height} px, {df.user_id.nunique()} users")


if __name__ == "__main__":
    main()
