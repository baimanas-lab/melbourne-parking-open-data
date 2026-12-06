from pathlib import Path
import re

import geopandas as gpd
import pandas as pd


METRIC_CRS = "EPSG:7855"
WGS84 = "EPSG:4326"


def field_key(label: str) -> str:
    return re.sub(r"[^a-z0-9]", "", label.casefold())


def with_field_keys(frame: pd.DataFrame) -> pd.DataFrame:
    keys = [field_key(name) for name in frame.columns]
    if len(keys) != len(set(keys)):
        raise ValueError("Two input columns have the same normalised name")
    return frame.set_axis(keys, axis="columns")


def require(frame: pd.DataFrame, *fields: str) -> None:
    missing = sorted(set(fields) - set(frame.columns))
    if missing:
        raise ValueError(f"Missing input columns: {', '.join(missing)}")


def read_csv(path: Path, *fields: str) -> pd.DataFrame:
    frame = with_field_keys(pd.read_csv(path, dtype="string", encoding="utf-8-sig", sep=None, engine="python"))
    require(frame, *fields)
    return frame


def read_geography(path: Path, *fields: str) -> gpd.GeoDataFrame:
    frame = with_field_keys(gpd.read_file(path))
    if frame.crs is None:
        raise ValueError(f"No coordinate reference system in {path.name}")
    require(frame, *fields, "geometry")
    return frame


def coordinate_points(frame: pd.DataFrame, latitude: str, longitude: str) -> gpd.GeoDataFrame:
    lat = pd.to_numeric(frame[latitude], errors="coerce")
    lon = pd.to_numeric(frame[longitude], errors="coerce")
    valid = lat.between(-90, 90) & lon.between(-180, 180)
    points = frame.loc[valid.fillna(False)].copy()
    points[latitude] = lat.loc[points.index]
    points[longitude] = lon.loc[points.index]
    return gpd.GeoDataFrame(
        points, geometry=gpd.points_from_xy(points[longitude], points[latitude]), crs=WGS84
    ).to_crs(METRIC_CRS)


def load_inventory(path: Path) -> gpd.GeoDataFrame:
    frame = read_csv(path, "locationid", "latitude", "longitude")
    if frame["locationid"].isna().any() or frame["locationid"].duplicated().any():
        raise ValueError("The location inventory must have one non-empty row per location ID")
    result = coordinate_points(frame, "latitude", "longitude")
    if len(result) != len(frame):
        raise ValueError("The location inventory contains invalid coordinates")
    return result.rename(columns={"locationid": "location_id"})


def write_csv(frame: pd.DataFrame, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(output, index=False)
