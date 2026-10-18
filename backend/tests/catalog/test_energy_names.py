import pytest

from domains.catalog.refresh.energy_names import canonical_energy_name, is_basic_energy


@pytest.mark.parametrize(
    ("name", "canonical"),
    [
        ("Fighting Energy", "Fighting Energy"),
        ("Basic F Energy", "Fighting Energy"),
        ("Basic Fighting Energy", "Fighting Energy"),
        ("Psychic Energy (2024)", "Psychic Energy"),
        ("Water Energy (2022) /104", "Water Energy"),
    ],
)
def test_basic_energy_full_and_letter_forms_are_canonicalized(name, canonical):
    assert canonical_energy_name(name) == canonical
    assert is_basic_energy(name)
