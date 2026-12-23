import os, secrets, time
from collections import defaultdict
from fastapi import FastAPI, HTTPException, UploadFile, File, Depends, Header
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import select, func
from sqlalchemy.orm import joinedload
from db import (init_db, SessionLocal, User, VLE, Candidate, Application, StatusHistory,
                ImportBatch, AuditLog, STAGES)
from security import hash_password, verify_password, issue_token, current_user, admin_only
from importer import parse_xlsx, parse_csv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
app = FastAPI(title="PMIS V2", version="2.0.0")
init_db()
_failures = defaultdict(list)

class LoginBody(BaseModel):
    user_id: str | None = None
    password: str | None = None
    vle_id: str | None = None  # V1 UI compatibility
    pin: str | None = None    # V1 UI compatibility
class StatusBody(BaseModel): status: str; note: str | None = None
class UserBody(BaseModel): user_id: str; password: str = Field(min_length=8); role: str; vle_id: str | None = None

@app.post('/api/login')
def login(body: LoginBody):
    uid = (body.user_id or body.vle_id or "").strip().upper()
    password = body.password if body.password is not None else (body.pin or "")
    if not uid or not password: raise HTTPException(422, "User ID and password are required.")
    now = time.time()
    _failures[uid] = [x for x in _failures[uid] if x > now - 900]
    if len(_failures[uid]) >= 5: raise HTTPException(429, "Too many attempts. Try again in 15 minutes.")
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.user_id == uid))
        if not user or not user.active or not verify_password(password, user.password_hash):
            _failures[uid].append(now); raise HTTPException(401, "User ID or password is incorrect.")
        _failures.pop(uid, None)
        return {"token": issue_token(user), "user_id": user.user_id, "vle_id": user.vle_id or user.user_id, "role": user.role}

@app.get('/api/dashboard')
def dashboard(vle: str | None = None, user=Depends(current_user)):
    # Admin can inspect a selected VLE; VLE target is always derived from the session.
    target = (vle or '').upper() if user['role'] == 'admin' else user['vle_id']
    if not target: raise HTTPException(400, "Choose a VLE.")
    with SessionLocal() as db:
        v = db.get(VLE, target)
        if not v: raise HTTPException(404, "VLE not found.")
        applications = db.scalars(
            select(Application)
            .options(joinedload(Application.candidate))
            .where(Application.vle_id == target)
        ).all()
        apps = []
        for a in applications:
            c = a.candidate
            apps.append({
                "candidate_id": c.candidate_id,
                "candidate_name": c.candidate_name,
                "internship_id": a.internship_id,
                "company_name": a.company_name,
                "status": a.status,
                "source_status": a.source_status,
                "vle_id": a.vle_id,
                "vle_location": v.state,
                "vle_district": v.district,
                "project_code": c.project_code,
            })
        return {"vle":{"vle_id":v.vle_id,"location":v.state,"district":v.district},"stages":STAGES,"applications":apps}

@app.get('/api/admin/overview')
def overview(user=Depends(admin_only)):
    with SessionLocal() as db:
        applications = db.scalars(
            select(Application).options(joinedload(Application.candidate))
        ).all()
        vle_ids = {a.vle_id for a in applications if a.vle_id}
        vles = {
            v.vle_id: v
            for v in db.scalars(select(VLE).where(VLE.vle_id.in_(vle_ids))).all()
        } if vle_ids else {}
        apps = []
        for a in applications:
            c = a.candidate
            v = vles.get(a.vle_id)
            apps.append({
                "candidate_id": c.candidate_id,
                "candidate_name": c.candidate_name,
                "internship_id": a.internship_id,
                "company_name": a.company_name,
                "status": a.status,
                "source_status": a.source_status,
                "vle_id": a.vle_id,
                "vle_location": v.state if v else None,
                "vle_district": v.district if v else None,
                "project_code": c.project_code,
            })
        return {"stages":STAGES,"applications":apps}

@app.post('/api/admin/applications/{internship_id}/status')
def update_status(internship_id: str, body: StatusBody, user=Depends(admin_only)):
    if body.status not in STAGES: raise HTTPException(422, "Invalid internship stage.")
    with SessionLocal.begin() as db:
        matches = db.scalars(
            select(Application).where(Application.internship_id == internship_id)
        ).all()
        if not matches:
            raise HTTPException(404, "Internship application not found.")
        if len(matches) > 1:
            raise HTTPException(
                409,
                "Multiple candidates share this internship ID. A candidate-specific application ID is required."
            )
        app_row = matches[0]
        old = app_row.status; app_row.status = body.status
        db.add(StatusHistory(application_id=app_row.id, old_status=old, new_status=body.status, changed_by=user['user_id'], note=body.note))
        db.add(AuditLog(actor=user['user_id'], action="application.status.updated", entity_type="application", entity_id=internship_id, details=f"{old} -> {body.status}"))
    return {"ok":True,"internship_id":internship_id,"status":body.status}

@app.post('/api/admin/users')
def create_user(body: UserBody, user=Depends(admin_only)):
    uid=body.user_id.strip().upper()
    if body.role not in ('admin','vle'): raise HTTPException(422,"Role must be admin or vle.")
    if body.role == 'vle' and not body.vle_id: raise HTTPException(422,"VLE account must be linked to a VLE ID.")
    with SessionLocal.begin() as db:
        if db.scalar(select(User).where(User.user_id == uid)): raise HTTPException(409,"User already exists.")
        if body.role == 'vle' and not db.get(VLE,body.vle_id): raise HTTPException(404,"VLE does not exist. Import or create the VLE first.")
        db.add(User(user_id=uid,password_hash=hash_password(body.password),role=body.role,vle_id=body.vle_id if body.role=='vle' else None))
        db.add(AuditLog(actor=user['user_id'],action="user.created",entity_type="user",entity_id=uid))
    return {"ok":True,"user_id":uid,"role":body.role}

def parse_upload(data, filename):
    name = (filename or "").lower()
    if name.endswith(".csv"):
        return parse_csv(data)
    if name.endswith((".xlsx", ".xlsm")):
        return parse_xlsx(data)
    raise HTTPException(415, "Upload a .csv, .xlsx, or .xlsm file.")


@app.post('/api/admin/import/preview')
async def import_preview(file: UploadFile=File(...), user=Depends(admin_only)):
    if not (file.filename or '').lower().endswith(('.csv','.xlsx','.xlsm')): raise HTTPException(415,"Upload a .csv, .xlsx, or .xlsm file.")
    data=await file.read()
    if len(data)>10*1024*1024: raise HTTPException(413,"Maximum upload size is 10 MB.")
    try: rows, errors, warnings=parse_upload(data, file.filename)
    except ValueError as e: raise HTTPException(400,str(e))
    return {"filename":file.filename,"rows":len(rows),"candidates":len({r['candidate_id'] for r in rows}),"errors":errors,"warnings":warnings,
            "preview":rows[:10],"valid":not errors}

@app.post('/api/admin/import/commit')
async def import_commit(file: UploadFile=File(...), user=Depends(admin_only)):
    data=await file.read()
    if len(data)>10*1024*1024: raise HTTPException(413,"Maximum upload size is 10 MB.")
    try: rows, errors, warnings=parse_upload(data, file.filename)
    except ValueError as e: raise HTTPException(400,str(e))
    if errors: raise HTTPException(422,detail={"message":"Import validation failed; no data changed.","errors":errors})
    changed=0
    with SessionLocal.begin() as db:
        # Merge by internship ID + candidate ID.
        for r in rows:
            vle_id=r['vle_id']; state=r.get('state') or None; district=r.get('district') or None
            v=db.get(VLE,vle_id)
            if not v: v=VLE(vle_id=vle_id,state=state,district=district); db.add(v)
            else: v.state=state or v.state; v.district=district or v.district
            c=db.get(Candidate,r['candidate_id'])
            if not c: c=Candidate(candidate_id=r['candidate_id'],candidate_name=r['candidate_name'],vle_id=vle_id,project_code=r.get('project_code') or None); db.add(c)
            else: c.candidate_name=r['candidate_name']; c.project_code=r.get('project_code') or c.project_code
            db.flush()
            a=db.scalar(select(Application).where(
                Application.internship_id == r['internship_id'],
                Application.candidate_id == r['candidate_id']
            ))
            if a:
                a.company_name=r.get('company_name') or a.company_name; a.status=r['status']; a.vle_id=r['vle_id']; a.source_status=r.get('source_status')
            else: db.add(Application(internship_id=r['internship_id'],candidate_id=r['candidate_id'],vle_id=r['vle_id'],company_name=r.get('company_name') or None,status=r['status'],source_status=r.get('source_status')))
            changed+=1
        db.add(ImportBatch(filename=file.filename or 'upload.xlsx',mode='merge',rows_read=len(rows),rows_changed=changed,imported_by=user['user_id']))
        db.add(AuditLog(actor=user['user_id'],action="applications.import.merge",entity_type="import",entity_id="pending",details=f"{changed} rows"))
    return {"ok":True,"mode":"merge","rows_read":len(rows),"rows_changed":changed,"candidates":len({r['candidate_id'] for r in rows}),"warnings":warnings}


@app.post('/api/admin/import')
async def legacy_import(file: UploadFile=File(...), user=Depends(admin_only)):
    # Compatibility route for the unchanged V1 frontend. Still validates and merges; never replaces.
    data=await file.read()
    if len(data)>10*1024*1024: raise HTTPException(413,"Maximum upload size is 10 MB.")
    try: rows, errors, warnings=parse_upload(data, file.filename)
    except ValueError as e: raise HTTPException(400,str(e))
    if errors: raise HTTPException(422,detail={"message":"Import validation failed; no data changed.","errors":errors})
    changed=0
    with SessionLocal.begin() as db:
        for r in rows:
            v=db.get(VLE,r['vle_id'])
            if not v: v=VLE(vle_id=r['vle_id'],state=r.get('state') or None,district=r.get('district') or None); db.add(v)
            else: v.state=r.get('state') or v.state; v.district=r.get('district') or v.district
            c=db.get(Candidate,r['candidate_id'])
            if not c: c=Candidate(candidate_id=r['candidate_id'],candidate_name=r['candidate_name'],vle_id=r['vle_id'],project_code=r.get('project_code') or None); db.add(c)
            else: c.candidate_name=r['candidate_name']; c.project_code=r.get('project_code') or c.project_code
            db.flush()
            a=db.scalar(select(Application).where(
                Application.internship_id == r['internship_id'],
                Application.candidate_id == r['candidate_id']
            ))
            if a:
                a.company_name=r.get('company_name') or a.company_name; a.status=r['status']; a.vle_id=r['vle_id']; a.source_status=r.get('source_status')
            else: db.add(Application(internship_id=r['internship_id'],candidate_id=r['candidate_id'],vle_id=r['vle_id'],company_name=r.get('company_name') or None,status=r['status'],source_status=r.get('source_status')))
            changed+=1
        db.add(ImportBatch(filename=file.filename or 'upload.xlsx',mode='merge',rows_read=len(rows),rows_changed=changed,imported_by=user['user_id']))
        db.add(AuditLog(actor=user['user_id'],action="applications.import.merge",entity_type="import",entity_id="pending",details=f"{changed} rows"))
    return {"rows":changed,"candidates":len({r['candidate_id'] for r in rows}),"vles":len({r['vle_id'] for r in rows}),"warnings":warnings}

@app.post('/api/bootstrap/admin')
def bootstrap_admin(body: UserBody, bootstrap_key: str):
    expected=os.environ.get('PMIS_BOOTSTRAP_KEY','')
    if not expected or not secrets.compare_digest(bootstrap_key,expected): raise HTTPException(403,"Invalid bootstrap key.")
    if body.role != 'admin': raise HTTPException(422,"Bootstrap can create only an admin account.")
    with SessionLocal.begin() as db:
        if db.scalar(select(User).where(User.role=='admin')): raise HTTPException(409,"An admin account already exists; bootstrap is closed.")
        uid=body.user_id.strip().upper()
        if db.scalar(select(User).where(User.user_id == uid)): raise HTTPException(409,"User ID already exists.")
        db.add(User(user_id=uid,password_hash=hash_password(body.password),role='admin',vle_id=None))
    return {"ok":True,"user_id":uid,"message":"Admin created. Remove PMIS_BOOTSTRAP_KEY from the environment now."}

@app.get('/api/health')
def health():
    with SessionLocal() as db:
        return {"ok":True,"candidates":db.scalar(select(func.count()).select_from(Candidate)),"applications":db.scalar(select(func.count()).select_from(Application))}

@app.get('/')
def index(): return FileResponse(ROOT/'frontend'/'index.html')
app.mount('/static',StaticFiles(directory=ROOT/'frontend'),name='static')


class AdminResetBody(BaseModel):
    user_id: str | None = None
    password: str = Field(min_length=12)

@app.post('/api/bootstrap/reset-admin')
def reset_admin(body: AdminResetBody, reset_key: str = Header(..., alias='X-PMIS-Admin-Reset-Key')):
    expected = os.environ.get('PMIS_ADMIN_RESET_KEY', '')
    if not expected or not secrets.compare_digest(reset_key, expected):
        raise HTTPException(403, "Invalid reset key.")

    with SessionLocal.begin() as db:
        admins = list(db.scalars(select(User).where(User.role == 'admin')).all())
        if body.user_id:
            uid = body.user_id.strip().upper()
            admin = next((a for a in admins if a.user_id == uid), None)
        elif len(admins) == 1:
            admin = admins[0]
            uid = admin.user_id
        elif len(admins) == 0:
            raise HTTPException(404, "No Admin account found.")
        else:
            raise HTTPException(409, "Multiple Admin accounts exist. Admin username is required.")

        if not admin:
            raise HTTPException(404, "Admin account not found.")
        admin.password_hash = hash_password(body.password)
        db.add(AuditLog(actor="system", action="admin.password.reset",
                        entity_type="user", entity_id=uid))

    return {"ok": True, "user_id": uid, "message": "Admin password reset successfully."}
