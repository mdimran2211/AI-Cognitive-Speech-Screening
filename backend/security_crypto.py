"""
Phase 5: AES-256-GCM Encrypted Storage & Secure Key Management
==============================================================
Provides authenticated encryption for sensitive voice recordings and clinical
PDF reports. Implements key separation, tamper detection, and strict access
control for decryption.

Security Guarantees:
1. AES-256-GCM (Authenticated Encryption with Associated Data).
2. Unique 96-bit (12-byte) nonces per file/artifact.
3. 128-bit (16-byte) authentication tags; zero partial or unauthenticated plaintext is ever returned.
4. Secure Key Management:
   - Loaded from environment variables (STORAGE_MASTER_KEY or derived from STORAGE_KEY_SECRET).
   - Keys are never stored alongside ciphertexts, never written to DB or logs, and never returned in API payloads.
   - Deterministic per-entity key derivation via HMAC-SHA256 to ensure cryptographic isolation.
"""

import os
import sys
import hmac
import secrets
import hashlib
import ctypes
import pathlib
import logging
from datetime import datetime
from typing import Dict, Any, Optional, Tuple

logger = logging.getLogger("security_crypto")

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM as _HazmatAESGCM
except ImportError:
    _HazmatAESGCM = None

BASE_DIR = pathlib.Path(__file__).resolve().parent
DATA_DIR = pathlib.Path(os.environ.get("DATA_DIR") or os.environ.get("PERSISTENT_STORAGE_DIR") or (BASE_DIR / "outputs"))
VAULT_DIR = DATA_DIR / "encrypted_vault"
VAULT_AUDIO_DIR = VAULT_DIR / "audio"
VAULT_REPORTS_DIR = VAULT_DIR / "reports"
VAULT_DOCS_DIR = VAULT_DIR / "documents"

MAGIC_HEADER = b"A256"  # 4 bytes identification header
NONCE_LEN = 12          # 96-bit standard nonce for GCM
TAG_LEN = 16            # 128-bit authentication tag


class CryptographicIntegrityError(Exception):
    """Raised when ciphertext authentication tag fails or data is corrupted."""
    pass


class KeyManagementError(Exception):
    """Raised when key configuration is invalid or missing."""
    pass


# ---------------------------------------------------------------------------
# Native OpenSSL EVP AES-256-GCM Bindings
# ---------------------------------------------------------------------------
def _load_crypto_lib():
    """Locate and bind OpenSSL libcrypto library across Windows, Linux (Render), and macOS."""
    import ctypes
    import ctypes.util

    candidates = [
        # Windows
        pathlib.Path(sys.base_prefix) / "DLLs" / "libcrypto-3.dll",
        pathlib.Path(sys.prefix) / "DLLs" / "libcrypto-3.dll",
        pathlib.Path(sys.base_prefix) / "libcrypto-3.dll",
        pathlib.Path(sys.prefix) / "libcrypto-3.dll",
        # Linux (Ubuntu / Debian / Render)
        pathlib.Path("/usr/lib/x86_64-linux-gnu/libcrypto.so.3"),
        pathlib.Path("/usr/lib/x86_64-linux-gnu/libcrypto.so.1.1"),
        pathlib.Path("/usr/lib/x86_64-linux-gnu/libcrypto.so"),
        pathlib.Path("/lib/x86_64-linux-gnu/libcrypto.so.3"),
        pathlib.Path("/usr/lib/libcrypto.so.3"),
        pathlib.Path("/usr/lib/libcrypto.so"),
        pathlib.Path("/usr/lib64/libcrypto.so"),
    ]
    for p in candidates:
        if p.exists():
            try:
                return ctypes.CDLL(str(p))
            except Exception as e:
                logger.warning("Could not load %s: %s", p, e)

    # Dynamic library search for Linux/macOS
    for name in ("crypto", "libcrypto", "libcrypto-3", "libcrypto.so.3", "libcrypto.so.1.1", "libcrypto.so"):
        found = ctypes.util.find_library(name)
        if found:
            try:
                return ctypes.CDLL(found)
            except Exception:
                pass
        try:
            return ctypes.CDLL(name)
        except Exception:
            pass

    raise RuntimeError("OpenSSL libcrypto library not found in environment.")


_libcrypto = _load_crypto_lib()

# Bind C functions
_EVP_CIPHER_CTX_new = _libcrypto.EVP_CIPHER_CTX_new
_EVP_CIPHER_CTX_new.restype = ctypes.c_void_p

_EVP_CIPHER_CTX_free = _libcrypto.EVP_CIPHER_CTX_free
_EVP_CIPHER_CTX_free.argtypes = [ctypes.c_void_p]

_EVP_aes_256_gcm = _libcrypto.EVP_aes_256_gcm
_EVP_aes_256_gcm.restype = ctypes.c_void_p

_EVP_EncryptInit_ex = _libcrypto.EVP_EncryptInit_ex
_EVP_EncryptInit_ex.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
_EVP_EncryptInit_ex.restype = ctypes.c_int

_EVP_EncryptUpdate = _libcrypto.EVP_EncryptUpdate
_EVP_EncryptUpdate.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.POINTER(ctypes.c_int), ctypes.c_char_p, ctypes.c_int]
_EVP_EncryptUpdate.restype = ctypes.c_int

_EVP_EncryptFinal_ex = _libcrypto.EVP_EncryptFinal_ex
_EVP_EncryptFinal_ex.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)]
_EVP_EncryptFinal_ex.restype = ctypes.c_int

_EVP_DecryptInit_ex = _libcrypto.EVP_DecryptInit_ex
_EVP_DecryptInit_ex.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
_EVP_DecryptInit_ex.restype = ctypes.c_int

_EVP_DecryptUpdate = _libcrypto.EVP_DecryptUpdate
_EVP_DecryptUpdate.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.POINTER(ctypes.c_int), ctypes.c_char_p, ctypes.c_int]
_EVP_DecryptUpdate.restype = ctypes.c_int

_EVP_DecryptFinal_ex = _libcrypto.EVP_DecryptFinal_ex
_EVP_DecryptFinal_ex.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)]
_EVP_DecryptFinal_ex.restype = ctypes.c_int

_EVP_CIPHER_CTX_ctrl = _libcrypto.EVP_CIPHER_CTX_ctrl
_EVP_CIPHER_CTX_ctrl.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
_EVP_CIPHER_CTX_ctrl.restype = ctypes.c_int

EVP_CTRL_AEAD_GET_TAG = 0x10
EVP_CTRL_AEAD_SET_TAG = 0x11


# ---------------------------------------------------------------------------
# Production startup guard: abort if STORAGE_MASTER_KEY is unset on Render.
# In local development (no RENDER/PRODUCTION env var), an ephemeral in-process
# key is used as a convenience fallback — data encrypted with it is lost on
# restart, which is acceptable for local testing only.
# ---------------------------------------------------------------------------
_IS_PRODUCTION_VAULT = os.environ.get("RENDER") or os.environ.get("PRODUCTION")
_HAS_VAULT_KEY = (
    os.environ.get("STORAGE_MASTER_KEY") or os.environ.get("STORAGE_KEY_SECRET")
)

if _IS_PRODUCTION_VAULT and not _HAS_VAULT_KEY:
    raise RuntimeError(
        "FATAL: STORAGE_MASTER_KEY environment variable is not set. "
        "Production startup aborted to prevent silent use of an ephemeral key. "
        "Any files encrypted with an ephemeral key are permanently unrecoverable after restart. "
        "Set STORAGE_MASTER_KEY in your Render Environment Variables before deploying."
    )

# ---------------------------------------------------------------------------
# Key Management Service (KMS Adapter)
# ---------------------------------------------------------------------------
_EPHEMERAL_KEY: Optional[bytes] = None


def get_master_key() -> bytes:
    """
    Retrieve or securely derive the 256-bit AES master key.
    Sources (in order of priority):
    1. Environment variable STORAGE_MASTER_KEY (hex or raw 32 bytes)
    2. Environment variable STORAGE_KEY_SECRET (derived via HKDF/SHA-256)
    3. Session-scoped secure ephemeral key with a clear logged warning
    """
    global _EPHEMERAL_KEY

    raw_env_key = os.environ.get("STORAGE_MASTER_KEY")
    if raw_env_key:
        raw_env_key = raw_env_key.strip()
        if len(raw_env_key) == 64:
            try:
                return bytes.fromhex(raw_env_key)
            except ValueError:
                pass
        return hashlib.sha256(raw_env_key.encode("utf-8")).digest()

    secret_env = os.environ.get("STORAGE_KEY_SECRET")
    if secret_env:
        return hashlib.sha256(b"CognitiveSpeechAnalyzerMasterSalt:" + secret_env.encode("utf-8")).digest()

    if _EPHEMERAL_KEY is None:
        _EPHEMERAL_KEY = secrets.token_bytes(32)
        logger.warning(
            "STORAGE_MASTER_KEY not set in environment. "
            "Running with process-scoped ephemeral key. Set STORAGE_MASTER_KEY in environment for persistence."
        )

    return _EPHEMERAL_KEY


def derive_entity_key(entity_id: str) -> bytes:
    """
    Derives an entity-specific AES-256 key using HMAC-SHA256 over the master key.
    Provides subkey separation: compromising one artifact does not compromise others.
    """
    master = get_master_key()
    return hmac.new(master, f"vault_key_derivation:{entity_id}".encode("utf-8"), hashlib.sha256).digest()


# ---------------------------------------------------------------------------
# Core Authenticated Encryption & Decryption (AES-256-GCM)
# ---------------------------------------------------------------------------
def encrypt_aes_gcm(
    plaintext: bytes,
    key: Optional[bytes] = None,
    aad: bytes = b""
) -> Tuple[bytes, bytes, bytes]:
    """
    Encrypts plaintext using AES-256-GCM.
    Returns: (ciphertext, nonce, tag)
    - nonce: 12 cryptographically random bytes
    - tag: 16-byte authentication tag
    """
    if key is None:
        key = get_master_key()
    if len(key) != 32:
        raise KeyManagementError(f"AES-256 requires 32-byte key, got {len(key)}")

    # Prefer Hazmat AESGCM if cryptography library is installed (Linux / Render)
    if _HazmatAESGCM is not None:
        nonce = secrets.token_bytes(NONCE_LEN)
        aesgcm = _HazmatAESGCM(key)
        ct_and_tag = aesgcm.encrypt(nonce, plaintext, aad if aad else None)
        ciphertext = ct_and_tag[:-TAG_LEN]
        tag = ct_and_tag[-TAG_LEN:]
        return ciphertext, nonce, tag

    nonce = secrets.token_bytes(NONCE_LEN)

    ctx = _EVP_CIPHER_CTX_new()
    if not ctx:
        raise CryptographicIntegrityError("Failed to initialize OpenSSL cipher context.")

    try:
        # Initialize cipher and key/IV
        _EVP_EncryptInit_ex(ctx, _EVP_aes_256_gcm(), None, None, None)
        _EVP_EncryptInit_ex(ctx, None, None, key, nonce)

        # Feed Additional Authenticated Data (AAD) if provided
        if aad:
            dummy_len = ctypes.c_int(0)
            _EVP_EncryptUpdate(ctx, None, ctypes.byref(dummy_len), aad, len(aad))

        # Encrypt plaintext
        out_buf = ctypes.create_string_buffer(len(plaintext) + 16)
        out_len = ctypes.c_int(0)
        ret = _EVP_EncryptUpdate(ctx, out_buf, ctypes.byref(out_len), plaintext, len(plaintext))
        if ret != 1:
            raise CryptographicIntegrityError("EVP_EncryptUpdate failed.")
        total_len = out_len.value

        final_buf = ctypes.create_string_buffer(16)
        ret = _EVP_EncryptFinal_ex(ctx, final_buf, ctypes.byref(out_len))
        if ret != 1:
            raise CryptographicIntegrityError("EVP_EncryptFinal_ex failed.")
        total_len += out_len.value
        ciphertext = out_buf.raw[:total_len]

        # Extract 16-byte GCM authentication tag
        tag_buf = ctypes.create_string_buffer(TAG_LEN)
        _EVP_CIPHER_CTX_ctrl(ctx, EVP_CTRL_AEAD_GET_TAG, TAG_LEN, tag_buf)
        tag = tag_buf.raw

        return ciphertext, nonce, tag
    finally:
        _EVP_CIPHER_CTX_free(ctx)


def decrypt_aes_gcm(
    ciphertext: bytes,
    nonce: bytes,
    tag: bytes,
    key: Optional[bytes] = None,
    aad: bytes = b""
) -> bytes:
    """
    Decrypts and validates authentication tag using AES-256-GCM.
    Raises CryptographicIntegrityError if authentication fails or ciphertext is tampered.
    Never returns unauthenticated or partial plaintext.
    """
    if key is None:
        key = get_master_key()
    if len(key) != 32:
        raise KeyManagementError(f"AES-256 requires 32-byte key, got {len(key)}")
    if len(nonce) != NONCE_LEN:
        raise CryptographicIntegrityError(f"Invalid nonce length: expected {NONCE_LEN}, got {len(nonce)}")
    if len(tag) != TAG_LEN:
        raise CryptographicIntegrityError(f"Invalid authentication tag length: expected {TAG_LEN}, got {len(tag)}")

    # Prefer Hazmat AESGCM if cryptography library is installed (Linux / Render)
    if _HazmatAESGCM is not None:
        try:
            aesgcm = _HazmatAESGCM(key)
            ct_and_tag = ciphertext + tag
            return aesgcm.decrypt(nonce, ct_and_tag, aad if aad else None)
        except Exception as e:
            raise CryptographicIntegrityError(
                "AES-256-GCM authentication failed: invalid tag, wrong key, or ciphertext modified."
            ) from e

    ctx = _EVP_CIPHER_CTX_new()
    if not ctx:
        raise CryptographicIntegrityError("Failed to initialize OpenSSL cipher context.")

    try:
        _EVP_DecryptInit_ex(ctx, _EVP_aes_256_gcm(), None, None, None)
        _EVP_DecryptInit_ex(ctx, None, None, key, nonce)

        # Feed AAD if provided
        if aad:
            dummy_len = ctypes.c_int(0)
            _EVP_DecryptUpdate(ctx, None, ctypes.byref(dummy_len), aad, len(aad))

        # Decrypt ciphertext
        d_buf = ctypes.create_string_buffer(len(ciphertext) + 16)
        d_out_len = ctypes.c_int(0)
        ret = _EVP_DecryptUpdate(ctx, d_buf, ctypes.byref(d_out_len), ciphertext, len(ciphertext))
        if ret != 1:
            raise CryptographicIntegrityError("EVP_DecryptUpdate failed.")
        total_len = d_out_len.value

        # Set expected tag for authentication verification
        _EVP_CIPHER_CTX_ctrl(ctx, EVP_CTRL_AEAD_SET_TAG, TAG_LEN, tag)

        final_buf = ctypes.create_string_buffer(16)
        auth_ret = _EVP_DecryptFinal_ex(ctx, final_buf, ctypes.byref(d_out_len))
        if auth_ret != 1:
            raise CryptographicIntegrityError(
                "AES-256-GCM authentication failed: invalid tag, wrong key, or ciphertext modified."
            )

        total_len += d_out_len.value
        return d_buf.raw[:total_len]
    finally:
        _EVP_CIPHER_CTX_free(ctx)


def pack_envelope(ciphertext: bytes, nonce: bytes, tag: bytes) -> bytes:
    """Pack into portable binary envelope format: MAGIC (4B) + NONCE (12B) + TAG (16B) + CIPHERTEXT."""
    return MAGIC_HEADER + nonce + tag + ciphertext


def unpack_envelope(data: bytes) -> Tuple[bytes, bytes, bytes]:
    """Unpack binary envelope into (ciphertext, nonce, tag)."""
    if len(data) < 4 + NONCE_LEN + TAG_LEN:
        raise CryptographicIntegrityError("Data too short to be a valid encrypted vault envelope.")
    if data[:4] != MAGIC_HEADER:
        raise CryptographicIntegrityError("Invalid vault header: not an A256 encrypted artifact.")
    nonce = data[4:4 + NONCE_LEN]
    tag = data[4 + NONCE_LEN:4 + NONCE_LEN + TAG_LEN]
    ciphertext = data[4 + NONCE_LEN + TAG_LEN:]
    return ciphertext, nonce, tag


# ---------------------------------------------------------------------------
# Vault Database Schema & Storage Manager
# ---------------------------------------------------------------------------
def init_vault_db():
    """Ensure vault directories and tracking database table exist."""
    VAULT_AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    VAULT_REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    VAULT_DOCS_DIR.mkdir(parents=True, exist_ok=True)

    from backend.database import get_connection
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS encrypted_artifacts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                artifact_type TEXT NOT NULL, -- 'audio' or 'report'
                analysis_id INTEGER NOT NULL,
                patient_id TEXT DEFAULT NULL,
                vault_filename TEXT NOT NULL,
                nonce_hex TEXT NOT NULL,
                tag_hex TEXT NOT NULL,
                sha256_plaintext TEXT NOT NULL,
                encryption_algorithm TEXT DEFAULT 'AES-256-GCM',
                created_at TEXT NOT NULL
            )
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_vault_type_analysis
            ON encrypted_artifacts (artifact_type, analysis_id)
        """)
        conn.commit()


def store_encrypted_artifact(
    artifact_type: str,
    analysis_id: int,
    plaintext: bytes,
    patient_id: Optional[str] = None
) -> Dict[str, Any]:
    """
    Encrypts plaintext bytes with AES-256-GCM using per-entity derived key,
    writes the sealed envelope to disk, and tracks it in encrypted_artifacts.
    """
    init_vault_db()
    sha256_plain = hashlib.sha256(plaintext).hexdigest()
    entity_id = f"{artifact_type}-{analysis_id}"
    entity_key = derive_entity_key(entity_id)

    aad = f"{artifact_type}:{analysis_id}:{patient_id or 'none'}".encode("utf-8")
    ciphertext, nonce, tag = encrypt_aes_gcm(plaintext, key=entity_key, aad=aad)
    envelope = pack_envelope(ciphertext, nonce, tag)

    target_dir = VAULT_AUDIO_DIR if artifact_type == "audio" else (VAULT_DOCS_DIR if artifact_type == "document" else VAULT_REPORTS_DIR)
    vault_filename = f"{artifact_type}_{analysis_id}_{secrets.token_hex(4)}.enc"
    target_path = target_dir / vault_filename
    target_path.write_bytes(envelope)

    now_iso = datetime.now().isoformat()
    from backend.database import get_connection
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO encrypted_artifacts (
                artifact_type, analysis_id, patient_id, vault_filename,
                nonce_hex, tag_hex, sha256_plaintext, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            artifact_type, analysis_id, patient_id, vault_filename,
            nonce.hex(), tag.hex(), sha256_plain, now_iso
        ))
        conn.commit()
        record_id = cursor.lastrowid

    return {
        "record_id": record_id,
        "artifact_type": artifact_type,
        "analysis_id": analysis_id,
        "patient_id": patient_id,
        "vault_filename": vault_filename,
        "sha256_plaintext": sha256_plain,
        "nonce_hex": nonce.hex(),
        "tag_hex": tag.hex(),
        "ciphertext_len": len(ciphertext),
        "created_at": now_iso
    }


def get_encrypted_artifact_record(artifact_type: str, analysis_id: int) -> Optional[Dict[str, Any]]:
    """Look up an encrypted artifact record by type and analysis_id."""
    init_vault_db()
    from backend.database import get_connection
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT * FROM encrypted_artifacts
            WHERE artifact_type = ? AND analysis_id = ?
            ORDER BY id DESC LIMIT 1
        """, (artifact_type, analysis_id))
        row = cursor.fetchone()
        return dict(row) if row else None


def retrieve_decrypted_artifact(
    artifact_type: str,
    analysis_id: int,
    requesting_user: Optional[Dict[str, Any]]
) -> bytes:
    """
    Access-controlled decryption:
    - Enforces patient ownership and active doctor consent.
    - Decrypts envelope using AES-256-GCM.
    - Re-computes SHA-256 and validates integrity.
    """
    init_vault_db()
    record = get_encrypted_artifact_record(artifact_type, analysis_id)
    if not record:
        raise FileNotFoundError(f"No encrypted vault artifact found for {artifact_type} #{analysis_id}.")

    rec_pid = record.get("patient_id")

    # Enforce RBAC access control rules
    if rec_pid:
        if not requesting_user:
            raise PermissionError("Authentication required to decrypt patient clinical artifacts.")

        role = requesting_user.get("role")
        if role == "patient":
            if requesting_user.get("patient_id") != rec_pid:
                raise PermissionError("Access denied: You can only decrypt your own personal artifacts.")
        elif role == "doctor":
            from backend.database import check_doctor_patient_access
            req_scope = "documents" if artifact_type == "document" else "screenings"
            if not check_doctor_patient_access(
                requesting_user.get("doctor_id", ""),
                rec_pid,
                required_scope=req_scope,
                require_download=True
            ):
                raise PermissionError(
                    f"Access denied: Verified active consent with download permission is required for patient {rec_pid}."
                )
        elif role == "admin":
            raise PermissionError(
                "Access denied: Administrative role does not grant automatic access to private patient medical records."
            )
        else:
            raise PermissionError("Access denied.")

    target_dir = VAULT_AUDIO_DIR if artifact_type == "audio" else (VAULT_DOCS_DIR if artifact_type == "document" else VAULT_REPORTS_DIR)
    target_path = target_dir / record["vault_filename"]
    if not target_path.exists():
        raise FileNotFoundError(f"Vault file missing: {record['vault_filename']}.")

    envelope = target_path.read_bytes()
    ciphertext, nonce, tag = unpack_envelope(envelope)

    entity_id = f"{artifact_type}-{analysis_id}"
    entity_key = derive_entity_key(entity_id)
    aad = f"{artifact_type}:{analysis_id}:{rec_pid or 'none'}".encode("utf-8")

    plaintext = decrypt_aes_gcm(ciphertext, nonce, tag, key=entity_key, aad=aad)

    # Validate SHA-256
    calculated_hash = hashlib.sha256(plaintext).hexdigest()
    if calculated_hash.lower() != record["sha256_plaintext"].lower():
        raise CryptographicIntegrityError("Plaintext SHA-256 verification mismatch after decryption!")

    return plaintext


def get_vault_summary() -> Dict[str, Any]:
    """Retrieve summary status of the encrypted vault."""
    init_vault_db()
    from backend.database import get_connection
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) AS total_encrypted FROM encrypted_artifacts")
        total = cursor.fetchone()["total_encrypted"]

        cursor.execute("SELECT COUNT(*) AS total_reports FROM encrypted_artifacts WHERE artifact_type = 'report'")
        reports_count = cursor.fetchone()["total_reports"]

        cursor.execute("SELECT COUNT(*) AS total_audio FROM encrypted_artifacts WHERE artifact_type = 'audio'")
        audio_count = cursor.fetchone()["total_audio"]

        cursor.execute("SELECT COUNT(*) AS total_analyses FROM analyses")
        analyses_count = cursor.fetchone()["total_analyses"]

    master_key_configured = bool(os.environ.get("STORAGE_MASTER_KEY") or os.environ.get("STORAGE_KEY_SECRET"))

    return {
        "status": "active",
        "algorithm": "AES-256-GCM",
        "master_key_configured": master_key_configured,
        "key_source": "ENVIRONMENT_STORAGE_MASTER_KEY" if master_key_configured else "PROCESS_SCOPED_EPHEMERAL_KEY",
        "total_encrypted_artifacts": total,
        "encrypted_reports": reports_count,
        "encrypted_audio": audio_count,
        "total_database_analyses": analyses_count,
        "migration_coverage_pct": round((reports_count / analyses_count * 100), 1) if analyses_count else 100.0
    }


def migrate_existing_analyses_to_vault() -> Dict[str, Any]:
    """
    Scans legacy and unencrypted analyses in the database, generates their
    clinical PDF reports, encrypts them under AES-256-GCM with unique nonces,
    and registers them in the encrypted vault and Phase 4 audit ledger.
    """
    init_vault_db()
    from backend.database import get_connection, get_analysis_by_id
    from backend.reports import generate_pdf_report
    from backend import ledger

    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, patient_id FROM analyses ORDER BY id ASC")
        rows = cursor.fetchall()

    migrated = 0
    already_encrypted = 0
    errors = []

    for r in rows:
        aid = r["id"]
        pid = r["patient_id"]
        existing = get_encrypted_artifact_record("report", aid)
        if existing:
            already_encrypted += 1
            continue

        try:
            analysis_item = get_analysis_by_id(aid)
            if not analysis_item:
                continue

            pdf_bytes = generate_pdf_report(analysis_item)
            vault_rec = store_encrypted_artifact(
                artifact_type="report",
                analysis_id=aid,
                plaintext=pdf_bytes,
                patient_id=pid
            )

            # Record in Phase 4 audit ledger
            pdf_hash = vault_rec["sha256_plaintext"]
            ledger.record_audit_event(
                event_type="REPORT_GENERATED",
                entity_id=f"ANALYSIS-{aid}",
                actor_id=pid or "SYSTEM_MIGRATION",
                payload_hash=pdf_hash,
                metadata={"migration": True, "analysis_id": aid, "encryption": "AES-256-GCM"}
            )
            migrated += 1
        except Exception as e:
            logger.warning("Failed to migrate report for analysis #%s: %s", aid, e)
            errors.append(f"#{aid}: {str(e)}")

    return {
        "total_analyses": len(rows),
        "migrated_count": migrated,
        "already_encrypted_count": already_encrypted,
        "errors": errors,
        "status": "COMPLETED"
    }
