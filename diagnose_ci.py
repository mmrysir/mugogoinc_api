"""Diagnostic script for the Competitive Intelligence Google Places pipeline (no LLM)."""

import asyncio
import os

import httpx
from dotenv import load_dotenv

load_dotenv()

PLACES_API_KEY = os.getenv("GOOGLE_PLACES_API_KEY") or os.getenv("GOOGLE_CLOUD_API_KEY")


async def diagnose_unit_competitors() -> None:
    print("=== Mugogo CI Pipeline Diagnostic (No-LLM Mode) ===")

    if not PLACES_API_KEY:
        print("[WARNING] Google Places API key is missing from environment variables.")
    else:
        print("[OK] Google Places API Key detected.")

    url = "https://places.googleapis.com/v1/places:searchText"
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": PLACES_API_KEY or "dummy_key",
        "X-Goog-FieldMask": "places.id,places.displayName,places.formattedAddress,places.rating,places.userRatingCount",
    }

    payload = {
        "textQuery": "Spa near Nairobi",
        "maxResultCount": 5,
    }

    async with httpx.AsyncClient() as client:
        try:
            response = await client.post(url, json=payload, headers=headers)
            print(f"Google Places API Status Code: {response.status_code}")
            data = response.json()
            if response.status_code == 200:
                places = data.get("places", [])
                print(f"[OK] Successfully fetched {len(places)} competitor nodes from Google Maps.")
                for p in places:
                    name = (p.get("displayName") or {}).get("text", "Unknown")
                    rating = p.get("rating", "N/A")
                    print(f" - {name} (Rating: {rating})")
            else:
                print(f"[ERROR Validation]: Places API rejected query -> {data}")
        except Exception as e:
            print(f"[ERROR]: Network or timeout issue reaching Google Places -> {e}")


if __name__ == "__main__":
    asyncio.run(diagnose_unit_competitors())