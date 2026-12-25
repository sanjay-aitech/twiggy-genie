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
