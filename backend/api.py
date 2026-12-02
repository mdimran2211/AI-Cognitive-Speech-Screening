import gc
import hashlib
import io
import json
import logging
import os
import secrets
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, List, Optional

os.environ.setdefault("MPLCONFIGDIR", tempfile.gettempdir())

import joblib
import numpy as np
import pandas as pd
from fastapi import FastAPI, File, UploadFile, HTTPException, Form, Depends, status, Query, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, JSONResponse
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from pydantic import BaseModel, Field

from backend.audio_analysis import extract_features
from backend.audio_utils import (
    load_audio_file, check_audio_quality, get_speech_visuals,
    preprocess_audio, get_preprocess_settings, SUPPORTED_EXTENSIONS
)
from backend.linguistic_features import (
    transcribe_audio, extract_linguistic_features
)
from backend import database
from backend import ledger
from backend import security_crypto
from backend.reports import generate_pdf_report, generate_comparison_pdf_report
from backend.auth import (
    hash_password, verify_password, create_access_token,
    get_current_user, get_optional_user, require_patient, require_doctor
)

logger = logging.getLogger("api")
logging.basicConfig(level=logging.INFO)

BASE_DIR = Path(__file__).resolve().parent
NEW_MODEL_PATH = BASE_DIR / "outputs" / "voice_screening_model.joblib"
OLD_MODEL_PATH = BASE_DIR / "outputs" / "audio_only_model.joblib"
MODEL_PATH = NEW_MODEL_PATH if NEW_MODEL_PATH.exists() else OLD_MODEL_PATH
METADATA_PATH = BASE_DIR / "outputs" / "model_metadata.json"
FEATURE_IMPORTANCE_JSON = BASE_DIR / "outputs" / "feature_importance.json"

MAX_FILE_SIZE = 25 * 1024 * 1024  # 25 MB

_MODEL_ARTIFACT_CACHE: Dict[str, Any] = {}
_MODEL_CACHE_LOCK = threading.Lock()
_MAX_CONCURRENT_ANALYSES = max(1, int(os.environ.get("MAX_CONCURRENT_ANALYSES", "1")))
_ANALYSIS_SEMAPHORE = threading.BoundedSemaphore(_MAX_CONCURRENT_ANALYSES)


def _get_model_artifact(model_path: Path) -> Dict[str, Any]:
    """Load and cache the trained joblib model artifact once per worker process."""
    key = str(model_path)
    cached = _MODEL_ARTIFACT_CACHE.get(key)
    if cached is not None:
        return cached
    with _MODEL_CACHE_LOCK:
        cached = _MODEL_ARTIFACT_CACHE.get(key)
        if cached is None:
            cached = joblib.load(model_path)
            _MODEL_ARTIFACT_CACHE[key] = cached
        return cached


def _get_process_rss_mb() -> Optional[float]:
    """Lightweight process RSS lookup (Linux /proc/self/statm or Windows psapi)."""
    try:
        if os.path.exists("/proc/self/statm"):
            with open("/proc/self/statm", "r", encoding="utf-8") as f:
                parts = f.read().split()
                if len(parts) >= 2:
                    pages = int(parts[1])
                    return (pages * os.sysconf("SC_PAGE_SIZE")) / (1024 * 1024)
        if os.name == "nt":
            import ctypes
            import ctypes.wintypes

            class _PMC(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.wintypes.DWORD),
                    ("PageFaultCount", ctypes.wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            pmc = _PMC()
            pmc.cb = ctypes.sizeof(pmc)
            ctypes.windll.kernel32.GetCurrentProcess.restype = ctypes.wintypes.HANDLE
            ctypes.windll.psapi.GetProcessMemoryInfo.argtypes = [
                ctypes.wintypes.HANDLE,
                ctypes.POINTER(_PMC),
                ctypes.wintypes.DWORD,
            ]
            h = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
                return pmc.WorkingSetSize / (1024 * 1024)
    except Exception:
        pass
    return None


def _log_mem_stage(stage: str, baseline_mb: Optional[float]) -> None:
    rss = _get_process_rss_mb()
    if rss is not None:
        delta = (rss - baseline_mb) if baseline_mb is not None else 0.0
        logger.info("[mem] %-18s rss=%.1f MB (delta=%+.1f MB)", stage, rss, delta)


def read_upload_contents(file: UploadFile, max_size: int = MAX_FILE_SIZE) -> bytes:
    """Synchronously read bytes from an UploadFile and close the handle."""
    try:
        data = file.file.read(max_size + 1)
    except Exception:
        data = b""
    try:
        file.file.close()
    except Exception:
        pass
    return data


app = FastAPI(
    title="Cognitive Speech Analyzer API",
    description=(
        "Experimental voice analysis screening tool. "
        "This check cannot diagnose any medical condition."
    ),
    version="2.0.0",
)

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request, exc):
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail or "An HTTP error occurred."}
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request, exc):
    errors = exc.errors()
    msg = "; ".join(f"{'.'.join(str(l) for l in err.get('loc', []))}: {err.get('msg', '')}" for err in errors) if errors else str(exc)
    return JSONResponse(
        status_code=422,
        content={"detail": f"Validation error: {msg}"}
    )


@app.exception_handler(Exception)
async def global_exception_handler(request, exc):
    logger.exception("Unhandled server exception on %s: %s", request.url.path, exc)
    return JSONResponse(
        status_code=500,
        content={"detail": f"Server error: {str(exc) if str(exc) else 'Internal processing error'}"}
    )

# Initialize database tables on startup
database.init_db()
ledger.init_ledger_db()
security_crypto.init_vault_db()


# ---------------------------------------------------------------------------
# Phase 2: Pydantic Schemas for Authentication & Role-Based Access Control
# ---------------------------------------------------------------------------
class RegisterRequest(BaseModel):
    username: str
    email: str
    password: str
    role: str  # 'patient' or 'doctor'
    full_name: str
    dob: Optional[str] = ""
    gender: Optional[str] = ""
    contact_phone: Optional[str] = ""
    emergency_contact: Optional[str] = ""
    medical_notes: Optional[str] = ""
    license_number: Optional[str] = ""
    specialization: Optional[str] = "Neurology / Cognitive Assessment"
    hospital_clinic: Optional[str] = ""


class LoginRequest(BaseModel):
    username: str
    password: str


class PatientProfileUpdateRequest(BaseModel):
    full_name: Optional[str] = None
    dob: Optional[str] = None
    gender: Optional[str] = None
    contact_phone: Optional[str] = None
    emergency_contact: Optional[str] = None
    medical_notes: Optional[str] = None
    preferred_language: Optional[str] = None


class DoctorProfileUpdateRequest(BaseModel):
    full_name: Optional[str] = None
    license_number: Optional[str] = None
    specialization: Optional[str] = None
    hospital_clinic: Optional[str] = None
    contact_phone: Optional[str] = None
    years_of_experience: Optional[int] = None


class PatientRegisterRequest(BaseModel):
    full_name: str
    email: str
    password: str
    confirm_password: Optional[str] = None
    dob: str
    consent_to_processing: bool = True
    contact_phone: Optional[str] = ""
    preferred_language: Optional[str] = "English"
    username: Optional[str] = None


class DoctorRegisterRequest(BaseModel):
    full_name: str
    email: str
    password: str
    confirm_password: Optional[str] = None
    license_number: str
    specialization: str
    hospital_clinic: str
    contact_phone: Optional[str] = ""
    years_of_experience: Optional[int] = 0
    username: Optional[str] = None


class DoctorReviewRequest(BaseModel):
    analysis_id: int
    clinical_notes: str
    recommendations: str


class GrantAccessRequest(BaseModel):
    doctor_id: str
    notes: Optional[str] = ""
    permission_scope: Optional[str] = "full"  # 'full', 'screenings_and_docs', 'screenings_only'
    allow_downloads: Optional[bool] = True
    duration_days: Optional[int] = None


class DoctorAccessRequestCreate(BaseModel):
    patient_id: str
    reason: str
    permission_scope: Optional[str] = "full"
    requested_duration_days: Optional[int] = 30


class AccessRequestApprovePayload(BaseModel):
    permission_scope: Optional[str] = None
    allow_downloads: Optional[bool] = True
    duration_days: Optional[int] = None
    response_notes: Optional[str] = ""


class AccessRequestRejectPayload(BaseModel):
    response_notes: Optional[str] = ""


class AdminLoginRequest(BaseModel):
    admin_secret: str


class AdminDoctorActionRequest(BaseModel):
    notes: Optional[str] = ""


class AdminUserStatusRequest(BaseModel):
    is_active: bool


# ---------------------------------------------------------------------------
# Phase 2: Authentication & Profile Endpoints
# ---------------------------------------------------------------------------
@app.post("/auth/register")
def register(req: RegisterRequest):
    username = req.username.strip().lower()
    if len(username) < 3 or not username.replace("_", "").isalnum():
        raise HTTPException(
            status_code=400,
            detail="Username must be at least 3 characters and contain only letters, numbers, and underscores."
        )
    if len(req.password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters long.")
    if "@" not in req.email or "." not in req.email:
        raise HTTPException(status_code=400, detail="Please provide a valid email address.")
    if req.role not in ("patient", "doctor"):
        raise HTTPException(status_code=400, detail="Role must be either 'patient' or 'doctor'.")
    if not req.full_name.strip():
        raise HTTPException(status_code=400, detail="Full name is required.")
    if req.role == "doctor" and not (req.license_number and req.license_number.strip()):
        raise HTTPException(status_code=400, detail="Professional license number is required for doctor registration.")

    if database.get_user_by_username(username):
        raise HTTPException(status_code=400, detail="This username is already taken. Please choose another.")
    if database.get_user_by_email(req.email):
        raise HTTPException(status_code=400, detail="An account with this email address already exists.")

    pwd_hash = hash_password(req.password)
    user_id = database.create_user(
        username=username,
        email=req.email,
        password_hash=pwd_hash,
        role=req.role
    )

    profile_info = {}
    if req.role == "patient":
        pat_id = database.create_patient_profile(
            user_id=user_id,
            full_name=req.full_name,
            dob=req.dob or "",
            gender=req.gender or "",
            contact_phone=req.contact_phone or "",
            emergency_contact=req.emergency_contact or "",
            medical_notes=req.medical_notes or ""
        )
        profile_info = database.get_patient_profile_by_patient_id(pat_id)
        token_payload = {
            "user_id": user_id,
            "username": username,
            "role": "patient",
            "patient_id": pat_id
        }
    else:
        doc_id = database.create_doctor_profile(
            user_id=user_id,
            full_name=req.full_name,
            license_number=req.license_number,
            specialization=req.specialization or "Neurology / Cognitive Assessment",
            hospital_clinic=req.hospital_clinic or ""
        )
        profile_info = database.get_doctor_profile_by_doctor_id(doc_id)
        token_payload = {
            "user_id": user_id,
            "username": username,
            "role": "doctor",
            "doctor_id": doc_id
        }

    token = create_access_token(token_payload)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "id": user_id,
            "username": username,
            "email": req.email,
            "role": req.role,
            "profile": profile_info
        }
    }


@app.post("/auth/register/patient")
def register_patient(req: PatientRegisterRequest):
    """Patient registration endpoint: assigns patient role, validates consent and DOB."""
    if not req.consent_to_processing:
        raise HTTPException(
            status_code=400,
            detail="Consent to voice data recording and processing is required to create a patient account."
        )
    if req.confirm_password and req.password != req.confirm_password:
        raise HTTPException(status_code=400, detail="Passwords do not match. Please re-enter.")
    if len(req.password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters long.")
    if "@" not in req.email or "." not in req.email:
        raise HTTPException(status_code=400, detail="Please provide a valid email address.")
    if not req.full_name.strip():
        raise HTTPException(status_code=400, detail="Full name is required.")
    if not req.dob or not req.dob.strip():
        raise HTTPException(status_code=400, detail="Date of birth is required for clinical identification.")

    email_clean = req.email.strip().lower()
    if database.get_user_by_email(email_clean):
        raise HTTPException(status_code=400, detail="An account with this email address already exists.")

    username = req.username.strip().lower() if req.username else ""
    if not username:
        base_user = email_clean.split("@")[0].replace(".", "_")
        username = f"{base_user}_{secrets.token_hex(2)}"
    elif len(username) < 3 or not username.replace("_", "").isalnum():
        raise HTTPException(status_code=400, detail="Username must be at least 3 alphanumeric characters.")
    
    if database.get_user_by_username(username):
        username = f"{username}_{secrets.token_hex(2)}"

    pwd_hash = hash_password(req.password)
    user_id = database.create_user(
        username=username,
        email=email_clean,
        password_hash=pwd_hash,
        role="patient"  # Strictly enforced
    )

    pat_id = database.create_patient_profile(
        user_id=user_id,
        full_name=req.full_name.strip(),
        dob=req.dob.strip(),
        contact_phone=(req.contact_phone or "").strip(),
        preferred_language=(req.preferred_language or "English").strip(),
        consent_to_processing=1
    )
    profile_info = database.get_patient_profile_by_patient_id(pat_id)

    token = create_access_token({
        "user_id": user_id,
        "username": username,
        "role": "patient",
        "patient_id": pat_id
    })

    return {
        "message": f"Welcome to VoiceCheck, {req.full_name.strip()}! Your patient account is ready.",
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "id": user_id,
            "username": username,
            "email": email_clean,
            "role": "patient",
            "patient_id": pat_id,
            "profile": profile_info
        }
    }


@app.post("/auth/register/doctor")
def register_doctor(req: DoctorRegisterRequest):
    """Doctor registration endpoint: assigns doctor role, sets verification status to Pending."""
    if req.confirm_password and req.password != req.confirm_password:
        raise HTTPException(status_code=400, detail="Passwords do not match. Please re-enter.")
    if len(req.password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters long.")
    if "@" not in req.email or "." not in req.email:
        raise HTTPException(status_code=400, detail="Please provide a valid email address.")
    if not req.full_name.strip():
        raise HTTPException(status_code=400, detail="Full name is required.")
    if not req.license_number.strip():
        raise HTTPException(status_code=400, detail="Medical registration / license number is required.")
    if not req.specialization.strip():
        raise HTTPException(status_code=400, detail="Medical specialization is required.")
    if not req.hospital_clinic.strip():
        raise HTTPException(status_code=400, detail="Hospital or clinic name is required.")

    email_clean = req.email.strip().lower()
    if database.get_user_by_email(email_clean):
        raise HTTPException(status_code=400, detail="An account with this email address already exists.")

    username = req.username.strip().lower() if req.username else ""
    if not username:
        base_user = email_clean.split("@")[0].replace(".", "_")
        username = f"dr_{base_user}_{secrets.token_hex(2)}"
    elif len(username) < 3 or not username.replace("_", "").isalnum():
        raise HTTPException(status_code=400, detail="Username must be at least 3 alphanumeric characters.")

    if database.get_user_by_username(username):
        username = f"{username}_{secrets.token_hex(2)}"

    pwd_hash = hash_password(req.password)
    user_id = database.create_user(
        username=username,
        email=email_clean,
        password_hash=pwd_hash,
        role="doctor"  # Strictly enforced
    )

    doc_id = database.create_doctor_profile(
        user_id=user_id,
        full_name=req.full_name.strip(),
        license_number=req.license_number.strip(),
        specialization=req.specialization.strip(),
        hospital_clinic=req.hospital_clinic.strip(),
        contact_phone=(req.contact_phone or "").strip(),
        years_of_experience=int(req.years_of_experience or 0)
    )
    profile_info = database.get_doctor_profile_by_doctor_id(doc_id)

    token = create_access_token({
        "user_id": user_id,
        "username": username,
        "role": "doctor",
        "doctor_id": doc_id
    })

    return {
        "message": "Your account has been submitted for verification. You can access patient records after your account is approved.",
        "access_token": token,
        "token_type": "bearer",
        "is_verified": False,
        "user": {
            "id": user_id,
            "username": username,
            "email": email_clean,
            "role": "doctor",
            "doctor_id": doc_id,
            "profile": profile_info
        }
    }


# Admin secret for administrative login & doctor verification — must be set via environment variable in production.
_ADMIN_SECRET_RAW = os.environ.get("ADMIN_SECRET")
_IS_PRODUCTION_ADMIN = os.environ.get("RENDER") or os.environ.get("PRODUCTION")
_KNOWN_DEV_FALLBACK_ADMIN = "admin-dev-secret-change-in-prod"

if _IS_PRODUCTION_ADMIN and not _ADMIN_SECRET_RAW:
    raise RuntimeError(
        "FATAL: ADMIN_SECRET environment variable is not set. "
        "Production startup aborted to prevent use of a known development fallback. "
        "Set ADMIN_SECRET in your Render Environment Variables before deploying."
    )

ADMIN_SECRET = _ADMIN_SECRET_RAW or _KNOWN_DEV_FALLBACK_ADMIN


def _verify_admin_secret_value(secret_val: Optional[str]) -> bool:
    import hmac as _hmac
    if not secret_val:
        return False
    return _hmac.compare_digest(secret_val.encode("utf-8"), ADMIN_SECRET.encode("utf-8"))


def require_admin_access(
    x_admin_secret: Optional[str] = Header(None, alias="X-Admin-Secret"),
    admin_secret_param: Optional[str] = Query(None, alias="x_admin_secret"),
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_user)
) -> Dict[str, Any]:
    if current_user and current_user.get("role") == "admin":
        return current_user
    if _verify_admin_secret_value(x_admin_secret or admin_secret_param):
        return {"role": "admin", "username": "ADMIN", "id": 0}
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Administrator authorization required."
    )


def _require_verified_active_doctor(current_user: Dict[str, Any]) -> Dict[str, Any]:
    """Verify doctor account is active and verified by an administrator."""
    doc_id = current_user.get("doctor_id")
    doc_prof = database.get_doctor_profile_by_doctor_id(doc_id) if doc_id else None
    if not doc_prof or int(doc_prof.get("is_verified", 0)) != 1:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your doctor account is pending administrative verification or not approved. Patient records cannot be accessed."
        )
    if doc_prof.get("verification_status") == "suspended":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your doctor account has been suspended by an administrator."
        )
    return doc_prof


@app.post("/auth/login")
def login(req: LoginRequest):
    ident = req.username.strip().lower()
    user = database.get_user_by_username(ident)
    if not user and "@" in ident:
        user = database.get_user_by_email(ident)
    if not user or not verify_password(req.password, user["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
            headers={"WWW-Authenticate": "Bearer"}
        )
    if not user.get("is_active", 1):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This account is deactivated or suspended.")

    profile_info = {}
    token_payload = {
        "user_id": user["id"],
        "username": user["username"],
        "role": user["role"]
    }

    if user["role"] == "patient":
        prof = database.get_patient_profile_by_user_id(user["id"])
        if prof:
            token_payload["patient_id"] = prof["patient_id"]
            profile_info = prof
    elif user["role"] == "doctor":
        prof = database.get_doctor_profile_by_user_id(user["id"])
        if prof:
            token_payload["doctor_id"] = prof["doctor_id"]
            profile_info = prof

    token = create_access_token(token_payload)
    user_out = {
        "id": user["id"],
        "username": user["username"],
        "email": user["email"],
        "role": user["role"],
        "profile": profile_info
    }
    if "patient_id" in token_payload:
        user_out["patient_id"] = token_payload["patient_id"]
    if "doctor_id" in token_payload:
        user_out["doctor_id"] = token_payload["doctor_id"]

    return {
        "access_token": token,
        "token_type": "bearer",
        "user": user_out
    }


@app.post("/auth/admin-login")
def admin_login(req: AdminLoginRequest):
    """Authenticate an administrator using the server-side ADMIN_SECRET."""
    if not _verify_admin_secret_value(req.admin_secret):
        ledger.record_audit_event(
            event_type="ADMIN_LOGIN_FAILED",
            entity_id="SYSTEM-ADMIN",
            actor_id="UNAUTHENTICATED",
            payload_hash=ledger.compute_sha256("ADMIN_LOGIN_FAILED"),
            metadata={"reason": "invalid_admin_secret"}
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid administrator passphrase."
        )

    # Ensure there is a backing admin user row (or issue admin session token with user_id=0 fallback handled safely)
    admin_user = database.get_user_by_username("system_admin")
    if not admin_user:
        # Create non-interactive placeholder admin user row with unusable random password hash
        pwd_hash = hash_password(secrets.token_hex(32))
        admin_uid = database.create_user("system_admin", "admin@voicecheck.local", pwd_hash, "admin")
    else:
        admin_uid = admin_user["id"]

    token = create_access_token({
        "user_id": admin_uid,
        "username": "system_admin",
        "role": "admin"
    })
    ledger.record_audit_event(
        event_type="ADMIN_LOGIN_SUCCESS",
        entity_id="SYSTEM-ADMIN",
        actor_id="ADMIN",
        payload_hash=ledger.compute_sha256(f"ADMIN_LOGIN:{admin_uid}"),
        metadata={"action": "admin_login"}
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "id": admin_uid,
            "username": "system_admin",
            "email": "admin@voicecheck.local",
            "role": "admin",
            "profile": {"full_name": "System Administrator"}
        }
    }


@app.get("/auth/me")
def get_auth_me(current_user: Dict[str, Any] = Depends(get_current_user)):
    safe_user = dict(current_user)
    safe_user.pop("password_hash", None)
    return {"user": safe_user}


# ---------------------------------------------------------------------------
# Phase 2: Patient Profile & Doctor Access Management
# ---------------------------------------------------------------------------
@app.get("/patient/profile")
def get_patient_profile(current_user: Dict[str, Any] = Depends(require_patient)):
    prof = database.get_patient_profile_by_user_id(current_user["id"])
    if not prof:
        raise HTTPException(status_code=404, detail="Patient profile not found.")
    return {"profile": prof}


@app.put("/patient/profile")
def update_patient_profile_endpoint(
    req: PatientProfileUpdateRequest,
    current_user: Dict[str, Any] = Depends(require_patient)
):
    update_data = {k: v for k, v in req.model_dump().items() if v is not None}
    success = database.update_patient_profile(current_user["patient_id"], update_data)
    if not success:
        raise HTTPException(status_code=400, detail="Could not update patient profile.")
    updated = database.get_patient_profile_by_patient_id(current_user["patient_id"])
    return {"message": "Profile updated successfully.", "profile": updated}


@app.get("/patient/doctors")
def get_available_doctors(current_user: Dict[str, Any] = Depends(require_patient)):
    """List verified, active doctors available for patient access grants."""
    return {"doctors": database.list_doctors(verified_only=True)}


@app.get("/patient/access-grants")
def get_patient_grants(current_user: Dict[str, Any] = Depends(require_patient)):
    """List doctors who currently have or previously had access to this patient's records."""
    grants = database.get_patient_access_grants(current_user["patient_id"])
    return {"grants": grants}


@app.post("/patient/access-grants")
def create_patient_access_grant(
    req: GrantAccessRequest,
    current_user: Dict[str, Any] = Depends(require_patient)
):
    """Grant patient consent to a verified doctor with configurable scope and duration."""
    doc = database.get_doctor_profile_by_doctor_id(req.doctor_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Doctor ID not found.")
    if int(doc.get("is_verified", 0)) != 1 or doc.get("verification_status") == "suspended":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access can only be granted to an administrator-verified, active doctor."
        )
    doc_user = database.get_user_by_id(doc["user_id"])
    if not doc_user or not doc_user.get("is_active", 1):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This doctor account is currently inactive or suspended."
        )

    scope = req.permission_scope or "full"
    allow_dl = True if req.allow_downloads is None else bool(req.allow_downloads)
    duration_days = req.duration_days

    database.grant_doctor_access(
        current_user["patient_id"],
        req.doctor_id,
        req.notes or "",
        permission_scope=scope,
        allow_downloads=allow_dl,
        duration_days=duration_days
    )

    # Record consent grant in cryptographic audit ledger
    grant_payload_hash = ledger.compute_sha256(
        f"GRANT:{current_user['patient_id']}:{req.doctor_id}:{scope}:{allow_dl}:{duration_days}"
    )
    ledger.record_audit_event(
        event_type="DOCTOR_ACCESS_GRANTED",
        entity_id=f"ACCESS-{current_user['patient_id']}-{req.doctor_id}",
        actor_id=current_user["patient_id"],
        payload_hash=grant_payload_hash,
        metadata={
            "doctor_id": req.doctor_id,
            "action": "granted",
            "permission_scope": scope,
            "allow_downloads": allow_dl,
            "duration_days": duration_days
        }
    )

    return {
        "message": f"Access successfully granted to Dr. {doc['full_name']}.",
        "doctor_id": req.doctor_id,
        "status": "granted",
        "permission_scope": scope,
        "allow_downloads": allow_dl
    }


@app.get("/patient/access-requests")
def list_patient_access_requests(current_user: Dict[str, Any] = Depends(require_patient)):
    """List pending and historical doctor access requests received by this patient."""
    requests = database.get_patient_access_requests(current_user["patient_id"])
    pending_count = sum(1 for r in requests if r.get("status") == "pending")
    return {"requests": requests, "pending_count": pending_count, "total": len(requests)}


@app.post("/patient/access-requests/{request_id}/approve")
def approve_patient_access_request(
    request_id: int,
    payload: AccessRequestApprovePayload = AccessRequestApprovePayload(),
    current_user: Dict[str, Any] = Depends(require_patient)
):
    """Approve a doctor access request with configurable permission scope and duration."""
    req = database.get_access_request_by_id(request_id)
    if not req or req.get("patient_id") != current_user["patient_id"]:
        raise HTTPException(status_code=404, detail="Access request not found.")
    if req.get("status") != "pending":
        raise HTTPException(status_code=400, detail=f"Access request has already been {req.get('status')}.")

    doc = database.get_doctor_profile_by_doctor_id(req["doctor_id"])
    if not doc or int(doc.get("is_verified", 0)) != 1 or doc.get("verification_status") == "suspended":
        raise HTTPException(
            status_code=403,
            detail="Cannot approve request: this doctor account is not currently verified and active."
        )

    updated = database.respond_to_access_request(
        request_id=request_id,
        patient_id=current_user["patient_id"],
        approve=True,
        permission_scope=payload.permission_scope,
        allow_downloads=True if payload.allow_downloads is None else bool(payload.allow_downloads),
        duration_days=payload.duration_days,
        response_notes=payload.response_notes or ""
    )

    ledger.record_audit_event(
        event_type="ACCESS_REQUEST_APPROVED",
        entity_id=f"ACCESS-{current_user['patient_id']}-{req['doctor_id']}",
        actor_id=current_user["patient_id"],
        payload_hash=ledger.compute_sha256(f"REQ_APPROVED:{request_id}:{current_user['patient_id']}:{req['doctor_id']}"),
        metadata={
            "request_id": request_id,
            "doctor_id": req["doctor_id"],
            "permission_scope": updated.get("permission_scope") if updated else "full",
            "expires_at": updated.get("expires_at") if updated else None
        }
    )

    return {
        "message": f"Approved access for Dr. {doc['full_name']}.",
        "request": updated
    }


@app.post("/patient/access-requests/{request_id}/reject")
def reject_patient_access_request(
    request_id: int,
    payload: AccessRequestRejectPayload = AccessRequestRejectPayload(),
    current_user: Dict[str, Any] = Depends(require_patient)
):
    """Reject a pending doctor access request."""
    req = database.get_access_request_by_id(request_id)
    if not req or req.get("patient_id") != current_user["patient_id"]:
        raise HTTPException(status_code=404, detail="Access request not found.")
    if req.get("status") != "pending":
        raise HTTPException(status_code=400, detail=f"Access request has already been {req.get('status')}.")

    updated = database.respond_to_access_request(
        request_id=request_id,
        patient_id=current_user["patient_id"],
        approve=False,
        response_notes=payload.response_notes or ""
    )

    ledger.record_audit_event(
        event_type="ACCESS_REQUEST_REJECTED",
        entity_id=f"ACCESS-{current_user['patient_id']}-{req['doctor_id']}",
        actor_id=current_user["patient_id"],
        payload_hash=ledger.compute_sha256(f"REQ_REJECTED:{request_id}:{current_user['patient_id']}:{req['doctor_id']}"),
        metadata={"request_id": request_id, "doctor_id": req["doctor_id"]}
    )

    return {"message": "Doctor access request rejected.", "request": updated}


@app.get("/patient/notifications")
def get_patient_notifications(current_user: Dict[str, Any] = Depends(require_patient)):
    """Provide plain-English notifications of pending access requests and recent record activity."""
    pid = current_user["patient_id"]
    requests = database.get_patient_access_requests(pid)
    pending_reqs = [r for r in requests if r.get("status") == "pending"]

    pat_analyses = database.get_analyses(patient_id=pid)
    pat_analysis_ids = {f"ANALYSIS-{a['id']}" for a in pat_analyses}
    pat_docs = database.get_patient_documents(pid)
    pat_doc_ids = {f"DOCUMENT-{d['id']}" for d in pat_docs}

    all_events = ledger.get_audit_trail(limit=60)
    notifications = []
    for r in pending_reqs:
        notifications.append({
            "type": "pending_request",
            "title": f"Access Request from Dr. {r.get('doctor_name', r['doctor_id'])}",
            "message": f"Reason: {r.get('reason') or 'Clinical review'} (Requested scope: {r.get('permission_scope')}, {r.get('requested_duration_days')} days).",
            "timestamp": r.get("created_at"),
            "request_id": r.get("id")
        })

    friendly_event_map = {
        "DOCTOR_REPORT_ACCESSED": "A doctor viewed or downloaded your screening report",
        "DOCTOR_VIEWED_RECORDS": "A doctor viewed your screening history",
        "DOCTOR_DOCUMENT_ACCESSED": "A doctor downloaded your shared medical document",
        "DOCTOR_REVIEW_SAVED": "A doctor added observations and recommendations",
        "DOCTOR_ACCESS_GRANTED": "Doctor access permission granted",
        "DOCTOR_ACCESS_REVOKED": "Doctor access permission revoked",
        "ACCESS_REQUEST_APPROVED": "Doctor access request approved",
        "ACCESS_REQUEST_REJECTED": "Doctor access request rejected",
        "REPORT_GENERATED": "Screening PDF report generated",
        "DOCUMENT_UPLOADED": "Medical document encrypted and uploaded",
        "DOCUMENT_DOWNLOADED": "Medical document downloaded"
    }

    for ev in all_events:
        ent = ev.get("entity_id", "")
        actor = ev.get("actor_id", "")
        if actor == pid or ent in pat_analysis_ids or ent in pat_doc_ids or ent.startswith(f"ACCESS-{pid}-"):
            ev_type = ev.get("event_type", "")
            if ev_type in friendly_event_map:
                notifications.append({
                    "type": "activity",
                    "title": friendly_event_map[ev_type],
                    "message": f"Actor: {actor} • Record: {ent}",
                    "timestamp": ev.get("timestamp"),
                    "event_type": ev_type
                })
        if len(notifications) >= 20:
            break

    return {
        "pending_requests_count": len(pending_reqs),
        "notifications": notifications
    }


@app.delete("/patient/access-grants/{doctor_id}")
def revoke_patient_access_grant(
    doctor_id: str,
    current_user: Dict[str, Any] = Depends(require_patient)
):
    """Revoke doctor access to this patient's records immediately."""
    success = database.revoke_doctor_access(current_user["patient_id"], doctor_id)
    if not success:
        raise HTTPException(status_code=404, detail="Access grant not found or already revoked.")

    # Phase 4: Record consent revocation in cryptographic audit ledger
    revoke_payload_hash = ledger.compute_sha256(f"REVOKE:{current_user['patient_id']}:{doctor_id}")
    ledger.record_audit_event(
        event_type="DOCTOR_ACCESS_REVOKED",
        entity_id=f"ACCESS-{current_user['patient_id']}-{doctor_id}",
        actor_id=current_user["patient_id"],
        payload_hash=revoke_payload_hash,
        metadata={"doctor_id": doctor_id, "action": "revoked"}
    )

    return {"message": f"Access for doctor {doctor_id} has been revoked.", "status": "revoked"}


# ---------------------------------------------------------------------------
# Patient Medical Document Endpoints
# ---------------------------------------------------------------------------
SUPPORTED_DOC_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg"}
MAX_DOC_SIZE = 15 * 1024 * 1024  # 15 MB


@app.post("/patient/documents")
def upload_patient_document(
    file: UploadFile = File(...),
    document_type: str = Form("Medical Document"),
    description: str = Form(""),
    current_user: Dict[str, Any] = Depends(require_patient)
):
    """Securely upload and encrypt a patient medical document or prior report."""
    if not file.filename:
        raise HTTPException(status_code=400, detail="Please select a document file to upload.")

    orig_name = Path(file.filename).name
    ext = Path(orig_name).suffix.lower()
    if ext not in SUPPORTED_DOC_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported document format ({ext}). Supported formats: PDF, PNG, JPG, JPEG."
        )

    contents = read_upload_contents(file, MAX_DOC_SIZE)
    if not contents:
        raise HTTPException(status_code=400, detail="The uploaded document file is empty.")
    if len(contents) > MAX_DOC_SIZE:
        raise HTTPException(status_code=413, detail="File size exceeds the 15 MB limit.")

    mime_map = {
        ".pdf": "application/pdf",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg"
    }
    mime_type = mime_map.get(ext, "application/octet-stream")
    patient_id = current_user["patient_id"]
    safe_name = f"doc_{secrets.token_hex(4)}{ext}"

    doc_id = database.save_patient_document(
        patient_id=patient_id,
        filename=safe_name,
        original_name=orig_name,
        document_type=document_type.strip() or "Medical Document",
        description=description.strip(),
        file_size=len(contents),
        mime_type=mime_type
    )

    # Store encrypted in AES-256-GCM vault
    try:
        security_crypto.store_encrypted_artifact(
            artifact_type="document",
            analysis_id=doc_id,
            plaintext=contents,
            patient_id=patient_id
        )
    except Exception as vault_err:
        logger.warning("Could not store encrypted document in vault: %s", vault_err)

    # Record in cryptographic audit ledger
    doc_hash = hashlib.sha256(contents).hexdigest()
    ledger.record_audit_event(
        event_type="DOCUMENT_UPLOADED",
        entity_id=f"DOCUMENT-{doc_id}",
        actor_id=patient_id,
        payload_hash=doc_hash,
        metadata={
            "document_id": doc_id,
            "original_name": orig_name,
            "document_type": document_type,
            "file_size": len(contents)
        }
    )

    return {
        "message": "Document uploaded and encrypted securely.",
        "document_id": doc_id,
        "patient_id": patient_id,
        "original_name": orig_name,
        "document_type": document_type,
        "file_size": len(contents),
        "storage_encryption": "aes-256-gcm",
        "created_at": datetime.now().isoformat()
    }


@app.get("/patient/documents")
def list_patient_documents(current_user: Dict[str, Any] = Depends(require_patient)):
    """List all secure documents uploaded by the patient."""
    docs = database.get_patient_documents(current_user["patient_id"])
    return {"documents": docs, "total": len(docs)}


@app.get("/patient/documents/{doc_id}/download")
def download_patient_document(
    doc_id: int,
    current_user: Dict[str, Any] = Depends(require_patient)
):
    """Download and decrypt a patient's own document."""
    doc = database.get_patient_document_by_id(doc_id)
    if not doc or doc.get("patient_id") != current_user["patient_id"]:
        raise HTTPException(status_code=404, detail="Document not found.")

    try:
        plaintext = security_crypto.retrieve_decrypted_artifact("document", doc_id, current_user)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Could not decrypt document artifact: {exc}"
        )

    ledger.record_audit_event(
        event_type="DOCUMENT_DOWNLOADED",
        entity_id=f"DOCUMENT-{doc_id}",
        actor_id=current_user["patient_id"],
        payload_hash=ledger.compute_sha256(plaintext),
        metadata={"document_id": doc_id, "filename": doc.get("original_name")}
    )

    return Response(
        content=plaintext,
        media_type=doc.get("mime_type", "application/octet-stream"),
        headers={
            "Content-Disposition": f"attachment; filename=\"{doc.get('original_name', 'document.pdf')}\""
        }
    )


@app.delete("/patient/documents/{doc_id}")
def delete_patient_document_endpoint(
    doc_id: int,
    current_user: Dict[str, Any] = Depends(require_patient)
):
    """Delete a patient document."""
    doc = database.get_patient_document_by_id(doc_id)
    if not doc or doc.get("patient_id") != current_user["patient_id"]:
        raise HTTPException(status_code=404, detail="Document not found.")

    database.delete_patient_document(doc_id, current_user["patient_id"])
    return {"message": "Document removed successfully.", "document_id": doc_id}


# ---------------------------------------------------------------------------
# Phase 2: Doctor Profile & Authorized Patients
# ---------------------------------------------------------------------------
@app.get("/doctor/profile")
def get_doctor_profile(current_user: Dict[str, Any] = Depends(require_doctor)):
    prof = database.get_doctor_profile_by_user_id(current_user["id"])
    if not prof:
        raise HTTPException(status_code=404, detail="Doctor profile not found.")
    return {"profile": prof}


@app.put("/doctor/profile")
def update_doctor_profile_endpoint(
    req: DoctorProfileUpdateRequest,
    current_user: Dict[str, Any] = Depends(require_doctor)
):
    doc_id = current_user["doctor_id"]
    now_str = datetime.now().isoformat()
    update_data = {k: v for k, v in req.model_dump().items() if v is not None}
    if not update_data:
        raise HTTPException(status_code=400, detail="No fields provided to update.")

    fields = ["full_name", "license_number", "specialization", "hospital_clinic"]
    updates = []
    params = []
    for f in fields:
        if f in update_data:
            updates.append(f"{f} = ?")
            params.append(update_data[f])
    updates.append("updated_at = ?")
    params.append(now_str)
    params.append(doc_id)

    with database.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(f"UPDATE doctor_profiles SET {', '.join(updates)} WHERE doctor_id = ?", params)
        conn.commit()

    updated = database.get_doctor_profile_by_doctor_id(doc_id)
    return {"message": "Doctor profile updated successfully.", "profile": updated}


@app.get("/doctor/patients/lookup")
def doctor_lookup_patient(
    patient_id: str,
    current_user: Dict[str, Any] = Depends(require_doctor)
):
    """Exact Patient ID lookup for verified doctors to initiate an access request."""
    _require_verified_active_doctor(current_user)
    match = database.lookup_patient_for_request(patient_id.strip())
    if not match:
        return {"exists": False, "patient_id": patient_id.strip()}
    return match


@app.post("/doctor/access-requests")
def doctor_create_access_request(
    req: DoctorAccessRequestCreate,
    current_user: Dict[str, Any] = Depends(require_doctor)
):
    """Submit an explicit clinical access request to a patient by exact Patient ID."""
    _require_verified_active_doctor(current_user)
    doc_id = current_user["doctor_id"]
    patient = database.get_patient_profile_by_patient_id(req.patient_id.strip())
    if not patient:
        raise HTTPException(status_code=404, detail="Patient ID not found.")
    if req.permission_scope not in ("full", "screenings_only"):
        raise HTTPException(status_code=400, detail="Invalid permission scope.")

    request_id = database.create_access_request(
        doctor_id=doc_id,
        patient_id=patient["patient_id"],
        reason=req.reason.strip(),
        permission_scope=req.permission_scope,
        requested_duration_days=req.requested_duration_days,
    )
    ledger.record_audit_event(
        event_type="ACCESS_REQUEST_CREATED",
        entity_id=f"PATIENT-{patient['patient_id']}",
        actor_id=doc_id,
        payload_hash=ledger.compute_sha256(f"REQ_CREATED:{request_id}:{doc_id}:{patient['patient_id']}"),
        metadata={
            "patient_id": patient["patient_id"],
            "doctor_id": doc_id,
            "request_id": request_id,
            "permission_scope": req.permission_scope,
        },
    )
    return {
        "message": f"Access request sent to {patient['patient_id']}. Patient approval is required before access.",
        "request_id": request_id,
        "patient_id": patient["patient_id"],
        "status": "pending",
    }


@app.get("/doctor/access-requests")
def doctor_list_access_requests(current_user: Dict[str, Any] = Depends(require_doctor)):
    """List access requests submitted by this doctor."""
    _require_verified_active_doctor(current_user)
    reqs = database.get_doctor_access_requests(current_user["doctor_id"])
    return {"requests": reqs, "total": len(reqs)}


@app.get("/doctor/patients")
def get_authorized_patients(current_user: Dict[str, Any] = Depends(require_doctor)):
    """List all patients who have granted active consent to this doctor."""
    _require_verified_active_doctor(current_user)
    patients = database.get_doctor_authorized_patients(current_user["doctor_id"])
    return {"patients": patients, "total": len(patients)}


@app.get("/doctor/patients/{patient_id}/analyses")
def get_authorized_patient_analyses(
    patient_id: str,
    current_user: Dict[str, Any] = Depends(require_doctor)
):
    """Retrieve speech screenings for an authorized patient."""
    _require_verified_active_doctor(current_user)
    if not database.check_doctor_patient_access(current_user["doctor_id"], patient_id, required_scope="analyses"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Access denied: Patient {patient_id} has not granted active viewing consent to your doctor account."
        )
    patient_prof = database.get_patient_profile_by_patient_id(patient_id)
    analyses = database.get_analyses(patient_id=patient_id)
    access_details = database.get_doctor_patient_access_details(current_user["doctor_id"], patient_id)
    ledger.record_audit_event(
        event_type="DOCTOR_VIEWED_RECORDS",
        entity_id=f"PATIENT-{patient_id}",
        actor_id=current_user["doctor_id"],
        payload_hash=ledger.compute_sha256(f"VIEWED:{current_user['doctor_id']}:{patient_id}:{len(analyses)}"),
        metadata={"patient_id": patient_id, "record_count": len(analyses)},
    )
    return {
        "patient": patient_prof,
        "analyses": analyses,
        "total": len(analyses),
        "access_permissions": {
            "permission_scope": (access_details or {}).get("permission_scope", "full"),
            "allow_downloads": bool((access_details or {}).get("allow_downloads", 1)),
            "expires_at": (access_details or {}).get("expires_at"),
        },
    }


@app.get("/doctor/patients/{patient_id}/analyses/{analysis_id}")
def get_authorized_patient_analysis_detail(
    patient_id: str,
    analysis_id: int,
    current_user: Dict[str, Any] = Depends(require_doctor)
):
    """Retrieve detailed acoustic and linguistic features of an authorized patient analysis."""
    _require_verified_active_doctor(current_user)
    if not database.check_doctor_patient_access(current_user["doctor_id"], patient_id, required_scope="analyses"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Access denied: Patient {patient_id} has not granted active consent to your doctor account."
        )
    item = database.get_analysis_by_id(analysis_id)
    if not item or item.get("patient_id") != patient_id:
        raise HTTPException(status_code=404, detail="Analysis record not found for this patient.")
    return item


@app.get("/doctor/patients/{patient_id}/analyses/{analysis_id}/report")
def download_authorized_patient_report(
    patient_id: str,
    analysis_id: int,
    current_user: Dict[str, Any] = Depends(require_doctor)
):
    """Generate and stream PDF report for an authorized patient's analysis."""
    _require_verified_active_doctor(current_user)
    if not database.check_doctor_patient_access(current_user["doctor_id"], patient_id, required_scope="analyses", require_download=True):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Access denied: Download permission is disabled, expired, or not granted by Patient {patient_id}."
        )
    item = database.get_analysis_by_id(analysis_id)
    if not item or item.get("patient_id") != patient_id:
        raise HTTPException(status_code=404, detail="Analysis record not found for this patient.")

    # Phase 5: Retrieve through access-controlled AES-256-GCM decryption
    try:
        pdf_bytes = security_crypto.retrieve_decrypted_artifact("report", analysis_id, current_user)
    except FileNotFoundError:
        # Not yet vaulted: generate, encrypt under AES-256-GCM and store in vault
        pdf_bytes = generate_pdf_report(item)
        security_crypto.store_encrypted_artifact(
            artifact_type="report",
            analysis_id=analysis_id,
            plaintext=pdf_bytes,
            patient_id=patient_id
        )
    except PermissionError as pe:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(pe))
    except security_crypto.CryptographicIntegrityError as cie:
        raise HTTPException(
            status_code=500,
            detail=f"Cryptographic integrity error: Encrypted report corrupted or authentication tag mismatch ({cie})."
        )

    filename = f"Patient_{patient_id}_Screening_{analysis_id}.pdf"

    # Phase 4: Record doctor clinical report access in cryptographic audit ledger
    pdf_sha256 = ledger.compute_sha256(pdf_bytes)
    ledger.record_audit_event(
        event_type="DOCTOR_REPORT_ACCESSED",
        entity_id=f"ANALYSIS-{analysis_id}",
        actor_id=current_user["doctor_id"],
        payload_hash=pdf_sha256,
        metadata={
            "patient_id": patient_id,
            "analysis_id": analysis_id,
            "filename": filename,
            "action": "doctor_clinical_access"
        }
    )

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"'
        }
    )


@app.get("/doctor/patients/{patient_id}/documents")
def get_authorized_patient_documents(
    patient_id: str,
    current_user: Dict[str, Any] = Depends(require_doctor)
):
    """Retrieve shared medical documents for an authorized patient."""
    _require_verified_active_doctor(current_user)
    if not database.check_doctor_patient_access(current_user["doctor_id"], patient_id, required_scope="documents"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Access denied: Patient {patient_id} has not granted document access consent or access has expired."
        )
    docs = database.get_patient_documents(patient_id)
    return {"documents": docs, "total": len(docs)}


@app.get("/doctor/patients/{patient_id}/documents/{doc_id}/download")
def download_authorized_patient_document(
    patient_id: str,
    doc_id: int,
    current_user: Dict[str, Any] = Depends(require_doctor)
):
    """Decrypt and stream a patient medical document for an authorized doctor."""
    _require_verified_active_doctor(current_user)
    if not database.check_doctor_patient_access(current_user["doctor_id"], patient_id, required_scope="documents", require_download=True):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Access denied: Patient {patient_id} has not granted active document download consent or consent has expired."
        )
    doc = database.get_patient_document_by_id(doc_id)
    if not doc or doc.get("patient_id") != patient_id:
        raise HTTPException(status_code=404, detail="Document not found for this patient.")

    try:
        plaintext = security_crypto.retrieve_decrypted_artifact("document", doc_id, current_user)
    except PermissionError as pe:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(pe))
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Could not decrypt document artifact: {exc}"
        )

    # Record access in cryptographic audit ledger
    doc_sha256 = ledger.compute_sha256(plaintext)
    ledger.record_audit_event(
        event_type="DOCTOR_DOCUMENT_ACCESSED",
        entity_id=f"DOCUMENT-{doc_id}",
        actor_id=current_user["doctor_id"],
        payload_hash=doc_sha256,
        metadata={
            "patient_id": patient_id,
            "document_id": doc_id,
            "filename": doc.get("original_name")
        }
    )

    return Response(
        content=plaintext,
        media_type=doc.get("mime_type", "application/octet-stream"),
        headers={
            "Content-Disposition": f"attachment; filename=\"{doc.get('original_name', 'document.pdf')}\""
        }
    )


@app.post("/doctor/reviews")
def create_or_update_doctor_review(
    req: DoctorReviewRequest,
    current_user: Dict[str, Any] = Depends(require_doctor)
):
    """Submit clinical notes and recommendations for an authorized screening."""
    doc_id = current_user["doctor_id"]
    doc_prof = database.get_doctor_profile_by_doctor_id(doc_id)
    if not doc_prof or not doc_prof.get("is_verified", 0):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your doctor account is pending administrative verification. You cannot submit reviews yet."
        )

    analysis = database.get_analysis_by_id(req.analysis_id)
    if not analysis:
        raise HTTPException(status_code=404, detail="Screening record not found.")

    patient_id = analysis.get("patient_id")
    if not patient_id:
        raise HTTPException(status_code=400, detail="This screening has no associated patient.")

    if not database.check_doctor_patient_access(doc_id, patient_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: Patient has not granted active consent to your doctor account."
        )

    doctor_name = doc_prof.get("full_name") or current_user.get("username", "Doctor")
    review_id = database.save_doctor_review(
        analysis_id=req.analysis_id,
        patient_id=patient_id,
        doctor_id=doc_id,
        doctor_name=doctor_name,
        clinical_notes=req.clinical_notes.strip(),
        recommendations=req.recommendations.strip()
    )

    # Record in cryptographic audit ledger
    review_content = f"{req.clinical_notes}:{req.recommendations}".encode("utf-8")
    ledger.record_audit_event(
        event_type="DOCTOR_REVIEW_SAVED",
        entity_id=f"ANALYSIS-{req.analysis_id}",
        actor_id=doc_id,
        payload_hash=ledger.compute_sha256(review_content),
        metadata={
            "review_id": review_id,
            "analysis_id": req.analysis_id,
            "patient_id": patient_id,
            "doctor_name": doctor_name
        }
    )

    return {
        "message": "Clinical review and recommendations saved successfully.",
        "review_id": review_id,
        "analysis_id": req.analysis_id,
        "patient_id": patient_id,
        "doctor_name": doctor_name,
        "clinical_notes": req.clinical_notes.strip(),
        "recommendations": req.recommendations.strip()
    }


@app.get("/doctor/reviews/{analysis_id}")
def get_analysis_reviews(
    analysis_id: int,
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """Retrieve doctor reviews for a screening analysis (accessible to owner patient or authorized doctor)."""
    analysis = database.get_analysis_by_id(analysis_id)
    if not analysis:
        raise HTTPException(status_code=404, detail="Screening record not found.")

    pat_id = analysis.get("patient_id")
    if pat_id:
        if current_user["role"] == "patient" and current_user.get("patient_id") != pat_id:
            raise HTTPException(status_code=403, detail="Forbidden.")
        if current_user["role"] == "doctor" and not database.check_doctor_patient_access(current_user["doctor_id"], pat_id):
            raise HTTPException(status_code=403, detail="Forbidden.")

    reviews = database.get_doctor_reviews_by_analysis(analysis_id)
    return {"reviews": reviews, "total": len(reviews)}


@app.get("/patient/reviews")
def get_patient_reviews(current_user: Dict[str, Any] = Depends(require_patient)):
    """Retrieve all doctor reviews received on the patient's screenings."""
    reviews = database.get_doctor_reviews_by_patient(current_user["patient_id"])
    return {"reviews": reviews, "total": len(reviews)}


@app.get("/doctor/reviews")
def get_my_doctor_reviews(current_user: Dict[str, Any] = Depends(require_doctor)):
    """Retrieve all reviews submitted by the current doctor."""
    reviews = database.get_doctor_reviews_by_doctor(current_user["doctor_id"])
    return {"reviews": reviews, "total": len(reviews)}




@app.get("/api")
@app.get("/api/health")
def home():
    return {
        "message": "Cognitive Speech Analyzer API is running",
        "status": "ok",
        "version": "2.0.0"
    }


@app.get("/model-info")
def model_info():
    if not MODEL_PATH.exists():
        raise HTTPException(
            status_code=500,
            detail="Trained model file was not found.",
        )
    artifact = joblib.load(MODEL_PATH)
    meta = {}
    if METADATA_PATH.exists():
        try:
            with open(METADATA_PATH, "r", encoding="utf-8") as f:
                meta = json.load(f)
        except Exception as e:
            logger.warning("Could not read metadata json: %s", e)

    return {
        "model_type": artifact.get("model_type", "Voice Screening Model"),
        "version": artifact.get("version", "2.0.0-voice"),
        "feature_count": len(artifact.get("features", [])),
        "features": artifact.get("features", []),
        "dataset": artifact.get("dataset", "ADReSSo 2021 Diagnostic Challenge"),
        "training_sample_count": artifact.get("n_train", 133),
        "test_sample_count": artifact.get("n_test", 33),
        "class_balance": artifact.get("class_balance", {}),
        "cv_protocol": meta.get("cv_protocol", "5-Fold Stratified Cross-Validation"),
        "clinical_validation": False,
        "disclaimer": "Research prototype only. Voice alone cannot confirm or rule out Alzheimer's disease."
    }


@app.get("/system-health")
def system_health():
    import soundfile as sf
    import av
    history_count = len(database.get_analyses())
    current_model = NEW_MODEL_PATH if NEW_MODEL_PATH.exists() else OLD_MODEL_PATH
    return {
        "status": "ok",
        "backend_connected": True,
        "model_loaded": current_model.exists(),
        "model_path": str(current_model.name),
        "soundfile_version": sf.__version__,
        "libsndfile_version": getattr(sf, "__libsndfile_version__", "1.2.2"),
        "pyav_version": av.__version__,
        "supported_codecs": list(SUPPORTED_EXTENSIONS),
        "database_records": history_count,
    }


@app.post("/analyze-audio")
def analyze_audio(
    file: UploadFile = File(...),
    device_type: str = Form("Unspecified"),
    environment: str = Form("Unspecified"),
    passage_task: str = Form("Unspecified"),
    notes: str = Form(""),
    patient_id: Optional[str] = Form(None),
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_user)
):
    if not file.filename:
        raise HTTPException(
            status_code=400,
            detail="Please choose a voice recording file.",
        )

    # RBAC / Patient ID resolution: prevent spoofing
    assigned_patient_id = None
    if current_user:
        if current_user["role"] == "patient":
            # Authenticated patient always owns their recording
            assigned_patient_id = current_user.get("patient_id")
        elif current_user["role"] == "doctor":
            # Doctor administering test on behalf of a patient
            if patient_id:
                if not database.check_doctor_patient_access(current_user["doctor_id"], patient_id):
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Doctor {current_user['doctor_id']} does not have authorized access to patient {patient_id}."
                    )
                assigned_patient_id = patient_id
    elif patient_id:
        # Unauthenticated request cannot claim a patient ID
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required to assign screening to a specific patient ID."
        )

    filename = Path(file.filename).name
    ext = Path(filename).suffix.lower()

    if ext not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"We could not open this file type ({ext}). Please upload a WAV, MP3, M4A, AAC, OGG, FLAC, OPUS, WebM, MP4, or 3GP recording.",
        )

    contents = read_upload_contents(file, MAX_FILE_SIZE)

    if not contents:
        raise HTTPException(
            status_code=400,
            detail="This recording is empty. Please choose another voice file.",
        )

    if len(contents) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=413,
            detail="This recording exceeds 25 MB. Please choose a smaller recording.",
        )

    start_rss = _get_process_rss_mb()
    audio = None
    _log_mem_stage("request_start", start_rss)

    try:
        with _ANALYSIS_SEMAPHORE:
            # Universal audio decoding via soundfile + PyAV
            audio, sample_rate, duration = load_audio_file(contents, filename, target_sr=16000)
            _log_mem_stage("audio_decoded", start_rss)

            # Audio quality assessment
            quality = check_audio_quality(audio, sample_rate)

            if duration < 3.0:
                raise HTTPException(
                    status_code=400,
                    detail="This recording is too short. Please choose a recording at least 3 seconds long.",
                )

            # Extract acoustic features for model (order matches training schema)
            features = extract_features(audio, sample_rate=sample_rate)
            _log_mem_stage("features_extracted", start_rss)

            active_model_path = NEW_MODEL_PATH if NEW_MODEL_PATH.exists() else OLD_MODEL_PATH
            artifact = _get_model_artifact(active_model_path)
            feature_names = artifact["features"]

            missing = [name for name in feature_names if name not in features]
            if missing:
                raise ValueError(f"Missing required model features: {missing}")

            input_data = pd.DataFrame(
                [[features[name] for name in feature_names]],
                columns=feature_names,
            )

            prediction_id = int(artifact["model"].predict(input_data.values)[0])
            probabilities = artifact["model"].predict_proba(input_data.values)[0]
            label_mapping = artifact["label_mapping"]

            cn_score = round(float(probabilities[0]), 4)
            ad_score = round(float(probabilities[1]), 4)
            pred_label = label_mapping[prediction_id]

            # Generate real speech visual data (waveform, pitch contour, spectrogram, pauses)
            visuals = get_speech_visuals(audio, sample_rate)
            _log_mem_stage("visuals_done", start_rss)

            # Preprocessing metadata (no unused full-array copy allocated)
            prep_settings = get_preprocess_settings(audio, sample_rate)

            # Extract transcript and linguistic features (speech-to-text)
            transcription_info = transcribe_audio(audio, sample_rate)
            del audio
            audio = None
            gc.collect()
            _log_mem_stage("audio_released", start_rss)

            transcript_text = transcription_info.get("transcript", "")
            ling_features = extract_linguistic_features(
                transcript=transcript_text,
                duration_seconds=duration,
                confidence_score=transcription_info.get("confidence_score", 0.0),
                transcription_status=transcription_info.get("status", "error")
            )

            # Extended voice details summary (combines acoustic biomarkers)
            voice_details = {
                "duration_seconds": round(duration, 2),
                "speaking_ratio": visuals.get("speaking_ratio", 0.8),
                "total_pause_seconds": visuals.get("total_pause_seconds", 0.0),
                "pause_count": int(features.get("pause_count", visuals.get("pause_count", 0))),
                "pause_duration_mean": round(float(features.get("pause_duration_mean", 0.0)), 3),
                "pause_ratio": round(float(features.get("pause_ratio", 0.0)), 3),
                "pitch_mean_hz": round(float(features.get("pitch_mean", 0.0)), 1),
                "pitch_std_hz": round(float(features.get("pitch_std", 0.0)), 1),
                "f0_min_hz": round(float(features.get("f0_min", 0.0)), 1),
                "f0_max_hz": round(float(features.get("f0_max", 0.0)), 1),
                "jitter_local": round(float(features.get("jitter_local", 0.0)), 4),
                "shimmer_local": round(float(features.get("shimmer_local", 0.0)), 4),
                "hnr_mean_db": round(float(features.get("hnr_mean", 0.0)), 2),
                "rms_energy_mean": round(float(features.get("rms_mean", 0.0)), 4),
                "quiet_ratio": round(float(features.get("quiet_ratio", 0.0)), 3),
                "voiced_unvoiced_ratio": round(float(features.get("voiced_unvoiced_ratio", 0.0)), 3),
            }

            # Auto-save to local history database
            saved_features = dict(features)
            if transcription_info:
                saved_features["_transcription"] = transcription_info
            if ling_features:
                saved_features["_linguistic"] = ling_features

            session_metadata = {
                "device_type": device_type,
                "environment": environment,
                "passage_task": passage_task,
                "notes": notes,
                "snr_db": quality.get("snr_db"),
                "clipping_detected": quality.get("clipping_detected", False)
            }

            analysis_id = database.save_analysis(
                filename=filename,
                duration_seconds=round(duration, 2),
                prediction=pred_label,
                cn_score=cn_score,
                ad_score=ad_score,
                quality_status=quality["status"],
                features_dict=saved_features,
                visuals_dict=visuals,
                device_type=device_type,
                environment=environment,
                passage_task=passage_task,
                patient_id=assigned_patient_id,
                notes=notes,
                session_metadata=session_metadata
            )

            # Phase 4: Record analysis and feature hash in cryptographic audit ledger
            features_hash = ledger.compute_sha256(json.dumps(saved_features, sort_keys=True))
            ledger_event = ledger.record_audit_event(
                event_type="ANALYSIS_RECORDED",
                entity_id=f"ANALYSIS-{analysis_id}",
                actor_id=assigned_patient_id or (current_user["username"] if current_user else "ANONYMOUS"),
                payload_hash=features_hash,
                metadata={
                    "analysis_id": analysis_id,
                    "prediction": pred_label,
                    "quality_status": quality["status"],
                    "duration_seconds": round(duration, 2)
                }
            )

            # Phase 5: Encrypt audio recording under AES-256-GCM in secure vault
            try:
                security_crypto.store_encrypted_artifact(
                    artifact_type="audio",
                    analysis_id=analysis_id,
                    plaintext=contents,
                    patient_id=assigned_patient_id
                )
            except Exception as vault_err:
                logger.warning("Could not store encrypted audio in vault: %s", vault_err)
            finally:
                contents = b""

            return {
                "filename": filename,
                "duration_seconds": round(duration, 2),
                "status": "Analysis completed",
                "prediction": pred_label,
                "class_probabilities": {
                    "CN": cn_score,
                    "AD": ad_score
                },
                "clinical_validation": False,
                "warning": (
                    "Experimental speech pattern screening only. "
                    "This result is not a medical diagnosis or disease confirmation. "
                    "Please consult a doctor if you have health concerns."
                ),
                "analysis_id": analysis_id,
                "patient_id": assigned_patient_id,
                "recording_metadata": session_metadata,
                "quality": quality,
                "speech_visuals": visuals,
                "voice_details": voice_details,
                "transcription": transcription_info,
                "linguistic_features": ling_features,
                "preprocessing": prep_settings
            }

    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Error in analyze_audio: %s", exc)
        raise HTTPException(
            status_code=400,
            detail="We could not process this audio file. Please try another recording.",
        ) from exc
    finally:
        del audio, contents
        gc.collect()
        _log_mem_stage("request_complete", start_rss)


@app.post("/quality-check")
def audio_quality_check(file: UploadFile = File(...)):
    """Fast quality check without running the full machine learning inference."""
    if not file.filename:
        raise HTTPException(status_code=400, detail="Please choose an audio file.")

    contents = read_upload_contents(file, MAX_FILE_SIZE)

    try:
        audio, sample_rate, duration = load_audio_file(contents, file.filename, target_sr=16000)
        quality = check_audio_quality(audio, sample_rate)
        return quality
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Could not read audio quality: {exc}")


@app.post("/transcribe")
def transcribe_audio_endpoint(file: UploadFile = File(...)):
    """Speech-to-text endpoint with uncertainty disclosure."""
    contents = read_upload_contents(file, MAX_FILE_SIZE)

    try:
        audio, sample_rate, duration = load_audio_file(contents, file.filename or "rec.wav", target_sr=16000)
        res = transcribe_audio(audio, sample_rate)
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Transcription error: {exc}")


@app.get("/history")
def list_history(
    search: str = "",
    sort: str = "date_desc",
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    patient_id: Optional[str] = None,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_user)
):
    """Retrieve past screening history with Role-Based Access Control."""
    s = search if isinstance(search, str) else ""
    so = sort if isinstance(sort, str) else "date_desc"
    df = date_from if isinstance(date_from, str) else None
    dt = date_to if isinstance(date_to, str) else None

    if current_user:
        if current_user["role"] == "patient":
            # Strict patient data isolation: patient can ONLY view their own records
            items = database.get_analyses(
                search=s, sort_by=so, date_from=df, date_to=dt,
                patient_id=current_user["patient_id"]
            )
            return {
                "analyses": items,
                "total": len(items),
                "user_role": "patient",
                "patient_id": current_user["patient_id"]
            }
        elif current_user["role"] == "doctor":
            # If a specific patient_id is requested, verify doctor holds an active grant
            if patient_id:
                if not database.check_doctor_patient_access(current_user["doctor_id"], patient_id):
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Access denied. Patient has not granted consent to view records."
                    )
                items = database.get_analyses(search=s, sort_by=so, date_from=df, date_to=dt, patient_id=patient_id)
                return {"analyses": items, "total": len(items), "user_role": "doctor", "patient_id": patient_id}
            else:
                # Return records for all patients who granted active access to this doctor
                auth_patients = database.get_doctor_authorized_patients(current_user["doctor_id"])
                pat_ids = [p["patient_id"] for p in auth_patients]
                all_items = []
                for pid in pat_ids:
                    all_items.extend(database.get_analyses(search=s, sort_by=so, date_from=df, date_to=dt, patient_id=pid))
                return {"analyses": all_items, "total": len(all_items), "user_role": "doctor"}

    # Unauthenticated / Legacy access: only view unassigned legacy records
    items = database.get_analyses(search=s, sort_by=so, date_from=df, date_to=dt, patient_id="legacy")
    return {"analyses": items, "total": len(items), "user_role": "public_legacy"}


@app.get("/history/{analysis_id}")
def get_history_detail(
    analysis_id: int,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_user)
):
    item = database.get_analysis_by_id(analysis_id)
    if not item:
        raise HTTPException(status_code=404, detail="Analysis not found.")

    rec_pid = item.get("patient_id")
    if rec_pid:
        if not current_user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required to view patient records."
            )
        if current_user["role"] == "patient":
            if current_user.get("patient_id") != rec_pid:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Access denied: You can only view your own records."
                )
        elif current_user["role"] == "doctor":
            if not database.check_doctor_patient_access(current_user["doctor_id"], rec_pid):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Access denied: Patient {rec_pid} has not granted active consent."
                )
        else:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: Administrative or unprivileged roles do not grant automatic access to private patient records."
            )
    return item


@app.delete("/history/{analysis_id}")
def delete_history_item(
    analysis_id: int,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_user)
):
    item = database.get_analysis_by_id(analysis_id)
    if not item:
        raise HTTPException(status_code=404, detail="Analysis not found.")

    rec_pid = item.get("patient_id")
    if rec_pid:
        if not current_user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required to delete records."
            )
        if current_user["role"] == "doctor":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: Doctors cannot delete patient records."
            )
        if current_user["role"] != "patient" or current_user.get("patient_id") != rec_pid:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: Only the owning patient may delete their personal record."
            )

    success = database.delete_analysis(analysis_id)
    return {"message": "Record deleted successfully.", "id": analysis_id}


@app.delete("/history")
def clear_history(current_user: Optional[Dict[str, Any]] = Depends(get_optional_user)):
    if not current_user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required to delete history records."
        )
    if current_user["role"] == "patient":
        # Only delete this patient's analyses
        with database.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM analyses WHERE patient_id = ?", (current_user["patient_id"],))
            conn.commit()
            count = cursor.rowcount
        return {"message": f"Cleared {count} personal records.", "deleted_count": count}
    elif current_user["role"] == "doctor":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Doctors are not authorized to bulk delete records."
        )
    else:
        count = database.clear_all_analyses()
        return {"message": f"Cleared {count} past results.", "deleted_count": count}


@app.patch("/history/{analysis_id}/notes")
def update_analysis_notes(
    analysis_id: int,
    notes: str = Form(""),
    feedback: str = Form(""),
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_user)
):
    item = database.get_analysis_by_id(analysis_id)
    if not item:
        raise HTTPException(status_code=404, detail="Analysis not found.")

    rec_pid = item.get("patient_id")
    if rec_pid:
        if not current_user:
            raise HTTPException(status_code=401, detail="Authentication required to update notes.")
        if current_user["role"] == "patient" and current_user.get("patient_id") != rec_pid:
            raise HTTPException(status_code=403, detail="Forbidden: Cannot edit notes for another patient.")
        elif current_user["role"] == "doctor":
            if not database.check_doctor_patient_access(current_user["doctor_id"], rec_pid):
                raise HTTPException(status_code=403, detail="Forbidden: Patient has not granted active consent.")
        elif current_user["role"] != "patient":
            raise HTTPException(status_code=403, detail="Forbidden: Administrative role cannot edit private patient notes.")

    success = database.update_notes(analysis_id, notes, feedback)
    return {"message": "Notes saved successfully.", "id": analysis_id}


@app.get("/history/{analysis_id}/report")
def download_pdf_report(
    analysis_id: int,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_user)
):
    item = database.get_analysis_by_id(analysis_id)
    if not item:
        raise HTTPException(status_code=404, detail="Analysis not found.")

    if not current_user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required to download patient reports."
        )

    rec_pid = item.get("patient_id")
    if rec_pid:
        if current_user["role"] == "patient":
            if current_user.get("patient_id") != rec_pid:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Access denied: You can only download your own reports."
                )
        elif current_user["role"] == "doctor":
            if not database.check_doctor_patient_access(current_user["doctor_id"], rec_pid, require_download=True):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Access denied: Patient {rec_pid} has not granted active download consent."
                )
        else:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: Administrative role does not grant automatic access to private patient reports."
            )

    # Phase 5: Retrieve through access-controlled AES-256-GCM decryption
    try:
        pdf_bytes = security_crypto.retrieve_decrypted_artifact("report", analysis_id, current_user)
    except FileNotFoundError:
        # Not yet vaulted: generate, encrypt under AES-256-GCM and store in vault
        pdf_bytes = generate_pdf_report(item)
        security_crypto.store_encrypted_artifact(
            artifact_type="report",
            analysis_id=analysis_id,
            plaintext=pdf_bytes,
            patient_id=rec_pid
        )
    except PermissionError as pe:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(pe))
    except security_crypto.CryptographicIntegrityError as cie:
        raise HTTPException(
            status_code=500,
            detail=f"Cryptographic integrity error: Encrypted report corrupted or authentication tag mismatch ({cie})."
        )

    filename = f"VoiceCheck_Report_{analysis_id}.pdf"

    # Phase 4: Record report generation SHA-256 hash in cryptographic audit ledger
    pdf_sha256 = ledger.compute_sha256(pdf_bytes)
    ledger_actor = (
        current_user.get("patient_id")
        if (current_user and current_user.get("role") == "patient")
        else (current_user.get("username", "ANONYMOUS") if current_user else "PUBLIC_LEGACY")
    )
    ledger.record_audit_event(
        event_type="REPORT_GENERATED",
        entity_id=f"ANALYSIS-{analysis_id}",
        actor_id=ledger_actor,
        payload_hash=pdf_sha256,
        metadata={
            "analysis_id": analysis_id,
            "filename": filename,
            "patient_id": rec_pid
        }
    )

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"'
        }
    )



@app.get("/model-insights")
def model_insights():
    """Returns genuine feature importance values from the trained voice model."""
    top_features = []
    model_name = "Voice Screening Model"
    total_features = 45

    if FEATURE_IMPORTANCE_JSON.exists():
        try:
            with open(FEATURE_IMPORTANCE_JSON, "r", encoding="utf-8") as f:
                data = json.load(f)
                total_features = len(data)
                top_features = data[:15]
        except Exception as e:
            logger.warning("Could not load feature_importance.json: %s", e)

    if not top_features:
        fi_path = BASE_DIR / "outputs" / "feature_importance.csv"
        if fi_path.exists():
            df_fi = pd.read_csv(fi_path)
            df_fi.columns = ["feature", "importance"]
            total_features = len(df_fi)
            top_features = df_fi.head(15).to_dict(orient="records")

    if METADATA_PATH.exists():
        try:
            with open(METADATA_PATH, "r", encoding="utf-8") as f:
                meta = json.load(f)
                model_name = meta.get("model_name", model_name)
        except Exception:
            pass

    return {
        "model_name": model_name,
        "total_features": total_features,
        "top_features": top_features,
        "input_groups": [
            {"group": "Pitch & Intonation (F0)", "description": "Measures mean pitch, pitch range, and vocal dynamics."},
            {"group": "Vocal Stability (Jitter & Shimmer)", "description": "Measures micro-fluctuations in pitch and amplitude cycles."},
            {"group": "Harmonics-to-Noise Ratio (HNR)", "description": "Measures vocal clarity versus breathiness or turbulence."},
            {"group": "Pauses & Silences", "description": "Measures pause frequency, duration, and hesitation ratio."},
            {"group": "Sound Energy (RMS)", "description": "Measures speech loudness consistency and dynamics."},
            {"group": "Spectral Timbre (MFCCs)", "description": "13 coefficients capturing phonetic vocal tract timbre."}
        ]
    }


@app.get("/model-evaluation")
def model_evaluation():
    """Returns genuine cross-validation and held-out test evaluation metrics."""
    if METADATA_PATH.exists():
        try:
            with open(METADATA_PATH, "r", encoding="utf-8") as f:
                meta = json.load(f)

            test_m = meta.get("test_metrics", {})
            cv_res = meta.get("cv_results", {})
            cm = test_m.get("confusion_matrix", {})

            models_compared = []
            for name, r in cv_res.items():
                ba_info = r.get("cv_balanced_accuracy", {})
                mean_ba = ba_info.get("mean", 0.0) * 100
                std_ba = ba_info.get("std", 0.0) * 100
                f1 = r.get("cv_f1_mean", 0.0) * 100
                auc = r.get("cv_roc_auc_mean", 0.0) * 100
                models_compared.append({
                    "name": name,
                    "balanced_accuracy": f"{mean_ba:.1f}% (+/-{std_ba:.1f}%)",
                    "f1_score": f"{f1:.1f}%",
                    "roc_auc": f"{auc:.1f}%"
                })

            return {
                "evaluation_protocol": meta.get("cv_protocol", "5-Fold Stratified Cross-Validation"),
                "dataset_name": meta.get("dataset", "ADReSSo 2021 Diagnostic Challenge"),
                "selected_model": meta.get("model_name", "Logistic Regression"),
                "held_out_accuracy": test_m.get("accuracy", 0.576),
                "balanced_accuracy": test_m.get("balanced_accuracy", 0.574),
                "sensitivity_recall_ad": test_m.get("sensitivity_ad_recall", 0.647),
                "specificity_recall_cn": test_m.get("specificity_cn_recall", 0.500),
                "precision": test_m.get("precision", 0.579),
                "f1_score": test_m.get("f1_score", 0.611),
                "roc_auc": test_m.get("roc_auc", 0.665),
                "confusion_matrix": cm,
                "models_compared": models_compared,
                "notes": (
                    "Evaluated on 45 acoustic features from voice recordings without demographic or clinical metadata. "
                    "Held-out test set consists of 33 completely unseen participants."
                )
            }
        except Exception as e:
            logger.warning("Could not read model_metadata.json: %s", e)

    # Fallback to defaults if metadata not present
    return {
        "evaluation_protocol": "5-Fold Stratified Cross-Validation (Participant-Level)",
        "dataset_name": "ADReSSo 2021 Diagnostic Challenge",
        "selected_model": "Logistic Regression",
        "balanced_accuracy": 0.698,
        "sensitivity_recall_ad": 0.647,
        "specificity_recall_cn": 0.500,
        "confusion_matrix": {
            "true_negatives_cn": 8,
            "false_positives_ad": 8,
            "false_negatives_cn": 6,
            "true_positives_ad": 11
        },
        "models_compared": [
            {"name": "Logistic Regression", "balanced_accuracy": "69.8% (+/-6.6%)", "f1_score": "70.7%", "roc_auc": "77.4%"},
            {"name": "Random Forest", "balanced_accuracy": "65.2% (+/-6.0%)", "f1_score": "67.2%", "roc_auc": "71.0%"},
            {"name": "Support Vector Machine (SVM)", "balanced_accuracy": "63.3% (+/-9.0%)", "f1_score": "61.8%", "roc_auc": "69.0%"}
        ],
        "notes": "Evaluated on voice recordings without demographic or clinical metadata."
    }


@app.get("/dataset-info")
def dataset_info():
    """Returns details and summary statistics of the ADReSSo21 research dataset."""
    prep_csv = BASE_DIR / "outputs" / "prepared_dataset.csv"
    if not prep_csv.exists():
        prep_csv = BASE_DIR / "outputs" / "voice_features.csv"

    if prep_csv.exists():
        df = pd.read_csv(prep_csv)
        total = len(df)
        label_col = "label" if "label" in df.columns else "dx"
        ad_count = int((df[label_col].astype(str).str.upper() == "AD").sum())
        cn_count = int((df[label_col].astype(str).str.upper() == "CN").sum())
        dur_col = "duration_seconds"
        avg_dur = round(float(df[dur_col].mean()), 1) if dur_col in df.columns else 78.6
        min_dur = round(float(df[dur_col].min()), 1) if dur_col in df.columns else 22.8
        max_dur = round(float(df[dur_col].max()), 1) if dur_col in df.columns else 268.5
    else:
        total, ad_count, cn_count = 166, 87, 79
        avg_dur, min_dur, max_dur = 78.6, 22.8, 268.5

    return {
        "name": "ADReSSo 2021 (Alzheimer's Dementia Recognition through Spontaneous Speech)",
        "total_recordings": total,
        "control_group_count": cn_count,
        "cognitive_change_count": ad_count,
        "task_description": "Cookie Theft Picture Description Spontaneous Speech Task",
        "average_duration_seconds": avg_dur,
        "min_duration_seconds": min_dur,
        "max_duration_seconds": max_dur,
        "privacy_and_licensing": "Data accessed and processed locally according to DementiaBank research data sharing guidelines."
    }


@app.get("/settings")
def get_user_settings():
    return database.get_settings()


@app.post("/settings")
def save_user_settings(payload: Dict[str, str]):
    updated = database.update_settings(payload)
    return {"message": "Settings saved successfully.", "settings": updated}


@app.post("/batch-analyze")
def batch_analyze(files: List[UploadFile] = File(...)):
    """Analyze multiple recordings in a single batch with individual and summary results."""
    if not files:
        raise HTTPException(status_code=400, detail="Please upload at least one recording.")

    if len(files) > 10:
        raise HTTPException(status_code=400, detail="Maximum 10 files allowed per batch check.")

    active_model_path = NEW_MODEL_PATH if NEW_MODEL_PATH.exists() else OLD_MODEL_PATH
    artifact = joblib.load(active_model_path)
    feature_names = artifact["features"]
    label_mapping = artifact["label_mapping"]

    results = []
    ad_count = 0
    cn_count = 0

    for file in files:
        fname = Path(file.filename).name
        ext = Path(fname).suffix.lower()

        if ext not in SUPPORTED_EXTENSIONS:
            results.append({
                "filename": fname,
                "status": "Error",
                "error": f"Unsupported format ({ext})"
            })
            continue

        try:
            content = read_upload_contents(file, MAX_FILE_SIZE)

            audio, sr, dur = load_audio_file(content, fname, target_sr=16000)
            if dur < 3.0:
                results.append({
                    "filename": fname,
                    "status": "Error",
                    "error": "Recording too short (< 3 seconds)"
                })
                continue

            features = extract_features(audio, sample_rate=sr)
            input_df = pd.DataFrame([[features[n] for n in feature_names]], columns=feature_names)
            pred_id = int(artifact["model"].predict(input_df.values)[0])
            probs = artifact["model"].predict_proba(input_df.values)[0]

            pred_label = label_mapping[pred_id]
            cn_score = round(float(probs[0]), 4)
            ad_score = round(float(probs[1]), 4)

            if pred_label == "AD":
                ad_count += 1
            else:
                cn_count += 1

            quality = check_audio_quality(audio, sr)
            visuals = get_speech_visuals(audio, sr)

            rec_id = database.save_analysis(
                filename=fname,
                duration_seconds=round(dur, 2),
                prediction=pred_label,
                cn_score=cn_score,
                ad_score=ad_score,
                quality_status=quality["status"],
                features_dict=features,
                visuals_dict=visuals
            )

            results.append({
                "filename": fname,
                "analysis_id": rec_id,
                "status": "Completed",
                "duration_seconds": round(dur, 2),
                "prediction": pred_label,
                "cn_score": cn_score,
                "ad_score": ad_score,
                "quality_status": quality["status"]
            })
        except Exception as e:
            results.append({
                "filename": fname,
                "status": "Error",
                "error": str(e)
            })

    return {
        "total_files": len(files),
        "successful_checks": cn_count + ad_count,
        "typical_pattern_count": cn_count,
        "cognitive_change_pattern_count": ad_count,
        "results": results
    }


# ---------------------------------------------------------------------------
# Administrative Dashboard & Doctor Verification Endpoints
# ---------------------------------------------------------------------------

@app.get("/admin/doctors")
def admin_list_doctors(_admin: Dict[str, Any] = Depends(require_admin_access)):
    """List all registered doctors and their verification/active statuses."""
    doctors = database.list_all_doctors_admin()
    return {"doctors": doctors, "total": len(doctors)}


@app.post("/admin/doctors/{doctor_id}/verify")
def admin_verify_doctor(
    doctor_id: str,
    x_admin_secret: Optional[str] = Header(None, alias="X-Admin-Secret"),
    admin_secret_param: Optional[str] = Query(None, alias="x_admin_secret"),
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_user)
):
    """Admin-only endpoint to verify (activate) a doctor account.
    Requires either: a valid admin JWT with role='admin', or the ADMIN_SECRET header.
    """
    authorized = bool(current_user and current_user.get("role") == "admin")
    if not authorized and _verify_admin_secret_value(x_admin_secret or admin_secret_param):
        authorized = True
    if not authorized:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin authorization required to verify doctor accounts."
        )

    doc = database.get_doctor_profile_by_doctor_id(doctor_id)
    if not doc:
        raise HTTPException(status_code=404, detail=f"Doctor {doctor_id} not found.")

    database.verify_doctor(doctor_id)

    verify_payload_hash = ledger.compute_sha256(f"VERIFIED:{doctor_id}")
    ledger.record_audit_event(
        event_type="DOCTOR_VERIFIED",
        entity_id=f"DOCTOR-{doctor_id}",
        actor_id=current_user.get("username", "ADMIN") if current_user else "ADMIN",
        payload_hash=verify_payload_hash,
        metadata={"doctor_id": doctor_id, "is_verified": True}
    )

    return {
        "message": f"Doctor {doctor_id} ({doc['full_name']}) has been verified.",
        "doctor_id": doctor_id,
        "is_verified": True
    }


@app.post("/admin/doctors/{doctor_id}/{action}")
def admin_manage_doctor(
    doctor_id: str,
    action: str,
    req: AdminDoctorActionRequest = AdminDoctorActionRequest(),
    admin_user: Dict[str, Any] = Depends(require_admin_access)
):
    """Admin-only endpoint to reject, suspend, or activate a doctor account."""
    act = action.strip().lower()
    if act not in ("reject", "suspend", "activate"):
        raise HTTPException(status_code=400, detail="Unsupported action. Use reject, suspend, or activate.")

    updated = database.update_doctor_admin_status(doctor_id, act, req.notes or "")
    if not updated:
        raise HTTPException(status_code=404, detail=f"Doctor {doctor_id} not found.")

    event_name = {
        "reject": "DOCTOR_REJECTED",
        "suspend": "DOCTOR_SUSPENDED",
        "activate": "DOCTOR_ACTIVATED"
    }[act]
    ledger.record_audit_event(
        event_type=event_name,
        entity_id=f"DOCTOR-{doctor_id}",
        actor_id=admin_user.get("username", "ADMIN"),
        payload_hash=ledger.compute_sha256(f"{event_name}:{doctor_id}"),
        metadata={"doctor_id": doctor_id, "action": act, "verification_status": updated.get("verification_status")}
    )

    return {
        "message": f"Doctor {doctor_id} status updated: {updated.get('verification_status')}.",
        "doctor": updated
    }


@app.get("/admin/users")
def admin_list_users(_admin: Dict[str, Any] = Depends(require_admin_access)):
    """List user accounts metadata (non-PHI, no password hashes)."""
    users = database.list_all_users_admin()
    return {"users": users, "total": len(users)}


@app.post("/admin/users/{user_id}/status")
def admin_set_user_status(
    user_id: int,
    req: AdminUserStatusRequest,
    admin_user: Dict[str, Any] = Depends(require_admin_access)
):
    """Activate or deactivate a non-admin user account."""
    target = database.get_user_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User account not found.")
    if target.get("role") == "admin":
        raise HTTPException(status_code=400, detail="Cannot deactivate an administrator account.")

    database.set_user_active_status(user_id, 1 if req.is_active else 0)
    ev_type = "USER_ACCOUNT_ACTIVATED" if req.is_active else "USER_ACCOUNT_SUSPENDED"
    ledger.record_audit_event(
        event_type=ev_type,
        entity_id=f"USER-{user_id}",
        actor_id=admin_user.get("username", "ADMIN"),
        payload_hash=ledger.compute_sha256(f"{ev_type}:{user_id}"),
        metadata={"target_user_id": user_id, "is_active": req.is_active}
    )
    return {"message": f"User #{user_id} account status updated.", "is_active": req.is_active}


@app.get("/admin/security-summary")
def admin_security_summary(_admin: Dict[str, Any] = Depends(require_admin_access)):
    """Administrative system health, vault summary, and audit chain integrity (zero PHI)."""
    chain = ledger.verify_ledger_chain()
    vault = security_crypto.get_vault_summary()
    users = database.list_all_users_admin()
    doctors = database.list_all_doctors_admin()
    events = ledger.get_audit_trail(limit=30)
    return {
        "ledger_integrity": chain,
        "vault_status": vault,
        "counts": {
            "total_users": len(users),
            "patients": sum(1 for u in users if u.get("role") == "patient"),
            "doctors": len(doctors),
            "pending_doctors": sum(1 for d in doctors if int(d.get("is_verified", 0)) == 0 and d.get("verification_status") != "suspended"),
            "verified_doctors": sum(1 for d in doctors if int(d.get("is_verified", 0)) == 1 and int(d.get("is_active", 1)) == 1),
        },
        "recent_security_events": events
    }


# ---------------------------------------------------------------------------
# Phase 3: Longitudinal Screening Comparison Endpoints
# ---------------------------------------------------------------------------

LONGITUDINAL_DISCLAIMER = (
    "These screening results are experimental and cannot diagnose any medical condition. "
    "Changes in acoustic speech metrics may reflect recording conditions, microphone type, "
    "ambient noise, or speaker fatigue rather than cognitive changes. "
    "Consult a qualified healthcare professional for medical evaluation."
)

LONGITUDINAL_METRICS = [
    "f0_mean", "f0_std", "jitter_local", "shimmer_local", "hnr_mean",
    "pause_duration_mean", "pause_ratio", "word_count", "ttr",
    "filler_pct", "wpm", "cn_score", "ad_score"
]


def _extract_longitudinal_metrics(analysis: dict) -> dict:
    """Extract the standard set of longitudinal comparison metrics from a saved analysis."""
    features = analysis.get("features", {})
    ling = features.get("_linguistic", {})
    snr = analysis.get("session_metadata", {}).get("snr_db")
    return {
        "f0_mean": features.get("pitch_mean"),
        "f0_std": features.get("pitch_std"),
        "jitter_local": features.get("jitter_local"),
        "shimmer_local": features.get("shimmer_local"),
        "hnr_mean": features.get("hnr_mean"),
        "pause_duration_mean": features.get("pause_duration_mean"),
        "pause_ratio": features.get("pause_ratio"),
        "word_count": ling.get("word_count"),
        "ttr": ling.get("type_token_ratio"),
        "filler_pct": ling.get("filler_percentage"),
        "wpm": ling.get("words_per_minute"),
        "cn_score": analysis.get("cn_score"),
        "ad_score": analysis.get("ad_score"),
        "snr_db": snr,
    }


def _build_session_summary(analysis: dict) -> dict:
    """Build a compact session summary dict suitable for longitudinal responses."""
    metrics = _extract_longitudinal_metrics(analysis)
    return {
        "id": analysis["id"],
        "filename": analysis.get("filename", ""),
        "created_at": analysis.get("created_at", ""),
        "prediction": analysis.get("prediction", ""),
        "cn_score": analysis.get("cn_score"),
        "ad_score": analysis.get("ad_score"),
        "quality_status": analysis.get("quality_status", ""),
        "device_type": analysis.get("device_type", "Unspecified"),
        "environment": analysis.get("environment", "Unspecified"),
        "passage_task": analysis.get("passage_task", "Unspecified"),
        "session_metadata": analysis.get("session_metadata", {}),
        "metrics": metrics,
    }


def _compute_delta(val_a, val_b):
    """Return (delta, delta_pct) or (None, None) when either value is missing."""
    if val_a is None or val_b is None:
        return None, None
    try:
        delta = round(float(val_b) - float(val_a), 6)
        delta_pct = round((delta / float(val_a)) * 100, 2) if float(val_a) != 0 else None
        return delta, delta_pct
    except (TypeError, ValueError, ZeroDivisionError):
        return None, None


def _condition_warnings(session_a: dict, session_b: dict) -> List[str]:
    """Return human-readable warnings when recording conditions changed between sessions."""
    warnings = []
    for field, label in [
        ("environment", "Recording environment"),
        ("device_type", "Recording device"),
        ("passage_task", "Speech task / passage"),
    ]:
        a_val = session_a.get(field, "Unspecified")
        b_val = session_b.get(field, "Unspecified")
        if a_val and b_val and a_val != b_val and "Unspecified" not in (a_val, b_val):
            warnings.append(f"{label} changed: '{a_val}' → '{b_val}'")

    snr_a = session_a.get("metrics", {}).get("snr_db")
    snr_b = session_b.get("metrics", {}).get("snr_db")
    if snr_a is not None and snr_b is not None:
        try:
            if abs(float(snr_b) - float(snr_a)) > 5.0:
                warnings.append(
                    f"Signal-to-noise ratio changed by more than 5 dB "
                    f"({snr_a:.1f} dB → {snr_b:.1f} dB). "
                    "Acoustic differences may reflect recording conditions."
                )
        except (TypeError, ValueError):
            pass

    q_a = session_a.get("quality_status", "")
    q_b = session_b.get("quality_status", "")
    if q_a and q_b and q_a != q_b:
        warnings.append(f"Audio quality status changed: '{q_a}' → '{q_b}'")

    return warnings


def _assert_longitudinal_access(
    patient_id: str,
    current_user: Optional[Dict[str, Any]],
    require_download: bool = False
):
    """Raise 401/403 if the caller is not allowed to access this patient's longitudinal data."""
    if not current_user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required to access longitudinal records."
        )
    if current_user["role"] == "patient":
        if current_user.get("patient_id") != patient_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You can only access your own longitudinal records."
            )
    elif current_user["role"] == "doctor":
        if not database.check_doctor_patient_access(
            current_user.get("doctor_id", ""),
            patient_id,
            require_download=require_download
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Access denied: Verified active consent from patient {patient_id} is required."
            )
    else:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: Administrative or unprivileged role cannot view private longitudinal records."
        )


@app.get("/patients/{patient_id}/longitudinal")
def get_longitudinal_sessions(
    patient_id: str,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_user)
):
    """Return all speech screening sessions for a patient in chronological order.
    Access: authenticated patient (own records) OR doctor with active consent grant.
    """
    _assert_longitudinal_access(patient_id, current_user)

    # Verify patient exists
    patient_prof = database.get_patient_profile_by_patient_id(patient_id)
    if not patient_prof:
        raise HTTPException(status_code=404, detail=f"Patient {patient_id} not found.")

    sessions_raw = database.get_patient_sessions_chronological(patient_id)
    sessions = [_build_session_summary(s) for s in sessions_raw]

    return {
        "patient_id": patient_id,
        "total_sessions": len(sessions),
        "sessions": sessions,
        "disclaimer": LONGITUDINAL_DISCLAIMER,
    }


def _compute_comparison_payload(patient_id: str, session_ids: Optional[str]) -> Dict[str, Any]:
    """Shared longitudinal comparison calculation for JSON API and downloadable PDF report."""
    patient_prof = database.get_patient_profile_by_patient_id(patient_id)
    if not patient_prof:
        raise HTTPException(status_code=404, detail=f"Patient {patient_id} not found.")

    if not session_ids:
        raise HTTPException(
            status_code=400,
            detail="Please provide session_ids as a comma-separated list (e.g. ?session_ids=1,3)."
        )
    try:
        id_list = [int(x.strip()) for x in session_ids.split(",") if x.strip()]
    except ValueError:
        raise HTTPException(status_code=400, detail="session_ids must be integers separated by commas.")

    if len(id_list) < 2:
        raise HTTPException(status_code=400, detail="Please provide at least 2 session IDs to compare.")

    seen = set()
    unique_ids = []
    for sid in id_list:
        if sid not in seen:
            unique_ids.append(sid)
            seen.add(sid)

    sessions_raw = database.get_sessions_by_ids(unique_ids, patient_id)
    if len(sessions_raw) < 2:
        raise HTTPException(
            status_code=404,
            detail="Fewer than 2 valid sessions were found for the given IDs and patient."
        )

    sessions = [_build_session_summary(s) for s in sessions_raw]
    comparisons = []
    for i in range(len(sessions) - 1):
        sess_a = sessions[i]
        sess_b = sessions[i + 1]
        metrics_a = sess_a["metrics"]
        metrics_b = sess_b["metrics"]

        metric_keys = [
            "f0_mean", "f0_std", "jitter_local", "shimmer_local", "hnr_mean",
            "pause_duration_mean", "pause_ratio", "word_count", "ttr",
            "filler_pct", "wpm", "cn_score", "ad_score",
        ]
        metrics_comparison = {}
        for key in metric_keys:
            val_a = metrics_a.get(key)
            val_b = metrics_b.get(key)
            delta, delta_pct = _compute_delta(val_a, val_b)
            metrics_comparison[key] = {
                "session_a": val_a,
                "session_b": val_b,
                "delta": delta,
                "delta_pct": delta_pct,
            }

        comparisons.append({
            "session_a_id": sess_a["id"],
            "session_b_id": sess_b["id"],
            "session_a_date": sess_a["created_at"],
            "session_b_date": sess_b["created_at"],
            "metrics": metrics_comparison,
            "condition_warnings": _condition_warnings(sess_a, sess_b),
        })

    return {
        "patient_id": patient_id,
        "patient_profile": patient_prof,
        "total_sessions": len(sessions),
        "sessions": sessions,
        "comparisons": comparisons,
        "disclaimer": LONGITUDINAL_DISCLAIMER,
    }


@app.get("/patients/{patient_id}/compare")
def compare_longitudinal_sessions(
    patient_id: str,
    session_ids: Optional[str] = Query(None, description="Comma-separated list of session IDs to compare"),
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_user)
):
    """Compare two or more screening sessions side-by-side with delta calculations.
    Access: authenticated patient (own records) OR verified doctor with active consent grant.
    Query param: session_ids=1,3,5 (comma-separated analysis IDs)
    """
    _assert_longitudinal_access(patient_id, current_user)
    payload = _compute_comparison_payload(patient_id, session_ids)
    payload.pop("patient_profile", None)
    return payload


@app.get("/patients/{patient_id}/compare/report")
def download_comparison_report_pdf(
    patient_id: str,
    session_ids: Optional[str] = Query(None, description="Comma-separated list of session IDs to compare"),
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_user)
):
    """Generate and stream a downloadable PDF report comparing multiple longitudinal screenings."""
    _assert_longitudinal_access(patient_id, current_user, require_download=True)
    payload = _compute_comparison_payload(patient_id, session_ids)
    patient_prof = payload.pop("patient_profile", None)
    pdf_bytes = generate_comparison_pdf_report(payload, patient_prof)

    actor_id = (
        current_user.get("doctor_id")
        if current_user and current_user.get("role") == "doctor"
        else (current_user.get("patient_id") if current_user else "SYSTEM")
    )
    ledger.record_audit_event(
        event_type="COMPARISON_REPORT_DOWNLOADED",
        entity_id=f"COMPARE-{patient_id}",
        actor_id=actor_id or "SYSTEM",
        payload_hash=ledger.compute_sha256(pdf_bytes),
        metadata={"patient_id": patient_id, "session_ids": session_ids}
    )

    filename = f"VoiceCheck_Comparison_{patient_id}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'}
    )


# ---------------------------------------------------------------------------
# Phase 4: Blockchain-Secured Audit Trail & Cryptographic Verification Endpoints
# ---------------------------------------------------------------------------

@app.get("/audit/ledger/integrity")
def get_ledger_integrity(
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_user)
):
    """
    Validates the entire cryptographic SHA-256 hash chain from Genesis block to head.
    Returns whether any block has been modified, tampered with, or deleted.
    """
    if not current_user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required to inspect ledger integrity."
        )
    return ledger.verify_ledger_chain()


@app.get("/audit/trail")
def get_audit_trail_endpoint(
    entity_id: Optional[str] = None,
    event_type: Optional[str] = None,
    limit: int = 50,
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """
    Retrieve tamper-evident audit ledger entries with Role-Based Access Control.
    - Patients: only view events tied to their own patient ID or their analyses.
    - Doctors: view events for their own doctor ID and authorized patients.
    - Admins: view complete system ledger.
    """
    role = current_user.get("role")
    all_events = ledger.get_audit_trail(entity_id=entity_id, event_type=event_type, limit=limit * 2)

    if role == "admin":
        filtered = all_events[:limit]
    elif role == "patient":
        pid = current_user.get("patient_id")
        pat_analyses = database.get_analyses(patient_id=pid)
        pat_docs = database.get_patient_documents(pid)
        pat_entity_ids = {f"ANALYSIS-{a['id']}" for a in pat_analyses}
        pat_entity_ids.update({f"DOCUMENT-{d['id']}" for d in pat_docs})
        pat_entity_ids.add(f"COMPARE-{pid}")
        filtered = []
        for e in all_events:
            ent = e.get("entity_id", "")
            actor = e.get("actor_id", "")
            if actor == pid or ent in pat_entity_ids or ent.startswith(f"ACCESS-{pid}-"):
                filtered.append(e)
            if len(filtered) >= limit:
                break
    elif role == "doctor":
        did = current_user.get("doctor_id")
        auth_patients = database.get_doctor_authorized_patients(did)
        auth_pids = {p["patient_id"] for p in auth_patients}
        auth_entity_ids = set()
        for p in auth_pids:
            for a in database.get_analyses(patient_id=p):
                auth_entity_ids.add(f"ANALYSIS-{a['id']}")
            for d in database.get_patient_documents(p):
                auth_entity_ids.add(f"DOCUMENT-{d['id']}")
            auth_entity_ids.add(f"ACCESS-{p}-{did}")
            auth_entity_ids.add(f"COMPARE-{p}")

        filtered = []
        for e in all_events:
            ent = e.get("entity_id", "")
            actor = e.get("actor_id", "")
            if actor == did or ent in auth_entity_ids:
                filtered.append(e)
            if len(filtered) >= limit:
                break
    else:
        filtered = []

    return {
        "total": len(filtered),
        "user_role": role,
        "channel_id": "cognitive-speech-channel",
        "trail": filtered
    }


@app.post("/audit/verify-report/{analysis_id}")
def verify_report_authenticity(
    analysis_id: int,
    file: Optional[UploadFile] = File(None),
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_user)
):
    """
    Cryptographically verify whether a downloaded report PDF has been modified or tampered with.
    Recalculates the SHA-256 digest of the provided file (or freshly generated report)
    and verifies it against the immutable audit ledger block.
    """
    item = database.get_analysis_by_id(analysis_id)
    if not item:
        raise HTTPException(status_code=404, detail="Analysis not found.")

    rec_pid = item.get("patient_id")
    if rec_pid:
        if not current_user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required to verify patient reports."
            )
        if current_user["role"] == "patient":
            if current_user.get("patient_id") != rec_pid:
                raise HTTPException(status_code=403, detail="Forbidden: You can only verify your own reports.")
        elif current_user["role"] == "doctor":
            if not database.check_doctor_patient_access(current_user["doctor_id"], rec_pid):
                raise HTTPException(status_code=403, detail="Forbidden: Patient has not granted active consent.")
        else:
            raise HTTPException(status_code=403, detail="Forbidden: Administrative role does not verify private patient reports.")

    if file and file.filename:
        file_bytes = read_upload_contents(file, MAX_FILE_SIZE)
    else:
        # Phase 5: Retrieve through access-controlled decryption from vault if present
        try:
            file_bytes = security_crypto.retrieve_decrypted_artifact("report", analysis_id, current_user)
        except (FileNotFoundError, PermissionError):
            file_bytes = generate_pdf_report(item)

    verification = ledger.verify_report_integrity(analysis_id, file_bytes)
    ledger.record_audit_event(
        event_type="REPORT_INTEGRITY_VERIFIED",
        entity_id=f"ANALYSIS-{analysis_id}",
        actor_id=(
            current_user.get("patient_id") or current_user.get("doctor_id") or current_user.get("username")
            if current_user else "PUBLIC_LEGACY"
        ),
        payload_hash=verification.get("calculated_hash", ledger.compute_sha256(file_bytes)),
        metadata={"analysis_id": analysis_id, "status": verification.get("status")}
    )
    return verification


@app.get("/audit/report/{analysis_id}/hash")
def get_report_hash_info(
    analysis_id: int,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_user)
):
    """Retrieve recorded cryptographic hash and ledger block for a report."""
    item = database.get_analysis_by_id(analysis_id)
    if not item:
        raise HTTPException(status_code=404, detail="Analysis not found.")

    rec_pid = item.get("patient_id")
    if rec_pid:
        if not current_user:
            raise HTTPException(status_code=401, detail="Authentication required.")
        if current_user["role"] == "patient":
            if current_user.get("patient_id") != rec_pid:
                raise HTTPException(status_code=403, detail="Forbidden.")
        elif current_user["role"] == "doctor":
            if not database.check_doctor_patient_access(current_user["doctor_id"], rec_pid):
                raise HTTPException(status_code=403, detail="Forbidden.")
        else:
            raise HTTPException(status_code=403, detail="Forbidden: Administrative role cannot access private patient report hashes.")

    entity_id = f"ANALYSIS-{analysis_id}"
    events = ledger.get_audit_trail(entity_id=entity_id, limit=10)
    report_events = [e for e in events if e["event_type"] in ("REPORT_GENERATED", "DOCTOR_REPORT_ACCESSED")]

    if not report_events:
        pdf_bytes = generate_pdf_report(item)
        pdf_sha256 = ledger.compute_sha256(pdf_bytes)
        recorded_event = ledger.record_audit_event(
            event_type="REPORT_GENERATED",
            entity_id=entity_id,
            actor_id=rec_pid or (current_user.get("username", "SYSTEM") if current_user else "SYSTEM"),
            payload_hash=pdf_sha256,
            metadata={"analysis_id": analysis_id, "source": "on_demand_hash"}
        )
        return {
            "analysis_id": analysis_id,
            "has_record": True,
            "payload_hash": pdf_sha256,
            "block_index": recorded_event["block_index"],
            "block_hash": recorded_event["block_hash"],
            "fabric_tx_id": recorded_event["fabric_tx_id"],
            "timestamp": recorded_event["timestamp"]
        }

    latest_report_event = report_events[0]
    return {
        "analysis_id": analysis_id,
        "has_record": True,
        "payload_hash": latest_report_event["payload_hash"],
        "block_index": latest_report_event["block_index"],
        "block_hash": latest_report_event["block_hash"],
        "fabric_tx_id": latest_report_event["fabric_tx_id"],
        "timestamp": latest_report_event["timestamp"]
    }


# ---------------------------------------------------------------------------
# Phase 5: AES-256-GCM Encrypted Storage & Key Management Endpoints
# ---------------------------------------------------------------------------

@app.get("/vault/status")
def get_vault_status_endpoint(
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_user)
):
    """
    Returns cryptographic storage status: algorithm (AES-256-GCM), key management source,
    total encrypted audio and reports, and migration coverage.
    Keys are strictly protected and never returned in this response.
    """
    return security_crypto.get_vault_summary()


@app.post("/vault/migrate")
def migrate_vault_endpoint(
    x_admin_secret: Optional[str] = None,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_user)
):
    """
    Admin-only migration endpoint to retroactively encrypt existing legacy reports
    with AES-256-GCM and register them in the tamper-evident audit ledger.
    """
    import hmac as _hmac
    authorized = False
    if current_user and current_user.get("role") == "admin":
        authorized = True
    if not authorized and x_admin_secret:
        provided = x_admin_secret.encode()
        expected = ADMIN_SECRET.encode()
        authorized = _hmac.compare_digest(provided, expected)
    if not authorized:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin authorization required to run vault migration."
        )

    res = security_crypto.migrate_existing_analyses_to_vault()
    return res


# Serve frontend directly when running as a web service
FRONTEND_DIR = BASE_DIR.parent / "frontend"
if FRONTEND_DIR.exists():
    from fastapi.staticfiles import StaticFiles
    from fastapi.responses import FileResponse

    @app.get("/app", include_in_schema=False)
    @app.get("/dashboard", include_in_schema=False)
    def serve_dashboard():
        return FileResponse(FRONTEND_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
