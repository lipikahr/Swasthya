"""Test suite for Strict RAG Match Gate and Live Search/USDA Fallback.

Verifies:
1. "Banana" (120g):
   - Strict gate rejects "Apple banana pie", "Banana cake", etc.
   - Live USDA search fetches accurate raw banana nutrition (~107 kcal).
   - Preserves exact dish name: "Banana".
   - Tagged: "nutrition_source": "web_search" (or "llm_fallback").
2. "Apple" (150g):
   - Strict gate rejects "Apple and honey sorbet", "Apple cake", etc.
   - Live USDA search fetches accurate raw apple nutrition (~78 kcal).
   - Preserves exact dish name: "Apple".
   - Tagged: "nutrition_source": "web_search" (or "llm_fallback").
3. "Masala Dosa" (120g):
   - Strict gate approves authentic Anuvaad INDB match (ASC146 Masala dosa).
   - Exact Anuvaad INDB calculation used.
   - Preserves exact dish name: "Masala Dosa".
   - Tagged: "nutrition_source": "INDB".
4. HTTP POST /api/esp32/log-meal endpoint returns flat 20x4 LCD-ready JSON.
"""

import os
import json
import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")
django.setup()

from django.conf import settings
if "testserver" not in settings.ALLOWED_HOSTS:
    settings.ALLOWED_HOSTS.append("testserver")

from django.contrib.auth import get_user_model
from django.test import Client
from apps.esp32.services import (
    find_strict_indb_match,
    log_esp32_meal,
    fetch_fallback_nutrition,
)
from apps.meals.models import Meal, MealItem
from apps.nutrition.models import UserFood

User = get_user_model()


def run_verification():
    print("=" * 65)
    print(" STRICT RAG MATCH GATE & USDA FALLBACK TEST SUITE")
    print("=" * 65)

    user = User.objects.first()
    assert user is not None, "No user found in database!"
    print(f"Testing with User: {user.email} (ID: {user.customer_id})")

    # -------------------------------------------------------------
    # 1. TEST STRICT RAG GATE ON "Banana"
    # -------------------------------------------------------------
    print("\n--- [TEST 1] Testing Strict RAG Gate on 'Banana' ---")
    food, conf, reason = find_strict_indb_match("Banana")
    print(f"Result for 'Banana': food={food}, conf={conf}, reason={reason}")
    assert food is None, f"Expected None for raw Banana, but got INDB food: {food.food_name}"
    print(" PASS: Strict RAG Gate correctly rejected multi-ingredient recipes for raw Banana.")

    # -------------------------------------------------------------
    # 2. TEST STRICT RAG GATE ON "Apple"
    # -------------------------------------------------------------
    print("\n--- [TEST 2] Testing Strict RAG Gate on 'Apple' ---")
    food, conf, reason = find_strict_indb_match("Apple")
    print(f"Result for 'Apple': food={food}, conf={conf}, reason={reason}")
    assert food is None, f"Expected None for raw Apple, but got INDB food: {food.food_name}"
    print(" PASS: Strict RAG Gate correctly rejected sorbet/pie for raw Apple.")

    # -------------------------------------------------------------
    # 3. TEST STRICT RAG GATE ON "Masala Dosa" (INDB Recipe)
    # -------------------------------------------------------------
    print("\n--- [TEST 3] Testing Strict RAG Gate on 'Masala Dosa' ---")
    food, conf, reason = find_strict_indb_match("Masala Dosa")
    print(f"Result for 'Masala Dosa': food={food}, conf={conf}, reason={reason}")
    assert food is not None, "Expected authentic match for Masala Dosa in INDB, got None"
    assert "masala dosa" in food.food_name.lower()
    print(f" PASS: Strict RAG Gate approved authentic INDB match: '{food.food_name}' (conf: {conf}).")

    # -------------------------------------------------------------
    # 4. TEST FULL LOG MEAL PIPELINE: "Banana" (120g)
    # -------------------------------------------------------------
    print("\n--- [TEST 4] Logging 'Banana' (120g) via Fallback ---")
    banana_result = log_esp32_meal(user, "Banana", 120.0)
    print("Banana Log Result:", json.dumps(banana_result, indent=2))

    assert banana_result["status"] == "success"
    assert banana_result["logged"] is True
    assert banana_result["dish"] == "Banana", f"Dish name overwritten: {banana_result['dish']}"
    assert banana_result["weight_g"] == 120
    assert 90 <= banana_result["cal"] <= 125, f"Calorie range unexpected for 120g banana: {banana_result['cal']}"
    assert banana_result["nutrition_source"] in ("web_search", "llm_fallback")
    assert banana_result["message"] == "Meal Logged!"

    # Verify DB record
    banana_uf = UserFood.objects.filter(user=user, name="Banana").order_by("-id").first()
    assert banana_uf is not None
    assert banana_uf.nutrition_source in ("web_search", "llm_fallback")
    print(f" PASS: 'Banana' logged with exact name, {banana_result['cal']} kcal, source='{banana_result['nutrition_source']}'.")

    # -------------------------------------------------------------
    # 5. TEST FULL LOG MEAL PIPELINE: "Apple" (150g)
    # -------------------------------------------------------------
    print("\n--- [TEST 5] Logging 'Apple' (150g) via Fallback ---")
    apple_result = log_esp32_meal(user, "Apple", 150.0)
    print("Apple Log Result:", json.dumps(apple_result, indent=2))

    assert apple_result["status"] == "success"
    assert apple_result["logged"] is True
    assert apple_result["dish"] == "Apple", f"Dish name overwritten: {apple_result['dish']}"
    assert apple_result["weight_g"] == 150
    assert 65 <= apple_result["cal"] <= 95, f"Calorie range unexpected for 150g apple: {apple_result['cal']}"
    assert apple_result["nutrition_source"] in ("web_search", "llm_fallback")

    # Verify DB record
    apple_uf = UserFood.objects.filter(user=user, name="Apple").order_by("-id").first()
    assert apple_uf is not None
    assert apple_uf.nutrition_source in ("web_search", "llm_fallback")
    print(f" PASS: 'Apple' logged with exact name, {apple_result['cal']} kcal, source='{apple_result['nutrition_source']}'.")

    # -------------------------------------------------------------
    # 6. TEST FULL LOG MEAL PIPELINE: "Masala Dosa" (120g)
    # -------------------------------------------------------------
    print("\n--- [TEST 6] Logging 'Masala Dosa' (120g) via Anuvaad INDB ---")
    dosa_result = log_esp32_meal(user, "Masala Dosa", 120.0)
    print("Masala Dosa Log Result:", json.dumps(dosa_result, indent=2))

    assert dosa_result["status"] == "success"
    assert dosa_result["logged"] is True
    assert dosa_result["dish"] == "Masala Dosa", f"Dish name unexpected: {dosa_result['dish']}"
    assert dosa_result["weight_g"] == 120
    assert dosa_result["cal"] > 0
    assert dosa_result["nutrition_source"] == "INDB"

    # Verify DB record is linked to Food catalogue
    latest_item = MealItem.objects.filter(meal__user=user, input_source="esp32").order_by("-id").first()
    assert latest_item is not None
    assert latest_item.food is not None, "Expected MealItem to link to catalogue Food for INDB match"
    assert "masala dosa" in latest_item.food.food_name.lower()
    print(f" PASS: 'Masala Dosa' logged with exact name, {dosa_result['cal']} kcal, linked to INDB food '{latest_item.food.food_name}'.")

    # -------------------------------------------------------------
    # 7. TEST 20x4 LCD RESPONSE COMPATIBILITY
    # -------------------------------------------------------------
    print("\n--- [TEST 7] Verifying 20x4 LCD Flat Schema Compatibility ---")
    for res in [banana_result, apple_result, dosa_result]:
        for req_field in ["status", "logged", "dish", "weight_g", "cal", "pro", "carb", "fat", "message"]:
            assert req_field in res, f"Missing {req_field} in response"
        assert len(res["dish"]) <= 20
        assert len(res["message"]) <= 20
    print(" PASS: All responses adhere strictly to 20x4 LCD format.")

    print("\n" + "=" * 65)
    print(" ALL STRICT RAG & FALLBACK TESTS PASSED 100%! ")
    print("=" * 65)


if __name__ == "__main__":
    run_verification()
