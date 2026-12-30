import csv
import io
import json
import urllib.request
from datetime import datetime, timezone

STAC_URL = "https://data.geo.admin.ch/api/stac/v1/collections/ch.meteoschweiz.ogd-local-forecasting"

SPOTS = {
    "saillon":    {"lat": 46.1703, "lon": 7.1877, "ele": 468,  "zip": "1913"},
    "ovronnaz":   {"lat": 46.2014, "lon": 7.1636, "ele": 1350, "zip": "1911"},
    "jorasse":    {"lat": 46.2128, "lon": 7.1512, "ele": 1940, "zip": None},
    "tzoumaz":    {"lat": 46.1436, "lon": 7.2292, "ele": 1500, "zip": "1918"},
    "savoleyres": {"lat": 46.1189, "lon": 7.2261, "ele": 2354, "zip": None},
}

PARAMS = [
    "tre200h0", "rre150h0", "fu3010h0", "fu3010h1", "jww003i0",
    "jp2000d0", "tre200pn", "tre200px", "rka150p0"
]

def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "MeteoSaillonBot/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))

def get_csv_rows(url):
    req = urllib.request.Request(url, headers={"User-Agent": "MeteoSaillonBot/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        text = r.read().decode("latin1")
    return list(csv.DictReader(io.StringIO(text), delimiter=";"))

def find_closest_points(meta_url):
    rows = get_csv_rows(meta_url)
    mapping = {}
    for key, cfg in SPOTS.items():
        best_id, best_score = None, 1e18
        for row in rows:
            pid = row.get("point_id") or row.get("nat_abbr") or list(row.values())[0]
            try:
                lat = float(row.get("point_coordinates_wgs84_lat") or row.get("lat") or 0)
                lon = float(row.get("point_coordinates_wgs84_lon") or row.get("lon") or 0)
                ele = float(row.get("point_height_masl") or row.get("elevation") or 0)
            except ValueError:
                continue
            if lat == 0 or lon == 0:
                continue
            dist2 = ((lat - cfg["lat"]) * 111000) ** 2 + ((lon - cfg["lon"]) * 77000) ** 2
            ele_diff = abs(ele - cfg["ele"]) * 15
            score = dist2 + ele_diff ** 2
            if score < best_score:
                best_score = score
                best_id = pid
        mapping[key] = best_id
    return mapping

def main():
    col = get_json(STAC_URL)
    assets = col.get("assets", {})
    meta_url = None
    for k, v in assets.items():
        if "meta_point" in k:
            meta_url = v["href"]
            break
    if not meta_url:
        raise RuntimeError("Fichier meta_point introuvable")

    spot_pids = find_closest_points(meta_url)
    target_pids = set(spot_pids.values())

    items = get_json(STAC_URL + "/items?limit=1").get("features", [])
    if not items:
        raise RuntimeError("Aucun item STAC disponible")
    item_assets = items[0].get("assets", {})

    raw = {pid: {} for pid in target_pids}
    for param in PARAMS:
        asset_url = None
        for k, v in item_assets.items():
            if param in k and k.endswith(".csv"):
                asset_url = v["href"]
                break
        if not asset_url:
            continue
        for row in get_csv_rows(asset_url):
            pid = row.get("point_id") or list(row.values())[0]
            if pid not in target_pids:
                continue
            ts = row.get("Date") or row.get("reference_timestamp") or list(row.values())[1]
            val = row.get(param) or list(row.values())[-1]
            try:
                raw[pid].setdefault(ts, {})[param] = float(val)
            except (ValueError, TypeError):
                pass

    out = {"updated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "spots": {}}
    for key, pid in spot_pids.items():
        series = raw.get(pid, {})
        hourly, daily = [], {}
        for ts in sorted(series.keys()):
            d = series[ts]
            if "tre200h0" in d:
                hourly.append({
                    "t": ts,
                    "temp": d.get("tre200h0"),
                    "precip": d.get("rre150h0", 0),
                    "wind": d.get("fu3010h0", 0),
                    "gust": d.get("fu3010h1", 0),
                    "icon": int(d.get("jww003i0", 2))
                })
            if "tre200px" in d or "tre200pn" in d:
                day_key = ts[:8]
                daily[day_key] = {
                    "date": day_key,
                    "tmin": d.get("tre200pn"),
                    "tmax": d.get("tre200px"),
                    "precip": d.get("rka150p0", 0),
                    "icon": int(d.get("jp2000d0", 2))
                }
        gusts_by_day = {}
        for h in hourly:
            dk = h["t"][:8]
            gusts_by_day[dk] = max(gusts_by_day.get(dk, 0), h["gust"] or 0)
        daily_list = []
        for dk in sorted(daily.keys())[:7]:
            item = daily[dk]
            item["gust"] = round(gusts_by_day.get(dk, 0))
            daily_list.append(item)

        out["spots"][key] = {"point_id": pid, "hourly": hourly, "daily": daily_list}

    with open("meteo.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))

if __name__ == "__main__":
    main()
