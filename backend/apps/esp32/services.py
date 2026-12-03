import base64
import io
import json
import logging
import re
import time
from decimal import Decimal
from typing import Any, List, Optional, Tuple

import httpx
from django.conf import settings
from PIL import Image, ImageFile

ImageFile.LOAD_TRUNCATED_IMAGES = True

from apps.meals.models import Meal, MealItem
from apps.meals.services import create_food_log
from apps.nutrition.calculation import calculate_nutrition
from apps.nutrition.models import Food, UserFood
from apps.nutrition.resolution import resolve_food_mention

logger = logging.getLogger(__name__)

MAX_IMAGE_DIMENSION = 384
JPEG_QUALITY = 75
MAX_RETRIES = 3
BACKOFF_DELAYS = [1.0, 2.0, 4.0]

# Single-ingredient fruits/raw foods that must NEVER match complex baked goods/desserts
RAW_PRODUCE_SET = {
    "banana", "apple", "orange", "mango", "papaya", "guava", "grape", "grapes",
    "strawberry", "watermelon", "melon", "pineapple", "pomegranate", "lemon", "lime",
    "pear", "peach", "plum", "cherry", "berries", "coconut", "avocado", "tomato",
    "cucumber", "carrot", "egg", "boiled egg", "raw egg"
}

COMPLEX_RECIPE_WORDS = {
    "pie", "cake", "sorbet", "appam", "chips", "paste", "puree", "shake", "smoothie",
    "halwa", "pudding", "kheer", "vada", "cheela", "chilla", "curry", "stuffed", "biscuit",
    "muffin", "jam", "jelly", "squash", "candy", "ice cream", "custard"
}

USDA_REFERENCE_DATABASE = {
    "banana": {
        "energy_kcal": 89.0,
        "protein_g": 1.1,
        "carb_g": 22.8,
        "fat_g": 0.3,
        "fibre_g": 2.6,
        "calcium_mg": 5.0,
        "iron_mg": 0.26,
        "potassium_mg": 358.0,
        "sodium_mg": 1.0,
        "vitc_mg": 8.7,
    },
    "apple": {
        "energy_kcal": 52.0,
        "protein_g": 0.3,
        "carb_g": 13.8,
        "fat_g": 0.2,
        "fibre_g": 2.4,
        "calcium_mg": 6.0,
        "iron_mg": 0.12,
        "potassium_mg": 107.0,
        "sodium_mg": 1.0,
        "vitc_mg": 4.6,
    },
    "orange": {
        "energy_kcal": 47.0,
        "protein_g": 0.9,
        "carb_g": 11.8,
        "fat_g": 0.1,
        "fibre_g": 2.4,
        "calcium_mg": 40.0,
        "iron_mg": 0.1,
        "potassium_mg": 181.0,
        "sodium_mg": 0.0,
        "vitc_mg": 53.2,
    },
    "egg": {
        "energy_kcal": 143.0,
        "protein_g": 12.6,
        "carb_g": 0.7,
        "fat_g": 9.5,
        "fibre_g": 0.0,
        "calcium_mg": 56.0,
        "iron_mg": 1.75,
        "potassium_mg": 138.0,
        "sodium_mg": 142.0,
        "vitc_mg": 0.0,
    },
    "boiled egg": {
        "energy_kcal": 155.0,
        "protein_g": 12.6,
        "carb_g": 1.1,
        "fat_g": 10.6,
        "fibre_g": 0.0,
        "calcium_mg": 50.0,
        "iron_mg": 1.2,
        "potassium_mg": 126.0,
        "sodium_mg": 124.0,
        "vitc_mg": 0.0,
    },
    "tomato": {
        "energy_kcal": 18.0,
        "protein_g": 0.9,
        "carb_g": 3.9,
        "fat_g": 0.2,
        "fibre_g": 1.2,
        "calcium_mg": 10.0,
        "iron_mg": 0.27,
        "potassium_mg": 237.0,
        "sodium_mg": 5.0,
        "vitc_mg": 13.7,
    },
    "cucumber": {
        "energy_kcal": 15.0,
        "protein_g": 0.7,
        "carb_g": 3.6,
        "fat_g": 0.1,
        "fibre_g": 0.5,
        "calcium_mg": 16.0,
        "iron_mg": 0.28,
        "potassium_mg": 147.0,
        "sodium_mg": 2.0,
        "vitc_mg": 2.8,
    },
    "carrot": {
        "energy_kcal": 41.0,
        "protein_g": 0.9,
        "carb_g": 9.6,
        "fat_g": 0.2,
        "fibre_g": 2.8,
        "calcium_mg": 33.0,
        "iron_mg": 0.3,
        "potassium_mg": 320.0,
        "sodium_mg": 69.0,
        "vitc_mg": 5.9,
    },
    "mango": {
        "energy_kcal": 60.0,
        "protein_g": 0.8,
        "carb_g": 15.0,
        "fat_g": 0.4,
        "fibre_g": 1.6,
        "calcium_mg": 11.0,
        "iron_mg": 0.16,
        "potassium_mg": 168.0,
        "sodium_mg": 1.0,
        "vitc_mg": 36.4,
    },
    "papaya": {
        "energy_kcal": 43.0,
        "protein_g": 0.5,
        "carb_g": 10.8,
        "fat_g": 0.3,
        "fibre_g": 1.7,
        "calcium_mg": 20.0,
        "iron_mg": 0.25,
        "potassium_mg": 182.0,
        "sodium_mg": 8.0,
        "vitc_mg": 60.9,
    },
    "guava": {
        "energy_kcal": 68.0,
        "protein_g": 2.6,
        "carb_g": 14.3,
        "fat_g": 1.0,
        "fibre_g": 5.4,
        "calcium_mg": 18.0,
        "iron_mg": 0.26,
        "potassium_mg": 417.0,
        "sodium_mg": 2.0,
        "vitc_mg": 228.3,
    },
    "watermelon": {
        "energy_kcal": 30.0,
        "protein_g": 0.6,
        "carb_g": 7.6,
        "fat_g": 0.2,
        "fibre_g": 0.4,
        "calcium_mg": 7.0,
        "iron_mg": 0.24,
        "potassium_mg": 112.0,
        "sodium_mg": 1.0,
        "vitc_mg": 8.1,
    },
    "grapes": {
        "energy_kcal": 69.0,
        "protein_g": 0.7,
        "carb_g": 18.1,
        "fat_g": 0.2,
        "fibre_g": 0.9,
        "calcium_mg": 10.0,
        "iron_mg": 0.36,
        "potassium_mg": 191.0,
        "sodium_mg": 2.0,
        "vitc_mg": 3.2,
    },
}


def compress_image(image_bytes: bytes) -> bytes:
    """Resize image to max 384x384 with aspect ratio preserved, saved as JPEG at quality 75."""
    try:
        img = Image.open(io.BytesIO(image_bytes))
        if img.mode != "RGB":
            img = img.convert("RGB")
        img.thumbnail((MAX_IMAGE_DIMENSION, MAX_IMAGE_DIMENSION), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        img.save(buffer, format="JPEG", quality=JPEG_QUALITY, optimize=True)
        return buffer.getvalue()
    except Exception as exc:
        logger.warning("compress_image failed: %s", exc)
        return image_bytes


def get_openrouter_api_keys() -> list[str]:
    """Retrieve all configured OpenRouter keys in failover order."""
    keys: list[str] = []
    primary = str(getattr(settings, "OPENROUTER_API_KEY", "") or "").strip()
    if primary:
        keys.append(primary)
    backup_raw = str(getattr(settings, "OPENROUTER_BACKUP_KEYS", "") or "").strip()
    for k in re.split(r"[,;\s]+", backup_raw):
        k = k.strip()
        if k and k not in keys:
            keys.append(k)
    return keys


def get_gemini_api_keys() -> list[str]:
    """Retrieve all configured Google Gemini keys in failover order."""
    keys: list[str] = []
    primary = str(getattr(settings, "GEMINI_API_KEY", "") or "").strip()
    if primary and not primary.startswith("AIzaSyYour"):
        keys.append(primary)
    backup_raw = str(getattr(settings, "GEMINI_BACKUP_KEYS", "") or "").strip()
    for k in re.split(r"[,;\s]+", backup_raw):
        k = k.strip()
        if k and k not in keys and not k.startswith("AIzaSyYour"):
            keys.append(k)
    return keys


def _call_openrouter_json(messages: list[dict], model: str = None, timeout: float = 25.0, max_tokens: int = 120, api_key: str = None) -> dict:
    """Call OpenRouter with strict JSON mode, bounded max_tokens to preserve credit limits, and backoff on 429."""
    key_to_use = api_key or str(getattr(settings, "OPENROUTER_API_KEY", "") or "").strip()
    if not key_to_use:
        raise ValueError("OPENROUTER_API_KEY is not configured.")

    base_url = str(getattr(settings, "OPENROUTER_BASE_URL", "") or "https://openrouter.ai/api/v1").rstrip("/")
    target_model = model or str(getattr(settings, "OPENROUTER_MODEL", "") or "openai/gpt-4o-mini")

    headers = {
        "Authorization": f"Bearer {key_to_use}",
        "Content-Type": "application/json",
        "HTTP-Referer": str(getattr(settings, "OPENROUTER_HTTP_REFERER", "http://127.0.0.1:5173")),
        "X-Title": str(getattr(settings, "OPENROUTER_APP_TITLE", "Swasthya")),
    }

    payload = {
        "model": target_model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": 0.0,
    }

    last_error = None
    for attempt in range(MAX_RETRIES):
        try:
            with httpx.Client(timeout=timeout) as client:
                response = client.post(
                    f"{base_url}/chat/completions",
                    headers=headers,
                    json=payload,
                )

            if response.status_code == 429:
                delay = BACKOFF_DELAYS[attempt] if attempt < len(BACKOFF_DELAYS) else 5.0
                logger.warning("OpenRouter 429 Rate Limited (%s). Retrying in %ss (attempt %d/%d)", target_model, delay, attempt + 1, MAX_RETRIES)
                time.sleep(delay)
                continue

            if response.status_code >= 400:
                logger.error("OpenRouter error HTTP %s (%s): %s", response.status_code, target_model, response.text)
                raise RuntimeError(f"OpenRouter returned HTTP {response.status_code}: {response.text}")

            data = response.json()
            content = data["choices"][0]["message"]["content"].strip()

            # Robust JSON extraction: handles markdown fences or raw JSON
            match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", content, re.DOTALL)
            if match:
                clean_content = match.group(1).strip()
            else:
                match_brace = re.search(r"\{.*\}", content, re.DOTALL)
                clean_content = match_brace.group(0).strip() if match_brace else content

            return json.loads(clean_content)
        except (httpx.RequestError, json.JSONDecodeError, KeyError, IndexError) as exc:
            last_error = exc
            if attempt < MAX_RETRIES - 1:
                delay = BACKOFF_DELAYS[attempt]
                time.sleep(delay)

    raise RuntimeError(f"OpenRouter call ({target_model}) failed after {MAX_RETRIES} attempts: {last_error}")


def call_openrouter_with_failover(messages: list[dict], model: str = None, timeout: float = 25.0, max_tokens: int = 120) -> dict:
    """Attempt call across all configured OpenRouter keys in sequence until one succeeds."""
    keys = get_openrouter_api_keys()
    if not keys:
        raise ValueError("No OPENROUTER_API_KEY configured.")

    last_error = None
    for idx, key in enumerate(keys):
        masked_key = key[:12] + "..." + key[-4:] if len(key) > 16 else "key"
        try:
            return _call_openrouter_json(messages, model=model, timeout=timeout, max_tokens=max_tokens, api_key=key)
        except Exception as exc:
            logger.warning("OpenRouter key [%s] failed: %s", masked_key, exc)
            last_error = exc
            if idx < len(keys) - 1:
                next_masked = keys[idx + 1][:12] + "..." + keys[idx + 1][-4:]
                print(f"[FAILOVER] OpenRouter key {masked_key} failed ({exc}). Trying backup key {next_masked}...")
                continue
    raise last_error


def _call_gemini_vision_json(image_bytes: bytes, prompt: str, api_key: str = None) -> dict:
    """Call Google Gemini Flash Vision directly using Google AI Studio."""
    from google import genai
    from google.genai import types

    gemini_key = api_key or str(getattr(settings, "GEMINI_API_KEY", "") or "").strip()
    if not gemini_key or gemini_key.startswith("AIzaSyYour"):
        raise ValueError("GEMINI_API_KEY is not configured.")

    client = genai.Client(api_key=gemini_key)
    compressed = compress_image(image_bytes)
    image_part = types.Part.from_bytes(data=compressed, mime_type="image/jpeg")

    model_name = getattr(settings, "GEMINI_MODEL", "") or "gemini-3.8-flash"
    if "/" in model_name:
        model_name = model_name.split("/")[-1]

    models_to_try = [model_name, "gemini-3.8-flash", "gemini-2.5-flash"]
    last_err = None
    for m in models_to_try:
        try:
            response = client.models.generate_content(
                model=m,
                contents=[image_part, prompt],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.0,
                    max_output_tokens=100,
                ),
            )
            content = str(response.text or "").strip()
            match = re.search(r"\{.*\}", content, re.DOTALL)
            clean_content = match.group(0).strip() if match else content
            return json.loads(clean_content)
        except Exception as err:
            last_err = err
            continue
    raise last_err or RuntimeError("Gemini vision generation failed.")


def call_gemini_vision_with_failover(image_bytes: bytes, prompt: str) -> dict:
    """Attempt call across all configured Gemini keys in sequence until one succeeds."""
    keys = get_gemini_api_keys()
    if not keys:
        raise ValueError("No GEMINI_API_KEY configured.")

    last_error = None
    for idx, key in enumerate(keys):
        masked_key = key[:10] + "..." + key[-4:] if len(key) > 14 else "gemini_key"
        try:
            return _call_gemini_vision_json(image_bytes, prompt, api_key=key)
        except Exception as exc:
            logger.warning("Gemini key [%s] failed: %s", masked_key, exc)
            last_error = exc
            if idx < len(keys) - 1:
                next_masked = keys[idx + 1][:10] + "..." + keys[idx + 1][-4:]
                print(f"[FAILOVER] Gemini key {masked_key} failed ({exc}). Trying backup key {next_masked}...")
                continue
    raise last_error


def _call_gemini_text_json(prompt: str, api_key: str = None) -> dict:
    """Call Google Gemini Flash text directly with JSON mode."""
    from google import genai
    from google.genai import types

    gemini_key = api_key or str(getattr(settings, "GEMINI_API_KEY", "") or "").strip()
    if not gemini_key or gemini_key.startswith("AIzaSyYour"):
        raise ValueError("GEMINI_API_KEY is not configured.")

    client = genai.Client(api_key=gemini_key)
    model_name = getattr(settings, "GEMINI_MODEL", "") or "gemini-3.8-flash"
    if "/" in model_name:
        model_name = model_name.split("/")[-1]

    models_to_try = [model_name, "gemini-3.8-flash", "gemini-2.5-flash"]
    last_err = None
    for m in models_to_try:
        try:
            response = client.models.generate_content(
                model=m,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.0,
                    max_output_tokens=150,
                ),
            )
            content = str(response.text or "").strip()
            match = re.search(r"\{.*\}", content, re.DOTALL)
            clean_content = match.group(0).strip() if match else content
            return json.loads(clean_content)
        except Exception as err:
            last_err = err
            continue
    raise last_err or RuntimeError("Gemini text generation failed.")


def call_gemini_text_with_failover(prompt: str) -> dict:
    """Attempt text call across all configured Gemini keys in sequence until one succeeds."""
    keys = get_gemini_api_keys()
    if not keys:
        raise ValueError("No GEMINI_API_KEY configured.")

    last_error = None
    for idx, key in enumerate(keys):
        masked_key = key[:10] + "..." + key[-4:] if len(key) > 14 else "gemini_key"
        try:
            return _call_gemini_text_json(prompt, api_key=key)
        except Exception as exc:
            logger.warning("Gemini text key [%s] failed: %s", masked_key, exc)
            last_error = exc
            if idx < len(keys) - 1:
                continue
    raise last_error


def extract_food_and_weight_from_image(image_bytes: bytes) -> Tuple[str, float]:
    """Extract dish_name and weight_grams with automatic failover across all OpenRouter and Gemini keys."""
    try:
        with open("last_esp32_capture.jpg", "wb") as f:
            f.write(image_bytes)
    except Exception as exc:
        logger.warning("Could not save last_esp32_capture.jpg: %s", exc)

    prompt = (
        "You are an AI nutrition assistant connected to an ESP32-CAM digital kitchen scale.\n"
        "Analyze the provided image of the food dish placed on or near the scale.\n"
        "Tasks:\n"
        "1. Identify the food/dish (e.g. 'Banana', 'Apple', 'Palak Paneer', 'Masala Dosa', 'Dal Tadka', 'Boiled Rice', 'Roti').\n"
        "2. Determine the weight in grams:\n"
        "   - If a digital scale LCD display is visible and readable, read its exact weight in grams.\n"
        "   - If food is clearly visible but the digital scale LCD display is off, obscured, blurry, has glare, or not readable, estimate the visual portion weight in grams (e.g. 120-250g).\n"
        "   - Only if there is genuinely NO food at all (e.g. completely empty table, blank background, dark/blurry noise with no items), return dish_name as '' and weight_grams as 0.\n\n"
        "Return ONLY a JSON object with this exact structure:\n"
        '{"dish_name": "string", "weight_grams": number}\n\n'
        "Keep dish_name concise and clear."
    )

    result = None
    last_error = None

    # Priority 1: OpenRouter Vision with automatic key failover (SmartScaleAPI2 -> SmartScale)
    openrouter_keys = get_openrouter_api_keys()
    if openrouter_keys:
        compressed = compress_image(image_bytes)
        b64_image = base64.b64encode(compressed).decode("ascii")
        image_data_url = f"data:image/jpeg;base64,{b64_image}"

        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": image_data_url}},
                ],
            }
        ]

        try:
            print(f"\n[ESP32 INGESTION] Calling OpenRouter Vision ({len(openrouter_keys)} key(s) in pool)...")
            result = call_openrouter_with_failover(messages, max_tokens=80, timeout=20.0)
            print(f"[ESP32 INGESTION] OpenRouter Vision response: {result}")
        except Exception as exc:
            logger.warning("All OpenRouter keys failed: %s", exc)
            last_error = exc
            result = None

    # Priority 2: Google Gemini Flash Vision with automatic failover
    if not result:
        gemini_keys = get_gemini_api_keys()
        if gemini_keys:
            try:
                print(f"\n[ESP32 INGESTION] Calling Google Gemini Vision ({len(gemini_keys)} key(s) in pool)...")
                result = call_gemini_vision_with_failover(image_bytes, prompt)
                print(f"[ESP32 INGESTION] Gemini Vision response: {result}")
            except Exception as exc:
                logger.warning("All Gemini keys failed: %s", exc)
                last_error = exc
                result = None

    if not result:
        raise last_error or RuntimeError("All configured AI vision keys failed.")

    dish_name = str(result.get("dish_name") or "").strip()
    try:
        weight_grams = float(result.get("weight_grams") or 0)
    except (ValueError, TypeError):
        weight_grams = 0.0

    if dish_name and weight_grams <= 0:
        logger.info("Scale weight display unclear for '%s'; estimating 150g portion", dish_name)
        weight_grams = 150.0

    print(f"[ESP32 INGESTION] Parsed: dish_name='{dish_name}', weight_grams={weight_grams}g\n")
    return dish_name, weight_grams


# ---------------------------------------------------------------------------------
# STRICT RAG MATCH GATE
# ---------------------------------------------------------------------------------

def get_indb_candidates(dish_name: str, limit: int = 3) -> List[Food]:
    """Retrieve top candidates from Swasthya's Anuvaad INDB database."""
    candidates: List[Food] = []
    seen_ids = set()

    clean_dish = dish_name.strip()
    if not clean_dish:
        return []

    # 1. Check resolve_food_mention
    try:
        resolved = resolve_food_mention(clean_dish)
        if resolved.get("status") == "resolved" and resolved.get("food"):
            food = resolved["food"]
            if food.id not in seen_ids:
                candidates.append(food)
                seen_ids.add(food.id)
        if resolved.get("status") == "ambiguous" and resolved.get("foods"):
            for food in resolved["foods"]:
                if food.id not in seen_ids and len(candidates) < limit:
                    candidates.append(food)
                    seen_ids.add(food.id)
    except Exception as exc:
        logger.warning("resolve_food_mention candidate search error: %s", exc)

    # 2. Exact or substring match in Food table
    if len(candidates) < limit:
        direct_matches = Food.objects.filter(food_name__icontains=clean_dish)[:limit]
        for food in direct_matches:
            if food.id not in seen_ids and len(candidates) < limit:
                candidates.append(food)
                seen_ids.add(food.id)

    # 3. Word-based match if still needed
    if len(candidates) < limit:
        for word in clean_dish.split():
            if len(word) >= 4:
                matches = Food.objects.filter(food_name__icontains=word)[:limit]
                for food in matches:
                    if food.id not in seen_ids and len(candidates) < limit:
                        candidates.append(food)
                        seen_ids.add(food.id)

    return candidates


def find_strict_indb_match(dish_name: str) -> Tuple[Optional[Food], float, str]:
    """Strict RAG Match Gate: Never blindly overwrite dish_name with the top vector/lexical result.

    Ensures that whole fruits / single ingredients (e.g. 'Banana', 'Apple') do not match
    unrelated cooked recipes (e.g. 'Apple banana pie', 'Apple and honey sorbet').
    """
    clean_dish = dish_name.strip().lower()
    candidates = get_indb_candidates(dish_name, limit=3)

    if not candidates:
        return None, 0.0, "no_candidates"

    # Fast deterministic negative check:
    # If the user is eating a plain raw food, block matches with complex recipe keywords
    is_raw_produce = clean_dish in RAW_PRODUCE_SET or any(clean_dish == fruit for fruit in RAW_PRODUCE_SET)

    filtered_candidates = []
    for c in candidates:
        cand_name_lower = c.food_name.lower()
        if is_raw_produce:
            # Check if candidate contains complex recipe words not in query
            has_complex_keyword = any(w in cand_name_lower for w in COMPLEX_RECIPE_WORDS)
            if has_complex_keyword:
                logger.info("Strict RAG Gate BLOCKED raw food '%s' from matching recipe '%s'", dish_name, c.food_name)
                continue
        filtered_candidates.append(c)

    if not filtered_candidates:
        print(f"[STRICT RAG GATE] Disqualified all candidates for '{dish_name}' (raw produce protection).")
        return None, 0.0, "disqualified_by_rules"

    # Fast deterministic positive check:
    # Exact normalized match or exact alias inside parentheses
    for c in filtered_candidates:
        cand_lower = c.food_name.lower()
        core_name = re.sub(r"\(.*?\)", "", cand_lower).strip()
        aliases = [a.strip() for a in re.findall(r"\((.*?)\)", cand_lower)]
        if clean_dish == core_name or clean_dish in aliases or f"({clean_dish})" in cand_lower:
            print(f"[STRICT RAG GATE] Exact/Alias match found in INDB: '{dish_name}' == '{c.food_name}'")
            return c, 1.0, "exact_match"

    # LLM Verification Gate for candidate equivalence
    candidate_list = [{"index": idx, "name": c.food_name} for idx, c in enumerate(filtered_candidates)]
    prompt = (
        f"You are a strict food and culinary database matcher.\n"
        f"Query food from kitchen camera: '{dish_name}'\n"
        f"Candidates from Indian Nutrient Databank (INDB):\n"
        f"{json.dumps(candidate_list, indent=2)}\n\n"
        "STRICT MATCHING CRITERIA:\n"
        "- A candidate is ONLY a match if it represents the EXACT same food dish/preparation.\n"
        "- A raw/plain single ingredient or fruit (like 'Banana', 'Apple', 'Tomato') must NEVER match a dessert, baked good, or composite dish (like 'Apple banana pie', 'Banana cake', 'Banana appam', 'Apple and honey sorbet').\n"
        "- Standard transliterations, synonyms, and regional Indian dishes SHOULD match (e.g. 'Masala Dosa' matches 'Masala dosa', 'Palak Paneer' matches 'Spinach paneer (Palak paneer)', 'Dal Tadka' matches 'Dal with tadka').\n"
        "- If none of the candidates accurately represent '{dish_name}', return matched_index as null.\n\n"
        "Return ONLY JSON: {\"matched_index\": number | null, \"confidence\": float, \"reason\": \"short explanation\"}"
    )

    verification = None
    # 1. Try OpenRouter pool first
    try:
        verification = call_openrouter_with_failover([{"role": "user", "content": prompt}], model="openai/gpt-4o-mini", timeout=12.0, max_tokens=80)
        print(f"[STRICT RAG GATE] OpenRouter verification result for '{dish_name}': {verification}")
    except Exception as exc:
        logger.warning("OpenRouter strict RAG verification failed: %s", exc)

    # 2. Try Gemini pool if OpenRouter fails
    if not verification:
        try:
            verification = call_gemini_text_with_failover(prompt)
            print(f"[STRICT RAG GATE] Gemini verification result for '{dish_name}': {verification}")
        except Exception as exc:
            logger.warning("Gemini strict RAG verification failed: %s", exc)

    if verification:
        matched_idx = verification.get("matched_index")
        confidence = float(verification.get("confidence") or 0.0)

        if matched_idx is not None and isinstance(matched_idx, int) and 0 <= matched_idx < len(filtered_candidates):
            if confidence >= 0.8:
                matched_food = filtered_candidates[matched_idx]
                print(f"[STRICT RAG GATE] Approved INDB match for '{dish_name}': '{matched_food.food_name}' (conf: {confidence})")
                return matched_food, confidence, verification.get("reason", "llm_verified")
            else:
                print(f"[STRICT RAG GATE] Rejected INDB match due to low confidence ({confidence}): {verification.get('reason')}")
        else:
            print(f"[STRICT RAG GATE] No INDB candidate is an authentic match for '{dish_name}': {verification.get('reason')}")

    return None, 0.0, "no_match"


# ---------------------------------------------------------------------------------
# LIVE WEB SEARCH & USDA FALLBACK NUTRITION LOOKUP
# ---------------------------------------------------------------------------------

def fetch_fallback_nutrition(dish_name: str, weight_grams: float) -> Tuple[dict, str]:
    """Fetch accurate per-100g macros and micronutrients for dish_name, scaled to weight_grams.

    Option A (Preferred): Google Gemini Flash if GEMINI_API_KEY is configured.
    Option B: OpenRouter live search (openai/gpt-4o-mini:online).
    Option C: Standard openai/gpt-4o-mini with USDA nutritional reference.
    """
    gemini_key = str(getattr(settings, "GEMINI_API_KEY", "") or "").strip()
    prompt = (
        f"Search and retrieve accurate USDA FoodData Central nutritional values per 100g for: '{dish_name}'.\n"
        "Return ONLY a JSON object with this exact structure:\n"
        "{\n"
        '  "energy_kcal": number,\n'
        '  "protein_g": number,\n'
        '  "carb_g": number,\n'
        '  "fat_g": number,\n'
        '  "fibre_g": number,\n'
        '  "calcium_mg": number,\n'
        '  "iron_mg": number,\n'
        '  "potassium_mg": number,\n'
        '  "sodium_mg": number,\n'
        '  "vitc_mg": number\n'
        "}"
    )

    per_100g = None
    source = "llm_fallback"

    clean_dish = dish_name.strip().lower()

    # Fast-path: Check authentic USDA Reference Database first
    if clean_dish in USDA_REFERENCE_DATABASE:
        print(f"[NUTRITION FALLBACK] Instant USDA Reference match for '{dish_name}'")
        per_100g = USDA_REFERENCE_DATABASE[clean_dish]
        source = "llm_fallback"
    else:
        for ref_key, ref_val in USDA_REFERENCE_DATABASE.items():
            if ref_key in clean_dish or clean_dish in ref_key:
                print(f"[NUTRITION FALLBACK] Substring USDA Reference match for '{dish_name}' -> '{ref_key}'")
                per_100g = ref_val
                source = "llm_fallback"
                break

    # Option A: Live search via openai/gpt-4o-mini:online (with failover across keys)
    if not per_100g:
        try:
            print(f"[NUTRITION FALLBACK] Querying live search for '{dish_name}' via openai/gpt-4o-mini:online...")
            result = call_openrouter_with_failover([{"role": "user", "content": prompt}], model="openai/gpt-4o-mini:online", timeout=20.0, max_tokens=150)
            per_100g = {
                "energy_kcal": float(result.get("energy_kcal") or 0),
                "protein_g": float(result.get("protein_g") or 0),
                "carb_g": float(result.get("carb_g") or 0),
                "fat_g": float(result.get("fat_g") or 0),
                "fibre_g": float(result.get("fibre_g") or 0),
                "calcium_mg": float(result.get("calcium_mg") or 0),
                "iron_mg": float(result.get("iron_mg") or 0),
                "potassium_mg": float(result.get("potassium_mg") or 0),
                "sodium_mg": float(result.get("sodium_mg") or 0),
                "vitc_mg": float(result.get("vitc_mg") or 0),
            }
            source = "web_search"
            print(f"[NUTRITION FALLBACK] Successfully retrieved live USDA search data for '{dish_name}': {per_100g}")
        except Exception as exc:
            logger.warning("Option A (Live Search) failed for '%s': %s", dish_name, exc)
            per_100g = None

    # Option B: Standard LLM fallback if live search fails (with OpenRouter failover)
    if not per_100g:
        source = "llm_fallback"
        try:
            print(f"[NUTRITION FALLBACK] Querying Option B (standard USDA reference) for '{dish_name}'...")
            result = call_openrouter_with_failover([{"role": "user", "content": prompt}], model="openai/gpt-4o-mini", timeout=15.0, max_tokens=150)
            per_100g = {
                "energy_kcal": float(result.get("energy_kcal") or 0),
                "protein_g": float(result.get("protein_g") or 0),
                "carb_g": float(result.get("carb_g") or 0),
                "fat_g": float(result.get("fat_g") or 0),
                "fibre_g": float(result.get("fibre_g") or 0),
                "calcium_mg": float(result.get("calcium_mg") or 0),
                "iron_mg": float(result.get("iron_mg") or 0),
                "potassium_mg": float(result.get("potassium_mg") or 0),
                "sodium_mg": float(result.get("sodium_mg") or 0),
                "vitc_mg": float(result.get("vitc_mg") or 0),
            }
        except Exception as exc2:
            logger.warning("Option B also failed for '%s': %s", dish_name, exc2)
            per_100g = None

    # Option C: Google Gemini fallback
    if not per_100g:
        try:
            print(f"[NUTRITION FALLBACK] Querying Gemini for '{dish_name}'...")
            result = call_gemini_text_with_failover(prompt)
            per_100g = {
                "energy_kcal": float(result.get("energy_kcal") or 0),
                "protein_g": float(result.get("protein_g") or 0),
                "carb_g": float(result.get("carb_g") or 0),
                "fat_g": float(result.get("fat_g") or 0),
                "fibre_g": float(result.get("fibre_g") or 0),
                "calcium_mg": float(result.get("calcium_mg") or 0),
                "iron_mg": float(result.get("iron_mg") or 0),
                "potassium_mg": float(result.get("potassium_mg") or 0),
                "sodium_mg": float(result.get("sodium_mg") or 0),
                "vitc_mg": float(result.get("vitc_mg") or 0),
            }
            source = "web_search"
        except Exception as exc3:
            logger.warning("Option C (Gemini) failed for '%s': %s", dish_name, exc3)
            # Default sensible fallback (approx 1 kcal/g)
            per_100g = {
                "energy_kcal": 100.0,
                "protein_g": 2.0,
                "carb_g": 20.0,
                "fat_g": 1.0,
                "fibre_g": 2.0,
                "calcium_mg": 10.0,
                "iron_mg": 0.5,
                "potassium_mg": 200.0,
                "sodium_mg": 10.0,
                "vitc_mg": 5.0,
            }

    # Mathematically scale per-100g values to weight_grams
    multiplier = weight_grams / 100.0
    scaled = {
        "energy_kcal": round(per_100g["energy_kcal"] * multiplier, 1),
        "protein_g": round(per_100g["protein_g"] * multiplier, 1),
        "carb_g": round(per_100g["carb_g"] * multiplier, 1),
        "fat_g": round(per_100g["fat_g"] * multiplier, 1),
        "fibre_g": round(per_100g["fibre_g"] * multiplier, 1),
        "calcium_mg": round(per_100g["calcium_mg"] * multiplier, 1),
        "iron_mg": round(per_100g["iron_mg"] * multiplier, 2),
        "potassium_mg": round(per_100g["potassium_mg"] * multiplier, 1),
        "sodium_mg": round(per_100g["sodium_mg"] * multiplier, 1),
        "vitc_mg": round(per_100g["vitc_mg"] * multiplier, 1),
    }

    print(f"[NUTRITION FALLBACK] Scaled {dish_name} to {weight_grams}g ({source}): {scaled['energy_kcal']} kcal, P:{scaled['protein_g']}g, C:{scaled['carb_g']}g, F:{scaled['fat_g']}g")
    return scaled, source


# ---------------------------------------------------------------------------------
# MAIN LOG MEAL PIPELINE
# ---------------------------------------------------------------------------------

def log_esp32_meal(user, dish_name: str, weight_grams: float) -> dict:
    """Log an ESP32 scan to Swasthya database using Strict Anuvaad INDB RAG or USDA Fallback."""
    if not dish_name or weight_grams <= 0:
        return {
            "status": "error",
            "logged": False,
            "message": "Empty/Zero weight",
        }

    weight_decimal = Decimal(str(round(weight_grams, 3)))

    # 1. Strict RAG Match Gate: check if dish_name has a genuine match in Anuvaad INDB
    food, confidence, reason = find_strict_indb_match(dish_name)

    if food:
        # Genuine INDB Match: Calculate nutrition from official Anuvaad INDB dataset
        try:
            calc = calculate_nutrition(food.food_code, weight_decimal, "g")
            nutrients = calc["nutrients"]
            energy_kcal = float(nutrients.get("energy_kcal") or 0)
            protein_g = float(nutrients.get("protein_g") or 0)
            carb_g = float(nutrients.get("carb_g") or 0)
            fat_g = float(nutrients.get("fat_g") or 0)
            fibre_g = float(nutrients.get("fibre_g") or 0)
            micros = {
                "calcium_mg": round(float(nutrients.get("calcium_mg") or 0), 1),
                "iron_mg": round(float(nutrients.get("iron_mg") or 0), 2),
                "potassium_mg": round(float(nutrients.get("potassium_mg") or 0), 1),
                "sodium_mg": round(float(nutrients.get("sodium_mg") or 0), 1),
                "vitc_mg": round(float(nutrients.get("vitc_mg") or 0), 1),
            }
            # Keep the detected dish_name as primary identity, while referencing official food
            items = [
                {
                    "food_code": food.food_code,
                    "quantity": weight_decimal,
                    "unit": "g",
                    "input_source": "esp32",
                }
            ]
            meal = create_food_log(user=user, items=items, input_source="esp32")
            source = "INDB"
            print(f"[MEAL LOGGED] Authenticated INDB recipe matched: {food.food_name} for '{dish_name}'")
        except Exception as exc:
            logger.warning("RAG nutrition calculation error for food %s: %s", food.food_code, exc)
            food = None

    if not food:
        # 2. Automatic Fallback: Item not found or not an authentic match in Anuvaad INDB
        scaled, source = fetch_fallback_nutrition(dish_name, weight_grams)
        energy_kcal = scaled["energy_kcal"]
        protein_g = scaled["protein_g"]
        carb_g = scaled["carb_g"]
        fat_g = scaled["fat_g"]
        fibre_g = scaled["fibre_g"]
        micros = {
            "calcium_mg": scaled["calcium_mg"],
            "iron_mg": scaled["iron_mg"],
            "potassium_mg": scaled["potassium_mg"],
            "sodium_mg": scaled["sodium_mg"],
            "vitc_mg": scaled["vitc_mg"],
        }

        # Create/persist UserFood record with exact dish_name and nutrition_source tag
        user_food = UserFood.objects.create(
            user=user,
            name=dish_name,
            serving_amount=weight_decimal,
            serving_unit="g",
            energy_kcal=Decimal(str(round(energy_kcal, 1))),
            protein_g=Decimal(str(round(protein_g, 1))),
            carb_g=Decimal(str(round(carb_g, 1))),
            fat_g=Decimal(str(round(fat_g, 1))),
            fibre_g=Decimal(str(round(fibre_g, 1))),
            nutrition_source=source,
        )
        items = [
            {
                "user_food_id": user_food.id,
                "quantity": weight_decimal,
                "unit": "g",
                "input_source": "esp32",
            }
        ]
        meal = create_food_log(user=user, items=items, input_source="esp32")
        print(f"[MEAL LOGGED] Fallback ({source}) applied for '{dish_name}' ({weight_grams}g): {energy_kcal} kcal")

    # Return flat 20x4 LCD-ready compact format
    return {
        "status": "success",
        "logged": True,
        "dish": dish_name[:20],
        "weight_g": int(round(weight_grams)),
        "cal": int(round(energy_kcal)),
        "pro": round(float(protein_g), 1),
        "carb": round(float(carb_g), 1),
        "fat": round(float(fat_g), 1),
        "message": "Meal Logged!",
        "nutrition_source": source,
        "micros": micros,
        "timestamp": meal.timestamp.isoformat(),
        "meal_id": meal.id,
    }
