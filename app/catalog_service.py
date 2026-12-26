from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.catalog import (
    effective_allergens,
    effective_diet,
    eta_minutes,
    restaurant_is_open,
    straight_line_distance_km,
)
from app.guardrails import check_allergens, check_diet
from app.models import Dish, Profile, Restaurant
from app.schemas import MenuDishResponse, MenuResponse, RestaurantSearchResponse


class CatalogError(ValueError):
    def __init__(self, code: str, message: str, status_code: int) -> None:
        self.code = code
        self.message = message
        self.status_code = status_code
        super().__init__(f"{code}: {message}")


def _city_center(session: Session, city: str) -> tuple[float, float] | None:
    result = session.execute(
        select(func.avg(Restaurant.lat), func.avg(Restaurant.lng))
        .where(func.lower(Restaurant.city) == city.casefold())
        .group_by(Restaurant.city)
    ).one_or_none()
    if result is None:
        return None
    return float(result[0]), float(result[1])


def _location(profile: Profile, session: Session) -> tuple[float, float]:
    if profile.latitude is not None and profile.longitude is not None:
        return profile.latitude, profile.longitude
    if profile.city:
        center = _city_center(session, profile.city)
        if center is not None:
            return center
    return 0.0, 0.0


def search_restaurants(
    session: Session,
    profile: Profile,
    cuisine: str | None = None,
    diet: str | None = None,
    veg: bool | None = None,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta: int | None = None,
    allergens: list[str] | None = None,
    now: datetime | None = None,
) -> list[RestaurantSearchResponse]:
    effective_user_diet = effective_diet(profile.diet, "veg" if veg else diet)
    restricted_allergens = effective_allergens(profile.allergens, allergens or [])
    price_cap = max_price if max_price is not None else profile.budget
    latitude, longitude = _location(profile, session)

    statement = select(Restaurant)
    if profile.city:
        statement = statement.where(func.lower(Restaurant.city) == profile.city.casefold())
    if cuisine:
        statement = statement.where(
            func.lower(Restaurant.cuisine) == cuisine.strip().casefold()
        )
    if min_rating is not None:
        statement = statement.where(Restaurant.rating >= min_rating)

    results: list[RestaurantSearchResponse] = []
    clock = now or datetime.now(timezone.utc)
    for restaurant in session.scalars(statement).all():
        can_order = restaurant_is_open(
            restaurant.is_open,
            restaurant.open_hours,
            clock,
        )
        distance_km = straight_line_distance_km(
            latitude,
            longitude,
            restaurant.lat,
            restaurant.lng,
        )
        dishes = session.scalars(
            select(Dish).where(Dish.restaurant_id == restaurant.id)
        ).all()

        safe_dishes = []
        for dish in dishes:
            try:
                check_diet(
                    dish.id,
                    effective_user_diet,
                    dish.veg_type,
                    dish.jain_friendly,
                )
                check_allergens(
                    dish.id,
                    dish.allergens,
                    restricted_allergens,
                    dish.veg_type,
                )
            except ValueError:
                continue
            if price_cap is not None and dish.price > price_cap:
                continue
            if min_rating is not None and dish.rating < min_rating:
                continue
            safe_dishes.append(dish)

        longest_prep = max((dish.prep_minutes for dish in safe_dishes), default=0)
        restaurant_eta = eta_minutes(longest_prep, distance_km)
        if can_order and not safe_dishes:
            continue
        if max_eta is not None and restaurant_eta > max_eta:
            continue

        results.append(
            RestaurantSearchResponse(
                id=restaurant.id,
                name=restaurant.name,
                city=restaurant.city,
                cuisine=restaurant.cuisine,
                rating=restaurant.rating,
                open_hours=restaurant.open_hours,
                is_open=can_order,
                can_order=can_order,
                eta_minutes=restaurant_eta,
                price_band=restaurant.price_band,
                lowest_safe_price=(
                    min(dish.price for dish in safe_dishes) if safe_dishes else None
                ),
            )
        )

    results.sort(key=lambda item: (not item.can_order, item.eta_minutes, -item.rating, item.id))
    return results


def get_menu(
    session: Session,
    profile: Profile,
    restaurant_id: str,
    diet: str | None = None,
    veg: bool | None = None,
    max_price: int | None = None,
    allergens: list[str] | None = None,
    now: datetime | None = None,
) -> MenuResponse:
    restaurant = session.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise CatalogError("RESTAURANT_NOT_FOUND", "Restaurant was not found.", 404)
    if profile.city and restaurant.city.casefold() != profile.city.casefold():
        raise CatalogError(
            "RESTAURANT_OUTSIDE_CITY",
            "Restaurant is outside the user's delivery city.",
            403,
        )

    effective_user_diet = effective_diet(profile.diet, "veg" if veg else diet)
    restricted_allergens = effective_allergens(profile.allergens, allergens or [])
    price_cap = max_price if max_price is not None else profile.budget
    latitude, longitude = _location(profile, session)
    distance_km = straight_line_distance_km(
        latitude,
        longitude,
        restaurant.lat,
        restaurant.lng,
    )
    can_order = restaurant_is_open(
        restaurant.is_open,
        restaurant.open_hours,
        now or datetime.now(timezone.utc),
    )
    dishes = session.scalars(
        select(Dish)
        .where(Dish.restaurant_id == restaurant.id)
        .order_by(Dish.id)
    ).all()
    safe_dishes: list[MenuDishResponse] = []
    for dish in dishes:
        try:
            check_diet(
                dish.id,
                effective_user_diet,
                dish.veg_type,
                dish.jain_friendly,
            )
            check_allergens(
                dish.id,
                dish.allergens,
                restricted_allergens,
                dish.veg_type,
            )
        except ValueError:
            continue
        if price_cap is not None and dish.price > price_cap:
            continue
        safe_dishes.append(
            MenuDishResponse(
                id=dish.id,
                name=dish.name,
                veg_type=dish.veg_type,
                jain_friendly=dish.jain_friendly,
                spice_level=dish.spice_level,
                allergens=dish.allergens,
                price=dish.price,
                prep_minutes=dish.prep_minutes,
                rating=dish.rating,
                eta_minutes=eta_minutes(dish.prep_minutes, distance_km),
            )
        )

    return MenuResponse(
        restaurant_id=restaurant.id,
        name=restaurant.name,
        city=restaurant.city,
        cuisine=restaurant.cuisine,
        rating=restaurant.rating,
        open_hours=restaurant.open_hours,
        is_open=can_order,
        can_order=can_order,
        distance_km=round(distance_km, 3),
        dishes=safe_dishes,
    )
