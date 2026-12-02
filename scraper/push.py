"""Push-Nachrichten per Telegram (und optional ntfy).

Telegram braucht zwei GitHub-Secrets:
  TELEGRAM_TOKEN    – bekommst du von @BotFather
  TELEGRAM_CHAT_ID  – deine Chat-ID (optional: fehlt sie, wird sie automatisch
                      erkannt, sobald du deinem Bot einmal /start geschrieben hast)
"""
import html
import os
from urllib.parse import quote_plus

import requests

_chat_id_cache = {}


def _fmt(x, nach=0):
    if x is None:
        return "?"
    s = f"{x:,.{nach}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def _zimmer(x):
    return _fmt(x, 1).replace(",0", "")


def telegram_chat_id(zustand=None):
    """Chat-ID aus dem Secret, aus dem gespeicherten Zustand oder per getUpdates."""
    cid = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if cid:
        return cid
    if zustand is not None and zustand.get("telegram_chat_id"):
        return zustand["telegram_chat_id"]
    if "id" in _chat_id_cache:
        return _chat_id_cache["id"]
    token = os.environ.get("TELEGRAM_TOKEN", "").strip()
    if not token:
        return ""
    try:
        r = requests.get(f"https://api.telegram.org/bot{token}/getUpdates", timeout=15)
        for upd in reversed(r.json().get("result", [])):
            msg = upd.get("message") or upd.get("my_chat_member") or {}
            chat = msg.get("chat") or {}
            if chat.get("id"):
                _chat_id_cache["id"] = str(chat["id"])
                if zustand is not None:
                    zustand["telegram_chat_id"] = str(chat["id"])
                print(f"  Telegram-Chat-ID erkannt: {chat['id']}")
                return str(chat["id"])
    except (requests.RequestException, ValueError) as e:
        print(f"  Telegram getUpdates fehlgeschlagen: {e}")
    print("  Keine Telegram-Chat-ID gefunden – schreib deinem Bot einmal /start.")
    return ""


def telegram_chats_anzeigen():
    """Zeigt im Protokoll, welche Chats/Gruppen dem Bot zuletzt geschrieben haben (für die Einrichtung)."""
    token = os.environ.get("TELEGRAM_TOKEN", "").strip()
    if not token:
        return
    try:
        r = requests.get(f"https://api.telegram.org/bot{token}/getUpdates", timeout=15)
        chats = {}
        for upd in r.json().get("result", []):
            for feld in ("message", "my_chat_member", "channel_post"):
                chat = (upd.get(feld) or {}).get("chat") or {}
                if chat.get("id"):
                    name = chat.get("title") or chat.get("first_name") or ""
                    chats[chat["id"]] = f"{chat['id']} ({chat.get('type')}: {name})"
        if chats:
            print("Telegram-Chats, die dem Bot zuletzt geschrieben haben:", "; ".join(chats.values()))
    except (requests.RequestException, ValueError):
        pass


def maps_link(adresse):
    """Google-Maps-Link zur Adresse (oder None, wenn keine Adresse bekannt ist)."""
    adresse = (adresse or "").strip().strip(",")
    if not adresse:
        return None
    if "berlin" not in adresse.lower():
        adresse += ", Berlin"
    return "https://www.google.com/maps/search/?api=1&query=" + quote_plus(adresse)


def telegram(text_html, url=None, knopf="Anzeige öffnen", zustand=None, extra=None):
    token = os.environ.get("TELEGRAM_TOKEN", "").strip()
    if not token:
        return False
    ids = [c.strip() for c in telegram_chat_id(zustand).split(",") if c.strip()]
    if not ids:
        return False
    daten = {"text": text_html, "parse_mode": "HTML", "disable_web_page_preview": False}
    reihe = [{"text": knopf, "url": url}] if url else []
    reihe += [{"text": t, "url": u} for t, u in (extra or []) if u]
    if reihe:
        daten["reply_markup"] = {"inline_keyboard": [reihe]}
    erfolg = False
    for chat_id in ids:  # mehrere IDs mit Komma trennen, z. B. "123,-100456"
        try:
            r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                              json=dict(daten, chat_id=chat_id), timeout=15)
            if r.ok:
                erfolg = True
            else:
                print(f"  Telegram-Fehler ({chat_id}): {r.status_code} {r.text[:200]}")
        except requests.RequestException as e:
            print(f"  Telegram fehlgeschlagen ({chat_id}): {e}")
    return erfolg


def ntfy(titel, text, url=None):
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        return False
    server = os.environ.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
    daten = {"topic": topic, "title": titel, "message": text, "tags": ["house"], "priority": 4}
    if url:
        daten["click"] = url
    try:
        return requests.post(server + "/", json=daten, timeout=15).ok
    except requests.RequestException:
        return False


def kanal_vorhanden():
    return bool(os.environ.get("TELEGRAM_TOKEN") or os.environ.get("NTFY_TOPIC"))


def nachricht(titel, text, url=None, knopf="Öffnen", zustand=None):
    """Einfache Nachricht an alle eingerichteten Kanäle."""
    e = html.escape
    t = f"<b>{e(titel)}</b>\n{e(text)}"
    if url:
        t += f"\n{e(url)}"
    ok1 = telegram(t, url, knopf, zustand)
    ok2 = ntfy(titel, text, url)
    if not (ok1 or ok2):
        print(f"  (keine Push-Nachricht verschickt: {titel})")
    return ok1 or ok2


def wohnung_melden(w, zustand=None, neu=True):
    e = html.escape
    warm = f"{_fmt(w.get('warm'))} € warm" + (" (geschätzt)" if w.get("warm_geschaetzt") else "")
    if w.get("miete_unklar"):
        warm = f"{_fmt(w.get('warm'))} € (warm/kalt unklar)"
    kopf = f"🏠 {'Neu: ' if neu else ''}{_zimmer(w.get('zimmer'))} Zimmer · {_fmt(w.get('flaeche'))} m² · {warm}"
    zeilen = [f"<b>{e(kopf)}</b>"]
    if w.get("qm_preis"):
        zeilen.append(f"💶 {_fmt(w['qm_preis'], 2)} €/m² warm")
    ort = ", ".join(x for x in (w.get("adresse", ""), w.get("bezirk")) if x)
    if ort:
        zeilen.append(f"📍 {e(ort)}")
    zeilen.append(f"🏢 {e(w.get('gesellschaft') or w.get('quelle') or '')}")
    if w.get("wbs") is False:
        zeilen.append("✅ kein WBS nötig")
    elif w.get("wbs") is None:
        zeilen.append("❔ WBS: unklar – bitte in der Anzeige prüfen")
    if w.get("frei_ab"):
        zeilen.append(f"📅 frei ab {e(w['frei_ab'])}")
    if w.get("titel"):
        zeilen.append(f"<i>{e(w['titel'][:150])}</i>")
    if w.get("url"):
        zeilen.append(f'\n🔗 <a href="{e(w["url"], quote=True)}">Zum Angebot</a>\n{e(w["url"])}')
    karte = maps_link(w.get("adresse"))
    ok1 = telegram("\n".join(zeilen), w.get("url"), "Anzeige öffnen", zustand, [("📍 Google Maps", karte)])
    ok2 = ntfy(kopf.replace("🏠 ", ""), "\n".join(z for z in (ort, w.get("titel", "")) if z), w.get("url"))
    return ok1 or ok2
