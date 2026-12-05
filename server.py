"""Dauerbetrieb: misst bei jeder Fahrt aller Roborocks im Konto mit und zeigt die Heatmaps im Browser.

Start:  python server.py          (Daten in $RWH_DATA, Standard ./data; Port $RWH_PORT, Standard 8090)
Anmelden vorher/ zwischendurch:  roborock login --email DEINE@MAIL
"""
import asyncio
import datetime as dt
import hashlib
import html
import json
import logging
import os
import shutil
import sys
import time
from pathlib import Path

from aiohttp import web

import heatmap

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("RWH_DATA", HERE / "data")).resolve()
PORT = int(os.environ.get("RWH_PORT", "8090"))
GAP_MIN = 30        # Pause zwischen Teilfahrten, bis zu der sie als eine Fahrt gelten
STALE_MIN = 20      # ohne neue Punkte so lange -> Fahrt gilt als beendet, auch ohne Karte
MIN_POINTS = 20     # kürzere Fahrten (z. B. nur Mopp waschen) werden ausgeblendet

DEV_DIR = DATA / "devices"
CACHE = DATA / "cache"
TRASH = DATA / "papierkorb"
LABELS = DATA / "labels.json"
AP_NAMES = DATA / "ap_names.json"
DEVICES = DATA / "devices.json"
LOGIN_FILE = Path("~/.roborock").expanduser()
NO_WATCH = os.environ.get("RWH_NO_WATCH") == "1"   # nur Weboberfläche, z. B. zum Testen
WEEKDAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]

log = logging.getLogger("rwh")
render_lock = asyncio.Lock()


# ---------------------------------------------------------------- Dateien
def jload(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def jsave(p: Path, data) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def last_t(points: Path) -> float:
    try:
        with open(points, "rb") as f:
            f.seek(0, 2)
            f.seek(max(f.tell() - 400, 0))
            line = f.read().decode(errors="ignore").strip().splitlines()[-1]
        return float(line.split(",")[0])
    except (OSError, ValueError, IndexError):
        return 0.0


# ---------------------------------------------------------------- Fahrten
def sessions(duid: str) -> list[dict]:
    """Fasst run_*-Ordner eines Roboters zu Fahrten zusammen (Neustarts zerteilen eine Fahrt)."""
    runs = []
    for d in sorted((DEV_DIR / duid).glob("run_*")):
        try:
            start = dt.datetime.strptime(d.name, "run_%Y%m%d_%H%M")
        except ValueError:
            continue
        pts = d / "points.csv"
        end = start + dt.timedelta(seconds=last_t(pts))
        mtime = pts.stat().st_mtime if pts.exists() else 0
        runs.append({"dir": d, "start": start, "end": end, "mtime": mtime})
    out, cur = [], None
    for r in runs:
        if cur and (r["start"] - cur["end"]).total_seconds() <= GAP_MIN * 60:
            cur["runs"].append(r["dir"])
            cur["end"] = max(cur["end"], r["end"])
            cur["mtime"] = max(cur["mtime"], r["mtime"])
        else:
            cur = {"runs": [r["dir"]], "start": r["start"], "end": r["end"], "mtime": r["mtime"]}
            out.append(cur)
    for s in out:
        s["id"] = f"{duid}_{s['runs'][0].name}"
        s["duid"] = duid
        has_map_last = (s["runs"][-1] / "map.png").exists()
        idle = time.time() - s["mtime"]
        s["running"] = not has_map_last and idle < STALE_MIN * 60
        s["complete"] = has_map_last or idle >= STALE_MIN * 60
    return out


def all_sessions() -> list[dict]:
    res = []
    for d in DEV_DIR.glob("*"):
        if d.is_dir():
            res += sessions(d.name)
    return sorted(res, key=lambda s: s["start"], reverse=True)


def label_of(s: dict) -> str:
    return jload(LABELS, {}).get(s["id"], "")


def fingerprint(s: dict) -> str:
    raw = json.dumps([label_of(s), jload(AP_NAMES, {}), [str(r) for r in s["runs"]]], sort_keys=True)
    return hashlib.sha1(raw.encode()).hexdigest()[:12]


def info(s: dict) -> dict:
    return jload(CACHE / f"{s['id']}.json", {})


async def render_pending() -> None:
    names = jload(AP_NAMES, {})
    devices = jload(DEVICES, {})
    CACHE.mkdir(parents=True, exist_ok=True)
    for s in all_sessions():
        if not s["complete"]:
            continue
        fp = fingerprint(s)
        if info(s).get("fp") == fp:
            continue
        rows = heatmap.read_points(s["runs"])
        meta = {"fp": fp, **heatmap.stats(rows, names)}
        if meta["points"] >= MIN_POINTS:
            label = label_of(s) or devices.get(s["duid"], "Roborock")
            label += s["start"].strftime("  ·  %d.%m.%Y %H:%M")
            try:
                async with render_lock:
                    await asyncio.to_thread(heatmap.render, s["runs"], CACHE / f"{s['id']}.png", label, names)
                meta["image"] = True
            except Exception as e:  # noqa: BLE001
                meta["error"] = str(e)
                log.warning("render %s: %s", s["id"], e)
        jsave(CACHE / f"{s['id']}.json", meta)


async def render_loop() -> None:
    while True:
        try:
            await render_pending()
        except Exception:  # noqa: BLE001
            log.exception("render loop")
        await asyncio.sleep(30)


# ---------------------------------------------------------------- Messung
async def discover() -> dict:
    from roborock.cli import RoborockContext
    cache = await RoborockContext().get_devices()
    return {d.duid: d.name for d in cache.cache_data.home_data.get_all_devices()}


async def supervise(duid: str) -> None:
    out = DEV_DIR / duid
    out.mkdir(parents=True, exist_ok=True)
    logf = out / "watch.log"
    while True:
        if logf.exists() and logf.stat().st_size > 5_000_000:
            logf.replace(out / "watch.old.log")
        with open(logf, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} (re)start watcher\n")
            f.flush()
            proc = await asyncio.create_subprocess_exec(
                sys.executable, "-u", str(HERE / "watch.py"), duid, str(out), "2100-01-01T00:00",
                stdout=f, stderr=asyncio.subprocess.STDOUT)
            rc = await proc.wait()
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} watcher exited with {rc}\n")
        await asyncio.sleep(10)


async def watch_all(app: web.Application) -> None:
    while True:
        if LOGIN_FILE.exists():
            try:
                found = await discover()
                if found:
                    jsave(DEVICES, {**jload(DEVICES, {}), **found})
                    for duid in found:
                        if duid not in app["watchers"]:
                            log.info("starte Messung für %s (%s)", found[duid], duid)
                            app["watchers"][duid] = asyncio.create_task(supervise(duid))
                    app["state"]["error"] = ""
                    return
                app["state"]["error"] = "Im Roborock-Konto wurde kein Roboter gefunden."
            except Exception as e:  # noqa: BLE001
                app["state"]["error"] = f"Verbindung zur Roborock-Cloud fehlgeschlagen: {e}"
                log.warning(app["state"]["error"])
        await asyncio.sleep(60)


def device_status(duid: str) -> tuple[str, str]:
    logf = DEV_DIR / duid / "watch.log"
    if not logf.exists():
        return "wartet", ""
    try:
        with open(logf, "rb") as f:
            f.seek(0, 2)
            f.seek(max(f.tell() - 4000, 0))
            lines = f.read().decode(errors="ignore").splitlines()
    except OSError:
        return "?", ""
    for ln in reversed(lines):
        if " done run_" in ln:
            return "wartet auf die nächste Fahrt", ln[:8]
        if " start run_" in ln or " n=" in ln:
            return "zeichnet gerade auf", ln[:8]
    return "wartet auf die nächste Fahrt", ""


# ---------------------------------------------------------------- Web
CSS = """
:root{--bg:#f6f7f9;--card:#fff;--fg:#1d2329;--mut:#66707a;--line:#e3e6ea;--acc:#1e8449}
@media(prefers-color-scheme:dark){:root{--bg:#14171a;--card:#1d2226;--fg:#e8ebee;--mut:#9aa3ab;--line:#2c3237;--acc:#3fbf7a}}
*{box-sizing:border-box}body{margin:0;font:15px/1.45 system-ui,sans-serif;background:var(--bg);color:var(--fg)}
header{padding:14px 18px;border-bottom:1px solid var(--line);display:flex;gap:16px;align-items:baseline;flex-wrap:wrap}
header h1{font-size:18px;margin:0}header a{color:var(--mut);text-decoration:none}main{padding:16px;max-width:1200px;margin:auto}
.dev{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:16px}.pill{background:var(--card);border:1px solid var(--line);border-radius:20px;padding:6px 12px}
.rec{color:var(--acc);font-weight:600}.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:14px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;overflow:hidden}
.card img{width:100%;height:340px;object-fit:contain;display:block;background:#bfbfbf}.card .b{padding:10px 12px}.mut{color:var(--mut);font-size:13px}
.kpi{display:flex;gap:14px;margin:6px 0}.kpi b{font-size:18px}form.inl{display:flex;gap:6px;margin-top:8px}
input{font:inherit;padding:5px 8px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--fg);min-width:0;flex:1}
button{font:inherit;padding:5px 10px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--fg);cursor:pointer}
button.del{color:#c0392b}.warn{background:#fff4d6;color:#5c4400;border:1px solid #f1c40f;border-radius:8px;padding:10px 12px;margin-bottom:14px}
code{background:var(--line);padding:1px 5px;border-radius:4px}table{border-collapse:collapse}td{padding:4px 8px;border-bottom:1px solid var(--line)}
"""


def page(title: str, body: str, refresh: int = 0) -> web.Response:
    meta = f"<meta http-equiv=refresh content={refresh}>" if refresh else ""
    return web.Response(content_type="text/html", text=(
        f"<!doctype html><html lang=de><meta charset=utf-8>{meta}"
        f"<meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>{html.escape(title)}</title><style>{CSS}</style>"
        f"<header><h1>WLAN-Heatmap</h1><a href='/'>Fahrten</a><a href='/einstellungen'>Access-Point-Namen</a></header>"
        f"<main>{body}</main></html>"))


def color(v):
    if v is None:
        return "inherit"
    return "#c0392b" if v < -75 else "#e67e22" if v < -67 else "#27ae60"


async def index(request: web.Request) -> web.Response:
    app = request.app
    devices = jload(DEVICES, {})
    e = html.escape
    parts = []
    if not LOGIN_FILE.exists():
        parts.append("<div class=warn>Noch nicht bei Roborock angemeldet. Auf dem Server ausführen:<br>"
                     "<code>docker exec -it roborock-wifi-heatmap roborock login --email DEINE@MAIL</code><br>"
                     "Danach startet die Messung innerhalb einer Minute von selbst.</div>")
    elif app["state"]["error"]:
        parts.append(f"<div class=warn>{e(app['state']['error'])}</div>")
    parts.append("<div class=dev>")
    for duid, name in devices.items():
        st, at = device_status(duid)
        cls = "rec" if "zeichnet" in st else ""
        parts.append(f"<span class=pill>{e(name)}: <span class={cls}>{st}</span>"
                     f"{' <span class=mut>' + at + '</span>' if at else ''}</span>")
    parts.append("</div><div class=grid>")
    shown = 0
    busy = False
    for s in all_sessions():
        busy |= s["running"] or (s["complete"] and not info(s))
        m = info(s)
        if m and m.get("points", 0) < MIN_POINTS:
            continue
        shown += 1
        name = devices.get(s["duid"], s["duid"])
        lab = label_of(s)
        when = (WEEKDAYS[s["start"].weekday()] + s["start"].strftime(" %d.%m.%Y, %H:%M")
                + "–" + s["end"].strftime("%H:%M"))
        if s["running"]:
            img = "<div class=b><b class=rec>Fahrt läuft …</b> Die Heatmap erscheint, wenn der Roboter fertig ist.</div>"
        elif m.get("image"):
            img = f"<a href='/img/{e(s['id'])}.png' target=_blank><img loading=lazy src='/img/{e(s['id'])}.png?{m['fp']}' alt='Heatmap'></a>"
        elif m.get("error"):
            img = f"<div class='b mut'>Keine Heatmap: {e(m['error'])}</div>"
        else:
            img = "<div class='b mut'>wird gezeichnet …</div>"
        kpi = ""
        if m.get("points"):
            aps = ", ".join(f"{e(k)} {v} %" for k, v in m.get("aps", []))
            kpi = (f"<div class=kpi><span><b style='color:{color(m['median'])}'>{m['median']:.0f}</b> dBm Median</span>"
                   f"<span><b style='color:{color(m['worst'])}'>{m['worst']:.0f}</b> dBm schlechtester</span>"
                   f"<span><b>{m['points']}</b> Punkte</span></div><div class=mut>verbunden mit: {aps}</div>")
        parts.append(
            f"<div class=card>{img}<div class=b><b>{e(lab or 'ohne Namen')}</b> <span class=mut>· {e(name)}</span>"
            f"<div class=mut>{when}</div>{kpi}"
            f"<form class=inl method=post action=/name><input type=hidden name=sid value='{e(s['id'])}'>"
            f"<input name=label placeholder='Name, z. B. EG' value='{e(lab)}'><button>Speichern</button></form>"
            f"<form class=inl method=post action=/loeschen onsubmit=\"return confirm('Diese Fahrt in den Papierkorb verschieben?')\">"
            f"<input type=hidden name=sid value='{e(s['id'])}'><button class=del>In den Papierkorb</button></form>"
            f"</div></div>")
    parts.append("</div>")
    if not shown:
        parts.append("<p class=mut>Noch keine Fahrten. Einfach den Roboter wie gewohnt putzen lassen – "
                     "jede Fahrt wird automatisch mitgemessen.</p>")
    return page("WLAN-Heatmap", "".join(parts), refresh=30 if busy else 0)


def find_session(sid: str):
    return next((s for s in all_sessions() if s["id"] == sid), None)


async def set_name(request: web.Request) -> web.Response:
    form = await request.post()
    sid, label = str(form.get("sid", "")), str(form.get("label", "")).strip()[:60]
    if find_session(sid):
        labels = jload(LABELS, {})
        labels[sid] = label
        jsave(LABELS, labels)
        asyncio.create_task(render_pending())
    raise web.HTTPSeeOther("/")


async def delete(request: web.Request) -> web.Response:
    form = await request.post()
    s = find_session(str(form.get("sid", "")))
    if s and not s["running"]:
        dest = TRASH / s["duid"]
        dest.mkdir(parents=True, exist_ok=True)
        for r in s["runs"]:
            shutil.move(str(r), str(dest / r.name))
        for ext in ("png", "json"):
            (CACHE / f"{s['id']}.{ext}").unlink(missing_ok=True)
    raise web.HTTPSeeOther("/")


async def image(request: web.Request) -> web.StreamResponse:
    sid = request.match_info["sid"]
    f = (CACHE / f"{sid}.png").resolve()
    if f.parent != CACHE.resolve() or not f.exists():
        raise web.HTTPNotFound()
    return web.FileResponse(f)


def seen_bssids() -> dict:
    """Alle BSSIDs aus den letzten Fahrten mit Anzahl und bestem Wert."""
    res = {}
    for s in all_sessions()[:30]:
        for r in heatmap.read_points(s["runs"]):
            b = r["bssid"]
            n, best = res.get(b, (0, -200))
            res[b] = (n + 1, max(best, float(r["rssi"])))
    return res


async def settings(request: web.Request) -> web.Response:
    e = html.escape
    names = jload(AP_NAMES, {})
    if request.method == "POST":
        form = await request.post()
        new = {}
        for k, v in form.items():
            if k.startswith("ap:") and str(v).strip():
                new[k[3:].lower()[-5:]] = str(v).strip()[:40]
        jsave(AP_NAMES, new)
        asyncio.create_task(render_pending())
        raise web.HTTPSeeOther("/einstellungen")
    rows = []
    for b, (n, best) in sorted(seen_bssids().items(), key=lambda kv: -kv[1][0]):
        rows.append(f"<tr><td><code>{e(b)}</code></td><td class=mut>{n} Punkte, bester {best:.0f} dBm</td>"
                    f"<td><input name='ap:{e(b)}' value='{e(heatmap.ap_name(b, names) if heatmap.ap_name(b, names) != b else '')}'"
                    f" placeholder='z. B. Flur EG'></td></tr>")
    body = ("<p>Gib den Access Points Namen, dann stehen in den Heatmaps statt MAC-Adressen z. B. „Flur EG“. "
            "Die MAC-Adressen findest du im UniFi-Controller oder in der Router-Oberfläche.</p>"
            f"<form method=post><table>{''.join(rows) or '<tr><td class=mut>Noch keine Messungen.</td></tr>'}</table>"
            "<p><button>Speichern</button></p></form>")
    return page("Access-Point-Namen", body)


async def on_startup(app: web.Application) -> None:
    app["tasks"] = [asyncio.create_task(render_loop())]
    if not NO_WATCH:
        app["tasks"].append(asyncio.create_task(watch_all(app)))


async def on_cleanup(app: web.Application) -> None:
    for t in app["tasks"] + list(app["watchers"].values()):
        t.cancel()


def make_app() -> web.Application:
    app = web.Application()
    app["watchers"], app["state"] = {}, {"error": ""}
    app.add_routes([web.get("/", index), web.post("/name", set_name), web.post("/loeschen", delete),
                    web.get("/img/{sid}.png", image), web.get("/einstellungen", settings),
                    web.post("/einstellungen", settings)])
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    DEV_DIR.mkdir(parents=True, exist_ok=True)
    log.info("Daten in %s, Weboberfläche auf Port %d", DATA, PORT)
    web.run_app(make_app(), port=PORT, print=None)
