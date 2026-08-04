from __future__ import annotations

import re
import shutil
import inspect
from pathlib import Path
from typing import Protocol

from .classifier import CommunityClassifier, slugify, DatabaseSupplierResolver
from .models import InvoiceData, ProcessingResult


class InvoiceExtractor(Protocol):
    def extract(self, pdf_path: Path) -> InvoiceData: ...


class InvoiceProcessor:
    def __init__(self, extractor: InvoiceExtractor, classifier: CommunityClassifier,
                 data_dir: Path, supplier_resolver: DatabaseSupplierResolver | None = None,
                 *, classified_dir: str = "comunidades", unclassified_dir: str = "unclassified",
                 layout: str = "community_year_month",
                 filename_pattern: str = "{year_month}_{service}_{provider}.pdf",
                 archive_enabled: bool = True) -> None:
        self.extractor = extractor
        self.classifier = classifier
        self.data_dir = data_dir
        self.supplier_resolver = supplier_resolver
        self.classified_dir = Path(classified_dir).name
        self.unclassified_dir = Path(unclassified_dir).name
        self.layout = layout
        self.filename_pattern = filename_pattern
        self.archive_enabled = archive_enabled

    def process(self, pdf_path: Path, original_filename: str, *, context: str = "") -> ProcessingResult:
        parameters = inspect.signature(self.extractor.extract).parameters
        invoice = self.extractor.extract(pdf_path, context=context) if "context" in parameters else self.extractor.extract(pdf_path)
        match = self.classifier.match_invoice(invoice, context) if hasattr(self.classifier, "match_invoice") else self.classifier.match(invoice.direccion)
        sender_match = re.search(r"(?im)^Remitente:\s*[^\n<]*<?([^\s<>]+@[^\s<>]+)", context)
        sender = sender_match.group(1) if sender_match else ""
        resolved_supplier = (self.supplier_resolver.resolve(invoice.proveedor, invoice.proveedor_cif, sender)
                             if self.supplier_resolver else None)
        supplier_known = not self.supplier_resolver or bool(resolved_supplier)
        service_known = (not self.supplier_resolver or bool(resolved_supplier and
                         self.supplier_resolver.accepts_service(resolved_supplier, invoice.tipo_servicio)))
        if match.community and supplier_known and service_known:
            month = self._month(invoice.fecha_factura)
            filename = self._render_filename(month, invoice.tipo_servicio, invoice.proveedor, pdf_path.suffix)
            folder = self._classified_folder(match.community.nombre, month)
            community_name = match.community.nombre
            status = "classified"
        else:
            filename = self._safe_original_name(original_filename)
            folder = self.data_dir / self.unclassified_dir
            community_name = match.community.nombre if match.community else None
            status = "needs_review" if match.community and (not supplier_known or not service_known) else "unclassified"
        if self.archive_enabled:
            folder.mkdir(parents=True, exist_ok=True)
            destination = self.available_path(folder / filename)
            shutil.move(str(pdf_path), destination)
        else:
            destination = pdf_path
        explanation = getattr(self.classifier, "last_explanation", {})
        return ProcessingResult(destination, status, invoice, community_name, match.confidence,
                                dict(explanation) if explanation else {})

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
        suffix = Path(filename).suffix.casefold()
        return f"{stem}{suffix if suffix in {'.pdf','.jpg','.jpeg','.png','.tif','.tiff','.webp'} else '.pdf'}"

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

    def _classified_folder(self, community: str, month: str) -> Path:
        slug, year, month_number = slugify(community), month[:4], month[5:7]
        layouts = {
            "community_year_month": (slug, year, month_number),
            "community_year": (slug, year),
            "year_month_community": (year, month_number, slug),
            "flat": (slug,),
        }
        parts = layouts.get(self.layout)
        if parts is None:
            raise ValueError(f"Estructura de almacenamiento desconocida: {self.layout}")
        return self.data_dir / self.classified_dir / Path(*parts)

    def _render_filename(self, month: str, service: str, provider: str, suffix: str) -> str:
        values = {"year_month": month, "year": month[:4], "month": month[5:7],
                  "service": slugify(service), "provider": slugify(provider)}
        try:
            rendered = self.filename_pattern.format(**values)
        except (KeyError, ValueError) as error:
            raise ValueError("La convención de nombres contiene un campo no permitido") from error
        safe = Path(rendered).name
        extension = suffix.casefold() if suffix.casefold() in {".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp"} else ".pdf"
        if Path(safe).suffix.casefold() == ".pdf" and extension != ".pdf":
            safe = str(Path(safe).with_suffix(extension))
        if not Path(safe).suffix:
            safe += extension
        return safe
