from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.allergens import normalize_allergens

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]


class Credentials(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).strip().lower()


class TokenResponse(BaseModel):
    token: str


class EvalTokenRequest(BaseModel):
    diet: Diet
    allergens: list[str] = Field(default_factory=list)
    city: str = Field(min_length=1, max_length=100)
    budget: int | None = Field(default=None, ge=0)

    @field_validator("allergens")
    @classmethod
    def normalize_profile_allergens(cls, values: list[str]) -> list[str]:
        return normalize_allergens(values)

    @field_validator("city")
    @classmethod
    def normalize_city(cls, value: str) -> str:
        return value.strip()


class ProfileUpdate(BaseModel):
    address: str = Field(min_length=1, max_length=500)
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    diet: Diet
    allergens: list[str] = Field(default_factory=list)
    city: str = Field(min_length=1, max_length=100)
    budget: int | None = Field(default=None, ge=0)

    @field_validator("allergens")
    @classmethod
    def normalize_profile_allergens(cls, values: list[str]) -> list[str]:
        return normalize_allergens(values)

    @field_validator("city")
    @classmethod
    def normalize_city(cls, value: str) -> str:
        return value.strip()

    @field_validator("address")
    @classmethod
    def normalize_address(cls, value: str) -> str:
        address = value.strip()
        if not address:
            raise ValueError("Address must not be blank")
        return address


class ProfileResponse(BaseModel):
    address: str | None
    lat: float | None
    lng: float | None
    diet: Diet | None
    allergens: list[str]
    city: str | None
    budget: int | None


class RestaurantSearchResponse(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    open_hours: str
    is_open: bool
    can_order: bool
    eta_minutes: int
    price_band: int
    lowest_safe_price: int | None = None


class MenuDishResponse(BaseModel):
    id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float
    eta_minutes: int


class MenuResponse(BaseModel):
    restaurant_id: str
    name: str
    city: str
    cuisine: str
    rating: float
    open_hours: str
    is_open: bool
    can_order: bool
    distance_km: float
    dishes: list[MenuDishResponse]


class AddCartItemRequest(BaseModel):
    dish_id: str = Field(min_length=1, max_length=10)
    quantity: int = Field(default=1, ge=1, le=99)
    allergens: list[str] = Field(default_factory=list)
    requested_budget: int | None = Field(default=None, ge=0)

    @field_validator("allergens")
    @classmethod
    def normalize_request_allergens(cls, values: list[str]) -> list[str]:
        return normalize_allergens(values)


class CartItemResponse(BaseModel):
    dish_id: str
    restaurant_id: str
    restaurant_name: str
    name: str
    quantity: int
    unit_price: int
    line_total: int
    veg_type: str
    allergens: list[str]
    prep_minutes: int
    eta_minutes: int


class CartResponse(BaseModel):
    cart_id: str
    status: str
    restaurant_id: str | None
    restaurant_name: str | None
    items: list[CartItemResponse]
    total: int
    additional_allergens: list[str]
    requested_budget: int | None
    profile_budget_warning: str | None = None


class PreviewOrderResponse(CartResponse):
    address: str
    eta_minutes: int
    requires_extra_confirmation: bool
    confirmation_id: str
    confirmation_expires_at: datetime


class PlaceOrderRequest(BaseModel):
    confirmation_id: str = Field(min_length=1, max_length=36)
    extra_approved: bool = False


class OrderResponse(BaseModel):
    order_id: str
    status: str
    total: int
    cart_id: str
    restaurant_id: str
    restaurant_name: str
    items: list[CartItemResponse]
    address: str | None
    eta_minutes: int | None
    created_at: datetime


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    chat_id: str | None = Field(default=None, min_length=1, max_length=100)

    @field_validator("message")
    @classmethod
    def normalize_chat_message(cls, value: str) -> str:
        message = value.strip()
        if not message:
            raise ValueError("Message must not be blank")
        return message
