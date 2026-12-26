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
from app.catalog_service import (
    CatalogError,
    get_menu as catalog_get_menu,
    search_restaurants as catalog_search_restaurants,
)
from app.database import get_database_url, get_engine
from app.models import Profile, Restaurant, Token, User
from app.schemas import (
    AddCartItemRequest,
    CartResponse,
    Credentials,
    EvalTokenRequest,
    MenuResponse,
    OrderResponse,
    PlaceOrderRequest,
    ProfileResponse,
    ProfileUpdate,
    PreviewOrderResponse,
    RestaurantSearchResponse,
    TokenResponse,
)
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

    try:
        return catalog_search_restaurants(
            session,
            profile,
            cuisine=cuisine,
            diet=diet,
            veg=veg,
            max_price=price_cap,
            min_rating=rating_filter,
            max_eta=eta_filter,
            allergens=allergens,
        )
    except CatalogError as error:
        raise HTTPException(
            status_code=error.status_code,
            detail=f"{error.code}: {error.message}",
        ) from error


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
    profile = session.get(Profile, current_user.id)
    if profile is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Profile not found")
    explicit_cap = next(
        (
            value
            for value in (max_price, price_max, budget, max_budget)
            if value is not None
        ),
        None,
    )
    price_cap = explicit_cap if explicit_cap is not None else profile.budget
    try:
        return catalog_get_menu(
            session,
            profile,
            restaurant_id,
            diet=diet,
            veg=veg,
            max_price=price_cap,
            allergens=allergens,
        )
    except CatalogError as error:
        raise HTTPException(
            status_code=error.status_code,
            detail=f"{error.code}: {error.message}",
        ) from error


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
