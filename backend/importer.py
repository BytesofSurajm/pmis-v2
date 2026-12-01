import io
from openpyxl import load_workbook
from db import normalise_status

ALIASES = {
 "candidate id":"candidate_id", "candidate name":"candidate_name", "internship id":"internship_id",
 "company name":"company_name", "application status":"status", "status":"status",
 "vle id":"vle_id", "vle location":"state", "vle state":"state", "state":"state",
 "vle district":"district", "district":"district", "project code":"project_code",
 "csc project code":"project_code"
}
REQUIRED = {"candidate_id", "candidate_name", "internship_id", "status", "vle_id"}

def clean(v):
    if v is None: return ""
    if isinstance(v, float) and v.is_integer(): v = int(v)
    return str(v).strip()

def parse_xlsx(data: bytes):
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    ws = wb["Applications"] if "Applications" in wb.sheetnames else wb.active
    iterator = ws.iter_rows(values_only=True)
    for row_no, header in enumerate(iterator, start=1):
        names = [clean(x).casefold() for x in header]
        if "candidate id" not in names: continue
        idx = {}
        for i, name in enumerate(names):
            if name in ALIASES and ALIASES[name] not in idx: idx[ALIASES[name]] = i
        missing = REQUIRED - idx.keys()
        if missing: raise ValueError("Missing required columns: " + ", ".join(sorted(missing)))
        rows, errors, warnings = [], [], []
        for line, values in enumerate(iterator, start=row_no + 1):
            rec = {k: clean(values[i] if i < len(values) else None) for k, i in idx.items()}
            if not rec.get("candidate_id"): continue
            rec["vle_id"] = rec["vle_id"].upper()
            stage = normalise_status(rec.get("status"))
            if not stage: errors.append(f"Row {line}: unknown status '{rec.get('status')}'")
            else: rec["status"] = stage
            if not rec.get("internship_id"): errors.append(f"Row {line}: Internship ID is blank")
            rows.append(rec)
        seen = set()
        for rec in rows:
            key = rec["internship_id"]
            if key in seen: errors.append(f"Duplicate Internship ID: {key}")
            seen.add(key)
        # A candidate must have one VLE across all rows in this file.
        owners = {}
        for rec in rows:
            old = owners.setdefault(rec["candidate_id"], rec["vle_id"])
            if old != rec["vle_id"]: errors.append(f"Candidate {rec['candidate_id']} is assigned to multiple VLEs")
        wb.close()
        return rows, errors, warnings
    raise ValueError("Could not find a header row containing Candidate Id.")
