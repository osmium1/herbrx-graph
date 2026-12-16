# Manual Download & Human Judgment Steps

This file documents any external datasets or verification steps that cannot be automated cleanly and must be performed manually.

## 1. FooDB (`Food.csv`)

- **Source**: FooDB Downloads
- **Exact URL**: `https://foodb.ca/downloads` (download the CSV archive, e.g., `foodb_2020_04_07_csv.tar.gz`)
- **Expected filename**: `Food.csv` (extracted from the CSV archive)
- **Target path**: `data/raw/foodb/Food.csv`
- **Notes**: Once placed at `data/raw/foodb/Food.csv`, `herbrx build-entities` will automatically enrich matching in-scope foods and botanicals with `foodb_id` / `foodb_public_id`.
