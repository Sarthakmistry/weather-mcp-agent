"""
Weather-forecast MCP server.

Exposes weather tools over MCP (Model Context Protocol) so a Databricks
Agent Bricks agent can call them like any other tool:
    - get_current_weather(location)
    - get_forecast(location, days)
    - get_travel_recommendation(location, date)
    - get_weather_alerts(location)

Backed by two free, keyless APIs (see weather_broker.py):
    - Open-Meteo for geocoding a free-text location into lat/lon
    - National Weather Service (api.weather.gov) for current conditions,
      forecast, and active alerts - US locations only

Modeled on mcp_server/alpaca_mcp_server.py from the Day 3 reference repo:
same FastMCP + streamable-HTTP pattern, same "thin tool, fat broker module"
split, same Databricks App deployment via app.yaml.

Deploy this as its own Databricks App, separate from any dashboard app, so
an Agent Bricks agent (or any MCP client) can register its URL as an
external MCP server.

Run locally:
    python weather_mcp_server.py
"""

import logging
import os

from fastmcp import FastMCP

import weather_broker

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("weather-mcp-server")

mcp = FastMCP("weather-forecast")


@mcp.tool
def get_current_weather(location: str) -> dict:
    """
    Get current observed conditions for a US location.

    Args:
        location: City/place name, e.g. "Chicago" or "Austin, TX". US only.

    Returns:
        A dict with location, station, temperature_f, conditions, humidity_pct,
        wind_mph, wind_direction, observed_at - or a dict with "error" if the
        location can't be resolved or has no nearby station.
    """
    try:
        return weather_broker.get_current_conditions(location)
    except weather_broker.WeatherLookupError as e:
        return {"error": str(e)}
    except Exception:
        logger.exception(f"get_current_weather failed for {location!r}")
        return {"error": f"Weather lookup failed for {location!r}. Try a more specific location."}


@mcp.tool
def get_forecast(location: str, days: int = 5) -> dict:
    """
    Get a multi-day forecast for a US location.

    Args:
        location: City/place name, e.g. "Chicago" or "Austin, TX". US only.
        days: Number of days ahead to forecast, 1-7 (default 5).

    Returns:
        A dict with location and a list of days, each with date, high_f, low_f,
        precip_chance_pct, and summary - or a dict with "error" on failure.
    """
    try:
        return weather_broker.get_forecast(location, days)
    except weather_broker.WeatherLookupError as e:
        return {"error": str(e)}
    except Exception:
        logger.exception(f"get_forecast failed for {location!r}")
        return {"error": f"Forecast lookup failed for {location!r}. Try a more specific location."}


@mcp.tool
def get_travel_recommendation(location: str, date: str | None = None) -> dict:
    """
    Get an umbrella/travel recommendation for a US location on a given date,
    derived from the forecast's precipitation chance (not a raw API passthrough):
    >70% chance -> suggest reconsidering outdoor plans, >40% -> bring an umbrella,
    otherwise no umbrella needed.

    Args:
        location: City/place name, e.g. "Chicago" or "Austin, TX". US only.
        date: Date in YYYY-MM-DD format. Defaults to today if omitted. Must be
            within the next ~7 days (NWS forecast horizon).

    Returns:
        A dict with location, date, precip_chance_pct, high_f, low_f, summary,
        and recommendation - or a dict with "error" on failure.
    """
    try:
        return weather_broker.recommend(location, date)
    except weather_broker.WeatherLookupError as e:
        return {"error": str(e)}
    except Exception:
        logger.exception(f"get_travel_recommendation failed for {location!r}")
        return {"error": f"Recommendation failed for {location!r}. Try a more specific location or date."}


@mcp.tool
def get_weather_alerts(location: str) -> dict:
    """
    Get active NWS severe-weather alerts (watches/warnings) for a US location.

    Args:
        location: City/place name, e.g. "Chicago" or "Austin, TX". US only.

    Returns:
        A dict with location, alert_count, and a list of alerts (event,
        severity, headline, expires) - or a dict with "error" on failure.
    """
    try:
        return weather_broker.get_active_alerts(location)
    except weather_broker.WeatherLookupError as e:
        return {"error": str(e)}
    except Exception:
        logger.exception(f"get_weather_alerts failed for {location!r}")
        return {"error": f"Alert lookup failed for {location!r}. Try a more specific location."}


if __name__ == "__main__":
    # Databricks Apps route external HTTP traffic to this port via app.yaml;
    # streamable-http is the transport Databricks' MCP client/gateway expects.
    port = int(os.getenv("DATABRICKS_APP_PORT", os.getenv("PORT", 8000)))
    mcp.run(transport="http", host="0.0.0.0", port=port)