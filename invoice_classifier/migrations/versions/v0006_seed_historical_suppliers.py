from __future__ import annotations

import sqlite3

from ...classifier import normalize


VERSION = "0006_seed_historical_suppliers"


def upgrade(connection: sqlite3.Connection) -> None:
    rows = connection.execute("""SELECT provider,service_type FROM processed_attachments
        WHERE provider IS NOT NULL AND trim(provider)<>'' AND lower(provider)<>'desconocido'
        GROUP BY provider,service_type""").fetchall()
    for provider, service in rows:
        service_row = connection.execute("SELECT id FROM service_types WHERE normalized_name=?",
                                         (normalize(service or ""),)).fetchone()
        connection.execute("""INSERT INTO suppliers(official_name,normalized_name,main_service_type_id,notes)
            SELECT ?,?,?,? WHERE NOT EXISTS(SELECT 1 FROM suppliers WHERE normalized_name=?)""",
            (provider, normalize(provider), service_row[0] if service_row else None,
             "Importado del histórico de clasificación; revisar datos administrativos.",
             normalize(provider)))
        supplier_row = connection.execute("SELECT id,main_service_type_id FROM suppliers WHERE normalized_name=?",
                                          (normalize(provider),)).fetchone()
        if supplier_row and service_row:
            connection.execute("INSERT OR IGNORE INTO supplier_service_types(supplier_id,service_type_id) VALUES (?,?)",
                               (supplier_row[0], service_row[0]))
            if supplier_row[1] is None:
                connection.execute("UPDATE suppliers SET main_service_type_id=? WHERE id=?",
                                   (service_row[0], supplier_row[0]))
