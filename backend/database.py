import json
import os
import sqlite3
from datetime import datetime, timedelta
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
            "years_of_experience": "INTEGER DEFAULT 0",
            "verification_status": "TEXT DEFAULT 'pending'",
            "verification_notes": "TEXT DEFAULT ''"
        }
        for cname, cdef in d_migrations.items():
            if cname not in d_cols:
                cursor.execute(f"ALTER TABLE doctor_profiles ADD COLUMN {cname} {cdef}")

        # Keep verification_status synchronized for existing rows
        cursor.execute("""
            UPDATE doctor_profiles
            SET verification_status = CASE
                WHEN is_verified = 1 THEN 'verified'
                WHEN is_verified = -1 THEN 'rejected'
                WHEN verification_status = 'suspended' THEN 'suspended'
                ELSE 'pending'
            END
            WHERE verification_status IS NULL OR verification_status = ''
        """)

        # Patient-Controlled Doctor Access Grants & Revocations
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS doctor_patient_access (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                patient_id TEXT NOT NULL,
                doctor_id TEXT NOT NULL,
                status TEXT NOT NULL, -- 'granted', 'revoked', 'expired'
                granted_at TEXT NOT NULL,
                revoked_at TEXT DEFAULT NULL,
                notes TEXT DEFAULT '',
                permission_scope TEXT DEFAULT 'full', -- 'full', 'screenings_and_docs', 'screenings_only'
                allow_downloads INTEGER DEFAULT 1,
                expires_at TEXT DEFAULT NULL,
                UNIQUE(patient_id, doctor_id)
            )
        """)

        # Safe migration for doctor_patient_access
        cursor.execute("PRAGMA table_info(doctor_patient_access)")
        a_cols = {row["name"] for row in cursor.fetchall()}
        a_migrations = {
            "permission_scope": "TEXT DEFAULT 'full'",
            "allow_downloads": "INTEGER DEFAULT 1",
            "expires_at": "TEXT DEFAULT NULL"
        }
        for cname, cdef in a_migrations.items():
            if cname not in a_cols:
                cursor.execute(f"ALTER TABLE doctor_patient_access ADD COLUMN {cname} {cdef}")

        # Doctor-to-Patient Access Requests
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS doctor_access_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                doctor_id TEXT NOT NULL,
                patient_id TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                permission_scope TEXT NOT NULL DEFAULT 'full',
                requested_duration_days INTEGER DEFAULT 30,
                status TEXT NOT NULL DEFAULT 'pending', -- 'pending', 'approved', 'rejected', 'cancelled'
                created_at TEXT NOT NULL,
                responded_at TEXT DEFAULT NULL,
                expires_at TEXT DEFAULT NULL,
                response_notes TEXT DEFAULT '',
                FOREIGN KEY (doctor_id) REFERENCES doctor_profiles(doctor_id) ON DELETE CASCADE,
                FOREIGN KEY (patient_id) REFERENCES patient_profiles(patient_id) ON DELETE CASCADE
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


def list_doctors(verified_only: bool = False) -> List[Dict[str, Any]]:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        where_clause = "WHERE u.is_active = 1 AND d.is_verified = 1" if verified_only else "WHERE u.is_active = 1"
        cursor.execute(f"""
            SELECT d.doctor_id, d.full_name, d.specialization, d.hospital_clinic, d.is_verified,
                   d.verification_status, d.license_number, u.email
            FROM doctor_profiles d
            JOIN users u ON d.user_id = u.id
            {where_clause}
            ORDER BY d.full_name ASC
        """)
        rows = cursor.fetchall()
        return [dict(row) for row in rows]


def _normalize_scope(scope: Optional[str]) -> str:
    allowed = {"full", "screenings_and_docs", "screenings_only"}
    val = (scope or "full").strip().lower()
    return val if val in allowed else "full"


def grant_doctor_access(
    patient_id: str,
    doctor_id: str,
    notes: str = "",
    permission_scope: str = "full",
    allow_downloads: bool = True,
    duration_days: Optional[int] = None,
    expires_at: Optional[str] = None
) -> bool:
    """Grant patient-controlled access to a specific doctor with scope and optional expiration."""
    init_db()
    now_dt = datetime.now()
    now_str = now_dt.isoformat()
    norm_scope = _normalize_scope(permission_scope)
    dl_flag = 1 if allow_downloads else 0

    resolved_expires = expires_at
    if resolved_expires is None and duration_days is not None and int(duration_days) > 0:
        resolved_expires = (now_dt + timedelta(days=int(duration_days))).isoformat()

    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO doctor_patient_access (
                patient_id, doctor_id, status, granted_at, revoked_at, notes,
                permission_scope, allow_downloads, expires_at
            )
            VALUES (?, ?, 'granted', ?, NULL, ?, ?, ?, ?)
            ON CONFLICT(patient_id, doctor_id) DO UPDATE SET
                status = 'granted',
                granted_at = excluded.granted_at,
                revoked_at = NULL,
                notes = excluded.notes,
                permission_scope = excluded.permission_scope,
                allow_downloads = excluded.allow_downloads,
                expires_at = excluded.expires_at
        """, (patient_id, doctor_id, now_str, notes, norm_scope, dl_flag, resolved_expires))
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


def _is_timestamp_expired(expires_at: Optional[str]) -> bool:
    """Safely check whether an ISO-8601 expiration timestamp (naive or aware) has passed."""
    if not expires_at:
        return False
    try:
        cleaned = str(expires_at).strip()
        if cleaned.endswith("Z"):
            cleaned = cleaned[:-1] + "+00:00"
        exp_dt = datetime.fromisoformat(cleaned)
        now_cmp = datetime.now(exp_dt.tzinfo) if exp_dt.tzinfo is not None else datetime.now()
        return exp_dt <= now_cmp
    except ValueError:
        return False


def get_doctor_patient_access_details(doctor_id: str, patient_id: str) -> Optional[Dict[str, Any]]:
    """Return full access grant row + doctor verification/active state, auto-expiring if past expires_at."""
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT a.*, d.is_verified, d.verification_status, u.is_active
            FROM doctor_patient_access a
            JOIN doctor_profiles d ON a.doctor_id = d.doctor_id
            JOIN users u ON d.user_id = u.id
            WHERE a.doctor_id = ? AND a.patient_id = ?
        """, (doctor_id, patient_id))
        row = cursor.fetchone()
        if not row:
            return None
        d = dict(row)
        if d.get("status") == "granted" and _is_timestamp_expired(d.get("expires_at")):
            cursor.execute("""
                UPDATE doctor_patient_access
                SET status = 'expired'
                WHERE id = ?
            """, (d["id"],))
            conn.commit()
            d["status"] = "expired"
        return d


def check_doctor_patient_access(
    doctor_id: str,
    patient_id: str,
    required_scope: Optional[str] = None,
    require_download: bool = False
) -> bool:
    """Check whether a verified, active doctor currently holds valid non-expired patient consent."""
    details = get_doctor_patient_access_details(doctor_id, patient_id)
    if not details:
        return False
    if not details.get("is_verified") or int(details.get("is_verified", 0)) != 1:
        return False
    if not details.get("is_active") or int(details.get("is_active", 0)) != 1:
        return False
    if details.get("status") != "granted":
        return False

    scope = _normalize_scope(details.get("permission_scope"))
    if required_scope == "documents" and scope == "screenings_only":
        return False
    if require_download and int(details.get("allow_downloads", 1)) != 1:
        return False
    return True


def get_patient_access_grants(patient_id: str) -> List[Dict[str, Any]]:
    """List all access grants and statuses for a given patient (marking expired grants automatically)."""
    init_db()
    now_dt = datetime.now()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT a.id, a.doctor_id, a.status, a.granted_at, a.revoked_at, a.notes,
                   a.permission_scope, a.allow_downloads, a.expires_at,
                   d.full_name as doctor_name, d.specialization, d.hospital_clinic, d.is_verified,
                   d.verification_status
            FROM doctor_patient_access a
            JOIN doctor_profiles d ON a.doctor_id = d.doctor_id
            WHERE a.patient_id = ?
            ORDER BY a.granted_at DESC
        """, (patient_id,))
        rows = [dict(row) for row in cursor.fetchall()]
        for r in rows:
            if r.get("status") == "granted" and _is_timestamp_expired(r.get("expires_at")):
                cursor.execute("UPDATE doctor_patient_access SET status = 'expired' WHERE id = ?", (r["id"],))
                conn.commit()
                r["status"] = "expired"
        return rows


def get_doctor_authorized_patients(doctor_id: str) -> List[Dict[str, Any]]:
    """List all patients who have granted active non-expired consent to this verified active doctor."""
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT p.patient_id, p.full_name, p.dob, p.gender, p.medical_notes,
                   a.id as grant_id, a.granted_at, a.notes as grant_notes,
                   a.permission_scope, a.allow_downloads, a.expires_at,
                   (SELECT COUNT(*) FROM analyses WHERE patient_id = p.patient_id) as total_screenings,
                   (SELECT MAX(created_at) FROM analyses WHERE patient_id = p.patient_id) as last_screening_date
            FROM doctor_patient_access a
            JOIN patient_profiles p ON a.patient_id = p.patient_id
            JOIN doctor_profiles d ON a.doctor_id = d.doctor_id
            JOIN users u ON d.user_id = u.id
            WHERE a.doctor_id = ? AND a.status = 'granted'
              AND d.is_verified = 1 AND u.is_active = 1
            ORDER BY p.full_name ASC
        """, (doctor_id,))
        rows = [dict(row) for row in cursor.fetchall()]
        active = []
        for r in rows:
            if _is_timestamp_expired(r.get("expires_at")):
                cursor.execute("UPDATE doctor_patient_access SET status = 'expired' WHERE id = ?", (r["grant_id"],))
                conn.commit()
                continue
            active.append(r)
        return active


def verify_doctor(doctor_id: str) -> bool:
    """Set is_verified = 1 and verification_status = 'verified' for a doctor. Admin-only operation."""
    init_db()
    now_str = datetime.now().isoformat()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """UPDATE doctor_profiles
               SET is_verified = 1, verification_status = 'verified', updated_at = ?
               WHERE doctor_id = ?""",
            (now_str, doctor_id)
        )
        conn.commit()
        return cursor.rowcount > 0


# ---------------------------------------------------------------------------
# Doctor-to-Patient Access Requests & Admin Account Management
# ---------------------------------------------------------------------------

def _mask_name(full_name: str) -> str:
    parts = [p for p in (full_name or "").strip().split() if p]
    if not parts:
        return "Registered Patient"
    return " ".join(p[0].upper() + ("*" * min(3, max(1, len(p) - 1))) for p in parts)


def lookup_patient_for_request(patient_id: str) -> Optional[Dict[str, Any]]:
    """Exact Patient ID verification lookup for verified doctors (no sensitive PHI exposed)."""
    init_db()
    pid = (patient_id or "").strip().upper()
    if not pid:
        return None
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT p.patient_id, p.full_name, u.is_active
            FROM patient_profiles p
            JOIN users u ON p.user_id = u.id
            WHERE UPPER(p.patient_id) = ? AND u.is_active = 1
        """, (pid,))
        row = cursor.fetchone()
        if not row:
            return None
        return {
            "patient_id": row["patient_id"],
            "exists": True,
            "masked_name": _mask_name(row["full_name"])
        }


def create_access_request(
    doctor_id: str,
    patient_id: str,
    reason: str,
    permission_scope: str = "full",
    requested_duration_days: int = 30
) -> int:
    init_db()
    now_str = datetime.now().isoformat()
    norm_scope = _normalize_scope(permission_scope)
    dur = max(1, min(3650, int(requested_duration_days or 30)))
    with get_connection() as conn:
        cursor = conn.cursor()
        # Prevent duplicate pending requests for the same doctor-patient pair
        cursor.execute("""
            SELECT id FROM doctor_access_requests
            WHERE doctor_id = ? AND patient_id = ? AND status = 'pending'
        """, (doctor_id, patient_id))
        existing = cursor.fetchone()
        if existing:
            cursor.execute("""
                UPDATE doctor_access_requests
                SET reason = ?, permission_scope = ?, requested_duration_days = ?, created_at = ?
                WHERE id = ?
            """, (reason.strip(), norm_scope, dur, now_str, existing["id"]))
            conn.commit()
            return existing["id"]

        cursor.execute("""
            INSERT INTO doctor_access_requests (
                doctor_id, patient_id, reason, permission_scope, requested_duration_days,
                status, created_at
            ) VALUES (?, ?, ?, ?, ?, 'pending', ?)
        """, (doctor_id, patient_id, reason.strip(), norm_scope, dur, now_str))
        conn.commit()
        return cursor.lastrowid


def get_doctor_access_requests(doctor_id: str) -> List[Dict[str, Any]]:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT r.id, r.doctor_id, r.patient_id, r.reason, r.permission_scope,
                   r.requested_duration_days, r.status, r.created_at, r.responded_at,
                   r.expires_at, r.response_notes,
                   p.full_name as patient_full_name
            FROM doctor_access_requests r
            LEFT JOIN patient_profiles p ON r.patient_id = p.patient_id
            WHERE r.doctor_id = ?
            ORDER BY r.id DESC
        """, (doctor_id,))
        rows = []
        for row in cursor.fetchall():
            d = dict(row)
            # Hide patient full name unless request was approved and active consent still holds
            full_name = d.pop("patient_full_name", "")
            if d["status"] == "approved" and check_doctor_patient_access(doctor_id, d["patient_id"]):
                d["patient_label"] = full_name or d["patient_id"]
            else:
                d["patient_label"] = _mask_name(full_name) if full_name else d["patient_id"]
            rows.append(d)
        return rows


def get_patient_access_requests(patient_id: str) -> List[Dict[str, Any]]:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT r.*, d.full_name as doctor_name, d.specialization, d.hospital_clinic,
                   d.license_number, d.is_verified, d.verification_status
            FROM doctor_access_requests r
            JOIN doctor_profiles d ON r.doctor_id = d.doctor_id
            WHERE r.patient_id = ?
            ORDER BY CASE WHEN r.status = 'pending' THEN 0 ELSE 1 END, r.id DESC
        """, (patient_id,))
        return [dict(row) for row in cursor.fetchall()]


def get_access_request_by_id(request_id: int) -> Optional[Dict[str, Any]]:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM doctor_access_requests WHERE id = ?", (request_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


def respond_to_access_request(
    request_id: int,
    patient_id: str,
    approve: bool,
    permission_scope: Optional[str] = None,
    allow_downloads: bool = True,
    duration_days: Optional[int] = None,
    response_notes: str = ""
) -> Optional[Dict[str, Any]]:
    init_db()
    now_dt = datetime.now()
    now_str = now_dt.isoformat()
    req = get_access_request_by_id(request_id)
    if not req or req["patient_id"] != patient_id:
        return None
    if req["status"] != "pending":
        return {"already_processed": True, **req}

    new_status = "approved" if approve else "rejected"
    final_scope = _normalize_scope(permission_scope or req.get("permission_scope") or "full")
    final_days = duration_days if duration_days is not None else req.get("requested_duration_days")
    exp_str = None
    if approve and final_days is not None and int(final_days) > 0:
        exp_str = (now_dt + timedelta(days=int(final_days))).isoformat()

    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE doctor_access_requests
            SET status = ?, permission_scope = ?, responded_at = ?, expires_at = ?, response_notes = ?
            WHERE id = ? AND patient_id = ?
        """, (new_status, final_scope, now_str, exp_str, response_notes.strip(), request_id, patient_id))
        conn.commit()

    if approve:
        grant_doctor_access(
            patient_id=patient_id,
            doctor_id=req["doctor_id"],
            notes=response_notes.strip() or req.get("reason") or "Approved via access request",
            permission_scope=final_scope,
            allow_downloads=allow_downloads,
            expires_at=exp_str
        )

    return get_access_request_by_id(request_id)


def list_all_doctors_admin() -> List[Dict[str, Any]]:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT d.*, u.username, u.email, u.is_active, u.created_at as account_created_at
            FROM doctor_profiles d
            JOIN users u ON d.user_id = u.id
            ORDER BY d.is_verified ASC, d.created_at DESC
        """)
        return [dict(row) for row in cursor.fetchall()]


def update_doctor_admin_status(doctor_id: str, action: str, notes: str = "") -> Optional[Dict[str, Any]]:
    """Admin actions on doctor accounts: verify, reject, suspend, activate."""
    init_db()
    doc = get_doctor_profile_by_doctor_id(doctor_id)
    if not doc:
        return None
    now_str = datetime.now().isoformat()
    with get_connection() as conn:
        cursor = conn.cursor()
        if action == "verify":
            cursor.execute("""
                UPDATE doctor_profiles
                SET is_verified = 1, verification_status = 'verified', verification_notes = ?, updated_at = ?
                WHERE doctor_id = ?
            """, (notes.strip(), now_str, doctor_id))
            cursor.execute("UPDATE users SET is_active = 1 WHERE id = ?", (doc["user_id"],))
        elif action == "reject":
            cursor.execute("""
                UPDATE doctor_profiles
                SET is_verified = -1, verification_status = 'rejected', verification_notes = ?, updated_at = ?
                WHERE doctor_id = ?
            """, (notes.strip(), now_str, doctor_id))
        elif action == "suspend":
            cursor.execute("""
                UPDATE doctor_profiles
                SET verification_status = 'suspended', verification_notes = ?, updated_at = ?
                WHERE doctor_id = ?
            """, (notes.strip(), now_str, doctor_id))
            cursor.execute("UPDATE users SET is_active = 0 WHERE id = ?", (doc["user_id"],))
        elif action == "activate":
            cursor.execute("""
                UPDATE doctor_profiles
                SET is_verified = 1, verification_status = 'verified', verification_notes = ?, updated_at = ?
                WHERE doctor_id = ?
            """, (notes.strip(), now_str, doctor_id))
            cursor.execute("UPDATE users SET is_active = 1 WHERE id = ?", (doc["user_id"],))
        else:
            return None
        conn.commit()
    return get_doctor_profile_by_doctor_id(doctor_id)


def list_all_users_admin() -> List[Dict[str, Any]]:
    """Return non-sensitive account metadata for admin oversight (never password_hash or PHI)."""
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT u.id, u.username, u.email, u.role, u.is_active, u.created_at,
                   p.patient_id, d.doctor_id, d.is_verified, d.verification_status
            FROM users u
            LEFT JOIN patient_profiles p ON u.id = p.user_id
            LEFT JOIN doctor_profiles d ON u.id = d.user_id
            ORDER BY u.id DESC
        """)
        return [dict(row) for row in cursor.fetchall()]


def set_user_active_status(user_id: int, is_active: int) -> bool:
    init_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("UPDATE users SET is_active = ? WHERE id = ?", (1 if is_active else 0, user_id))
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






