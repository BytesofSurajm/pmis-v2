"""Import VLE accounts from PMIS_V2_VLE_Credentials_and_Master.xlsx.

Run from the project root:
  python scripts/import_vle_accounts.py "PMIS_V2_VLE_Credentials_and_Master.xlsx"

Passwords are hashed before storage. This script never prints passwords.
"""
import sys
from pathlib import Path
from openpyxl import load_workbook
from sqlalchemy import select

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from db import init_db, SessionLocal, User, VLE
from security import hash_password

REQUIRED = {
    "Login ID (12-digit CSC ID)", "VLE Name", "State", "District", "Temporary Password"
}

def main():
    if len(sys.argv) != 2:
        raise SystemExit('Usage: python scripts/import_vle_accounts.py "path/to/credentials.xlsx"')
    workbook_path = Path(sys.argv[1]).expanduser().resolve()
    if not workbook_path.is_file():
        raise SystemExit(f"File not found: {workbook_path}")

    ws = load_workbook(workbook_path, read_only=True, data_only=True)["VLE Credentials"]
    rows = list(ws.iter_rows(values_only=True))
    headers = [str(v).strip() if v is not None else "" for v in rows[0]]
    missing = REQUIRED - set(headers)
    if missing:
        raise SystemExit(f"Missing required columns: {', '.join(sorted(missing))}")
    idx = {name: headers.index(name) for name in REQUIRED}

    records, seen = [], set()
    for line, row in enumerate(rows[1:], start=2):
        get = lambda key: str(row[idx[key]] or "").strip()
        csc_id, name, state, district, password = (get(k) for k in [
            "Login ID (12-digit CSC ID)", "VLE Name", "State", "District", "Temporary Password"
        ])
        if not any([csc_id, name, state, district, password]):
            continue
        if not (csc_id.isdigit() and len(csc_id) == 12):
            raise SystemExit(f"Row {line}: CSC Login ID must be exactly 12 digits.")
        if csc_id in seen:
            raise SystemExit(f"Row {line}: duplicate CSC Login ID {csc_id}.")
        if not name or not password:
            raise SystemExit(f"Row {line}: VLE name and temporary password are required.")
        seen.add(csc_id)
        records.append((csc_id, name, state or None, district or None, password))

    if not records:
        raise SystemExit("No VLE account rows found.")

    init_db()
    created, updated = 0, 0

    with SessionLocal.begin() as db:
        # First create/update all VLE master records.
        for csc_id, name, state, district, password in records:
            vle = db.get(VLE, csc_id)
            if vle is None:
                db.add(VLE(vle_id=csc_id, name=name, state=state, district=district))
            else:
                vle.name, vle.state, vle.district = name, state, district

        # Ensure VLE rows exist before creating accounts that reference them.
        db.flush()

        # Then create/update login accounts.
        for csc_id, name, state, district, password in records:
            db.flush()
            user = db.scalar(select(User).where(User.user_id == csc_id))

            if user is None:
                db.add(User(
                    user_id=csc_id,
                    password_hash=hash_password(password),
                    role="vle",
                    vle_id=csc_id,
                    active=True
                ))
                created += 1
            else:
                if user.role != "vle" or user.vle_id not in (None, csc_id):
                    raise SystemExit(
                        f"Account {csc_id} exists with a conflicting role or VLE assignment."
                    )
                user.password_hash = hash_password(password)
                user.role, user.vle_id, user.active = "vle", csc_id, True

                updated += 1

    print(f"VLE import complete. Accounts created: {created}; existing accounts updated: {updated}; total processed: {len(records)}.")
    print("Passwords were stored as secure hashes. No passwords were printed.")

if __name__ == "__main__":
    main()
