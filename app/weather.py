"""Clima con Open-Meteo (gratis, sin API key). Se consulta cada 10 min, no cada segundo."""
import logging

import httpx

log = logging.getLogger("weather")

# Código WMO -> (descripción, clave de ícono que usa el frontend)
WMO = {
    0: ("Despejado", "clear"), 1: ("Mayormente despejado", "clear"),
    2: ("Parcialmente nublado", "partly"), 3: ("Nublado", "cloudy"),
    45: ("Niebla", "fog"), 48: ("Niebla", "fog"),
    51: ("Llovizna", "drizzle"), 53: ("Llovizna", "drizzle"), 55: ("Llovizna", "drizzle"),
    56: ("Llovizna helada", "drizzle"), 57: ("Llovizna helada", "drizzle"),
    61: ("Lluvia débil", "rain"), 63: ("Lluvia", "rain"), 65: ("Lluvia fuerte", "rain"),
    66: ("Lluvia helada", "rain"), 67: ("Lluvia helada", "rain"),
    71: ("Nieve", "snow"), 73: ("Nieve", "snow"), 75: ("Nieve", "snow"), 77: ("Nieve", "snow"),
    80: ("Chubascos", "rain"), 81: ("Chubascos", "rain"), 82: ("Chubascos fuertes", "rain"),
    85: ("Nevada", "snow"), 86: ("Nevada", "snow"),
    95: ("Tormenta", "storm"), 96: ("Tormenta", "storm"), 99: ("Tormenta", "storm"),
}


async def fetch(lat: float, lon: float, city: str) -> dict | None:
    params = {
        "latitude": lat, "longitude": lon,
        "current": "temperature_2m,apparent_temperature,weather_code,is_day",
        "timezone": "America/Argentina/Buenos_Aires",
    }
    try:
        async with httpx.AsyncClient(timeout=8) as c:
            r = await c.get("https://api.open-meteo.com/v1/forecast", params=params)
            r.raise_for_status()
            cur = r.json()["current"]
        desc, icon = WMO.get(cur["weather_code"], ("--", "cloudy"))
        return {
            "city": city,
            "temp": round(cur["temperature_2m"]),
            "feels": round(cur["apparent_temperature"]),
            "desc": desc,
            "icon": icon,
            "is_day": bool(cur["is_day"]),
        }
    except Exception as e:
        log.warning("Clima no disponible: %s", e)
        return None
