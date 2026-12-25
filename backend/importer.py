import io
import csv
from openpyxl import load_workbook
from db import normalise_status


ALIASES = {
    "candidate id": "candidate_id",
    "candidate name": "candidate_name",
    "name": "candidate_name",
    "internship id": "internship_id",
    "company name": "company_name",
    "application status": "status",
    "status": "status",
    "vle id": "vle_id",
    "vle location": "state",
    "vle state": "state",
    "state": "state",
    "state ut": "state",
    "vle district": "district",
    "district": "district",
    "project code": "project_code",
    "csc project code": "project_code",
}

REQUIRED = {
    "candidate_id",
    "candidate_name",
    "internship_id",
    "status",
    "vle_id",
}

NON_STAGE_STATUSES = {
    "not considered": "Not Considered",
    "not considered by company": "Not Considered by Company",
    "offer rejected by candidate": "Rejected",
    "rejected by hr": "Rejected",
}


def clean(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def normalise_header(value):
    return " ".join(
        clean(value).casefold().replace("_", " ").replace("-", " ").split()
    ).strip(" .:")


def parse_table(table):
    rows = []
    errors = []
    warnings = []

    for row_no, header in enumerate(table, start=1):
        names = [normalise_header(x) for x in header]

        if "candidate id" not in names:
            continue

        idx = {}
        for i, name in enumerate(names):
            if name in ALIASES and ALIASES[name] not in idx:
                idx[ALIASES[name]] = i

        missing = REQUIRED - idx.keys()
        if missing:
            raise ValueError(
                "Missing required columns: " + ", ".join(sorted(missing))
            )

        for line, values in enumerate(table, start=row_no + 1):
            rec = {
                key: clean(values[i] if i < len(values) else None)
                for key, i in idx.items()
            }

            if not rec.get("candidate_id"):
                continue

            rec["vle_id"] = rec["vle_id"].upper()

            # Preserve the original status exactly as supplied (trimmed).
            source_status = rec["status"]
            rec["source_status"] = source_status

            stage = normalise_status(source_status)

            if source_status.casefold() == "applied by candidate":
                stage = "Applied"

            if stage:
                rec["status"] = stage
            elif source_status.casefold() in NON_STAGE_STATUSES:
                rec["status"] = NON_STAGE_STATUSES[source_status.casefold()]
            else:
                errors.append(
                    f"Row {line}: unknown status '{source_status}'"
                )

            if not rec.get("internship_id"):
                errors.append(f"Row {line}: Internship ID is blank")

            rows.append(rec)

        seen = set()
        for rec in rows:
            key = (rec["internship_id"], rec["candidate_id"])
            if key in seen:
                errors.append(
                    f"Duplicate application: internship {key[0]} "
                    f"and candidate {key[1]}"
                )
            seen.add(key)

        return rows, errors, warnings

    raise ValueError("Could not find a header row containing Candidate Id.")


def parse_xlsx(data: bytes):
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        ws = wb["Applications"] if "Applications" in wb.sheetnames else wb.active
        return parse_table(ws.iter_rows(values_only=True))
    finally:
        wb.close()


def parse_csv(data: bytes):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")

    table = csv.reader(io.StringIO(text))
    return parse_table(table)
