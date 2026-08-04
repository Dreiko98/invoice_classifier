from decimal import Decimal

from invoice_classifier.admin_repository import AdminRepository
from invoice_classifier.classifier import DatabaseCommunityClassifier, DatabaseSupplierResolver
from invoice_classifier.models import InvoiceData
from invoice_classifier.processor import InvoiceProcessor


class Extractor:
    def __init__(self, invoice):
        self.invoice = invoice

    def extract(self, _path):
        return self.invoice


def test_exact_cups_wins_over_wrong_address(tmp_path):
    repo = AdminRepository(tmp_path / "db.sqlite3")
    community_id = repo.save_community({"official_name": "CP Exacta", "main_address": "Calle Real 1", "active": True})
    repo.add_related_value("community_identifiers", "community_id", community_id, "cups", "ES001234567890")
    invoice = InvoiceData("Proveedor", "luz", "Calle que no coincide 999", Decimal("1"),
                          "2026-08-01", cups="ES001234567890")
    classifier = DatabaseCommunityClassifier(repo.path, 92)
    result = classifier.match_invoice(invoice)
    assert result.community and result.community.nombre == "CP Exacta"
    assert result.confidence == 100
    assert classifier.last_explanation["matched_fields"][0]["field"] == "cups"


def test_unknown_supplier_goes_to_review_when_master_exists(tmp_path):
    repo = AdminRepository(tmp_path / "db.sqlite3")
    repo.save_community({"official_name": "CP Uno", "main_address": "Calle Uno 1", "active": True})
    repo.save_supplier({"official_name": "Proveedor conocido", "active": True})
    invoice = InvoiceData("Proveedor inventado", "agua", "Calle Uno 1", Decimal("10"), "2026-08-01")
    source = tmp_path / "input.pdf"
    source.write_bytes(b"pdf")
    processor = InvoiceProcessor(Extractor(invoice), DatabaseCommunityClassifier(repo.path, 80),
                                 tmp_path / "files", DatabaseSupplierResolver(repo.path))
    result = processor.process(source, "input.pdf")
    assert result.status == "needs_review"
    assert result.destination.parent.name == "unclassified"


def test_configurable_storage_layout(tmp_path):
    repo = AdminRepository(tmp_path / "db.sqlite3")
    repo.save_community({"official_name": "CP Uno", "main_address": "Calle Uno 1", "active": True})
    invoice = InvoiceData("Proveedor", "agua", "Calle Uno 1", Decimal("10"), "2026-08-01")
    source = tmp_path / "input.pdf"
    source.write_bytes(b"pdf")
    processor = InvoiceProcessor(Extractor(invoice), DatabaseCommunityClassifier(repo.path, 80),
                                 tmp_path / "files", layout="year_month_community")
    result = processor.process(source, "input.pdf")
    assert result.destination.parts[-4:-1] == ("2026", "08", "cp-uno")


def test_inactive_community_is_not_classified(tmp_path):
    repo = AdminRepository(tmp_path / "db.sqlite3")
    row_id = repo.save_community({"official_name": "Inactiva", "main_address": "Calle Uno 1", "active": True})
    repo.archive("communities", row_id)
    try:
        DatabaseCommunityClassifier(repo.path, 80)
    except ValueError as error:
        assert "no contiene comunidades" in str(error).lower()
    else:
        raise AssertionError("Una comunidad inactiva no puede entrar al clasificador")


def test_supplier_detection_by_cif_and_domain(tmp_path):
    repo = AdminRepository(tmp_path / "db.sqlite3")
    supplier_id = repo.save_supplier({"official_name": "Empresa Uno", "cif": "B12345678", "active": True})
    repo.add_related_value("supplier_aliases", "supplier_id", supplier_id, "domain", "billing.example.com")
    resolver = DatabaseSupplierResolver(repo.path)
    assert resolver.resolve("Otro texto", "B12345678")["id"] == supplier_id
    assert resolver.resolve("Otro texto", sender="facturas@billing.example.com")["id"] == supplier_id


def test_supplier_service_must_be_configured(tmp_path):
    repo = AdminRepository(tmp_path / "db.sqlite3")
    service = next(row for row in repo.list_rows("service_types") if row["normalized_name"] == "agua")
    supplier_id = repo.save_supplier({"official_name": "Aguas Uno", "main_service_type_id": service["id"],
                                      "service_type_ids": [service["id"]], "active": True})
    resolver = DatabaseSupplierResolver(repo.path)
    supplier = repo.row("suppliers", supplier_id)
    assert resolver.accepts_service(supplier, "agua")
    assert not resolver.accepts_service(supplier, "gas")
