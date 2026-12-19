#!/usr/bin/env python3
"""Vogelkarten prüfen und als doppelseitiges PDF erstellen."""

import argparse
import os
import re
import sys
import tempfile
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit


DEFAULT_BASE_URL = "https://joa119.github.io/birdy/html/"

# Gestaltung der PDF-Seiten
FRAME_FILENAME = "qr-rahmen.png"
PAGE_LONG_SIDE_MM = 100
PAGE_MARGIN_MM = 4
PAGE_MARGIN_MAX_FRACTION = 0.1
QR_SIZE_MM = 60
QR_COLORS = ("#304238", "#394a3b", "#494638")
QR_POSITION_X = 0.5
QR_POSITION_Y = 0.5
IMAGE_ANCHOR = "c"

MARKDOWN_ROW = re.compile(r"^\|\s*`([a-z0-9]+)`\s*\|\s*([^|]+?)\s*\|$")


@dataclass(frozen=True)
class Bird:
    code: str
    name: str
    image: Path


def normalize_name(name: str) -> str:
    name = name.casefold()
    for original, replacement in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        name = name.replace(original, replacement)
    return "".join(char for char in unicodedata.normalize("NFKD", name) if char.isalnum())


class IndexParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[tuple[list[str], list[str]]] = []
        self.cells: list[str] | None = None
        self.cell: list[str] | None = None
        self.links: list[str] = []
        self.outside_links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "tr":
            self.cells = []
            self.links = []
        elif tag == "td" and self.cells is not None:
            self.cell = []
        elif tag == "a":
            href = attributes.get("href") or ""
            if self.cells is None:
                self.outside_links.append(href)
            else:
                self.links.append(href)

    def handle_data(self, data: str) -> None:
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "td" and self.cell is not None and self.cells is not None:
            self.cells.append("".join(self.cell).strip())
            self.cell = None
        elif tag == "tr" and self.cells is not None:
            if self.cells:
                self.rows.append((self.cells, self.links))
            self.cells = None
            self.cell = None


class BirdPageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.comments: list[str] = []
        self.audio_sources: list[str] = []

    def handle_comment(self, data: str) -> None:
        if data.strip():
            self.comments.append(data.strip())

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("audio", "source"):
            source = dict(attrs).get("src")
            if source:
                self.audio_sources.append(source)


def files_in(directory: Path, extension: str, errors: list[str]) -> dict[str, Path]:
    if not directory.is_dir():
        errors.append(f"Ordner fehlt: {directory}")
        return {}
    files = {}
    for path in directory.iterdir():
        if not path.is_file() or path.suffix != extension:
            errors.append(f"Unerwarteter Eintrag in {directory.name}: {path.name}")
        else:
            files[path.name] = path
    return files


def read_markdown(root: Path, errors: list[str]) -> list[tuple[str, str]]:
    path = root / "QR-Codes_Klarnamen.md"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as exc:
        errors.append(f"Markdown-Datei kann nicht gelesen werden: {path}: {exc}")
        return []

    rows = []
    for number, line in enumerate(lines, 1):
        if not line.startswith("|") or re.match(r"^\|\s*(Code|[-:]+)\s*\|", line):
            continue
        match = MARKDOWN_ROW.fullmatch(line)
        if not match:
            errors.append(f"Ungültige Tabellenzeile in {path.name}:{number}: {line}")
        else:
            rows.append((match.group(1), match.group(2).strip()))
    if not rows:
        errors.append(f"Keine Vogelzuordnungen in {path.name} gefunden")
    for label, values in (
        ("Code", [code for code, _ in rows]),
        ("Vogelname", [normalize_name(name) for _, name in rows]),
    ):
        for value, count in Counter(values).items():
            if count > 1:
                errors.append(f"{label} kommt im Markdown {count}-mal vor: {value}")
    return rows


def read_index(root: Path, errors: list[str]) -> list[tuple[str, str, str]]:
    path = root / "index.html"
    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        errors.append(f"Index kann nicht gelesen werden: {path}: {exc}")
        return []
    parser = IndexParser()
    parser.feed(content)
    rows = []
    if parser.outside_links:
        errors.append(f"Links außerhalb der Indextabelle: {parser.outside_links}")
    for cells, links in parser.rows:
        if len(cells) != 2 or len(links) != 1:
            errors.append(f"Ungültige Indexzeile: Zellen={cells}, Links={links}")
            continue
        rows.append((cells[1], cells[0], links[0]))
    if not rows:
        errors.append("Keine Vogelzuordnungen in index.html gefunden")
    return rows


def validate(root: Path) -> tuple[list[Bird], list[str]]:
    errors: list[str] = []
    if not (root / FRAME_FILENAME).is_file():
        errors.append(f"QR-Rahmenbild fehlt: {root / FRAME_FILENAME}")
    rows = read_markdown(root, errors)
    index = read_index(root, errors)
    html_files = files_in(root / "html", ".html", errors)
    audio_files = files_in(root / "audio", ".mp3", errors)
    image_files = files_in(root / "images", ".png", errors)
    print(
        f"Konsistenzprüfung: {len(rows)} Zuordnungen, {len(html_files)} HTML-Seiten, "
        f"{len(audio_files)} Audiodateien, {len(image_files)} Bilder.",
        flush=True,
    )
    index_by_code: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for code, name, href in index:
        index_by_code[code].append((name, href))

    expected_codes = {code for code, _ in rows}
    for code in sorted(set(index_by_code) - expected_codes):
        errors.append(f"Code im Index fehlt im Markdown: {code}")
    expected_html = {f"{code}.html" for code in expected_codes}
    for filename in sorted(set(html_files) - expected_html):
        errors.append(f"HTML-Datei ohne Markdown-Zuordnung: {filename}")

    audio_by_name: dict[str, list[Path]] = defaultdict(list)
    image_by_name: dict[str, list[Path]] = defaultdict(list)
    for filename, path in audio_files.items():
        audio_by_name[normalize_name(path.stem)].append(path)
        if filename != filename.lower():
            errors.append(f"MP3-Dateiname ist nicht kleingeschrieben: {filename}")
    for path in image_files.values():
        image_by_name[normalize_name(path.stem)].append(path)

    expected_names = {normalize_name(name) for _, name in rows}
    for label, mapping in (("Audio", audio_by_name), ("Bild", image_by_name)):
        for key in sorted(set(mapping) - expected_names):
            errors.append(f"{label} ohne Markdown-Zuordnung: {', '.join(path.name for path in mapping[key])}")

    birds = []
    for number, (code, name) in enumerate(rows, 1):
        print(f"Prüfe [{number}/{len(rows)}]: {name} ({code})", flush=True)
        key = normalize_name(name)
        index_rows = index_by_code.get(code, [])
        if len(index_rows) != 1:
            errors.append(f"{code}: Im Index {len(index_rows)}-mal statt einmal vorhanden")
        else:
            index_name, href = index_rows[0]
            if normalize_name(index_name) != key:
                errors.append(f"{code}: Indexname {index_name!r} passt nicht zu {name!r}")
            if href != f"html/{code}.html":
                errors.append(f"{code}: Indexlink {href!r}, erwartet 'html/{code}.html'")

        images = image_by_name.get(key, [])
        audios = audio_by_name.get(key, [])
        if len(images) != 1:
            errors.append(f"{code} ({name}): {len(images)} Bilder statt genau einem")
        if len(audios) != 1:
            errors.append(f"{code} ({name}): {len(audios)} Audiodateien statt genau einer")

        html_path = html_files.get(f"{code}.html")
        if html_path is None:
            errors.append(f"{code}: HTML-Datei fehlt oder hat falsche Groß-/Kleinschreibung")
            continue
        try:
            page = BirdPageParser()
            page.feed(html_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError) as exc:
            errors.append(f"{code}: HTML-Datei kann nicht gelesen werden: {exc}")
            continue
        if not page.comments or normalize_name(page.comments[0]) != key:
            errors.append(f"{code}: Vogelname im HTML-Kommentar passt nicht zu {name!r}")
        if len(page.audio_sources) != 1:
            errors.append(f"{code}: {len(page.audio_sources)} Audioquellen statt genau einer")
        else:
            source = page.audio_sources[0]
            url = urlsplit(source)
            resolved = unquote(url.path)
            expected_source = f"../audio/{audios[0].name}" if len(audios) == 1 else None
            if url.scheme or url.netloc or url.query or url.fragment or resolved != expected_source:
                errors.append(f"{code}: Audioverweis {source!r}, erwartet {expected_source!r}")
        if len(images) == 1:
            birds.append(Bird(code, name, images[0]))
    return birds, errors


def validate_base_url(base_url: str) -> str:
    parsed = urlsplit(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.query or parsed.fragment:
        raise ValueError("Die Basisadresse muss eine HTTP(S)-URL ohne Query oder Fragment sein.")
    return base_url if base_url.endswith("/") else base_url + "/"


def create_pdf(birds: list[Bird], base_url: str, output: Path, frame: Path) -> None:
    from PIL import Image
    from reportlab.graphics import renderPDF
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing
    from reportlab.lib.colors import HexColor
    from reportlab.lib.units import mm
    from reportlab.pdfgen.canvas import Canvas

    qr_colors = tuple(HexColor(value) for value in QR_COLORS)
    output = output.resolve()
    with tempfile.NamedTemporaryFile(prefix=".vogelkarten-", suffix=".pdf", dir=output.parent, delete=False) as temp:
        temporary = Path(temp.name)
    try:
        pdf = Canvas(str(temporary))
        for number, bird in enumerate(birds, 1):
            with Image.open(bird.image) as image:
                image_width, image_height = image.size
            scale = PAGE_LONG_SIDE_MM * mm / max(image_width, image_height)
            width, height = image_width * scale, image_height * scale
            margin = min(PAGE_MARGIN_MM * mm, width * PAGE_MARGIN_MAX_FRACTION, height * PAGE_MARGIN_MAX_FRACTION)
            pdf.setPageSize((width, height))
            pdf.drawImage(str(frame), 0, 0, width=width, height=height)
            qr = QrCodeWidget(urljoin(base_url, f"{bird.code}.html"))
            x1, y1, x2, y2 = qr.getBounds()
            size = min(QR_SIZE_MM * mm, width - 2 * margin, height - 2 * margin)
            modules = qr.draw()
            for shape in modules.contents:
                if shape.fillColor is not None:
                    shape.fillColor = qr_colors[(int(shape.x) + int(shape.y)) % len(qr_colors)]
            drawing = Drawing(size, size, transform=[size / (x2 - x1), 0, 0, size / (y2 - y1), 0, 0])
            drawing.add(modules)
            renderPDF.draw(drawing, pdf, (width - size) * QR_POSITION_X, (height - size) * QR_POSITION_Y)
            pdf.showPage()

            pdf.drawImage(
                str(bird.image), margin, margin,
                width=width - 2 * margin, height=height - 2 * margin,
                preserveAspectRatio=True, anchor=IMAGE_ANCHOR,
            )
            pdf.showPage()
            print(
                f"PDF [{number}/{len(birds)}]: {bird.name} ({bird.code}), "
                f"Seiten {2 * number - 1}–{2 * number} erstellt.",
                flush=True,
            )
        print("PDF wird gespeichert ...", flush=True)
        pdf.save()
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)


def main(argv: list[str] | None = None, root: Path | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="Basisadresse des veröffentlichten HTML-Ordners")
    parser.add_argument("--output", type=Path, default=Path("Vogelkarten.pdf"), help="Ausgabedatei")
    args = parser.parse_args(argv)
    try:
        base_url = validate_base_url(args.base_url)
    except ValueError as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return 1
    root = root if root is not None else Path(__file__).resolve().parent
    birds, errors = validate(root)
    if errors:
        print("Konsistenzprüfung fehlgeschlagen:", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    print(f"Konsistenzprüfung erfolgreich: {len(birds)} Vögel.", flush=True)
    print(f"PDF-Erstellung startet: {args.output.resolve()}", flush=True)
    try:
        create_pdf(birds, base_url, args.output, root / FRAME_FILENAME)
    except (OSError, ValueError, ImportError) as exc:
        print(f"PDF-Erstellung fehlgeschlagen: {exc}", file=sys.stderr)
        return 1
    print(f"PDF erstellt: {args.output.resolve()} ({len(birds) * 2} Seiten)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
