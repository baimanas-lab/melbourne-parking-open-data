from pathlib import Path

import geopandas as gpd
import pandas as pd

from .inputs import METRIC_CRS, WGS84, coordinate_points, read_csv, read_geography, write_csv


def cbd_inventory(accessible_file: Path, boundary_file: Path, area: str) -> gpd.GeoDataFrame:
    places = read_geography(accessible_file, "objectid").to_crs(WGS84)
    regions = read_geography(boundary_file, "featurenam").to_crs(WGS84)
    boundary = regions.loc[regions["featurenam"].eq(area), "geometry"]
    if boundary.empty:
        raise ValueError(f"Area not found in the boundary layer: {area!r}")
    usable = places.geometry.geom_type.eq("Point") & places.geometry.is_valid
    if not usable.all():
        raise ValueError("The accessible parking layer contains missing or invalid point geometry")
    scoped = places.loc[places.geometry.intersects(boundary.union_all()), ["objectid", "geometry"]].copy()
    if scoped.empty or scoped["objectid"].isna().any() or scoped["objectid"].duplicated().any():
        raise ValueError("Expected at least one accessible location with a unique ID in the selected area")
    scoped = scoped.rename(columns={"objectid": "location_id"})
    scoped["location_id"] = scoped["location_id"].astype("string")
    scoped["latitude"] = scoped.geometry.y
    scoped["longitude"] = scoped.geometry.x
    return scoped.to_crs(METRIC_CRS).reset_index(drop=True)


def load_sensors(path: Path) -> gpd.GeoDataFrame:
    data = read_csv(path, "kerbsideid", "location", "lastupdated", "statusdescription")
    components = data["location"].str.extract(r"^\s*([-+\d.]+)\s*,\s*([-+\d.]+)\s*$")
    data["latitude"], data["longitude"] = components[0], components[1]
    data["observed_at"] = pd.to_datetime(data["lastupdated"], utc=True, errors="coerce", format="mixed")
    data["raw_status"] = data["statusdescription"].str.strip().str.casefold()
    data = data.loc[data["kerbsideid"].notna()].copy()
    # A sensor identifier appearing at more than one coordinate is not a reliable candidate.
    # Deduplicate repeated identical coordinates before checking for geographic conflicts.
    valid = coordinate_points(data, "latitude", "longitude")
    positions = valid.drop_duplicates(["kerbsideid", "latitude", "longitude"])
    conflicting = positions.loc[positions["kerbsideid"].duplicated(keep=False), "kerbsideid"]
    return (valid.loc[~valid["kerbsideid"].isin(conflicting)]
            .sort_values("observed_at", ascending=False, na_position="last", kind="stable")
            .drop_duplicates("kerbsideid")
            .rename(columns={"kerbsideid": "sensor_id"})
            [["sensor_id", "observed_at", "raw_status", "geometry"]]
            .reset_index(drop=True))


def assign_observations(inventory: gpd.GeoDataFrame, sensors: gpd.GeoDataFrame,
                        *, radius_m: float, as_of: pd.Timestamp, freshness_minutes: float) -> pd.DataFrame:
    neighbourhood = inventory[["location_id", "geometry"]].sjoin(
        sensors, how="inner", predicate="dwithin", distance=radius_m
    )
    # Reject ambiguous many-to-one and one-to-many links instead of forcing a nearest match.
    counts = neighbourhood.groupby("location_id").size()
    exclusive = neighbourhood.loc[
        ~neighbourhood["location_id"].duplicated(keep=False)
        & ~neighbourhood["sensor_id"].duplicated(keep=False)
    ]
    output = pd.DataFrame(inventory[["location_id", "latitude", "longitude"]]).merge(
        exclusive[["location_id", "sensor_id", "observed_at", "raw_status"]], on="location_id", how="left",
        validate="one_to_one",
    )
    output["candidate_count"] = output["location_id"].map(counts).fillna(0).astype(int)
    accepted = output["sensor_id"].notna()
    output["match_status"] = "no_candidate"
    output.loc[output["candidate_count"].gt(0), "match_status"] = "ambiguous"
    output.loc[accepted, "match_status"] = "matched"

    ages = (as_of - output["observed_at"]).dt.total_seconds() / 60
    output["age_minutes"] = ages.round(2)
    status = output["raw_status"].map({"unoccupied": "Available", "available": "Available", "occupied": "Occupied"})
    fresh = ages.between(0, freshness_minutes).fillna(False) & accepted
    output["availability"] = status.where(fresh).fillna("Unknown")
    output["availability_reason"] = output["match_status"].replace({"matched": "missing_timestamp"})
    output.loc[accepted & ages.lt(0), "availability_reason"] = "future_observation"
    output.loc[accepted & ages.gt(freshness_minutes), "availability_reason"] = "stale_observation"
    output.loc[fresh & status.isna(), "availability_reason"] = "unrecognised_status"
    output.loc[fresh & status.notna(), "availability_reason"] = "fresh_observation"
    output["as_of_utc"] = as_of.isoformat()
    return output.drop(columns="raw_status")


def run(args) -> dict:
    timestamp = pd.Timestamp(args.as_of)
    if pd.isna(timestamp) or timestamp.tzinfo is None:
        raise ValueError("--as-of must include an explicit time zone, e.g. 2026-12-06T00:00:00Z")
    locations = cbd_inventory(args.accessible, args.boundaries, args.area)
    output = assign_observations(locations, load_sensors(args.sensors), radius_m=args.radius_m,
                                 as_of=timestamp.tz_convert("UTC"), freshness_minutes=args.freshness_minutes)
    write_csv(output, args.output)
    return {"locations": len(output), "matches": output["match_status"].value_counts().to_dict(),
            "availability": output["availability"].value_counts().to_dict()}
