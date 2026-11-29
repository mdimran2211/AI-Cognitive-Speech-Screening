import os
import json
import base64
import hmac
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, Any, List

from fastapi import HTTPException, status, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

# Secret key for JWT signing — must be set via environment variable in production.
# In development (no env var set), a known fallback is used for local convenience.
# In production (RENDER=true or PRODUCTION=true), startup will abort if JWT_SECRET is absent.
_JWT_SECRET_RAW = os.environ.get("JWT_SECRET")
_IS_PRODUCTION = os.environ.get("RENDER") or os.environ.get("PRODUCTION")

_KNOWN_DEV_FALLBACK_JWT = "voicecheck_cognitive_speech_research_secret_key_2026_secured"

if _IS_PRODUCTION and not _JWT_SECRET_RAW:
    raise RuntimeError(
        "FATAL: JWT_SECRET environment variable is not set. "
        "Production startup aborted to prevent use of a known development fallback. "
        "Set JWT_SECRET in your Render Environment Variables before deploying."
    )

JWT_SECRET = _JWT_SECRET_RAW or _KNOWN_DEV_FALLBACK_JWT
JWT_ALGORITHM = "HS256"
JWT_EXPIRATION_HOURS = 24

security = HTTPBearer(auto_error=False)


# ---------------------------------------------------------------------------
# Password Hashing via hashlib.scrypt (NIST / OWASP Memory-Hard Standard)
# ---------------------------------------------------------------------------
def hash_password(password: str) -> str:
    """
    Hash password using memory-hard scrypt algorithm.
    Format: scrypt$N$r$p$salt_hex$derived_key_hex
    """
    if not password:
        raise ValueError("Password cannot be empty.")
    salt = secrets.token_bytes(16)
    n = 16384
    r = 8
    p = 1
    dklen = 64
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=n,
        r=r,
        p=p,
        maxmem=32 * 1024 * 1024,
        dklen=dklen
    )
    return f"scrypt${n}${r}${p}${salt.hex()}${derived.hex()}"


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """
    Verify password against scrypt or pbkdf2 hash using constant-time comparison.
    """
    if not plain_password or not hashed_password:
        return False

    parts = hashed_password.split("$")
    if len(parts) == 6 and parts[0] == "scrypt":
        try:
            n = int(parts[1])
            r = int(parts[2])
            p = int(parts[3])
            salt = bytes.fromhex(parts[4])
            expected_derived = bytes.fromhex(parts[5])

            actual_derived = hashlib.scrypt(
                plain_password.encode("utf-8"),
                salt=salt,
                n=n,
                r=r,
                p=p,
                maxmem=32 * 1024 * 1024,
                dklen=len(expected_derived)
            )
            return secrets.compare_digest(actual_derived, expected_derived)
        except Exception:
            return False

    elif len(parts) == 5 and parts[0] == "pbkdf2":
        try:
            algo = parts[1]
            iterations = int(parts[2])
            salt = bytes.fromhex(parts[3])
            expected_derived = bytes.fromhex(parts[4])

            actual_derived = hashlib.pbkdf2_hmac(
                algo,
                plain_password.encode("utf-8"),
                salt,
                iterations,
                dklen=len(expected_derived)
            )
            return secrets.compare_digest(actual_derived, expected_derived)
        except Exception:
            return False

    return False


# ---------------------------------------------------------------------------
# RFC 7519 Compliant JSON Web Token (JWT) Implementation
# ---------------------------------------------------------------------------
def _base64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _base64url_decode(s: str) -> bytes:
    padding = "=" * (4 - (len(s) % 4)) if (len(s) % 4) else ""
    return base64.urlsafe_b64decode((s + padding).encode("ascii"))


def create_access_token(payload_data: Dict[str, Any], expires_delta: Optional[timedelta] = None) -> str:
    """
    Creates an RFC 7519 compliant HMAC-SHA256 JWT access token.
    """
    now = datetime.now(timezone.utc)
    if expires_delta:
        expire = now + expires_delta
    else:
        expire = now + timedelta(hours=JWT_EXPIRATION_HOURS)

    header = {"alg": "HS256", "typ": "JWT"}
    payload = dict(payload_data)
    payload["iat"] = int(now.timestamp())
    payload["exp"] = int(expire.timestamp())

    header_bytes = json.dumps(header, separators=(",", ":")).encode("utf-8")
    payload_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")

    encoded_header = _base64url_encode(header_bytes)
    encoded_payload = _base64url_encode(payload_bytes)

    signing_input = f"{encoded_header}.{encoded_payload}".encode("ascii")
    signature = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
    encoded_signature = _base64url_encode(signature)

    return f"{encoded_header}.{encoded_payload}.{encoded_signature}"


def decode_access_token(token: str) -> Dict[str, Any]:
    """
    Decodes and verifies an HMAC-SHA256 JWT token.
    Raises HTTPException(401) on invalid signature, malformed token, or expiration.
    """
    if not token or not isinstance(token, str):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing authentication token.",
            headers={"WWW-Authenticate": "Bearer"}
        )

    parts = token.strip().split(".")
    if len(parts) != 3:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed authentication token.",
            headers={"WWW-Authenticate": "Bearer"}
        )

    encoded_header, encoded_payload, encoded_signature = parts

    try:
        signing_input = f"{encoded_header}.{encoded_payload}".encode("ascii")
        expected_signature = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
        actual_signature = _base64url_decode(encoded_signature)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed token encoding.",
            headers={"WWW-Authenticate": "Bearer"}
        )

    if not secrets.compare_digest(actual_signature, expected_signature):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token signature.",
            headers={"WWW-Authenticate": "Bearer"}
        )

    try:
        payload_bytes = _base64url_decode(encoded_payload)
        payload = json.loads(payload_bytes.decode("utf-8"))
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload.",
            headers={"WWW-Authenticate": "Bearer"}
        )

    # Check expiration
    exp = payload.get("exp")
    if not exp or datetime.now(timezone.utc).timestamp() > exp:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has expired. Please log in again.",
            headers={"WWW-Authenticate": "Bearer"}
        )

    return payload


# ---------------------------------------------------------------------------
# FastAPI Dependency Injections
# ---------------------------------------------------------------------------
from backend import database


def get_current_user(credentials: Optional[HTTPAuthorizationCredentials] = Depends(security)) -> Dict[str, Any]:
    """
    Dependency that enforces authentication and returns the active user dictionary.
    """
    if not credentials or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please provide a Bearer token.",
            headers={"WWW-Authenticate": "Bearer"}
        )

    payload = decode_access_token(credentials.credentials)
    user_id = payload.get("user_id")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token claims.",
            headers={"WWW-Authenticate": "Bearer"}
        )

    user = database.get_user_by_id(user_id)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account no longer exists.",
            headers={"WWW-Authenticate": "Bearer"}
        )

    if not user.get("is_active", 1):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is deactivated."
        )

    # Enrich user dictionary with profile info
    if user["role"] == "patient":
        pat_prof = database.get_patient_profile_by_user_id(user["id"])
        user["patient_id"] = pat_prof["patient_id"] if pat_prof else None
        user["profile"] = pat_prof
    elif user["role"] == "doctor":
        doc_prof = database.get_doctor_profile_by_user_id(user["id"])
        user["doctor_id"] = doc_prof["doctor_id"] if doc_prof else None
        user["profile"] = doc_prof

    return user


def get_optional_user(credentials: Optional[HTTPAuthorizationCredentials] = Depends(security)) -> Optional[Dict[str, Any]]:
    """
    Dependency that returns the user if a valid token is provided, or None if unauthenticated.
    """
    if not credentials or not credentials.credentials:
        return None
    try:
        return get_current_user(credentials)
    except Exception:
        return None


def require_role(allowed_roles: List[str]):
    """
    Factory for role-based authorization check.
    """
    def role_checker(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
        if user["role"] not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Access denied. Requires one of roles: {', '.join(allowed_roles)}"
            )
        return user
    return role_checker


require_patient = require_role(["patient"])
require_doctor = require_role(["doctor"])
require_clinician = require_role(["doctor", "admin"])
