"""Startet watch.py nach jedem Absturz neu, bis zur angegebenen Uhrzeit.

Aufruf:  python supervise.py DEVICE_ID OUTDIR [BIS JJJJ-MM-TTTHH:MM] [LOGDATEI]
"""
import datetime as dt
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent

if len(sys.argv) < 3:
    sys.exit(__doc__)
device, out = sys.argv[1], sys.argv[2]
until = (dt.datetime.fromisoformat(sys.argv[3]) if len(sys.argv) > 3
         else dt.datetime.now() + dt.timedelta(hours=24))
log = Path(sys.argv[4]) if len(sys.argv) > 4 else Path(out) / "watch.log"
log.parent.mkdir(parents=True, exist_ok=True)

while dt.datetime.now() < until:
    with open(log, "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%H:%M:%S')} (re)start watcher\n")
        f.flush()
        rc = subprocess.call(
            [sys.executable, "-u", str(HERE / "watch.py"), device, out, until.isoformat(timespec="minutes")],
            stdout=f, stderr=subprocess.STDOUT)
        f.write(f"{time.strftime('%H:%M:%S')} watcher exited with {rc}\n")
    time.sleep(10)
