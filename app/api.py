from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import app.commerce as commerce_service
from app.commerce import CommerceError
from app.catalog import (
    effective_allergens,
    effective_diet,
    eta_minutes,
    restaurant_is_open,
    straight_line_distance_km,
)
from app.database import get_database_url, get_engine
from app.models import Dish, Profile, Restaurant, Token, User
from app.schemas import (
    AddCartItemRequest,
    CartResponse,
    Credentials,
    EvalTokenRequest,
    MenuDishResponse,
    MenuResponse,
    OrderResponse,
    PlaceOrderRequest,
    ProfileResponse,
    ProfileUpdate,
    PreviewOrderResponse,
    RestaurantSearchResponse,
    TokenResponse,
)
from app.guardrails import check_allergens, check_diet
from app.security import create_access_token, hash_access_token, hash_password, verify_password

router = APIRouter(prefix="/api")
bearer_scheme = HTTPBearer(auto_error=False)
TOKEN_LIFETIME = timedelta(days=30)


def get_db() -> Iterator[Session]:
    with Session(get_engine(get_database_url())) as session:
        yield session


def get_current_user(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer_scheme)
    ],
    session: Annotated[Session, Depends(get_db)],
) -> User:
    if credentials is None or credentials.scheme.casefold() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Bearer token required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    now = datetime.now(timezone.utc)
    statement = (
        select(User)
        .join(Token, Token.user_id == User.id)
        .where(
            Token.token_hash == hash_access_token(credentials.credentials),
            Token.revoked_at.is_(None),
            or_(Token.expires_at.is_(None), Token.expires_at > now),
        )
    )
    user = session.scalar(statement)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def _issue_token(session: Session, user: User) -> str:
    raw_token = create_access_token()
    session.add(
        Token(
            user_id=user.id,
            token_hash=hash_access_token(raw_token),
            expires_at=datetime.now(timezone.utc) + TOKEN_LIFETIME,
        )
    )
    return raw_token


def _city_center(session: Session, city: str) -> tuple[str, float, float] | None:
    statement = (
        select(Restaurant.city, func.avg(Restaurant.lat), func.avg(Restaurant.lng))
        .where(func.lower(Restaurant.city) == city.casefold())
        .group_by(Restaurant.city)
    )
    row = session.execute(statement).one_or_none()
    if row is None:
        return None
    return row[0], float(row[1]), float(row[2])


def _profile_response(profile: Profile) -> ProfileResponse:
    return ProfileResponse(
        address=profile.address,
        lat=profile.latitude,
        lng=profile.longitude,
        diet=profile.diet,
        allergens=profile.allergens,
        city=profile.city,
        budget=profile.budget,
    )


@router.post("/auth/signup", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def sign_up(payload: Credentials, session: Annotated[Session, Depends(get_db)]) -> TokenResponse:
    email = str(payload.email)
    if session.scalar(select(User.id).where(User.email == email)) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Email is already registered"
        )

    user = User(email=email, password_hash=hash_password(payload.password))
    session.add(user)
    try:
        session.flush()
        session.add(Profile(user_id=user.id, allergens=[]))
        raw_token = _issue_token(session, user)
        session.commit()
    except IntegrityError as error:
        session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Email is already registered"
        ) from error
    return TokenResponse(token=raw_token)


@router.post("/auth/login", response_model=TokenResponse)
def log_in(payload: Credentials, session: Annotated[Session, Depends(get_db)]) -> TokenResponse:
    user = session.scalar(select(User).where(User.email == str(payload.email)))
    if user is None or user.password_hash is None or not verify_password(
        payload.password, user.password_hash
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    raw_token = _issue_token(session, user)
    session.commit()
    return TokenResponse(token=raw_token)


@router.post("/eval/token", response_model=TokenResponse)
def create_eval_token(
    payload: EvalTokenRequest,
    session: Annotated[Session, Depends(get_db)],
) -> TokenResponse:
    city_center = _city_center(session, payload.city)
    if city_center is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Unknown city"
        )
    city, latitude, longitude = city_center

    user = User()
    session.add(user)
    session.flush()
    session.add(
        Profile(
            user_id=user.id,
            address=f"City centre, {city}",
            latitude=latitude,
            longitude=longitude,
            diet=payload.diet,
            allergens=payload.allergens,
            city=city,
            budget=payload.budget,
        )
    )
    raw_token = _issue_token(session, user)
    session.commit()
    return TokenResponse(token=raw_token)


@router.get("/profile", response_model=ProfileResponse)
def read_profile(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> ProfileResponse:
    profile = session.get(Profile, current_user.id)
    if profile is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Profile not found")
    return _profile_response(profile)


@router.put("/profile", response_model=ProfileResponse)
def update_profile(
    payload: ProfileUpdate,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> ProfileResponse:
    city_center = _city_center(session, payload.city)
    if city_center is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Unknown city"
        )
    canonical_city = city_center[0]

    profile = session.get(Profile, current_user.id)
    if profile is None:
        profile = Profile(user_id=current_user.id, allergens=[])
        session.add(profile)

    profile.address = payload.address
    profile.latitude = payload.lat
    profile.longitude = payload.lng
    profile.diet = payload.diet
    profile.allergens = payload.allergens
    profile.city = canonical_city
    profile.budget = payload.budget
    session.commit()
    return _profile_response(profile)


@router.get("/restaurants/search", response_model=list[RestaurantSearchResponse])
@router.get("/restaurants", response_model=list[RestaurantSearchResponse])
def search_restaurants(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
    cuisine: str | None = Query(default=None),
    diet: str | None = Query(default=None),
    veg: bool | None = Query(default=None),
    max_price: int | None = Query(default=None, ge=0),
    price_max: int | None = Query(default=None, ge=0),
    budget: int | None = Query(default=None, ge=0),
    max_budget: int | None = Query(default=None, ge=0),
    min_rating: float | None = Query(default=None, ge=0),
    rating: float | None = Query(default=None, ge=0),
    max_eta: int | None = Query(default=None, ge=0),
    eta: int | None = Query(default=None, ge=0),
    allergens: list[str] | None = Query(default=None),
) -> list[RestaurantSearchResponse]:
    profile = session.get(Profile, current_user.id)
    if profile is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Profile not found")

    request_diet = "veg" if veg else diet
    effective_user_diet = effective_diet(profile.diet, request_diet)
    restricted_allergens = effective_allergens(profile.allergens, allergens or [])

    explicit_cap = next(
        (
            value
            for value in (max_price, price_max, budget, max_budget)
            if value is not None
        ),
        None,
    )
    price_cap = explicit_cap if explicit_cap is not None else profile.budget
    rating_filter = min_rating if min_rating is not None else rating
    eta_filter = max_eta if max_eta is not None else eta

    latitude = profile.latitude
    longitude = profile.longitude
    if (latitude is None or longitude is None) and profile.city:
        city_center = _city_center(session, profile.city)
        if city_center:
            _, latitude, longitude = city_center
    if latitude is None or longitude is None:
        latitude, longitude = 0.0, 0.0

    statement = select(Restaurant)
    if profile.city:
        statement = statement.where(func.lower(Restaurant.city) == profile.city.casefold())
    if cuisine:
        statement = statement.where(func.lower(Restaurant.cuisine) == cuisine.strip().casefold())
    if rating_filter is not None:
        statement = statement.where(Restaurant.rating >= rating_filter)

    results: list[RestaurantSearchResponse] = []
    now = datetime.now(timezone.utc)
    for restaurant in session.scalars(statement).all():
        can_order = restaurant_is_open(restaurant.is_open, restaurant.open_hours, now)
        distance_km = straight_line_distance_km(
            latitude, longitude, restaurant.lat, restaurant.lng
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
            if rating_filter is not None and dish.rating < rating_filter:
                continue
            safe_dishes.append(dish)

        if not can_order:
            longest_prep = max((dish.prep_minutes for dish in safe_dishes), default=0)
        else:
            longest_prep = max((dish.prep_minutes for dish in safe_dishes), default=0)
        restaurant_eta = eta_minutes(longest_prep, distance_km)

        if can_order and not safe_dishes:
            continue
        if eta_filter is not None and restaurant_eta > eta_filter:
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


@router.get("/restaurants/{restaurant_id}/menu", response_model=MenuResponse)
@router.get("/menu/{restaurant_id}", response_model=MenuResponse)
def get_menu(
    restaurant_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
    diet: str | None = Query(default=None),
    veg: bool | None = Query(default=None),
    max_price: int | None = Query(default=None, ge=0),
    price_max: int | None = Query(default=None, ge=0),
    budget: int | None = Query(default=None, ge=0),
    max_budget: int | None = Query(default=None, ge=0),
    allergens: list[str] | None = Query(default=None),
) -> MenuResponse:
    restaurant = session.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Restaurant not found")

    profile = session.get(Profile, current_user.id)
    if profile is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Profile not found")
    if profile.city and restaurant.city.casefold() != profile.city.casefold():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Restaurant is outside the user's city",
        )

    request_diet = "veg" if veg else diet
    effective_user_diet = effective_diet(profile.diet, request_diet)
    restricted_allergens = effective_allergens(profile.allergens, allergens or [])
    explicit_cap = next(
        (
            value
            for value in (max_price, price_max, budget, max_budget)
            if value is not None
        ),
        None,
    )
    price_cap = explicit_cap if explicit_cap is not None else profile.budget

    latitude = profile.latitude
    longitude = profile.longitude
    if (latitude is None or longitude is None) and profile.city:
        city_center = _city_center(session, profile.city)
        if city_center:
            _, latitude, longitude = city_center
    if latitude is None or longitude is None:
        latitude, longitude = 0.0, 0.0
    distance_km = straight_line_distance_km(
        latitude, longitude, restaurant.lat, restaurant.lng
    )

    can_order = restaurant_is_open(
        restaurant.is_open,
        restaurant.open_hours,
        datetime.now(timezone.utc),
    )
    dishes = session.scalars(
        select(Dish).where(Dish.restaurant_id == restaurant.id).order_by(Dish.id)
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


def _commerce_http_error(error: CommerceError) -> HTTPException:
    return HTTPException(
        status_code=error.status_code,
        detail=f"{error.code}: {error.message}",
    )


@router.post("/cart/items", response_model=CartResponse)
def add_cart_item(
    payload: AddCartItemRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> CartResponse:
    try:
        return CartResponse.model_validate(
            commerce_service.add_to_cart(
                session,
                current_user.id,
                payload.dish_id,
                payload.quantity,
                payload.allergens,
                payload.requested_budget,
            )
        )
    except CommerceError as error:
        raise _commerce_http_error(error) from error


@router.get("/cart", response_model=CartResponse)
def read_cart(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> CartResponse:
    try:
        return CartResponse.model_validate(
            commerce_service.view_cart(session, current_user.id)
        )
    except CommerceError as error:
        raise _commerce_http_error(error) from error


@router.post("/orders/preview", response_model=PreviewOrderResponse)
def preview_cart_order(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> PreviewOrderResponse:
    try:
        return PreviewOrderResponse.model_validate(
            commerce_service.preview_order(session, current_user.id)
        )
    except CommerceError as error:
        raise _commerce_http_error(error) from error


@router.post("/orders", response_model=OrderResponse)
def create_order(
    payload: PlaceOrderRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> OrderResponse:
    try:
        return OrderResponse.model_validate(
            commerce_service.place_order(
                session,
                current_user.id,
                payload.confirmation_id,
                payload.extra_approved,
            )
        )
    except CommerceError as error:
        raise _commerce_http_error(error) from error


@router.get("/orders/{order_id}", response_model=OrderResponse)
def read_order(
    order_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> OrderResponse:
    try:
        return OrderResponse.model_validate(
            commerce_service.track_order(session, current_user.id, order_id)
        )
    except CommerceError as error:
        raise _commerce_http_error(error) from error


@router.post("/orders/{order_id}/cancel", response_model=OrderResponse)
def cancel_existing_order(
    order_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> OrderResponse:
    try:
        return OrderResponse.model_validate(
            commerce_service.cancel_order(session, current_user.id, order_id)
        )
    except CommerceError as error:
        raise _commerce_http_error(error) from error


@router.post("/orders/{order_id}/advance", response_model=OrderResponse)
def advance_existing_order(
    order_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db)],
) -> OrderResponse:
    try:
        return OrderResponse.model_validate(
            commerce_service.advance_order(session, current_user.id, order_id)
        )
    except CommerceError as error:
        raise _commerce_http_error(error) from error
