"""The example deck and the text that users quote in Reader should stay in sync."""

import unittest
import zipfile
from xml.etree import ElementTree

from document import ROOT, load_document


class ExampleDeck(unittest.TestCase):
    def test_reader_paragraphs_match_powerpoint_notes(self):
        example = ROOT / "examples" / "model-disagreement"
        info = load_document(example.with_suffix(".json"))
        pages = {}
        for block in info.values():
            if block["group"].endswith("speech"):
                pages.setdefault(block["page"], []).append(block["text"])
        with zipfile.ZipFile(example.with_suffix(".pptx")) as deck:
            slides = ElementTree.fromstring(deck.read("ppt/presentation.xml"))
            count = len(slides.findall("./{*}sldIdLst/{*}sldId"))
            self.assertEqual(list(pages), list(range(1, count + 1)))
            for number, paragraphs in pages.items():
                with self.subTest(slide=number):
                    notes = ElementTree.fromstring(
                        deck.read(f"ppt/notesSlides/notesSlide{number}.xml")
                    )
                    body = next(
                        shape
                        for shape in notes.findall(".//{*}sp")
                        if shape.find(".//{*}ph[@type='body']") is not None
                    )
                    text = [
                        "".join(t.text or "" for t in p.findall(".//{*}t"))
                        for p in body.findall("./{*}txBody/{*}p")
                    ]
                    self.assertEqual([line for line in text if line], paragraphs)
