from collections.abc import Iterable

CANONICAL_ALLERGENS = frozenset(
    {"dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"}
)

_ALLERGEN_ALIASES = {
    "lactose": ("dairy",),
    "milk": ("dairy",),
    "peanuts": ("peanut",),
    "nuts": ("peanut", "tree_nut"),
    "tree nuts": ("tree_nut",),
    "tree nut": ("tree_nut",),
    "wheat": ("gluten",),
    "prawn": ("shellfish",),
    "prawns": ("shellfish",),
    "shrimp": ("shellfish",),
    "shrimps": ("shellfish",),
}


def normalize_allergens(values: Iterable[str]) -> list[str]:
    normalized: list[str] = []
    unknown: list[str] = []

    for value in values:
        allergen = value.strip().casefold().replace("-", "_")
        aliases = _ALLERGEN_ALIASES.get(allergen)
        if aliases is not None:
            candidates = aliases
        elif allergen in CANONICAL_ALLERGENS:
            candidates = (allergen,)
        else:
            unknown.append(value)
            continue

        for candidate in candidates:
            if candidate not in normalized:
                normalized.append(candidate)

    if unknown:
        raise ValueError(f"Unknown allergen(s): {', '.join(unknown)}")
    return normalized
