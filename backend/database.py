import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, List, Optional

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR") or os.environ.get("PERSISTENT_STORAGE_DIR") or (BASE_DIR / "outputs"))
DB_PATH = DATA_DIR / "analysis_history.db"


def get_connection() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS analyses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                filename TEXT NOT NULL,
                duration_seconds REAL NOT NULL,
                prediction TEXT NOT NULL,
                cn_score REAL NOT NULL,
                ad_score REAL NOT NULL,
                quality_status TEXT NOT NULL,
                notes TEXT DEFAULT '',
                feedback TEXT DEFAULT '',
                features_json TEXT DEFAULT '{}',
                speech_visuals_json TEXT DEFAULT '{}',
                created_at TEXT NOT NULL,
                device_type TEXT DEFAULT 'Unspecified',
                environment TEXT DEFAULT 'Unspecified',
                passage_task TEXT DEFAULT 'Unspecified',
                patient_id TEXT DEFAULT NULL,
                session_metadata_json TEXT DEFAULT '{}'
            )
        """)

        # Safe migration for existing databases: check and add missing columns
        cursor.execute("PRAGMA table_info(analyses)")
        existing_cols = {row["name"] for row in cursor.fetchall()}
        migration_cols = {
            "device_type": "TEXT DEFAULT 'Unspecified'",
            "environment": "TEXT DEFAULT 'Unspecified'",
            "passage_task": "TEXT DEFAULT 'Unspecified'",
            "patient_id": "TEXT DEFAULT NULL",
            "session_metadata_json": "TEXT DEFAULT '{}'"
        }
        for col_name, col_def in migration_cols.items():
            if col_name not in existing_cols:
                cursor.execute(f"ALTER TABLE analyses ADD COLUMN {col_name} {col_def}")

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)

        # Users table (Phase 2: Authentication & RBAC)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                email TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL,
                is_active INTEGER DEFAULT 1,
                created_at TEXT NOT NULL
            )
        """)

        # Patient profiles
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS patient_profiles (
                patient_id TEXT PRIMARY KEY,
                user_id INTEGER UNIQUE NOT NULL,
                full_name TEXT NOT NULL,
                dob TEXT DEFAULT '',
                gender TEXT DEFAULT '',
                contact_phone TEXT DEFAULT '',
                emergency_contact TEXT DEFAULT '',
                medical_notes TEXT DEFAULT '',
                preferred_language TEXT DEFAULT 'English',
                consent_to_processing INTEGER DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
        """)

        # Safe migration for patient_profiles
        cursor.execute("PRAGMA table_info(patient_profiles)")
        p_cols = {row["name"] for row in cursor.fetchall()}
        p_migrations = {
            "preferred_language": "TEXT DEFAULT 'English'",
            "consent_to_processing": "INTEGER DEFAULT 1"
        }
        for cname, cdef in p_migrations.items():
            if cname not in p_cols:
                cursor.execute(f"ALTER TABLE patient_profiles ADD COLUMN {cname} {cdef}")

        # Doctor profiles
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS doctor_profiles (
                doctor_id TEXT PRIMARY KEY,
                user_id INTEGER UNIQUE NOT NULL,
                full_name TEXT NOT NULL,
                license_number TEXT NOT NULL,
                specialization TEXT DEFAULT 'Neurology / Cognitive Assessment',
                hospital_clinic TEXT DEFAULT '',
                contact_phone TEXT DEFAULT '',
                years_of_experience INTEGER DEFAULT 0,
                is_verified INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
        """)

        # Safe migration for doctor_profiles
        cursor.execute("PRAGMA table_info(doctor_profiles)")
        d_cols = {row["name"] for row in cursor.fetchall()}
        d_migrations = {
            "contact_phone": "TEXT DEFAULT ''",
            "years_of_experience": "INTEGER DEFAULT 0"
        }
        for cname, cdef in d_migrations.items():
            if cname not in d_cols:
                cursor.execute(f"ALTER TABLE doctor_profiles ADD COLUMN {cname} {cdef}")

        # Patient-Controlled Doctor Access Grants & Revocations
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS doctor_patient_access (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                patient_id TEXT NOT NULL,
                doctor_id TEXT NOT NULL,
                status TEXT NOT NULL, -- 'granted', 'revoked'
                granted_at TEXT NOT NULL,
                revoked_at TEXT DEFAULT NULL,
                notes TEXT DEFAULT '',
                UNIQUE(patient_id, doctor_id)
            )
        """)

        # Patient Medical Documents Table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS patient_documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                patient_id TEXT NOT NULL,
                filename TEXT NOT NULL,
                original_name TEXT NOT NULL,
                document_type TEXT NOT NULL DEFAULT 'Medical Document',
                description TEXT DEFAULT '',
                file_size INTEGER NOT NULL,
                mime_type TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (patient_id) REFERENCES patient_profiles(patient_id) ON DELETE CASCADE
            )
        """)

        # Doctor Clinical Reviews Table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS doctor_reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                analysis_id INTEGER NOT NULL,
                patient_id TEXT NOT NULL,
                doctor_id TEXT NOT NULL,
                doctor_name TEXT NOT NULL,
                clinical_notes TEXT NOT NULL,
                recommendations TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (analysis_id) REFERENCES analyses(id) ON DELETE CASCADE
            )
        """)
        # Default settings if not already set
        defaults = {
            "retention_days": "30",
            "save_audio_recordings": "false",
            "dark_theme": "true",
            "font_size": "medium"
        }
        for k, v in defaults.items():
            cursor.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v))
        conn.commit()


def save_analysis(
    filename: str,
    duration_seconds: float,
    prediction: str,
    cn_score: float,
    ad_score: float,
    quality_status: str,
    features_dict: Optional[Dict[str, Any]] = None,
    visuals_dict: Optional[Dict[str, Any]] = None,
    device_type: str = "Unspecified",
    environment: str = "Unspecified",
    passage_task: str = "Unspecified",
    patient_id: Optional[str] = None,
    notes: str = "",
    session_metadata: Optional[Dict[str, Any]] = None
) -> int:
    init_db()
    now_str = datetime.now().isoformat()
    features_str = json.dumps(features_dict or {})
    visuals_str = json.dumps(visuals_dict or {})
    session_metadata_str = json.dumps(session_metadata or {})

    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO analyses (
                filename, duration_seconds, prediction, cn_score, ad_score,
                quality_status, features_json, speech_visuals_json, created_at,
                device_type, environment, passage_task, patient_id, notes, session_metadata_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            filename, duration_seconds, prediction, cn_score, ad_score,
            quality_status, features_str, visuals_str, now_str,
            device_type, environment, passage_task, patient_id, notes, session_metadata_str
        ))
        conn.commit()
        return cursor.lastrowid


def get_analyses(
    search: str = "",
    sort_by: str = "date_desc",
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    patient_id: Optional[str] = None
) -> List[Dict[str, Any]]:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        query = ("SELECT id, filename, duration_seconds, prediction, cn_score, ad_score, "
                 "quality_status, notes, feedback, created_at, device_type, environment, "
                 "passage_task, patient_id, session_metadata_json FROM analyses WHERE 1=1")
        params = []

        if patient_id is not None:
            if patient_id == "legacy":
                query += " AND patient_id IS NULL"
            else:
                query += " AND patient_id = ?"
                params.append(patient_id)

        if search:
            query += " AND (filename LIKE ? OR notes LIKE ? OR passage_task LIKE ? OR environment LIKE ?)"
            params.extend([f"%{search}%", f"%{search}%", f"%{search}%", f"%{search}%"])

        if date_from:
            query += " AND created_at >= ?"
            params.append(date_from)

        if date_to:
            query += " AND created_at <= ?"
            params.append(date_to)

        if sort_by == "date_asc":
            query += " ORDER BY created_at ASC"
        elif sort_by == "score_desc":
            query += " ORDER BY ad_score DESC"
        elif sort_by == "score_asc":
            query += " ORDER BY ad_score ASC"
        elif sort_by == "filename_asc":
            query += " ORDER BY filename ASC"
        else:
            query += " ORDER BY created_at DESC"

        cursor.execute(query, params)
        rows = cursor.fetchall()
        return [dict(row) for row in rows]


def get_analysis_by_id(analysis_id: int) -> Optional[Dict[str, Any]]:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM analyses WHERE id = ?", (analysis_id,))
        row = cursor.fetchone()
        if not row:
            return None
        res = dict(row)
        res["features"] = json.loads(res.get("features_json") or "{}")
        res["speech_visuals"] = json.loads(res.get("speech_visuals_json") or "{}")
        res["session_metadata"] = json.loads(res.get("session_metadata_json") or "{}")
        return res


def delete_analysis(analysis_id: int) -> bool:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM analyses WHERE id = ?", (analysis_id,))
        conn.commit()
        return cursor.rowcount > 0


def clear_all_analyses() -> int:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM analyses")
        conn.commit()
        return cursor.rowcount


def update_notes(analysis_id: int, notes: str, feedback: str = "") -> bool:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE analyses
            SET notes = ?, feedback = ?
            WHERE id = ?
        """, (notes, feedback, analysis_id))
        conn.commit()
        return cursor.rowcount > 0


def get_settings() -> Dict[str, str]:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT key, value FROM settings")
        rows = cursor.fetchall()
        return {row["key"]: row["value"] for row in rows}


def update_settings(settings: Dict[str, str]) -> Dict[str, str]:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        for k, v in settings.items():
            cursor.execute("""
                INSERT INTO settings (key, value)
                VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """, (str(k), str(v)))
        conn.commit()
    return get_settings()


# ---------------------------------------------------------------------------
# Phase 2: Users, Profiles & Role-Based Access Control Functions
# ---------------------------------------------------------------------------
import secrets


def generate_unique_id(prefix: str) -> str:
    """Generate a clean research ID like PAT-8A4F1C or DOC-3B9D2E."""
    token = secrets.token_hex(4).upper()
    return f"{prefix}-{token}"


def create_user(username: str, email: str, password_hash: str, role: str) -> int:
    init_db()
    now_str = datetime.now().isoformat()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO users (username, email, password_hash, role, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (username.strip().lower(), email.strip().lower(), password_hash, role, now_str))
        conn.commit()
        return cursor.lastrowid


def get_user_by_username(username: str) -> Optional[Dict[str, Any]]:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM users WHERE username = ?", (username.strip().lower(),))
        row = cursor.fetchone()
        return dict(row) if row else None


def get_user_by_email(email: str) -> Optional[Dict[str, Any]]:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM users WHERE email = ?", (email.strip().lower(),))
        row = cursor.fetchone()
        return dict(row) if row else None


def get_user_by_id(user_id: int) -> Optional[Dict[str, Any]]:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM users WHERE id = ?", (user_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


def create_patient_profile(
    user_id: int,
    full_name: str,
    dob: str = "",
    gender: str = "",
    contact_phone: str = "",
    emergency_contact: str = "",
    medical_notes: str = "",
    preferred_language: str = "English",
    consent_to_processing: int = 1
) -> str:
    init_db()
    now_str = datetime.now().isoformat()
    patient_id = generate_unique_id("PAT")
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO patient_profiles (
                patient_id, user_id, full_name, dob, gender,
                contact_phone, emergency_contact, medical_notes,
                preferred_language, consent_to_processing, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            patient_id, user_id, full_name.strip(), dob, gender,
            contact_phone, emergency_contact, medical_notes,
            preferred_language, int(consent_to_processing), now_str, now_str
        ))
        conn.commit()
        return patient_id


def get_patient_profile_by_user_id(user_id: int) -> Optional[Dict[str, Any]]:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM patient_profiles WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


def get_patient_profile_by_patient_id(patient_id: str) -> Optional[Dict[str, Any]]:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM patient_profiles WHERE patient_id = ?", (patient_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


def update_patient_profile(patient_id: str, data: Dict[str, Any]) -> bool:
    init_db()
    now_str = datetime.now().isoformat()
    fields = [
        "full_name", "dob", "gender", "contact_phone", "emergency_contact",
        "medical_notes", "preferred_language", "consent_to_processing"
    ]
    updates = []
    params = []
    for f in fields:
        if f in data:
            updates.append(f"{f} = ?")
            params.append(data[f])
    if not updates:
        return False
    updates.append("updated_at = ?")
    params.append(now_str)
    params.append(patient_id)

    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(f"UPDATE patient_profiles SET {', '.join(updates)} WHERE patient_id = ?", params)
        conn.commit()
        return cursor.rowcount > 0


def create_doctor_profile(
    user_id: int,
    full_name: str,
    license_number: str,
    specialization: str = "Neurology / Cognitive Assessment",
    hospital_clinic: str = "",
    contact_phone: str = "",
    years_of_experience: int = 0
) -> str:
    init_db()
    now_str = datetime.now().isoformat()
    doctor_id = generate_unique_id("DOC")
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO doctor_profiles (
                doctor_id, user_id, full_name, license_number, specialization,
                hospital_clinic, contact_phone, years_of_experience,
                is_verified, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
        """, (
            doctor_id, user_id, full_name.strip(), license_number.strip(),
            specialization.strip(), hospital_clinic.strip(), contact_phone.strip(),
            int(years_of_experience), now_str, now_str
        ))
        conn.commit()
        return doctor_id


def get_doctor_profile_by_user_id(user_id: int) -> Optional[Dict[str, Any]]:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM doctor_profiles WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


def get_doctor_profile_by_doctor_id(doctor_id: str) -> Optional[Dict[str, Any]]:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM doctor_profiles WHERE doctor_id = ?", (doctor_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


def list_doctors() -> List[Dict[str, Any]]:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT d.doctor_id, d.full_name, d.specialization, d.hospital_clinic, d.is_verified, u.email
            FROM doctor_profiles d
            JOIN users u ON d.user_id = u.id
            WHERE u.is_active = 1
            ORDER BY d.full_name ASC
        """)
        rows = cursor.fetchall()
        return [dict(row) for row in rows]


def grant_doctor_access(patient_id: str, doctor_id: str, notes: str = "") -> bool:
    """Grant patient-controlled access to a specific doctor."""
    init_db()
    now_str = datetime.now().isoformat()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO doctor_patient_access (patient_id, doctor_id, status, granted_at, revoked_at, notes)
            VALUES (?, ?, 'granted', ?, NULL, ?)
            ON CONFLICT(patient_id, doctor_id) DO UPDATE SET
                status = 'granted',
                granted_at = excluded.granted_at,
                revoked_at = NULL,
                notes = excluded.notes
        """, (patient_id, doctor_id, now_str, notes))
        conn.commit()
        return True


def revoke_doctor_access(patient_id: str, doctor_id: str) -> bool:
    """Revoke doctor access to patient records."""
    init_db()
    now_str = datetime.now().isoformat()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE doctor_patient_access
            SET status = 'revoked', revoked_at = ?
            WHERE patient_id = ? AND doctor_id = ?
        """, (now_str, patient_id, doctor_id))
        conn.commit()
        return cursor.rowcount > 0


def check_doctor_patient_access(doctor_id: str, patient_id: str) -> bool:
    """Check whether a doctor currently holds an active 'granted' permission from a patient."""
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT status FROM doctor_patient_access
            WHERE doctor_id = ? AND patient_id = ? AND status = 'granted'
        """, (doctor_id, patient_id))
        row = cursor.fetchone()
        return row is not None


def get_patient_access_grants(patient_id: str) -> List[Dict[str, Any]]:
    """List all access grants and statuses for a given patient."""
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT a.id, a.doctor_id, a.status, a.granted_at, a.revoked_at, a.notes,
                   d.full_name as doctor_name, d.specialization, d.hospital_clinic
            FROM doctor_patient_access a
            JOIN doctor_profiles d ON a.doctor_id = d.doctor_id
            WHERE a.patient_id = ?
            ORDER BY a.granted_at DESC
        """, (patient_id,))
        rows = cursor.fetchall()
        return [dict(row) for row in rows]


def get_doctor_authorized_patients(doctor_id: str) -> List[Dict[str, Any]]:
    """List all patients who have granted active access to this doctor."""
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT p.patient_id, p.full_name, p.dob, p.gender, p.medical_notes,
                   a.granted_at, a.notes as grant_notes,
                   (SELECT COUNT(*) FROM analyses WHERE patient_id = p.patient_id) as total_screenings,
                   (SELECT MAX(created_at) FROM analyses WHERE patient_id = p.patient_id) as last_screening_date
            FROM doctor_patient_access a
            JOIN patient_profiles p ON a.patient_id = p.patient_id
            WHERE a.doctor_id = ? AND a.status = 'granted'
            ORDER BY p.full_name ASC
        """, (doctor_id,))
        rows = cursor.fetchall()
        return [dict(row) for row in rows]


def verify_doctor(doctor_id: str) -> bool:
    """Set is_verified = 1 for a doctor. Admin-only operation."""
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE doctor_profiles SET is_verified = 1 WHERE doctor_id = ?",
            (doctor_id,)
        )
        conn.commit()
        return cursor.rowcount > 0


# ---------------------------------------------------------------------------
# Phase 3: Longitudinal Data Functions
# ---------------------------------------------------------------------------

def get_patient_sessions_chronological(patient_id: str) -> List[Dict[str, Any]]:
    """Return all analyses for a patient ordered chronologically (oldest first)."""
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, filename, duration_seconds, prediction, cn_score, ad_score,
                   quality_status, created_at, device_type, environment,
                   passage_task, session_metadata_json, features_json
            FROM analyses
            WHERE patient_id = ?
            ORDER BY created_at ASC
        """, (patient_id,))
        rows = cursor.fetchall()
        result = []
        for row in rows:
            d = dict(row)
            d["features"] = json.loads(d.pop("features_json") or "{}")
            d["session_metadata"] = json.loads(d.pop("session_metadata_json") or "{}")
            result.append(d)
        return result


def get_sessions_by_ids(analysis_ids: List[int], patient_id: str) -> List[Dict[str, Any]]:
    """Return specific sessions by ID, enforcing patient_id ownership."""
    if not analysis_ids:
        return []
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        placeholders = ",".join("?" * len(analysis_ids))
        params = list(analysis_ids) + [patient_id]
        cursor.execute(f"""
            SELECT id, filename, duration_seconds, prediction, cn_score, ad_score,
                   quality_status, created_at, device_type, environment,
                   passage_task, session_metadata_json, features_json
            FROM analyses
            WHERE id IN ({placeholders}) AND patient_id = ?
            ORDER BY created_at ASC
        """, params)
        rows = cursor.fetchall()
        result = []
        for row in rows:
            d = dict(row)
            d["features"] = json.loads(d.pop("features_json") or "{}")
            d["session_metadata"] = json.loads(d.pop("session_metadata_json") or "{}")
            result.append(d)
        return result


# ---------------------------------------------------------------------------
# Patient Medical Documents Functions
# ---------------------------------------------------------------------------

def save_patient_document(
    patient_id: str,
    filename: str,
    original_name: str,
    document_type: str,
    description: str,
    file_size: int,
    mime_type: str
) -> int:
    init_db()
    now_str = datetime.now().isoformat()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO patient_documents (
                patient_id, filename, original_name, document_type,
                description, file_size, mime_type, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            patient_id, filename, original_name, document_type,
            description, file_size, mime_type, now_str
        ))
        conn.commit()
        return cursor.lastrowid


def get_patient_documents(patient_id: str) -> List[Dict[str, Any]]:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM patient_documents WHERE patient_id = ? ORDER BY id DESC",
            (patient_id,)
        )
        return [dict(r) for r in cursor.fetchall()]


def get_patient_document_by_id(doc_id: int) -> Optional[Dict[str, Any]]:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM patient_documents WHERE id = ?", (doc_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


def delete_patient_document(doc_id: int, patient_id: str) -> bool:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM patient_documents WHERE id = ? AND patient_id = ?", (doc_id, patient_id))
        conn.commit()
        return cursor.rowcount > 0


# ---------------------------------------------------------------------------
# Doctor Clinical Reviews Functions
# ---------------------------------------------------------------------------

def save_doctor_review(
    analysis_id: int,
    patient_id: str,
    doctor_id: str,
    doctor_name: str,
    clinical_notes: str,
    recommendations: str
) -> int:
    init_db()
    now_str = datetime.now().isoformat()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id FROM doctor_reviews WHERE analysis_id = ? AND doctor_id = ?",
            (analysis_id, doctor_id)
        )
        existing = cursor.fetchone()
        if existing:
            cursor.execute("""
                UPDATE doctor_reviews
                SET clinical_notes = ?, recommendations = ?, updated_at = ?
                WHERE id = ?
            """, (clinical_notes, recommendations, now_str, existing["id"]))
            conn.commit()
            return existing["id"]
        else:
            cursor.execute("""
                INSERT INTO doctor_reviews (
                    analysis_id, patient_id, doctor_id, doctor_name,
                    clinical_notes, recommendations, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                analysis_id, patient_id, doctor_id, doctor_name,
                clinical_notes, recommendations, now_str, now_str
            ))
            conn.commit()
            return cursor.lastrowid


def get_doctor_reviews_by_analysis(analysis_id: int) -> List[Dict[str, Any]]:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM doctor_reviews WHERE analysis_id = ? ORDER BY id DESC",
            (analysis_id,)
        )
        return [dict(r) for r in cursor.fetchall()]


def get_doctor_reviews_by_patient(patient_id: str) -> List[Dict[str, Any]]:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT dr.*, a.prediction, a.created_at as analysis_date
            FROM doctor_reviews dr
            JOIN analyses a ON dr.analysis_id = a.id
            WHERE dr.patient_id = ?
            ORDER BY dr.id DESC
        """, (patient_id,))
        return [dict(r) for r in cursor.fetchall()]


def get_doctor_reviews_by_doctor(doctor_id: str) -> List[Dict[str, Any]]:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT dr.*, p.full_name as patient_name, a.prediction, a.created_at as analysis_date
            FROM doctor_reviews dr
            LEFT JOIN patient_profiles p ON dr.patient_id = p.patient_id
            JOIN analyses a ON dr.analysis_id = a.id
            WHERE dr.doctor_id = ?
            ORDER BY dr.id DESC
        """, (doctor_id,))
        return [dict(r) for r in cursor.fetchall()]






