# PMIS V2

Internship Monitoring and Management System.

## Local development on macOS

Requirements: Python 3.10+.

From the project root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r backend/requirements.txt
cd backend
python -m uvicorn app:app --reload --host 127.0.0.1 --port 8000
```

Open the application at http://127.0.0.1:8000.
API documentation: http://127.0.0.1:8000/docs.

## VLE account import

Keep the VLE credentials workbook outside this repository. It contains temporary passwords and must remain private.

Run the importer from the project root, using the full path to the workbook:

```bash
python scripts/import_vle_accounts.py "/absolute/path/to/PMIS_V2_VLE_Credentials_and_Master.xlsx"
```

The local SQLite database path is relative to the process working directory. The importer and API must use the same database location. Before importing, confirm the database URL/configuration in `backend/db.py` and run both processes consistently.

## GitHub

Commit source code only. Do not commit credential workbooks, passwords, `.env` files, databases, candidate records, or uploaded data.

```bash
git init
git branch -M main
git remote add origin https://github.com/BytesofSurajm/pmis-v2.git
git add .
git status
git commit -m "Initial PMIS V2 project setup"
git push -u origin main
```

If the remote already exists:

```bash
git remote set-url origin https://github.com/BytesofSurajm/pmis-v2.git
```
