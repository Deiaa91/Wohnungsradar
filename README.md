# Wohnungsradar Berlin

Sucht alle 10 Minuten automatisch neue Wohnungen bei den Berliner Wohnungsgesellschaften,
zeigt sie auf einer eigenen Webseite mit Filtern und schickt dir passende Angebote per **Telegram** –
mit Link zur Anzeige.

**Quellen:** inberlinwohnen.de (degewo, Gewobag, HOWOGE, GESOBAU, STADT UND LAND, WBM, berlinovo),
dazu direkt HOWOGE, STADT UND LAND, WBM, außerdem Vonovia, Deutsche Wohnen, Adler Group und Grand City Properties.

Alles läuft kostenlos auf GitHub (Actions + Pages). Du brauchst keinen eigenen Server.

---

## Einrichtung (ca. 10 Minuten)

### 1. Telegram-Bot anlegen
1. Öffne in Telegram den Chat mit **@BotFather** (blauer Haken).
2. Schreib `/newbot`.
3. Gib einen Namen ein, z. B. `Mein Wohnungsradar`.
4. Gib einen Benutzernamen ein, der auf `bot` endet, z. B. `deiaa_wohnung_bot`.
5. BotFather schickt dir einen **Token** (sieht aus wie `7123456789:AAH…`). Kopiere ihn.
6. Öffne deinen neuen Bot über den Link von BotFather und schreib ihm **`/start`**.
   Das ist wichtig: Erst danach darf der Bot dir schreiben.

### 2. Repository auf GitHub anlegen
1. Auf github.com: **New repository** → Name `wohnungsradar` → **Public** → *Create repository*.
   (Public ist nötig, damit GitHub Pages und die Actions kostenlos sind. Dein Token bleibt trotzdem geheim.)
2. **Add file → Upload files** und den kompletten Inhalt dieses Ordners hineinziehen.
   Achte darauf, dass der Ordner **`.github`** mit hochgeladen wird. Auf dem Mac ist er versteckt:
   mit `Cmd + Shift + .` im Finder sichtbar machen.
   *Falls es nicht klappt:* **Add file → Create new file**, als Namen
   `.github/workflows/wohnungsradar.yml` eintippen und den Inhalt der Datei hineinkopieren.

### 3. Token als Geheimnis hinterlegen
**Settings → Secrets and variables → Actions → New repository secret**
- Name: `TELEGRAM_TOKEN`
- Secret: dein Token von BotFather

(Die Chat-ID findet das Skript selbst, weil du dem Bot `/start` geschrieben hast.
Falls nicht: zusätzlich ein Secret `TELEGRAM_CHAT_ID` anlegen.)

### 4. Webseite einschalten
**Settings → Pages → Build and deployment → Source: „GitHub Actions“**

### 5. Starten
**Actions → Wohnungsradar → Run workflow**.
Nach 1–3 Minuten bekommst du in Telegram „Wohnungsradar ist aktiv ✅“.
Deine Seite: `https://DEIN-GITHUB-NAME.github.io/wohnungsradar/`
(Tipp: Auf dem Handy im Browser „Zum Home-Bildschirm hinzufügen“.)

Ab jetzt läuft alles automatisch.

---

## Filter ändern

- **Auf der Webseite:** einfach oben bei „Filter“ einstellen. Wird im Browser gespeichert.
- **Für Telegram:** in `config.json` unter `"push"` (auf GitHub die Datei öffnen → Stift-Symbol → *Commit changes*).
  Auf der Webseite unten gibt es dafür einen Direktlink.

| Einstellung | Bedeutung |
|---|---|
| `min_zimmer` | Zimmer ab (z. B. `3`) |
| `min_flaeche` | Wohnfläche ab in m² (z. B. `75`) |
| `max_qm_preis_warm` | höchstens so viel Euro pro m² warm (z. B. `13`) |
| `max_warmmiete` | höchstens so viel Euro warm, `null` = egal |
| `wbs_erlaubt` | `false` = Wohnungen mit WBS-Pflicht ignorieren |
| `wbs_unklar_zeigen` | `true` = auch melden, wenn die Anzeige nichts zum WBS sagt |

Bezirke ausschließen: `"bezirke_ausschliessen": ["Marzahn-Hellersdorf"]` (oben in `config.json`, nicht unter `push`).
Erlaubt sind Bezirks- oder Ortsteilnamen und Postleitzahlen, z. B. `["Marzahn-Hellersdorf", "Spandau", "13583"]`.
Diese Wohnungen kommen nicht per Telegram und sind auf der Seite ausgeblendet (dort per Häkchen wieder einblendbar).

Vonovia, Deutsche Wohnen und GCP nennen nur die Kaltmiete. Dann wird die Warmmiete geschätzt
(`nebenkosten_schaetzung_pro_qm`, Standard 3 €/m²) und als „geschätzt“ markiert.

## Eigene Suchseiten ergänzen

In `config.json` bei `"quellen"` einen Eintrag hinzufügen:

```json
{"id": "meine-suche", "typ": "karten", "name": "Name", "aktiv": true,
 "url": "https://…/deine-suche", "link_enthaelt": "/expose/", "miete": "kalt"}
```

`link_enthaelt` ist ein Stück Text, das in jedem Link zu einer Anzeige vorkommt.
Das funktioniert nur bei Seiten, die ihre Angebote direkt im HTML zeigen (nicht per JavaScript nachladen).

## Wenn eine Quelle „Fehler“ zeigt

Unten auf der Webseite siehst du für jede Quelle, ob sie funktioniert. Die anderen Quellen laufen weiter.
Websites ändern sich manchmal; dann muss der passende Teil in `scraper/quellen.py` angepasst werden.
Die genaue Fehlermeldung steht unter **Actions →** letzter Lauf **→ Portale durchsuchen**.
