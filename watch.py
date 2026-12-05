"""Wartet auf Reinigungsfahrten eines Roborock und zeichnet dabei Position + WLAN-Signal auf.

Jede Fahrt landet in einem eigenen Ordner OUTDIR/run_JJJJMMTT_HHMM mit
points.csv, map.png und calib.json.

Aufruf:  python watch.py DEVICE_ID OUTDIR [BIS JJJJ-MM-TTTHH:MM]

Bei sechs Fehlern in Folge (z. B. abgerissene Cloud-Verbindung) beendet sich das
Skript mit Code 3, damit supervise.py es frisch neu startet.
"""
import asyncio
import csv
import datetime as dt
import json
import logging
import os
import sys
import time
from pathlib import Path

from roborock.cli import RoborockContext
from roborock.devices.traits.v1.common import V1TraitMixin

logging.basicConfig(level=logging.WARNING)

IDLE_STATES = ("charg", "idle", "sleep", "waiting", "full")
POLL_S = 2            # Pause zwischen zwei Messungen
IDLE_END_S = 60       # so lange Ruhe = Fahrt beendet
MAX_RUN_S = 4 * 3600  # Sicherheitsgrenze pro Fahrt
MAX_ERRORS = 6        # Fehler in Folge, dann Neustart

errors = 0


def bad(e: Exception) -> None:
    global errors
    errors += 1
    print("error:", repr(e), flush=True)
    if errors >= MAX_ERRORS:
        print("too many errors in a row - exiting for restart", flush=True)
        os._exit(3)


def ok() -> None:
    global errors
    errors = 0


def is_idle(state: str) -> bool:
    return any(k in state.lower() for k in IDLE_STATES)


def state_of(st) -> str:
    return str(getattr(st, "state_name", None) or getattr(st, "state", ""))


async def sample(st, ni, mc):
    await st.refresh()
    # NetworkInfoTrait.refresh() liefert sonst nur den Cache -> RSSI bliebe konstant
    await V1TraitMixin.refresh(ni)
    await mc.refresh()
    pos = mc.map_data.vacuum_position if mc.map_data else None
    return state_of(st), ni.rssi, ni.bssid, pos


async def save_map(mc, run: Path) -> None:
    try:
        await mc.refresh()
        if mc.image_content:
            (run / "map.png").write_bytes(mc.image_content)
        if mc.map_data:
            (run / "calib.json").write_text(json.dumps(mc.map_data.calibration()))
    except Exception as e:  # noqa: BLE001
        print("map error:", repr(e), flush=True)


async def record(st, ni, mc, out: Path, state: str) -> None:
    run = out / dt.datetime.now().strftime("run_%Y%m%d_%H%M")
    run.mkdir(parents=True, exist_ok=True)
    print(f"{time.strftime('%H:%M:%S')} start {run.name} (state={state})", flush=True)
    n = 0
    with open(run / "points.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["t", "x", "y", "rssi", "bssid", "state"])
        t0 = time.time()
        idle_since = None
        while time.time() - t0 < MAX_RUN_S:
            try:
                state, rssi, bssid, pos = await sample(st, ni, mc)
                ok()
                if pos is not None and not is_idle(state):
                    w.writerow([round(time.time() - t0, 1), pos.x, pos.y, rssi, bssid, state])
                    f.flush()
                    n += 1
                    if n % 20 == 0:
                        print(f"{time.strftime('%H:%M:%S')} n={n} state={state} rssi={rssi}", flush=True)
                if is_idle(state):
                    idle_since = idle_since or time.time()
                    if time.time() - idle_since > IDLE_END_S:
                        break
                else:
                    idle_since = None
            except Exception as e:  # noqa: BLE001
                bad(e)
            await asyncio.sleep(POLL_S)
    await save_map(mc, run)
    print(f"{time.strftime('%H:%M:%S')} done {run.name} with {n} points", flush=True)


async def main(device: str, out: Path, deadline: dt.datetime) -> None:
    dm = await RoborockContext().get_device_manager()
    v1 = (await dm.get_device(device)).v1_properties
    await v1.start()
    st, ni, mc = v1.status, v1.network_info, v1.map_content
    out.mkdir(parents=True, exist_ok=True)
    while dt.datetime.now() < deadline:
        try:
            await st.refresh()
            state = state_of(st)
            ok()
        except Exception as e:  # noqa: BLE001
            bad(e)
            await asyncio.sleep(10)
            continue
        if is_idle(state):
            await asyncio.sleep(20)
            continue
        await record(st, ni, mc, out, state)
    await dm.close()


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    until = (dt.datetime.fromisoformat(sys.argv[3]) if len(sys.argv) > 3
             else dt.datetime.now() + dt.timedelta(hours=24))
    asyncio.run(main(sys.argv[1], Path(sys.argv[2]), until))
