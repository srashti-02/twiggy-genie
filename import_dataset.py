"""Import the official India AI Open Twiggy Genie v1 dataset.

Usage:
    python import_dataset.py path/to/1797832421911-twiggy_genie_v1.zip
    python import_dataset.py path/to/extracted/twiggy_genie_v1

The importer preserves source IDs and the full intent profile/text/expect fields.
"""
from __future__ import annotations

import csv
import json
import shutil
import sys
import zipfile
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
SOURCE = DATA / "source_official"


def read_dataset(source: Path) -> dict[str, list[dict[str, Any]]]:
    found: dict[str, list[dict[str, Any]]] = {}
    if source.is_file() and source.suffix.lower() == ".zip":
        with zipfile.ZipFile(source) as archive:
            for name in archive.namelist():
                base = Path(name).name.lower()
                key = next((k for k in ("restaurants", "dishes", "intents") if base == f"{k}.json"), None)
                if key and key not in found:
                    try:
                        rows = json.loads(archive.read(name).decode("utf-8-sig"))
                    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                        raise ValueError(f"Invalid JSON in {name}: {exc}") from exc
                    if not isinstance(rows, list):
                        raise ValueError(f"Expected a JSON array in {name}")
                    found[key] = rows
    elif source.is_dir():
        for key in ("restaurants", "dishes", "intents"):
            path = source / f"{key}.json"
            if path.exists():
                rows = json.loads(path.read_text(encoding="utf-8-sig"))
                if not isinstance(rows, list):
                    raise ValueError(f"Expected a JSON array in {path}")
                found[key] = rows
    else:
        raise FileNotFoundError(f"Dataset ZIP/folder not found: {source}")

    if not all(k in found for k in ("restaurants", "dishes", "intents")):
        raise ValueError(f"Dataset must contain restaurants.json, dishes.json and intents.json; found {list(found)}")
    return found


def write_json(path: Path, rows: Any) -> None:
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python import_dataset.py <official-dataset.zip | extracted-folder>")
    source = Path(sys.argv[1]).expanduser().resolve()
    raw = read_dataset(source)
    restaurants_src = raw["restaurants"]
    dishes_src = raw["dishes"]
    intents_src = raw["intents"]

    if len(restaurants_src) != 120 or len(dishes_src) != 3000 or len(intents_src) != 40:
        print("WARNING: Dataset counts differ from the expected 120 restaurants / 3,000 dishes / 40 intents.")

    restaurants: list[dict[str, Any]] = []
    restaurant_by_id: dict[str, dict[str, Any]] = {}
    for row in restaurants_src:
        rid = str(row["id"])
        restaurant = {
            "id": rid,
            "name": str(row.get("name", "")),
            "city": str(row.get("city", "")),
            "cuisine": str(row.get("cuisine", "")),
            "description": str(row.get("description", "")),
            "latitude": float(row.get("lat", 0) or 0),
            "longitude": float(row.get("lng", 0) or 0),
            "rating": float(row.get("rating", 0) or 0),
            "open_hours": str(row.get("open_hours", "")),
            "is_open": bool(row.get("is_open", False)),
            "price_band": int(row.get("price_band", 1) or 1),
            # Legacy cache field; actual ETA is recomputed from restaurant/user coordinates.
            "distance_km": 3.0,
            # The source contains coordinates, not a street address. Do not invent one.
            "address": "",
            "delivery_fee": 20.0,
        }
        restaurants.append(restaurant)
        restaurant_by_id[rid] = restaurant

    dishes: list[dict[str, Any]] = []
    for row in dishes_src:
        restaurant_id = str(row["restaurant_id"])
        parent = restaurant_by_id.get(restaurant_id)
        if parent is None:
            raise ValueError(f"Dish {row.get('id')} references missing restaurant {restaurant_id}")
        veg_type = str(row.get("veg_type", "veg")).strip().lower()
        jain_friendly = bool(row.get("jain_friendly", False))
        if veg_type == "nonveg":
            diet = "nonveg"
        elif veg_type == "egg":
            diet = "eggetarian"
        else:
            diet = "jain" if jain_friendly else "veg"

        allergens = row.get("allergens", []) or []
        if not isinstance(allergens, list):
            raise ValueError(f"Dish {row.get('id')} allergens must be a list")
        dishes.append({
            "id": str(row["id"]),
            "restaurant_id": restaurant_id,
            "name": str(row.get("name", "")),
            "description": "",
            "price": float(row.get("price", 0) or 0),
            "diet": diet,
            "veg_type": veg_type,
            "cuisine": parent["cuisine"],
            "spice_level": max(0, min(5, int(row.get("spice_level", 0) or 0))),
            "allergens": sorted({str(a).strip().lower().replace(" ", "_") for a in allergens if str(a).strip()}),
            "jain_friendly": jain_friendly,
            "prep_time_minutes": max(1, int(row.get("prep_minutes", 20) or 20)),
            "rating": float(row.get("rating", 0) or 0),
            "ingredients": [],
            "available": True,
        })

    # Retain the challenge's original intent contract; add UI/evaluator-friendly aliases.
    intents = []
    for row in intents_src:
        intents.append({
            "id": row.get("id"),
            "profile": row.get("profile", {}),
            "text": str(row.get("text", "")),
            "expect": row.get("expect", {}),
            "message": str(row.get("text", "")),
            "expected": row.get("expect", {}),
        })

    DATA.mkdir(parents=True, exist_ok=True)
    write_json(DATA / "restaurants.json", restaurants)
    write_json(DATA / "dishes.json", dishes)
    write_json(DATA / "intents.json", intents)

    # Include untouched challenge source files in the submission for provenance.
    if source.is_file() and source.suffix.lower() == ".zip":
        if SOURCE.exists():
            shutil.rmtree(SOURCE)
        SOURCE.mkdir(parents=True)
        with zipfile.ZipFile(source) as archive:
            for name in archive.namelist():
                if Path(name).name.lower() in {"readme.md", "restaurants.json", "restaurants.csv", "dishes.json", "dishes.csv", "intents.json"}:
                    target = SOURCE / Path(name).name
                    target.write_bytes(archive.read(name))
    else:
        if SOURCE.exists():
            shutil.rmtree(SOURCE)
        shutil.copytree(source, SOURCE)

    # Convenience CSV mirrors use normalized values while source CSVs remain in source_official/.
    for name, rows in (("restaurants.csv", restaurants), ("dishes.csv", dishes), ("intents.csv", intents)):
        with (DATA / name).open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            for row in rows:
                writer.writerow({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v for k, v in row.items()})

    print(f"Imported official dataset: {len(restaurants)} restaurants, {len(dishes)} dishes, {len(intents)} intents.")
    print("Original IDs preserved. Official source files copied to data/source_official/.")
    print("Delete twiggy.db and restart the server to seed the database from this dataset.")


if __name__ == "__main__":
    main()
