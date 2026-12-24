"""Kinds of food to choose from, each with a picture. Used for the style cards, and for places that have no photo."""

from __future__ import annotations

from typing import NamedTuple


class Style(NamedTuple):
    label: str
    art: str  # a file in static/art
    cuisines: tuple[str, ...]


STYLES = [
    Style("Burgers", "burger", ("burgers", "burger", "hamburger", "american", "sandwiches", "sandwich", "hot dog")),
    Style("Biryani", "biryani", ("biryani",)),
    Style("Fiery Chettinad and Andhra", "chilli", ("chettinad", "andhra", "kongu")),
    Style("Punjabi and tandoor", "tandoor", ("punjabi", "north indian", "mughlai", "kebab")),
    Style("Pizza and pasta", "pizza", ("pizza", "italian", "pasta")),
    Style("Korean", "korean", ("korean",)),
    Style("Japanese and sushi", "sushi", ("japanese", "sushi", "ramen")),
    Style("Thai and South-East Asian", "noodles", ("thai", "malaysian", "singaporean", "vietnamese", "burmese", "indonesian")),
    Style("Chinese and momos", "momo", ("chinese", "momos", "tibetan", "north east indian")),
    Style("Middle Eastern", "wrap", ("arabian", "arab", "middle eastern", "lebanese", "turkish", "mediterranean", "shawarma")),
    Style("Mexican", "taco", ("mexican", "tex-mex")),
    Style("Seafood and Kerala", "seafood", ("seafood", "kerala", "goan", "sri lankan")),
    Style("Street food and chaat", "chaat", ("street food", "chaat", "snacks")),
    Style("Grills and steak", "steak", ("steak", "barbecue", "steak house")),
    Style("Dosa, idli and tiffin", "tiffin", ("tiffin", "dosa", "udupi", "south indian")),
    Style("Cafes and bakes", "cafe", ("cafe", "coffee shop", "bakery", "pastry", "brunch", "coffee")),
    Style("Sweets and ice cream", "dessert", ("dessert", "ice cream", "sweets", "confectionery")),
    Style("Healthy and light", "healthy", ("healthy", "millet", "salad")),
    Style("A special dinner", "dinner", ("fine dining",)),
]
LABELS = [s.label for s in STYLES]
_ART = {c: s.art for s in STYLES for c in s.cuisines}
_ART["asian"] = "noodles"


def art_for(cuisines: list[str]) -> str:
    return next((_ART[c] for c in cuisines if c in _ART), "plate")
