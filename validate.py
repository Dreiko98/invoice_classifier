from __future__ import annotations

import argparse
import csv
import sqlite3
import os
from pathlib import Path


def normalize_folder(value: str) -> str:
    return value.strip().strip("/").replace("\\", "/")


def main() -> int:
    parser = argparse.ArgumentParser(description="Compara el resultado con esperado.csv")
    parser.add_argument("--expected", type=Path, default=Path("assets/esperado.csv"))
    parser.add_argument("--database", type=Path,
                        default=Path(os.getenv("SQLITE_PATH", "state/processing.sqlite3")))
    args = parser.parse_args()
    with args.expected.open(encoding="utf-8-sig", newline="") as handle:
        expected = list(csv.DictReader(handle))
    with sqlite3.connect(args.database) as connection:
        connection.row_factory = sqlite3.Row
        actual = {row["original_filename"]: row for row in connection.execute(
            """SELECT * FROM processed_attachments
               WHERE status IN ('classified', 'unclassified') ORDER BY id"""
        )}
    community_hits = folder_hits = filename_hits = complete_hits = 0
    print("archivo                  comunidad carpeta nombre resultado")
    for item in expected:
        row = actual.get(item["archivo_original"])
        if row is None:
            print(f"{item['archivo_original']:<24} --        --      --     NO PROCESADO")
            continue
        expected_unclassified = item["comunidad_esperada"].upper() == "UNCLASSIFIED"
        community_ok = ((row["community"] is None and expected_unclassified) or
                        row["community"] == item["comunidad_esperada"])
        expected_folder = normalize_folder(item["carpeta_esperada"])
        actual_folder = normalize_folder(row["destination_folder"])
        folder_ok = (actual_folder.endswith(expected_folder)
                     or f"/{expected_folder}/" in f"/{actual_folder}/")
        # El requisito conserva el original si no hay clasificación.
        expected_name = item["archivo_original"] if expected_unclassified else item["nombre_archivo_final_esperado"]
        filename_ok = row["final_filename"] == expected_name
        complete_ok = community_ok and folder_ok and filename_ok
        community_hits += community_ok
        folder_hits += folder_ok
        filename_hits += filename_ok
        complete_hits += complete_ok
        mark = lambda ok: "OK" if ok else "X"  # noqa: E731
        print(f"{item['archivo_original']:<24} {mark(community_ok):<9} {mark(folder_ok):<7} "
              f"{mark(filename_ok):<6} {mark(complete_ok)}")
    total = len(expected)
    if not total:
        print("No hay filas en el fichero esperado")
        return 1
    print(f"\nAcierto total: {complete_hits}/{total} ({100 * complete_hits / total:.1f}%)")
    print(f"Comunidad: {100 * community_hits / total:.1f}% | Carpeta: {100 * folder_hits / total:.1f}% | "
          f"Nombre: {100 * filename_hits / total:.1f}%")
    return 0 if complete_hits == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
