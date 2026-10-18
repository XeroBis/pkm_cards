#!/usr/bin/env python3
"""Generates a print-ready `documentation/docx/set_dividers/{CODE}_set_divider.docx`
binder divider for a set, matching the layout of the existing dividers
(logo, symbol, 3 fanned highlight cards, CARTES/SORTIE/CODE DU SET table).

There's no python-docx template for this layout (anchored/floating images
aren't supported by python-docx), so this clones an existing divider's
internal word/document.xml and patches the parts that vary per set: the
logo/symbol/highlight images, the logo's size (and the highlight cards'
vertical position, which is derived from the logo's height), and the three
table values.

Run via `uv run python scripts/generate_set_divider.py CODE` from backend/.

Examples:
    uv run python scripts/generate_set_divider.py ASC
    uv run python scripts/generate_set_divider.py PBL --highlights \\
        Mega_Chandelure_ex_PBL_038.jpg Wailord_ex_PBL_016.jpg Rampardos_ex_PBL_045.jpg
    uv run python scripts/generate_set_divider.py MEE --release-date 2025-09-26
"""

import argparse
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image  # noqa: E402

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent
SET_DIVIDERS_DIR = REPO_ROOT / "documentation/docx/set_dividers"
TEMPLATE = SET_DIVIDERS_DIR / "MEG_set_divider.docx"
MASTER_DOC = REPO_ROOT / "documentation/docx/pokemon_set_dividers.docx"

# Bounding box the logo is scaled into (preserving aspect ratio), in EMU.
# 914400 EMU = 1 inch. Chosen to comfortably fit both very wide logos (e.g.
# a 1920x833 PNG) and near-square ones without the page overflowing.
LOGO_MAX_CX = 6400800  # 7in
LOGO_MAX_CY = 2286000  # 2.5in

# Fixed layout constants shared by every existing divider (verified by
# diffing CRI/DRI/MEG/WHT's word/document.xml against each other):
#   - the 3 highlight cards' horizontal position never changes
#   - the 2 "outer" cards share one vertical position, the "front" card
#     sits 274320 EMU higher
#   - the vertical position itself is exactly (logo height in EMU) + 2103016
CARD_POS_H = (2217420, 3863340, 3040380)
CARD_V_OFFSET_FROM_LOGO = 2103016
CARD_FRONT_V_LIFT = 274320

FR_MONTHS = {
    1: "janvier",
    2: "février",
    3: "mars",
    4: "avril",
    5: "mai",
    6: "juin",
    7: "juillet",
    8: "août",
    9: "septembre",
    10: "octobre",
    11: "novembre",
    12: "décembre",
}

HIGHLIGHT_PATTERN = re.compile(r"_(ex|gx|v|vmax|vstar)_", re.IGNORECASE)


def fr_date(iso: str) -> str:
    year, month, day = iso.split("-")
    return f"{int(day)} {FR_MONTHS[int(month)]} {year}"


def find_set_dir(base: Path, code: str) -> Path:
    matches = sorted(base.glob(f"*_{code}_{code}"))
    if not matches:
        raise SystemExit(f"No folder found under {base} matching *_{code}_{code}")
    return matches[0]


def _master_doc_text() -> str:
    with zipfile.ZipFile(MASTER_DOC) as z:
        xml = z.read("word/document.xml").decode("utf-8")
    return " ".join(re.findall(r"<w:t[^>]*>(.*?)</w:t>", xml))


def lookup_release_date(code: str) -> str:
    match = re.search(rf"\({code}\).*?(\d{{4}}-\d{{2}}-\d{{2}})", _master_doc_text())
    if not match:
        raise SystemExit(
            f"Couldn't find a release date for ({code}) in {MASTER_DOC.name} "
            "- pass --release-date YYYY-MM-DD explicitly."
        )
    return match.group(1)


def lookup_official_card_count(code: str) -> int | None:
    """The set's official printed card count (e.g. 217 for Ascended Heroes),
    as opposed to the number of files under data/images/ which also includes
    secret/alt-art rares numbered above this count. Energy-only sets (MEE,
    SVE) aren't listed with a count in the master doc, hence Optional."""
    match = re.search(rf"\({code}\).*?(\d+) cards", _master_doc_text())
    return int(match.group(1)) if match else None


CARD_NUMBER_PATTERN = re.compile(r"_(\d+)\.jpg$", re.IGNORECASE)


def auto_pick_highlights(
    thumbs_dir: Path, official_count: int | None, count: int = 3
) -> list[str]:
    jpgs = sorted(f.name for f in thumbs_dir.iterdir() if f.suffix.lower() == ".jpg")
    candidates = [name for name in jpgs if HIGHLIGHT_PATTERN.search(name)]
    if not candidates:
        # Energy-only sets (e.g. MEE, SVE) have no ex/V/GX cards to fall back on.
        candidates = jpgs

    def card_number(name: str) -> int:
        match = CARD_NUMBER_PATTERN.search(name)
        return int(match.group(1)) if match else 0

    def dedupe_by_pokemon(names: list[str]) -> list[str]:
        # Keeps only each Pokemon's lowest-numbered print, so e.g. 3 alt-art
        # reprints of the same ex don't crowd out the other 2 highlight slots.
        seen = set()
        picked = []
        for name in sorted(names, key=card_number):
            key = HIGHLIGHT_PATTERN.split(name, maxsplit=1)[0]
            if key not in seen:
                seen.add(key)
                picked.append(name)
        return picked

    # Ultra rares (secret rares, alt arts, gold cards) are numbered above the
    # set's official card count - exclude them so the divider features
    # cards from the regular pull pool, not the rarest possible pulls.
    in_range = candidates
    if official_count is not None:
        in_range = [n for n in candidates if card_number(n) <= official_count]

    picked = dedupe_by_pokemon(in_range)
    if len(picked) < count:
        # Fall back to the full candidate pool (still deduped) rather than
        # failing outright, e.g. for small sets with few non-secret ex cards.
        picked = dedupe_by_pokemon(candidates)
    if len(picked) < count:
        raise SystemExit(
            f"Only found {len(picked)} candidate image(s) in {thumbs_dir} "
            "- pass --highlights explicitly."
        )
    return picked[:count]


def replace_label_value(xml: str, label: str, new_value: str) -> str:
    """Replaces the text of the <w:t> run immediately following the one
    containing `label`, e.g. the "188" run that follows the "CARTES" label."""
    pattern = re.compile(
        r"(<w:t[^>]*>" + re.escape(label) + r"</w:t>.*?<w:t[^>]*>)([^<]*)(</w:t>)",
        re.DOTALL,
    )
    new_xml, count = pattern.subn(
        lambda m: m.group(1) + new_value + m.group(3), xml, count=1
    )
    if count != 1:
        raise RuntimeError(f"Couldn't locate label {label!r} in template document.xml")
    return new_xml


def replace_card_vertical_offsets(xml: str, posV_34: int, posV_5: int) -> str:
    """Patches the 3 fanned highlight cards' <wp:positionV> offsets in anchor
    order (card 3, card 4, card 5), leaving their fixed horizontal offsets and
    every other <wp:posOffset> (e.g. inside positionH) untouched."""
    values = iter([posV_34, posV_34, posV_5])
    pattern = re.compile(
        r'(<wp:positionV relativeFrom="page"><wp:posOffset>)\d+(</wp:posOffset></wp:positionV>)'
    )

    def _sub(m: re.Match) -> str:
        return f"{m.group(1)}{next(values)}{m.group(2)}"

    new_xml, count = pattern.subn(_sub, xml)
    if count != 3:
        raise RuntimeError(
            f"Expected 3 positionV offsets in template document.xml, found {count}"
        )
    return new_xml


def build_divider(
    code: str,
    logo_path: Path,
    symbol_path: Path,
    thumbs_dir: Path,
    highlights: list[str],
    cartes: int,
    release_iso: str,
    out_path: Path,
) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        with zipfile.ZipFile(TEMPLATE) as z:
            z.extractall(work)

        shutil.copy(logo_path, work / "word/media/image1.png")
        shutil.copy(symbol_path, work / "word/media/image2.png")
        for i, name in enumerate(highlights, start=3):
            shutil.copy(thumbs_dir / name, work / f"word/media/image{i}.jpg")

        logo_w, logo_h = Image.open(logo_path).size
        scale = min(LOGO_MAX_CX / logo_w, LOGO_MAX_CY / logo_h)
        logo_cx, logo_cy = round(logo_w * scale), round(logo_h * scale)

        posV_34 = logo_cy + CARD_V_OFFSET_FROM_LOGO
        posV_5 = posV_34 - CARD_FRONT_V_LIFT

        doc_xml_path = work / "word/document.xml"
        xml = doc_xml_path.read_text(encoding="utf-8")

        # The logo's <wp:extent> and <a:ext> are the first occurrence of each
        # tag in the document (Picture 1 is always the first paragraph).
        xml = re.sub(
            r'<wp:extent cx="\d+" cy="\d+"/>',
            f'<wp:extent cx="{logo_cx}" cy="{logo_cy}"/>',
            xml,
            count=1,
        )
        xml = re.sub(
            r'<a:ext cx="\d+" cy="\d+"/>',
            f'<a:ext cx="{logo_cx}" cy="{logo_cy}"/>',
            xml,
            count=1,
        )
        xml = replace_card_vertical_offsets(xml, posV_34, posV_5)
        xml = replace_label_value(xml, "CARTES", str(cartes))
        xml = replace_label_value(xml, "SORTIE", fr_date(release_iso))
        xml = replace_label_value(xml, "CODE DU SET", code)

        doc_xml_path.write_text(xml, encoding="utf-8")

        out_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in sorted(work.rglob("*")):
                if f.is_file():
                    zf.write(f, f.relative_to(work))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("code", help="Set code, e.g. ASC, PBL, MEW")
    parser.add_argument(
        "--highlights",
        nargs=3,
        metavar=("CARD1.jpg", "CARD2.jpg", "CARD3.jpg"),
        help="3 thumbnail filenames (from data/thumbnails/<set>/) to feature. "
        "Defaults to the 3 lowest-numbered distinct ex/V/GX cards at or "
        "under the set's official card count (i.e. no secret/alt-art rares).",
    )
    parser.add_argument(
        "--release-date",
        metavar="YYYY-MM-DD",
        help="Overrides the release date looked up from "
        f"{MASTER_DOC.relative_to(REPO_ROOT)}.",
    )
    parser.add_argument(
        "--force", action="store_true", help="Overwrite an existing divider."
    )
    args = parser.parse_args()

    code = args.code.upper()
    images_dir = find_set_dir(BACKEND_DIR / "data/images", code)
    thumbs_dir = find_set_dir(BACKEND_DIR / "data/thumbnails", code)
    logo_path = BACKEND_DIR / f"data/set_logos/{code}.png"
    symbol_path = BACKEND_DIR / f"data/set_symbols/{code}.png"
    if not logo_path.exists():
        raise SystemExit(f"Missing logo: {logo_path}")
    if not symbol_path.exists():
        raise SystemExit(f"Missing symbol: {symbol_path}")

    out_path = SET_DIVIDERS_DIR / f"{code}_set_divider.docx"
    if out_path.exists() and not args.force:
        raise SystemExit(f"{out_path} already exists - pass --force to overwrite.")

    cartes = len([f for f in images_dir.iterdir() if f.is_file()])
    release_iso = args.release_date or lookup_release_date(code)
    highlights = args.highlights or auto_pick_highlights(
        thumbs_dir, lookup_official_card_count(code)
    )
    for name in highlights:
        if not (thumbs_dir / name).exists():
            raise SystemExit(f"{name} not found in {thumbs_dir}")

    build_divider(
        code,
        logo_path,
        symbol_path,
        thumbs_dir,
        highlights,
        cartes,
        release_iso,
        out_path,
    )
    print(
        f"{code}: cartes={cartes} sortie={fr_date(release_iso)} "
        f"highlights={highlights} -> {out_path.relative_to(REPO_ROOT)}"
    )


if __name__ == "__main__":
    main()
