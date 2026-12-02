"""Kleine Helfer: Zahlen lesen, Adressen vereinheitlichen, HTTP-Abrufe."""
import re
import time

import requests

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
    "Accept-Language": "de-DE,de;q=0.9,en;q=0.5",
}

SESSION = requests.Session()
SESSION.headers.update(HEADERS)


def hole(url, methode="GET", versuche=3, **kwargs):
    """Ruft eine URL ab, mit ein paar Wiederholungen bei Netzfehlern."""
    kwargs.setdefault("timeout", 25)
    letzter_fehler = None
    for i in range(versuche):
        try:
            r = SESSION.request(methode, url, **kwargs)
            if r.status_code in (429, 500, 502, 503, 504):
                letzter_fehler = f"HTTP {r.status_code}"
                time.sleep(2 + 3 * i)
                continue
            if r.status_code >= 400:
                ausschnitt = " ".join(r.text[:160].split())
                raise requests.HTTPError(f"HTTP {r.status_code}: {ausschnitt}")
            return r
        except requests.RequestException as e:
            letzter_fehler = str(e)
            time.sleep(2 + 3 * i)
    raise RuntimeError(f"Abruf fehlgeschlagen ({url}): {letzter_fehler}")


_ZAHL = re.compile(r"-?\d[\d.]*(?:,\d+)?")


def zahl(wert):
    """Liest Zahlen wie '1.229,98 €', '61,82 m²', '3', 803 oder '72.68' -> float."""
    if wert is None:
        return None
    if isinstance(wert, (int, float)):
        return float(wert)
    s = str(wert).strip().replace("\xa0", " ")
    if not s:
        return None
    m = _ZAHL.search(s)
    if not m:
        return None
    t = m.group(0).replace(" ", "")
    if "," in t:
        # deutsches Format: 1.229,98
        t = t.replace(".", "").replace(",", ".")
    elif t.count(".") == 1 and len(t.split(".")[1]) == 3 and len(t.split(".")[0]) <= 3:
        # '1.229' ist im deutschen Format tausend-zweihundert-...
        t = t.replace(".", "")
    elif t.count(".") > 1:
        t = t.replace(".", "")
    try:
        return float(t)
    except ValueError:
        return None


def adress_schluessel(adresse, flaeche):
    """Schlüssel, um dieselbe Wohnung aus verschiedenen Quellen zu erkennen."""
    if not adresse or not flaeche:
        return None
    teil = adresse.split(",")[0].lower()
    teil = (teil.replace("ß", "ss").replace("strasse", "str").replace("straße", "str")
            .replace("str.", "str").replace("ä", "ae").replace("ö", "oe").replace("ü", "ue"))
    teil = re.sub(r"[^a-z0-9]", "", teil)
    if not teil:
        return None
    return f"{teil}|{round(float(flaeche))}"


PLZ = re.compile(r"\b(1[0-4]\d{3})\b")


def plz_aus(text):
    m = PLZ.search(text or "")
    return m.group(1) if m else ""


def wbs_aus_text(*texte):
    """True, wenn der Text einen WBS verlangt; False bei 'ohne WBS'; sonst None."""
    t = " ".join(x for x in texte if x).lower()
    if not t:
        return None
    if re.search(r"(ohne|kein|keinen|nicht erforderlich|nicht notwendig)\s*(einen\s*)?wbs|wbs[:\s]*(nicht erforderlich|nein)", t):
        return False
    if re.search(r"\bwbs\b|wohnberechtigungsschein", t):
        return True
    return None
