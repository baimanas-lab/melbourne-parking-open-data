import csv
from collections import Counter
from pathlib import Path
import re

import geopandas as gpd
import pandas as pd

from .inputs import coordinate_points, field_key, load_inventory, read_csv, require, with_field_keys, write_csv


DESCRIPTION = re.compile(r"^(.+?)\s+between\s+(.+?)\s+and\s+(.+)$", flags=re.IGNORECASE)
MELBOURNE_TZ = "Australia/Melbourne"
ARCHIVE_FORMAT = "%m/%d/%Y %I:%M:%S %p"


def street_text(value: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", value.casefold()).split())


def description_key(value):
    if pd.isna(value) or (parts := DESCRIPTION.fullmatch(value.strip())) is None:
        return None
    street, one, two = map(street_text, parts.groups())
    return "|".join((street, *sorted((one, two)))) if street and one and two else None


def load_segments(path: Path) -> gpd.GeoDataFrame:
    rows = read_csv(path, "roadsegmentid", "roadsegmentdescription", "latitude", "longitude")
    rows["segment_key"] = rows["roadsegmentdescription"].map(description_key).astype("string")
    rows = rows.dropna(subset=["roadsegmentid", "segment_key"])
    identities = rows[["roadsegmentid", "segment_key"]].drop_duplicates()
    # Exclude contradictory or ambiguous identifiers and descriptions from the reference.
    ambiguous_keys = identities.loc[identities["segment_key"].duplicated(keep=False), "segment_key"]
    ambiguous_ids = identities.loc[identities["roadsegmentid"].duplicated(keep=False), "roadsegmentid"]
    rows = rows.loc[~rows["segment_key"].isin(ambiguous_keys) & ~rows["roadsegmentid"].isin(ambiguous_ids)]
    return coordinate_points(rows, "latitude", "longitude")[["segment_key", "geometry"]].reset_index(drop=True)


def link_inventory(locations: gpd.GeoDataFrame, references: gpd.GeoDataFrame, radius_m: float) -> pd.DataFrame:
    nearby = locations[["location_id", "geometry"]].sjoin_nearest(
        references, how="left", max_distance=radius_m, distance_col="distance_m"
    )
    alternatives = nearby.groupby("location_id")["segment_key"].nunique()
    result = nearby.drop_duplicates("location_id").copy()
    ambiguous = result["location_id"].map(alternatives).gt(1)
    result["link_status"] = "no_reference_within_radius"
    result.loc[result["segment_key"].notna(), "link_status"] = "linked"
    result.loc[ambiguous, "link_status"] = "ambiguous_reference"
    result.loc[ambiguous, "segment_key"] = pd.NA
    result["distance_m"] = result["distance_m"].round(2)
    return pd.DataFrame(result[["location_id", "segment_key", "distance_m", "link_status"]])


def archive_keys(chunk: pd.DataFrame) -> pd.Series:
    def clean(field: str) -> pd.Series:
        return (chunk[field].str.casefold().str.replace(r"[^\w\s]", " ", regex=True)
                .str.split().str.join(" ").replace("", pd.NA))

    street, one, two = map(clean, ("streetname", "betweenstreet1", "betweenstreet2"))
    has_all_parts = street.notna() & one.notna() & two.notna()
    comes_first = one.le(two).fillna(False)
    return (street + "|" + one.where(comes_first, two) + "|" + two.where(comes_first, one)).where(has_all_parts)


def to_local_timestamp(values: pd.Series, timestamp_format: str) -> pd.Series:
    parsed = pd.to_datetime(values, format=timestamp_format, errors="coerce")
    # An unqualified local clock time during a DST transition is not enough to infer an instant.
    return parsed.dt.tz_localize(MELBOURNE_TZ, ambiguous="NaT", nonexistent="NaT")


def scan_archive(path: Path, targets: set[str], *, batch_rows: int, max_rows: int | None,
                 timestamp_format: str) -> tuple[pd.DataFrame, Counter]:
    columns = ("streetname", "betweenstreet1", "betweenstreet2", "arrivaltime", "departuretime", "durationminutes")
    with path.open(encoding="utf-8-sig", newline="") as source:
        separator = csv.Sniffer().sniff(source.readline(), delimiters=",;\t").delimiter
    header = with_field_keys(pd.read_csv(path, nrows=0, encoding="utf-8-sig", sep=separator))
    require(header, *columns)
    totals: Counter = Counter()
    by_hour: Counter = Counter()
    with pd.read_csv(path, dtype="string", encoding="utf-8-sig", sep=separator, chunksize=batch_rows,
                     nrows=max_rows, usecols=lambda name: field_key(name) in columns) as reader:
        for batch in reader:
            batch = with_field_keys(batch)
            totals["archive_rows_read"] += len(batch)
            keys = archive_keys(batch)
            keep = keys.isin(targets)
            selected = batch.loc[keep].copy()
            totals["rows_on_linked_segments"] += len(selected)
            if selected.empty:
                continue
            arrival = to_local_timestamp(selected["arrivaltime"], timestamp_format)
            departure = to_local_timestamp(selected["departuretime"], timestamp_format)
            duration = pd.to_numeric(selected["durationminutes"].str.replace(",", "", regex=False), errors="coerce")
            good = arrival.notna() & departure.notna() & departure.ge(arrival) & duration.ge(0).fillna(False)
            totals["rows_rejected"] += int((~good).sum())
            totals["valid_events"] += int(good.sum())
            valid_arrival = arrival.loc[good]
            buckets = pd.DataFrame({"segment_key": keys.loc[valid_arrival.index],
                                    "day_of_week": valid_arrival.dt.dayofweek,
                                    "hour_local": valid_arrival.dt.hour})
            by_hour.update(buckets.value_counts().to_dict())
    rows = [(*key, count) for key, count in sorted(by_hour.items())]
    return pd.DataFrame(rows, columns=["segment_key", "day_of_week", "hour_local", "event_count"]), totals


def run(args) -> dict:
    locations = load_inventory(args.inventory)
    links = link_inventory(locations, load_segments(args.bay_reference), args.segment_radius_m)
    targets = set(links["segment_key"].dropna())
    events, totals = scan_archive(args.archive, targets, batch_rows=args.batch_rows, max_rows=args.max_rows,
                                  timestamp_format=args.timestamp_format)
    per_segment = events.groupby("segment_key")["event_count"].sum()
    links["historical_events_in_input"] = links["segment_key"].map(per_segment).fillna(0).astype(int)
    write_csv(links, args.output_dir / "parking_segment_links.csv")
    write_csv(events, args.output_dir / "historical_events_by_hour.csv")
    return {"locations": len(links), "linked_locations": int(links["segment_key"].notna().sum()),
            "locations_with_events": int(links["historical_events_in_input"].gt(0).sum()),
            "input_row_limit": args.max_rows, **{key: totals[key] for key in (
                "archive_rows_read", "rows_on_linked_segments", "rows_rejected", "valid_events")}}
