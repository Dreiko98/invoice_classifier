from invoice_classifier.admin_repository import AdminRepository
from invoice_classifier.classifier import DatabaseCommunityClassifier
from invoice_classifier.models import InvoiceData


def test_community_alias_participates_in_fuzzy_classification(tmp_path):
    repo = AdminRepository(tmp_path / "db.sqlite3")
    community_id = repo.save_community({"official_name": "Comunidad Oficial", "main_address": "Calle Principal 1", "active": True})
    repo.add_related_value("community_aliases", "community_id", community_id, "address", "Avenida del Alias 42")
    invoice = InvoiceData("Proveedor", "agua", "Avda del Alias 42", None, "2026-08-01")
    result = DatabaseCommunityClassifier(repo.path, 75).match_invoice(invoice)
    assert result.community and result.community.id == str(community_id)
