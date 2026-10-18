"""Search/sort/pagination helpers shared by the Browse (`routers/catalog.py`)
and Collection (`routers/cards.py`) endpoints -- both filter/sort/paginate a
query of `card_catalog` columns (Collection joins through `cards`), and need
identical name-matching/ordering behavior so a card found via Browse search
sorts the same way once it's owned. See documentation/data-model.md's
"Performance" notes on both endpoints."""

from sqlalchemy import Integer, asc, case, cast, desc, func

from domains.catalog.refresh.name_normalize import PUNCTUATION_TO_STRIP
from domains.shared import models

SORT_OPTIONS = [
    "name_asc",
    "name_desc",
    "card_number_asc",
    "card_number_desc",
    "set_release_asc",
    "set_release_desc",
    "set_name_asc",
    "set_name_desc",
]


def numeric_card_number():
    """card_number is stored as text, so plain sorting would put "10" before
    "2" -- numeric card numbers are cast to int and sorted as numbers, with
    non-numeric ones (secret rares like "TG01", promos) sorted after."""
    return case(
        (
            models.CardCatalog.card_number.op("~")(r"^\d+$"),
            cast(models.CardCatalog.card_number, Integer),
        ),
        else_=None,
    )


def stripped_column(column):
    """`column` with the same punctuation PUNCTUATION_TO_STRIP removes in
    Python (name_normalize.to_catalog_style) stripped out in SQL, so it can
    be compared against a translation's already-stripped name_en or a
    punctuation-free typed search term."""
    for char in PUNCTUATION_TO_STRIP.pattern.strip("[]"):
        column = func.replace(column, char, "")
    return column


def stripped_name_column():
    return stripped_column(models.CardCatalog.name)


def stripped_display_name_column():
    return stripped_column(models.CardCatalog.display_name)


def order_by(sort: str, name_column=models.CardCatalog.name):
    if sort == "name_desc":
        return [desc(name_column)]
    if sort == "card_number_asc":
        card_number = numeric_card_number()
        return [
            card_number.nulls_last(),
            asc(models.CardCatalog.card_number),
            asc(name_column),
        ]
    if sort == "card_number_desc":
        card_number = numeric_card_number()
        return [
            card_number.desc().nulls_last(),
            desc(models.CardCatalog.card_number),
            asc(name_column),
        ]
    if sort == "set_release_asc":
        card_number = numeric_card_number()
        # A set with no release_date on record sorts as the oldest set, so
        # ascending (oldest-first) puts undated sets first.
        return [
            asc(models.CardCatalog.release_date).nulls_first(),
            asc(models.CardCatalog.set_name),
            card_number.nulls_last(),
            asc(models.CardCatalog.card_number),
            asc(name_column),
        ]
    if sort == "set_release_desc":
        card_number = numeric_card_number()
        return [
            desc(models.CardCatalog.release_date).nulls_last(),
            asc(models.CardCatalog.set_name),
            card_number.nulls_last(),
            asc(models.CardCatalog.card_number),
            asc(name_column),
        ]
    if sort == "set_name_asc":
        card_number = numeric_card_number()
        return [
            asc(models.CardCatalog.set_name),
            card_number.nulls_last(),
            asc(models.CardCatalog.card_number),
            asc(name_column),
        ]
    if sort == "set_name_desc":
        card_number = numeric_card_number()
        return [
            desc(models.CardCatalog.set_name),
            card_number.nulls_last(),
            asc(models.CardCatalog.card_number),
            asc(name_column),
        ]
    return [asc(name_column)]
