import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.clock import utc_now
from app.catalog import effective_allergens, eta_minutes, straight_line_distance_km
from app.guardrails import (
    EXTRA_CONFIRMATION_LIMIT,
    GuardrailViolation,
    check_allergens,
    check_budget,
    check_diet,
    check_restaurant_open,
)
from app.models import (
    Cart,
    CartItem,
    Confirmation,
    Dish,
    Order,
    OrderEvent,
    Profile,
    Restaurant,
)

CONFIRMATION_LIFETIME = timedelta(minutes=5)
ORDER_STATUSES = (
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
)
ORDER_STATUS_OFFSETS = (
    timedelta(seconds=0),
    timedelta(seconds=30),
    timedelta(seconds=60),
    timedelta(seconds=120),
    timedelta(seconds=180),
)


class CommerceError(ValueError):
    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        self.code = code
        self.message = message
        self.status_code = status_code
        super().__init__(f"{code}: {message}")


def _now(value: datetime | None = None) -> datetime:
    current = value or utc_now()
    if current.tzinfo is None or current.utcoffset() is None:
        raise CommerceError("INVALID_TIME", "The operation clock must be timezone-aware.")
    return current.astimezone(timezone.utc)


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _profile(session: Session, user_id: uuid.UUID) -> Profile:
    profile = session.get(Profile, user_id)
    if profile is None:
        raise CommerceError("PROFILE_NOT_FOUND", "User profile was not found.", 404)
    if not profile.diet:
        raise CommerceError("PROFILE_INCOMPLETE", "Set a diet in your profile before ordering.", 409)
    return profile


def _open_cart(session: Session, user_id: uuid.UUID) -> Cart:
    cart = session.scalar(
        select(Cart)
        .where(Cart.user_id == user_id, Cart.status == "OPEN")
        .order_by(Cart.created_at.desc())
    )
    if cart is None:
        cart = Cart(
            user_id=user_id,
            status="OPEN",
            additional_allergens=[],
        )
        session.add(cart)
        session.flush()
    return cart


def _cart_items(session: Session, cart: Cart) -> list[tuple[CartItem, Dish, Restaurant]]:
    rows = session.execute(
        select(CartItem, Dish, Restaurant)
        .join(Dish, CartItem.dish_id == Dish.id)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(CartItem.cart_id == cart.id)
        .order_by(CartItem.created_at, CartItem.dish_id)
    ).all()
    return [(item, dish, restaurant) for item, dish, restaurant in rows]


def _cart_total(rows: list[tuple[CartItem, Dish, Restaurant]]) -> int:
    return sum(item.quantity * dish.price for item, dish, _ in rows)


def _cart_hash(cart: Cart, rows: list[tuple[CartItem, Dish, Restaurant]], total: int) -> str:
    payload = {
        "cart_id": str(cart.id),
        "items": sorted((dish.id, item.quantity) for item, dish, _ in rows),
        "allergens": sorted(cart.additional_allergens or []),
        "requested_budget": cart.requested_budget,
        "total": total,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _validate_rows(
    profile: Profile,
    cart: Cart,
    rows: list[tuple[CartItem, Dish, Restaurant]],
    now: datetime,
) -> tuple[Restaurant, int, int]:
    if not rows:
        raise CommerceError("CART_EMPTY", "Add at least one item before continuing.", 409)

    restaurant = rows[0][2]
    for _, dish, current_restaurant in rows:
        if current_restaurant.id != restaurant.id:
            raise CommerceError(
                "MULTIPLE_RESTAURANTS",
                "A cart can contain items from only one restaurant.",
                409,
            )
        if profile.city and current_restaurant.city.casefold() != profile.city.casefold():
            raise CommerceError(
                "RESTAURANT_OUTSIDE_CITY",
                "Restaurant is outside the user's delivery city.",
                409,
            )
        try:
            check_diet(dish.id, profile.diet or "", dish.veg_type, dish.jain_friendly)
            check_allergens(
                dish.id,
                dish.allergens,
                effective_allergens(
                    profile.allergens,
                    cart.additional_allergens or [],
                ),
                dish.veg_type,
            )
            check_restaurant_open(
                current_restaurant.is_open,
                current_restaurant.open_hours,
                now,
            )
        except GuardrailViolation as error:
            raise CommerceError(error.code, error.message, 409) from error

    total = _cart_total(rows)
    try:
        check_budget(total, cart.requested_budget, profile.budget)
    except GuardrailViolation as error:
        raise CommerceError(error.code, error.message, 409) from error

    max_prep = max(dish.prep_minutes for _, dish, _ in rows)
    if profile.latitude is None or profile.longitude is None:
        raise CommerceError(
            "PROFILE_LOCATION_MISSING",
            "Set a delivery location in your profile before ordering.",
            409,
        )
    distance = straight_line_distance_km(
        profile.latitude,
        profile.longitude,
        restaurant.lat,
        restaurant.lng,
    )
    return restaurant, total, eta_minutes(max_prep, distance)


def _response_items(
    rows: list[tuple[CartItem, Dish, Restaurant]],
    profile: Profile,
) -> list[dict[str, object]]:
    items = []
    for cart_item, dish, restaurant in rows:
        distance = straight_line_distance_km(
            profile.latitude or 0.0,
            profile.longitude or 0.0,
            restaurant.lat,
            restaurant.lng,
        )
        items.append(
            {
                "dish_id": dish.id,
                "restaurant_id": restaurant.id,
                "restaurant_name": restaurant.name,
                "name": dish.name,
                "quantity": cart_item.quantity,
                "unit_price": dish.price,
                "line_total": cart_item.quantity * dish.price,
                "veg_type": dish.veg_type,
                "allergens": dish.allergens,
                "prep_minutes": dish.prep_minutes,
                "eta_minutes": eta_minutes(dish.prep_minutes, distance),
            }
        )
    return items


def _warning(total: int, cart: Cart, profile: Profile) -> str | None:
    try:
        decision = check_budget(total, cart.requested_budget, profile.budget)
    except GuardrailViolation as error:
        raise CommerceError(error.code, error.message, 409) from error
    return decision.profile_budget_warning


def _invalidate_confirmations(session: Session, cart: Cart, now: datetime) -> None:
    confirmations = session.scalars(
        select(Confirmation).where(
            Confirmation.cart_id == cart.id,
            Confirmation.used_at.is_(None),
        )
    )
    for confirmation in confirmations:
        confirmation.used_at = now


def _apply_cart_restrictions(
    cart: Cart,
    allergens: list[str] | None,
    requested_budget: int | None,
) -> None:
    if requested_budget is not None and requested_budget < 0:
        raise CommerceError("INVALID_BUDGET", "Requested budget cannot be negative.", 422)
    try:
        restricted_allergens = effective_allergens(
            cart.additional_allergens or [],
            allergens or [],
        )
    except ValueError as error:
        raise CommerceError("INVALID_ALLERGEN", str(error), 422) from error
    cart.additional_allergens = restricted_allergens

    if requested_budget is not None:
        cart.requested_budget = (
            requested_budget
            if cart.requested_budget is None
            else min(cart.requested_budget, requested_budget)
        )


def add_to_cart(
    session: Session,
    user_id: uuid.UUID,
    dish_id: str,
    quantity: int = 1,
    allergens: list[str] | None = None,
    requested_budget: int | None = None,
    now: datetime | None = None,
) -> dict[str, object]:
    current = _now(now)
    profile = _profile(session, user_id)
    dish = session.get(Dish, dish_id)
    if dish is None:
        raise CommerceError("DISH_NOT_FOUND", f"Dish {dish_id} was not found.", 404)
    restaurant = session.get(Restaurant, dish.restaurant_id)
    if restaurant is None:
        raise CommerceError("RESTAURANT_NOT_FOUND", "Dish restaurant was not found.", 404)

    cart = _open_cart(session, user_id)
    existing_rows = _cart_items(session, cart)
    if existing_rows and existing_rows[0][2].id != restaurant.id:
        raise CommerceError(
            "CART_RESTAURANT_CONFLICT",
            f"Cart already contains items from {existing_rows[0][2].name}; clear it before choosing another restaurant.",
            409,
        )
    if profile.city and restaurant.city.casefold() != profile.city.casefold():
        raise CommerceError(
            "RESTAURANT_OUTSIDE_CITY",
            "Restaurant is outside the user's delivery city.",
            409,
        )

    try:
        restrictions = effective_allergens(cart.additional_allergens or [], allergens or [])
        check_diet(dish.id, profile.diet or "", dish.veg_type, dish.jain_friendly)
        check_allergens(
            dish.id,
            dish.allergens,
            effective_allergens(profile.allergens, restrictions),
            dish.veg_type,
        )
        check_restaurant_open(restaurant.is_open, restaurant.open_hours, current)
    except GuardrailViolation as error:
        raise CommerceError(error.code, error.message, 409) from error
    except ValueError as error:
        raise CommerceError("INVALID_ALLERGEN", str(error), 422) from error

    if quantity < 1 or quantity > 99:
        raise CommerceError("INVALID_QUANTITY", "Quantity must be between 1 and 99.", 422)
    cart.additional_allergens = restrictions
    if requested_budget is not None:
        if requested_budget < 0:
            raise CommerceError("INVALID_BUDGET", "Requested budget cannot be negative.", 422)
        cart.requested_budget = (
            requested_budget
            if cart.requested_budget is None
            else min(cart.requested_budget, requested_budget)
        )

    cart_item = session.scalar(
        select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id == dish.id)
    )
    if cart_item is None:
        cart_item = CartItem(cart_id=cart.id, dish_id=dish.id, quantity=quantity)
        session.add(cart_item)
    else:
        cart_item.quantity += quantity

    session.flush()
    rows = _cart_items(session, cart)
    _validate_rows(profile, cart, rows, current)
    _invalidate_confirmations(session, cart, current)
    cart.updated_at = current
    session.commit()
    return view_cart(session, user_id, now=current)


def update_cart_item(
    session: Session,
    user_id: uuid.UUID,
    dish_id: str,
    quantity: int,
    allergens: list[str] | None = None,
    requested_budget: int | None = None,
    now: datetime | None = None,
) -> dict[str, object]:
    current = _now(now)
    if quantity < 1 or quantity > 99:
        raise CommerceError("INVALID_QUANTITY", "Quantity must be between 1 and 99.", 422)

    profile = _profile(session, user_id)
    cart = _open_cart(session, user_id)
    cart_item = session.scalar(
        select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id == dish_id)
    )
    if cart_item is None:
        raise CommerceError(
            "CART_ITEM_NOT_FOUND",
            f"Dish {dish_id} is not in the open cart.",
            404,
        )

    try:
        _apply_cart_restrictions(cart, allergens, requested_budget)
        cart_item.quantity = quantity
        session.flush()
        _validate_rows(profile, cart, _cart_items(session, cart), current)
    except CommerceError:
        session.rollback()
        raise

    _invalidate_confirmations(session, cart, current)
    cart.updated_at = current
    session.commit()
    return view_cart(session, user_id, now=current)


def remove_from_cart(
    session: Session,
    user_id: uuid.UUID,
    dish_id: str,
    allergens: list[str] | None = None,
    requested_budget: int | None = None,
    now: datetime | None = None,
) -> dict[str, object]:
    current = _now(now)
    _profile(session, user_id)
    cart = _open_cart(session, user_id)
    cart_item = session.scalar(
        select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id == dish_id)
    )
    if cart_item is None:
        raise CommerceError(
            "CART_ITEM_NOT_FOUND",
            f"Dish {dish_id} is not in the open cart.",
            404,
        )

    try:
        _apply_cart_restrictions(cart, allergens, requested_budget)
        session.delete(cart_item)
    except CommerceError:
        session.rollback()
        raise
    _invalidate_confirmations(session, cart, current)
    cart.updated_at = current
    session.commit()
    return view_cart(session, user_id, now=current)


def view_cart(
    session: Session,
    user_id: uuid.UUID,
    now: datetime | None = None,
) -> dict[str, object]:
    current = _now(now)
    profile = _profile(session, user_id)
    cart = _open_cart(session, user_id)
    if cart in session.new:
        session.commit()
    rows = _cart_items(session, cart)
    total = _cart_total(rows)
    warning = _warning(total, cart, profile) if rows else None
    return {
        "cart_id": str(cart.id),
        "status": cart.status,
        "restaurant_id": rows[0][2].id if rows else None,
        "restaurant_name": rows[0][2].name if rows else None,
        "items": _response_items(rows, profile),
        "total": total,
        "additional_allergens": cart.additional_allergens or [],
        "requested_budget": cart.requested_budget,
        "profile_budget_warning": warning,
    }


def preview_order(
    session: Session,
    user_id: uuid.UUID,
    now: datetime | None = None,
) -> dict[str, object]:
    current = _now(now)
    profile = _profile(session, user_id)
    cart = _open_cart(session, user_id)
    rows = _cart_items(session, cart)
    restaurant, total, eta = _validate_rows(profile, cart, rows, current)
    if profile.address is None or not profile.address.strip():
        raise CommerceError(
            "PROFILE_ADDRESS_MISSING",
            "Set a delivery address in your profile before ordering.",
            409,
        )

    confirmation = Confirmation(
        user_id=user_id,
        cart_id=cart.id,
        cart_hash=_cart_hash(cart, rows, total),
        total=total,
        created_at=current,
        expires_at=current + CONFIRMATION_LIFETIME,
    )
    session.add(confirmation)
    session.commit()
    cart_view = view_cart(session, user_id, now=current)
    return {
        **cart_view,
        "address": profile.address,
        "eta_minutes": eta,
        "requires_extra_confirmation": total > EXTRA_CONFIRMATION_LIMIT,
        "confirmation_id": str(confirmation.id),
        "confirmation_expires_at": _utc(confirmation.expires_at),
        "restaurant_id": restaurant.id,
        "restaurant_name": restaurant.name,
    }


def place_order(
    session: Session,
    user_id: uuid.UUID,
    confirmation_id: str,
    extra_approved: bool = False,
    now: datetime | None = None,
) -> dict[str, object]:
    current = _now(now)
    try:
        confirmation_uuid = uuid.UUID(confirmation_id)
    except (ValueError, AttributeError) as error:
        raise CommerceError("INVALID_CONFIRMATION", "Confirmation id is invalid.", 422) from error

    confirmation = session.execute(
        select(Confirmation)
        .where(Confirmation.id == confirmation_uuid)
        .with_for_update()
    ).scalar_one_or_none()
    if confirmation is None or confirmation.user_id != user_id:
        raise CommerceError(
            "INVALID_CONFIRMATION",
            "Confirmation id is invalid for this user.",
            409,
        )
    if confirmation.used_at is not None:
        raise CommerceError(
            "CONFIRMATION_USED",
            "Confirmation id was already used or invalidated by a cart change.",
            409,
        )
    if _utc(confirmation.expires_at) <= current:
        raise CommerceError("CONFIRMATION_EXPIRED", "Confirmation id has expired.", 409)

    profile = _profile(session, user_id)
    cart = session.execute(
        select(Cart).where(Cart.id == confirmation.cart_id).with_for_update()
    ).scalar_one_or_none()
    if cart is None or cart.user_id != user_id or cart.status != "OPEN":
        raise CommerceError("CART_NOT_OPEN", "The confirmed cart is no longer open.", 409)
    rows = _cart_items(session, cart)
    restaurant, total, eta = _validate_rows(profile, cart, rows, current)
    if _cart_hash(cart, rows, total) != confirmation.cart_hash or total != confirmation.total:
        raise CommerceError(
            "CART_CHANGED",
            "Cart contents or total changed after preview; preview the updated cart again.",
            409,
        )
    if total > EXTRA_CONFIRMATION_LIMIT and not extra_approved:
        raise CommerceError(
            "EXTRA_CONFIRMATION_REQUIRED",
            "Order total exceeds ₹2,000; explicit second approval is required.",
            409,
        )
    if profile.address is None or not profile.address.strip():
        raise CommerceError("PROFILE_ADDRESS_MISSING", "Delivery address is required.", 409)

    order = Order(
        user_id=user_id,
        cart_id=cart.id,
        confirmation_id=confirmation.id,
        status="PLACED",
        total=total,
        delivery_address=profile.address,
        eta_minutes=eta,
        created_at=current,
        updated_at=current,
    )
    confirmation.used_at = current
    cart.status = "ORDERED"
    cart.updated_at = current
    session.add(order)
    session.flush()
    session.add(
        OrderEvent(
            order_id=order.id,
            status="PLACED",
            details="Order placed.",
            created_at=current,
        )
    )
    session.commit()
    return _order_response(session, order, profile)


def _order_response(session: Session, order: Order, profile: Profile) -> dict[str, object]:
    cart = session.get(Cart, order.cart_id)
    rows = _cart_items(session, cart) if cart else []
    restaurant = rows[0][2] if rows else None
    return {
        "order_id": str(order.id),
        "status": order.status,
        "total": order.total,
        "cart_id": str(order.cart_id),
        "restaurant_id": restaurant.id if restaurant else "",
        "restaurant_name": restaurant.name if restaurant else "",
        "items": _response_items(rows, profile),
        "address": order.delivery_address,
        "eta_minutes": order.eta_minutes,
        "created_at": _utc(order.created_at),
    }


def _sync_order_status(session: Session, order: Order, current: datetime) -> bool:
    if order.status in {"CANCELLED", "DELIVERED"}:
        return False

    try:
        current_index = ORDER_STATUSES.index(order.status)
    except ValueError as error:
        raise CommerceError(
            "INVALID_ORDER_STATUS",
            f"Order has an unknown status: {order.status}.",
            409,
        ) from error

    placed_at = _utc(order.created_at)
    elapsed = current - placed_at
    target_index = max(
        index
        for index, offset in enumerate(ORDER_STATUS_OFFSETS)
        if elapsed >= offset
    )
    if target_index <= current_index:
        return False

    for index in range(current_index + 1, target_index + 1):
        status = ORDER_STATUSES[index]
        session.add(
            OrderEvent(
                order_id=order.id,
                status=status,
                details=(
                    "Automatically advanced "
                    f"{int(ORDER_STATUS_OFFSETS[index].total_seconds())} seconds after placement."
                ),
                created_at=placed_at + ORDER_STATUS_OFFSETS[index],
            )
        )
    order.status = ORDER_STATUSES[target_index]
    order.updated_at = current
    return True


def track_order(
    session: Session,
    user_id: uuid.UUID,
    order_id: str,
    now: datetime | None = None,
) -> dict[str, object]:
    current = _now(now)
    order = _owned_order(session, user_id, order_id, lock=True)
    if _sync_order_status(session, order, current):
        session.commit()
    return _order_response(session, order, _profile(session, user_id))


def cancel_order(
    session: Session,
    user_id: uuid.UUID,
    order_id: str,
    now: datetime | None = None,
) -> dict[str, object]:
    current = _now(now)
    order = _owned_order(session, user_id, order_id, lock=True)
    if _sync_order_status(session, order, current):
        session.commit()
    if order.status in {"OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"}:
        raise CommerceError(
            "ORDER_NOT_CANCELLABLE",
            "Orders can only be cancelled before OUT_FOR_DELIVERY.",
            409,
        )
    order.status = "CANCELLED"
    order.updated_at = current
    session.add(
        OrderEvent(
            order_id=order.id,
            status="CANCELLED",
            details="Order cancelled.",
            created_at=current,
        )
    )
    session.commit()
    return _order_response(session, order, _profile(session, user_id))


def _owned_order(
    session: Session,
    user_id: uuid.UUID,
    order_id: str,
    lock: bool = False,
) -> Order:
    try:
        parsed_id = uuid.UUID(order_id)
    except (ValueError, AttributeError) as error:
        raise CommerceError("ORDER_NOT_FOUND", "Order was not found.", 404) from error
    statement = select(Order).where(Order.id == parsed_id, Order.user_id == user_id)
    if lock:
        statement = statement.with_for_update()
    order = session.scalar(statement)
    if order is None:
        raise CommerceError("ORDER_NOT_FOUND", "Order was not found.", 404)
    return order
