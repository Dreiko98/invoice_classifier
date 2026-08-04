from __future__ import annotations

import csv
import re
import unicodedata
import sqlite3
from pathlib import Path

from rapidfuzz import fuzz

from .models import Community, MatchResult


CLASSIFIER_VERSION = "database-signals-v1"


def normalize(value: str) -> str:
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    value = value.casefold()
    replacements = {"avinguda": "avenida", "avda": "avenida", "carrer": "calle", "placa": "plaza"}
    words = re.findall(r"[a-z0-9]+", value)
    return " ".join(replacements.get(word, word) for word in words)


def slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", normalize(value)).strip("-") or "desconocido"


def load_communities(csv_path: Path) -> list[Community]:
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        rows = csv.DictReader(handle)
        expected = {"id", "nombre_comunidad", "direccion", "cif_ficticio"}
        if not rows.fieldnames or not expected.issubset(rows.fieldnames):
            raise ValueError(f"Columnas requeridas en {csv_path}: {sorted(expected)}")
        return [Community(row["id"], row["nombre_comunidad"], row["direccion"], row["cif_ficticio"])
                for row in rows]


class CommunityClassifier:
    def __init__(self, communities: list[Community], threshold: float) -> None:
        if not communities:
            raise ValueError("La tabla maestra no contiene comunidades")
        self.communities = communities
        self.threshold = threshold

    def match(self, address: str) -> MatchResult:
        if not address.strip():
            return MatchResult(None, 0.0)
        query = normalize(address)
        scored = [(community, self._score(query, normalize(community.direccion)))
                  for community in self.communities]
        best, score = max(scored, key=lambda item: item[1])
        return MatchResult(best if score >= self.threshold else None, round(score, 2))

    @staticmethod
    def _score(query: str, candidate: str) -> float:
        # WRatio tolera abreviaturas y texto accesorio; token_set ayuda con el orden.
        return 0.65 * fuzz.WRatio(query, candidate) + 0.35 * fuzz.token_set_ratio(query, candidate)


class DatabaseCommunityClassifier(CommunityClassifier):
    """Resolve database IDs locally; the model only supplies extracted evidence."""

    def __init__(self, database: Path, threshold: float) -> None:
        self.database = database
        self.last_explanation: dict[str, object] = {}
        super().__init__(self._load(), threshold)

    def _load(self) -> list[Community]:
        with sqlite3.connect(self.database) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("SELECT * FROM communities WHERE active=1").fetchall()
            aliases = db.execute("SELECT * FROM community_aliases WHERE active=1").fetchall()
        communities = [Community(str(row["id"]), row["official_name"], row["main_address"], row["cif"] or "") for row in rows]
        by_id = {item.id: item for item in communities}
        for alias in aliases:
            original = by_id.get(str(alias["community_id"]))
            if original:
                communities.append(Community(original.id, original.nombre, alias["value"], original.cif))
        return communities

    def match_invoice(self, invoice: object, context: str = "") -> MatchResult:
        extracted = {
            "cups": getattr(invoice, "cups", ""), "contract": getattr(invoice, "numero_contrato", ""),
            "customer_reference": getattr(invoice, "referencia_cliente", ""),
            "cif": getattr(invoice, "comunidad_cif", ""),
        }
        normalized = {key: normalize(str(value)) for key, value in extracted.items() if value}
        with sqlite3.connect(self.database) as db:
            db.row_factory = sqlite3.Row
            for key, value in normalized.items():
                row = db.execute("""SELECT c.* FROM community_identifiers i JOIN communities c ON c.id=i.community_id
                    WHERE i.identifier_type=? AND i.normalized_value=? AND i.active=1 AND c.active=1""", (key, value)).fetchone()
                if row:
                    community = Community(str(row["id"]), row["official_name"], row["main_address"], row["cif"] or "")
                    self.last_explanation = {"community_id": row["id"], "confidence": 1.0,
                        "matched_fields": [{"field": key, "value": extracted[key], "match_type": "exact"}], "decision": "classified"}
                    return MatchResult(community, 100.0)
            cif = normalize(str(getattr(invoice, "comunidad_cif", "")))
            if cif:
                row = next((candidate for candidate in db.execute("SELECT * FROM communities WHERE active=1")
                            if normalize(candidate["cif"] or "") == cif), None)
                if row:
                    community = Community(str(row["id"]), row["official_name"], row["main_address"], row["cif"] or "")
                    self.last_explanation = {"community_id": row["id"], "confidence": 1.0,
                        "matched_fields": [{"field": "cif", "value": getattr(invoice, "comunidad_cif", ""), "match_type": "exact"}], "decision": "classified"}
                    return MatchResult(community, 100.0)
        address = str(getattr(invoice, "direccion", ""))
        community_name = str(getattr(invoice, "nombre_comunidad", ""))
        queries = [normalize(value) for value in (address, community_name, context) if value]
        scored = [(community, max((self._score(query, normalize(community.direccion)) for query in queries), default=0))
                  for community in self.communities]
        best, score = max(scored, key=lambda item: item[1]) if scored else (None, 0)
        result = MatchResult(best if best and score >= self.threshold else None, round(score, 2))
        self.last_explanation = {"community_id": int(result.community.id) if result.community else None,
            "confidence": result.confidence / 100, "matched_fields": [{"field": "address", "value": address,
            "match_type": "fuzzy", "score": result.confidence / 100}],
            "decision": "classified" if result.community else "needs_review"}
        return result


class DatabaseSupplierResolver:
    def __init__(self, database: Path) -> None:
        self.database = database

    def has_suppliers(self) -> bool:
        with sqlite3.connect(self.database) as db:
            return bool(db.execute("SELECT 1 FROM suppliers WHERE active=1 LIMIT 1").fetchone())

    def resolve(self, name: str, cif: str = "", sender: str = "") -> sqlite3.Row | None:
        values = [normalize(item) for item in (name, cif, sender.split("@")[-1]) if item]
        with sqlite3.connect(self.database) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("SELECT * FROM suppliers WHERE active=1").fetchall()
            aliases = db.execute("SELECT * FROM supplier_aliases WHERE active=1").fetchall()
        for row in rows:
            if cif and normalize(row["cif"] or "") == normalize(cif):
                return row
            if name and fuzz.WRatio(normalize(name), row["normalized_name"]) >= 92:
                return row
        for alias in aliases:
            if alias["normalized_value"] in values:
                return next((row for row in rows if row["id"] == alias["supplier_id"]), None)
        return None

    def accepts_service(self, supplier: sqlite3.Row, service: str) -> bool:
        normalized = normalize(service)
        with sqlite3.connect(self.database) as db:
            if supplier["main_service_type_id"]:
                row = db.execute("SELECT normalized_name FROM service_types WHERE id=? AND active=1",
                                 (supplier["main_service_type_id"],)).fetchone()
                if row and row[0] == normalized:
                    return True
            return bool(db.execute("""SELECT 1 FROM supplier_service_types ss JOIN service_types st
                ON st.id=ss.service_type_id WHERE ss.supplier_id=? AND st.active=1 AND st.normalized_name=?""",
                (supplier["id"], normalized)).fetchone())
