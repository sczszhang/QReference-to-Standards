"""Migrate existing company_info data to the new structure.

- Assign all existing entries to company_id=1 (default company)
- Convert file_paths from JSON array to JSON object
- Migrate physical files to new directory structure
"""
import json
import shutil
from pathlib import Path

from app.database import get_connection, company_info


def migrate():
    conn = get_connection()
    try:
        rows = conn.execute(company_info.select()).fetchall()
        count = 0
        for row in rows:
            # Convert file_paths from array to object
            old_paths = json.loads(row.file_paths) if row.file_paths else []
            new_paths = {}
            if isinstance(old_paths, list):
                for i, p in enumerate(old_paths):
                    key = f"file_{i}"
                    src = Path(p)
                    if src.exists():
                        company_id = row.company_id or 1
                        dest_dir = Path("data/company_docs") / str(company_id) / str(row.id)
                        dest_dir.mkdir(parents=True, exist_ok=True)
                        dest = dest_dir / f"{key}{src.suffix}"
                        shutil.copy2(src, dest)
                        new_paths[key] = str(dest)
                    else:
                        new_paths[key] = str(p)

                conn.execute(
                    company_info.update().where(company_info.c.id == row.id).values(
                        file_paths=json.dumps(new_paths, ensure_ascii=False),
                        company_id=row.company_id or 1,
                    )
                )
                conn.commit()
                count += 1
                print(f"  Migrated entry {row.id}: {row.title}")

        print(f"Migration complete: {count} entries processed")
    finally:
        conn.close()


if __name__ == "__main__":
    migrate()
