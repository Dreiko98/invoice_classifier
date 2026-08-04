from __future__ import annotations

import sqlite3


VERSION = "0004_backfill_documents"


def upgrade(connection: sqlite3.Connection) -> None:
    connection.execute("""INSERT INTO invoice_documents(processed_attachment_id,origin_type,original_filename,
        mime_type,sha256,size_bytes,original_path,status,extractor_version,prompt_version,classifier_version)
        SELECT pa.id,COALESCE(pa.origin_type,'attachment'),pa.original_filename,
        COALESCE(pa.mime_type,'application/pdf'),pa.attachment_sha256,COALESCE(pa.size_bytes,0),
        pa.output_path,pa.status,pa.extractor_version,pa.prompt_version,pa.classifier_version
        FROM processed_attachments pa WHERE NOT EXISTS(
            SELECT 1 FROM invoice_documents d WHERE d.processed_attachment_id=pa.id)""")
    connection.execute("""INSERT INTO invoice_extractions(document_id,provider_text,service_type_text,
        supply_address,invoice_date,amount,currency,raw_json)
        SELECT d.id,pa.provider,pa.service_type,NULL,pa.invoice_date,pa.amount,pa.currency,NULL
        FROM invoice_documents d JOIN processed_attachments pa ON pa.id=d.processed_attachment_id
        WHERE NOT EXISTS(SELECT 1 FROM invoice_extractions e WHERE e.document_id=d.id)""")
    connection.execute("""INSERT INTO classification_decisions(document_id,community_id,supplier_id,
        service_type_id,confidence,decision,matched_fields_json,reasons_json,automatic)
        SELECT d.id,pa.community_id,pa.supplier_id,pa.service_type_id,COALESCE(pa.confidence,0)/100.0,
        pa.status,pa.matched_fields_json,pa.classification_reasons_json,1
        FROM invoice_documents d JOIN processed_attachments pa ON pa.id=d.processed_attachment_id
        WHERE NOT EXISTS(SELECT 1 FROM classification_decisions c WHERE c.document_id=d.id)""")
