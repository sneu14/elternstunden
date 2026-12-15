# Elternstunden – Verwaltung der Elternarbeitsstunden

Python/Flask-Anwendung mit PostgreSQL. Läuft komplett per Docker Compose inklusive Caddy als HTTPS-Proxy mit automatischem Let's-Encrypt-Zertifikat.

## Funktionen

| Bereich | Inhalt |
|---|---|
| **Admin** `/admin` | Übersicht mit Diagrammen (Soll/Ist kumuliert, Stunden pro Monat, Statusverteilung), farbige Familienliste, Stunden erfassen (Tätigkeit mit Vorschlägen aus allen bisherigen Einträgen), Freigaben, Übersicht aller Stunden mit CSV-Export, Tätigkeiten, Kita-Einstellungen, Benutzer, CSV-Export, **Einstellungen** in Gruppen mit Sprungleiste (Darstellung, Gruppen & Beträge, E-Mail inkl. Monatsversand und Protokoll, Info-Dashboard, Zeitplan & Datensicherung, Sicherheit & Datenschutz) |
| **Eltern-App** `/app` | Für Smartphones: Stand ansehen, Stunden einreichen (Tätigkeit mit Vorschlägen aus den eigenen bisherigen Einträgen), eigene Einträge sehen, noch offene Einträge zurückziehen |
| **Login Eltern** | QR-Code mit persönlichem Token → Cookie (≈ 13 Monate). Der Code lässt sich im Admin neu setzen, dann ist der alte sofort ungültig. Einzeln oder gesammelt druckbar (A4, 2 Karten pro Zeile) |
| **Monats-Mail** | Container `scheduler`, standardmäßig am 1. des Monats um 07:00. Die Zeitpläne für Versand und Buchung der festen Tätigkeiten stehen unter **Einstellungen → Zeitplan** (Cron-Ausdrücke, werden geprüft und vom Scheduler ohne Neustart übernommen); vor dem Versand werden fällige feste Tätigkeiten gebucht. Pro Monat höchstens eine Mail je Familie. Text- und HTML-Version mit Stand und Hinweis „vor/hinter dem Soll“. Der persönliche Link zur Eltern-App lässt sich unter Admin → E-Mail ausschalten – dann dienen die Mails nur zur Information, und die Eltern-App kann später freigegeben werden |

### Berechnung
* Kontingent pro **Kita** (Standard) und optional **pro Familie** individuell.
* **Kita-Jahr:** Standard ist der 1. des Startmonats der Kita (z. B. 1. September). Unter **Kita → Kita-Jahre** kann pro Kita-Jahr ein abweichender Beginn gesetzt werden, z. B. der 15.08.2025 für 2025/26. Ein Kita-Jahr endet immer am Tag vor dem Beginn des nächsten, sodass keine Lücken entstehen. Der Beginn muss im jeweiligen Kalenderjahr liegen, und ein Kita-Jahr darf zwischen etwa 6 und 18 Monaten lang sein.
* **Erstes Kita-Jahr der Anwendung:** Beim ersten Start wird das laufende Kita-Jahr (bzw. das Jahr des frühesten Eintrags) festgehalten. Frühere Jahre erscheinen nirgends – weder in der Jahresauswahl noch in Familienansicht, Datenblatt-PDF oder als ausstehender Jahresabschluss. Unter **Kita → Kita-Jahre** lässt es sich ändern; ältere Einträge (z. B. per CSV-Import) erweitern den Zeitraum automatisch.
* **Soll bis heute** wird tagesgenau berechnet: Jahreskontingent / Tage des Kita-Jahres × vergangene Tage (bis einschließlich gestern). Das Soll wächst also jeden Tag ein Stück; bei Beginn am 1.9. enthält die Mail am 1. Oktober genau das Soll für September. Ist ein Kita-Jahr länger oder kürzer als ein Jahr, verteilt sich das Kontingent auf dessen Tage. Für Eltern (Eltern-App, PDF-Aushang, Info-Dashboard) wird das bisherige Soll **auf volle Stunden aufgerundet** angezeigt, ebenso die Differenz dazu; Ampel und Betrag rechnen mit dem genauen Wert.
* Beginnt oder endet die Mitgliedschaft im laufenden Jahr, zählen nur die Tage der Mitgliedschaft (Ein- und Austrittstag eingeschlossen); das Jahressoll ist entsprechend anteilig.
* **Auswahl des Kita-Jahres:** Übersicht, Familienliste, CSV-Export und Familienansicht haben eine Jahresauswahl. In vergangenen Jahren erscheinen auch inzwischen ausgeschiedene (inaktive) Familien, sofern sie damals Mitglied waren oder Stunden hatten.
* **Eintragen durch Eltern:** nur für heute und bis zu einer bestimmten Zahl von Tagen rückwirkend – Standard 21 Tage, unter **Kita** einstellbar (0–365). Einträge in der Zukunft sind für Eltern nicht möglich. Die Verwaltung kann weiterhin beliebig nachtragen.
* **Ist** = nur **freigegebene** Stunden. Von Eltern eingereichte Stunden sind zunächst „offen“. Vom Admin erfasste Stunden gelten sofort als freigegeben.

### Tätigkeiten

Die Kita kann anfallende Arbeiten als **Tätigkeiten** anbieten (Admin → **Tätigkeiten**), z. B. „Sandkasten auffüllen, ca. 2 h, bis 15.10.“.

* **Anlegen / bearbeiten / löschen:** durch Admins oder durch eigene Benutzer mit der Rolle **„Tätigkeiten“** (Admin → Benutzer). Admins können dort auch das **Passwort anderer Benutzer neu setzen** („Passwort…“); der Benutzer wird dabei auf allen Geräten abgemeldet. Diese Benutzer sehen die Tätigkeiten und ihr eigenes Konto – keine Familienansicht und keine Einstellungen.
* **Gruppen für Benutzer mit Rolle „Tätigkeiten“:** Unter Admin → Benutzer lassen sich einem solchen Benutzer eine oder mehrere **Gruppen** zuordnen (z.B. der Gruppenleitung). Er sieht dann zusätzlich unter **Freigaben** und **Stunden** die Einträge der Familien dieser Gruppen und kann sie **freigeben, ablehnen oder zurücksetzen**. Einträge anderer Familien, die Familienansicht, das Bearbeiten oder Anlegen von Stunden und der CSV-Export und alle Einstellungen bleiben der Administration vorbehalten. Ohne zugeordnete Gruppe bleibt es bei den Tätigkeiten.
* **Sichtbarkeit:** Eine Tätigkeit kann optional einer oder mehreren Gruppen zugeordnet werden. Familien sehen nur Tätigkeiten ohne Gruppe sowie die ihrer eigenen Gruppen. Mit **„Sichtbar ab“** erscheint eine Tätigkeit erst ab diesem Tag in der Eltern-App, auf dem Aushang und im Info-Dashboard; in der Verwaltung ist sie vorher schon mit dem Datum gekennzeichnet und kann direkt einer Familie zugeordnet werden.
* **Übernehmen:** In der Eltern-App (Reiter „Tätigkeiten“) übernimmt eine Familie eine Tätigkeit. Sie ist ab dann für alle anderen Familien unsichtbar; auch bei gleichzeitigen Klicks bekommt sie nur eine Familie. Eine Familie kann höchstens 5 Tätigkeiten gleichzeitig übernehmen (änderbar unter **Einstellungen → Sicherheit & Limits**) und sie wieder zurückgeben. Die Verwaltung sieht, welche Familie übernommen hat, und kann die Buchung aufheben.
* **Erledigen:** Nach Erledigung trägt die Familie Datum und Stunden ein. Daraus entsteht ein normaler Stundeneintrag, der unter **Freigaben** geprüft wird. Die Tätigkeit ist dann erledigt und für die Tätigkeiten-Verwaltung ausgeblendet; Admins finden sie unter „Erledigte anzeigen“.
* **Direkt zuordnen:** Beim Anlegen oder Bearbeiten kann die Tätigkeit optional gleich einer Familie zugeordnet werden. Sie gilt dann als übernommen, die Familie findet sie in der App unter „Von Ihnen übernommen“.
* **Noch frei:** Übersicht und Tätigkeiten-Seite zeigen, wie viele Tätigkeiten mit zusammen wie vielen (geschätzten) Stunden noch zu vergeben sind – passend zum Gruppenfilter.
* **Auf dem Aushang:** Der PDF-Aushang listet die offenen Tätigkeiten mit je einem QR-Code. Er öffnet die Tätigkeit direkt in der Eltern-App (`/app/taetigkeiten/<id>`). Wer noch nicht angemeldet ist, scannt zuerst seinen persönlichen QR-Code und landet danach direkt bei der Tätigkeit.
* **Direkt buchen (Admins):** Bei einer übernommenen Tätigkeit bucht „⏱ buchen“ die Stunden gleich für die Familie – der Eintrag ist sofort freigegeben, die Tätigkeit gilt als erledigt. Praktisch, wenn die Kita die Erledigung selbst bestätigt.
* „⧉“ legt eine neue Tätigkeit mit einer bestehenden als Vorlage an.

### Übersicht aller Stunden

* Unter **Stunden** stehen alle Einträge eines Kita-Jahres: aus der Eltern-App, von der Kita erfasst, importiert und automatisch gebuchte feste Tätigkeiten.
* **Filter:** Kita-Jahr, Gruppe, Familie, Status (offen / freigegeben / abgelehnt), Herkunft und Suche in Tätigkeit und Person. Kacheln zeigen Anzahl und Stunden je Status für die aktuelle Auswahl. Bei vielen Einträgen wird seitenweise geblättert (100 pro Seite).
* **CSV-Export** enthält genau die gefilterten Einträge (alle Seiten) mit Datum, Familie, Gruppen, Stunden, Tätigkeit, Person, Status, Herkunft, Zeitpunkt des Eintrags, Prüfung und Ablehnungsgrund. Format wie der Familien-Export (Semikolon, UTF-8 mit BOM für Excel).

### Feste Tätigkeiten

Dauerhafte Aufgaben mit **festem Stundensatz pro Monat** (z. B. Hausmeisterdienst, Wäsche) werden unter Admin → Tätigkeiten → **Feste Tätigkeiten** angelegt und einer oder mehreren Familien zugeordnet (jeweils mit Startmonat).

* **Automatische Buchung:** Am Monatsanfang (Container `scheduler`, Standard täglich 00:05; der Monatsversand bucht außerdem vorher selbst, die Mail enthält die Stunden also immer) bekommt jede zugeordnete Familie die Monatsstunden als **freigegebenen Eintrag** am 1. des Monats gutgeschrieben (Herkunft „automatisch“). Je Tätigkeit, Familie und Monat wird höchstens einmal gebucht. Lief der Scheduler nicht, wird beim Start nachgeholt, innerhalb des laufenden Kita-Jahres. Manuell: `docker compose exec web flask book-fixed`.
* **Beim Zuordnen** wird der laufende Monat sofort gebucht (bzw. alle Monate ab dem Startmonat innerhalb des laufenden Kita-Jahres).
* **Gebucht wird nur**, solange die feste Tätigkeit aktiv ist (Pausieren möglich) und die Familie aktiv und im jeweiligen Monat Mitglied ist.
* **Änderungen** (Stunden, Zuordnung entfernen, Tätigkeit löschen) wirken nur auf künftige Monate; gebuchte Einträge bleiben erhalten und lassen sich bei der Familie bearbeiten oder löschen. Ein gelöschter Monat wird nicht erneut gebucht.
* Familienansicht, Eltern-App und Datenblatt zeigen die zugeordneten festen Tätigkeiten.
* **Beim Erfassen von Stunden** (Admin → Stunden → + Stunden) erscheinen rechts neben dem Formular, sobald eine Familie
  gewählt ist, ihre festen Tätigkeiten, die letzten 5 automatischen Buchungen und die letzten 5 sonst eingetragenen
  Stunden (mit Status, falls noch offen oder abgelehnt) – so lassen sich doppelte Einträge vermeiden.

### Datensicherung (JSON)

Unter **Einstellungen → Datensicherung** lassen sich **alle Daten** als JSON-Datei herunterladen und wieder einspielen: Familien (inkl. QR-Zugängen), Einträge, Überträge und Jahresabschlüsse, Tätigkeiten, feste Tätigkeiten, Gruppen, Kita-Jahre, Einstellungen, Logo, Mail-Protokoll und Benutzer (mit Passwort-Hashes). Nicht gesichert werden nur kurzlebige Daten (Rate-Limit-Zähler, unfertige CSV-Importe).

* **Einspielen ersetzt den gesamten Datenbestand** – nach Eingabe von „WIEDERHERSTELLEN“. Es läuft in einer Transaktion: Schlägt etwas fehl (ungültige Datei, falsches Format, fehlerhafter Wert), bleibt alles unverändert. Danach gelten die Benutzer und Passwörter aus der Sicherung.
* Export und Import lesen den Aufbau aus dem Datenmodell; Sicherungen älterer Programmversionen lassen sich einspielen (fehlende Spalten erhalten ihren Standardwert), Sicherungen neuerer Versionen werden abgelehnt.
* Die Datei enthält personenbezogene Daten, Passwort-Hashes und die QR-Zugangscodes der Familien – sicher aufbewahren.
  Größe bis 50 MB (`BACKUP_MAX_BYTES`).
* **Das SMTP-Passwort wird nicht gesichert.** Beim Einspielen bleibt das auf dem Server gespeicherte Passwort erhalten;
  auf einem neuen Server muss es unter **Einstellungen → E-Mail** neu eingetragen werden.
* **Nur für die volle Administration:** Herunterladen und Einspielen verlangen zusätzlich das **eigene Passwort**
  (nach 5 Fehlversuchen 15 Minuten gesperrt). Benutzer der Rolle „Tätigkeiten“ – auch mit Gruppen – haben keinen
  Zugriff auf Sicherungen und Einstellungen.
* Für eine vollständige Sicherung des Servers (inkl. Geheimnissen) bleibt zusätzlich `docker compose exec db pg_dump …` sinnvoll.

**Automatische Sicherung ins Dateisystem:** Der Scheduler schreibt jede Nacht (Standard 02:30, unter
**Einstellungen → Zeitplan** änderbar, „aus“ schaltet sie ab) eine Sicherung im selben Format, gzip-komprimiert, nach
`/backups` im Container: `elternstunden-sicherung-JJJJ-MM-TT_HHMMSS.json.gz`.

* Ältere Dateien werden nach jeder Sicherung gelöscht (Standard: nach 14 Tagen, ebenfalls im Zeitplan einstellbar).
  Andere Dateien im Verzeichnis bleiben unangetastet.
* Die Dateien sind nur für den Container-Benutzer lesbar (Rechte 600) und erscheinen erst vollständig geschrieben unter
  ihrem Namen.
* Unter **Einstellungen → Datensicherung** stehen Zeitpunkt und Ergebnis der letzten Sicherung (auch Fehler) sowie die
  neuesten Dateien; **„Jetzt sichern“** schreibt sofort eine Sicherung, z.B. um das Verzeichnis zu prüfen.
* **Wiederherstellen:** Die `.json.gz`-Datei direkt unter „Sicherung einspielen“ hochladen (oder vorher entpacken).
* **Wo liegen die Dateien?** Im Docker-Volume `backups`; den Pfad auf dem Host zeigt
  `docker volume inspect elternstunden_backups` (Name = Projektordner + `_backups`). Zum Kopieren:
  `docker compose cp scheduler:/backups ./sicherungen`.
* **Eigenes Verzeichnis auf dem Host** (z.B. für ein bestehendes Server-Backup): in `docker-compose.override.yml`
  für `web` und `scheduler` `- /pfad/auf/dem/host:/backups` eintragen. Das Verzeichnis muss dem Container-Benutzer
  gehören: `sudo chown $(docker compose run --rm --no-deps --entrypoint id web -u) /pfad/auf/dem/host` und
  `sudo chmod 700 /pfad/auf/dem/host`. **Wichtig:** Die Benutzer-ID des Containers kann auf dem Host einem anderen
  Konto gehören – das Verzeichnis deshalb unter einem Ordner anlegen, den nur root betreten darf (z.B. `/root/…`
  oder ein Ordner mit `chmod 700`), damit kein anderes Konto auf dem Server die Sicherungen lesen kann.

### PDF-Ausgaben

* **Aushang für alle Eltern** (Übersicht → „PDF-Aushang“): eine A4-Seite mit dem Stand der ganzen Kita – vor oder hinter dem Plan, Kennzahlen, Fortschritt zum Jahresziel, Verlauf und eine anonyme Verteilung der Familien nach Ampel. Optional mit eigenem Hinweistext (z. B. nächste Aktion) und – standardmäßig – mit den offenen Tätigkeiten als **Abreißzettel** im Querformat (sechs pro Seite): jede Tätigkeit ist ein senkrecht nach unten hängender Streifen mit QR-Code; an den gestrichelten Linien von unten (mit Schere) bis zur gepunkteten Linie einschneiden, dann kann man sich die Tätigkeit abreißen und mitnehmen. Die Kopfleiste mit der Anleitung bleibt am Aushang. Jeder Streifen trägt den Hinweis, den QR-Code noch am selben Tag zu scannen – nicht übernommene Aufgaben werden am nächsten Tag wieder ausgehängt. Der Aushang enthält **keine Angaben zu einzelnen Familien**.
* **Info-Dashboard** (Einstellungen → „Info-Dashboard“): dieselben Inhalte wie der Aushang als Webseite, optimiert für einen Bildschirm mit **1920×1080** (alles ohne Scrollen, offene Tätigkeiten blättern automatisch weiter; am Handy normale Seite). Bei jedem Weiterblättern prüft das Dashboard, welche Tätigkeiten noch offen sind: inzwischen übernommene verschwinden sofort, neue erscheinen. Die Inhalte werden **zyklisch aktualisiert, ohne die Seite neu zu laden** (Standard alle 60 Sekunden, (Einstellungen → Info-Dashboard): Kennzahlen, Diagramm und Tätigkeiten werden im laufenden Betrieb ausgetauscht, das Weiterblättern läuft ungestört weiter. Bei Verbindungsproblemen erscheint ein Hinweis mit dem Zeitpunkt des angezeigten Stands, neue Verbindungsversuche folgen nach 5, 10 und dann alle 15 Sekunden. Zugang ohne Anmeldung über einen **geheimen Link** `/anzeige/<code>`, der jederzeit **neu gesetzt** (alter Link sofort ungültig) oder deaktiviert werden kann. Keine Angaben zu einzelnen Familien.
* **Tätigkeiten-Anzeige** (zweiter Link unter Einstellungen → „Info-Dashboard“, `/anzeige/<Code>/taetigkeiten`): für einen weiteren Bildschirm mit **1920×1080** – links (2/3) die offenen Tätigkeiten mit QR-Codes (8 pro Seite, blättert automatisch), rechts (1/3) eine **Diashow** mit Fotos. Die Fotos werden unter Einstellungen → „Fotos für die Diashow“ hochgeladen (mehrere auf einmal, Reihenfolge änderbar); sie werden dabei auf höchstens 1920 px verkleinert, richtig gedreht und **ohne Metadaten** (Aufnahmeort, Kamera, Datum) gespeichert und sind nur über den geheimen Link abrufbar. Aktivieren, Deaktivieren und Neusetzen des Links gelten für beide Anzeigen gemeinsam; das Wechselintervall der Fotos ist einstellbar.
* **Datenauskunft einer Familie** (Familienansicht → „Daten als PDF“): alle zu der Familie gespeicherten Daten – Stammdaten, Gruppen, interne Notiz, Einstellungen, Stand je Kita-Jahr mit Überträgen und Beträgen, sämtliche Stundeneinträge mit Prüfvermerken und das Versandprotokoll. Geeignet für eine Auskunft nach Art. 15 DSGVO. Der persönliche Zugangscode wird aus Sicherheitsgründen nicht abgedruckt; das Erstellen wird protokolliert.

### Übertrag von Mehrstunden und Jahresabschluss

* **Mehrstunden** (geleistet + Übertrag − Jahressoll, nur wenn positiv) werden ins nächste Kita-Jahr übertragen.
* **Rückstände** werden standardmäßig nicht übertragen, sondern über den Betrag abgerechnet. Unter **Kita** lässt sich eine Grenze „Rückstand ins nächste Kita-Jahr übertragen bis (Stunden)“ einstellen (0 = aus). Dann übernimmt der Jahresabschluss den Rückstand bis zu dieser Grenze als **negativen Übertrag**: Er erhöht das Soll im neuen Kita-Jahr und wird im alten Jahr **nicht abgerechnet**; nur der Rest über der Grenze kostet den Betrag pro fehlender Stunde. Der **Betrag** berücksichtigt das schon vorher: Fehlende Stunden bis zur Grenze werden nicht mitgerechnet, weil sie ins nächste Kita-Jahr mitgenommen werden können – überall (Admin, Status-Mail, Ausdruck, Eltern-App, CSV). Ist der negative Übertrag im Folgejahr gebucht (per Jahresabschluss oder von Hand), zählt der gespeicherte Wert – auch wenn die Grenze später geändert wird (bis zum erneuten Jahresabschluss). **Familien, die ausscheiden** (Austrittsdatum vor Beginn des nächsten Kita-Jahres) oder inaktiv sind, bekommen keinen Rückstand übertragen; bei ihnen wird der volle Betrag abgerechnet.
* **Nur per Jahresabschluss:** Überträge entstehen erst, wenn unter **Kita → Kita-Jahre** der **Jahresabschluss** für ein beendetes Kita-Jahr durchgeführt wird. Eine Vorschau zeigt vorher für jede Familie den neuen Übertrag. So können bis dahin noch Stunden korrigiert oder freigegeben werden. Der Abschluss lässt sich nach Korrekturen **erneut durchführen**; die Überträge werden dann neu berechnet. Solange er aussteht, weist die Übersicht darauf hin, und der Übertrag wird nur als „Stand heute“ angezeigt.
* **Gespeichert pro Familie und Kita-Jahr:** Das Ergebnis des Jahresabschlusses bleibt gespeichert und hängt nicht mehr von den einzelnen Einträgen ab.
* **Manuell / aus einem früheren System:** Beim Anlegen einer Familie lässt sich ein Start-Übertrag eintragen. In der Familienansicht unter **Überträge je Kita-Jahr** kann für jedes Jahr ein Übertrag von Hand gesetzt werden (negativ = Rückstand, auch über die Grenze der Kita hinaus; nur für Kita-Jahre, in denen die Familie dabei ist); er hat immer Vorrang, auch bei einem erneuten Jahresabschluss. „↺ entfernen“ verwirft ihn wieder.
* **Anzeige:** Der Übertrag zählt zu den angerechneten Stunden (Stand, Ampel, Betrag) und erscheint in Familienliste, Übersicht, Familienansicht, Eltern-App, Monats-Mail und CSV-Export. Die Diagramme und Kennzahlen der Übersicht, des Info-Dashboards und des PDF-Aushangs zeigen dagegen nur die tatsächlich geleisteten Stunden; das Soll ist dort um die Überträge gekürzt (gleichmäßig über das Jahr verteilt), und die Summe der Überträge steht in Übersicht und Aushang in einer eigenen Kachel.
* **Aufbewahrung der Tätigkeiten:** Die einzelnen Einträge des **aktuellen und des vorherigen Kita-Jahres** bleiben immer erhalten. Ältere, abgeschlossene Jahre lassen sich unter **Kita → Kita-Jahre → bereinigen…** löschen. Dabei bleibt die Jahressumme jeder Familie gespeichert, sodass Stand, Soll, Betrag und Überträge unverändert einsehbar sind.

### CSV-Import von Stunden

Unter **Admin → Stunden → Import** lassen sich viele Stunden auf einmal übernehmen, z. B. nach einem Aktionstag. Aufbau der Datei, eine Zeile pro Eintrag:

```
Familienname;Datum;Stunden;Tätigkeit
Müller;14.09.2026;2,5;Gartenaktion
Schmidt;20.09.2026;1;Kuchen für das Sommerfest
```

* Trennzeichen (Semikolon, Komma, Tabulator) und Kodierung (UTF-8 oder Windows-1252 aus Excel) werden automatisch erkannt, eine Kopfzeile wird übersprungen.
* Stunden als `2,5`, `2.5` oder `1:30`; Datum als `TT.MM.JJJJ`. Der Familienname muss wie in der Familienliste geschrieben sein (Groß-/Kleinschreibung egal).
* Zuerst erscheint eine **Vorschau** mit dem Ergebnis jeder Zeile. Erst nach Bestätigung wird gespeichert.
* Fehlerhafte Zeilen (unbekannte Familie, ungültiges Datum usw.) werden übersprungen und in der Vorschau erklärt.
* Einträge, die es schon gibt (gleiche Familie, gleiches Datum, gleiche Stunden, gleiche Tätigkeit), werden übersprungen. Eine korrigierte Datei kann also einfach erneut importiert werden.
* Importierte Stunden werden direkt freigegeben oder wahlweise als „offen“ unter **Freigaben** zur Prüfung abgelegt.

### Gruppen

Familien lassen sich einer oder mehreren **Gruppen** zuordnen, z. B. „Gartengruppe“, „Vorstand“ oder „Elternbeirat“. Jede Gruppe hat einen Namen, eine Farbe und optional eine Beschreibung.

* **Zuordnen:** im Formular der Familie per Häkchen; neue Gruppen lassen sich dort direkt eintippen (durch Komma getrennt) und bekommen automatisch eine freie Farbe.
* **Verwalten:** unter **Einstellungen → Gruppen** Namen, Farben und Beschreibungen ändern, Gruppen anlegen oder löschen. Beim Löschen einer Gruppe bleiben die Familien erhalten.
* **Anzeige:** Die farbigen Gruppen-Chips erscheinen in allen Listen: Familienliste, Übersicht, Familienansicht, Freigaben, Stundenerfassung und Mail-Protokoll. Die Schriftfarbe (schwarz/weiß) passt sich automatisch an die Hintergrundfarbe an.
* **Filtern:** Familienliste, Übersicht, CSV-Export und QR-Druck lassen sich nach Gruppe filtern. Die Übersicht zeigt zusätzlich eine Auswertung „Nach Gruppe“.

### Logo und Farben
Unter **Admin → Einstellungen**:
* **Logo** (PNG, JPEG, GIF, WebP oder SVG, max. 1 MB). Es wird in der Datenbank gespeichert und ist damit im DB-Backup enthalten. Angezeigt wird es in der Kopfzeile des Admins, in der Eltern-App (auch als App-Symbol), auf den QR-Karten, den Anmelde- und Fehlerseiten und in der Monats-Mail. In der Mail wird es direkt eingebettet (nur PNG, JPEG und GIF, weil viele Mailprogramme SVG und WebP nicht anzeigen).
* **Farben**: Hauptfarbe, Kopfzeile, Hintergrund, Schrift und die vier Statusfarben. Hellere Hintergründe und Hover-Farben werden automatisch abgeleitet. Die Farben gelten auch für die Diagramme und die Monats-Mail.

### Betrag für fehlende Stunden
* Unter **Kita** wird je **Kita-Jahr** ein Betrag pro fehlender Stunde festgelegt. Ist für ein Jahr nichts eingetragen, gilt der Betrag des letzten Vorjahres.
* **Hochrechnung:** Übersicht, Info-Dashboard und Aushang schreiben die kumulierten Ist-Stunden im Diagramm bis zum Ende des Kita-Jahres fort (bisheriges Tempo = Ist ÷ vergangene Tage einschließlich heute). Eine Kachel in Übersicht und Aushang zeigt, wie viel Prozent des Jahressolls (abzgl. Übertrag) damit bis zum Jahresende erreicht würden. Die Hochrechnung erscheint ab dem 14. Tag des Kita-Jahres.
* **Betrag nach bisherigem Stand** = (Soll bis heute − freigegebene Stunden) × Betrag. Er bezieht sich also nur auf die bereits vergangenen Tage des Kita-Jahres. Am Jahresende entspricht er dem endgültig fälligen Betrag. Fehlende Stunden, die als Rückstand ins nächste Kita-Jahr mitgenommen werden können (bis zur Grenze unter **Kita**) bzw. schon übertragen wurden, zählen nicht mit – außer die Familie scheidet zum Ende des Kita-Jahres aus oder ist inaktiv, dann wird der volle Betrag angezeigt (siehe „Übertrag von Mehrstunden und Jahresabschluss“). Ab wann Eltern ihn sehen (Status-Mail, Ausdruck „Stand drucken“, Eltern-App), legt **Einstellungen → Betrag für Eltern** fest: **„nicht anzeigen“** (Beträge ganz ausgeschaltet, auch nach Ende des Kita-Jahres) oder **ab einem Monat** des Kita-Jahres. Standard ist die **Hälfte des Kita-Jahres** (bei Beginn am 1.9. also ab dem 1.3.). Angezeigt wird er nur, wenn die Familie **mehr als 1 Stunde** hinter dem Soll liegt; nach Ende des Kita-Jahres wird der endgültige Betrag immer angezeigt, solange die Anzeige nicht ausgeschaltet ist. Im Admin sind die Beträge immer sichtbar.
* Angezeigt wird der Betrag in der Eltern-App, in der Monats-Mail, in der Familienliste, in der Familienansicht, im Dashboard (Summe) und im CSV-Export. Ist das Kita-Jahr vorbei, heißt er „fälliger Betrag“.
* Sind noch eingereichte Stunden offen, wird zusätzlich der Betrag nach deren Freigabe angezeigt.

### Ampel (Rückstand = Soll bis heute − Ist)
Die Grenzen werden im Admin unter **Einstellungen** festgelegt.

| Farbe | Bedingung (Standard) |
|---|---|
| grün | Rückstand ≤ 2 h (auch alle, die vor dem Soll liegen) |
| grau | über 2 h bis 5 h |
| gelb | > 5 h |
| rot | > 7,5 h |

Der Bereich zwischen der Grenze für grün und der für gelb wird als eigene Stufe „grau / leicht im Rückstand“ angezeigt. Wer das nicht möchte, setzt beide Grenzen auf denselben Wert.

### Passkeys für die Admin-Anmeldung

* Unter **Mein Konto** (für Administratoren auch über **Benutzer → Eigene Passkeys verwalten**) richtet jeder Benutzer
  beliebig viele Passkeys ein – z.B. Handy, Laptop, Sicherheitsschlüssel oder Passwortmanager. Zur Bestätigung ist das
  eigene Passwort nötig.
* Auf der Anmeldeseite meldet **„Mit Passkey anmelden“** ohne Benutzernamen und Passwort an. Rolle und Rechte bleiben
  dieselben wie beim Passwort-Login; das Passwort bleibt zusätzlich gültig.
* Passkeys gelten nur für die Adresse aus `DOMAIN`. Ändert sich die Domain, müssen sie neu eingerichtet werden.
* Geht ein Gerät verloren: den Passkey unter Mein Konto entfernen, oder als Administrator unter **Benutzer →
  Passkeys entfernen** alle Passkeys eines Benutzers löschen.

## Eine Kita pro Installation

Jede Installation verwaltet **genau eine Kita**. Sie wird beim ersten Start automatisch angelegt (Name später unter **Admin → Kita** änderbar). Für mehrere Kitas wird jeweils eine eigene Installation aufgesetzt – mit eigener Domain, eigener Datenbank und eigenen Zugängen. Die Daten der Kitas sind damit vollständig getrennt.

Mehrere Installationen auf **einem** Server: jede in einem eigenen Verzeichnis (der Verzeichnisname trennt die Docker-Volumes). Da nur ein Programm die Ports 80/443 belegen kann, läuft dann ein gemeinsamer Caddy, und jede Installation nutzt die Vorlage `docker-compose.override.yml.example` („Bereits vorhandener Reverse-Proxy“) mit einem eigenen Alias:

```
/srv/kita-sonnenschein   DOMAIN=sonnenschein.example.de   Alias: sonnenschein
/srv/kita-regenbogen     DOMAIN=regenbogen.example.de     Alias: regenbogen
```

## Installation

**Voraussetzungen:** ein Server mit Docker (Compose ≥ 2.24), ein DNS-Eintrag (A/AAAA) der gewünschten Domain auf diesen Server und freie Ports 80 und 443.

```bash
git clone https://github.com/sneu14/elternstunden.git
cd elternstunden
echo "DOMAIN=stunden.meine-kita.de" > .env
docker compose pull               # fertiges Image von ghcr.io/sneu14/elternstunden laden
docker compose up -d
docker compose logs init          # zeigt Benutzername und Passwort des ersten Admins
```

Das Repository liefert nur die Compose-Dateien und das Caddyfile; die Anwendung selbst kommt als fertiges
**Docker-Image** aus der GitHub Container Registry. Wer lieber selbst baut: `docker compose up -d --build`.

Danach ist die App unter `https://stunden.meine-kita.de/admin` erreichbar. Mehr ist nicht nötig:

* **Caddy** holt und erneuert das HTTPS-Zertifikat automatisch (Konfiguration in `Caddyfile`).
* **Geheimnisse** (`SECRET_KEY`, Datenbank-Passwort, erstes Admin-Passwort) erzeugt der Container `init` beim ersten Start und legt sie im Volume `secrets` ab. Sie bleiben bei Updates erhalten.
* Die Links in QR-Codes und Mails werden aus `DOMAIN` gebildet.
* Für die monatlichen **Status-Mails** im Admin unter **Einstellungen → E-Mail → Versand (SMTP)** die Zugangsdaten des Postfachs eintragen und mit einer Testmail prüfen.

Admin-Passwort später erneut anzeigen (solange es nicht geändert wurde):

```bash
docker compose run --rm init cat /secrets/admin_password
```

**Update:**

```bash
git pull                          # nur nötig, wenn sich Compose-Datei oder Caddyfile geändert haben
docker compose pull
docker compose up -d
```

Selbst gebaut statt heruntergeladen: `git pull && docker compose up -d --build`.

### Automatisch gebautes Docker-Image

Bei jedem Push auf `main` baut GitHub Actions (`.github/workflows/docker.yml`) das Image und lädt es nach
`ghcr.io/sneu14/elternstunden` hoch – aber nur, wenn vorher alle Tests bestanden sind. Tags:

* `latest` – Stand von `main`
* `sha-<commit>` – jeder einzelne Stand von `main` (z.B. zum Zurückgehen auf eine frühere Version)
* `1.2.0` und `1.2` – bei einem Versions-Tag wie `v1.2.0` (`git tag v1.2.0 && git push origin v1.2.0`)

Eine bestimmte Version verwenden: in der `.env` z.B. `ELTERNSTUNDEN_IMAGE=ghcr.io/sneu14/elternstunden:1.2.0`.

Das Paket ist nach dem ersten Bau zunächst **privat**. Entweder auf GitHub unter *Packages → elternstunden → Package
settings → Change visibility* auf **Public** stellen, oder auf dem Server einmalig anmelden:
`docker login ghcr.io -u <github-name>` mit einem Personal Access Token, das `read:packages` darf.

### Bereits vorhandener Reverse-Proxy

Läuft auf dem Server schon ein Caddy oder ein anderer Proxy auf den Ports 80/443, wird der mitgelieferte Caddy abgeschaltet. Das geschieht in einer lokalen Datei, die nicht eingecheckt ist und bei `git pull` erhalten bleibt:

```bash
cp docker-compose.override.yml.example docker-compose.override.yml
echo "CADDY_NETWORK=caddy_net" >> .env        # Name des Docker-Netzes des vorhandenen Caddy
docker compose up -d --build
```

Im Caddyfile des vorhandenen Caddy (siehe auch `Caddyfile.example`):

```
stunden.meine-kita.de {
	encode gzip zstd
	reverse_proxy elternstunden:8000
}
```

Läuft der vorhandene Caddy direkt auf dem Host statt in einem Container, steht die Alternative (Port `127.0.0.1:8000`) als „Variante B“ in der Override-Vorlage. `db` und `scheduler` hängen absichtlich nie im Proxy-Netz.

### Umstieg einer bestehenden Installation

Stehen `SECRET_KEY`, `POSTGRES_PASSWORD` und `ADMIN_PASSWORD` bereits in `.env`, übernimmt der `init`-Container diese Werte. Die vorhandene Datenbank läuft unverändert weiter. Zusätzlich `DOMAIN` in `.env` eintragen; `PUBLIC_BASE_URL` wird dann nicht mehr benötigt.

### Erste Schritte
1. Unter `https://…/admin` mit den Zugangsdaten aus `docker compose logs init` anmelden und unter **Admins** ein eigenes Passwort setzen.
2. Unter **Kita** das Kontingent, den Start des Kita-Jahres und den Betrag pro fehlender Stunde einstellen. Unter **Einstellungen** bei Bedarf die Farbgrenzen anpassen.
3. Familien anlegen, danach **Familien → QR-Codes drucken**.
   Für die Eltern gibt es eine bebilderte [Anleitung](docs/eltern/anleitung.md) – auch als [PDF zum Ausdrucken oder Verschicken](docs/eltern/anleitung-eltern.pdf). Sie erklärt Anmeldung per QR-Code, App-Symbol auf dem Handy (iPhone/Android), Stunden eintragen und Tätigkeiten.
4. Unter **Einstellungen → E-Mail** eine Testmail senden, um die SMTP-Einstellungen zu prüfen.

### Beispieldaten zum Ausprobieren

Für eine Test- oder Vorführ-Installation lassen sich Beispieldaten laden – **nur in eine Datenbank ohne Familien**,
damit echte Daten nie mit Beispielen vermischt werden:

* `DEMO_DATA=1` in der `.env` setzen (wird beim Start geladen, solange keine Familien vorhanden sind), oder
* `docker compose exec web flask --app wsgi demo-data` (lokal: `flask --app wsgi init-db --demo`).

Enthalten sind:
* **16 Familien** in 5 Gruppen (Igel, Bären, Füchse, Gartengruppe, Vorstand; manche in mehreren, manche in keiner),
  darunter Ein- und Austritte im Laufe des Jahres, eine inaktive Familie, ein halbes Kontingent und Familien ohne E-Mail.
* **Stunden über drei Kita-Jahre** (vorletztes, letztes und aktuelles) in allen Varianten: von gar nichts geleistet
  und deutlich im Rückstand über „im Plan“ bis weit über dem Soll; Einträge aus der Eltern-App, von der Kita und
  aus dem Import, offene, freigegebene und abgelehnte.
* Die beiden vergangenen Jahre sind **abgeschlossen**, mit einer Grenze von 5 h für Rückstände. Dadurch gibt es
  **positive und negative Überträge** sowie einen manuell eingetragenen Übertrag. Beträge: 15 € bzw. 18 € pro Stunde.
* **Tätigkeiten:** offene (auch nur für bestimmte Gruppen, mit Fälligkeit), eine erst später sichtbare, eine
  übernommene und eine erledigte; dazu **drei feste Tätigkeiten** mit automatisch gebuchten Monatsstunden.

Die Daten sind bei jedem Laden gleich und richten sich nach dem heutigen Datum. Für den Echtbetrieb mit einer neuen, leeren Datenbank
starten (Gruppen, Tätigkeiten und Kita-Jahre der Beispiele blieben sonst erhalten) und `DEMO_DATA` wieder entfernen.

## Tests

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
pytest tests
```

Die Tests laufen mit SQLite im Speicher und fangen den Mailversand ab; Docker oder PostgreSQL sind dafür nicht nötig.

## Nützliche Befehle

```bash
docker compose exec web flask --app wsgi create-admin NAME        # Admin anlegen / Passwort zurücksetzen
docker compose exec web flask --app wsgi send-monthly [--force]    # Monatsmail manuell auslösen
docker compose exec web flask --app wsgi demo-data                 # Beispieldaten laden (nur ohne Familien)
docker compose logs -f scheduler

# Backup / Restore
docker compose exec -T db pg_dump -U kita kita | gzip > backup_$(date +%F).sql.gz
gunzip -c backup.sql.gz | docker compose exec -T db psql -U kita kita
```

## Datenschutz

Die öffentliche Seite **`/datenschutz`** ist in der Eltern-App, auf der Anmeldeseite, im Admin, auf den QR-Karten und in jeder Monats-Mail verlinkt. Sie erklärt:
* dass die Daten **ausschließlich zur Verwaltung der Elternarbeitsstunden** verwendet und **nie an Dritte weitergegeben** werden,
* **welche Daten zu welchem Zweck** gespeichert werden und wie lange (Tabelle),
* Rechtsgrundlage, Cookies, Rechte der Betroffenen.

Unter **Admin → Einstellungen → Datenschutzhinweise** werden die eigenen Angaben ergänzt: verantwortliche Stelle (Pflichtangabe), Kontakt, ggf. Datenschutzbeauftragte/r, Speicherdauer, Aufsichtsbehörde und zusätzliche Hinweise. Die Vorlage ersetzt keine Rechtsberatung.

Passend dazu:
* Beim Löschen einer Familie wird auch deren Versandprotokoll (E-Mail-Adressen) gelöscht.
* Gespeicherte IP-Adressen für Rate-Limits werden nach 24 Stunden automatisch gelöscht.
* Die Container-Logs sind auf 3 × 10 MB begrenzt und werden fortlaufend überschrieben.
* Es werden keine externen Dienste eingebunden (kein CDN, keine externen Schriften, kein Tracking).

## Konfiguration: .env und Adminoberfläche

In der `.env` stehen nur noch Dinge, die vor dem Start feststehen müssen:

| Eintrag | Zweck |
|---|---|
| `DOMAIN` | Hostname der App (Pflicht) |
| `SECRET_KEY`, `POSTGRES_PASSWORD`, `ADMIN_PASSWORD`, `ADMIN_USERNAME` | Geheimnisse bzw. erstes Admin-Konto – werden sonst automatisch erzeugt |
| `TZ`, `WEB_WORKERS`, `WEB_THREADS`, `CADDY_NETWORK` | Zeitzone des Containers, Prozesse, Docker-Netz eines vorhandenen Reverse-Proxys |

Alles andere wird im Admin eingestellt: **Einstellungen → E-Mail → Versand (SMTP)**, **Einstellungen → Sicherheit & Limits**, **Zeitplan**, **Info-Dashboard**, **Ampel**, **Kita**. Ältere Installationen: Stehen solche Werte noch in der `.env`, gelten sie weiter, bis sie in der Oberfläche gespeichert werden (das Feld ist dort mit „aus .env“ markiert); danach können sie aus der `.env` entfernt werden.

## Sicherheit

| Bereich | Schutz |
|---|---|
| Admin-Login | Sperre nach 10 Fehlversuchen pro IP (15 min) und 20 pro Benutzername (1 h), zählt über alle Worker hinweg (PostgreSQL). Gleiche Laufzeit bei unbekanntem Benutzer (keine Ermittlung von Benutzernamen). |
| Passkeys | Anmeldung ohne Passwort per WebAuthn (Fingerabdruck, Gesicht, Geräte-PIN, Sicherheitsschlüssel). Gebunden an die Domain aus `DOMAIN` (schützt vor Phishing), Benutzerverifikation Pflicht, gespeichert wird nur der öffentliche Schlüssel. Einrichten nur mit dem eigenen Passwort; fehlgeschlagene Passkey-Anmeldungen zählen zur Sperre pro IP. |
| Admin-Session | `__Host-`-Cookie (Secure, HttpOnly, SameSite=Lax), 12 h gültig. An das Passwort gebunden: Nach Passwortänderung oder Löschen eines Admins sind alle anderen Sessions ungültig. |
| QR-Login | 256-Bit-Token. Nach 20 ungültigen Tokens pro IP und Stunde wird gesperrt. Ungültige Cookies (z. B. nach „QR-Code neu setzen“) werden gelöscht und als Fehlversuch gezählt. Tokens werden im Zugriffslog geschwärzt. |
| Eltern-App | max. 20 Einreichungen pro Stunde, max. 50 offene Einträge, max. 24 h pro Tag, max. 12 h pro Eintrag |
| Allgemein | 240 Anfragen pro Minute und IP (pro Worker), Uploads max. 2 MB, CSRF-Schutz für alle Formulare, CSP, HSTS, `no-store` für persönliche Seiten, Schutz vor Open Redirects |
| Mail | max. 10 manuelle Mail-Aktionen pro Admin in 10 Minuten, pro Monat nur ein automatischer Versand je Familie |
| Start | Geheimnisse werden automatisch zufällig erzeugt. Der Start wird verweigert, wenn ein eigener `SECRET_KEY` kürzer als 32 Zeichen ist, die öffentliche URL nicht HTTPS verwendet oder ein eigenes Admin-Passwort unsicher ist |
| Container | schreibgeschütztes Dateisystem, `no-new-privileges`, keine Capabilities, Speicher- und Prozesslimits, Datenbank nur intern erreichbar |

Alle Limits sind im Admin unter **Einstellungen → Sicherheit & Limits** anpassbar. Nutzen viele Familien dasselbe Netz, etwa das WLAN der Kita, teilen sie sich eine IP. Dann bei Bedarf die Werte pro IP-Adresse erhöhen.

**Wichtig:** Der Web-Container darf nur über Caddy erreichbar sein (Standard: keine Port-Freigabe, nur das interne Docker-Netz), da die App der Client-IP aus `X-Forwarded-For` vertraut.

## Hinweise
* Die Datenbank wird beim Start automatisch aktualisiert: neue Tabellen legt `db.create_all()` an, neue Spalten in bestehenden Tabellen ergänzt `migrate_columns()` (Liste `COLUMN_MIGRATIONS` in `app/cli.py`). Umbenennen oder Löschen von Spalten wird nicht automatisch migriert – dafür wäre Alembic/Flask-Migrate nötig.
* Chart.js wird beim Image-Build heruntergeladen und lokal ausgeliefert, damit kein externes CDN nötig ist (Datenschutz). Der Build prüft die SHA-256-Prüfsumme der Datei und bricht bei Abweichung ab. Für ein Update `CHARTJS_VERSION` und `CHARTJS_SHA256` im `Dockerfile` anpassen (Prüfsumme der Datei `dist/chart.umd.js` aus dem npm-Paket).
* Der QR-Token ist ein Zugangsschlüssel. Geht ein Code verloren, wird er im Admin unter „QR-Code neu setzen“ ersetzt.
* Die Stunden aus Vorjahren sind in der Familienansicht über die Jahresauswahl einsehbar (ab dem ersten Kita-Jahr der Anwendung). Mehrstunden gehen erst mit dem **Jahresabschluss** als Übertrag ins neue Kita-Jahr über (siehe „Übertrag von Mehrstunden und Jahresabschluss“); Rückstände werden nicht übertragen, sondern über den Betrag abgerechnet.

## Lizenz

Copyright (C) 2026 Sebastian Neu

Dieses Programm ist freie Software. Sie können es unter den Bedingungen der **GNU General Public License**, wie von der Free Software Foundation veröffentlicht, weitergeben und/oder modifizieren, entweder gemäß **Version 2** der Lizenz oder (nach Ihrer Wahl) **jeder späteren Version** (`SPDX-License-Identifier: GPL-2.0-or-later`).

Die Veröffentlichung dieses Programms erfolgt in der Hoffnung, dass es Ihnen von Nutzen sein wird, aber **ohne irgendeine Garantie**, sogar ohne die implizite Garantie der Marktreife oder der Verwendbarkeit für einen bestimmten Zweck. Details finden Sie in der GNU General Public License.

Den vollständigen Text der GPL Version 2 enthält die Datei [`LICENSE`](LICENSE); spätere Versionen: <https://www.gnu.org/licenses/>.

Verwendete Komponenten und ihre Lizenzen:

* **Permissiv (MIT, BSD, PSF):** Flask, Werkzeug, Jinja2, MarkupSafe, click, itsdangerous, blinker (BSD-3-Clause/MIT), Flask-WTF, WTForms (BSD-3-Clause), Flask-SQLAlchemy (BSD-3-Clause), SQLAlchemy (MIT), qrcode (BSD), Pillow (MIT-CMU), reportlab (BSD), charset-normalizer (MIT), APScheduler, tzlocal, gunicorn (MIT), typing_extensions (PSF-2.0), packaging (BSD-2-Clause oder Apache-2.0), Chart.js (MIT, wird beim Build heruntergeladen und lokal ausgeliefert), webauthn (BSD-3-Clause), cbor2 (MIT), cryptography (Apache-2.0 oder BSD-3-Clause), pyasn1, pyasn1-modules (BSD), cffi (MIT-0), pycparser (BSD-3-Clause).
* **psycopg2-binary** (LGPL-3.0-or-later mit Ausnahmen; das Wheel enthält u. a. OpenSSL 3 unter Apache-2.0) , **tzdata** und **pyOpenSSL** (Apache-2.0): mit der GPL Version 3 vereinbar – deshalb steht das Projekt unter „GPLv2 oder später“.
* **PostgreSQL** (PostgreSQL License) und **Caddy** (Apache-2.0) laufen als eigene Programme in eigenen Containern und sind nicht Teil des Programms.
