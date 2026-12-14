"""One-off: Natural Earth 110m countries (public domain) -> SVG paths for the dashboard world map,
and the country list (ISO3 -> name) the engine's AI step checks its tags against.

Run: python3 build_world.py <path to ne_110m_admin_0_countries.geojson> <engine repo>
Writes ./data/world.json and <engine repo>/config/countries.json.
Projection: Equal Earth (equal area, so country sizes are fair).
"""
import json
import math
import sys
from pathlib import Path

# small countries that the 110m map has no shape for, but that pharma news names often
EXTRA = {"SGP": "Singapore", "HKG": "Hong Kong", "MLT": "Malta", "BHR": "Bahrain", "MUS": "Mauritius",
         "MCO": "Monaco", "LIE": "Liechtenstein", "AND": "Andorra", "BRB": "Barbados", "MDV": "Maldives",
         "SYC": "Seychelles", "CPV": "Cabo Verde", "COM": "Comoros", "STP": "Sao Tome and Principe"}
A1, A2, A3, A4 = 1.340264, -0.081106, 0.000893, 0.003796
M = math.sqrt(3) / 2


def equal_earth(lon, lat):
    l, p = math.radians(lon), math.radians(lat)
    t = math.asin(M * math.sin(p))
    t2 = t * t
    t6 = t2 * t2 * t2
    x = l * math.cos(t) / (M * (A1 + 3 * A2 * t2 + t6 * (7 * A3 + 9 * A4 * t2)))
    y = t * (A1 + A2 * t2 + t6 * (A3 + A4 * t2))
    return x, y


def main(src, engine):
    g = json.loads(Path(src).read_text())
    xmax = equal_earth(180, 0)[0]
    ymax = equal_earth(0, 90)[1]
    W = 1000
    s = W / (2 * xmax)
    H = round(2 * ymax * s)
    shapes, names = [], {}
    for f in g["features"]:
        p = f["properties"]
        iso = p["ISO_A3"] if p["ISO_A3"] != "-99" else p["ADM0_A3"]
        if iso == "ATA":                         # Antarctica: no pharma news, a lot of space
            continue
        names[iso] = p["NAME"]
        geom = f["geometry"]
        polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
        d = []
        for poly in polys:
            for ring in poly:
                pts = []
                for lon, lat in ring:
                    x, y = equal_earth(lon, lat)
                    pts.append(f"{(x + xmax) * s:.1f},{(ymax - y) * s:.1f}")
                d.append("M" + "L".join(pts) + "Z")
        shapes.append({"iso": iso, "name": p["NAME"], "d": "".join(d)})
    names.update({k: v for k, v in EXTRA.items() if k not in names})
    out = Path(__file__).parent / "data"
    (out / "world.json").write_text(json.dumps({"w": W, "h": H, "shapes": shapes}, separators=(",", ":")))
    (Path(engine) / "config" / "countries.json").write_text(json.dumps(dict(sorted(names.items())), indent=1, ensure_ascii=False))
    print(len(shapes), "shapes,", len(names), "names, size", (out / "world.json").stat().st_size)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
