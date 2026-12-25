from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_database_url, get_engine
from app.models import Profile, Restaurant, Token, User
from app.schemas import (
    Credentials,
    EvalTokenRequest,
    ProfileResponse,
    ProfileUpdate,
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
