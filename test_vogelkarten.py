import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from reportlab.graphics import renderPDF
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas

import vogelkarten


class VogelkartenTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        for directory in ("html", "audio", "images"):
            (self.root / directory).mkdir()
        Image.new("RGB", (10, 10), "white").save(self.root / "qr-rahmen.png")
        (self.root / "QR-Codes_Klarnamen.md").write_text(
            "| Code | Klarname |\n|---|---|\n| `abc` | Amsel |\n| `xyz` | Kuckuck |\n",
            encoding="utf-8",
        )
        (self.root / "index.html").write_text(
            '<table><tr><td><a href="html/abc.html">Amsel</a></td><td>abc</td></tr>'
            '<tr><td><a href="html/xyz.html">Kuckuck</a></td><td>xyz</td></tr></table>',
            encoding="utf-8",
        )
        for code, name in (("abc", "Amsel"), ("xyz", "Kuckuck")):
            (self.root / "html" / f"{code}.html").write_text(
                f'<!-- {name} --><audio src="../audio/{name.lower()}.mp3"></audio>',
                encoding="utf-8",
            )
            (self.root / "audio" / f"{name.lower()}.mp3").write_bytes(b"audio")
            Image.new("RGB", (10, 10), "white").save(self.root / "images" / f"{name}.png")

    def test_valid_data_and_pdf_creation(self) -> None:
        birds, errors = vogelkarten.validate(self.root)
        self.assertEqual(errors, [])
        self.assertEqual([(bird.code, bird.name) for bird in birds], [("abc", "Amsel"), ("xyz", "Kuckuck")])
        output = self.root / "cards.pdf"
        vogelkarten.create_pdf(birds, vogelkarten.DEFAULT_BASE_URL, output, self.root / "qr-rahmen.png")
        self.assertTrue(output.read_bytes().startswith(b"%PDF-"))

    def test_qr_pages_precede_images_and_have_no_text(self) -> None:
        pages = []
        images = []

        class RecordingCanvas(Canvas):
            def drawImage(self, image, *args, **kwargs):
                images.append(Path(image).name)
                return super().drawImage(image, *args, **kwargs)

            def showPage(self) -> None:
                pages.append(self.getCurrentPageContent())
                super().showPage()

        birds, errors = vogelkarten.validate(self.root)
        self.assertEqual(errors, [])
        with patch("reportlab.pdfgen.canvas.Canvas", RecordingCanvas):
            vogelkarten.create_pdf(
                birds, vogelkarten.DEFAULT_BASE_URL, self.root / "cards.pdf", self.root / "qr-rahmen.png"
            )
        self.assertEqual(len(pages), 4)
        self.assertEqual(images, ["qr-rahmen.png", "Amsel.png", "qr-rahmen.png", "Kuckuck.png"])
        for qr_page, image_page in zip(pages[0::2], pages[1::2]):
            self.assertNotRegex(qr_page, r"(?m)(?:^|\s)Tj(?:\s|$)|(?:^|\s)TJ(?:\s|$)")
            self.assertIn(" Do", qr_page)
            self.assertIn(" Do", image_page)

    def test_page_sizes_match_each_image_and_its_qr_page(self) -> None:
        Image.new("RGB", (200, 100)).save(self.root / "images" / "Amsel.png")
        Image.new("RGB", (100, 200)).save(self.root / "images" / "Kuckuck.png")
        page_sizes = []

        class RecordingCanvas(Canvas):
            def showPage(self) -> None:
                page_sizes.append(self._pagesize)
                super().showPage()

        birds, errors = vogelkarten.validate(self.root)
        self.assertEqual(errors, [])
        with patch("reportlab.pdfgen.canvas.Canvas", RecordingCanvas):
            vogelkarten.create_pdf(
                birds, vogelkarten.DEFAULT_BASE_URL, self.root / "cards.pdf", self.root / "qr-rahmen.png"
            )
        self.assertEqual(len(page_sizes), 4)
        self.assertEqual(page_sizes[0], page_sizes[1])
        self.assertEqual(page_sizes[2], page_sizes[3])
        self.assertAlmostEqual(page_sizes[0][0], 100 * 72 / 25.4)
        self.assertAlmostEqual(page_sizes[0][1], 50 * 72 / 25.4)
        self.assertAlmostEqual(page_sizes[2][0], 50 * 72 / 25.4)
        self.assertAlmostEqual(page_sizes[2][1], 100 * 72 / 25.4)

    def test_qr_is_enlarged_colored_and_transparent(self) -> None:
        pages = []

        class RecordingCanvas(Canvas):
            def showPage(self) -> None:
                pages.append(self.getCurrentPageContent())
                super().showPage()

        birds, errors = vogelkarten.validate(self.root)
        self.assertEqual(errors, [])
        with (
            patch("reportlab.pdfgen.canvas.Canvas", RecordingCanvas),
            patch("reportlab.graphics.renderPDF.draw", wraps=renderPDF.draw) as draw,
        ):
            vogelkarten.create_pdf(
                birds, vogelkarten.DEFAULT_BASE_URL, self.root / "cards.pdf", self.root / "qr-rahmen.png"
            )
        for call in draw.call_args_list:
            drawing = call.args[0]
            self.assertAlmostEqual(drawing.width, 60 * mm)
            shapes = drawing.contents[0].contents
            self.assertIsNone(shapes[0].fillColor)
            colors = {shape.fillColor.hexval() for shape in shapes[1:]}
            self.assertGreater(len(colors), 1)
            self.assertNotIn("0x000000", colors)
            self.assertNotIn("0xffffff", colors)
        for page in pages[0::2]:
            self.assertNotRegex(page, r"(?m)(?:^|\s)1\s+1\s+1\s+rg(?:\s|$)")

    def test_design_constants_control_pdf_layout(self) -> None:
        Image.new("RGB", (200, 100)).save(self.root / "images" / "Amsel.png")
        images = []
        page_sizes = []

        class RecordingCanvas(Canvas):
            def drawImage(self, image, *args, **kwargs):
                images.append((Path(image).name, args, kwargs))
                return super().drawImage(image, *args, **kwargs)

            def showPage(self) -> None:
                page_sizes.append(self._pagesize)
                super().showPage()

        bird = vogelkarten.Bird("abc", "Amsel", self.root / "images" / "Amsel.png")
        with (
            patch.multiple(
                vogelkarten,
                PAGE_LONG_SIDE_MM=120,
                PAGE_MARGIN_MM=8,
                PAGE_MARGIN_MAX_FRACTION=0.1,
                QR_SIZE_MM=35,
                QR_COLORS=("#123456", "#234567"),
                QR_POSITION_X=0.25,
                QR_POSITION_Y=0.75,
                IMAGE_ANCHOR="sw",
            ),
            patch("reportlab.pdfgen.canvas.Canvas", RecordingCanvas),
            patch("reportlab.graphics.renderPDF.draw", wraps=renderPDF.draw) as draw,
        ):
            vogelkarten.create_pdf(
                [bird], vogelkarten.DEFAULT_BASE_URL, self.root / "cards.pdf", self.root / "qr-rahmen.png"
            )
        self.assertEqual(page_sizes, [(120 * mm, 60 * mm)] * 2)
        drawing, _, x, y = draw.call_args.args
        self.assertAlmostEqual(drawing.width, 35 * mm)
        self.assertAlmostEqual(x, (120 - 35) * mm * 0.25)
        self.assertAlmostEqual(y, (60 - 35) * mm * 0.75)
        colors = {shape.fillColor.hexval() for shape in drawing.contents[0].contents[1:]}
        self.assertEqual(colors, {"0x123456", "0x234567"})
        _, args, kwargs = images[1]
        self.assertAlmostEqual(args[0], 6 * mm)
        self.assertAlmostEqual(args[1], 6 * mm)
        self.assertAlmostEqual(kwargs["width"], 108 * mm)
        self.assertAlmostEqual(kwargs["height"], 48 * mm)
        self.assertEqual(kwargs["anchor"], "sw")

    def test_duplicate_bird_is_rejected(self) -> None:
        with (self.root / "QR-Codes_Klarnamen.md").open("a", encoding="utf-8") as file:
            file.write("| `def` | Amsel |\n")
        _, errors = vogelkarten.validate(self.root)
        self.assertTrue(any("Vogelname" in error and "2-mal" in error for error in errors))

    def test_wrong_index_code_or_name_is_rejected(self) -> None:
        index = self.root / "index.html"
        index.write_text(index.read_text(encoding="utf-8").replace("html/abc.html", "html/xyz.html"), encoding="utf-8")
        _, errors = vogelkarten.validate(self.root)
        self.assertTrue(any("abc" in error and "Indexlink" in error for error in errors))

    def test_wrong_audio_target_is_rejected_even_if_file_exists(self) -> None:
        page = self.root / "html" / "abc.html"
        page.write_text(page.read_text(encoding="utf-8").replace("amsel.mp3", "kuckuck.mp3"), encoding="utf-8")
        _, errors = vogelkarten.validate(self.root)
        self.assertTrue(any("abc" in error and "Audioverweis" in error for error in errors))

    def test_case_mismatch_is_rejected_on_case_insensitive_filesystems(self) -> None:
        page = self.root / "html" / "abc.html"
        page.write_text(page.read_text(encoding="utf-8").replace("amsel.mp3", "Amsel.mp3"), encoding="utf-8")
        _, errors = vogelkarten.validate(self.root)
        self.assertTrue(any("abc" in error and "Audioverweis" in error for error in errors))

    def test_extra_image_is_rejected(self) -> None:
        Image.new("RGB", (10, 10)).save(self.root / "images" / "unbekannt.png")
        _, errors = vogelkarten.validate(self.root)
        self.assertTrue(any("Bild ohne Markdown-Zuordnung" in error for error in errors))

    def test_unexpected_file_type_is_rejected(self) -> None:
        (self.root / "images" / "Amsel.jpg").write_bytes(b"unexpected")
        _, errors = vogelkarten.validate(self.root)
        self.assertTrue(any("Unerwarteter Eintrag" in error and "Amsel.jpg" in error for error in errors))

    def test_missing_frame_fails_validation(self) -> None:
        (self.root / "qr-rahmen.png").unlink()
        _, errors = vogelkarten.validate(self.root)
        self.assertTrue(any("QR-Rahmenbild fehlt" in error for error in errors))

    def test_error_does_not_create_or_overwrite_pdf(self) -> None:
        (self.root / "audio" / "amsel.mp3").unlink()
        output = self.root / "existing.pdf"
        output.write_bytes(b"existing")
        with patch("vogelkarten.create_pdf") as create_pdf, contextlib.redirect_stderr(io.StringIO()):
            result = vogelkarten.main(["--output", str(output)], root=self.root)
        self.assertEqual(result, 1)
        create_pdf.assert_not_called()
        self.assertEqual(output.read_bytes(), b"existing")

    def test_main_reports_validation_and_pdf_progress(self) -> None:
        output = self.root / "cards.pdf"
        progress = io.StringIO()
        with contextlib.redirect_stdout(progress):
            result = vogelkarten.main(["--output", str(output)], root=self.root)
        self.assertEqual(result, 0)
        text = progress.getvalue()
        self.assertIn("Prüfe [1/2]: Amsel (abc)", text)
        self.assertIn("Prüfe [2/2]: Kuckuck (xyz)", text)
        self.assertIn("PDF [1/2]: Amsel (abc), Seiten 1–2 erstellt.", text)
        self.assertIn("PDF [2/2]: Kuckuck (xyz), Seiten 3–4 erstellt.", text)
        self.assertLess(text.index("Konsistenzprüfung erfolgreich"), text.index("PDF [1/2]"))
        self.assertLess(text.index("PDF wird gespeichert"), text.index("PDF erstellt:"))

    def test_base_url_requires_http_and_has_trailing_slash(self) -> None:
        self.assertEqual(vogelkarten.validate_base_url("https://example.com/html"), "https://example.com/html/")
        with self.assertRaises(ValueError):
            vogelkarten.validate_base_url("https://example.com/html/?query=value")


if __name__ == "__main__":
    unittest.main()
