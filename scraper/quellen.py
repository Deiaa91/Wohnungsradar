"""Die einzelnen Portale ("Quellen").

Jede Quelle liefert eine Liste von Wohnungen im selben Format:
  quelle, sid, gesellschaft, titel, adresse, bezirk, plz, zimmer, flaeche,
  warm, kalt, wbs, url, frei_ab, eingestellt
plus ein Info-Dict: {"vollstaendig": bool, "hinweis": str}.
"vollstaendig" heißt: Die Liste ist komplett, fehlende Wohnungen sind wirklich weg.
"""
import html as html_mod
import json
import re
from urllib.parse import quote, urljoin, urlparse

from bs4 import BeautifulSoup

from hilfen import hole, plz_aus, wbs_aus_text, zahl


def wohnung(**felder):
    basis = dict(quelle="", sid="", gesellschaft="", titel="", adresse="", bezirk="",
                 plz="", zimmer=None, flaeche=None, warm=None, kalt=None, wbs=None,
                 url="", frei_ab="", eingestellt="", miete_unklar=False)
    basis.update(felder)
    if not basis["plz"]:
        basis["plz"] = plz_aus(basis["adresse"])
    return basis


# ---------------------------------------------------------------------------
# inberlinwohnen.de – alle 7 landeseigenen Gesellschaften
# ---------------------------------------------------------------------------
IBW_URL = "https://www.inberlinwohnen.de/wohnungsfinder"
IBW_DOMAINS = {
    "degewo": "degewo", "gewobag": "Gewobag", "howoge": "HOWOGE", "gesobau": "GESOBAU",
    "stadtundland": "STADT UND LAND", "wbm": "WBM", "berlinovo": "berlinovo",
}


def _ibw_gesellschaft(div, link):
    host = urlparse(link or "").netloc.lower()
    for key, name in IBW_DOMAINS.items():
        if key in host.replace("-", ""):
            return name
    for img in div.find_all("img"):
        txt = f"{img.get('alt', '')} {img.get('src', '')}".lower().replace(" ", "").replace("-", "")
        for key, name in IBW_DOMAINS.items():
            if key in txt:
                return name
    return ""


def _ibw_wbs(wert, *texte):
    w = (wert or "").strip().lower()
    if w.startswith("nicht") or w in ("nein", "kein"):
        return False
    if "erforderlich" in w or w == "ja":
        return True
    return wbs_aus_text(*texte)


def _ibw_seite_dl(soup):
    """Normale Variante: jede Wohnung ist ein <div id="apartment-123"> mit <dl>-Listen."""
    ergebnis = []
    for div in soup.find_all("div", id=re.compile(r"^apartment-\d+")):
        sid = re.sub(r"\D", "", div["id"])
        felder = {}
        for dl in div.find_all("dl"):
            for dt in dl.find_all("dt"):
                dd = dt.find_next_sibling("dd")
                if dd:
                    felder[dt.get_text(" ", strip=True).rstrip(":").strip()] = dd.get_text(" ", strip=True)
        link = ""
        for a in div.find_all("a", href=True):
            if "alle details" in a.get_text(" ", strip=True).lower():
                link = a["href"]
                break
        if not link:
            for a in div.find_all("a", href=True):
                if a["href"].startswith("http") and "inberlinwohnen" not in a["href"]:
                    link = a["href"]
                    break
        # Kurzbeschreibung (z. B. "Familienwohnung … nur mit WBS")
        beschreibung = ""
        for el in div.find_all(["p", "h3", "h4", "span"]):
            t = el.get_text(" ", strip=True)
            if 15 <= len(t) <= 200 and "€" not in t and "m²" not in t:
                beschreibung = t
                break
        adr_roh = felder.get("Adresse", "")
        teile = [t.strip() for t in adr_roh.split(",")]
        bezirk = teile[2] if len(teile) >= 3 else ""
        strasse = teile[0] if teile else ""
        plz = plz_aus(adr_roh)
        adresse = f"{strasse}, {plz} Berlin".strip(", ") if strasse else adr_roh
        kalt = zahl(felder.get("Kaltmiete"))
        warm = zahl(felder.get("Gesamtmiete") or felder.get("Warmmiete"))
        ergebnis.append(wohnung(
            quelle="inberlinwohnen", sid=sid,
            gesellschaft=_ibw_gesellschaft(div, link),
            titel=beschreibung, adresse=adresse, bezirk=bezirk, plz=plz,
            zimmer=zahl(felder.get("Zimmeranzahl") or felder.get("Zimmer")),
            flaeche=zahl(felder.get("Wohnfläche")),
            warm=warm, kalt=kalt,
            wbs=_ibw_wbs(felder.get("WBS"), beschreibung),
            url=link or IBW_URL,
            frei_ab=felder.get("Bezugsfertig ab", ""),
            eingestellt=felder.get("Eingestellt am", ""),
        ))
    return ergebnis


def _ibw_seite_snapshots(soup):
    """Ersatz-Variante: Daten aus den Livewire-'wire:snapshot'-Attributen lesen."""
    titel, items, firmen = [], [], []
    for el in soup.find_all(attrs={"wire:snapshot": True}):
        try:
            snap = json.loads(html_mod.unescape(el.get("wire:snapshot", "")))
        except ValueError:
            continue
        name = snap.get("memo", {}).get("name", "")
        d = snap.get("data", {}) or {}
        if name.endswith("collapsible-apartment-title"):
            titel.append(d)
        elif name.endswith("apartment-item"):
            liste = d.get("item") or []
            if liste and isinstance(liste[0], dict):
                it = dict(liste[0])
                it["hasWbs"] = d.get("hasWbs")
                items.append(it)
        elif name.endswith("association"):
            firmen.append(d.get("companyInternalName", ""))
    ergebnis = []
    for i in range(min(len(titel), len(items))):
        t, it = titel[i], items[i]
        kalt = zahl(t.get("rentNet") or it.get("rent_net"))
        nk = (zahl(it.get("extra_costs")) or 0) + (zahl(it.get("heating_costs")) or 0)
        warm = round(kalt + nk, 2) if kalt and nk else None
        plz = str(t.get("zipCode") or "")
        firma = (firmen[i] if i < len(firmen) else "").lower().replace(" ", "").replace("-", "")
        ergebnis.append(wohnung(
            quelle="inberlinwohnen", sid=str(t.get("itemId") or it.get("id") or ""),
            gesellschaft=IBW_DOMAINS.get(firma, firma),
            adresse=f"{t.get('street', '')} {t.get('number', '')}, {plz} Berlin".strip(),
            bezirk=t.get("district", ""), plz=plz,
            zimmer=zahl(t.get("rooms")), flaeche=zahl(t.get("area")),
            warm=warm, kalt=kalt,
            wbs=bool(it.get("hasWbs")) if it.get("hasWbs") is not None else None,
            url=it.get("deeplink") or IBW_URL,
            frei_ab=str(it.get("occupationDate") or "")[:10],
        ))
    return ergebnis


def parse_inberlinwohnen(html):
    soup = BeautifulSoup(html, "html.parser")
    liste = _ibw_seite_dl(soup)
    if not liste:
        liste = _ibw_seite_snapshots(soup)
    gesamt = None
    m = re.search(r"von\s+([\d.]+)\s+Angebot", soup.get_text(" ", strip=True))
    if m:
        gesamt = int(m.group(1).replace(".", ""))
    return liste, gesamt


def inberlinwohnen(cfg, bekannte_ids, voll):
    """Neueste zuerst. Normalerweise nur die ersten Seiten, ab und zu alles."""
    max_inkrementell = cfg.get("max_seiten_normal", 4)
    max_voll = cfg.get("max_seiten_voll", 120)
    alle, vorher_ids = [], None
    gesamt, seite, sauber = None, 1, False
    while True:
        url = IBW_URL if seite == 1 else f"{IBW_URL}?page={seite}"
        liste, g = parse_inberlinwohnen(hole(url).text)
        gesamt = gesamt or g
        ids = [w["sid"] for w in liste]
        if not liste:
            sauber = True
            break
        if vorher_ids is not None and ids == vorher_ids:
            # Server ignoriert ?page= – nicht weiterblättern, nichts löschen.
            break
        vorher_ids = ids
        alle.extend(liste)
        if gesamt and len({w["sid"] for w in alle}) >= gesamt:
            sauber = True
            break
        if not voll:
            neue = [i for i in ids if i not in bekannte_ids]
            if not neue or seite >= max_inkrementell:
                break
        elif seite >= max_voll:
            break
        seite += 1
    eindeutig = list({w["sid"]: w for w in alle}.values())
    if not eindeutig:
        raise RuntimeError("Keine Wohnungen erkannt – hat sich die Seite geändert?")
    return eindeutig, {"vollstaendig": voll and sauber,
                       "hinweis": f"{seite} Seite(n) gelesen" + (f", {gesamt} Angebote insgesamt" if gesamt else "")}


# ---------------------------------------------------------------------------
# HOWOGE – JSON-Schnittstelle
# ---------------------------------------------------------------------------
HOWOGE = "https://www.howoge.de"


def parse_howoge(daten):
    ergebnis = []
    for o in daten.get("immoobjects") or []:
        link = o.get("link") or ""
        if not link:
            continue
        notiz = (o.get("notice") or "").strip()
        wbs_roh = str(o.get("wbs", "")).strip().lower()
        if wbs_roh in ("ja", "yes", "true", "1"):
            wbs = True
        elif wbs_roh in ("nein", "no", "false", "0"):
            wbs = False
        else:
            wbs = wbs_aus_text(notiz, " ".join(o.get("features") or []))
        ergebnis.append(wohnung(
            quelle="howoge", sid=str(o.get("uid") or link), gesellschaft="HOWOGE",
            titel=notiz, adresse=(o.get("title") or "").strip(), bezirk=o.get("district", ""),
            zimmer=zahl(o.get("rooms")), flaeche=zahl(o.get("area")),
            warm=zahl(o.get("rent")), wbs=wbs, url=urljoin(HOWOGE, link),
        ))
    return ergebnis


def howoge(cfg, bekannte_ids, voll):
    url = f"{HOWOGE}/?type=999&tx_howrealestate_json_list%5Baction%5D=immoList"
    r = hole(url, "POST", data={
        "tx_howrealestate_json_list[page]": "1",
        "tx_howrealestate_json_list[limit]": "500",
        "tx_howrealestate_json_list[lang]": "",
    })
    daten = r.json()
    liste = parse_howoge(daten)
    return liste, {"vollstaendig": True, "hinweis": ""}


# ---------------------------------------------------------------------------
# STADT UND LAND – JSON-Schnittstelle
# ---------------------------------------------------------------------------
SUL = "https://www.stadtundland.de"
SUL_API = "https://d2396ha8oiavw0.cloudfront.net/sul-main/immoSearch"


def parse_stadtundland(daten):
    ergebnis = []
    for it in daten.get("data") or []:
        d = it.get("details") or {}
        nummer = str(d.get("immoNumber") or "").strip()
        if not nummer or d.get("immoType", "wohnung") != "wohnung":
            continue
        a = it.get("address") or {}
        kosten = it.get("costs") or {}
        titel = (it.get("headline") or "").strip()
        ergebnis.append(wohnung(
            quelle="stadtundland", sid=nummer, gesellschaft="STADT UND LAND", titel=titel,
            adresse=f"{a.get('street', '')} {a.get('house_number', '')}, {a.get('postal_code', '')} {a.get('city', '')}".strip(),
            bezirk=a.get("precinct", ""), plz=str(a.get("postal_code") or ""),
            zimmer=zahl(d.get("rooms")), flaeche=zahl(d.get("livingSpace")),
            warm=zahl(kosten.get("totalRent") or kosten.get("warmRent")),
            kalt=zahl(kosten.get("coldRent")),
            wbs=wbs_aus_text(titel),
            url=f"{SUL}/wohnungssuche/{quote(nummer, safe='')}",
        ))
    return ergebnis


def stadtundland(cfg, bekannte_ids, voll):
    alle, offset, gesamt = [], 0, None
    for _ in range(30):
        daten = hole(SUL_API, "POST", json={"cat": "wohnung", "offset": offset}).json()
        teil = daten.get("data") or []
        gesamt = daten.get("count", gesamt)
        alle.extend(parse_stadtundland(daten))
        offset += len(teil)
        if not teil or (gesamt is not None and offset >= gesamt):
            break
    return list({w["sid"]: w for w in alle}.values()), {"vollstaendig": True, "hinweis": ""}


# ---------------------------------------------------------------------------
# WBM – HTML-Liste
# ---------------------------------------------------------------------------
WBM = "https://www.wbm.de"
WBM_LISTE = "https://www.wbm.de/wohnungen-berlin/angebote/"


def parse_wbm(html):
    soup = BeautifulSoup(html, "html.parser")
    ergebnis = []
    for karte in soup.select("div.openimmo-search-list-item"):
        a = karte.select_one("a.immo-button-cta") or karte.find("a", href=True)
        if not a or not a.get("href"):
            continue
        url = urljoin(WBM, a["href"])

        def text(sel):
            el = karte.select_one(sel)
            return el.get_text(" ", strip=True) if el else ""

        titel = text(".imageTitle")
        merkmale = " ".join(li.get_text(" ", strip=True) for li in karte.select(".check-property-list li"))
        wbs = True if re.search(r"\bWBS\b", merkmale) else wbs_aus_text(titel)
        ergebnis.append(wohnung(
            quelle="wbm", sid=url, gesellschaft="WBM", titel=titel, adresse=text(".address"),
            bezirk=text(".area"), zimmer=zahl(text(".main-property-rooms")),
            flaeche=zahl(text(".main-property-size")), warm=zahl(text(".main-property-rent")),
            wbs=wbs, url=url,
        ))
    leer = bool(soup.select_one(".openimmo-no-offer-avilable"))
    seiten = [int(m) for m in re.findall(r"[?&]page=(\d+)", html)]
    return ergebnis, leer, max(seiten) if seiten else 1


def wbm(cfg, bekannte_ids, voll):
    alle, seite, letzte = [], 1, 1
    while seite <= min(letzte, 10):
        url = WBM_LISTE if seite == 1 else f"{WBM_LISTE}?page={seite}"
        liste, leer, letzte = parse_wbm(hole(url).text)
        if leer and seite == 1:
            return [], {"vollstaendig": True, "hinweis": "WBM hat gerade keine Angebote"}
        alle.extend(liste)
        seite += 1
    if not alle:
        raise RuntimeError("Keine Wohnungen erkannt – hat sich die Seite geändert?")
    return list({w["sid"]: w for w in alle}.values()), {"vollstaendig": True, "hinweis": ""}


# ---------------------------------------------------------------------------
# Vonovia und Deutsche Wohnen – gemeinsame JSON-Schnittstelle
# (liefert nur die Kaltmiete; die Warmmiete wird später geschätzt)
# ---------------------------------------------------------------------------
def _vonovia_art(api, basis, pfad, quelle, name, extra):
    alle, limit = [], 100
    for seite in range(10):
        params = {"rentType": "miete", "city": "Berlin", "immoType": "wohnung",
                  "limit": str(limit), "offset": str(seite * limit), "orderBy": "date_asc"}
        params.update(extra)
        daten = None
        fehler = ""
        for kopf in ({"Accept": "application/json, text/plain, */*", "Referer": basis + "/"},
                     {"Accept": "*/*", "Referer": basis + "/zuhause-finden/", "Origin": basis,
                      "Sec-Fetch-Mode": "cors", "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Dest": "empty"},
                     {"Accept": "*/*"}):
            try:
                daten = hole(api, versuche=1, params=params, headers=kopf).json()
                break
            except (RuntimeError, ValueError) as e:
                fehler = str(e)
        if daten is None:
            raise RuntimeError(fehler)
        teil = daten.get("results") or []
        for it in teil:
            wid = str(it.get("wrk_id") or "")
            if not wid:
                continue
            slug = str(it.get("slug") or "")
            if slug.startswith("http"):
                url = slug
            elif slug:
                url = f"{basis}{pfad}{slug.lstrip('/')}"
            else:
                url = f"{basis}{pfad}"
            ort = str(it.get("ort") or "")
            bezirk = ort.split("OT", 1)[1].strip() if "OT" in ort else ""
            titel = str(it.get("titel") or "")
            warm = None
            for k in ("warmmiete", "preis_warm", "gesamtmiete", "warmMiete"):
                if it.get(k):
                    warm = zahl(it.get(k))
                    break
            alle.append(wohnung(
                quelle=quelle, sid=wid, gesellschaft=name, titel=titel,
                adresse=f"{it.get('strasse', '')}, {it.get('plz', '')} {ort.split('OT')[0].strip()}".strip(", "),
                bezirk=bezirk, plz=str(it.get("plz") or ""),
                zimmer=zahl(it.get("anzahl_zimmer")), flaeche=zahl(it.get("groesse")),
                kalt=zahl(it.get("preis")), warm=warm, wbs=wbs_aus_text(titel), url=url,
            ))
        if len(teil) < limit:
            break
    return list({w["sid"]: w for w in alle}.values()), {"vollstaendig": True, "hinweis": "nur Kaltmiete, warm geschätzt"}


def vonovia(cfg, bekannte_ids, voll):
    return _vonovia_art("https://www.vonovia.de/api/real-estate/list", "https://www.vonovia.de",
                        "/zuhause-finden/", "vonovia", "Vonovia", {})


def deutschewohnen(cfg, bekannte_ids, voll):
    return _vonovia_art("https://www.deutsche-wohnen.com/api/deuwo-real-estate/list",
                        "https://www.deutsche-wohnen.com", "/mieten/mietangebote/",
                        "deutschewohnen", "Deutsche Wohnen", {"dataSet": "deuwo"})


# ---------------------------------------------------------------------------
# Allgemeiner "Karten"-Leser für beliebige Suchseiten (Adler, GCP, eigene Links)
# Sucht Links zu Exposés und liest Zimmer, m², Miete und Adresse aus dem Text
# drumherum. Funktioniert nur bei Seiten, die ihre Angebote direkt im HTML haben.
# ---------------------------------------------------------------------------
_RE_ZIMMER = re.compile(r"(\d+(?:[.,]5)?)\s*(?:-\s*)?(?:Zimmer|Zi\.?|Raum|Räume)\b", re.I)
_RE_FLAECHE = re.compile(r"(\d{2,3}(?:[.,]\d{1,2})?)\s*(?:m²|m2|qm)", re.I)
_RE_PREIS = re.compile(r"(\d{1,2}\.\d{3}(?:,\d{1,2})?|\d{3,4}(?:,\d{1,2})?)\s*(?:€|EUR|Euro)", re.I)
_HAUSNR = r"\d+\s?[a-zA-Z]?(?:\s?[-/]\s?\d+\s?[a-zA-Z]?)?"
_ORT = r"[A-ZÄÖÜ][\wäöüß\-]+(?:[ -]\(?[A-ZÄÖÜ][\wäöüß\-)]+)?"
_RE_ADRESSE = re.compile(rf"^(?:.*?\s)?([A-ZÄÖÜ][\wäöüß.\-]+(?:\s[A-ZÄÖÜa-zäöüß.\-]+){{0,3}}\s{_HAUSNR}),?\s*(\d{{5}})\s+({_ORT})")
_STRASSEN_ENDE = r"(?:str\.|straße|strasse|weg|allee|platz|damm|ring|ufer|chaussee|gasse|pfad|steig|zeile|promenade|markt|hof|berg|garten|anger|park|stieg|kiez|aue|tor)"
_RE_ADRESSE_LOSE = re.compile(rf"([A-ZÄÖÜ][\wäöüß\-]*{_STRASSEN_ENDE}(?:\s[A-ZÄÖÜ][\wäöüß\-]*)?\s?{_HAUSNR}),?\s*(\d{{5}})\s+({_ORT})", re.I)
_RE_ADRESSE_OHNE_PLZ = re.compile(rf"([A-ZÄÖÜ][\wäöüß\-]*{_STRASSEN_ENDE}(?:\s[A-ZÄÖÜ][\wäöüß\-]*)?\s?{_HAUSNR}),\s*({_ORT})", re.I)


def _adresse_finden(karte, text):
    for s in karte.stripped_strings:
        s = " ".join(s.split())
        m = _RE_ADRESSE.search(s)
        if m and len(s) < 120:
            return m.group(1).strip(), m.group(2), m.group(3).strip()
    m = _RE_ADRESSE_LOSE.search(text)
    if m:
        return m.group(1).strip(), m.group(2), m.group(3).strip()
    m = _RE_ADRESSE_OHNE_PLZ.search(text)
    if m:
        return m.group(1).strip(), "", m.group(2).strip()
    # Straße und "PLZ Ort" stehen in getrennten Elementen (z. B. Adler)
    teile = [" ".join(x.split()) for x in karte.stripped_strings]
    ort = next((re.match(rf"^(\d{{5}})\s+({_ORT})$", x) for x in teile if re.match(r"^\d{5}\s+\S", x)), None)
    strasse = next((x for x in teile if len(x) < 50 and re.match(rf"^[A-ZÄÖÜ][\wäöüß.\- ]+\s{_HAUSNR}$", x)), None)
    if ort and strasse:
        return strasse, ort.group(1), ort.group(2)
    return None


def _ist_berlin(text, adr, url=""):
    if "berlin" in urlparse(url).path.lower():
        return True
    if adr:
        return "berlin" in adr[2].lower()
    return bool(re.search(r"\b1[0-4]\d{3}\s+Berlin\b|\bBerlin[- ](?:[A-ZÄÖÜ])", text))


def _karte_finden(a, muster, basis_url):
    el = a
    for _ in range(8):
        el = el.parent
        if el is None or el.name in ("body", "html"):
            return None
        links = {urljoin(basis_url, x["href"]).split("#")[0]
                 for x in el.find_all("a", href=True) if muster in x["href"]}
        if len(links) > 1:
            return None
        text = el.get_text(" ", strip=True)
        if _RE_FLAECHE.search(text) and _RE_PREIS.search(text):
            return el
    return None


def parse_karten(html, basis_url, muster, name, quelle, miete_art="unbekannt", nur_berlin=True):
    soup = BeautifulSoup(html, "html.parser")
    gesehen, ergebnis = set(), []
    for a in soup.find_all("a", href=True):
        if muster not in a["href"]:
            continue
        url = urljoin(basis_url, a["href"]).split("#")[0]
        if url in gesehen:
            continue
        karte = _karte_finden(a, muster, basis_url)
        if karte is None:
            continue
        gesehen.add(url)
        text = " ".join(karte.get_text(" ", strip=True).split())
        adr = _adresse_finden(karte, text)
        if nur_berlin and not _ist_berlin(text, adr, url):
            continue
        z = _RE_ZIMMER.search(text)
        f = _RE_FLAECHE.search(text)
        preise = [(m, zahl(m.group(1))) for m in _RE_PREIS.finditer(text)]
        preise = [(m, p) for m, p in preise if p and p >= 150]
        if not preise:
            continue
        m_preis, preis = preise[0]
        umfeld = text[max(0, m_preis.start() - 40): m_preis.end() + 40].lower()
        art = miete_art
        if "warm" in umfeld or "gesamt" in umfeld:
            art = "warm"
        elif "kalt" in umfeld or "netto" in umfeld or "grundmiete" in umfeld:
            art = "kalt"
        ueberschrift = karte.find(["h2", "h3", "h4"])
        titel = (ueberschrift.get_text(" ", strip=True) if ueberschrift else a.get_text(" ", strip=True))[:140]
        ergebnis.append(wohnung(
            quelle=quelle, sid=url, gesellschaft=name, titel=titel,
            adresse=f"{adr[0]}, {adr[1]} {adr[2]}".replace(",  ", ", ") if adr else "",
            zimmer=zahl(z.group(1)) if z else None, flaeche=zahl(f.group(1)) if f else None,
            kalt=preis if art == "kalt" else None,
            warm=preis if art in ("warm", "unbekannt") else None,
            miete_unklar=(art == "unbekannt"),
            wbs=wbs_aus_text(text), url=url,
        ))
    return ergebnis


def karten(cfg, bekannte_ids, voll):
    url = cfg["url"]
    muster = cfg.get("link_enthaelt") or urlparse(url).path.rstrip("/").split("/")[-1]
    html = hole(url).text
    liste = parse_karten(html, url, muster, cfg.get("name", ""), cfg["id"],
                         cfg.get("miete", "unbekannt"), cfg.get("nur_berlin", True))
    if liste and not liste[0]["adresse"]:
        karte = _karte_finden(BeautifulSoup(html, "html.parser").find("a", href=lambda h: h and muster in h), muster, url)
        if karte is not None:
            print("    Karte ohne Adresse:", " ".join(" | ".join(karte.stripped_strings).split())[:500])
    if not liste:
        alle = parse_karten(html, url, muster, cfg.get("name", ""), cfg["id"], "unbekannt", False)
        links = len({a for a in re.findall(r'href="([^"]*)"', html) if muster in a})
        if alle:
            orte = ", ".join(sorted({w["adresse"].split(",")[-1].strip() for w in alle if w["adresse"]})[:6])
            raise RuntimeError(f"{len(alle)} Angebote gefunden, aber keins in Berlin ({orte})")
        soup = BeautifulSoup(html, "html.parser")
        for a in [a for a in soup.find_all("a", href=True) if muster in a["href"]][2:5]:
            el = a
            for _ in range(4):
                el = el.parent if el.parent is not None else el
            print("    Beispiel-Link:", a["href"][:100], "| Umgebung:", " ".join(el.get_text(" ", strip=True).split())[:300])
        raise RuntimeError(f"Keine Wohnungen erkannt ({links} passende Links, {len(html)} Zeichen HTML)")
    return liste, {"vollstaendig": True, "hinweis": "experimentell"}


TYPEN = {
    "inberlinwohnen": inberlinwohnen,
    "howoge": howoge,
    "stadtundland": stadtundland,
    "wbm": wbm,
    "vonovia": vonovia,
    "deutschewohnen": deutschewohnen,
    "karten": karten,
}
