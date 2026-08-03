from pathlib import Path

from invoice_classifier.classifier import CommunityClassifier, load_communities, slugify


def test_fuzzy_address_matches_master():
    classifier = CommunityClassifier(load_communities(Path("assets/comunidades.csv")), 78)
    result = classifier.match("C/ Brisa dels Tarongers 18, Valencia 46090")
    assert result.community is not None
    assert result.community.id == "COM-001"
    assert result.confidence >= 78


def test_unknown_address_is_unclassified():
    classifier = CommunityClassifier(load_communities(Path("assets/comunidades.csv")), 78)
    assert classifier.match("Calle Inventada 999, 28001 Madrid").community is None


def test_slug():
    assert slugify("CP Mirador de l'Horta") == "cp-mirador-de-l-horta"

