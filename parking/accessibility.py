import json
from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely.errors import GEOSException
from shapely.geometry import shape

from .inputs import METRIC_CRS, WGS84, coordinate_points, load_inventory, read_csv, write_csv


def load_buildings(path: Path, area: str) -> gpd.GeoDataFrame:
    data = read_csv(path, "censusyear", "cluesmallarea", "propertyid", "buildingname", "latitude", "longitude")
    data["year"] = pd.to_numeric(data["censusyear"], errors="coerce")
    scoped = data.loc[data["cluesmallarea"].eq(area)].copy()
    newest = scoped["year"].max()
    if pd.isna(newest):
        raise ValueError(f"No building census year was found for {area!r}")
    scoped = scoped.loc[scoped["year"].eq(newest)].drop_duplicates(
        ["propertyid", "buildingname", "latitude", "longitude"]
    )
    # Property IDs may cover more than one building. This row ID belongs to this export only.
    scoped["building_row"] = range(1, len(scoped) + 1)
    scoped = scoped.rename(columns={"propertyid": "property_id", "buildingname": "building_name"})
    return coordinate_points(scoped, "latitude", "longitude")[
        ["building_row", "property_id", "building_name", "year", "geometry"]
    ].reset_index(drop=True)


def parse_footpath(value):
    if pd.isna(value):
        return None
    try:
        payload = json.loads(value)
        if not isinstance(payload, dict):
            return None
        geometry = shape(payload)
    except (ValueError, TypeError, KeyError, GEOSException):
        return None
    if geometry.is_empty or not geometry.is_valid or geometry.geom_type not in {"Polygon", "MultiPolygon", "LineString", "MultiLineString"}:
        return None
    return geometry


def load_footpaths(path: Path) -> tuple[gpd.GeoDataFrame, int]:
    source = read_csv(path, "geoshape", "gradepc")
    rows = pd.DataFrame({"footpath_row": range(1, len(source) + 1),
                         "reported_grade_pct": pd.to_numeric(source["gradepc"], errors="coerce")})
    legs = gpd.GeoDataFrame(rows, geometry=source["geoshape"].map(parse_footpath), crs=WGS84)
    invalid = int(legs.geometry.isna().sum())
    return legs.loc[legs.geometry.notna()].to_crs(METRIC_CRS).reset_index(drop=True), invalid


def associate_buildings(buildings: gpd.GeoDataFrame, locations: gpd.GeoDataFrame, radius_m: float) -> pd.DataFrame:
    pairs = buildings.sjoin(locations[["location_id", "geometry"]], how="left", predicate="dwithin", distance=radius_m)
    found = pairs["index_right"].notna()
    pairs["distance_m"] = float("nan")
    if found.any():
        matched_points = locations.geometry.loc[pairs.loc[found, "index_right"].astype(int)]
        pairs.loc[found, "distance_m"] = pairs.loc[found].geometry.distance(matched_points, align=False).to_numpy()
    choices = pairs.sort_values(["building_row", "distance_m", "location_id"], kind="stable")
    choices["distance_rank"] = choices.groupby("building_row").cumcount() + 1
    choices = choices.loc[choices["distance_rank"].le(3)].copy()
    choices["distance_rank"] = choices["distance_rank"].where(choices["location_id"].notna()).astype("Int64")
    choices["distance_m"] = choices["distance_m"].round(2)
    return pd.DataFrame(choices.drop(columns=["geometry", "index_right"]))


def associate_footpaths(locations: gpd.GeoDataFrame, footpaths: gpd.GeoDataFrame, radius_m: float) -> pd.DataFrame:
    nearest = locations[["location_id", "geometry"]].sjoin_nearest(
        footpaths, how="left", max_distance=radius_m, distance_col="distance_m"
    )
    nearest["nearest_geometry_count"] = nearest.groupby("location_id")["footpath_row"].transform("count")
    output = nearest.sort_values("footpath_row", kind="stable").drop_duplicates("location_id").copy()
    output["grade_status"] = "no_nearby_footpath"
    found = output["footpath_row"].notna()
    output.loc[found, "grade_status"] = "missing_grade"
    output.loc[found & output["reported_grade_pct"].notna(), "grade_status"] = "source_grade_available"
    ambiguous = output["nearest_geometry_count"].gt(1)
    output.loc[ambiguous, "grade_status"] = "ambiguous_footpaths"
    output.loc[ambiguous, ["footpath_row", "reported_grade_pct"]] = pd.NA
    output["distance_m"] = output["distance_m"].round(2)
    output["footpath_row"] = output["footpath_row"].astype("Int64")
    return pd.DataFrame(output.drop(columns=["geometry", "index_right"]))


def run(args) -> dict:
    locations = load_inventory(args.inventory)
    buildings = load_buildings(args.buildings, args.area)
    footpaths, invalid = load_footpaths(args.footpaths)
    nearby = associate_buildings(buildings, locations, args.building_radius_m)
    grades = associate_footpaths(locations, footpaths, args.footpath_radius_m)
    write_csv(nearby, args.output_dir / "building_parking_candidates.csv")
    write_csv(grades, args.output_dir / "parking_footpath_context.csv")
    buildings_with_candidate = nearby.loc[nearby["location_id"].notna(), "building_row"].nunique()
    return {"buildings": len(buildings), "buildings_with_candidate": buildings_with_candidate,
            "invalid_footpath_geometries": invalid, "locations": len(grades),
            "footpath_grade_status": grades["grade_status"].value_counts().to_dict()}
