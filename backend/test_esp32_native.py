"""Automated verification script for ESP32 Native Integration.

Tests:
1. Customer ID Verification:
   - Missing X-Customer-ID -> 401 {"status": "error", "logged": False, "message": "Invalid Customer ID"}
   - Invalid X-Customer-ID -> 401 {"status": "error", "logged": False, "message": "Invalid Customer ID"}
   - Valid X-Customer-ID -> Accepted
2. Nutrition RAG & Database Persistence:
   - Exact Anuvaad INDB lookup & scaling for Palak Paneer (250g)
   - LLM fallback estimation for uncatalogued food
   - Persistence in Swasthya DB (Meal, MealItem with input_source="esp32")
3. Status Endpoint (/api/esp32/status):
   - Returns customer_id, latest_meal, and history list
4. End-to-end HTTP Request with Raw JPEG stream:
   - Validates 20x4 LCD compact JSON format
"""

import io
import json
import os
import sys

import django
from PIL import Image, ImageDraw, ImageFont

# Setup Django environment
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")
django.setup()

from django.conf import settings
if "testserver" not in settings.ALLOWED_HOSTS:
    settings.ALLOWED_HOSTS.append("testserver")

from django.contrib.auth import get_user_model
from django.test import Client
from rest_framework_simplejwt.tokens import RefreshToken

from apps.esp32.services import compress_image, log_esp32_meal
from apps.meals.models import Meal, MealItem
from apps.nutrition.models import Food

User = get_user_model()


def create_sample_jpeg() -> bytes:
    """Generate a valid sample JPEG image in memory with a plate and digital scale readout."""
    img = Image.new("RGB", (640, 480), color=(240, 240, 240))
    draw = ImageDraw.Draw(img)
    # Draw plate
    draw.ellipse([120, 80, 520, 400], fill=(255, 255, 255), outline=(200, 200, 200), width=4)
    # Draw food (green palak paneer representation)
    draw.ellipse([180, 140, 460, 340], fill=(34, 139, 34))
    # Draw digital scale LCD
    draw.rectangle([220, 20, 420, 70], fill=(50, 70, 50), outline=(20, 30, 20), width=2)
    # Scale reading: 250 g
    draw.text((250, 30), "250 g", fill=(180, 255, 180))

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def run_tests():
    print("=" * 60)
    print(" SWASTHYA NATIVE ESP32 INTEGRATION TEST SUITE")
    print("=" * 60)

    # 1. Fetch test user
    user = User.objects.first()
    assert user is not None, "No user found in database!"
    if not user.customer_id:
        from apps.accounts.models import generate_customer_id
        user.customer_id = generate_customer_id()
        user.save()
    print(f"Test User: {user.email} | Customer ID: {user.customer_id}")

    client = Client()
    jpeg_bytes = create_sample_jpeg()
    print(f"Sample JPEG generated ({len(jpeg_bytes)} bytes)")

    # ---------------------------------------------------------
    # TEST 1: Missing X-Customer-ID Header -> Expect 401
    # ---------------------------------------------------------
    print("\n[TEST 1] Missing X-Customer-ID Header...")
    resp = client.post(
        "/api/esp32/log-meal",
        data=jpeg_bytes,
        content_type="image/jpeg",
    )
    assert resp.status_code == 401, f"Expected 401, got {resp.status_code}"
    data = resp.json()
    assert data["status"] == "error", f"Expected status error, got {data}"
    assert data["logged"] is False
    assert data["message"] == "Invalid Customer ID"
    print(" PASS: 401 returned with exact error message.")

    # ---------------------------------------------------------
    # TEST 2: Invalid X-Customer-ID Header -> Expect 401
    # ---------------------------------------------------------
    print("\n[TEST 2] Invalid X-Customer-ID Header...")
    resp = client.post(
        "/api/esp32/log-meal",
        data=jpeg_bytes,
        content_type="image/jpeg",
        HTTP_X_CUSTOMER_ID="INVALID-ID-99999",
    )
    assert resp.status_code == 401, f"Expected 401, got {resp.status_code}"
    data = resp.json()
    assert data["status"] == "error"
    assert data["logged"] is False
    assert data["message"] == "Invalid Customer ID"
    print(" PASS: 401 returned for non-existent customer.")

    # ---------------------------------------------------------
    # TEST 3: Direct RAG Nutrition & Persistence Check
    # ---------------------------------------------------------
    print("\n[TEST 3] RAG Nutrition Lookup & Swasthya DB Logging...")
    initial_meal_count = Meal.objects.filter(user=user).count()

    # Log 250g of Palak Paneer (ASC215 in Anuvaad INDB)
    rag_result = log_esp32_meal(user, "Palak Paneer", 250.0)
    print("RAG Result:", json.dumps(rag_result, indent=2))

    assert rag_result["status"] == "success"
    assert rag_result["logged"] is True
    assert rag_result["weight_g"] == 250
    assert rag_result["cal"] == 194  # Exact Anuvaad INDB calculation
    assert rag_result["pro"] == 10.1
    assert rag_result["carb"] == 11.1
    assert rag_result["fat"] == 11.9
    assert rag_result["message"] == "Meal Logged!"
    assert rag_result["nutrition_source"] == "INDB"

    # Verify Swasthya Database Meal Persistence
    new_meal_count = Meal.objects.filter(user=user).count()
    assert new_meal_count == initial_meal_count + 1, "Meal count did not increment in database!"

    latest_item = MealItem.objects.filter(meal__user=user, input_source="esp32").order_by("-id").first()
    assert latest_item is not None, "MealItem with input_source=esp32 was not found!"
    assert latest_item.food.food_code == "ASC215"
    assert float(latest_item.quantity) == 250.0
    print(f" PASS: Meal persisted to Swasthya DB (Meal ID {latest_item.meal_id}, Item ID {latest_item.id})")

    # ---------------------------------------------------------
    # TEST 4: Fallback LLM Nutrition Estimation for Uncatalogued Food
    # ---------------------------------------------------------
    print("\n[TEST 4] Fallback Nutrition Estimation for Custom Dish...")
    custom_result = log_esp32_meal(user, "Matcha Chia Bowl", 150.0)
    assert custom_result["status"] == "success"
    assert custom_result["logged"] is True
    assert custom_result["weight_g"] == 150
    assert custom_result["cal"] > 0
    assert custom_result["nutrition_source"] in ("web_search", "llm_fallback", "INDB")
    print(f" PASS: Custom dish logged successfully ({custom_result['dish']}, {custom_result['cal']} kcal).")

    # ---------------------------------------------------------
    # TEST 5: Status Endpoint (/api/esp32/status)
    # ---------------------------------------------------------
    print("\n[TEST 5] Checking GET /api/esp32/status...")
    refresh = RefreshToken.for_user(user)
    access_token = str(refresh.access_token)

    status_resp = client.get(
        "/api/esp32/status",
        HTTP_AUTHORIZATION=f"Bearer {access_token}",
    )
    assert status_resp.status_code == 200, f"Expected 200, got {status_resp.status_code}"
    status_data = status_resp.json()

    assert status_data["customer_id"] == user.customer_id
    assert status_data["latest_meal"] is not None
    assert len(status_data["history"]) >= 2
    latest = status_data["latest_meal"]
    print("Latest Meal from Status API:", json.dumps(latest, indent=2))
    assert latest["cal"] > 0
    assert "micros" in latest
    print(f" PASS: Status API returned customer_id {status_data['customer_id']} and {len(status_data['history'])} history records.")

    # ---------------------------------------------------------
    # TEST 6: Pillow Image Compression Verification
    # ---------------------------------------------------------
    print("\n[TEST 6] Verifying Pillow Image Compression (max 512x512, JPEG q75)...")
    large_img = Image.new("RGB", (2048, 1536), color=(100, 150, 200))
    large_buf = io.BytesIO()
    large_img.save(large_buf, format="JPEG", quality=95)
    large_bytes = large_buf.getvalue()

    compressed = compress_image(large_bytes)
    comp_img = Image.open(io.BytesIO(compressed))
    assert comp_img.width <= 512 and comp_img.height <= 512, f"Image dimensions {comp_img.size} exceed 512x512"
    assert len(compressed) < len(large_bytes), f"Compressed size {len(compressed)} not smaller than original {len(large_bytes)}"
    print(f" PASS: Resized from (2048, 1536) -> {comp_img.size}, bytes from {len(large_bytes)} -> {len(compressed)}")

    # ---------------------------------------------------------
    # TEST 7: 20x4 LCD Compact Response Schema Verification
    # ---------------------------------------------------------
    print("\n[TEST 7] Verifying 20x4 LCD Compact Response Schema...")
    required_keys = ["status", "logged", "dish", "weight_g", "cal", "pro", "carb", "fat", "message"]
    for key in required_keys:
        assert key in rag_result, f"Missing required LCD key: {key}"
    assert len(rag_result["message"]) <= 20, f"Message '{rag_result['message']}' exceeds 20 characters for LCD display!"
    assert len(rag_result["dish"]) <= 20, f"Dish name '{rag_result['dish']}' exceeds 20 characters for LCD line 1!"
    print(" PASS: 20x4 LCD compact schema validated 100%.")

    # ---------------------------------------------------------
    # TEST 8: Full HTTP POST /api/esp32/log-meal Endpoint Verification
    # ---------------------------------------------------------
    print("\n[TEST 8] Full HTTP POST /api/esp32/log-meal with Valid X-Customer-ID...")
    from unittest.mock import patch

    # 8a: Empty weight test
    with patch("apps.esp32.views.extract_food_and_weight_from_image", return_value=("", 0.0)):
        empty_resp = client.post(
            "/api/esp32/log-meal",
            data=jpeg_bytes,
            content_type="image/jpeg",
            HTTP_X_CUSTOMER_ID=user.customer_id,
        )
        assert empty_resp.status_code == 200
        empty_json = empty_resp.json()
        assert empty_json["status"] == "error"
        assert empty_json["logged"] is False
        assert empty_json["message"] in ("Empty/Zero weight", "No food detected", "Zero weight")
        print(f" PASS: Empty scale returned '{empty_json['message']}' without logging.")

    # 8b: Valid food detection test (Banana, 244g)
    with patch("apps.esp32.views.extract_food_and_weight_from_image", return_value=("Banana", 244.0)):
        food_resp = client.post(
            "/api/esp32/log-meal",
            data=jpeg_bytes,
            content_type="image/jpeg",
            HTTP_X_CUSTOMER_ID=user.customer_id,
        )
        assert food_resp.status_code == 200
        food_json = food_resp.json()
        print("Full HTTP API Response:", json.dumps(food_json, indent=2))
        assert food_json["status"] == "success"
        assert food_json["logged"] is True
        assert food_json["dish"] == "Banana"
        assert food_json["weight_g"] == 244
        assert food_json["cal"] > 0
        assert food_json["nutrition_source"] in ("web_search", "llm_fallback")
        assert food_json["message"] == "Meal Logged!"
        print(f" PASS: HTTP POST successfully processed image and logged meal: {food_json['dish']}, {food_json['weight_g']}g, {food_json['cal']} kcal ({food_json['nutrition_source']}).")

    print("\n" + "=" * 60)
    print(" ALL TESTS PASSED SUCCESSFULLY! ")
    print("=" * 60)


if __name__ == "__main__":
    run_tests()
