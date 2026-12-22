"""Weather in under a second from Open-Meteo (free, no key), instead of a ~15 s web search through Claude."""
import json
import re
import urllib.parse
import urllib.request


GEO = "https://geocoding-api.open-meteo.com/v1/search?count=1&language=es&format=json&name="
FORECAST = ("https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s&timezone=auto&forecast_days=2"
            "&current=temperature_2m,apparent_temperature,weather_code,wind_speed_10m"
            "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code")
# WMO weather codes, as they are said aloud.
SKY = {0: "despejado", 1: "casi despejado", 2: "algo nublado", 3: "nublado", 45: "con niebla", 48: "con niebla",
       51: "con llovizna", 53: "con llovizna", 55: "con llovizna fuerte", 56: "con llovizna helada",
       57: "con llovizna helada", 61: "con lluvia débil", 63: "con lluvia", 65: "con lluvia fuerte",
       66: "con lluvia helada", 67: "con lluvia helada", 71: "con nieve débil", 73: "con nieve", 75: "con nieve fuerte",
       77: "con granizo fino", 80: "con chubascos", 81: "con chubascos", 82: "con chubascos fuertes",
       85: "con chubascos de nieve", 86: "con chubascos de nieve", 95: "con tormenta", 96: "con tormenta y granizo",
       99: "con tormenta y granizo"}
_places = {}


def _get(url):
    with urllib.request.urlopen(url, timeout=6) as r:
        return json.loads(r.read())


def city_from(text):
    """The small model sometimes passes the whole question ("¿Qué temperatura hace en Granada?") as the city."""
    text = re.sub(r"[¿?¡!.,]", " ", text or "").strip()
    m = re.search(r"\ben\s+([^\s].*?)(?:\s+(?:hoy|mañana|manana|ahora|esta\s+\w+))?$", text, re.I)
    return (m.group(1) if m and len(text.split()) > 3 else text).strip()


def place(city):
    city = city_from(city)
    key = city.lower()
    if key not in _places:
        found = (_get(GEO + urllib.parse.quote(city.strip())).get("results") or [None])[0]
        if len(_places) > 200:  # the key is whatever was heard, so it would grow for as long as the panel runs
            _places.clear()
        keys = ("name", "latitude", "longitude")
        _places[key] = tuple(found[k] for k in keys) if found and all(k in found for k in keys) else None
    return _places[key]


def describe(name, data, day="hoy"):
    """Spoken forecast from Open-Meteo's JSON. day: hoy | manana."""
    d = data["daily"]
    i = 1 if day == "manana" else 0
    tmax, tmin = round(d["temperature_2m_max"][i]), round(d["temperature_2m_min"][i])
    rain = d["precipitation_probability_max"][i]
    c = data.get("current") or {}
    if i == 0 and all(k in c for k in ("temperature_2m", "apparent_temperature", "weather_code")):
        text = "En %s ahora hace %d grados, %s" % (name, round(c["temperature_2m"]), SKY.get(c["weather_code"], "variable"))
        if abs(c["apparent_temperature"] - c["temperature_2m"]) >= 3:
            text += ", con sensación de %d" % round(c["apparent_temperature"])
        text += ". Hoy máxima de %d y mínima de %d" % (tmax, tmin)
    elif i == 0:
        text = "En %s, hoy máxima de %d y mínima de %d" % (name, tmax, tmin)
    else:
        codes = d.get("weather_code") or []
        text = "Mañana en %s, %s, máxima de %d y mínima de %d" % (
            name, SKY.get(codes[1] if len(codes) > 1 else None, "variable"), tmax, tmin)
    if rain is not None and rain >= 30:
        text += ", con un %d%% de probabilidad de lluvia" % rain
    return text + "."


def forecast(city, day="hoy"):
    if not city:
        return "¿De qué ciudad? Si me dices \"recuerda que vivo en…\", la próxima vez no te lo pregunto."
    found = place(city)
    if not found:
        return "No encuentro %s." % city
    name, lat, lon = found
    return describe(name, _get(FORECAST % (lat, lon)), day)
