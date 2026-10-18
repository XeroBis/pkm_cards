"""Import bilingual TCGdex text without changing DATA-owned card identity."""

import json
import logging
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

from domains.shared.models import CardCatalog

logger = logging.getLogger(__name__)
FIELDS = (
    "name",
    "hp",
    "types",
    "stage",
    "evolveFrom",
    "attacks",
    "abilities",
    "effect",
    "weaknesses",
    "resistances",
    "retreat",
    "illustrator",
    "regulationMark",
)


def normalize(value: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", value.casefold()) if c.isalnum()
    )


def number(value: str) -> str:
    return str(int(value)) if value.isdigit() else value.upper()


def read_json(session, cache: Path, language: str, resource: str):
    path = cache / language / f"{resource}.json"
    if path.exists():
        return json.loads(path.read_text())
    response = session.get(
        f"https://api.tcgdex.net/v2/{language}/{resource}", timeout=30
    )
    if response.status_code == 404:
        return None
    response.raise_for_status()
    payload = response.json()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False))
    temporary.replace(path)
    return payload


def import_details(db, data_dir: Path, on_progress=lambda done, total: None) -> dict:
    cache = data_dir / "card-details"
    rows = db.query(CardCatalog).order_by(CardCatalog.set_code, CardCatalog.id).all()
    result = dict(matched=0, unmatched=0, skipped=0, failed=0, french_missing=0)
    with requests.Session() as session:
        by_name = None
        set_cards = {}
        work = []
        done = 0
        for row in rows:
            if (
                (row.details and (row.details.get("en") or row.details.get("fr")))
                or row.series in {"World Championships", "Energies"}
                or "promo" in row.set_name.casefold()
            ):
                result["skipped"] += 1
                done += 1
                on_progress(done, len(rows))
                continue
            if by_name is None:
                sets = read_json(session, cache, "en", "sets")
                by_name = {}
                for item in sets:
                    by_name.setdefault(normalize(item["name"]), []).append(item["id"])
            candidates = by_name.get(normalize(row.set_name), [])
            if len(candidates) != 1:
                result["unmatched"] += 1
                done += 1
                on_progress(done, len(rows))
                continue
            set_id = candidates[0]
            try:
                if set_id not in set_cards:
                    payload = read_json(session, cache, "en", f"sets/{set_id}")
                    by_number = {}
                    for item in payload["cards"]:
                        by_number.setdefault(number(item["localId"]), []).append(
                            item["id"]
                        )
                    set_cards[set_id] = by_number
                matches = set_cards[set_id].get(number(row.card_number), [])
                if len(matches) != 1:
                    result["unmatched"] += 1
                    done += 1
                    on_progress(done, len(rows))
                    continue
                work.append(
                    (
                        row.id,
                        set_id,
                        row.card_number,
                        matches[0],
                        dict(row.details or {}),
                    )
                )
            except requests.RequestException, ValueError, KeyError, TypeError:
                db.rollback()
                logger.exception(
                    "Card detail import failed for %s/%s", row.set_code, row.card_number
                )
                result["failed"] += 1
                done += 1
                on_progress(done, len(rows))

        def fetch(item):
            row_id, set_id, local_id, card_id, details = item
            french_missing = 0
            with requests.Session() as worker_session:
                for language in ("en", "fr"):
                    payload = read_json(
                        worker_session, cache, language, f"cards/{card_id}"
                    )
                    if payload is None:
                        french_missing += language == "fr"
                        continue
                    if payload.get("set", {}).get("id") != set_id or number(
                        payload.get("localId", "")
                    ) != number(local_id):
                        raise ValueError("TCGdex card identity mismatch")
                    details[language] = {
                        key: payload[key] for key in FIELDS if key in payload
                    }
            return row_id, details, french_missing

        # Bounded batches avoid queuing the whole catalog. Workers download
        # only; SQLAlchemy stays on this thread and writes one card at a time.
        with ThreadPoolExecutor(max_workers=6) as pool:
            for offset in range(0, len(work), 24):
                pending = {
                    pool.submit(fetch, item): item
                    for item in work[offset : offset + 24]
                }
                for future in as_completed(pending):
                    try:
                        row_id, details, missing = future.result()
                        result["french_missing"] += missing
                        if details.get("en"):
                            db.query(CardCatalog).filter(
                                CardCatalog.id == row_id
                            ).update({"details": details}, synchronize_session=False)
                            db.commit()
                            result["matched"] += 1
                        else:
                            result["unmatched"] += 1
                    except requests.RequestException, ValueError, KeyError, TypeError:
                        db.rollback()
                        logger.exception(
                            "Card detail import failed for %s", pending[future][3]
                        )
                        result["failed"] += 1
                    finally:
                        done += 1
                        on_progress(done, len(rows))
    return result
