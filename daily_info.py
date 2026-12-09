"""
daily_info.py — weather (+ air quality), prayer times (+ alerts before each prayer),
news headlines, cricket scores, currency rates and the morning briefing.

Free sources, no API keys:
  weather, air quality, city lookup : Open-Meteo (open-meteo.com) - receives only coordinates
  news                              : Dawn RSS (English), BBC Urdu RSS (Urdu; Geo Urdu as backup)
  cricket                           : ESPNcricinfo live-scores RSS
  currency                          : open.er-api.com (daily mid-market rates)
  prayer times                      : calculated on this laptop (works offline)

Settings (jarvis.conf): CITY, CITY_LAT, CITY_LON, CITY_TZ, HOME_COUNTRY,
PRAYER_METHOD, PRAYER_ASR, PRAYER_ALERT_MINUTES, PRAYER_ALERTS, PRAYER_ADJUST.
"""
import html
import json
import math
import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

import paths

HERE = paths.CODE
DATA = paths.DATA_DIR
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0"}
_cache = {}
_cache_lock = threading.Lock()
LAST_ERROR = [""]          # last network error (shown by the self-test)


def _args(a):
    if isinstance(a, str):
        try:
            return json.loads(a or "{}")
        except Exception:
            return {"city": a}
    return a or {}


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _get(url, params=None, ttl=600, timeout=10, kind="json"):
    """GET with a small in-memory cache. Returns parsed JSON / bytes, or None."""
    k = (url, json.dumps(params or {}, sort_keys=True))
    with _cache_lock:
        hit = _cache.get(k)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
    try:
        r = requests.get(url, params=params, headers=UA, timeout=timeout)
        r.raise_for_status()
        val = r.json() if kind == "json" else r.content
    except Exception as e:
        LAST_ERROR[0] = f"{url}: {type(e).__name__}: {e}"[:300]
        return None
    with _cache_lock:
        _cache[k] = (time.time(), val)
    return val


def _clock(dt):
    return dt.strftime("%I:%M %p").lstrip("0")


# ================================================================ cities
NO_CITY = ("I don't know your city yet. Set it in Settings (or say for example: "
           "'what's the weather in Karachi').")


def home_city():
    """The user's city from the setup wizard / Settings, or None if not set yet."""
    name = (os.environ.get("CITY") or "").strip()
    if not name:
        return None
    lat, lon = _f(os.environ.get("CITY_LAT")), _f(os.environ.get("CITY_LON"))
    tz = (os.environ.get("CITY_TZ") or "").strip()
    if lat is None or lon is None:
        g = geocode(name)
        if g:
            return g
        return None
    if not tz:
        try:
            from tzlocal import get_localzone_name
            tz = get_localzone_name()
        except Exception:
            tz = "UTC"
    return {"name": name, "lat": lat, "lon": lon, "tz": tz}


def geocode(name):
    """City name -> {"name","lat","lon","tz"} via Open-Meteo (cached in data/geo_cache.json).
    Cities in your own country (HOME_COUNTRY, default PK) are preferred."""
    key = name.strip().lower()
    cf = DATA / "geo_cache.json"
    try:
        cache = json.loads(cf.read_text())
    except Exception:
        cache = {}
    if key in cache:
        return cache[key]
    url = "https://geocoding-api.open-meteo.com/v1/search"
    res = None
    for cc in ((os.environ.get("HOME_COUNTRY") or "").strip() or None, None):
        p = {"name": name.strip(), "count": 1, "language": "en", "format": "json"}
        if cc:
            p["countryCode"] = cc
        d = _get(url, p, ttl=86400)
        if d and d.get("results"):
            res = d["results"][0]
            break
    if not res:
        return None
    out = {"name": res.get("name", name), "lat": res["latitude"], "lon": res["longitude"],
           "tz": res.get("timezone") or "UTC"}
    cache[key] = out
    try:
        DATA.mkdir(exist_ok=True)
        cf.write_text(json.dumps(cache, indent=1))
    except Exception:
        pass
    return out


def resolve_city(name=None):
    if not name or not str(name).strip():
        return home_city()
    name = re.sub(r"^(?:in|at|for)\s+", "", str(name).strip(), flags=re.I).strip(" ?.!")
    home = home_city()
    if home is None and name.lower() in ("here", "my city", "home"):
        return None
    if home and name.lower() in (home["name"].lower(), "here", "my city", "home"):
        return home
    return geocode(name)


# ================================================================ weather
WMO = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "cloudy", 45: "foggy", 48: "foggy",
       51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 56: "freezing drizzle", 57: "freezing drizzle",
       61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain",
       71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow", 80: "light showers", 81: "showers",
       82: "heavy showers", 85: "snow showers", 86: "heavy snow showers", 95: "thunderstorms",
       96: "thunderstorms with hail", 99: "thunderstorms with hail"}


def _desc(code, day=True):
    d = WMO.get(int(code or 0), "mixed weather")
    if day and d in ("clear", "mostly clear"):
        d = {"clear": "sunny", "mostly clear": "mostly sunny"}[d]
    return d


def _aqi_text(aqi):
    if aqi is None:
        return ""
    a = round(aqi)
    if a <= 50:
        return f"Air quality is good (AQI {a})."
    if a <= 100:
        return f"Air quality is moderate (AQI {a})."
    if a <= 150:
        return f"Air quality is unhealthy for sensitive people (AQI {a})."
    if a <= 200:
        return f"Air quality is unhealthy (AQI {a}), so wear a mask outside."
    if a <= 300:
        return f"Air quality is very unhealthy (AQI {a}), so wear a mask and limit time outside."
    return f"Air quality is hazardous (AQI {a}). Stay indoors if you can."


def _rain_text(p):
    if p is None:
        return ""
    p = round(p)
    if p >= 60:
        return f", rain likely ({p}% chance)"
    if p >= 30:
        return f", maybe some rain ({p}% chance)"
    if p >= 10:
        return f", low chance of rain ({p}%)"
    return ", no rain expected"


def _fetch_weather(c, want_aq=True):
    fc_params = {"latitude": c["lat"], "longitude": c["lon"], "timezone": "auto", "forecast_days": 3,
                 "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,"
                            "wind_speed_10m,is_day",
                 "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
                          "precipitation_probability_max,sunrise,sunset"}
    aq_params = {"latitude": c["lat"], "longitude": c["lon"], "current": "us_aqi,pm2_5", "timezone": "auto"}
    ex = ThreadPoolExecutor(2)
    f1 = ex.submit(_get, "https://api.open-meteo.com/v1/forecast", fc_params, 600, 8)
    f2 = ex.submit(_get, "https://air-quality-api.open-meteo.com/v1/air-quality", aq_params, 900, 6) \
        if want_aq else None
    fc = f1.result()
    aq = None
    if f2:
        try:
            aq = f2.result(timeout=3)      # air quality is a bonus: don't wait long for it
        except Exception:
            aq = None
    ex.shutdown(wait=False)
    aqi = None
    try:
        aqi = (aq or {}).get("current", {}).get("us_aqi")
    except Exception:
        pass
    return fc, aqi


def weather(a=None):
    a = _args(a)
    q = a.get("city") or a.get("location") or a.get("place")
    c = resolve_city(q)
    if not c:
        return f"I couldn't find a place called {q}." if q else NO_CITY
    when = str(a.get("when") or a.get("day") or "now").lower()
    i = 2 if "after" in when else 1 if "tomorrow" in when else 0
    fc, aqi = _fetch_weather(c, want_aq=(i == 0))
    if not fc:
        return "I couldn't get the weather right now. Please check the internet connection."
    d = fc.get("daily", {})
    try:
        hi, lo = round(d["temperature_2m_max"][i]), round(d["temperature_2m_min"][i])
        rain = (d.get("precipitation_probability_max") or [None] * 3)[i]
        dcode = d["weather_code"][i]
    except Exception:
        return "I couldn't read the weather forecast right now."
    name = c["name"]
    if i == 0:
        cur = fc.get("current", {})
        t = round(cur.get("temperature_2m", hi))
        s = f"Right now in {name} it's {t} degrees and {_desc(cur.get('weather_code'), cur.get('is_day', 1))}"
        feels = cur.get("apparent_temperature")
        if feels is not None and abs(round(feels) - t) >= 2:
            s += f", feels like {round(feels)}"
        s += f". Today: {lo} to {hi} degrees{_rain_text(rain)}."
        if aqi is not None:
            s += " " + _aqi_text(aqi)
        return s
    label = "Tomorrow" if i == 1 else "The day after tomorrow"
    return f"{label} in {name}: {_desc(dcode)}, {lo} to {hi} degrees{_rain_text(rain)}."


def weather_short():
    """One or two sentences for the morning briefing."""
    c = home_city()
    if c is None:
        return ""
    fc, aqi = _fetch_weather(c)
    if not fc:
        return ""
    try:
        cur, d = fc["current"], fc["daily"]
        s = (f"In {c['name']} it's {round(cur['temperature_2m'])} degrees and "
             f"{_desc(cur.get('weather_code'), cur.get('is_day', 1))}; today {round(d['temperature_2m_min'][0])} "
             f"to {round(d['temperature_2m_max'][0])} degrees"
             f"{_rain_text((d.get('precipitation_probability_max') or [None])[0])}.")
        return s + (" " + _aqi_text(aqi) if aqi is not None else "")
    except Exception:
        return ""


# ================================================================ prayer times
# PrayTimes.org algorithm (same maths as most prayer apps / aladhan.com).
METHODS = {
    "karachi": {"fajr": 18.0, "isha": 18.0},          # University of Islamic Sciences, Karachi
    "mwl": {"fajr": 18.0, "isha": 17.0},
    "isna": {"fajr": 15.0, "isha": 15.0},
    "egypt": {"fajr": 19.5, "isha": 17.5},
    "makkah": {"fajr": 18.5, "isha_min": 90},
    "jafari": {"fajr": 16.0, "isha": 14.0, "maghrib": 4.0},   # Shia Ithna Ashari (Leva Institute, Qum)
    "tehran": {"fajr": 17.7, "isha": 14.0, "maghrib": 4.5},
}
PRAYERS = ["fajr", "sunrise", "dhuhr", "asr", "maghrib", "isha"]
PRETTY = {"fajr": "Fajr", "sunrise": "Sunrise", "dhuhr": "Dhuhr", "asr": "Asr", "maghrib": "Maghrib",
          "isha": "Isha"}
ALIASES = {"fajar": "fajr", "fajir": "fajr", "fajer": "fajr", "subh": "fajr", "subah": "fajr", "fejr": "fajr",
           "sehri": "fajr", "sehr": "fajr", "suhoor": "fajr", "suhur": "fajr",
           "zuhr": "dhuhr", "zohr": "dhuhr", "zohar": "dhuhr", "zuhar": "dhuhr", "duhr": "dhuhr",
           "dhuhur": "dhuhr", "dhur": "dhuhr", "zuhur": "dhuhr", "johar": "dhuhr", "zohor": "dhuhr",
           "jumma": "dhuhr", "jummah": "dhuhr", "juma": "dhuhr", "jumah": "dhuhr",
           "asar": "asr", "aser": "asr", "magrib": "maghrib", "maghreb": "maghrib", "mughrib": "maghrib",
           "iftar": "maghrib", "iftaar": "maghrib", "esha": "isha", "ishaa": "isha", "isha'a": "isha",
           "ishraq": "sunrise"}


def _dsin(d):
    return math.sin(math.radians(d))


def _dcos(d):
    return math.cos(math.radians(d))


def _dtan(d):
    return math.tan(math.radians(d))


def _fix(a, b):
    a -= b * math.floor(a / b)
    return a + b if a < 0 else a


def _julian(y, m, d):
    if m <= 2:
        y -= 1
        m += 12
    A = math.floor(y / 100)
    B = 2 - A + math.floor(A / 4)
    return math.floor(365.25 * (y + 4716)) + math.floor(30.6001 * (m + 1)) + d + B - 1524.5


def _sun(jd):
    D = jd - 2451545.0
    g = _fix(357.529 + 0.98560028 * D, 360)
    q = _fix(280.459 + 0.98564736 * D, 360)
    L = _fix(q + 1.915 * _dsin(g) + 0.020 * _dsin(2 * g), 360)
    e = 23.439 - 0.00000036 * D
    RA = math.degrees(math.atan2(_dcos(e) * _dsin(L), _dcos(L))) / 15.0
    eqt = q / 15.0 - _fix(RA, 24)
    decl = math.degrees(math.asin(_dsin(e) * _dsin(L)))
    return decl, eqt


def _mid_day(jd, t):
    return _fix(12 - _sun(jd + t / 24.0)[1], 24)


def _angle_time(jd, lat, angle, t, ccw=False):
    decl = _sun(jd + t / 24.0)[0]
    noon = _mid_day(jd, t)
    v = (-_dsin(angle) - _dsin(decl) * _dsin(lat)) / (_dcos(decl) * _dcos(lat))
    v = max(-1.0, min(1.0, v))
    tt = math.degrees(math.acos(v)) / 15.0
    return noon - tt if ccw else noon + tt


def _asr_time(jd, lat, factor, t):
    decl = _sun(jd + t / 24.0)[0]
    angle = -math.degrees(math.atan(1.0 / (factor + _dtan(abs(lat - decl)))))
    return _angle_time(jd, lat, angle, t)


def _adjustments():
    out = {}
    for part in (os.environ.get("PRAYER_ADJUST") or "").split(","):
        if ":" in part:
            k, v = part.split(":", 1)
            k = ALIASES.get(k.strip().lower(), k.strip().lower())
            try:
                out[k] = int(v.strip())
            except ValueError:
                pass
    return out


def prayer_times_for(day, c=None):
    """{prayer: aware datetime} for a date, using PRAYER_METHOD / PRAYER_ASR."""
    c = c or home_city()
    if c is None:
        raise ValueError("no city set")
    tz = ZoneInfo(c["tz"])
    method = (os.environ.get("PRAYER_METHOD") or "karachi").strip().lower()
    p = METHODS.get(method, METHODS["karachi"])
    asr_factor = 1 if (os.environ.get("PRAYER_ASR") or "hanafi").strip().lower() in ("standard", "shafi",
                                                                                    "shafii", "shafi'i") else 2
    lat, lng = c["lat"], c["lon"]
    jd = _julian(day.year, day.month, day.day) - lng / (15 * 24.0)
    t = {"fajr": _angle_time(jd, lat, p["fajr"], 5, ccw=True),
         "sunrise": _angle_time(jd, lat, 0.833, 6, ccw=True),
         "dhuhr": _mid_day(jd, 12),
         "asr": _asr_time(jd, lat, asr_factor, 13),
         "sunset": _angle_time(jd, lat, 0.833, 18)}
    t["maghrib"] = _angle_time(jd, lat, p["maghrib"], 18) if "maghrib" in p else t["sunset"]
    if "isha" in p:
        t["isha"] = _angle_time(jd, lat, p["isha"], 18)
    noon_local = datetime(day.year, day.month, day.day, 12, tzinfo=tz)
    offset = noon_local.utcoffset().total_seconds() / 3600.0
    for k in t:
        t[k] += offset - lng / 15.0
    if "isha_min" in p:
        t["isha"] = t["maghrib"] + p["isha_min"] / 60.0
    adj = _adjustments()
    base = datetime(day.year, day.month, day.day, tzinfo=tz)
    out = {}
    for k in PRAYERS:
        minutes = math.floor(t[k] * 60 + 0.5) + adj.get(k, 0)
        out[k] = base + timedelta(minutes=minutes)
    return out


def _next_prayer(c, now):
    for d in (now.date(), now.date() + timedelta(days=1)):
        times = prayer_times_for(d, c)
        for k in ("fajr", "dhuhr", "asr", "maghrib", "isha"):
            if times[k] > now:
                return k, times[k]
    return None, None


def _in(delta):
    mins = max(1, round(delta.total_seconds() / 60))
    h, m = divmod(mins, 60)
    if h and m:
        return f"{h} hour{'s' if h > 1 else ''} {m} minute{'s' if m > 1 else ''}"
    if h:
        return f"{h} hour{'s' if h > 1 else ''}"
    return f"{m} minute{'s' if m > 1 else ''}"


def _label(k, d):
    if k == "dhuhr" and d.weekday() == 4:
        return "Dhuhr (Jummah day)"
    return PRETTY[k]


def prayer_times(a=None):
    a = _args(a)
    which = str(a.get("prayer") or a.get("name") or "").strip().lower()
    which = ALIASES.get(which, which)
    c = resolve_city(a.get("city"))
    if not c:
        return f"I couldn't find a place called {a.get('city')}." if a.get("city") else NO_CITY
    tz = ZoneInfo(c["tz"])
    now = datetime.now(tz)
    tomorrow = "tomorrow" in str(a.get("day") or a.get("when") or "").lower()
    day = now.date() + timedelta(days=1 if tomorrow else 0)
    times = prayer_times_for(day, c)
    home = home_city()
    where = "" if home and c["name"].lower() == home["name"].lower() else f" in {c['name']}"
    if which == "next":
        k, t = _next_prayer(c, now)
        day_word = " tomorrow" if t.date() != now.date() else ""
        return f"The next prayer is {_label(k, t)}{day_word} at {_clock(t)}{where}, in {_in(t - now)}."
    if which in PRETTY:
        t = times[which]
        when = "tomorrow" if tomorrow else "today"
        extra = ""
        if which == "fajr" and str(a.get("prayer", "")).lower() in ("sehri", "sehr", "suhoor", "suhur"):
            return f"Sehri ends at Fajr, {_clock(t)} {when}{where}."
        if not tomorrow:
            if t > now:
                extra = f", in {_in(t - now)}"
            else:
                t2 = prayer_times_for(now.date() + timedelta(days=1), c)[which]
                return (f"{PRETTY[which]} was at {_clock(t)} today{where}. "
                        f"Tomorrow it's at {_clock(t2)}.")
        return f"{_label(which, t)} {when}{where} is at {_clock(t)}{extra}."
    names = ["fajr", "sunrise", "dhuhr", "asr", "maghrib", "isha"]
    lst = ", ".join(f"{PRETTY[k]} {_clock(times[k])}" for k in names)
    s = f"Prayer times {'tomorrow' if tomorrow else 'today'}{where}: {lst}."
    if not tomorrow:
        k, t = _next_prayer(c, now)
        if k:
            day_word = "tomorrow " if t.date() != now.date() else ""
            s += f" Next is {PRETTY[k]} {day_word}at {_clock(t)}, in {_in(t - now)}."
    return s


# ---- alerts before each prayer (runs only in the Uziym instance that holds the lock)
SOFT_SOUND = "/usr/share/sounds/freedesktop/stereo/complete.oga"
_alert_state = {"started": False}


def _prayer_loop():
    import reminders
    import settings
    sf = DATA / "prayer_alerts.json"
    try:
        done = set(json.loads(sf.read_text()))
    except Exception:
        done = set()
    while True:
        try:
            c = home_city() if settings.get_bool("prayer_alerts") else None
            if c is not None:
                now = datetime.now(ZoneInfo(c["tz"]))
                mins = int(os.environ.get("PRAYER_ALERT_MINUTES", "10"))
                which = [ALIASES.get(w.strip().lower(), w.strip().lower())
                         for w in (os.environ.get("PRAYER_ALERTS") or "fajr,dhuhr,asr,maghrib,isha").split(",")]
                times = prayer_times_for(now.date(), c)
                for k in which:
                    t = times.get(k)
                    key = f"{now.date()}:{k}"
                    if t is None or key in done:
                        continue
                    if t - timedelta(minutes=mins) <= now < t:
                        done = {x for x in done if x.startswith(str(now.date()))} | {key}
                        sf.write_text(json.dumps(sorted(done)))
                        left = _in(t - now)
                        name = _label(k, t)
                        reminders.announce(title=f"{name} at {_clock(t)}",
                                           body=f"{name} prayer in {left}",
                                           spoken=f"{name} is in {left}, at {_clock(t)}.",
                                           sound=SOFT_SOUND, urgency="normal",
                                           icon="preferences-system-time-symbolic")
        except Exception:
            pass
        time.sleep(15)


def start_prayer_alerts():
    if not _alert_state["started"]:
        _alert_state["started"] = True
        threading.Thread(target=_prayer_loop, daemon=True, name="prayer-alerts").start()


# ================================================================ news
FEEDS = {
    "en": {"top": ["https://www.dawn.com/feeds/home"],
           "pakistan": ["https://www.dawn.com/feeds/pakistan"],
           "sport": ["https://www.dawn.com/feeds/sport"],
           "business": ["https://www.dawn.com/feeds/business"],
           "world": ["https://www.dawn.com/feeds/world"]},
    "ur": {"top": ["https://feeds.bbci.co.uk/urdu/rss.xml", "https://urdu.geo.tv/rss/1/0"]},
}
TOPIC_ALIASES = {"sports": "sport", "cricket": "sport", "football": "sport", "national": "pakistan",
                 "local": "pakistan", "international": "world", "global": "world", "economy": "business",
                 "money": "business", "latest": "top", "headlines": "top", "general": "top", "": "top"}


def _headlines(url, n):
    raw = _get(url, ttl=600, timeout=12, kind="bytes")
    if not raw:
        return []
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return []
    out = []
    for item in root.iter("item"):
        t = item.findtext("title") or ""
        t = re.sub(r"<[^>]+>", "", html.unescape(t)).strip()
        t = re.sub(r"\s+", " ", t)
        if t and t not in out:
            out.append(t)
        if len(out) >= n:
            break
    return out


def news(a=None):
    a = _args(a)
    lang = "ur" if str(a.get("language") or a.get("lang") or "").lower() in ("ur", "urdu") else "en"
    topic = str(a.get("topic") or a.get("category") or "top").lower().strip()
    topic = TOPIC_ALIASES.get(topic, topic)
    try:
        n = max(1, min(10, int(a.get("count") or 5)))
    except (TypeError, ValueError):
        n = 5
    feeds = FEEDS[lang].get(topic) or FEEDS[lang]["top"]
    for url in feeds:
        heads = _headlines(url, n)
        if heads:
            if lang == "ur":
                src = "بی بی سی اردو" if "bbc" in url else "جیو نیوز"
                return f"{src} کی اہم خبریں:\n" + "\n".join(f"{i}. {h}" for i, h in enumerate(heads, 1))
            what = {"top": "Top headlines", "pakistan": "Pakistan headlines", "sport": "Sports headlines",
                    "business": "Business headlines", "world": "World headlines"}.get(topic, "Headlines")
            return f"{what} from Dawn:\n" + "\n".join(f"{i}. {h}." if not h.endswith((".", "?", "!"))
                                                       else f"{i}. {h}" for i, h in enumerate(heads, 1))
    return "I couldn't get the news right now. Please check the internet connection."


# ================================================================ cricket
CRICKET_RSS = "https://static.cricinfo.com/rss/livescores.xml"
_TEST_TEAMS = ("pakistan", "india", "australia", "england", "new zealand", "south africa", "sri lanka",
               "west indies", "bangladesh", "afghanistan", "zimbabwe", "ireland")


def _say_score(s):
    s = s.strip()
    out = []
    for inn in [x.strip() for x in s.split("&") if x.strip()]:
        m = re.match(r"^(\d+)(?:/(\d+))?(d)?$", inn)
        if not m:
            out.append(inn)
            continue
        runs, wk, dec = m.group(1), m.group(2), m.group(3)
        if wk is None:
            out.append(f"{runs} all out")
        elif wk == "10":
            out.append(f"{runs} all out")
        else:
            out.append(f"{runs} for {wk}" + (" declared" if dec else ""))
    return " and ".join(out)


def _say_side(side):
    side = side.strip()
    batting = side.endswith("*")
    side = side.rstrip("* ").strip()
    m = re.match(r"^(.*?)\s+((?:\d+(?:/\d+)?d?)(?:\s*&\s*\d+(?:/\d+)?d?)*)$", side)
    if not m:
        return side, ""
    team, score = m.group(1).strip(), _say_score(m.group(2))
    return team, score + (", batting" if batting else "")


def cricket(a=None):
    a = _args(a)
    team = str(a.get("team") or "").strip().lower()
    raw = _get(CRICKET_RSS, ttl=60, timeout=10, kind="bytes")
    if not raw:
        return "I couldn't get cricket scores right now. Please check the internet connection."
    try:
        titles = [html.unescape(i.findtext("title") or "").strip() for i in ET.fromstring(raw).iter("item")]
    except ET.ParseError:
        return "I couldn't read the cricket scores right now."
    titles = [re.sub(r"\s+", " ", t) for t in titles if " v " in t]
    want = team or "pakistan"
    mine = [t for t in titles if want in t.lower()]
    note = ""
    if not mine:
        if team:
            note = f"No {team.title()} match is live right now. "
        else:
            note = "No Pakistan match right now. "
        intl = [t for t in titles if sum(x in t.lower() for x in _TEST_TEAMS) >= 2]
        mine = (intl or titles)[:3]
        if not mine:
            return note + "There are no live matches at the moment."
        note += "Other matches: "
    lines = []
    for t in mine[:3]:
        left, right = t.split(" v ", 1)
        (t1, s1), (t2, s2) = _say_side(left), _say_side(right)
        if not s1 and not s2:
            lines.append(f"{t1} versus {t2}, not started yet.")
        else:
            lines.append(f"{t1}{': ' + s1 if s1 else ' yet to bat'}. {t2}{': ' + s2 if s2 else ' yet to bat'}.")
    return note + " ".join(lines)


# ================================================================ currency
CURRENCY = {
    "dollar": "USD", "dollars": "USD", "usd": "USD", "us dollar": "USD", "us dollars": "USD",
    "american dollar": "USD", "american dollars": "USD", "$": "USD",
    "rupee": "PKR", "rupees": "PKR", "pkr": "PKR", "pakistani rupee": "PKR", "pakistani rupees": "PKR",
    "rs": "PKR", "indian rupee": "INR", "indian rupees": "INR", "inr": "INR",
    "euro": "EUR", "euros": "EUR", "eur": "EUR", "pound": "GBP", "pounds": "GBP", "gbp": "GBP",
    "sterling": "GBP", "british pound": "GBP", "british pounds": "GBP",
    "riyal": "SAR", "riyals": "SAR", "saudi riyal": "SAR", "saudi riyals": "SAR", "sar": "SAR",
    "dirham": "AED", "dirhams": "AED", "aed": "AED", "uae dirham": "AED", "uae dirhams": "AED",
    "yuan": "CNY", "renminbi": "CNY", "cny": "CNY", "yen": "JPY", "jpy": "JPY",
    "canadian dollar": "CAD", "canadian dollars": "CAD", "cad": "CAD",
    "australian dollar": "AUD", "australian dollars": "AUD", "aud": "AUD",
    "kuwaiti dinar": "KWD", "kuwaiti dinars": "KWD", "dinar": "KWD", "dinars": "KWD", "kwd": "KWD",
    "qatari riyal": "QAR", "qatari riyals": "QAR", "qar": "QAR", "omani rial": "OMR", "omr": "OMR",
    "bahraini dinar": "BHD", "lira": "TRY", "turkish lira": "TRY", "ringgit": "MYR", "taka": "BDT",
    "afghani": "AFN", "afghanis": "AFN", "swiss franc": "CHF", "franc": "CHF", "francs": "CHF",
}
CUR_NAME = {"USD": "US dollars", "PKR": "Pakistani rupees", "INR": "Indian rupees", "EUR": "euros",
            "GBP": "British pounds", "SAR": "Saudi riyals", "AED": "UAE dirhams", "CNY": "Chinese yuan",
            "JPY": "Japanese yen", "CAD": "Canadian dollars", "AUD": "Australian dollars",
            "KWD": "Kuwaiti dinars", "QAR": "Qatari riyals", "OMR": "Omani rials", "BHD": "Bahraini dinars",
            "TRY": "Turkish lira", "MYR": "Malaysian ringgit", "BDT": "Bangladeshi taka",
            "AFN": "Afghan afghanis", "CHF": "Swiss francs"}


def _cur(name):
    if not name:
        return None
    n = str(name).strip().lower().rstrip(".")
    if re.fullmatch(r"[a-z]{3}", n) and n.upper() in CUR_NAME:
        return n.upper()
    return CURRENCY.get(n) or CURRENCY.get(n.rstrip("s"))


def _num_text(x):
    if x >= 100:
        return f"{x:,.0f}"
    if x >= 1:
        return f"{x:,.2f}".rstrip("0").rstrip(".")
    return f"{x:.4f}".rstrip("0").rstrip(".")


def currency(a=None):
    a = _args(a)
    frm = _cur(a.get("from") or a.get("base") or "USD")
    to = _cur(a.get("to") or a.get("target") or "PKR")
    if not frm or not to:
        return "I don't know that currency. Try dollars, rupees, euros, pounds, riyals or dirhams."
    try:
        amount = float(str(a.get("amount") or 1).replace(",", ""))
    except ValueError:
        amount = 1.0
    d = _get(f"https://open.er-api.com/v6/latest/{frm}", ttl=3600, timeout=10)
    rate = (d or {}).get("rates", {}).get(to)
    if not rate:
        return "I couldn't get exchange rates right now. Please check the internet connection."
    val = amount * rate
    f_name, t_name = CUR_NAME.get(frm, frm), CUR_NAME.get(to, to)
    if amount == 1:
        return f"One {f_name[:-1] if f_name.endswith('s') else f_name} is {_num_text(val)} {t_name} at today's rate."
    return f"{_num_text(amount)} {f_name} is about {_num_text(val)} {t_name} at today's rate."


def settings_bool(key):
    import settings
    return settings.get_bool(key)


# ================================================================ morning briefing
def briefing(a=None):
    now = datetime.now()
    greet = ("Good morning" if 4 <= now.hour < 12 else "Good afternoon" if 12 <= now.hour < 17
             else "Good evening")
    parts = [f"{greet}! It's {now.strftime('%A')}, {now.day} {now.strftime('%B')}."]
    with ThreadPoolExecutor(2) as ex:
        fw = ex.submit(weather_short)
        fn = ex.submit(_headlines, FEEDS["en"]["top"][0], 3)
        w = fw.result()
        heads = fn.result()
    if w:
        parts.append(w)
    try:
        c = home_city()
        if c is None or not settings_bool("prayer_alerts"):
            raise ValueError("no prayer times")
        tnow = datetime.now(ZoneInfo(c["tz"]))
        times = prayer_times_for(tnow.date(), c)
        left = [k for k in ("fajr", "dhuhr", "asr", "maghrib", "isha") if times[k] > tnow]
        if left:
            parts.append("Prayer times today: " + ", ".join(f"{_label(k, times[k])} {_clock(times[k])}"
                                                            for k in left) + ".")
    except Exception:
        pass
    try:
        import reminders
        r = reminders.today_summary()
        if r:
            parts.append(r)
    except Exception:
        pass
    try:
        import lists_memory
        s = lists_memory.todo_summary()
        if s:
            parts.append(s)
    except Exception:
        pass
    if heads:
        parts.append("Top news: " + " ".join(f"{h.rstrip('.')}." for h in heads))
    return " ".join(parts)


# ================================================================ tools + direct phrases
TOOLS = {
    "weather": (weather, 'Weather + air quality. Args: {"city": "London", "when": "now|tomorrow"} (city optional)'),
    "prayer_times": (prayer_times, 'Prayer (namaz) times. Args: {"prayer": "fajr|dhuhr|asr|maghrib|isha|next|all", '
                                   '"day": "today|tomorrow"}'),
    "news": (news, 'News headlines. Args: {"topic": "top|pakistan|sport|business|world", "language": "en|ur"}'),
    "cricket": (cricket, 'Live cricket scores. Args: {"team": "pakistan"}'),
    "currency": (currency, 'Currency conversion. Args: {"amount": 100, "from": "USD", "to": "PKR"}'),
    "briefing": (briefing, "Daily briefing: weather, prayer times, reminders, news. Args: {}"),
}

_WHEN = r"(?:\s+(?:right\s+)?(now|today|tonight|tomorrow|day after tomorrow))?"
_PRAYER_WORDS = "|".join(sorted(set(list(PRETTY) + list(ALIASES)), key=len, reverse=True))


def _city_from(s):
    s = (s or "").strip(" ?.!,")
    return s or None


def match_direct(raw):
    t = raw.strip().lower()
    t = re.sub(r"[?!.]+$", "", t).strip()
    t = re.sub(r"\s+(?:please|for me)$", "", t)
    # ---- briefing
    if re.fullmatch(r"(?:good morning|good morning \w+|morning briefing|(?:my |the )?(?:daily )?briefing|"
                    r"give me (?:my |the )?(?:daily |morning )?briefing|what'?s my day(?: like)?|"
                    r"what(?:'s| is) (?:happening|on) today|brief me)", t):
        return "briefing", {}
    # ---- weather
    m = re.fullmatch(r"(?:what(?:'s| is) the |how(?:'s| is) the |tell me the |check the )?"
                     r"(?:weather|temperature|forecast)(?: like)?(?: (?:in|at|for) ([a-z .'-]+?))?" + _WHEN +
                     r"(?: (?:in|at|for) ([a-z .'-]+?))?(?: like)?", t)
    if m:
        when = m.group(2) or "now"
        return "weather", {"city": _city_from(m.group(1) or m.group(3)),
                           "when": "tomorrow" if "tomorrow" in when else when}
    m = re.fullmatch(r"(?:is it|will it|is it going to|will there be)\s+(?:rain|raining|be rainy|rainy|snow)"
                     r"(?:ing)?(?: (?:in|at) ([a-z .'-]+?))?" + _WHEN + r"(?: (?:in|at) ([a-z .'-]+?))?", t)
    if m:
        when = m.group(2) or "today"
        return "weather", {"city": _city_from(m.group(1) or m.group(3)),
                           "when": "tomorrow" if "tomorrow" in when else "now"}
    m = re.fullmatch(r"(?:how(?:'s| is) the |what(?:'s| is) the )?(?:air quality|aqi|smog)(?: (?:level |index ))?"
                     r"(?: (?:in|at) ([a-z .'-]+?))?(?: today| now)?", t)
    if m:
        return "weather", {"city": _city_from(m.group(1)), "when": "now"}
    # ---- prayer times
    m = re.fullmatch(r"(?:what are |tell me |show |give me )?(?:the |today'?s |tomorrow'?s )?"
                     r"(?:prayer|namaz|salah|salat|azan|adhan) (?:times?|timings?|schedule)"
                     r"(?: (?:for |in )?(today|tomorrow))?(?: (?:in|for) ([a-z .'-]+?))?(?: (today|tomorrow))?", t)
    if m:
        day = m.group(1) or m.group(3) or ("tomorrow" if "tomorrow's" in t else "today")
        return "prayer_times", {"prayer": "all", "day": day, "city": _city_from(m.group(2))}
    m = re.fullmatch(r"(?:when(?:'s| is)|what time is|when will be|what'?s the time (?:of|for)|time (?:of|for)|"
                     r"at what time is) (?:the )?next (?:prayer|namaz|salah|azan)|next (?:prayer|namaz|salah)"
                     r"(?: time)?", t)
    if m:
        return "prayer_times", {"prayer": "next"}
    m = re.fullmatch(r"(?:when(?:'s| is)|what time is|when will be|what'?s the time (?:of|for)|time (?:of|for)|"
                     r"at what time is|when does)?\s*(?:the )?(" + _PRAYER_WORDS + r")(?: prayer| namaz| azan|"
                     r" salah)?(?: time| timing)?(?: start| begin| end)?(?: (today|tomorrow))?"
                     r"(?: (?:in|for) ([a-z .'-]+?))?(?: (today|tomorrow))?", t)
    if m and (m.group(0) != m.group(1) or t in PRETTY):       # bare "fajr" also fine
        return "prayer_times", {"prayer": m.group(1), "day": m.group(2) or m.group(4) or "today",
                                "city": _city_from(m.group(3))}
    # ---- news
    m = re.fullmatch(r"(?:what(?:'s| is) (?:the )?|tell me (?:the )?|read (?:me )?(?:the )?|give me (?:the )?|"
                     r"any |latest |top )*(?:latest |top |today'?s )?(urdu |english )?"
                     r"(pakistan |sports? |cricket |business |world |international )?(?:news|headlines)"
                     r"(?: (?:in|from) (urdu|english|pakistan|sports?|business|the world))?(?: today)?", t)
    if m:
        lang = (m.group(1) or "").strip() or ("urdu" if (m.group(3) or "") == "urdu" else "en")
        topic = (m.group(2) or "").strip() or (m.group(3) if (m.group(3) or "") not in ("urdu", "english")
                                               else "") or "top"
        topic = {"the world": "world"}.get(topic, topic)
        return "news", {"language": "ur" if lang == "urdu" else "en", "topic": topic}
    # ---- cricket
    m = re.fullmatch(r"(?:what(?:'s| is) (?:the )?|tell me (?:the )?|give me (?:the )?|check (?:the )?)?"
                     r"(?:live )?(?:([a-z ]+?) )?(?:cricket )?(?:match )?scores?(?: of (?:the )?([a-z ]+?))?"
                     r"(?: match)?", t)
    if m and ("cricket" in t or "score" in t) and "volume" not in t:
        team = (m.group(1) or m.group(2) or "").replace("cricket", "").replace("live", "").strip()
        team = "" if team in ("the", "match", "today", "latest", "current") else team
        return "cricket", {"team": team}
    if re.fullmatch(r"(?:is there )?(?:any )?(?:live )?cricket(?: match)?(?: today| now| going on)?", t):
        return "cricket", {}
    # ---- currency
    m = re.fullmatch(r"(?:what(?:'s| is) (?:the |today'?s )?|today'?s |current )?([a-z ]+?) (?:rate|price|exchange "
                     r"rate)(?: today| now| in pakistan)?(?: in ([a-z ]+))?", t)
    if m and _cur(m.group(1)):
        return "currency", {"amount": 1, "from": _cur(m.group(1)),
                            "to": _cur(m.group(2)) or ("USD" if _cur(m.group(1)) == "PKR" else "PKR")}
    m = re.fullmatch(r"(?:how much is |how much are |convert |what(?:'s| is) )?([\d,.]+)\s*(?:k\s+)?"
                     r"([a-z$ ]+?)\s+(?:in|to|into|in to)\s+([a-z ]+)", t)
    if m and _cur(m.group(2)) and _cur(m.group(3)):
        amt = m.group(1).replace(",", "")
        return "currency", {"amount": amt, "from": _cur(m.group(2)), "to": _cur(m.group(3))}
    m = re.fullmatch(r"how many ([a-z ]+?) (?:is|are|in|for) ([\d,.]+) ([a-z ]+)", t)
    if m and _cur(m.group(1)) and _cur(m.group(3)):
        return "currency", {"amount": m.group(2).replace(",", ""), "from": _cur(m.group(3)),
                            "to": _cur(m.group(1))}
    return None
