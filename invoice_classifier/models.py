from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path


@dataclass(frozen=True)
class InvoiceData:
    proveedor: str
    tipo_servicio: str
    direccion: str
    importe: Decimal | None
    fecha_factura: str


@dataclass(frozen=True)
class Community:
    id: str
    nombre: str
    direccion: str
    cif: str


@dataclass(frozen=True)
class MatchResult:
    community: Community | None
    confidence: float


@dataclass(frozen=True)
class ProcessingResult:
    destination: Path
    status: str
    invoice: InvoiceData
    community: str | None
    confidence: float
