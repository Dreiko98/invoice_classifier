from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from decimal import Decimal
from pathlib import Path


@dataclass(frozen=True)
class InvoiceData:
    proveedor: str
    tipo_servicio: str
    direccion: str
    importe: Decimal | None
    fecha_factura: str
    proveedor_cif: str = ""
    nombre_comunidad: str = ""
    comunidad_cif: str = ""
    codigo_postal: str = ""
    cups: str = ""
    numero_contrato: str = ""
    referencia_cliente: str = ""
    numero_factura: str = ""
    periodo_facturacion: str = ""
    moneda: str = "EUR"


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
    explanation: dict[str, Any] = field(default_factory=dict)
