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

# --- Karte + Kalibrierung (Roboter-Koordinaten in mm -> Kartenpixel) ---
base = next((r for r in reversed(a.runs) if (r / "map.png").exists()), None)
if base is None:
    raise SystemExit("Kein RUN-Ordner mit map.png gefunden - ggf. mit getmap.py nachholen.")
img = np.array(Image.open(base / "map.png").convert("RGB"))
cal = json.loads((base / "calib.json").read_text())
(v0, m0), (v1, m1), (v2, m2) = [((c["vacuum"]["x"], c["vacuum"]["y"]), (c["map"]["x"], c["map"]["y"])) for c in cal]
sx = (m1[0] - m0[0]) / (v1[0] - v0[0])
sy = (m2[1] - m0[1]) / (v2[1] - v0[1])


def to_px(x, y):
    return m0[0] + (x - v0[0]) * sx, m0[1] + (y - v0[1]) * sy


# --- Messpunkte ---
rows = []
for r in a.runs:
    with open(r / "points.csv", newline="") as f:
        rows += [row for row in csv.DictReader(f) if row["rssi"] not in ("", "None")]
if len(rows) < 4:
    raise SystemExit(f"Zu wenige Messpunkte ({len(rows)}).")
px = np.array([to_px(float(r["x"]), float(r["y"])) for r in rows])
rssi = np.array([float(r["rssi"]) for r in rows])
names = json.loads(a.ap_names.read_text(encoding="utf-8")) if a.ap_names else {}
aps = [next((n for k, n in names.items() if r["bssid"].lower().endswith(k.lower())), r["bssid"]) for r in rows]

# --- Bodenfläche: alles, was nicht Hintergrundfarbe ist ---
floor = np.any(np.abs(img.astype(int) - img[0, 0].astype(int)) > 12, axis=2)
floor = binary_dilation(floor, iterations=2)
h, w = floor.shape

# --- Interpolation ---
gy, gx = np.mgrid[0:h, 0:w]
grid = griddata(px, rssi, (gx, gy), method="linear")
grid = np.where(np.isnan(grid), griddata(px, rssi, (gx, gy), method="nearest"), grid)
mask = floor.copy()
if a.max_dist > 0:
    seen = np.zeros_like(floor)
    ix = np.clip(px.round().astype(int), 0, [w - 1, h - 1])
    seen[ix[:, 1], ix[:, 0]] = True
    dist_mm = distance_transform_edt(~seen) / abs(sx)
    mask &= dist_mm <= a.max_dist * 1000
grid = np.where(mask, grid, np.nan)

# --- Zeichnen ---
ys, xs = np.where(floor)
pad = 30
y0, y1 = max(ys.min() - pad, 0), min(ys.max() + pad, h)
x0, x1 = max(xs.min() - pad, 0), min(xs.max() + pad, w)
cmap = LinearSegmentedColormap.from_list("wifi", ["#c0392b", "#e67e22", "#f1c40f", "#27ae60", "#1e8449"])
fig, ax = plt.subplots(figsize=(12, 12 * (y1 - y0) / (x1 - x0) + 1.2), dpi=130)
ax.imshow(np.dot(img[..., :3], [0.3, 0.59, 0.11]), cmap="gray", alpha=0.35)
im = ax.imshow(grid, cmap=cmap, vmin=a.vmin, vmax=a.vmax, alpha=0.75)
ax.scatter(px[:, 0], px[:, 1], s=4, c="black", alpha=0.25, linewidths=0)
ax.set_xlim(x0, x1)
ax.set_ylim(y1, y0)
ax.axis("off")
cb = fig.colorbar(im, ax=ax, fraction=0.03, pad=0.01)
cb.set_label("WLAN-Signal (dBm)  ·  ab -70 wird es knapp, ab -75 unzuverlässig")
share = ", ".join(f"{k} {v * 100 // len(aps)} %" for k, v in Counter(aps).most_common())
grey = f"  ·  grau = kein Messpunkt im Umkreis von {a.max_dist:g} m".replace(".", ",") if a.max_dist > 0 else ""
ax.set_title(f"WLAN-Abdeckung – {a.label}  ·  {len(rssi)} Messpunkte  ·  "
             f"Median {np.median(rssi):.0f} dBm, schlechtester {rssi.min():.0f} dBm\n"
             f"verbunden mit: {share}{grey}", fontsize=11)
out = a.out or a.runs[-1] / "heatmap.png"
fig.tight_layout()
fig.savefig(out, bbox_inches="tight")
print("saved", out)
