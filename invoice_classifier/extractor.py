from __future__ import annotations

import base64
from decimal import Decimal
from pathlib import Path

from openai import OpenAI
from pydantic import BaseModel, ConfigDict

from .models import InvoiceData


SYSTEM_PROMPT = """Extrae los datos de la factura adjunta sin inventar ni corregir datos.
tipo_servicio debe ser una categoría breve en minúsculas (por ejemplo agua, luz o gas).
fecha_factura debe usar AAAA-MM-DD. importe debe ser el total numérico sin símbolo de moneda.
Usa null cuando proveedor, dirección, importe o fecha no aparezcan. Usa 'desconocido' cuando
no sea posible determinar el tipo de servicio."""


class InvoiceExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proveedor: str | None
    tipo_servicio: str
    direccion: str | None
    importe: float | None
    fecha_factura: str | None


class OpenAIInvoiceExtractor:
    def __init__(self, api_key: str, model: str = "gpt-5.6-luna") -> None:
        self.client = OpenAI(api_key=api_key)
        self.model = model

    def extract(self, pdf_path: Path) -> InvoiceData:
        encoded = base64.standard_b64encode(pdf_path.read_bytes()).decode("ascii")
        response = self.client.responses.parse(
            model=self.model,
            instructions=SYSTEM_PROMPT,
            reasoning={"effort": "low"},
            input=[{"role": "user", "content": [
                {"type": "input_file", "filename": pdf_path.name,
                 "file_data": f"data:application/pdf;base64,{encoded}"},
                {"type": "input_text", "text": "Extrae los campos requeridos de esta factura."},
            ]}],
            text_format=InvoiceExtraction,
        )
        data = response.output_parsed
        if data is None:
            raise ValueError("OpenAI no devolvió una extracción estructurada")
        return InvoiceData(
            proveedor=data.proveedor or "desconocido",
            tipo_servicio=data.tipo_servicio.lower(),
            direccion=data.direccion or "",
            importe=Decimal(str(data.importe)) if data.importe is not None else None,
            fecha_factura=data.fecha_factura or "",
        )
