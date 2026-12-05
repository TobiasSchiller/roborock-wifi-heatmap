"""Holt die aktuelle Karte + Kalibrierung vom Roboter in einen Fahrt-Ordner.

Nützlich, wenn eine Aufzeichnung abgebrochen ist, bevor map.png gespeichert wurde.

Aufruf:  python getmap.py DEVICE_ID RUN_ORDNER
"""
import asyncio
import json
import sys
from pathlib import Path

from roborock.cli import RoborockContext


async def main(device: str, out: Path) -> None:
    dm = await RoborockContext().get_device_manager()
    v1 = (await dm.get_device(device)).v1_properties
    await v1.start()
    mc = v1.map_content
    for _ in range(5):
        try:
            await mc.refresh()
            break
        except Exception as e:  # noqa: BLE001
            print("retry:", repr(e))
            await asyncio.sleep(5)
    out.mkdir(parents=True, exist_ok=True)
    (out / "map.png").write_bytes(mc.image_content)
    (out / "calib.json").write_text(json.dumps(mc.map_data.calibration()))
    print("saved", out)
    await dm.close()


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    asyncio.run(main(sys.argv[1], Path(sys.argv[2])))
