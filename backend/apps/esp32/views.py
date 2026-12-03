import base64
import logging

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.parsers import BaseParser, FormParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.meals.models import MealItem
from .services import extract_food_and_weight_from_image, log_esp32_meal

logger = logging.getLogger(__name__)
User = get_user_model()


class RawImageParser(BaseParser):
    """Permits streaming raw binary image bytes (e.g. Content-Type: image/jpeg)."""
    media_type = "*/*"

    def parse(self, stream, media_type=None, parser_context=None):
        return stream.read()


class ESP32LogMealView(APIView):
    """Headless ingestion endpoint for ESP32-CAM Smart Scale.

    Authenticates using the X-Customer-ID header.
    Accepts raw binary JPEG, multipart/form-data, or base64.
    Returns a compact 20x4 LCD-ready JSON payload.
    """
    authentication_classes = []
    permission_classes = [AllowAny]
    parser_classes = [RawImageParser, MultiPartParser, FormParser]

    def post(self, request, *args, **kwargs):
        # 1. Verify X-Customer-ID Header
        customer_id = (
            request.headers.get("X-Customer-ID")
            or request.headers.get("X-CUSTOMER-ID")
            or request.META.get("HTTP_X_CUSTOMER_ID")
            or ""
        ).strip()

        if not customer_id:
            logger.warning("ESP32 upload missing X-Customer-ID header")
            return Response(
                {"status": "error", "logged": False, "message": "Invalid Customer ID"},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        # Lookup customer by customer_id or email
        customer = (
            User.objects.filter(customer_id=customer_id).first()
            or User.objects.filter(email__iexact=customer_id).first()
        )

        if not customer:
            logger.warning("ESP32 upload invalid Customer ID: %s", customer_id)
            return Response(
                {"status": "error", "logged": False, "message": "Invalid Customer ID"},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        # 2. Extract image bytes
        image_bytes = None
        if isinstance(request.data, (bytes, bytearray)) and len(request.data) > 0:
            image_bytes = bytes(request.data)
        elif request.FILES.get("image"):
            image_bytes = request.FILES["image"].read()
        elif hasattr(request, "body") and len(request.body) > 0:
            image_bytes = request.body
        elif isinstance(request.data, dict) and request.data.get("image"):
            raw_b64 = str(request.data["image"])
            if "," in raw_b64:
                raw_b64 = raw_b64.split(",", 1)[1]
            try:
                image_bytes = base64.b64decode(raw_b64)
            except Exception:
                pass

        if not image_bytes:
            return Response(
                {"status": "error", "logged": False, "message": "No image sent"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # 3. Vision Extraction (OpenRouter GPT-4o-mini strict JSON mode)
        try:
            dish_name, weight_grams = extract_food_and_weight_from_image(image_bytes)
        except Exception as exc:
            logger.exception("Vision extraction failed")
            print(f"[ESP32 ERROR] Vision extraction failed: {exc}", flush=True)
            err_str = str(exc).lower()
            if "402" in err_str or "credit" in err_str or "budget" in err_str:
                error_msg = "No API Credits"
            elif "429" in err_str or "rate" in err_str:
                error_msg = "Rate Limited"
            elif "timeout" in err_str:
                error_msg = "Vision Timeout"
            elif "image" in err_str:
                error_msg = "Bad Image Data"
            else:
                error_msg = "Vision AI error"

            return Response(
                {
                    "status": "error",
                    "logged": False,
                    "dish": "Unknown",
                    "weight_g": 0,
                    "cal": 0,
                    "pro": 0.0,
                    "carb": 0.0,
                    "fat": 0.0,
                    "message": error_msg[:20],
                },
                status=status.HTTP_200_OK,
            )

        if not dish_name:
            print("[ESP32 INGESTION] Rejected: No food detected in frame.", flush=True)
            return Response(
                {
                    "status": "error",
                    "logged": False,
                    "dish": "Empty",
                    "weight_g": 0,
                    "cal": 0,
                    "pro": 0.0,
                    "carb": 0.0,
                    "fat": 0.0,
                    "message": "No food detected",
                },
                status=status.HTTP_200_OK,
            )

        if weight_grams <= 0:
            print(f"[ESP32 INGESTION] Weight not readable for '{dish_name}'; defaulting portion to 150g.", flush=True)
            weight_grams = 150.0

        # 4. RAG Nutrition Lookup & Database Persistence
        try:
            result = log_esp32_meal(customer, dish_name, weight_grams)
            return Response(result, status=status.HTTP_200_OK)
        except Exception as exc:
            logger.exception("Meal logging failed")
            print(f"[ESP32 ERROR] Meal logging failed: {exc}", flush=True)
            return Response(
                {
                    "status": "error",
                    "logged": False,
                    "dish": dish_name[:20],
                    "weight_g": int(weight_grams),
                    "cal": 0,
                    "pro": 0.0,
                    "carb": 0.0,
                    "fat": 0.0,
                    "message": "Logging failed",
                },
                status=status.HTTP_200_OK,
            )


class ESP32StatusView(APIView):
    """Status endpoint for the logged-in user's Smart Scale dashboard.

    Returns the user's customer_id, latest scanned meal, and recent scan history.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, *args, **kwargs):
        user = request.user

        # Fetch recent ESP32 / Scale meal items
        items = (
            MealItem.objects.filter(meal__user=user, input_source__in=["esp32", "scale"])
            .select_related("meal", "food", "user_food")
            .order_by("-meal__timestamp")[:20]
        )

        history = []
        for item in items:
            dish = (
                item.user_food.name if item.user_food
                else (item.food.food_name if item.food else "Meal")
            )
            short_dish = dish.split("(")[0].strip() or dish
            snap = item.nutrition_snapshot or {}
            source = (
                item.user_food.nutrition_source if item.user_food
                else (snap.get("nutrition_source") or "INDB")
            )

            history.append({
                "id": item.id,
                "meal_id": item.meal_id,
                "dish": short_dish,
                "full_dish": dish,
                "weight_g": int(round(float(item.quantity or 0))),
                "cal": int(round(float(snap.get("energy_kcal") or 0))),
                "pro": round(float(snap.get("protein_g") or 0), 1),
                "carb": round(float(snap.get("carb_g") or 0), 1),
                "fat": round(float(snap.get("fat_g") or 0), 1),
                "nutrition_source": source,
                "micros": {
                    "calcium_mg": round(float(snap.get("calcium_mg") or 0), 1),
                    "iron_mg": round(float(snap.get("iron_mg") or 0), 2),
                    "potassium_mg": round(float(snap.get("potassium_mg") or 0), 1),
                    "sodium_mg": round(float(snap.get("sodium_mg") or 0), 1),
                    "vitc_mg": round(float(snap.get("vitc_mg") or 0), 1),
                },
                "timestamp": item.meal.timestamp.isoformat(),
                "status": "success",
                "logged": True,
                "message": "Meal Logged!",
            })

        latest_meal = history[0] if history else None

        return Response({
            "customer_id": user.customer_id,
            "user_name": user.name,
            "latest_meal": latest_meal,
            "history": history,
        })
