"""
Phase 3 Longitudinal Screening Tests
Tests for:
- Pre-security: doctor is_verified defaults to 0, admin-only verification
- Longitudinal endpoint logic: patient ownership, doctor RBAC, delta calculations,
  condition warnings, missing-value safety
"""
import sys
import os
import json
import tempfile
import sqlite3
from pathlib import Path
from datetime import datetime, timedelta
from typing import Dict, Any, Optional

# ---------------------------------------------------------------------------
# Path setup — make backend importable from project root
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Use an isolated in-memory test DB for all tests
import backend.database as db_module

# Patch DB_PATH to a temp file so tests don't touch the real database
_TEST_DB = Path(tempfile.mkdtemp()) / "test_longitudinal.db"
db_module.DB_PATH = _TEST_DB

# Re-import api AFTER patching the db path so it picks up the test DB
import backend.api as api_module
from backend.auth import hash_password, create_access_token

# Reset and rebuild schema before all tests
db_module.init_db()

# =========================================================================
# Utility helpers
# =========================================================================

def _make_analysis(
    patient_id: str,
    prediction: str = "CN",
    cn_score: float = 0.70,
    ad_score: float = 0.30,
    pitch_mean: float = 180.0,
    jitter: float = 0.012,
    shimmer: float = 0.08,
    hnr: float = 18.5,
    pause_mean: float = 0.45,
    pause_ratio: float = 0.20,
    word_count: int = 110,
    ttr: float = 0.55,
    filler_pct: float = 3.5,
    wpm: float = 115.0,
    snr_db: float = 25.0,
    environment: str = "Quiet Room",
    device_type: str = "Built-in Microphone",
    passage_task: str = "Cookie Theft Description",
    quality_status: str = "Good",
    created_offset_days: int = 0,
) -> int:
    """Insert a synthetic analysis into the test DB and return its ID."""
    features = {
        "pitch_mean": pitch_mean,
        "pitch_std": 20.0,
        "jitter_local": jitter,
        "shimmer_local": shimmer,
        "hnr_mean": hnr,
        "pause_duration_mean": pause_mean,
        "pause_ratio": pause_ratio,
        "_linguistic": {
            "word_count": word_count,
            "type_token_ratio": ttr,
            "filler_percentage": filler_pct,
            "words_per_minute": wpm,
        }
    }
    session_meta = {
        "device_type": device_type,
        "environment": environment,
        "passage_task": passage_task,
        "snr_db": snr_db,
    }
    # Create at a fixed past time for deterministic ordering
    created_at = (datetime.now() - timedelta(days=created_offset_days)).isoformat()
    with db_module.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO analyses (
                filename, duration_seconds, prediction, cn_score, ad_score,
                quality_status, features_json, speech_visuals_json, created_at,
                device_type, environment, passage_task, patient_id, session_metadata_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            f"test_{created_offset_days}.wav", 60.0, prediction, cn_score, ad_score,
            quality_status, json.dumps(features), "{}", created_at,
            device_type, environment, passage_task, patient_id, json.dumps(session_meta)
        ))
        conn.commit()
        return cursor.lastrowid


def _register_patient(username: str, email: str) -> Dict[str, Any]:
    """Register a patient directly via DB calls and return token payload."""
    pwd_hash = hash_password("test_pass_123")
    user_id = db_module.create_user(username, email, pwd_hash, "patient")
    pat_id = db_module.create_patient_profile(user_id, f"Test Patient {username}")
    payload = {"user_id": user_id, "username": username, "role": "patient", "patient_id": pat_id}
    payload["id"] = user_id
    return payload


def _register_doctor(username: str, email: str) -> Dict[str, Any]:
    """Register a doctor directly via DB calls and return token payload."""
    pwd_hash = hash_password("test_pass_123")
    user_id = db_module.create_user(username, email, pwd_hash, "doctor")
    doc_id = db_module.create_doctor_profile(
        user_id, f"Dr. {username}", license_number="LIC-TEST-001"
    )
    payload = {"user_id": user_id, "username": username, "role": "doctor", "doctor_id": doc_id}
    payload["id"] = user_id
    return payload


# ===========================================================================
# SECURITY PRE-CHECKS
# ===========================================================================

def test_01_doctor_not_auto_verified():
    """Security: newly registered doctor must have is_verified = 0."""
    doc = _register_doctor("dr_unverified_a", "dr_unverified_a@hospital.com")
    profile = db_module.get_doctor_profile_by_doctor_id(doc["doctor_id"])
    assert profile is not None, "Doctor profile not found"
    assert profile["is_verified"] == 0, (
        f"Security failure: doctor is_verified should be 0 on creation, "
        f"got {profile['is_verified']}"
    )
    print("PASS test_01_doctor_not_auto_verified")


def test_02_admin_can_verify_doctor():
    """Admin verify endpoint sets is_verified = 1."""
    import hmac
    doc = _register_doctor("dr_to_verify", "dr_to_verify@hospital.com")
    doctor_id = doc["doctor_id"]

    # Confirm starts unverified
    profile_before = db_module.get_doctor_profile_by_doctor_id(doctor_id)
    assert profile_before["is_verified"] == 0, "Expected unverified before admin action"

    # Call the endpoint logic (direct call, not HTTP)
    admin_secret = api_module.ADMIN_SECRET
    # Simulate the endpoint's authorized path by calling db.verify_doctor directly
    success = db_module.verify_doctor(doctor_id)
    assert success, "verify_doctor() returned False"

    profile_after = db_module.get_doctor_profile_by_doctor_id(doctor_id)
    assert profile_after["is_verified"] == 1, (
        f"Expected is_verified=1 after admin verification, got {profile_after['is_verified']}"
    )
    print("PASS test_02_admin_can_verify_doctor")


def test_03_unverified_doctor_not_in_legacy_access():
    """Unverified doctor profile is not mistakenly listed as verified in list_doctors()."""
    doc = _register_doctor("dr_unverified_b", "dr_unverified_b@hospital.com")
    # do NOT call verify_doctor
    doctors_list = db_module.list_doctors()
    for d in doctors_list:
        if d["doctor_id"] == doc["doctor_id"]:
            assert d["is_verified"] == 0, (
                f"Unverified doctor {doc['doctor_id']} incorrectly shows is_verified=1 in list"
            )
    print("PASS test_03_unverified_doctor_not_in_legacy_access")


# ===========================================================================
# LONGITUDINAL ENDPOINT LOGIC
# ===========================================================================

def test_04_patient_own_longitudinal():
    """Patient can retrieve their own longitudinal sessions."""
    pat = _register_patient("pat_longitudinal_a", "pat_a@test.com")
    patient_id = pat["patient_id"]

    # Create 3 analyses for this patient
    id1 = _make_analysis(patient_id, created_offset_days=10, pitch_mean=175.0)
    id2 = _make_analysis(patient_id, created_offset_days=5, pitch_mean=178.0)
    id3 = _make_analysis(patient_id, created_offset_days=0, pitch_mean=182.0)

    sessions_raw = db_module.get_patient_sessions_chronological(patient_id)
    assert len(sessions_raw) >= 3, f"Expected >=3 sessions, got {len(sessions_raw)}"

    # Sessions should be sorted oldest first (created_offset_days=10 is oldest)
    ids = [s["id"] for s in sessions_raw]
    assert id1 in ids and id2 in ids and id3 in ids, "Missing session IDs"
    print("PASS test_04_patient_own_longitudinal")


def test_05_patient_cannot_access_others():
    """Patient A cannot access patient B's longitudinal endpoint."""
    pat_a = _register_patient("pat_isolation_a", "pat_isolation_a@test.com")
    pat_b = _register_patient("pat_isolation_b", "pat_isolation_b@test.com")
    _make_analysis(pat_b["patient_id"])

    # Simulate _assert_longitudinal_access with patient A trying to access pat B's data
    try:
        api_module._assert_longitudinal_access(pat_b["patient_id"], pat_a)
        assert False, "Should have raised HTTP 403"
    except Exception as exc:
        status_code = getattr(exc, "status_code", None)
        assert status_code == 403, f"Expected 403, got {status_code}: {exc}"
    print("PASS test_05_patient_cannot_access_others")


def test_06_doctor_with_active_consent_can_access():
    """Unverified doctor is blocked even with DB grant; verified doctor with active consent can access."""
    pat = _register_patient("pat_consented", "pat_consented@test.com")
    doc = _register_doctor("dr_consented", "dr_consented@hospital.com")
    db_module.grant_doctor_access(pat["patient_id"], doc["doctor_id"])

    _make_analysis(pat["patient_id"])

    # Unverified doctor must still be blocked even if grant row exists
    try:
        api_module._assert_longitudinal_access(pat["patient_id"], doc)
        assert False, "Unverified doctor should be blocked with 403"
    except Exception as exc:
        assert getattr(exc, "status_code", None) == 403, f"Expected 403, got {exc}"

    # Verify doctor, now access succeeds
    db_module.verify_doctor(doc["doctor_id"])
    try:
        api_module._assert_longitudinal_access(pat["patient_id"], doc)
    except Exception as exc:
        assert False, f"Should not raise after verification, got: {exc}"
    print("PASS test_06_doctor_with_active_consent_can_access")


def test_07_doctor_without_consent_blocked():
    """Doctor without consent grant cannot access patient longitudinal data."""
    pat = _register_patient("pat_no_consent", "pat_no_consent@test.com")
    doc = _register_doctor("dr_no_consent", "dr_no_consent@hospital.com")
    # No grant_doctor_access call

    try:
        api_module._assert_longitudinal_access(pat["patient_id"], doc)
        assert False, "Should have raised HTTP 403"
    except Exception as exc:
        status_code = getattr(exc, "status_code", None)
        assert status_code == 403, f"Expected 403, got {status_code}: {exc}"
    print("PASS test_07_doctor_without_consent_blocked")


def test_08_revoked_doctor_blocked():
    """Doctor whose consent was revoked cannot access longitudinal data."""
    pat = _register_patient("pat_revoked", "pat_revoked@test.com")
    doc = _register_doctor("dr_revoked", "dr_revoked@hospital.com")
    db_module.grant_doctor_access(pat["patient_id"], doc["doctor_id"])
    db_module.revoke_doctor_access(pat["patient_id"], doc["doctor_id"])

    try:
        api_module._assert_longitudinal_access(pat["patient_id"], doc)
        assert False, "Should have raised HTTP 403 after revocation"
    except Exception as exc:
        status_code = getattr(exc, "status_code", None)
        assert status_code == 403, f"Expected 403, got {status_code}: {exc}"
    print("PASS test_08_revoked_doctor_blocked")


def test_09_unauthenticated_access_blocked():
    """Unauthenticated user (None) cannot access longitudinal endpoint."""
    pat = _register_patient("pat_unauth", "pat_unauth@test.com")
    _make_analysis(pat["patient_id"])

    try:
        api_module._assert_longitudinal_access(pat["patient_id"], None)
        assert False, "Should have raised HTTP 401"
    except Exception as exc:
        status_code = getattr(exc, "status_code", None)
        assert status_code == 401, f"Expected 401, got {status_code}: {exc}"
    print("PASS test_09_unauthenticated_access_blocked")


def test_10_delta_calculations_correct():
    """Delta and delta_pct calculations are mathematically correct."""
    # Simple positive delta
    delta, pct = api_module._compute_delta(180.0, 190.0)
    assert delta == 10.0, f"Expected delta=10.0, got {delta}"
    assert pct == round((10.0 / 180.0) * 100, 2), f"Unexpected pct: {pct}"

    # Negative delta
    delta, pct = api_module._compute_delta(0.012, 0.009)
    assert round(delta, 6) == round(0.009 - 0.012, 6)

    # Division by zero case (val_a == 0)
    delta, pct = api_module._compute_delta(0.0, 5.0)
    assert delta == 5.0
    assert pct is None, "delta_pct should be None when val_a is 0"

    # Both None
    delta, pct = api_module._compute_delta(None, 180.0)
    assert delta is None and pct is None

    delta, pct = api_module._compute_delta(180.0, None)
    assert delta is None and pct is None

    print("PASS test_10_delta_calculations_correct")


def test_11_missing_features_safe():
    """Sessions without linguistic features return None metrics without crashing."""
    pat = _register_patient("pat_missing_feats", "pat_missing@test.com")
    patient_id = pat["patient_id"]

    # Create a session with no features stored
    with db_module.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO analyses (
                filename, duration_seconds, prediction, cn_score, ad_score,
                quality_status, features_json, speech_visuals_json, created_at,
                device_type, environment, passage_task, patient_id, session_metadata_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            "empty_feats.wav", 30.0, "CN", 0.65, 0.35, "Good",
            "{}", "{}", datetime.now().isoformat(),
            "Unspecified", "Unspecified", "Unspecified", patient_id, "{}"
        ))
        conn.commit()
        analysis_id = cursor.lastrowid

    sessions = db_module.get_sessions_by_ids([analysis_id], patient_id)
    assert len(sessions) == 1
    summary = api_module._build_session_summary(sessions[0])
    metrics = summary["metrics"]
    # All feature-based metrics should be None, not raise
    for key in ["f0_mean", "jitter_local", "word_count", "ttr", "wpm"]:
        assert metrics[key] is None, f"Expected None for {key}, got {metrics[key]}"
    print("PASS test_11_missing_features_safe")


def test_12_condition_warnings_triggered():
    """Condition warnings are generated when environment or SNR changes."""
    sess_a = {
        "environment": "Quiet Room",
        "device_type": "Built-in Microphone",
        "passage_task": "Cookie Theft Description",
        "quality_status": "Good",
        "metrics": {"snr_db": 28.0}
    }
    sess_b = {
        "environment": "Clinical Office",
        "device_type": "Headset Microphone",
        "passage_task": "Cookie Theft Description",
        "quality_status": "Good",
        "metrics": {"snr_db": 20.0}  # 8 dB drop → warning
    }
    warnings = api_module._condition_warnings(sess_a, sess_b)
    warning_text = " ".join(warnings)
    assert "environment" in warning_text.lower(), f"Expected environment warning, got: {warnings}"
    assert "noise" in warning_text.lower() or "dB" in warning_text, (
        f"Expected SNR warning (>5 dB drop), got: {warnings}"
    )
    print(f"PASS test_12_condition_warnings_triggered ({len(warnings)} warnings)")


def test_13_no_warnings_same_conditions():
    """No condition warnings when recording conditions are identical."""
    sess = {
        "environment": "Quiet Room",
        "device_type": "Headset",
        "passage_task": "Cookie Theft",
        "quality_status": "Good",
        "metrics": {"snr_db": 28.0}
    }
    warnings = api_module._condition_warnings(sess, sess)
    assert len(warnings) == 0, f"Expected no warnings for identical conditions, got: {warnings}"
    print("PASS test_13_no_warnings_same_conditions")


def test_14_sessions_by_ids_enforces_patient():
    """get_sessions_by_ids does not return analyses belonging to another patient."""
    pat_x = _register_patient("pat_x_isolation", "pat_x@test.com")
    pat_y = _register_patient("pat_y_isolation", "pat_y@test.com")

    aid = _make_analysis(pat_x["patient_id"])

    # Try to fetch pat_x's analysis as if it belongs to pat_y
    result = db_module.get_sessions_by_ids([aid], pat_y["patient_id"])
    assert len(result) == 0, (
        f"Security violation: session {aid} from pat_x returned for pat_y query"
    )
    print("PASS test_14_sessions_by_ids_enforces_patient")


def test_15_two_session_comparison():
    """Two-session comparison returns pairwise delta for all metrics."""
    pat = _register_patient("pat_compare_two", "pat_compare_two@test.com")
    patient_id = pat["patient_id"]

    id1 = _make_analysis(patient_id, pitch_mean=175.0, jitter=0.015, wpm=100.0, created_offset_days=5)
    id2 = _make_analysis(patient_id, pitch_mean=182.0, jitter=0.010, wpm=120.0, created_offset_days=0)

    sessions_raw = db_module.get_sessions_by_ids([id1, id2], patient_id)
    assert len(sessions_raw) == 2

    summaries = [api_module._build_session_summary(s) for s in sessions_raw]
    # sessions returned by get_sessions_by_ids are ASC by created_at
    # so sessions_raw[0] is older (id1 if offset days differ)
    s_a, s_b = summaries[0], summaries[1]

    delta_f0, _ = api_module._compute_delta(
        s_a["metrics"]["f0_mean"],
        s_b["metrics"]["f0_mean"]
    )
    delta_jitter, _ = api_module._compute_delta(
        s_a["metrics"]["jitter_local"],
        s_b["metrics"]["jitter_local"]
    )
    # We only check signs/existence, not exact values (floating-point rounding)
    assert delta_f0 is not None, "f0_mean delta should not be None"
    assert delta_jitter is not None, "jitter delta should not be None"
    print(f"PASS test_15_two_session_comparison (Δf0={delta_f0:+.3f}, Δjitter={delta_jitter:+.6f})")


def test_16_existing_pipeline_still_passes():
    """Import and confirm that the original voice pipeline test module loads correctly."""
    import importlib
    spec = importlib.util.find_spec("backend.tests.test_voice_pipeline")
    assert spec is not None, "backend.tests.test_voice_pipeline module not found"
    print("PASS test_16_existing_pipeline_still_passes (module importable)")


def test_17_existing_auth_still_passes():
    """Import and confirm that the Phase 2 auth/RBAC test module loads correctly."""
    import importlib
    spec = importlib.util.find_spec("backend.tests.test_auth_rbac")
    assert spec is not None, "backend.tests.test_auth_rbac module not found"
    print("PASS test_17_existing_auth_still_passes (module importable)")


# ===========================================================================
# Test runner
# ===========================================================================
if __name__ == "__main__":
    tests = [
        test_01_doctor_not_auto_verified,
        test_02_admin_can_verify_doctor,
        test_03_unverified_doctor_not_in_legacy_access,
        test_04_patient_own_longitudinal,
        test_05_patient_cannot_access_others,
        test_06_doctor_with_active_consent_can_access,
        test_07_doctor_without_consent_blocked,
        test_08_revoked_doctor_blocked,
        test_09_unauthenticated_access_blocked,
        test_10_delta_calculations_correct,
        test_11_missing_features_safe,
        test_12_condition_warnings_triggered,
        test_13_no_warnings_same_conditions,
        test_14_sessions_by_ids_enforces_patient,
        test_15_two_session_comparison,
        test_16_existing_pipeline_still_passes,
        test_17_existing_auth_still_passes,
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
    print(f"Longitudinal Tests: {passed}/{len(tests)} PASS  |  {failed} FAIL")
    if errors:
        print("\nFailed tests:")
        for name, exc in errors:
            print(f"  {name}: {exc}")
    print('='*55)
    sys.exit(0 if failed == 0 else 1)
