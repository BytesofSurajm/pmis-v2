import os
from datetime import datetime
from sqlalchemy import (create_engine, String, Integer, DateTime, ForeignKey, Index, Text, func, inspect, text)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

# Local development uses SQLite. Production can use PostgreSQL via DATABASE_URL.
DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///./data/pmis.db")
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+psycopg://", 1)
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)
elif DATABASE_URL.startswith("postgres\\://"):
    DATABASE_URL = DATABASE_URL.replace("postgres\\://", "postgresql+psycopg://", 1)

if DATABASE_URL.startswith("sqlite"):
    os.makedirs("data", exist_ok=True)
    engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
else:
    engine = create_engine(DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

class Base(DeclarativeBase): pass

STAGES = ["Applied", "Selected", "Rejected"]

ALIASES = {
    "applied": "Applied",
    "applied by candidate": "Applied",
    "waitlisted by hr": "Applied",

    "shortlisted": "Selected",
    "short listed": "Selected",
    "selected": "Selected",
    "selected by hr": "Selected",
    "offer letter received": "Selected",
    "offer letter accepted": "Selected",
    "accepted": "Selected",
    "joining verified": "Selected",
    "joined": "Selected",

    "rejected": "Rejected",
    "rejected by hr": "Rejected",
    "offer rejected by candidate": "Rejected",
    "not considered": "Rejected",
    "not considered by company": "Rejected",
    "offer lapsed": "Rejected",
}

def normalise_status(value):
    v = " ".join(str(value or "").split())
    return ALIASES.get(v.casefold())


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(10))
    vle_id: Mapped[str | None] = mapped_column(ForeignKey("vles.vle_id"), nullable=True)
    active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

class VLE(Base):
    __tablename__ = "vles"
    vle_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    state: Mapped[str | None] = mapped_column(String(100))
    district: Mapped[str | None] = mapped_column(String(100))
    candidates: Mapped[list["Candidate"]] = relationship(back_populates="vle")

class Candidate(Base):
    __tablename__ = "candidates"
    candidate_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    candidate_name: Mapped[str] = mapped_column(String(200))
    vle_id: Mapped[str] = mapped_column(ForeignKey("vles.vle_id"), index=True)
    project_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
    vle: Mapped[VLE] = relationship(back_populates="candidates")
    applications: Mapped[list["Application"]] = relationship(back_populates="candidate", cascade="all, delete-orphan")

class Application(Base):
    __tablename__ = "applications"
    id: Mapped[int] = mapped_column(primary_key=True)
    internship_id: Mapped[str] = mapped_column(String(100), index=True)
    candidate_id: Mapped[str] = mapped_column(ForeignKey("candidates.candidate_id"), index=True)
    vle_id: Mapped[str | None] = mapped_column(ForeignKey("vles.vle_id"), index=True, nullable=True)
    company_name: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(50))
    source_status: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
    candidate: Mapped[Candidate] = relationship(back_populates="applications")

class StatusHistory(Base):
    __tablename__ = "application_status_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id"), index=True)
    old_status: Mapped[str | None] = mapped_column(String(50))
    new_status: Mapped[str] = mapped_column(String(50))
    changed_by: Mapped[str] = mapped_column(String(80))
    changed_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    note: Mapped[str | None] = mapped_column(Text)

class ImportBatch(Base):
    __tablename__ = "import_batches"
    id: Mapped[int] = mapped_column(primary_key=True)
    filename: Mapped[str] = mapped_column(String(255))
    mode: Mapped[str] = mapped_column(String(20))
    rows_read: Mapped[int] = mapped_column(Integer)
    rows_changed: Mapped[int] = mapped_column(Integer)
    imported_by: Mapped[str] = mapped_column(String(80))
    imported_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    actor: Mapped[str] = mapped_column(String(80))
    action: Mapped[str] = mapped_column(String(100))
    entity_type: Mapped[str] = mapped_column(String(80))
    entity_id: Mapped[str] = mapped_column(String(120))
    details: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

Index("ix_candidates_vle_candidate", Candidate.vle_id, Candidate.candidate_id)
Index("uq_applications_internship_candidate", Application.internship_id, Application.candidate_id, unique=True)

def init_db():
    Base.metadata.create_all(engine)

    # Add source_status to existing databases (SQLite and PostgreSQL).
    columns = {col["name"] for col in inspect(engine).get_columns("applications")}
    if "source_status" not in columns:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE applications ADD COLUMN source_status VARCHAR(100)"))

    # Add application-level VLE assignment and backfill existing records.
    columns = {col["name"] for col in inspect(engine).get_columns("applications")}
    if "vle_id" not in columns:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE applications ADD COLUMN vle_id VARCHAR(80)"))

    with engine.begin() as conn:
        conn.execute(text("""
            UPDATE applications
            SET vle_id = (
                SELECT candidates.vle_id
                FROM candidates
                WHERE candidates.candidate_id = applications.candidate_id
            )
            WHERE vle_id IS NULL
        """))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_applications_vle_id ON applications (vle_id)"
        ))

    # Support multiple candidates sharing one internship ID.
    inspector = inspect(engine)
    old_index_name = "ix_applications_internship_id"

    # PostgreSQL may implement the old uniqueness rule as a constraint.
    unique_constraints = inspector.get_unique_constraints("applications")
    old_constraint = next(
        (
            item for item in unique_constraints
            if item.get("column_names") == ["internship_id"]
        ),
        None,
    )

    with engine.begin() as conn:
        if old_constraint and engine.dialect.name == "postgresql":
            preparer = engine.dialect.identifier_preparer
            constraint_name = preparer.quote(old_constraint["name"])
            conn.execute(text(
                f"ALTER TABLE applications DROP CONSTRAINT {constraint_name}"
            ))
        else:
            indexes = inspector.get_indexes("applications")
            old_unique = next(
                (
                    idx for idx in indexes
                    if idx["name"] == old_index_name and idx.get("unique")
                ),
                None,
            )
            if old_unique:
                conn.execute(text(
                    "DROP INDEX IF EXISTS ix_applications_internship_id"
                ))

        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_applications_internship_id "
            "ON applications (internship_id)"
        ))
        conn.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS "
            "uq_applications_internship_candidate "
            "ON applications (internship_id, candidate_id)"
        ))

    # Lightweight SQLite migration for existing local V2 databases.
    if engine.dialect.name == "sqlite":
        columns = {col["name"] for col in inspect(engine).get_columns("vles")}
        if "name" not in columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE vles ADD COLUMN name VARCHAR(200)"))
