#!/usr/bin/env python3
"""Build /nyc-subway-crime-by-station from NYPD + MTA open data.

Rerun each quarter when NYPD publishes new year-to-date complaint data:

    python3 scripts/subway_crime/build.py --end 2026-09-30
    python3 scripts/subway_crime/build.py --end 2026-12-31 --refresh   # refetch

Inputs (cached under data/subway_crime/, which is git- and vercel-ignored):
  - NYPD Complaint Data Current YTD (5uac-w243), rows with a subway station name
  - MTA Subway Hourly Ridership, beginning 2025 (5wq4-mkjj), summed per station
  - MTA Subway Service Lines (s692-irgq) and Borough Boundaries (gthc-hcne), map shapes

Outputs:
  - site/assets/subway-crime/data.json      (map + interactive lists)
  - site/assets/subway-crime/stations.csv   (downloadable full table)
  - site/nyc-subway-crime-by-station.html   (rendered from template.html)

Crime definition matches the New York Post's December 2026 analysis: murder,
rape, sex crimes, robbery, felony assault and misdemeanor assault.
Stdlib only.
"""
import argparse, collections, hashlib, csv, datetime as dt, html, json, math, re, urllib.parse, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
CACHE = ROOT / "data" / "subway_crime"
OUT_ASSETS = ROOT / "site" / "assets" / "subway-crime"
OUT_PAGE = ROOT / "site" / "nyc-subway-crime-by-station.html"

OFFENSES = ["MURDER & NON-NEGL. MANSLAUGHTER", "RAPE", "SEX CRIMES", "ROBBERY",
            "FELONY ASSAULT", "ASSAULT 3 & RELATED OFFENSES"]
MIX_LABELS = ["Murder", "Rape", "Sex crimes", "Robbery", "Felony assault", "Misdemeanor assault"]
LINE_COLORS = {**dict.fromkeys("123", "#ee352e"), **dict.fromkeys("456", "#00933c"), "7": "#b933ad",
               **dict.fromkeys("ACE", "#0039a6"), **dict.fromkeys("BDFM", "#ff6319"), "G": "#6cbe45",
               **dict.fromkeys("JZ", "#996633"), "L": "#a7a9ac", **dict.fromkeys("NQRW", "#fccc0a")}


def get(url, params, name, refresh):
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / name
    if f.exists() and not refresh:
        return json.loads(f.read_text())
    q = url + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(q, headers={"User-Agent": "nycpropertyintel-subway-crime/1.0"})
    with urllib.request.urlopen(req, timeout=300) as r:
        body = r.read()
    f.write_bytes(body)
    return json.loads(body)


def dp(pts, eps):
    """Douglas-Peucker line simplification."""
    if len(pts) < 3:
        return pts
    a, b = pts[0], pts[-1]
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(dx, dy) or 1e-12
    i, dm = 0, 0.0
    for k in range(1, len(pts) - 1):
        p = pts[k]
        d = abs(dy * p[0] - dx * p[1] + b[0] * a[1] - b[1] * a[0]) / L
        if d > dm:
            i, dm = k, d
    if dm > eps:
        return dp(pts[: i + 1], eps)[:-1] + dp(pts[i:], eps)
    return [a, b]


def rnd(ps):
    return [[round(x, 4), round(y, 4)] for x, y in ps]


def dist(a, b, c, d):
    return math.hypot((a - c) * 111000, (b - d) * 111000 * math.cos(math.radians(40.7)))


def lines_of(name):
    g = [x.strip() for m in re.findall(r"\(([^)]*)\)", name) for x in m.split(",")]
    return [x for x in dict.fromkeys(g) if x in LINE_COLORS]


def short(name):
    return re.sub(r"\s*\([^)]*\)", "", name).replace("/Port Authority Bus Terminal", "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2026-01-01")
    ap.add_argument("--end", default="2026-09-30", help="last day of NYPD's latest quarterly release")
    ap.add_argument("--refresh", action="store_true", help="refetch instead of using the cache")
    a = ap.parse_args()
    tag = f"{a.start}_{a.end}"

    crimes = get("https://data.cityofnewyork.us/resource/5uac-w243.json", {
        "$select": "cmplnt_num,station_name,ofns_desc,cmplnt_fr_dt,boro_nm,latitude,longitude",
        "$where": f"station_name != '(null)' AND cmplnt_fr_dt between '{a.start}T00:00:00' and '{a.end}T23:59:59' "
                  f"AND ofns_desc in ({','.join(repr(o) for o in OFFENSES)})",
        "$limit": 50000}, f"crimes_{tag}.json", a.refresh)
    end_excl = (dt.date.fromisoformat(a.end) + dt.timedelta(days=1)).isoformat()
    rides = get("https://data.ny.gov/resource/5wq4-mkjj.json", {
        "$select": "station_complex_id,station_complex,borough,avg(latitude) as lat,avg(longitude) as lon,sum(ridership) as rides",
        "$where": f"transit_timestamp >= '{a.start}T00:00:00' AND transit_timestamp < '{end_excl}T00:00:00'",
        "$group": "station_complex_id,station_complex,borough", "$limit": 5000}, f"rides_{tag}.json", a.refresh)
    boro_geo = get("https://data.cityofnewyork.us/resource/gthc-hcne.geojson", None, "boroughs.geojson", False)
    line_geo = get("https://data.ny.gov/resource/s692-irgq.geojson", {"$limit": 5000}, "lines.geojson", False)

    # ── stations (MTA complexes) ──
    cx = {}
    for r in rides:
        k = r["station_complex_id"]
        if k in cx:
            cx[k]["r"] += float(r["rides"])
            continue
        cx[k] = dict(id=k, n=r["station_complex"], b=r["borough"], y=float(r["lat"]), x=float(r["lon"]),
                     r=float(r["rides"]), crimes=[])

    # ── match each NYPD station name to an MTA complex ──
    # Majority vote of nearest complex per (name, borough). Where one NYPD name
    # covers several same-named stations (e.g. "125 STREET"), match per complaint.
    def nearest(la, lo, cands):
        return min(cands, key=lambda i: dist(la, lo, cx[i]["y"], cx[i]["x"]))
    allc = list(cx)
    votes = collections.defaultdict(collections.Counter)
    for c in crimes:
        votes[(c["station_name"], c["boro_nm"])][nearest(float(c["latitude"]), float(c["longitude"]), allc)] += 1
    tok = lambda i: cx[i]["n"].split(" ")[0].split("-")[0]
    ambig = set()
    for key, v in votes.items():
        top = [i for i, n in v.most_common() if n >= 3]
        if len(top) > 1 and len({tok(i) for i in top}) < len(top):
            ambig.add(key)
    for c in crimes:
        key = (c["station_name"], c["boro_nm"])
        i = nearest(float(c["latitude"]), float(c["longitude"]), list(votes[key])) if key in ambig \
            else votes[key].most_common(1)[0][0]
        cx[i]["crimes"].append(c)

    total_r = sum(s["r"] for s in cx.values())
    total_c = len(crimes)
    avg = total_r / total_c
    st = []
    for s in cx.values():
        m = collections.Counter(c["ofns_desc"] for c in s["crimes"])
        k = len(s["crimes"])
        st.append(dict(n=s["n"], b=s["b"], y=round(s["y"], 5), x=round(s["x"], 5), r=round(s["r"]),
                       c=k, m=[m.get(o, 0) for o in OFFENSES],
                       per=(s["r"] / k) if k else None, xr=(avg / (s["r"] / k)) if k else 0))

    # ── lines by borough ──
    lb = {}
    for s in st:
        for l in lines_of(s["n"]):
            e = lb.setdefault((l, s["b"]), dict(l=l, b=s["b"], c=0, r=0, n=0))
            e["c"] += s["c"]; e["r"] += s["r"]; e["n"] += 1
    lines_rank = sorted([e | {"xr": avg / (e["r"] / e["c"])} for e in lb.values() if e["c"] >= 20],
                        key=lambda e: -e["xr"])

    # ── outputs: data.json + csv ──
    OUT_ASSETS.mkdir(parents=True, exist_ok=True)
    boros = []
    for f in boro_geo["features"]:
        polys = []
        for poly in f["geometry"]["coordinates"]:
            r0 = poly[0]; h = len(r0) // 2
            ring = dp(r0[: h + 1], 0.0005)[:-1] + dp(r0[h:], 0.0005)
            if len(ring) >= 4:
                polys.append(rnd(ring))
        boros.append(dict(n=f["properties"]["boroname"], p=polys))
    lines_geo = [dict(s=f["properties"]["service"], g=[rnd(dp(s, 0.0003)) for s in f["geometry"]["coordinates"]])
                 for f in line_geo["features"]]
    end_label = dt.date.fromisoformat(a.end).strftime("%B %-d, %Y")
    window = f"{dt.date.fromisoformat(a.start):%B} – {dt.date.fromisoformat(a.end):%B %Y}"
    data = dict(window=window, end=a.end, totalRides=round(total_r), totalCrimes=total_c,
                stations=[{k: s[k] for k in ("n", "b", "y", "x", "r", "c", "m")} for s in st],
                boros=boros, lines=lines_geo)
    (OUT_ASSETS / "data.json").write_text(json.dumps(data, separators=(",", ":")))
    with open(OUT_ASSETS / "stations.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["station", "borough", "lines", "crimes", "entries", "entries_per_crime", "times_subway_rate",
                    # murder omitted: NYPD publishes no station locations for it
                    *[l.lower().replace(" ", "_") for l in MIX_LABELS[1:]], "latitude", "longitude"])
        for s in sorted(st, key=lambda s: (-s["c"], s["n"])):  # by count: rate alone puts 4-crime stops on top
            w.writerow([s["n"], s["b"], " ".join(lines_of(s["n"])), s["c"], s["r"],
                        round(s["per"]) if s["per"] else "", round(s["xr"], 2), *s["m"][1:], s["y"], s["x"]])

    # ── render page ──
    E = html.escape
    fmt = lambda v: f"{round(v):,}"
    bul = lambda l: f'<span class="sc-bul" style="background:{LINE_COLORS[l]};color:{"#111" if LINE_COLORS[l]=="#fccc0a" else "#fff"}">{E(l)}</span>'
    buls = lambda n: "".join(bul(l) for l in lines_of(n))
    rate = sorted([s for s in st if s["c"] >= 10], key=lambda s: -s["xr"])
    raw = sorted(st, key=lambda s: -s["c"])[:12]

    def rank_rows(rows, val, lab, mx):
        return "\n".join(
            f'<li><span class="sc-n">{i}</span><div><div class="sc-nm">{E(short(s["n"]))} {buls(s["n"])}</div>'
            f'<div class="sc-meta">{E(s["b"])} · {s["c"]} crimes · 1 per {fmt(s["per"])} entries</div>'
            f'<div class="sc-bar"><i style="width:{val(s)/mx*100:.1f}%"></i></div></div><span class="sc-x">{lab(s)}</span></li>'
            for i, s in enumerate(rows, 1))

    top_rate = rank_rows(rate[:25], lambda s: s["xr"], lambda s: f'{s["xr"]:.1f}×', rate[0]["xr"])
    top_raw = rank_rows(raw, lambda s: s["c"], lambda s: str(s["c"]), raw[0]["c"])
    top_lines = "\n".join(
        f'<li><span class="sc-n">{i}</span><div><div class="sc-nm">{bul(e["l"])} {E(e["b"])}</div>'
        f'<div class="sc-meta">{e["n"]} stations · {e["c"]} crimes · 1 per {fmt(e["r"]/e["c"])} entries</div>'
        f'<div class="sc-bar"><i style="width:{e["xr"]/lines_rank[0]["xr"]*100:.1f}%"></i></div></div><span class="sc-x">{e["xr"]:.1f}×</span></li>'
        for i, e in enumerate(lines_rank[:12], 1))
    xlab = lambda s: f'{s["xr"]:.1f}×' if s["c"] else "—"
    full_rows = "\n".join(
        f'<tr data-b="{E(s["b"])}"><td>{E(short(s["n"]))} {buls(s["n"])}</td><td>{E(s["b"])}</td>'
        f'<td data-v="{s["c"]}">{s["c"]}</td><td data-v="{s["r"]}">{fmt(s["r"])}</td>'
        f'<td data-v="{s["per"] or 1e12:.0f}">{fmt(s["per"]) if s["per"] else "—"}</td>'
        f'<td data-v="{s["xr"]:.3f}">{xlab(s)}</td></tr>'
        for s in sorted(st, key=lambda s: (-s["c"], s["n"])))

    top = rate[0]
    by_name = {short(s["n"]) + "|" + s["b"]: s for s in st}
    bronx_top10 = sum(1 for s in rate[:10] if s["b"] == "Bronx")
    vals = {
        "END_LABEL": end_label, "SHORT_WINDOW": f"{dt.date.fromisoformat(a.start):%b}–{dt.date.fromisoformat(a.end):%b %Y}", "WINDOW": window, "END_ISO": a.end,
        "TODAY_ISO": dt.date.today().isoformat(), "TODAY_LABEL": dt.date.today().strftime("%B %-d, %Y"),
        "TOTAL_CRIMES": fmt(total_c), "TOTAL_RIDES_M": f"{total_r/1e6:,.0f}", "AVG": fmt(avg),
        "TOP_NAME": E(short(top["n"])), "TOP_LINES": E(", ".join(lines_of(top["n"]))), "TOP_BORO": E(top["b"]),
        "TOP_PER": fmt(top["per"]), "TOP_X": f'{top["xr"]:.1f}', "TOP_C": str(top["c"]),
        "N_STATIONS": str(len(st)), "BRONX_TOP10": str(bronx_top10),
        "TOP_LINE": f'{lines_rank[0]["l"]} train in the {lines_rank[0]["b"]}', "TOP_LINE_X": f'{lines_rank[0]["xr"]:.1f}',
        "RAW_TOP": E(short(raw[0]["n"])), "RAW_TOP_C": str(raw[0]["c"]), "RAW_TOP_X": f'{raw[0]["xr"]:.1f}',
        "RATE_LIST": top_rate, "RAW_LIST": top_raw, "LINE_LIST": top_lines, "FULL_ROWS": full_rows,
        "MISD_PCT": f'{sum(s["m"][5] for s in st)/total_c*100:.0f}',
        "SUTPHIN_C": str(by_name.get("Sutphin Blvd|Queens", {}).get("c", "")),
        "SUTPHIN_PER": fmt(by_name["Sutphin Blvd|Queens"]["per"]) if "Sutphin Blvd|Queens" in by_name else "",
        "GC_C": str(by_name.get("149 St-Grand Concourse|Bronx", {}).get("c", "")),
        "GC_PER": fmt(by_name["149 St-Grand Concourse|Bronx"]["per"]) if "149 St-Grand Concourse|Bronx" in by_name else "",
        "BJ_C": str(by_name.get("Broadway Junction|Brooklyn", {}).get("c", "")),
        "BJ_PER": fmt(by_name["Broadway Junction|Brooklyn"]["per"]) if "Broadway Junction|Brooklyn" in by_name else "",
        # Cloudflare caches /assets/* for a year: version links by content hash.
        "DATA_VER": hashlib.sha1((OUT_ASSETS / "data.json").read_bytes()).hexdigest()[:10],
        "CSV_VER": hashlib.sha1((OUT_ASSETS / "stations.csv").read_bytes()).hexdigest()[:10],
        "CSV_KB": f'{(OUT_ASSETS / "stations.csv").stat().st_size/1024:.0f}',
    }
    page = (HERE / "template.html").read_text()
    for k, v in vals.items():
        page = page.replace("{{" + k + "}}", v)
    left = re.findall(r"\{\{[A-Z_0-9]+\}\}", page)
    assert not left, f"unfilled placeholders: {left}"
    OUT_PAGE.write_text(page)
    print(f"stations={len(st)} crimes={total_c} rides={total_r:,.0f} avg=1/{avg:,.0f} top={top['n']} {top['xr']:.1f}x")
    print("top10:", [(short(s["n"]), s["b"], round(s["xr"], 1)) for s in rate[:10]])
    print("lines:", [(e["l"], e["b"], round(e["xr"], 1)) for e in lines_rank[:6]])


if __name__ == "__main__":
    main()
