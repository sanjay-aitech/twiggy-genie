import math
from datetime import datetime
from typing import Iterable

from app.allergens import normalize_allergens
from app.guardrails import (
    GuardrailViolation,
    check_allergens,
    check_diet,
    check_restaurant_open,
)

EARTH_RADIUS_KM = 6371.0
TRAVEL_SPEED_KMH = 25.0


def straight_line_distance_km(
    from_lat: float,
    from_lng: float,
    to_lat: float,
    to_lng: float,
) -> float:
    lat_one = math.radians(from_lat)
    lat_two = math.radians(to_lat)
    latitude_delta = math.radians(to_lat - from_lat)
    longitude_delta = math.radians(to_lng - from_lng)
    haversine = (
        math.sin(latitude_delta / 2) ** 2
        + math.cos(lat_one) * math.cos(lat_two) * math.sin(longitude_delta / 2) ** 2
    )
    return EARTH_RADIUS_KM * 2 * math.atan2(math.sqrt(haversine), math.sqrt(1 - haversine))


def travel_minutes(distance_km: float) -> int:
    return math.ceil(distance_km / TRAVEL_SPEED_KMH * 60)


def eta_minutes(prep_minutes: int, distance_km: float) -> int:
    if prep_minutes < 0:
        raise GuardrailViolation("INVALID_PREP_TIME", "Dish prep time cannot be negative.")
    return prep_minutes + travel_minutes(distance_km)


def effective_diet(profile_diet: str | None, request_diet: str | None) -> str:
    if profile_diet is None:
        return request_diet or "nonveg"
    if request_diet is None:
        return profile_diet

    restriction_rank = {"jain": 0, "veg": 1, "eggetarian": 2, "nonveg": 3}
    try:
        stricter_rank = min(
            restriction_rank[profile_diet],
            restriction_rank[request_diet],
        )
        return next(
            diet for diet, rank in restriction_rank.items() if rank == stricter_rank
        )
    except KeyError as error:
        raise GuardrailViolation("INVALID_DIET", "Unsupported diet restriction.") from error


def effective_allergens(
    profile_allergens: Iterable[str],
    request_allergens: Iterable[str],
) -> list[str]:
    try:
        return sorted(set(normalize_allergens(profile_allergens)) | set(normalize_allergens(request_allergens)))
    except ValueError as error:
        raise GuardrailViolation("INVALID_ALLERGEN", str(error)) from error


def dish_is_allowed(
    dish_id: str,
    diet: str,
    veg_type: str,
    jain_friendly: bool,
    allergens: Iterable[str],
    restricted_allergens: Iterable[str],
) -> tuple[bool, str | None]:
    try:
        check_diet(dish_id, diet, veg_type, jain_friendly)
        check_allergens(dish_id, allergens, restricted_allergens, veg_type)
    except GuardrailViolation as error:
        return False, error.code
    return True, None


def restaurant_is_open(
    is_open: bool,
    open_hours: str,
    now: datetime,
) -> bool:
    try:
        check_restaurant_open(is_open, open_hours, now)
    except GuardrailViolation:
        return False
    return True
