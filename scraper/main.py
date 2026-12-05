"""Wohnungsradar: sammelt Angebote, schreibt docs/data.json und schickt Push-Nachrichten.

Start:  python scraper/main.py
"""
import json
import os
import re
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from hilfen import adress_schluessel  # noqa: E402
from push import kanal_vorhanden, nachricht, telegram_chats_anzeigen, wohnung_melden  # noqa: E402
from quellen import TYPEN  # noqa: E402
from wege import berechne as wege_berechnen  # noqa: E402

WURZEL = Path(__file__).resolve().parent.parent
CONFIG = WURZEL / "config.json"
DATEN = WURZEL / "docs" / "data.json"
ZUSTAND = WURZEL / "state" / "zustand.json"


def jetzt():
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


def lies_iso(s):
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None


def lade(pfad, standard):
    try:
        return json.loads(pfad.read_text("utf-8"))
    except (FileNotFoundError, ValueError):
        return standard


def speichere(pfad, daten):
    pfad.parent.mkdir(parents=True, exist_ok=True)
    tmp = pfad.with_suffix(".tmp")
    tmp.write_text(json.dumps(daten, ensure_ascii=False, indent=1), "utf-8")
    tmp.replace(pfad)


# Bekannte Bezirke: Postleitzahlen und Ortsteile (Quelle: Berliner PLZ-Verzeichnisse)
BEZIRKE = {
    "marzahn-hellersdorf": {
        "plz": ["12619", "12621", "12623", "12627", "12629", "12679", "12681", "12683", "12685", "12687", "12689"],
        "orte": ["Marzahn-Hellersdorf", "Marzahn", "Hellersdorf", "Biesdorf", "Kaulsdorf", "Mahlsdorf"],
    },
}


def ausschluss_regeln(begriffe):
    plz, worte = set(), set()
    for b in begriffe or []:
        b = str(b).strip()
        if not b:
            continue
        if re.fullmatch(r"\d{5}", b):
            plz.add(b)
            continue
        bekannt = BEZIRKE.get(b.lower())
        if bekannt:
            plz.update(bekannt["plz"])
            worte.update(bekannt["orte"])
        worte.add(b)
    return plz, [re.compile(rf"\b{re.escape(w)}\b", re.I) for w in worte]


def ist_ausgeschlossen(w, regeln):
    plz, muster = regeln
    if w.get("plz") and w["plz"] in plz:
        return True
    text = f"{w.get('bezirk') or ''} {w.get('adresse') or ''}"
    return any(m.search(text) for m in muster)


def passt(w, f):
    """Push-Filter aus config.json."""
    if w.get("ausgeschlossen"):
        return False
    if f.get("min_zimmer") and (w.get("zimmer") or 0) < f["min_zimmer"]:
        return False
    if f.get("min_flaeche") and (w.get("flaeche") or 0) < f["min_flaeche"]:
        return False
    if f.get("max_qm_preis_warm"):
        if w.get("qm_preis") is None or w["qm_preis"] > f["max_qm_preis_warm"]:
            return False
    if f.get("max_oepnv_minuten") and w.get("wege"):
        if all(x.get("oepnv") and x["oepnv"] > f["max_oepnv_minuten"] for x in w["wege"]):
            return False
    if f.get("max_warmmiete"):
        if w.get("warm") is None or w["warm"] > f["max_warmmiete"]:
            return False
    if not f.get("wbs_erlaubt", False):
        if w.get("wbs") is True:
            return False
        if w.get("wbs") is None and not f.get("wbs_unklar_zeigen", True):
            return False
    return True


def bewertung(w):
    return ((w.get("wbs") is not None) * 2 + (w.get("warm") is not None and not w.get("warm_geschaetzt")) * 2
            + bool(w.get("bezirk")) + bool(w.get("titel")) * 0.5)


def main():
    cfg = lade(CONFIG, {})
    zustand = lade(ZUSTAND, {})
    zustand.setdefault("quellen", {})
    t0 = jetzt()
    t = iso(t0)
    voll_h = cfg.get("vollsuche_alle_stunden", 6)
    max_alter = timedelta(days=cfg.get("max_alter_tage", 21))
    aktive = [q for q in cfg.get("quellen", []) if q.get("aktiv", True)]
    erstmals_ok = set()

    # 1) Alle Quellen abfragen -------------------------------------------------
    for q in aktive:
        qid = q["id"]
        typ = q.get("typ", qid)
        zq = zustand["quellen"].setdefault(qid, {"wohnungen": {}})
        bekannte = set(zq["wohnungen"])
        letzte_voll = lies_iso(zq.get("letzte_vollsuche", ""))
        voll = not bekannte or not letzte_voll or (t0 - letzte_voll) > timedelta(hours=voll_h)
        print(f"• {q.get('name', qid)} ({'komplett' if voll else 'nur neueste'}) …", flush=True)
        try:
            if typ not in TYPEN:
                raise RuntimeError(f"Unbekannter Typ '{typ}'")
            liste, info = TYPEN[typ](q, bekannte, voll)
            frisch = {}
            for w in liste:
                alt = zq["wohnungen"].get(w["sid"])
                w["erstmals"] = alt["erstmals"] if alt else t
                w["zuletzt"] = t
                frisch[w["sid"]] = w
            if info.get("vollstaendig"):
                zq["wohnungen"] = frisch
                zq["letzte_vollsuche"] = t
            else:
                zq["wohnungen"].update(frisch)
            if not zq.get("je_erfolgreich"):
                erstmals_ok.add(qid)
                zq["je_erfolgreich"] = True
            zq.update(zuletzt_ok=t, fehler="", fehler_seit="", hinweis=info.get("hinweis", ""))
            print(f"  ✓ {len(liste)} Angebote gelesen, {len(zq['wohnungen'])} gespeichert")
            for w in liste[:2]:
                print(f"    z.B. {w['zimmer']} Zi | {w['flaeche']} m² | warm {w['warm']} | kalt {w['kalt']} | "
                      f"WBS {w['wbs']} | {w['gesellschaft']} | {w['adresse']} | {w['bezirk']} | {w['url'][:90]}")
        except Exception as e:  # eine kaputte Quelle soll die anderen nicht stoppen
            zq["fehler"] = str(e)[:300]
            zq["fehler_seit"] = zq.get("fehler_seit") or t
            print(f"  ✗ Fehler: {e}")
            traceback.print_exc(limit=2)
        # sehr alte Einträge entfernen (falls eine Quelle lange nicht vollständig lief)
        zq["wohnungen"] = {k: w for k, w in zq["wohnungen"].items()
                           if (lies_iso(w.get("zuletzt", "")) or t0) > t0 - max_alter}
        time.sleep(1)

    # 2) Zusammenführen, Warmmiete schätzen, doppelte Wohnungen zusammenlegen ---
    nk = cfg.get("nebenkosten_schaetzung_pro_qm", 3.0)
    namen = {q["id"]: q.get("name", q["id"]) for q in aktive}
    gruppen = {}
    for q in aktive:
        for w in zustand["quellen"].get(q["id"], {}).get("wohnungen", {}).values():
            w = dict(w)
            w["warm_geschaetzt"] = False
            if w.get("warm") is None and w.get("kalt") and w.get("flaeche"):
                w["warm"] = round(w["kalt"] + nk * w["flaeche"], 2)
                w["warm_geschaetzt"] = True
            w["qm_preis"] = round(w["warm"] / w["flaeche"], 2) if w.get("warm") and w.get("flaeche") else None
            w["schluessel"] = adress_schluessel(w.get("adresse"), w.get("flaeche")) or f"{w['quelle']}:{w['sid']}"
            gruppen.setdefault(w["schluessel"], []).append(w)

    wohnungen = []
    for gruppe in gruppen.values():
        beste = dict(max(gruppe, key=bewertung))
        beste["erstmals"] = min(x["erstmals"] for x in gruppe)
        beste["quellen"] = sorted({namen.get(x["quelle"], x["quelle"]) for x in gruppe})
        beste["links"] = [{"name": namen.get(x["quelle"], x["quelle"]), "url": x["url"]}
                          for x in gruppe if x is not beste and x["url"] != beste["url"]]
        for x in gruppe:  # fehlende Angaben aus den anderen Quellen ergänzen
            for feld in ("bezirk", "titel", "frei_ab", "gesellschaft"):
                if not beste.get(feld) and x.get(feld):
                    beste[feld] = x[feld]
            if beste.get("wbs") is None and x.get("wbs") is not None:
                beste["wbs"] = x["wbs"]
        beste["neu_aus_neuer_quelle"] = all(x["quelle"] in erstmals_ok for x in gruppe)
        wohnungen.append(beste)
    regeln = ausschluss_regeln(cfg.get("bezirke_ausschliessen", []))
    for w in wohnungen:
        w["ausgeschlossen"] = ist_ausgeschlossen(w, regeln)
    wohnungen.sort(key=lambda w: w["erstmals"], reverse=True)

    # 2b) Fahrzeiten zu den Zielen (zuerst für neue passende Wohnungen) -----------
    pf_vorab = cfg.get("push", {})
    gesendet_vorab = zustand.get("gesendet", {})
    reihenfolge = sorted(
        (w for w in wohnungen if not w.get("ausgeschlossen")),
        key=lambda w: (not passt(w, pf_vorab), w["schluessel"] in gesendet_vorab),
    )  # stabil sortiert: innerhalb der Gruppen bleibt "neueste zuerst"
    try:
        n = wege_berechnen(reihenfolge, cfg, zustand, t)
        print(f"Fahrzeiten: {n} Adressen neu berechnet")
    except Exception as e:  # Fahrzeiten sind ein Extra – nie den Lauf abbrechen
        print(f"Fahrzeiten übersprungen: {e}")

    # 3) Push-Nachrichten --------------------------------------------------------
    telegram_chats_anzeigen()
    pf = cfg.get("push", {})
    gesendet = zustand.setdefault("gesendet", {})
    passend = [w for w in wohnungen if passt(w, pf)]
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    seite = cfg.get("seiten_url") or (
        f"https://{repo.split('/')[0].lower()}.github.io/{repo.split('/')[1]}/" if "/" in repo else None)
    if pf.get("aktiv", True) and not kanal_vorhanden():
        print("Push: kein Telegram (TELEGRAM_TOKEN) eingerichtet – nur Seite wird aktualisiert.")
        for w in passend:
            gesendet.setdefault(w["schluessel"], t)
    elif pf.get("aktiv", True):
        if not zustand.get("initialisiert"):
            for w in passend:
                gesendet[w["schluessel"]] = t
            zustand["initialisiert"] = True
        else:
            neu = [w for w in passend if w["schluessel"] not in gesendet]
            still = [w for w in neu if w["neu_aus_neuer_quelle"]]
            laut = sorted((w for w in neu if not w["neu_aus_neuer_quelle"]), key=lambda w: w["erstmals"])
            limit = pf.get("max_nachrichten_pro_lauf", 8)
            zugestellt = 0
            for w in laut[:limit]:
                if wohnung_melden(w, zustand):
                    gesendet[w["schluessel"]] = t
                    zugestellt += 1
                time.sleep(1)
            rest = [w for w in laut[limit:]] + still
            if rest and nachricht("1 weitere passende Wohnung" if len(rest) == 1 else f"{len(rest)} weitere passende Wohnungen",
                                  "Alle Angebote findest du auf deiner Wohnungsradar-Seite.", seite,
                                  "Seite öffnen", zustand):
                for w in rest:
                    gesendet[w["schluessel"]] = t
            print(f"Push: {zugestellt} einzeln zugestellt, {len(rest)} zusammengefasst")
        if os.environ.get("ALLE_SENDEN", "").lower() == "true":
            alle = sorted(passend, key=lambda w: w["erstmals"])[:30]
            nachricht(f"📋 Übersicht: {len(alle)} passende Wohnung{'' if len(alle) == 1 else 'en'}", "Hier sind alle Wohnungen, die gerade zu eurem Filter passen.",
                      seite, "Alle auf der Seite ansehen", zustand)
            for w in alle:
                if wohnung_melden(w, zustand, neu=False):
                    gesendet[w["schluessel"]] = t
                time.sleep(3.1)  # Telegram erlaubt in Gruppen ca. 20 Nachrichten pro Minute
            print(f"Übersicht: {len(alle)} Wohnungen erneut geschickt")
        ziel = os.environ.get("TELEGRAM_CHAT_ID", "").strip() or zustand.get("telegram_chat_id", "")
        if zustand.get("willkommen_an") != ziel:
            if nachricht("Wohnungsradar ist aktiv ✅",
                         ("Gerade passt 1 Wohnung" if len(passend) == 1 else f"Gerade passen {len(passend)} Wohnungen")
                         + " zu deinem Filter. Ab jetzt bekommst du jede neue passende Wohnung hier als Nachricht – mit Link zum Angebot.",
                         seite, "Alle Angebote ansehen", zustand):
                zustand["willkommen_an"] = os.environ.get("TELEGRAM_CHAT_ID", "").strip() or zustand.get("telegram_chat_id", "")
    grenze = t0 - timedelta(days=120)
    zustand["gesendet"] = {k: v for k, v in gesendet.items() if (lies_iso(v) or t0) > grenze}

    # 4) Speichern ---------------------------------------------------------------
    status = []
    for q in aktive:
        zq = zustand["quellen"].get(q["id"], {})
        status.append({"id": q["id"], "name": q.get("name", q["id"]), "ok": not zq.get("fehler"),
                       "anzahl": len(zq.get("wohnungen", {})), "zuletzt_ok": zq.get("zuletzt_ok", ""),
                       "fehler": zq.get("fehler", ""), "fehler_seit": zq.get("fehler_seit", ""),
                       "hinweis": zq.get("hinweis", ""), "experimentell": q.get("typ") == "karten"})
    felder = ("schluessel", "quelle", "gesellschaft", "titel", "adresse", "bezirk", "plz", "zimmer",
              "flaeche", "warm", "kalt", "warm_geschaetzt", "miete_unklar", "qm_preis", "wbs", "url",
              "links", "quellen", "frei_ab", "eingestellt", "erstmals", "ausgeschlossen", "wege")
    speichere(DATEN, {
        "aktualisiert": t,
        "repo": repo,
        "push_filter": pf,
        "bezirke_ausschliessen": cfg.get("bezirke_ausschliessen", []),
        "ziele": [{"name": z.get("name"), "adresse": z.get("adresse")} for z in cfg.get("ziele", [])],
        "abfahrt_uhrzeit": cfg.get("abfahrt_uhrzeit", "07:30"),
        "quellen": status,
        "nur_als_link": cfg.get("nur_als_link", []),
        "wohnungen": [{k: w.get(k) for k in felder} for w in wohnungen],
    })
    speichere(ZUSTAND, zustand)
    print(f"Fertig: {len(wohnungen)} Wohnungen, davon {len(passend)} passend zum Push-Filter.")


if __name__ == "__main__":
    main()
