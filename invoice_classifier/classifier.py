from __future__ import annotations

import csv
import re
import unicodedata
from pathlib import Path

from rapidfuzz import fuzz

from .models import Community, MatchResult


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

