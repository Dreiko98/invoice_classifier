from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Protocol

from .classifier import CommunityClassifier, slugify
from .models import InvoiceData, ProcessingResult


class InvoiceExtractor(Protocol):
    def extract(self, pdf_path: Path) -> InvoiceData: ...


class InvoiceProcessor:
    def __init__(self, extractor: InvoiceExtractor, classifier: CommunityClassifier,
                 data_dir: Path) -> None:
        self.extractor = extractor
        self.classifier = classifier
        self.data_dir = data_dir

    def process(self, pdf_path: Path, original_filename: str) -> ProcessingResult:
        invoice = self.extractor.extract(pdf_path)
        match = self.classifier.match(invoice.direccion)
        if match.community:
            month = self._month(invoice.fecha_factura)
            filename = f"{month}_{slugify(invoice.tipo_servicio)}_{slugify(invoice.proveedor)}.pdf"
            folder = self.data_dir / "comunidades" / slugify(match.community.nombre)
            community_name = match.community.nombre
            status = "classified"
        else:
            filename = self._safe_original_name(original_filename)
            folder = self.data_dir / "unclassified"
            community_name = None
            status = "unclassified"
        folder.mkdir(parents=True, exist_ok=True)
        destination = self.available_path(folder / filename)
        shutil.move(str(pdf_path), destination)
        return ProcessingResult(destination, status, invoice, community_name, match.confidence)

    @staticmethod
    def _month(date_value: str) -> str:
        match = re.match(r"^(\d{4})-(\d{2})(?:-\d{2})?$", date_value)
        if not match:
            raise ValueError(f"Fecha de factura no válida: {date_value!r}")
        return f"{match.group(1)}-{match.group(2)}"

    @staticmethod
    def _safe_original_name(filename: str) -> str:
        name = Path(filename).name
        stem = slugify(Path(name).stem).replace("-", "_") or "adjunto"
        return f"{stem}.pdf"

    @staticmethod
    def available_path(path: Path) -> Path:
        if not path.exists():
            return path
        counter = 2
        while True:
            candidate = path.with_name(f"{path.stem}_{counter:02d}{path.suffix}")
            if not candidate.exists():
                return candidate
            counter += 1
