from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import geopandas as gpd
import pandas as pd
from shapely.geometry import Point, box

from parking.accessibility import associate_footpaths
from parking.availability import assign_observations
from parking.history import ARCHIVE_FORMAT, description_key, scan_archive
from parking.inputs import METRIC_CRS


AS_OF = pd.Timestamp("2026-12-06T09:00:00Z")


def locations(xs):
    return gpd.GeoDataFrame(
        {"location_id": [str(i) for i in range(len(xs))], "latitude": -37.8, "longitude": 144.9},
        geometry=[Point(x, 0) for x in xs], crs=METRIC_CRS,
    )


class SensorEvidenceTests(unittest.TestCase):
    def assess(self, locations_x, readings):
        clock = AS_OF.to_pydatetime()
        times = [(clock + timedelta(minutes=offset)).isoformat() for _, offset, _ in readings]
        sensors = gpd.GeoDataFrame(
            {"sensor_id": [str(i) for i in range(len(readings))],
             "observed_at": pd.to_datetime(times, utc=True),
             "raw_status": [state for _, _, state in readings]},
            geometry=[Point(x, 0) for x, _, _ in readings], crs=METRIC_CRS,
        )
        return assign_observations(locations(locations_x), sensors, radius_m=4, as_of=AS_OF, freshness_minutes=10)

    def test_keeps_stale_and_unmatched_locations(self):
        result = self.assess([0, 20, 40], [(1, -2, "unoccupied"), (21, -20, "occupied")])
        self.assertEqual(result["availability"].tolist(), ["Available", "Unknown", "Unknown"])
        self.assertEqual(result["availability_reason"].tolist(), ["fresh_observation", "stale_observation", "no_candidate"])

    def test_shared_sensor_remains_ambiguous_for_both_locations(self):
        result = self.assess([0, 5], [(2, -1, "unoccupied")])
        self.assertEqual(result["match_status"].tolist(), ["ambiguous", "ambiguous"])
        self.assertTrue(result["sensor_id"].isna().all())

    def test_multiple_candidates_are_not_forced_to_match(self):
        result = self.assess([0], [(-1, -1, "unoccupied"), (2, -1, "occupied")])
        self.assertEqual(result.loc[0, "candidate_count"], 2)
        self.assertEqual(result.loc[0, "availability_reason"], "ambiguous")

    def test_future_reading_is_not_fresh(self):
        result = self.assess([0], [(1, 1, "unoccupied")])
        self.assertEqual(result.loc[0, "availability_reason"], "future_observation")


class FootpathTests(unittest.TestCase):
    def test_tied_geometries_do_not_expose_an_arbitrary_grade(self):
        footpaths = gpd.GeoDataFrame(
            {"footpath_row": [1, 2], "reported_grade_pct": [3, 7]},
            geometry=[box(-2, -1, -1, 1), box(1, -1, 2, 1)], crs=METRIC_CRS,
        )
        result = associate_footpaths(locations([0, 40]), footpaths, radius_m=5)
        self.assertEqual(result["grade_status"].tolist(), ["ambiguous_footpaths", "no_nearby_footpath"])
        self.assertTrue(result["reported_grade_pct"].isna().all())


class HistoricalEventTests(unittest.TestCase):
    def test_reversed_cross_streets_match_and_bad_intervals_are_excluded(self):
        target = description_key("Example Street between Apple Lane and Birch Road")
        events = pd.DataFrame([
            ["EXAMPLE STREET", "Birch Road", "Apple Lane", "04/16/2019 02:14:47 PM", "04/16/2019 02:15:23 PM", "1"],
            ["Example Street", "Apple Lane", "Birch Road", "04/16/2019 02:16:00 PM", "04/16/2019 02:15:23 PM", "1"],
            ["Other Street", "Apple Lane", "Birch Road", "04/16/2019 02:14:47 PM", "04/16/2019 02:15:23 PM", "1"],
        ], columns=["StreetName", "BetweenStreet1", "BetweenStreet2", "ArrivalTime", "DepartureTime", "DurationMinutes"])
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "fixture.csv"
            events.to_csv(path, index=False)
            counts, totals = scan_archive(path, {target}, batch_rows=1, max_rows=None,
                                           timestamp_format=ARCHIVE_FORMAT)
        self.assertEqual(totals, {"archive_rows_read": 3, "rows_on_linked_segments": 2,
                                 "rows_rejected": 1, "valid_events": 1})
        self.assertEqual(counts["hour_local"].tolist(), [14])
        self.assertEqual(counts["event_count"].tolist(), [1])


if __name__ == "__main__":
    unittest.main()
