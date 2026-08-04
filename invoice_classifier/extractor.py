from __future__ import annotations

import base64
from io import BytesIO
from decimal import Decimal
from pathlib import Path

from openai import OpenAI
from pydantic import BaseModel, ConfigDict
from PIL import Image

from .models import InvoiceData


SYSTEM_PROMPT = """Extrae los datos de la factura adjunta sin inventar ni corregir datos.
tipo_servicio debe ser una categoría breve en minúsculas (por ejemplo agua, luz o gas).
fecha_factura debe usar AAAA-MM-DD. importe debe ser el total numérico sin símbolo de moneda.
Extrae también CIF del proveedor y comunidad, nombre de comunidad, código postal, CUPS,
contrato, referencia de cliente, número y periodo de factura y moneda cuando aparezcan.
Usa null cuando un valor no aparezca. Usa 'desconocido' cuando no sea posible determinar
el tipo de servicio. No propongas ni inventes IDs internos."""
EXTRACTOR_VERSION = "openai-v1"
PROMPT_VERSION = "invoice-structured-v2"


class InvoiceExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proveedor: str | None
    tipo_servicio: str
    direccion: str | None
    importe: float | None
    fecha_factura: str | None
    proveedor_cif: str | None = None
    nombre_comunidad: str | None = None
    comunidad_cif: str | None = None
    codigo_postal: str | None = None
    cups: str | None = None
    numero_contrato: str | None = None
    referencia_cliente: str | None = None
    numero_factura: str | None = None
    periodo_facturacion: str | None = None
    moneda: str | None = None


class OpenAIInvoiceExtractor:
    def __init__(self, api_key: str, model: str = "gpt-5.6-luna") -> None:
        self.client = OpenAI(api_key=api_key)
        self.model = model
        self.input_tokens = 0
        self.output_tokens = 0

    def extract(self, pdf_path: Path, *, context: str = "") -> InvoiceData:
        encoded = base64.standard_b64encode(pdf_path.read_bytes()).decode("ascii")
        suffix = pdf_path.suffix.casefold()
        if suffix == ".pdf":
            input_content = {"type": "input_file", "filename": pdf_path.name,
                             "file_data": f"data:application/pdf;base64,{encoded}"}
        else:
            if suffix in {".tif", ".tiff"}:
                output = BytesIO()
                with Image.open(pdf_path) as image:
                    image.convert("RGB").save(output, format="PNG")
                encoded = base64.standard_b64encode(output.getvalue()).decode("ascii")
                suffix = ".png"
            mime = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
                    ".webp": "image/webp"}.get(suffix, "image/jpeg")
            input_content = {"type": "input_image", "image_url": f"data:{mime};base64,{encoded}"}
        response = self.client.responses.parse(
            model=self.model,
            instructions=SYSTEM_PROMPT,
            reasoning={"effort": "low"},
            input=[{"role": "user", "content": [
                input_content,
                {"type": "input_text", "text": (
                    "Extrae los campos requeridos de esta factura. Contexto saneado del correo:\n"
                    + context[:12000]
                )},
            ]}],
            text_format=InvoiceExtraction,
        )
        data = response.output_parsed
        usage = getattr(response, "usage", None)
        self.input_tokens += int(getattr(usage, "input_tokens", 0) or 0)
        self.output_tokens += int(getattr(usage, "output_tokens", 0) or 0)
        if data is None:
            raise ValueError("OpenAI no devolvió una extracción estructurada")
        return InvoiceData(
            proveedor=data.proveedor or "desconocido",
            tipo_servicio=data.tipo_servicio.lower(),
            direccion=data.direccion or "",
            importe=Decimal(str(data.importe)) if data.importe is not None else None,
            fecha_factura=data.fecha_factura or "",
            proveedor_cif=data.proveedor_cif or "", nombre_comunidad=data.nombre_comunidad or "",
            comunidad_cif=data.comunidad_cif or "", codigo_postal=data.codigo_postal or "",
            cups=data.cups or "", numero_contrato=data.numero_contrato or "",
            referencia_cliente=data.referencia_cliente or "", numero_factura=data.numero_factura or "",
            periodo_facturacion=data.periodo_facturacion or "", moneda=data.moneda or "EUR",
        )
