"""Canonical naming for basic Energy cards.

Some prints (e.g. Scarlet & Violet Energy, 151, Pokémon TCG Classic) title a
basic Energy card "Basic <letter> Energy" on pkmncards.com instead of the
usual "<Element> Energy" used by every other print. Rewriting that to the
generic name keeps one canonical name per energy type across all prints,
instead of a print-specific string that only reuse-detection code (deck
validation, Cardmarket export) had to special-case.
"""

import re

BASIC_ENERGY_LETTER_TO_NAME = {
    "G": "Grass Energy",
    "R": "Fire Energy",
    "W": "Water Energy",
    "L": "Lightning Energy",
    "P": "Psychic Energy",
    "F": "Fighting Energy",
    "D": "Darkness Energy",
    "M": "Metal Energy",
    "Y": "Fairy Energy",
}

BASIC_ENERGY_NAMES = set(BASIC_ENERGY_LETTER_TO_NAME.values())
BASIC_ENERGY_WORD_TO_NAME = {
    name.removesuffix(" Energy"): name for name in BASIC_ENERGY_NAMES
}
# The dedicated Energies grid includes the source collection number after
# several dated basic prints (for example, ``Water Energy (2022) /104``).
# Keep that print-identifying suffix in storage, but still recognize it as a
# Basic Energy for deck-limit validation.
_DATED_BASIC_ENERGY_RE = re.compile(r"^(?P<name>.+ Energy) \(20\d{2}\)(?: /\d+)?$")


def canonical_energy_name(name: str) -> str:
    """Rewrite ``Basic <letter> Energy`` and ``Basic <element> Energy`` to
    ``<Element> Energy``. Dated basic-energy prints (for example, ``Psychic
    Energy (2024)`` or ``Water Energy (2022) /104``) are also reduced to
    that generic form; other names are returned unchanged."""
    dated_match = _DATED_BASIC_ENERGY_RE.fullmatch(name)
    if dated_match and dated_match.group("name") in BASIC_ENERGY_NAMES:
        return dated_match.group("name")
    parts = name.split()
    if len(parts) == 3 and parts[0] == "Basic" and parts[2] == "Energy":
        return BASIC_ENERGY_LETTER_TO_NAME.get(
            parts[1], BASIC_ENERGY_WORD_TO_NAME.get(parts[1], name)
        )
    return name


def is_basic_energy(name: str) -> bool:
    return canonical_energy_name(name) in BASIC_ENERGY_NAMES
