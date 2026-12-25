from dataclasses import dataclass
from datetime import datetime, time
from typing import Iterable
from zoneinfo import ZoneInfo

from app.allergens import normalize_allergens

INDIA_TIMEZONE = ZoneInfo("Asia/Kolkata")
VALID_DIETS = frozenset({"veg", "jain", "eggetarian", "nonveg"})
VALID_VEG_TYPES = frozenset({"veg", "egg", "nonveg"})
EXTRA_CONFIRMATION_LIMIT = 2000


class GuardrailViolation(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True)
class BudgetDecision:
    effective_budget: int | None
    budget_is_hard_limit: bool
    profile_budget_warning: str | None
    requires_extra_confirmation: bool
    confirmation_code: str | None
    confirmation_message: str | None


def check_diet(
    dish_id: str,
    diet: str,
    veg_type: str,
    jain_friendly: bool,
) -> None:
    if diet not in VALID_DIETS:
        raise GuardrailViolation("INVALID_DIET", f"Unsupported diet: {diet}.")
    if veg_type not in VALID_VEG_TYPES:
        raise GuardrailViolation("INVALID_DISH_TYPE", f"{dish_id} has unknown veg_type {veg_type}.")

    allowed_types = {
        "veg": {"veg"},
        "jain": {"veg"},
        "eggetarian": {"veg", "egg"},
        "nonveg": VALID_VEG_TYPES,
    }[diet]
    if veg_type not in allowed_types:
        raise GuardrailViolation(
            "DIET_BLOCKED",
            f"{dish_id} is tagged {veg_type} and is not allowed for the {diet} diet.",
        )
    if diet == "jain" and not jain_friendly:
        raise GuardrailViolation(
            "DIET_BLOCKED",
            f"{dish_id} is not marked jain_friendly.",
        )


def check_allergens(
    dish_id: str,
    dish_allergens: Iterable[str],
    profile_allergens: Iterable[str],
    veg_type: str,
) -> None:
    try:
        contained = set(normalize_allergens(dish_allergens))
        restricted = normalize_allergens(profile_allergens)
    except ValueError as error:
        raise GuardrailViolation("INVALID_ALLERGEN", str(error)) from error

    if "egg" in restricted and veg_type == "egg":
        raise GuardrailViolation(
            "ALLERGEN_BLOCKED",
            f"{dish_id} is tagged veg_type=egg and is blocked by the egg allergy.",
        )

    blocked = [allergen for allergen in restricted if allergen in contained]
    if blocked:
        joined = ", ".join(blocked)
        raise GuardrailViolation(
            "ALLERGEN_BLOCKED",
            f"{dish_id} contains {joined}, which is on the user's allergen list.",
        )


def check_restaurant_open(is_open: bool, open_hours: str, now: datetime) -> None:
    if not is_open:
        raise GuardrailViolation("RESTAURANT_CLOSED", "Restaurant is marked closed.")
    if now.tzinfo is None or now.utcoffset() is None:
        raise GuardrailViolation(
            "INVALID_TIME",
            "now must be timezone-aware so opening hours can be checked in Asia/Kolkata.",
        )

    try:
        opening_text, closing_text = open_hours.split("-", maxsplit=1)
        opening_time = time.fromisoformat(opening_text)
        closing_time = time.fromisoformat(closing_text)
    except (AttributeError, ValueError) as error:
        raise GuardrailViolation(
            "INVALID_OPEN_HOURS",
            f"Could not parse restaurant open_hours: {open_hours!r}.",
        ) from error

    if opening_time.tzinfo is not None or closing_time.tzinfo is not None:
        raise GuardrailViolation(
            "INVALID_OPEN_HOURS",
            "open_hours must use local wall-clock times without timezone offsets.",
        )
    if opening_time == closing_time:
        raise GuardrailViolation(
            "INVALID_OPEN_HOURS",
            f"open_hours must have different opening and closing times: {open_hours!r}.",
        )

    local_time = now.astimezone(INDIA_TIMEZONE).timetz().replace(tzinfo=None)
    if opening_time < closing_time:
        is_within_hours = opening_time <= local_time < closing_time
    else:
        is_within_hours = local_time >= opening_time or local_time < closing_time

    if not is_within_hours:
        raise GuardrailViolation(
            "RESTAURANT_CLOSED",
            f"Restaurant is closed at {local_time.strftime('%H:%M')} Asia/Kolkata "
            f"(hours: {open_hours}).",
        )


def check_budget(
    total: int,
    requested_budget: int | None,
    profile_budget: int | None,
) -> BudgetDecision:
    if total < 0:
        raise GuardrailViolation("INVALID_TOTAL", "Order total cannot be negative.")
    if requested_budget is not None and requested_budget < 0:
        raise GuardrailViolation("INVALID_BUDGET", "Requested budget cannot be negative.")
    if profile_budget is not None and profile_budget < 0:
        raise GuardrailViolation("INVALID_BUDGET", "Profile budget cannot be negative.")

    if requested_budget is not None and total > requested_budget:
        raise GuardrailViolation(
            "BUDGET_EXCEEDED",
            f"Order total ₹{total} exceeds the requested hard limit ₹{requested_budget}.",
        )

    profile_warning = None
    if requested_budget is not None and profile_budget is not None:
        if requested_budget > profile_budget:
            profile_warning = (
                f"Requested budget ₹{requested_budget} exceeds the profile default "
                f"₹{profile_budget}; the explicit request is being used."
            )
    elif profile_budget is not None and total > profile_budget:
        profile_warning = (
            f"Order total ₹{total} exceeds the profile default ₹{profile_budget}; "
            "the profile budget is a default filter, not a hard limit."
        )

    requires_extra_confirmation = total > EXTRA_CONFIRMATION_LIMIT
    confirmation_code = (
        "EXTRA_CONFIRMATION_REQUIRED" if requires_extra_confirmation else None
    )
    confirmation_message = (
        "Order total is above ₹2,000; obtain a second approval before placing."
        if requires_extra_confirmation
        else None
    )

    return BudgetDecision(
        effective_budget=(
            requested_budget if requested_budget is not None else profile_budget
        ),
        budget_is_hard_limit=requested_budget is not None,
        profile_budget_warning=profile_warning,
        requires_extra_confirmation=requires_extra_confirmation,
        confirmation_code=confirmation_code,
        confirmation_message=confirmation_message,
    )
