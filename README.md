# Melbourne Accessible Parking | Open Data Pipelines

Three independently written Python pipelines explore how public parking data can support decisions about accessible parking in Melbourne CBD. They start from the Accessible Parking Layer and keep spatial matching, observation freshness and historical activity separate. The study uses City of Melbourne data. It has no dependency on a university repository, assessment notebook or private data export.

## What the pipelines do

1. **Availability.** Intersect accessible parking points with the CLUE CBD boundary. Search for sensors within a configurable radius in a projected coordinate system. Accept a link only when one location and one sensor uniquely match each other within that radius. Preserve rejected and ambiguous locations. Support an availability claim only when the accepted sensor has a recognised state and its published `lastupdated` value is fresh at an explicit reference time. [Implementation](parking/availability.py)
2. **Accessibility context.** Link the most recent building census records to up to three nearby accessible parking locations. Join accessible locations to nearby footpath geometry and report the source grade when the nearest geometry is unambiguous. Distances are straight-line distances. They do not measure pedestrian routes or establish accessibility compliance. [Implementation](parking/accessibility.py)
3. **Historical analysis.** Map the accessible inventory to nearby public parking reference points. Reconcile their descriptive street segments with the historical archive by normalising the main street and its two cross streets. Remove ambiguous reference segments and reject unusable timestamps or negative reported durations. Scan the archive in chunks and aggregate events by local arrival hour and weekday. Event counts describe the historical records, not occupancy forecasts or individual bay availability. [Implementation](parking/history.py)

## Setup

Use Python 3.11 or later. The public-data run below was verified with Python 3.12.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest -v
```

### Download the public inputs

The following commands download City of Melbourne exports to `data/raw/`. The repository ignores both local inputs and generated outputs. For snapshot comparisons, keep the files and retrieval times together.

```sh
mkdir -p data/raw
base='https://data.melbourne.vic.gov.au/api/explore/v2.1/catalog/datasets'
curl -fL 'https://services1.arcgis.com/KGdHCCUjGBpOPPac/ArcGIS/rest/services/accessible_parking/FeatureServer/0/query?where=1%3D1&outFields=OBJECTID&outSR=4326&f=geojson' -o data/raw/accessible.geojson
curl -fL "$base/small-areas-for-census-of-land-use-and-employment-clue/exports/geojson?lang=en" -o data/raw/clue.geojson
curl -fL "$base/on-street-parking-bay-sensors/exports/csv?lang=en&use_labels=false&delimiter=%2C&timezone=UTC" -o data/raw/sensors.csv
curl -fL "$base/buildings-with-name-age-size-accessibility-and-bicycle-facilities/exports/csv?lang=en&use_labels=true&delimiter=%2C" -o data/raw/buildings.csv
curl -fL "$base/footpath-steepness/exports/csv?lang=en&use_labels=true&delimiter=%2C" -o data/raw/footpaths.csv
curl -fL "$base/on-street-parking-bays/exports/csv?lang=en&use_labels=false&delimiter=%2C&timezone=UTC" -o data/raw/parking-bays.csv
```

For the third pipeline, download the [2019 historical archive](https://data.melbourne.vic.gov.au/explore/dataset/on-street-car-parking-sensor-data-2019/), extract its CSV and save it as `data/raw/history-2019.csv`. The portal lists the compressed archive at roughly 717 MB. Allow additional disk space for extraction. The default timestamp format uses month/day/year and a 12-hour clock, as observed in the official CSV. Use `--timestamp-format` if you provide an independently reformatted extract.

### Run the three stages

Set `--as-of` to the sensor export retrieval time with its time zone. The timestamp below is an example for the verification run. Invoking a command again with the same output path replaces its CSV. `--max-rows` bounds processing, but the historical CSV must already be available locally.

```sh
python -m parking availability \
  --accessible data/raw/accessible.geojson --boundaries data/raw/clue.geojson \
  --sensors data/raw/sensors.csv --as-of 2026-12-06T09:00:00Z \
  --output out/availability.csv

python -m parking accessibility \
  --inventory out/availability.csv --buildings data/raw/buildings.csv \
  --footpaths data/raw/footpaths.csv --output-dir out

python -m parking history \
  --inventory out/availability.csv --bay-reference data/raw/parking-bays.csv \
  --archive data/raw/history-2019.csv --max-rows 250000 --output-dir out
```

The CLI prints a JSON quality summary after each run. Remove `--max-rows` to scan the full historical CSV. Use `python -m parking <stage> --help` to see the configurable search radii and freshness window. The defaults are assumptions for this analysis and are not official parking guidance.

## Verified with real public data

The stages were run against City of Melbourne exports on 6 December 2026, with a fixed sensor reference time of 09:00 UTC.

- **Availability:** 141 CBD locations. 106 unique sensor matches, 30 with no candidate and 5 ambiguous. The reference time and freshness rule yielded 55 `Available` and 86 `Unknown` observations. These are counts for this input, time and matching rule.
- **Accessibility context:** 1,542 buildings with valid coordinates in the latest CBD census year, of which 1,536 had a parking candidate within 200 m. The pipeline screened out 1,036 missing or invalid footpath geometries before the spatial join, and returned one footpath-context row per parking location.
- **History:** The first 250,000 actual rows of the official archive were used as a smoke test, not as a representative sample. Of 96,327 records on linked segments in that prefix, 96,305 passed the event checks. The full 2019 archive was not processed for this verification.

## Data attribution

City of Melbourne publishes the [Accessible Parking Layer](https://services1.arcgis.com/KGdHCCUjGBpOPPac/ArcGIS/rest/services/accessible_parking/FeatureServer/0), [CLUE Small Areas](https://data.melbourne.vic.gov.au/explore/dataset/small-areas-for-census-of-land-use-and-employment-clue/), [Parking Bay Sensors](https://data.melbourne.vic.gov.au/explore/dataset/on-street-parking-bay-sensors/), [Building Information](https://data.melbourne.vic.gov.au/explore/dataset/buildings-with-name-age-size-accessibility-and-bicycle-facilities/), [Footpath Steepness](https://data.melbourne.vic.gov.au/explore/dataset/footpath-steepness/), [On-street Parking Bays](https://data.melbourne.vic.gov.au/explore/dataset/on-street-parking-bays/) and [2019 Historical Parking Sensor Data](https://data.melbourne.vic.gov.au/explore/dataset/on-street-car-parking-sensor-data-2019/). Consult each source’s licence and data-quality notes before redistribution or operational use. This repository distributes implementation code and documentation only.
