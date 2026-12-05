"""Zeichnet eine WLAN-Heatmap (RSSI) auf die Roborock-Karte.

Aufruf:
  python heatmap.py RUN [RUN ...] [-o heatmap.png] [-l "EG"] [--ap-names ap_names.json] [--max-dist 1.5]

Mehrere RUN-Ordner werden zusammengeführt (z. B. wenn eine Fahrt durch einen Neustart
in Teile zerfallen ist). Karte und Kalibrierung kommen aus dem letzten Ordner mit map.png.
"""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path

import matplotlib
import numpy as np
from PIL import Image

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402
from scipy.interpolate import griddata  # noqa: E402
from scipy.ndimage import binary_dilation, distance_transform_edt  # noqa: E402

CMAP = LinearSegmentedColormap.from_list("wifi", ["#c0392b", "#e67e22", "#f1c40f", "#27ae60", "#1e8449"])


def read_points(runs):
    rows = []
    for r in runs:
        f = Path(r) / "points.csv"
        if f.exists():
            with open(f, newline="") as fh:
                rows += [row for row in csv.DictReader(fh) if row.get("rssi") not in (None, "", "None")]
    return rows


def ap_name(bssid: str, names: dict) -> str:
    b = (bssid or "").lower()
    return next((n for k, n in names.items() if k and b.endswith(k.lower())), bssid or "?")


def stats(rows, names=None) -> dict:
    """Kennzahlen ohne Zeichnen (auch für Fahrten ohne Karte)."""
    names = names or {}
    rssi = np.array([float(r["rssi"]) for r in rows]) if rows else np.array([])
    aps = Counter(ap_name(r["bssid"], names) for r in rows)
    return {
        "points": int(len(rssi)),
        "median": float(np.median(rssi)) if len(rssi) else None,
        "worst": float(rssi.min()) if len(rssi) else None,
        "best": float(rssi.max()) if len(rssi) else None,
        "aps": [[k, round(v * 100 / len(rows))] for k, v in aps.most_common()] if rows else [],
    }


def find_map(runs):
    return next((Path(r) for r in reversed(list(runs)) if (Path(r) / "map.png").exists()
                 and (Path(r) / "calib.json").exists()), None)


def render(runs, out, label="Roborock", names=None, max_dist=1.5, vmin=-85, vmax=-45) -> dict:
    """Zeichnet die Heatmap nach `out` und gibt die Kennzahlen zurück."""
    names = names or {}
    runs = [Path(r) for r in runs]
    base = find_map(runs)
    if base is None:
        raise ValueError("keine Karte (map.png) vorhanden")
    rows = read_points(runs)
    if len(rows) < 4:
        raise ValueError(f"zu wenige Messpunkte ({len(rows)})")

    img = np.array(Image.open(base / "map.png").convert("RGB"))
    cal = json.loads((base / "calib.json").read_text())
    (v0, m0), (v1, m1), (v2, m2) = [((c["vacuum"]["x"], c["vacuum"]["y"]), (c["map"]["x"], c["map"]["y"]))
                                    for c in cal]
    sx = (m1[0] - m0[0]) / (v1[0] - v0[0])
    sy = (m2[1] - m0[1]) / (v2[1] - v0[1])
    px = np.array([(m0[0] + (float(r["x"]) - v0[0]) * sx, m0[1] + (float(r["y"]) - v0[1]) * sy) for r in rows])
    rssi = np.array([float(r["rssi"]) for r in rows])

    # Bodenfläche: alles, was nicht Hintergrundfarbe ist
    floor = np.any(np.abs(img.astype(int) - img[0, 0].astype(int)) > 12, axis=2)
    floor = binary_dilation(floor, iterations=2)
    h, w = floor.shape

    gy, gx = np.mgrid[0:h, 0:w]
    grid = griddata(px, rssi, (gx, gy), method="linear")
    grid = np.where(np.isnan(grid), griddata(px, rssi, (gx, gy), method="nearest"), grid)
    mask = floor.copy()
    if max_dist > 0:
        seen = np.zeros_like(floor)
        ix = np.clip(px.round().astype(int), 0, [w - 1, h - 1])
        seen[ix[:, 1], ix[:, 0]] = True
        mask &= distance_transform_edt(~seen) / abs(sx) <= max_dist * 1000
    grid = np.where(mask, grid, np.nan)

    ys, xs = np.where(floor)
    pad = 30
    y0, y1 = max(ys.min() - pad, 0), min(ys.max() + pad, h)
    x0, x1 = max(xs.min() - pad, 0), min(xs.max() + pad, w)
    fig, ax = plt.subplots(figsize=(12, 12 * (y1 - y0) / (x1 - x0) + 1.2), dpi=110)
    ax.imshow(np.dot(img[..., :3], [0.3, 0.59, 0.11]), cmap="gray", alpha=0.35)
    im = ax.imshow(grid, cmap=CMAP, vmin=vmin, vmax=vmax, alpha=0.75)
    ax.scatter(px[:, 0], px[:, 1], s=4, c="black", alpha=0.25, linewidths=0)
    ax.set_xlim(x0, x1)
    ax.set_ylim(y1, y0)
    ax.axis("off")
    cb = fig.colorbar(im, ax=ax, fraction=0.03, pad=0.01)
    cb.set_label("WLAN-Signal (dBm)  ·  ab -70 wird es knapp, ab -75 unzuverlässig")
    s = stats(rows, names)
    share = ", ".join(f"{k} {v} %" for k, v in s["aps"])
    grey = (f"  ·  grau = kein Messpunkt im Umkreis von {max_dist:g} m".replace(".", ",")) if max_dist > 0 else ""
    ax.set_title(f"WLAN-Abdeckung – {label}  ·  {s['points']} Messpunkte  ·  "
                 f"Median {s['median']:.0f} dBm, schlechtester {s['worst']:.0f} dBm\n"
                 f"verbunden mit: {share}{grey}", fontsize=11)
    fig.tight_layout()
    fig.savefig(out, bbox_inches="tight")
    plt.close(fig)
    return s


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("runs", nargs="+", type=Path, help="Fahrt-Ordner mit points.csv")
    p.add_argument("-o", "--out", type=Path, help="Ausgabe-PNG (Standard: <letzter RUN>/heatmap.png)")
    p.add_argument("-l", "--label", default="Roborock", help="Bezeichnung im Titel, z. B. Stockwerk")
    p.add_argument("--ap-names", type=Path, help="JSON {MAC-Endung: Name}, z. B. {\"79:da\": \"Flur EG\"}")
    p.add_argument("--max-dist", type=float, default=1.5,
                   help="Flächen weiter als so viele Meter vom nächsten Messpunkt bleiben grau (0 = alles einfärben)")
    p.add_argument("--vmin", type=float, default=-85)
    p.add_argument("--vmax", type=float, default=-45)
    a = p.parse_args()
    names = json.loads(a.ap_names.read_text(encoding="utf-8")) if a.ap_names else {}
    out = a.out or a.runs[-1] / "heatmap.png"
    try:
        render(a.runs, out, a.label, names, a.max_dist, a.vmin, a.vmax)
    except ValueError as e:
        raise SystemExit(str(e))
    print("saved", out)


if __name__ == "__main__":
    main()
