"""
Weather data engine backing the weather-forecast MCP server.

Two free, keyless APIs, each used for what it's best at:
    - Open-Meteo geocoding: turns a free-text location ("Chicago", "Austin, TX")
      into lat/lon. Chosen over Nominatim because Nominatim blocks datacenter
      IPs (which is what a Databricks App runs on) - Open-Meteo does not.
    - National Weather Service (api.weather.gov): US-only, no key, official
      NOAA data. Used for current conditions, multi-day forecast, and active
      alerts.

No API key/secret is needed for either service, so there is no
Databricks-secret plumbing in this module - if you swap in a keyed provider
(e.g. WeatherAPI.com) later, follow the `_secret()` / `WorkspaceClient().secrets`
pattern from alpaca_broker.py in the Day 3 reference repo.

Keep weather_mcp_server.py's @mcp.tool functions thin - all HTTP calls and
response parsing live here.
"""

import os
from datetime import datetime, timezone

import requests

# NWS asks every API consumer to identify themselves with a real contact in
# the User-Agent - this is a hard requirement, not a suggestion, and requests
# without one get rate-limited/blocked.
_NWS_CONTACT = os.environ.get("NWS_CONTACT_EMAIL", "you@example.com")
_NWS_USER_AGENT = f"weather-forecast-mcp ({_NWS_CONTACT})"
_NWS_BASE = "https://api.weather.gov"
_GEOCODE_BASE = "https://geocoding-api.open-meteo.com/v1/search"

_nws_headers = {"User-Agent": _NWS_USER_AGENT, "Accept": "application/geo+json"}


class WeatherLookupError(Exception):
    """Raised for any user-facing weather lookup failure (bad location, API down, non-US point, etc.)."""


def _geocode(location: str) -> dict:
    """
    Resolve a free-text location to lat/lon via Open-Meteo's geocoding API.

    Returns a dict with name, admin1 (state/region), country, lat, lon.
    Raises WeatherLookupError if the location can't be resolved.
    """
    resp = requests.get(
        _GEOCODE_BASE,
        params={"name": location, "count": 1, "language": "en", "format": "json"},
        timeout=10,
    )
    resp.raise_for_status()
    results = resp.json().get("results")
    if not results:
        raise WeatherLookupError(f"Could not resolve location: {location!r}")

    top = results[0]
    return {
        "name": top.get("name"),
        "admin1": top.get("admin1"),
        "country": top.get("country_code"),
        "lat": top["latitude"],
        "lon": top["longitude"],
    }


def _nws_get(path_or_url: str) -> dict:
    """GET a NWS API path (relative to api.weather.gov) or a full URL NWS already gave us."""
    url = path_or_url if path_or_url.startswith("http") else f"{_NWS_BASE}{path_or_url}"
    resp = requests.get(url, headers=_nws_headers, timeout=10)
    if resp.status_code == 404:
        raise WeatherLookupError("NWS has no data for this point (likely outside the US).")
    resp.raise_for_status()
    return resp.json()


def _get_point_metadata(lat: float, lon: float) -> dict:
    """Look up the NWS forecast office/grid + nearby-stations URL for a lat/lon."""
    point = _nws_get(f"/points/{lat:.4f},{lon:.4f}")
    props = point["properties"]
    return {
        "forecast_url": props["forecast"],
        "forecast_hourly_url": props["forecastHourly"],
        "stations_url": props["observationStations"],
        "grid_id": props["gridId"],
    }


def _resolve(location: str) -> dict:
    """Geocode + NWS point lookup in one step; the shape every public function starts from."""
    geo = _geocode(location)
    try:
        point = _get_point_metadata(geo["lat"], geo["lon"])
    except WeatherLookupError:
        raise WeatherLookupError(
            f"{geo['name']} resolved to a location outside NWS coverage (NWS is US-only)."
        )
    return {**geo, **point}


def get_current_conditions(location: str) -> dict:
    """
    Latest observed conditions from the nearest NWS station to `location`.

    Returns temperature (F), conditions text, humidity (%), wind (mph + direction).
    """
    resolved = _resolve(location)
    stations = _nws_get(resolved["stations_url"])
    station_features = stations.get("features") or []
    if not station_features:
        raise WeatherLookupError(f"No observation stations found near {location!r}.")

    station_id = station_features[0]["properties"]["stationIdentifier"]
    obs = _nws_get(f"/stations/{station_id}/observations/latest")
    p = obs["properties"]

    temp_c = p.get("temperature", {}).get("value")
    wind_speed_kmh = p.get("windSpeed", {}).get("value")
    humidity = p.get("relativeHumidity", {}).get("value")

    return {
        "location": f"{resolved['name']}, {resolved.get('admin1') or resolved['country']}",
        "station": station_id,
        "temperature_f": round(temp_c * 9 / 5 + 32, 1) if temp_c is not None else None,
        "conditions": p.get("textDescription"),
        "humidity_pct": round(humidity, 1) if humidity is not None else None,
        "wind_mph": round(wind_speed_kmh / 1.60934, 1) if wind_speed_kmh is not None else None,
        "wind_direction": p.get("windDirection", {}).get("value"),
        "observed_at": p.get("timestamp"),
    }


def get_forecast(location: str, days: int = 5) -> dict:
    """
    Multi-day forecast for `location`, up to `days` days ahead (NWS returns
    day/night periods; this collapses them into one entry per calendar day).

    Each day: high/low temp (F), precipitation chance (%), short forecast text.
    """
    days = max(1, min(days, 7))
    resolved = _resolve(location)
    forecast = _nws_get(resolved["forecast_url"])
    periods = forecast["properties"]["periods"]

    by_day = {}
    for period in periods:
        day_key = period["startTime"][:10]  # YYYY-MM-DD
        entry = by_day.setdefault(
            day_key,
            {"date": day_key, "high_f": None, "low_f": None, "precip_chance_pct": 0, "summary": None},
        )
        temp = period.get("temperature")
        if period.get("isDaytime"):
            entry["high_f"] = temp
            entry["summary"] = period.get("shortForecast")
        else:
            entry["low_f"] = temp
        pop = (period.get("probabilityOfPrecipitation") or {}).get("value") or 0
        entry["precip_chance_pct"] = max(entry["precip_chance_pct"], pop)

    ordered_days = sorted(by_day.values(), key=lambda d: d["date"])[:days]
    return {
        "location": f"{resolved['name']}, {resolved.get('admin1') or resolved['country']}",
        "days": ordered_days,
    }


def get_active_alerts(location: str) -> dict:
    """Active NWS severe-weather alerts (watches/warnings) covering `location`. Stretch tool."""
    geo = _geocode(location)
    data = _nws_get(f"/alerts/active?point={geo['lat']:.4f},{geo['lon']:.4f}")
    alerts = [
        {
            "event": f["properties"]["event"],
            "severity": f["properties"]["severity"],
            "headline": f["properties"]["headline"],
            "expires": f["properties"]["expires"],
        }
        for f in data.get("features", [])
    ]
    return {"location": f"{geo['name']}, {geo.get('admin1') or geo['country']}", "alert_count": len(alerts), "alerts": alerts}


def recommend(location: str, date: str | None = None) -> dict:
    """
    Derived umbrella/travel recommendation for `location` on `date` (YYYY-MM-DD,
    defaults to today), built from get_forecast()'s precipitation chance.

    Rule: precip_chance_pct > 40 -> bring an umbrella; > 70 -> reconsider outdoor plans.
    This is the "reasoning" layer - it does not just pass through the raw forecast.
    """
    target_date = date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    forecast = get_forecast(location, days=7)
    day = next((d for d in forecast["days"] if d["date"] == target_date), None)
    if day is None:
        raise WeatherLookupError(
            f"No forecast available for {target_date} (NWS only forecasts ~7 days out)."
        )

    pop = day["precip_chance_pct"]
    if pop > 70:
        advice = "High chance of rain - consider rescheduling outdoor plans, or bring both an umbrella and a rain jacket."
    elif pop > 40:
        advice = "Decent chance of rain - bring an umbrella."
    else:
        advice = "Low chance of rain - an umbrella shouldn't be necessary."

    return {
        "location": forecast["location"],
        "date": target_date,
        "precip_chance_pct": pop,
        "high_f": day["high_f"],
        "low_f": day["low_f"],
        "summary": day["summary"],
        "recommendation": advice,
    }