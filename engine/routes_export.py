"""Truck routes for the map on tab 4 -> dashboard/data/routes.json (run by hand on the Mac; not in the daily run).
Routing: Valhalla, public FOSSGIS server (OpenStreetMap data), truck profile, no key. At most 1 request a second.
Hospitals: CMS Hospital General Information (acute care, with emergency services) + CMS Provider of Services beds,
placed at the Census ZIP code center (approximate). Manufacturers: the client's 4 partners, city center of the site
named on each company's website (Afton: Virginia Governor release). Run: python -m engine.routes_export"""
import csv
import itertools
import json
import math
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CTX = ROOT / "data" / "context"
API = "https://valhalla1.openstreetmap.de/route"
MFR = [("AL", "Alcami", "Charleston, SC", "SC", 32.7765, -79.9311), ("TF", "Thermo Fisher", "Greenville, NC", "NC", 35.6127, -77.3664),
       ("AF", "Afton Scientific", "Charlottesville, VA", "VA", 38.0293, -78.4767), ("SG", "Singota", "Bloomington, IN", "IN", 39.1653, -86.5264)]
N_CLUSTERS, TOP_CLUSTERS, STOPS = 40, 6, 5


def hav(a, b):
    r = math.pi / 180
    h = math.sin((b[0] - a[0]) * r / 2) ** 2 + math.cos(a[0] * r) * math.cos(b[0] * r) * math.sin((b[1] - a[1]) * r / 2) ** 2
    return 3959 * 2 * math.asin(math.sqrt(h))


def hospitals():
    z = {}
    for r in csv.DictReader(open(CTX / "census_zcta_2024.txt", encoding="utf-8"), delimiter="\t"):
        r = {k.strip(): v for k, v in r.items()}
        z[r["GEOID"]] = (float(r["INTPTLAT"]), float(r["INTPTLONG"]))
    beds = {x["id"]: int(float(x["beds"])) for x in json.load(open(CTX / "cms_pos_beds_2026q3.json")) if x.get("beds") not in (None, "")}
    out = []
    for r in csv.DictReader(open(CTX / "cms_hospital_general_info.csv", encoding="utf-8-sig")):
        if r["Hospital Type"] != "Acute Care Hospitals" or r["Emergency Services"] != "Yes":
            continue
        ll = z.get(r["ZIP Code"].strip()[:5].zfill(5))
        if not ll or r["State"] in ("AK", "HI", "PR", "GU", "VI", "MP", "AS"):
            continue
        out.append({"id": r["Facility ID"], "name": r["Facility Name"].title(), "city": r["City/Town"].title(), "st": r["State"],
                    "own": r["Hospital Ownership"], "beds": beds.get(r["Facility ID"]), "lat": round(ll[0], 4), "lon": round(ll[1], 4)})
    return out


def kmeans(pts, k, it=40):
    cs = [pts[i * len(pts) // k] for i in range(k)]
    for _ in range(it):
        g = [[] for _ in range(k)]
        for p in pts:
            g[min(range(k), key=lambda i: (p[0] - cs[i][0]) ** 2 + ((p[1] - cs[i][1]) * math.cos(math.radians(p[0]))) ** 2)].append(p)
        cs = [(sum(p[0] for p in x) / len(x), sum(p[1] for p in x) / len(x)) if x else cs[i] for i, x in enumerate(g)]
    return cs


def decode(s, prec=6):
    out, i, lat, lon = [], 0, 0, 0
    while i < len(s):
        for j in (0, 1):
            sh, res = 0, 0
            while True:
                b = ord(s[i]) - 63; i += 1; res |= (b & 0x1f) << sh; sh += 5
                if b < 0x20:
                    break
            d = ~(res >> 1) if res & 1 else res >> 1
            if j == 0:
                lat += d
            else:
                lon += d
        out.append((lat / 10 ** prec, lon / 10 ** prec))
    return out


CACHE = CTX / "valhalla_cache.json"
_C = json.load(open(CACHE)) if CACHE.exists() else {}


def leg(a, b):
    """One truck leg a -> b. The public server allows 1,500 km a request: a longer leg is split at its midpoint."""
    ck = json.dumps([a, b])
    if ck in _C:
        return _C[ck]
    try:
        out = _route([a, b])
    except urllib.error.HTTPError as e:
        if e.code != 400:
            raise
        m = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        x, y = leg(a, m), leg(m, b)
        out = {"miles": x["miles"] + y["miles"], "hours": x["hours"] + y["hours"], "toll_miles": x["toll_miles"] + y["toll_miles"],
               "has_toll": x["has_toll"] or y["has_toll"], "inter": x["inter"] + y["inter"], "shape": x["shape"] + y["shape"], "split": True}
    _C[ck] = out
    CACHE.write_text(json.dumps(_C))
    return out


def route(locs):
    L = [leg(tuple(a), tuple(b)) for a, b in zip(locs, locs[1:])]
    mi = sum(x["miles"] for x in L)
    return {"miles": round(mi, 1), "hours": round(sum(x["hours"] for x in L), 2), "toll_miles": round(sum(x["toll_miles"] for x in L), 1),
            "has_toll": any(x["has_toll"] for x in L), "interstate_share": round(sum(x["inter"] for x in L) / mi, 2) if mi else 0,
            "legs": [round(x["miles"], 1) for x in L], "split": any(x.get("split") for x in L), "shape": [p for x in L for p in x["shape"]]}


def _route(locs):
    body = json.dumps({"locations": [{"lat": a, "lon": b} for a, b in locs], "costing": "truck", "units": "miles", "directions_type": "maneuvers"}).encode()
    for t in range(6):
        try:
            time.sleep(1.2)
            r = json.load(urllib.request.urlopen(urllib.request.Request(API, data=body, headers={"Content-Type": "application/json", "User-Agent": "launch-radar-engine"}), timeout=120))
            break
        except urllib.error.HTTPError as e:
            if e.code == 400 or t == 5:
                raise
            time.sleep(10 * (t + 1))
        except Exception:  # noqa: BLE001
            if t == 5:
                raise
            time.sleep(10 * (t + 1))
    tr = r["trip"]
    toll = inter = 0.0
    shape = []
    for lg in tr["legs"]:
        for m in lg["maneuvers"]:
            if m.get("toll"):
                toll += m["length"]
            if any(n.replace(" ", "").replace("-", "").upper().startswith("I") and n.replace(" ", "").replace("-", "")[1:2].isdigit() for n in m.get("street_names", [])):
                inter += m["length"]
        pts = decode(lg["shape"])
        shape += pts[:: max(1, len(pts) // 60)]
    s = tr["summary"]
    return {"miles": s["length"], "hours": s["time"] / 3600, "toll_miles": toll, "has_toll": s["has_toll"], "inter": inter,
            "shape": [[round(a, 4), round(b, 4)] for a, b in shape]}


def main():
    H = hospitals()
    cs = kmeans([(h["lat"], h["lon"]) for h in H], N_CLUSTERS)
    for h in H:
        h["cl"] = min(range(len(cs)), key=lambda i: hav((h["lat"], h["lon"]), cs[i]))
    groups = {}
    for h in H:
        groups.setdefault(h["cl"], []).append(h)
    rank = sorted(groups, key=lambda c: -sum(h["beds"] or 0 for h in sorted(groups[c], key=lambda h: -(h["beds"] or 0))[:STOPS]))[:TOP_CLUSTERS]
    clusters, pairs = [], []
    for c in rank:
        stops = sorted(groups[c], key=lambda h: -(h["beds"] or 0))[:STOPS]
        name = max(set(h["st"] for h in groups[c]), key=lambda s: sum(1 for h in groups[c] if h["st"] == s))
        clusters.append({"id": c, "label": f"{stops[0]['city']}, {stops[0]['st']} area", "state": name, "n": len(groups[c]), "stops": [h["id"] for h in stops],
                         "center": [round(cs[c][0], 3), round(cs[c][1], 3)]})
    for k, nm, site, st, la, lo in MFR:
        for cl in clusters:
            stops = [next(h for h in H if h["id"] == i) for i in cl["stops"]]
            best = min(itertools.permutations(stops), key=lambda o: hav((la, lo), (o[0]["lat"], o[0]["lon"])) + sum(hav((a["lat"], a["lon"]), (b["lat"], b["lon"])) for a, b in zip(o, o[1:])))
            one = route([(la, lo)] + [(h["lat"], h["lon"]) for h in best])
            back = route([(best[-1]["lat"], best[-1]["lon"]), (la, lo)])
            sep = [route([(la, lo), (h["lat"], h["lon"])]) for h in best]
            for s in sep:
                s.pop("shape")
            near = min(((m[1], hav((best[-1]["lat"], best[-1]["lon"]), (m[4], m[5]))) for m in MFR if m[0] != k), key=lambda x: x[1])
            pairs.append({"mfr": k, "cl": cl["id"], "order": [h["id"] for h in best], "one": one, "back": {"miles": back["miles"], "hours": back["hours"]},
                          "sep": [{"miles": s["miles"], "hours": s["hours"], "toll_miles": s["toll_miles"], "interstate_share": s["interstate_share"]} for s in sep],
                          "return_near": {"site": near[0], "miles_straight": round(near[1])} if near[1] <= 150 else None})
            print(k, cl["label"], one["miles"], "mi", one["hours"], "h")
    meta = {"routing": "Valhalla (OpenStreetMap data), public FOSSGIS server, truck profile, no key", "date": time.strftime("%Y-%m-%d"),
            "hospitals": "CMS Hospital General Information (Oct 2026) acute care with emergency services; beds from CMS Provider of Services (Q3 2026); location = Census ZIP code center (approximate)",
            "split": "a leg longer than 1,500 km is split at its midpoint (public server limit)",
            "manufacturers": "city center of the site named on each company's website (Afton Scientific: Virginia Governor release, Oct 2024)",
            "clusters": f"k-means on hospital locations ({N_CLUSTERS} groups); top {TOP_CLUSTERS} by beds of the {STOPS} largest hospitals; stops = those {STOPS} hospitals"}
    hs = [[h["id"], h["name"], h["city"], h["st"], h["beds"], h["lat"], h["lon"], h["cl"], h["own"]] for h in H]
    (ROOT / "dashboard" / "data" / "routes.json").write_text(json.dumps({"meta": meta, "mfr": [list(m) for m in MFR], "clusters": clusters, "pairs": pairs,
                                                                         "hcols": ["id", "name", "city", "st", "beds", "lat", "lon", "cl", "own"], "hospitals": hs}, separators=(",", ":")))
    print(len(H), "hospitals;", len(pairs), "routes")


if __name__ == "__main__":
    main()
