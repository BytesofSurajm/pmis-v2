import os, secrets
from datetime import datetime, timedelta, timezone
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from pwdlib import PasswordHash
from fastapi import Header, HTTPException, Depends
from sqlalchemy import select
from db import SessionLocal, User

SECRET = os.environ.get("PMIS_SECRET")
if not SECRET or len(SECRET) < 32:
    raise RuntimeError("Set PMIS_SECRET to a stable random value of at least 32 characters.")
serializer = URLSafeTimedSerializer(SECRET, salt="pmis-v2-session")
hasher = PasswordHash.recommended()

def hash_password(password: str) -> str: return hasher.hash(password)
def verify_password(password: str, hashed: str) -> bool:
    try: return hasher.verify(password, hashed)
    except Exception: return False

def issue_token(user: User):
    return serializer.dumps({"sub": user.user_id, "role": user.role, "vle_id": user.vle_id})

def current_user(authorization: str = Header(default="")):
    if not authorization.startswith("Bearer "): raise HTTPException(401, "Please log in again.")
    try: claims = serializer.loads(authorization[7:], max_age=8 * 3600)
    except (BadSignature, SignatureExpired): raise HTTPException(401, "Session expired. Please log in again.")
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.user_id == claims["sub"], User.active.is_(True)))
        if not user: raise HTTPException(401, "Account is inactive or unavailable.")
        return {"user_id": user.user_id, "role": user.role, "vle_id": user.vle_id}

def admin_only(user=Depends(current_user)):
    if user["role"] != "admin": raise HTTPException(403, "Admin access required.")
    return user
