from decimal import Decimal
from pathlib import Path

from invoice_classifier.classifier import CommunityClassifier, load_communities
from invoice_classifier.models import InvoiceData
from invoice_classifier.processor import InvoiceProcessor


class FakeExtractor:
    def __init__(self, address: str = "Carrer de la Brisa dels Tarongers 18") -> None:
        self.address = address
        self.calls = 0

    def extract(self, _: Path) -> InvoiceData:
        self.calls += 1
        return InvoiceData("Hidralux Servicios", "agua", self.address,
                           Decimal("123.45"), "2026-07-10")


def make_processor(tmp_path, extractor=None):
    return InvoiceProcessor(
        extractor or FakeExtractor(),
        CommunityClassifier(load_communities(Path("assets/comunidades.csv")), 92),
        tmp_path / "output",
    )


def test_classified_invoice_moves_and_renames(tmp_path):
    source = tmp_path / "factura.pdf"
    source.write_bytes(b"%PDF-fake")
    result = make_processor(tmp_path).process(source, "factura original.pdf")
    assert result.status == "classified"
    assert result.community == "CP Residencial Els Tarongers"
    assert result.destination.name == "2026-07_agua_hidralux-servicios.pdf"
    assert result.destination.exists()


def test_unclassified_keeps_safe_original_name(tmp_path):
    source = tmp_path / "staging.pdf"
    source.write_bytes(b"%PDF-fake")
    result = make_processor(tmp_path, FakeExtractor("Calle Inventada 999 Madrid")).process(
        source, "Factura Nº 7.pdf"
    )
    assert result.status == "unclassified"
    assert result.destination.parent.name == "unclassified"
    assert result.destination.name == "factura_no_7.pdf"


def test_deterministic_filename_collision(tmp_path):
    processor = make_processor(tmp_path)
    first = tmp_path / "first.pdf"
    second = tmp_path / "second.pdf"
    first.write_bytes(b"one")
    second.write_bytes(b"two")
    assert processor.process(first, "one.pdf").destination.name == \
        "2026-07_agua_hidralux-servicios.pdf"
    assert processor.process(second, "two.pdf").destination.name == \
        "2026-07_agua_hidralux-servicios_02.pdf"
