"""Fahrzeiten von jeder Wohnung zu deinen Zielen (z. B. Arbeit).

- Bus & Bahn: BVG-Fahrplan über v6.bvg.transport.rest (kostenlos, ohne Schlüssel)
- Auto: OpenStreetMap-Router (OSRM), Fahrzeit ohne Stau
Ergebnisse werden pro Adresse gespeichert und nur einmal berechnet.
"""
import re
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests

BVG = "https://v6.bvg.transport.rest"
OSRM = "https://router.project-osrm.org/route/v1/driving"
UA = {"User-Agent": "Wohnungsradar (privates Projekt, GitHub Deiaa91/Wohnungsradar)"}
BERLIN = ZoneInfo("Europe/Berlin")


def _get(url, params=None, pause=0.7):
    time.sleep(pause)
    r = requests.get(url, params=params, headers=UA, timeout=25)
    r.raise_for_status()
    return r.json()


def naechste_abfahrt(uhrzeit="07:30"):
    """Nächster Werktag zur angegebenen Uhrzeit (Berliner Zeit), als ISO-Text."""
    h, m = (int(x) for x in uhrzeit.split(":"))
    jetzt = datetime.now(BERLIN)
    tag = jetzt.replace(hour=h, minute=m, second=0, microsecond=0)
    if tag <= jetzt:
        tag += timedelta(days=1)
    while tag.weekday() >= 5:  # Sa/So überspringen
        tag += timedelta(days=1)
    return tag.isoformat()


def _in_berlin(lat, lon):
    return 52.30 <= lat <= 52.72 and 13.05 <= lon <= 13.80


def finde_ort(adresse):
    """Adresse -> (lat, lon) über die BVG-Ortssuche, sonst None."""
    if not adresse or not re.search(r"\d", adresse):
        return None
    treffer = _get(f"{BVG}/locations", {"query": adresse, "results": 1, "addresses": "true",
                                        "stops": "false", "poi": "false"})
    for t in treffer or []:
        lat, lon = t.get("latitude"), t.get("longitude")
        if lat and lon and _in_berlin(lat, lon):
            return {"lat": lat, "lon": lon, "name": t.get("address") or adresse}
    return None


def _zeit(leg, feld):
    s = leg.get(feld) or leg.get("planned" + feld[0].upper() + feld[1:])
    return datetime.fromisoformat(s) if s else None


def oepnv(start, ziel, abfahrt):
    """Schnellste Verbindung in Minuten + Anzahl Umstiege."""
    daten = _get(f"{BVG}/journeys", {
        "from.latitude": start["lat"], "from.longitude": start["lon"], "from.address": start["name"],
        "to.latitude": ziel["lat"], "to.longitude": ziel["lon"], "to.address": ziel.get("adresse") or ziel["name"],
        "departure": abfahrt, "results": 3, "stopovers": "false", "remarks": "false", "language": "de",
    })
    beste = None
    for j in daten.get("journeys") or []:
        legs = j.get("legs") or []
        if not legs:
            continue
        ab, an = _zeit(legs[0], "departure"), _zeit(legs[-1], "arrival")
        if not ab or not an:
            continue
        minuten = round((an - ab).total_seconds() / 60)
        fahrten = [x for x in legs if not x.get("walking")]
        umstiege = max(0, len(fahrten) - 1)
        if beste is None or minuten < beste[0]:
            beste = (minuten, umstiege)
    return beste


def auto(start, ziel):
    daten = _get(f"{OSRM}/{start['lon']},{start['lat']};{ziel['lon']},{ziel['lat']}",
                 {"overview": "false"}, pause=1.1)
    routen = daten.get("routes") or []
    if daten.get("code") != "Ok" or not routen:
        return None
    return round(routen[0]["duration"] / 60), round(routen[0]["distance"] / 1000, 1)


def ziel_schluessel(z, abfahrt_uhrzeit):
    return f"{z['name']}|{z['lat']:.4f},{z['lon']:.4f}|{abfahrt_uhrzeit}"


def ziele_vorbereiten(cfg, zustand):
    """Ziele aus config.json; fehlende Koordinaten werden einmal gesucht und gemerkt."""
    ergebnis = []
    gemerkt = zustand.setdefault("ziel_orte", {})
    for z in cfg.get("ziele") or []:
        z = dict(z)
        if not z.get("lat") or not z.get("lon"):
            ort = gemerkt.get(z.get("adresse", "")) or finde_ort(z.get("adresse", ""))
            if not ort:
                print(f"  Ziel nicht gefunden: {z.get('adresse')}")
                continue
            gemerkt[z["adresse"]] = ort
            z.update(lat=ort["lat"], lon=ort["lon"])
        z.setdefault("name", z.get("adresse", "Ziel"))
        ergebnis.append(z)
    return ergebnis


def berechne(wohnungen, cfg, zustand, jetzt_iso):
    """Ergänzt w['wege'] für alle Wohnungen; rechnet höchstens N neue Adressen pro Lauf."""
    ziele = ziele_vorbereiten(cfg, zustand)
    if not ziele:
        return 0
    uhr = cfg.get("abfahrt_uhrzeit", "07:30")
    abfahrt = naechste_abfahrt(uhr)
    cache = zustand.setdefault("wege", {})
    budget = cfg.get("wege_max_pro_lauf", 40)
    neu_berechnet = 0
    dienst_ok = True
    for w in wohnungen:
        key = (w.get("adresse") or "").strip().lower()
        if not key:
            continue
        eintrag = cache.get(key)
        fehlende = [z for z in ziele if not eintrag or ziel_schluessel(z, uhr) not in eintrag.get("ziele", {})]
        alt_fehler = False
        if eintrag and eintrag.get("fehler"):
            try:
                alt_fehler = (datetime.fromisoformat(jetzt_iso[:10])
                              - datetime.fromisoformat(eintrag["t"][:10])).days < 3
            except (KeyError, ValueError):
                alt_fehler = False
        if fehlende and budget > 0 and not alt_fehler and dienst_ok:
            budget -= 1
            try:
                neu = dict(eintrag or {})
                if "lat" not in neu:
                    ort = finde_ort(w.get("adresse"))
                    if not ort:
                        cache[key] = {"fehler": True, "t": jetzt_iso[:10]}
                        continue
                    neu.update(lat=ort["lat"], lon=ort["lon"], name=ort["name"])
                    neu.pop("fehler", None)
                neu.setdefault("ziele", {})
                start = {"lat": neu["lat"], "lon": neu["lon"], "name": neu.get("name", w.get("adresse"))}
                for z in fehlende:
                    erg = {}
                    o = oepnv(start, z, abfahrt)
                    if o:
                        erg.update(oepnv=o[0], umstiege=o[1])
                    a = auto(start, z)
                    if a:
                        erg.update(auto=a[0], km=a[1])
                    neu["ziele"][ziel_schluessel(z, uhr)] = erg
                neu["t"] = jetzt_iso
                cache[key] = eintrag = neu
                neu_berechnet += 1
                if neu_berechnet <= 3:
                    print(f"    {w.get('adresse')}: {list(neu['ziele'].values())}")
            except (requests.RequestException, ValueError) as e:
                # Dienst gerade nicht erreichbar: in diesem Lauf nichts weiter rechnen, nichts falsch merken
                print(f"  Fahrzeiten-Dienst nicht erreichbar ({e}) – nächster Versuch beim nächsten Lauf")
                dienst_ok = False
        if eintrag and eintrag.get("ziele"):
            w["wege"] = []
            for z in ziele:
                erg = eintrag["ziele"].get(ziel_schluessel(z, uhr))
                if erg:
                    w["wege"].append(dict(ziel=z["name"], ziel_adresse=z.get("adresse", ""), **erg))
    return neu_berechnet
