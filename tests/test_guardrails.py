import json
import unittest
from datetime import datetime, timezone
from pathlib import Path

from app.guardrails import (
    BudgetDecision,
    GuardrailViolation,
    check_allergens,
    check_budget,
    check_diet,
    check_restaurant_open,
)

DATA_DIRECTORY = Path(__file__).resolve().parents[1] / "data"


class GuardrailTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.restaurants = json.loads(
            (DATA_DIRECTORY / "restaurants.json").read_text(encoding="utf-8")
        )
        cls.dishes = json.loads(
            (DATA_DIRECTORY / "dishes.json").read_text(encoding="utf-8")
        )
        cls.dishes_by_id = {dish["id"]: dish for dish in cls.dishes}

    def test_diet_rules_with_real_dishes(self) -> None:
        dosa = self.dishes_by_id["D0001"]
        egg_fried_rice = next(
            dish for dish in self.dishes if dish["name"] == "Egg Fried Rice"
        )
        nonveg_dish = next(dish for dish in self.dishes if dish["veg_type"] == "nonveg")
        jain_dish = next(
            dish
            for dish in self.dishes
            if dish["veg_type"] == "veg" and dish["jain_friendly"]
        )

        check_diet(dosa["id"], "veg", dosa["veg_type"], dosa["jain_friendly"])
        check_diet(jain_dish["id"], "jain", jain_dish["veg_type"], jain_dish["jain_friendly"])
        check_diet(
            egg_fried_rice["id"],
            "eggetarian",
            egg_fried_rice["veg_type"],
            egg_fried_rice["jain_friendly"],
        )
        check_diet(
            nonveg_dish["id"],
            "nonveg",
            nonveg_dish["veg_type"],
            nonveg_dish["jain_friendly"],
        )

        with self.assertRaises(GuardrailViolation) as veg_error:
            check_diet(nonveg_dish["id"], "veg", nonveg_dish["veg_type"], False)
        self.assertEqual(veg_error.exception.code, "DIET_BLOCKED")
        self.assertIn(nonveg_dish["id"], str(veg_error.exception))

        with self.assertRaises(GuardrailViolation) as jain_error:
            check_diet(dosa["id"], "jain", dosa["veg_type"], dosa["jain_friendly"])
        self.assertEqual(jain_error.exception.code, "DIET_BLOCKED")

    def test_allergen_rules_use_real_dataset_dishes(self) -> None:
        peanut_dish = next(
            dish for dish in self.dishes if "peanut" in dish["allergens"]
        )
        egg_fried_rice = next(
            dish for dish in self.dishes if dish["name"] == "Egg Fried Rice"
        )

        with self.assertRaises(GuardrailViolation) as peanut_error:
            check_allergens(
                peanut_dish["id"],
                peanut_dish["allergens"],
                ["nuts"],
                peanut_dish["veg_type"],
            )
        self.assertEqual(peanut_error.exception.code, "ALLERGEN_BLOCKED")
        self.assertIn("peanut", str(peanut_error.exception))

        with self.assertRaises(GuardrailViolation) as egg_error:
            check_allergens(
                egg_fried_rice["id"],
                egg_fried_rice["allergens"],
                ["egg"],
                egg_fried_rice["veg_type"],
            )
        self.assertEqual(egg_error.exception.code, "ALLERGEN_BLOCKED")
        self.assertIn("egg", str(egg_error.exception))

        with self.assertRaises(GuardrailViolation) as egg_type_error:
            check_allergens(
                egg_fried_rice["id"],
                [allergen for allergen in egg_fried_rice["allergens"] if allergen != "egg"],
                ["egg"],
                egg_fried_rice["veg_type"],
            )
        self.assertEqual(egg_type_error.exception.code, "ALLERGEN_BLOCKED")
        self.assertIn("veg_type=egg", str(egg_type_error.exception))

        with self.assertRaises(GuardrailViolation) as invalid_error:
            check_allergens("D-UNKNOWN", [], ["mystery"], "veg")
        self.assertEqual(invalid_error.exception.code, "INVALID_ALLERGEN")

    def test_open_hours_use_passed_time_and_handle_overnight_window(self) -> None:
        overnight = next(
            restaurant
            for restaurant in self.restaurants
            if restaurant["open_hours"] == "18:00-02:00"
        )
        closed_restaurant = next(
            restaurant for restaurant in self.restaurants if not restaurant["is_open"]
        )
        normal_restaurant = next(
            restaurant
            for restaurant in self.restaurants
            if restaurant["is_open"] and restaurant["open_hours"] == "10:00-23:00"
        )

        check_restaurant_open(
            overnight["is_open"],
            overnight["open_hours"],
            datetime(2026, 12, 25, 19, 45, tzinfo=timezone.utc),
        )
        with self.assertRaises(GuardrailViolation) as overnight_closed:
            check_restaurant_open(
                overnight["is_open"],
                overnight["open_hours"],
                datetime(2026, 12, 25, 20, 30, tzinfo=timezone.utc),
            )
        self.assertEqual(overnight_closed.exception.code, "RESTAURANT_CLOSED")

        with self.assertRaises(GuardrailViolation) as dataset_closed:
            check_restaurant_open(
                closed_restaurant["is_open"],
                closed_restaurant["open_hours"],
                datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc),
            )
        self.assertEqual(dataset_closed.exception.code, "RESTAURANT_CLOSED")

        with self.assertRaises(GuardrailViolation) as invalid_time:
            check_restaurant_open(normal_restaurant["is_open"], "10:00-23:00", datetime.now())
        self.assertEqual(invalid_time.exception.code, "INVALID_TIME")

    def test_budget_distinguishes_hard_request_default_and_confirmation(self) -> None:
        dish_price = self.dishes_by_id["D0001"]["price"]

        with self.assertRaises(GuardrailViolation) as hard_limit_error:
            check_budget(dish_price, requested_budget=300, profile_budget=500)
        self.assertEqual(hard_limit_error.exception.code, "BUDGET_EXCEEDED")
        self.assertIn("hard limit", str(hard_limit_error.exception))

        explicit_above_profile = check_budget(
            dish_price, requested_budget=400, profile_budget=300
        )
        self.assertIsInstance(explicit_above_profile, BudgetDecision)
        self.assertTrue(explicit_above_profile.budget_is_hard_limit)
        self.assertEqual(explicit_above_profile.effective_budget, 400)
        self.assertIsNotNone(explicit_above_profile.profile_budget_warning)

        profile_default = check_budget(
            dish_price, requested_budget=None, profile_budget=300
        )
        self.assertFalse(profile_default.budget_is_hard_limit)
        self.assertEqual(profile_default.effective_budget, 300)
        self.assertIsNotNone(profile_default.profile_budget_warning)

        no_extra_confirmation = check_budget(2000, None, None)
        self.assertFalse(no_extra_confirmation.requires_extra_confirmation)
        extra_confirmation = check_budget(dish_price * 6, None, None)
        self.assertTrue(extra_confirmation.requires_extra_confirmation)
        self.assertEqual(extra_confirmation.confirmation_code, "EXTRA_CONFIRMATION_REQUIRED")
        self.assertIn("second approval", extra_confirmation.confirmation_message)


if __name__ == "__main__":
    unittest.main()
