# Vogelkarten als PDF

Abhängigkeiten installieren:

```shell
conda create -n birdy python=3.11 pip
conda run -n birdy python -m pip install -r requirements.txt
```

PDF erstellen:

```shell
conda run -n birdy python vogelkarten.py
```

Das Skript prüft zuerst die Zuordnungen in `QR-Codes_Klarnamen.md`, `index.html` sowie den Ordnern `html`, `audio` und `images`. Bei Fehlern gibt es diese aus und erstellt kein PDF. Bei Erfolg schreibt es `Vogelkarten.pdf`: pro Vogel zuerst eine unbeschriftete QR-Code-Seite mit dem Motiv `qr-rahmen.png`, danach die zugehörige Bildseite. Beide Seiten übernehmen das Seitenverhältnis des Bildes; ihre längere Seite misst 10 cm.
Die QR-Codes sind 6 cm breit, dunkel-naturfarben und transparent über dem Rahmen; bei schmaleren Seiten werden sie entsprechend verkleinert.
Während der Prüfung und PDF-Erstellung zeigt es den Fortschritt je Vogel an.

Die Gestaltung lässt sich über die Konstanten am Anfang von `vogelkarten.py` ändern: Rahmenbild, Länge der längeren Seite, Seitenrand und dessen maximaler Anteil an der jeweiligen Seitenlänge, QR-Größe, QR-Farben und QR-Position sowie die Ausrichtung des Vogelbilds. Größen sind in Millimetern angegeben; die QR-Positionen `0`, `0.5` und `1` stehen jeweils für Anfang, Mitte und Ende des verfügbaren Platzes.

Die Basisadresse und die Ausgabedatei lassen sich ändern:

```shell
conda run -n birdy python vogelkarten.py --base-url https://example.com/html/ --output karten.pdf
```

Die Basisadresse muss auf den veröffentlichten HTML-Ordner zeigen. Das Skript überprüft die lokalen Dateien, nicht die Erreichbarkeit der veröffentlichten Website.
