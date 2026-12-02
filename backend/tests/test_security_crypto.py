"""
Phase 5: AES-256-GCM Encrypted Storage & Key Management Test Suite
Tests for:
- AES-256-GCM authenticated encryption/decryption roundtrip
- Unique 12-byte nonces/IVs per encryption operation
- Immediate tamper detection (corrupted ciphertext or altered authentication tag)
- Key derivation and cryptographic entity isolation
- Access-controlled decryption (patient ownership, active doctor consent, revocation)
- Legacy report migration to encrypted vault
- Zero leakage: no encryption keys in database, envelope, or logs
"""

import sys
import os
import tempfile
import pathlib

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import backend.database as db_module

# Isolated test DB
_TEST_DB = pathlib.Path(tempfile.mkdtemp()) / "test_phase5_crypto.db"
db_module.DB_PATH = _TEST_DB

import backend.security_crypto as crypto_module
import backend.ledger as ledger_module
from backend.auth import hash_password

# Initialize tables
db_module.init_db()
ledger_module.init_ledger_db()
crypto_module.init_vault_db()

# Direct vault directory to temporary folder
_TEST_VAULT = pathlib.Path(tempfile.mkdtemp())
crypto_module.VAULT_DIR = _TEST_VAULT
crypto_module.VAULT_AUDIO_DIR = _TEST_VAULT / "audio"
crypto_module.VAULT_REPORTS_DIR = _TEST_VAULT / "reports"
crypto_module.VAULT_AUDIO_DIR.mkdir(parents=True, exist_ok=True)
crypto_module.VAULT_REPORTS_DIR.mkdir(parents=True, exist_ok=True)


def _register_patient(username: str, email: str):
    pwd_hash = hash_password("pass_123456")
    uid = db_module.create_user(username, email, pwd_hash, "patient")
    pid = db_module.create_patient_profile(uid, f"Patient {username}")
    return {"id": uid, "user_id": uid, "username": username, "role": "patient", "patient_id": pid}


def _register_doctor(username: str, email: str):
    pwd_hash = hash_password("pass_123456")
    uid = db_module.create_user(username, email, pwd_hash, "doctor")
    did = db_module.create_doctor_profile(uid, f"Dr. {username}", "LIC-CRYPTO-001")
    return {"id": uid, "user_id": uid, "username": username, "role": "doctor", "doctor_id": did}


def test_01_aes_gcm_roundtrip():
    """AES-256-GCM authenticated encryption decrypts to exact original bytes."""
    secret_data = b"Patient Speech Screening Report: Cognitive Assessment Details (CONFIDENTIAL)"
    ciphertext, nonce, tag = crypto_module.encrypt_aes_gcm(secret_data)

    assert len(nonce) == 12, f"Nonce must be 12 bytes, got {len(nonce)}"
    assert len(tag) == 16, f"Auth tag must be 16 bytes, got {len(tag)}"
    assert ciphertext != secret_data, "Ciphertext cannot match plaintext"

    decrypted = crypto_module.decrypt_aes_gcm(ciphertext, nonce, tag)
    assert decrypted == secret_data, "Decrypted data must match exact original plaintext"
    print("PASS test_01_aes_gcm_roundtrip")


def test_02_unique_nonces():
    """Two encryptions of identical plaintext must produce completely different nonces and ciphertexts."""
    plaintext = b"Same voice data recording bytes"
    c1, n1, t1 = crypto_module.encrypt_aes_gcm(plaintext)
    c2, n2, t2 = crypto_module.encrypt_aes_gcm(plaintext)

    assert n1 != n2, "Nonces must be unique for each encryption operation"
    assert c1 != c2, "Ciphertexts must differ due to unique nonces"
    assert t1 != t2, "Auth tags must differ"
    print("PASS test_02_unique_nonces (Nonces distinct)")


def test_03_tamper_detection_ciphertext():
    """Modifying even 1 byte in the ciphertext must raise CryptographicIntegrityError."""
    plaintext = b"Clinical EEG and Acoustic Biomarker Report"
    c, nonce, tag = crypto_module.encrypt_aes_gcm(plaintext)

    # Flip one byte in ciphertext
    tampered_c = bytearray(c)
    tampered_c[0] ^= 0x01
    tampered_c = bytes(tampered_c)

    try:
        crypto_module.decrypt_aes_gcm(tampered_c, nonce, tag)
        assert False, "Should have raised CryptographicIntegrityError on tampered ciphertext"
    except crypto_module.CryptographicIntegrityError:
        print("PASS test_03_tamper_detection_ciphertext (Rejected tampered ciphertext)")


def test_04_tamper_detection_auth_tag():
    """Altered authentication tag must be rejected immediately with zero plaintext leaked."""
    plaintext = b"Sensitive neurological test score"
    c, nonce, tag = crypto_module.encrypt_aes_gcm(plaintext)

    tampered_tag = bytearray(tag)
    tampered_tag[-1] ^= 0xAA
    tampered_tag = bytes(tampered_tag)

    try:
        crypto_module.decrypt_aes_gcm(c, nonce, tampered_tag)
        assert False, "Should have raised CryptographicIntegrityError on invalid tag"
    except crypto_module.CryptographicIntegrityError:
        print("PASS test_04_tamper_detection_auth_tag (Rejected tampered tag)")


def test_05_tamper_detection_wrong_key():
    """Attempting decryption with an incorrect 32-byte key fails authentication."""
    plaintext = b"Target voice features"
    key1 = b"\x11" * 32
    key2 = b"\x22" * 32
    c, nonce, tag = crypto_module.encrypt_aes_gcm(plaintext, key=key1)

    try:
        crypto_module.decrypt_aes_gcm(c, nonce, tag, key=key2)
        assert False, "Should have raised CryptographicIntegrityError with wrong key"
    except crypto_module.CryptographicIntegrityError:
        print("PASS test_05_tamper_detection_wrong_key (Rejected wrong key)")


def test_06_entity_key_derivation():
    """Different entity IDs derive distinct 32-byte keys from the master key."""
    k_report_1 = crypto_module.derive_entity_key("report-101")
    k_report_2 = crypto_module.derive_entity_key("report-102")
    k_audio_1 = crypto_module.derive_entity_key("audio-101")

    assert len(k_report_1) == 32
    assert len(k_report_2) == 32
    assert len(k_audio_1) == 32
    assert k_report_1 != k_report_2, "Keys for distinct reports must differ"
    assert k_report_1 != k_audio_1, "Keys for report vs audio must differ"
    print("PASS test_06_entity_key_derivation (Key separation verified)")


def test_07_envelope_packing():
    """Packed binary envelope unpacks and validates correctly."""
    plaintext = b"Encrypted PDF document contents"
    c, nonce, tag = crypto_module.encrypt_aes_gcm(plaintext)
    envelope = crypto_module.pack_envelope(c, nonce, tag)

    assert envelope.startswith(b"A256")
    unpacked_c, unpacked_n, unpacked_t = crypto_module.unpack_envelope(envelope)
    assert unpacked_c == c
    assert unpacked_n == nonce
    assert unpacked_t == tag

    # Truncated envelope must fail
    try:
        crypto_module.unpack_envelope(b"A256" + b"short")
        assert False, "Should have raised error on truncated envelope"
    except crypto_module.CryptographicIntegrityError:
        pass
    print("PASS test_07_envelope_packing")


def test_08_vault_storage_and_retrieval():
    """Storing an artifact encrypts it in vault, retrieval decrypts and verifies SHA-256."""
    pat = _register_patient("pat_vault_1", "pat_vault_1@test.com")
    aid = db_module.save_analysis(
        filename="rec_vault.wav",
        duration_seconds=25.0,
        prediction="CN",
        cn_score=0.90,
        ad_score=0.10,
        quality_status="Good",
        patient_id=pat["patient_id"]
    )

    pdf_data = b"%PDF-1.4 Clinical Cognitive Screening Report Authenticated Content"
    rec = crypto_module.store_encrypted_artifact("report", aid, pdf_data, patient_id=pat["patient_id"])

    assert rec["analysis_id"] == aid
    assert rec["patient_id"] == pat["patient_id"]
    assert rec["vault_filename"].endswith(".enc")

    # Patient can decrypt
    decrypted = crypto_module.retrieve_decrypted_artifact("report", aid, requesting_user=pat)
    assert decrypted == pdf_data, "Decrypted artifact does not match stored content"
    print("PASS test_08_vault_storage_and_retrieval")


def test_09_patient_isolation_decryption():
    """Patient A is blocked from decrypting Patient B's vault file."""
    pat_a = _register_patient("pat_iso_a", "pat_iso_a@test.com")
    pat_b = _register_patient("pat_iso_b", "pat_iso_b@test.com")

    aid_b = db_module.save_analysis(
        filename="b_rec.wav", duration_seconds=15.0,
        prediction="AD", cn_score=0.2, ad_score=0.8,
        quality_status="Good", patient_id=pat_b["patient_id"]
    )
    crypto_module.store_encrypted_artifact("report", aid_b, b"Patient B Confidential Report", patient_id=pat_b["patient_id"])

    try:
        crypto_module.retrieve_decrypted_artifact("report", aid_b, requesting_user=pat_a)
        assert False, "Patient A should have been blocked from decrypting Patient B's artifact"
    except PermissionError:
        print("PASS test_09_patient_isolation_decryption (PermissionError raised)")


def test_10_doctor_consent_decryption():
    """Doctor with active consent can decrypt; doctor without consent is blocked."""
    pat = _register_patient("pat_doc_dec", "pat_doc_dec@test.com")
    doc_consented = _register_doctor("dr_allowed", "dr_allowed@hospital.com")
    doc_unconsented = _register_doctor("dr_denied", "dr_denied@hospital.com")

    db_module.grant_doctor_access(pat["patient_id"], doc_consented["doctor_id"])

    aid = db_module.save_analysis(
        filename="doc_test.wav", duration_seconds=30.0,
        prediction="CN", cn_score=0.75, ad_score=0.25,
        quality_status="Good", patient_id=pat["patient_id"]
    )
    secret_pdf = b"Medical Report for Doctor Review"
    crypto_module.store_encrypted_artifact("report", aid, secret_pdf, patient_id=pat["patient_id"])

    # Unverified doctor is blocked even if grant exists
    try:
        crypto_module.retrieve_decrypted_artifact("report", aid, requesting_user=doc_consented)
        assert False, "Unverified doctor should be blocked from decryption"
    except PermissionError:
        pass

    # Verify doctor, now consented doctor decrypts successfully
    db_module.verify_doctor(doc_consented["doctor_id"])
    data = crypto_module.retrieve_decrypted_artifact("report", aid, requesting_user=doc_consented)
    assert data == secret_pdf

    # Unconsented doctor is blocked
    try:
        crypto_module.retrieve_decrypted_artifact("report", aid, requesting_user=doc_unconsented)
        assert False, "Unconsented doctor should be blocked"
    except PermissionError:
        print("PASS test_10_doctor_consent_decryption")


def test_11_revoked_doctor_decryption_blocked():
    """Revoking doctor access immediately blocks subsequent decryption attempts."""
    pat = _register_patient("pat_revoke_dec", "pat_revoke_dec@test.com")
    doc = _register_doctor("dr_to_revoke", "dr_to_revoke@hospital.com")

    db_module.verify_doctor(doc["doctor_id"])
    db_module.grant_doctor_access(pat["patient_id"], doc["doctor_id"])
    aid = db_module.save_analysis(
        filename="revoke_test.wav", duration_seconds=20.0,
        prediction="CN", cn_score=0.8, ad_score=0.2,
        quality_status="Good", patient_id=pat["patient_id"]
    )
    crypto_module.store_encrypted_artifact("report", aid, b"Clinical Notes", patient_id=pat["patient_id"])

    # Allowed initially
    assert crypto_module.retrieve_decrypted_artifact("report", aid, requesting_user=doc) == b"Clinical Notes"

    # Revoke access
    db_module.revoke_doctor_access(pat["patient_id"], doc["doctor_id"])

    # Now blocked
    try:
        crypto_module.retrieve_decrypted_artifact("report", aid, requesting_user=doc)
        assert False, "Revoked doctor should be blocked from decryption"
    except PermissionError:
        print("PASS test_11_revoked_doctor_decryption_blocked")


def test_12_legacy_migration_to_vault():
    """Migration scans unencrypted analyses, encrypts their reports, and updates vault records."""
    aid_unenc = db_module.save_analysis(
        filename="legacy_speech.wav", duration_seconds=18.0,
        prediction="CN", cn_score=0.88, ad_score=0.12,
        quality_status="Good"
    )

    res = crypto_module.migrate_existing_analyses_to_vault()
    assert res["status"] == "COMPLETED"
    assert res["migrated_count"] >= 1, "At least 1 report should have been migrated"

    # Confirm it is now in vault
    vault_rec = crypto_module.get_encrypted_artifact_record("report", aid_unenc)
    assert vault_rec is not None, "Legacy report should now have an encrypted vault record"
    print(f"PASS test_12_legacy_migration_to_vault ({res['migrated_count']} migrated)")


def test_13_no_keys_in_vault_records():
    """Confirms encryption keys are never stored in the database or vault filenames."""
    from backend.database import get_connection
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM encrypted_artifacts LIMIT 5")
        rows = cursor.fetchall()
        for r in rows:
            d = dict(r)
            # Ensure no key column exists
            assert "key" not in d
            assert "encryption_key" not in d
            assert "master_key" not in d
            # Ensure filenames do not contain key data
            assert len(d["vault_filename"]) < 60
    print("PASS test_13_no_keys_in_vault_records (Zero key leakage)")


if __name__ == "__main__":
    tests = [
        test_01_aes_gcm_roundtrip,
        test_02_unique_nonces,
        test_03_tamper_detection_ciphertext,
        test_04_tamper_detection_auth_tag,
        test_05_tamper_detection_wrong_key,
        test_06_entity_key_derivation,
        test_07_envelope_packing,
        test_08_vault_storage_and_retrieval,
        test_09_patient_isolation_decryption,
        test_10_doctor_consent_decryption,
        test_11_revoked_doctor_decryption_blocked,
        test_12_legacy_migration_to_vault,
        test_13_no_keys_in_vault_records,
    ]

    passed = 0
    failed = 0
    errors = []
    for test in tests:
        try:
            test()
            passed += 1
        except Exception as exc:
            failed += 1
            errors.append((test.__name__, exc))
            print(f"FAIL {test.__name__}: {exc}")

    print(f"\n{'='*55}")
    print(f"Phase 5 AES-256-GCM Vault Tests: {passed}/{len(tests)} PASS  |  {failed} FAIL")
    if errors:
        print("\nFailures:")
        for name, err in errors:
            print(f"  {name}: {err}")
    print('='*55)
    sys.exit(0 if failed == 0 else 1)
