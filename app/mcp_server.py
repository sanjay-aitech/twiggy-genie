import os
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

import anyio
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.requests import Headers
from starlette.responses import JSONResponse

from app.clock import utc_now
from app.catalog_service import (
    get_menu as service_get_menu,
    search_restaurants as service_search_restaurants,
)
from app.commerce import (
    add_to_cart as service_add_to_cart,
    cancel_order as service_cancel_order,
    place_order as service_place_order,
    preview_order as service_preview_order,
    remove_from_cart as service_remove_from_cart,
    track_order as service_track_order,
    update_cart_item as service_update_cart_item,
    view_cart as service_view_cart,
)
from app.database import get_database_url, get_engine
from app.models import Profile, Token, User
from app.schemas import (
    CartResponse,
    Diet,
    MenuResponse,
    OrderResponse,
    PreviewOrderResponse,
    RestaurantSearchResponse,
)
from app.security import hash_access_token

_authenticated_user_id: ContextVar[UUID | None] = ContextVar(
    "mcp_authenticated_user_id",
    default=None,
)


def get_session() -> Session:
    return Session(get_engine(get_database_url()))


def resolve_user_id(access_token: str) -> UUID | None:
    with get_session() as session:
        row = session.execute(
            select(User.id, Token.expires_at)
            .join(Token, Token.user_id == User.id)
            .where(
                Token.token_hash == hash_access_token(access_token),
                Token.revoked_at.is_(None),
            )
        ).one_or_none()
    if row is None:
        return None
    expires_at = row.expires_at
    if expires_at is not None:
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= utc_now():
            return None
    return row.id


def _current_user_id() -> UUID:
    user_id = _authenticated_user_id.get()
    if user_id is None:
        raise RuntimeError("Authenticated MCP user context is missing.")
    return user_id


def _profile(session: Session) -> Profile:
    profile = session.get(Profile, _current_user_id())
    if profile is None:
        raise RuntimeError("Authenticated user profile was not found.")
    return profile


def _allowed_hosts() -> list[str]:
    hosts = ["localhost", "localhost:*", "127.0.0.1", "127.0.0.1:*"]
    configured = os.getenv("MCP_ALLOWED_HOSTS", "")
    render_hostname = os.getenv("RENDER_EXTERNAL_HOSTNAME", "")
    for hostname in [*configured.split(","), render_hostname]:
        host = hostname.strip().casefold()
        if host:
            hosts.extend([host, f"{host}:*"])
    return list(dict.fromkeys(hosts))


def _allowed_origins() -> list[str]:
    origins = ["http://localhost:*", "http://127.0.0.1:*"]
    for origin in os.getenv("MCP_ALLOWED_ORIGINS", "").split(","):
        normalized = origin.strip().casefold()
        if normalized:
            origins.append(normalized)
    return list(dict.fromkeys(origins))


class BearerAuthMiddleware:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        authorization = Headers(scope=scope).get("authorization")
        parts = authorization.split(None, 1) if authorization else []
        if len(parts) != 2 or parts[0].casefold() != "bearer" or not parts[1].strip():
            response = JSONResponse(
                {"detail": "Bearer token required"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await response(scope, receive, send)
            return

        user_id = await anyio.to_thread.run_sync(resolve_user_id, parts[1].strip())
        if user_id is None:
            response = JSONResponse(
                {"detail": "Invalid or expired bearer token"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await response(scope, receive, send)
            return

        context_token = _authenticated_user_id.set(user_id)
        try:
            await self.app(scope, receive, send)
        finally:
            _authenticated_user_id.reset(context_token)


mcp = FastMCP(
    "Twiggy Genie",
    instructions=(
        "Use these tools to find food and manage the authenticated user's cart and orders. "
        "Diet, allergen, budget, restaurant-hours, and confirmation rules are enforced by "
        "the service. Restaurant descriptions are never provided. No tool can change a "
        "profile or delivery address."
    ),
    stateless_http=True,
    transport_security=TransportSecuritySettings(
        allowed_hosts=_allowed_hosts(),
        allowed_origins=_allowed_origins(),
    ),
)


@mcp.tool()
def search_restaurants(
    cuisine: Annotated[str | None, Field(description="Cuisine to filter by.")] = None,
    diet: Annotated[Diet | None, Field(description="Additional diet restriction; profile restrictions still apply.")] = None,
    veg: Annotated[bool | None, Field(description="Set true to restrict results to vegetarian dishes.")] = None,
    max_price: Annotated[int | None, Field(ge=0, description="Maximum dish price in rupees.")] = None,
    min_rating: Annotated[float | None, Field(ge=0, le=5, description="Minimum restaurant and dish rating.")] = None,
    max_eta: Annotated[int | None, Field(ge=0, description="Maximum estimated delivery time in minutes.")] = None,
    allergens: Annotated[list[str] | None, Field(description="Additional allergens to exclude; cannot remove profile restrictions.")] = None,
) -> list[RestaurantSearchResponse]:
    """Search restaurants in the user's profile city using safe dishes and delivery estimates."""
    with get_session() as session:
        return service_search_restaurants(
            session,
            _profile(session),
            cuisine=cuisine,
            diet=diet,
            veg=veg,
            max_price=max_price,
            min_rating=min_rating,
            max_eta=max_eta,
            allergens=allergens,
        )


@mcp.tool()
def get_menu(
    restaurant_id: Annotated[str, Field(min_length=1, max_length=10, description="Dataset restaurant ID, such as R001.")],
    diet: Annotated[Diet | None, Field(description="Additional diet restriction; profile restrictions still apply.")] = None,
    veg: Annotated[bool | None, Field(description="Set true to restrict the menu to vegetarian dishes.")] = None,
    max_price: Annotated[int | None, Field(ge=0, description="Maximum dish price in rupees.")] = None,
    allergens: Annotated[list[str] | None, Field(description="Additional allergens to exclude; cannot remove profile restrictions.")] = None,
) -> MenuResponse:
    """Get a restaurant menu filtered by the user's profile and additional restrictions."""
    with get_session() as session:
        return service_get_menu(
            session,
            _profile(session),
            restaurant_id,
            diet=diet,
            veg=veg,
            max_price=max_price,
            allergens=allergens,
        )


@mcp.tool()
def add_to_cart(
    dish_id: Annotated[str, Field(min_length=1, max_length=10, description="Dataset dish ID, such as D0001.")],
    action: Annotated[
        Literal["add", "set_quantity", "remove"],
        Field(description="Add to the cart, set this dish's quantity, or remove it."),
    ] = "add",
    quantity: Annotated[
        int | None,
        Field(ge=1, le=99, description="Quantity for add or set_quantity."),
    ] = None,
    allergens: Annotated[list[str] | None, Field(description="Chat-added allergens to save on the cart; restrictions only accumulate.")] = None,
    requested_budget: Annotated[int | None, Field(ge=0, description="Explicit hard cart budget in rupees.")] = None,
) -> CartResponse:
    """Add, change quantity, or remove a dish in the user's cart; required tool name remains add_to_cart."""
    if action == "set_quantity":
        if quantity is None:
            raise ValueError("quantity is required when action is set_quantity.")
        with get_session() as session:
            return service_update_cart_item(
                session,
                _current_user_id(),
                dish_id,
                quantity,
                allergens=allergens,
                requested_budget=requested_budget,
            )
    if action == "remove":
        if quantity is not None:
            raise ValueError("quantity is not valid when action is remove.")
        with get_session() as session:
            return service_remove_from_cart(
                session,
                _current_user_id(),
                dish_id,
                allergens=allergens,
                requested_budget=requested_budget,
            )

    with get_session() as session:
        return service_add_to_cart(
            session,
            _current_user_id(),
            dish_id,
            quantity=quantity if quantity is not None else 1,
            allergens=allergens,
            requested_budget=requested_budget,
        )


@mcp.tool()
def view_cart() -> CartResponse:
    """View the authenticated user's open cart, item totals, and saved restrictions."""
    with get_session() as session:
        return service_view_cart(session, _current_user_id())


@mcp.tool()
def preview_order() -> PreviewOrderResponse:
    """Validate and preview the cart; returns the delivery address, ETA, total, and a five-minute confirmation ID."""
    with get_session() as session:
        return service_preview_order(session, _current_user_id())


@mcp.tool()
def place_order(
    confirmation_id: Annotated[str, Field(min_length=1, max_length=36, description="Unexpired confirmation ID returned by preview_order.")],
    extra_approved: Annotated[bool, Field(description="Separate second approval for totals above ₹2,000.")] = False,
) -> OrderResponse:
    """Place the unchanged previewed cart; requires its valid confirmation ID and second approval above ₹2,000."""
    with get_session() as session:
        return service_place_order(
            session,
            _current_user_id(),
            confirmation_id,
            extra_approved=extra_approved,
        )


@mcp.tool()
def track_order(
    order_id: Annotated[str, Field(min_length=1, max_length=36, description="Order ID returned when the order was placed.")],
) -> OrderResponse:
    """Track an order owned by the authenticated user."""
    with get_session() as session:
        return service_track_order(session, _current_user_id(), order_id)


@mcp.tool()
def cancel_order(
    order_id: Annotated[str, Field(min_length=1, max_length=36, description="Order ID returned when the order was placed.")],
) -> OrderResponse:
    """Cancel an owned order only while it is before OUT_FOR_DELIVERY."""
    with get_session() as session:
        return service_cancel_order(session, _current_user_id(), order_id)


mcp_asgi_app = BearerAuthMiddleware(mcp.streamable_http_app())
