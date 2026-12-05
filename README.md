# roborock-wifi-heatmap

WLAN-Heatmaps mit dem Roborock-Saugroboter – **ohne Rooten, ohne andere Firmware**.

Während der Roboter ganz normal putzt, fragt ein kleines Python-Skript über die Roborock-Cloud
alle ~2,5 Sekunden seine Position und die WLAN-Signalstärke (RSSI) samt verbundenem Access Point ab.
Danach wird daraus eine Heatmap auf der Karte des Roboters.

Ähnliche Projekte wie [Valeronoi](https://github.com/ccoors/valeronoi) setzen
[Valetudo](https://valetudo.cloud) voraus, also einen gerooteten Roboter ohne Cloud.
Dieses Projekt nutzt stattdessen die Bibliothek
[python-roborock](https://github.com/humbertogontijo/python-roborock) mit dem normalen
Roborock-Konto; die App funktioniert weiter wie gewohnt.

## Was dabei herauskommt

- eine Heatmap pro Fahrt bzw. Stockwerk (rot = schwach, grün = gut)
- Median und schlechtester Wert in dBm
- an welchem Access Point der Roboter wie lange hing – zeigt z. B., ob ein Mesh-AP überhaupt genutzt wird
- graue Flächen = dort gab es keinen Messpunkt in der Nähe (keine geschätzten Werte vortäuschen)

## Dauerbetrieb mit Docker (empfohlen)

Auf einem Rechner, der ohnehin durchläuft (Heimserver, NAS, Raspberry Pi mit 64-Bit-OS):

```bash
git clone https://github.com/TobiasSchiller/roborock-wifi-heatmap.git
cd roborock-wifi-heatmap
docker compose up -d --build
docker exec -it roborock-wifi-heatmap roborock login --email DEINE@MAIL.de   # Code aus der E-Mail eingeben
```

Danach im Browser `http://SERVER:8090` öffnen – auch auf dem Handy.

- Alle Roboter im Roborock-Konto werden automatisch gefunden und **jede normale Reinigungsfahrt
  wird mitgemessen**. Nichts extra starten.
- Nach jeder Fahrt erscheint die Heatmap mit Median, schlechtestem Wert und genutzten Access Points.
- Fahrten lassen sich benennen (z. B. „EG“ oder „DG nach AP-Umzug“) und in den Papierkorb legen
  (`data/papierkorb/`, nichts wird endgültig gelöscht).
- Unter „Access-Point-Namen“ gibst du den gefundenen MAC-Adressen Namen.
- Teilstücke einer Fahrt (nach Verbindungsabrissen) werden automatisch zusammengeführt,
  wenn zwischen ihnen höchstens 30 Minuten liegen.
- Alle Daten und die Roborock-Anmeldung liegen in `./data`. Update:
  `git pull && docker compose up -d --build`.

Ohne `docker compose` (Meldung `unknown shorthand flag: 'd'`) geht es auch mit reinem Docker:

```bash
docker build -t roborock-wifi-heatmap .
docker run -d --name roborock-wifi-heatmap --restart unless-stopped -p 8090:8090 \
  -v "$PWD/data:/data" -e TZ=Europe/Berlin roborock-wifi-heatmap
```

Update dann mit `git pull && docker build -t roborock-wifi-heatmap . && docker rm -f roborock-wifi-heatmap`
und danach wieder dem `docker run`-Befehl von oben. Die Daten in `./data` bleiben erhalten.

Die Weboberfläche hat **keine Anmeldung** – nur im Heimnetz betreiben, nicht ins Internet freigeben.

## Einzelmessung ohne Docker

### Voraussetzungen

- Python 3.11+ (getestet mit 3.12 unter Windows 11)
- ein Roborock mit Kartenfunktion (getestet: S6 MaxV, QR 598)
- das Roborock-Konto (E-Mail) – die Anmeldung läuft per Bestätigungscode an die E-Mail

### Installation

```bash
python -m venv venv
# Windows:
venv\Scripts\activate
# Linux/macOS:
source venv/bin/activate

pip install -r requirements.txt
```

### Anmelden und Roboter finden

```bash
roborock login --email DEINE@MAIL.de     # Code aus der E-Mail eingeben
roborock list-devices                    # zeigt Name + DEVICE_ID jedes Roboters
```

Die Zugangsdaten speichert `python-roborock` lokal im Benutzerprofil, nicht in diesem Ordner.

### Messen

```bash
python supervise.py DEVICE_ID messungen/eg 2026-12-03T22:00
```

- Läuft bis zur angegebenen Uhrzeit (ohne Angabe: 24 Stunden) und wartet auf Fahrten.
- Jede Fahrt landet in `messungen/eg/run_JJJJMMTT_HHMM/` (points.csv, map.png, calib.json).
- Die Roborock-Cloud trennt ab und zu die Verbindung. `watch.py` beendet sich dann nach
  sechs Fehlern in Folge, `supervise.py` startet es neu. Eine Fahrt kann dadurch in mehrere
  `run_*`-Ordner zerfallen – die werden beim Zeichnen einfach zusammen angegeben.
- Log: `messungen/eg/watch.log`
- Der PC muss während der Fahrt an bleiben (Energiesparmodus aus).

Tipp: Den Roboter das ganze Stockwerk fahren lassen, nicht nur einzelne Räume. Für andere
Stockwerke den Roboter umtragen – er legt dort eine eigene Karte an.

### Heatmap zeichnen

```bash
python heatmap.py messungen/eg/run_20261203_0802 messungen/eg/run_20261203_0804 -l "EG" -o eg.png --ap-names ap_names.json
```

| Option | Bedeutung |
|---|---|
| `-l` | Beschriftung im Titel |
| `-o` | Ausgabedatei (Standard: `heatmap.png` im letzten Run-Ordner) |
| `--ap-names` | JSON-Datei, die MAC-Endungen der Access Points Namen zuordnet (Vorlage: `ap_names.example.json`) |
| `--max-dist` | ab wie vielen Metern ohne Messpunkt grau bleibt (Standard 1,5; `0` = alles einfärben) |
| `--vmin`/`--vmax` | Farbskala in dBm (Standard −85 bis −45) |

Fehlt in einem Ordner die Karte (Abbruch vor dem Speichern), holt `getmap.py` sie nach:

```bash
python getmap.py DEVICE_ID messungen/eg/run_20261203_0804
```

## Ergebnisse lesen

| RSSI | Bedeutung |
|---|---|
| besser als −55 dBm | sehr gut |
| −55 bis −67 dBm | gut, auch für Video |
| −67 bis −75 dBm | knapp, Abbrüche möglich |
| schlechter als −75 dBm | unzuverlässig |

Hinweise:
- Gemessen wird **2,4 GHz** – die meisten Saugroboter können nur das. 5 GHz reicht meist
  weniger weit; wo es auf 2,4 GHz knapp ist, ist 5 GHz in der Regel schon weg.
- Der Roboter misst auf ca. 10 cm Höhe. Auf Tischhöhe ist das Signal oft etwas besser.
- Roboter wechseln den AP erst bei schlechtem Signal („sticky client"). Dass er an einem AP
  hängt, heißt nicht, dass ein anderer nicht besser wäre.

## Dateien

| Datei | Zweck |
|---|---|
| `watch.py` | wartet auf Fahrten und zeichnet Position + RSSI auf |
| `supervise.py` | startet `watch.py` nach Abstürzen neu |
| `heatmap.py` | zeichnet die Heatmap aus einem oder mehreren Run-Ordnern |
| `getmap.py` | holt Karte + Kalibrierung manuell nach |
| `server.py` | Dauerbetrieb: misst alle Roboter mit, Weboberfläche auf Port 8090 |
| `Dockerfile`, `docker-compose.yml` | Container für den Dauerbetrieb |
| `ap_names.example.json` | Vorlage für AP-Namen |

## Datenschutz

Messordner enthalten den Grundriss der Wohnung und die MAC-Adressen der Access Points.
`messungen/`, `data/` und `ap_names.json` sind deshalb in `.gitignore` eingetragen.

## Lizenz

MIT – siehe [LICENSE](LICENSE). Nicht offiziell mit Roborock verbunden.
