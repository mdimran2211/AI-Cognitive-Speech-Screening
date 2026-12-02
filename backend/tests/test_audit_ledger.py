"""
Phase 4: Cryptographic Audit Ledger & Tamper-Evident Hash Chain Test Suite
Tests for:
- Genesis block creation and format
- Hash-chain block linking (previous_hash == parent.block_hash)
- Tamper detection on modified payload or broken hash link
- SHA-256 report integrity verification (authentic vs modified)
- Role-Based Access Control on audit trail queries
- Hyperledger Fabric transaction identifier compatibility
- Auto-recording of access grant, revocation, and report download events
"""

import sys
import os
import json
import tempfile
from pathlib import Path
from datetime import datetime

# Setup project root import
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import backend.database as db_module

# Isolated test DB
_TEST_DB = Path(tempfile.mkdtemp()) / "test_phase4_ledger.db"
db_module.DB_PATH = _TEST_DB

import backend.ledger as ledger_module
import backend.api as api_module
from backend.auth import hash_password, create_access_token
from backend.reports import generate_pdf_report

# Initialize DB and ledger tables
db_module.init_db()
ledger_module.init_ledger_db()


def _register_patient(username: str, email: str):
    pwd_hash = hash_password("pass_123456")
    uid = db_module.create_user(username, email, pwd_hash, "patient")
    pid = db_module.create_patient_profile(uid, f"Patient {username}")
    return {"id": uid, "user_id": uid, "username": username, "role": "patient", "patient_id": pid}


def _register_doctor(username: str, email: str):
    pwd_hash = hash_password("pass_123456")
    uid = db_module.create_user(username, email, pwd_hash, "doctor")
    did = db_module.create_doctor_profile(uid, f"Dr. {username}", "LIC-LEDGER-001")
    return {"id": uid, "user_id": uid, "username": username, "role": "doctor", "doctor_id": did}


def _make_dummy_analysis(patient_id: str = None) -> int:
    return db_module.save_analysis(
        filename="sample_test.wav",
        duration_seconds=30.0,
        prediction="CN",
        cn_score=0.85,
        ad_score=0.15,
        quality_status="Good",
        features_dict={"pitch_mean": 185.0, "jitter_local": 0.01},
        visuals_dict={},
        patient_id=patient_id
    )


def test_01_genesis_block_creation():
    """Genesis block must exist at index 0 with 64 zero previous_hash."""
    genesis = ledger_module.get_audit_trail(limit=100)[-1]
    assert genesis["block_index"] == 0, f"Expected block_index 0, got {genesis['block_index']}"
    assert genesis["previous_hash"] == "0" * 64, f"Invalid genesis previous_hash: {genesis['previous_hash']}"
    assert genesis["event_type"] == "GENESIS"
    assert genesis["fabric_tx_id"].startswith("tx_")
    print("PASS test_01_genesis_block_creation")


def test_02_record_audit_event_hash_chaining():
    """Consecutive events must strictly chain previous_hash to previous block_hash."""
    b1 = ledger_module.record_audit_event(
        event_type="ANALYSIS_RECORDED",
        entity_id="ANALYSIS-101",
        actor_id="PAT-TEST1",
        payload_hash=ledger_module.compute_sha256("payload_1")
    )
    b2 = ledger_module.record_audit_event(
        event_type="REPORT_GENERATED",
        entity_id="ANALYSIS-101",
        actor_id="PAT-TEST1",
        payload_hash=ledger_module.compute_sha256("payload_2")
    )

    assert b2["block_index"] == b1["block_index"] + 1, "Index must increment by 1"
    assert b2["previous_hash"] == b1["block_hash"], "b2.previous_hash must match b1.block_hash"
    assert b1["fabric_tx_id"].startswith("tx_")
    assert b2["fabric_tx_id"].startswith("tx_")
    print(f"PASS test_02_record_audit_event_hash_chaining (Block #{b1['block_index']} -> #{b2['block_index']})")


def test_03_verify_ledger_chain_intact():
    """Unmodified ledger chain must report is_valid = True."""
    result = ledger_module.verify_ledger_chain()
    assert result["is_valid"] is True, f"Chain check failed: {result}"
    assert result["total_blocks"] >= 3
    assert result["broken_at_block"] is None
    print(f"PASS test_03_verify_ledger_chain_intact ({result['total_blocks']} blocks verified)")


def test_04_tamper_detection_modified_payload():
    """Direct database modification of payload_hash must be immediately detected."""
    # Add a block to tamper with
    target_block = ledger_module.record_audit_event(
        event_type="REPORT_GENERATED",
        entity_id="ANALYSIS-TAMPER-1",
        actor_id="PAT-TAMPER",
        payload_hash=ledger_module.compute_sha256("genuine_report_pdf")
    )
    b_idx = target_block["block_index"]

    # Tamper with the payload hash directly in the SQLite table
    with db_module.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE audit_ledger SET payload_hash = ? WHERE block_index = ?",
            (ledger_module.compute_sha256("fraudulent_altered_pdf"), b_idx)
        )
        conn.commit()

    # Run verification — MUST fail
    check = ledger_module.verify_ledger_chain()
    assert check["is_valid"] is False, "Tampering should have invalidated the chain!"
    assert check["broken_at_block"] == b_idx, f"Expected broken at #{b_idx}, got {check['broken_at_block']}"

    # Revert modification so remaining tests run on clean chain
    with db_module.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE audit_ledger SET payload_hash = ? WHERE block_index = ?",
            (target_block["payload_hash"], b_idx)
        )
        conn.commit()

    # Confirm restored
    assert ledger_module.verify_ledger_chain()["is_valid"] is True
    print(f"PASS test_04_tamper_detection_modified_payload (Detected at #{b_idx})")


def test_05_tamper_detection_modified_prev_hash():
    """Modifying previous_hash to fake block origin must be detected."""
    target_block = ledger_module.record_audit_event(
        event_type="REPORT_GENERATED",
        entity_id="ANALYSIS-TAMPER-2",
        actor_id="PAT-TAMPER",
        payload_hash=ledger_module.compute_sha256("report_test_2")
    )
    b_idx = target_block["block_index"]

    # Tamper with previous_hash
    with db_module.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE audit_ledger SET previous_hash = ? WHERE block_index = ?",
            ("f" * 64, b_idx)
        )
        conn.commit()

    check = ledger_module.verify_ledger_chain()
    assert check["is_valid"] is False
    assert check["broken_at_block"] == b_idx

    # Restore
    with db_module.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE audit_ledger SET previous_hash = ? WHERE block_index = ?",
            (target_block["previous_hash"], b_idx)
        )
        conn.commit()
    print("PASS test_05_tamper_detection_modified_prev_hash")


def test_06_sha256_report_verification_authentic():
    """An authentic PDF report matching the recorded hash returns VERIFIED_AUTHENTIC."""
    aid = _make_dummy_analysis()
    item = db_module.get_analysis_by_id(aid)
    pdf_bytes = generate_pdf_report(item)
    pdf_hash = ledger_module.compute_sha256(pdf_bytes)

    # Record report generation
    ledger_module.record_audit_event(
        event_type="REPORT_GENERATED",
        entity_id=f"ANALYSIS-{aid}",
        actor_id="PAT-TEST",
        payload_hash=pdf_hash
    )

    # Verify identical bytes
    res = ledger_module.verify_report_integrity(aid, pdf_bytes)
    assert res["is_authentic"] is True
    assert res["status"] == "VERIFIED_AUTHENTIC"
    assert res["calculated_hash"] == pdf_hash
    assert res["recorded_hash"] == pdf_hash
    print(f"PASS test_06_sha256_report_verification_authentic (Hash: {pdf_hash[:16]}...)")


def test_07_sha256_report_verification_tampered():
    """Altered PDF bytes (even 1 byte change) return MODIFIED_TAMPERED."""
    aid = _make_dummy_analysis()
    item = db_module.get_analysis_by_id(aid)
    pdf_bytes = generate_pdf_report(item)
    pdf_hash = ledger_module.compute_sha256(pdf_bytes)

    ledger_module.record_audit_event(
        event_type="REPORT_GENERATED",
        entity_id=f"ANALYSIS-{aid}",
        actor_id="PAT-TEST",
        payload_hash=pdf_hash
    )

    # Tamper with the PDF bytes (flip one byte)
    tampered_bytes = bytearray(pdf_bytes)
    tampered_bytes[len(tampered_bytes) // 2] ^= 0xFF
    tampered_bytes = bytes(tampered_bytes)

    res = ledger_module.verify_report_integrity(aid, tampered_bytes)
    assert res["is_authentic"] is False
    assert res["status"] == "MODIFIED_TAMPERED"
    assert res["calculated_hash"] != res["recorded_hash"]
    print("PASS test_07_sha256_report_verification_tampered")


def test_08_audit_trail_patient_isolation():
    """Patient A cannot retrieve audit ledger entries for Patient B."""
    pat_a = _register_patient("pat_audit_a", "pat_audit_a@test.com")
    pat_b = _register_patient("pat_audit_b", "pat_audit_b@test.com")

    aid_b = _make_dummy_analysis(patient_id=pat_b["patient_id"])
    ledger_module.record_audit_event(
        event_type="REPORT_GENERATED",
        entity_id=f"ANALYSIS-{aid_b}",
        actor_id=pat_b["patient_id"],
        payload_hash=ledger_module.compute_sha256("pat_b_report")
    )

    # Call endpoint function simulating Patient A
    res = api_module.get_audit_trail_endpoint(current_user=pat_a)
    trail = res["trail"]
    for event in trail:
        assert event["actor_id"] != pat_b["patient_id"], (
            f"Isolation breach: Patient A saw event from {pat_b['patient_id']}"
        )
        assert event["entity_id"] != f"ANALYSIS-{aid_b}", (
            f"Isolation breach: Patient A saw analysis of Patient B"
        )
    print("PASS test_08_audit_trail_patient_isolation")


def test_09_audit_trail_doctor_consent_access():
    """Doctor can see events of consented patient, but not unconsented patient."""
    pat_consented = _register_patient("pat_consented_l", "pat_consented_l@test.com")
    pat_unconsented = _register_patient("pat_unconsented_l", "pat_unconsented_l@test.com")
    doc = _register_doctor("dr_ledger", "dr_ledger@hospital.com")

    # Grant DB consent before verification -> unverified doctor still cannot see patient analysis
    db_module.grant_doctor_access(pat_consented["patient_id"], doc["doctor_id"])

    aid_consented = _make_dummy_analysis(patient_id=pat_consented["patient_id"])
    aid_unconsented = _make_dummy_analysis(patient_id=pat_unconsented["patient_id"])

    ledger_module.record_audit_event(
        event_type="REPORT_GENERATED",
        entity_id=f"ANALYSIS-{aid_consented}",
        actor_id=pat_consented["patient_id"],
        payload_hash=ledger_module.compute_sha256("report_consented")
    )
    ledger_module.record_audit_event(
        event_type="REPORT_GENERATED",
        entity_id=f"ANALYSIS-{aid_unconsented}",
        actor_id=pat_unconsented["patient_id"],
        payload_hash=ledger_module.compute_sha256("report_unconsented")
    )

    res_unv = api_module.get_audit_trail_endpoint(current_user=doc)
    entity_ids_unv = [e["entity_id"] for e in res_unv["trail"]]
    assert f"ANALYSIS-{aid_consented}" not in entity_ids_unv, "Unverified doctor must not see patient analysis"

    # Admin verifies doctor -> now verified doctor sees consented patient analysis only
    db_module.verify_doctor(doc["doctor_id"])
    res = api_module.get_audit_trail_endpoint(current_user=doc)
    entity_ids = [e["entity_id"] for e in res["trail"]]

    assert f"ANALYSIS-{aid_consented}" in entity_ids, "Verified doctor should see consented patient analysis"
    assert f"ANALYSIS-{aid_unconsented}" not in entity_ids, "Doctor should NOT see unconsented patient analysis"
    print("PASS test_09_audit_trail_doctor_consent_access")


def test_10_fabric_tx_id_format():
    """All generated blocks must produce a valid audit reference tx_id."""
    block = ledger_module.record_audit_event(
        event_type="DOCTOR_VERIFIED",
        entity_id="DOCTOR-DOC-TEST",
        actor_id="ADMIN",
        payload_hash=ledger_module.compute_sha256("verify_admin")
    )
    tx_id = block["fabric_tx_id"]
    assert tx_id.startswith("tx_"), f"Tx ID must start with tx_, got {tx_id}"
    assert len(tx_id) == 35, f"Expected tx_ + 32 hex = 35 chars, got {len(tx_id)}"
    print(f"PASS test_10_fabric_tx_id_format (Tx: {tx_id})")


def test_11_audit_event_recording_on_grant_and_revoke():
    """API endpoints for granting and revoking consent record audit ledger blocks."""
    pat = _register_patient("pat_grant_audit", "pat_grant_audit@test.com")
    doc = _register_doctor("dr_grant_audit", "dr_grant_audit@hospital.com")
    db_module.verify_doctor(doc["doctor_id"])

    # Grant access via API endpoint logic
    grant_req = api_module.GrantAccessRequest(doctor_id=doc["doctor_id"], notes="Clinical review")
    api_module.create_patient_access_grant(grant_req, current_user=pat)

    # Check that DOCTOR_ACCESS_GRANTED event was recorded
    grant_events = ledger_module.get_audit_trail(
        entity_id=f"ACCESS-{pat['patient_id']}-{doc['doctor_id']}",
        event_type="DOCTOR_ACCESS_GRANTED"
    )
    assert len(grant_events) >= 1, "DOCTOR_ACCESS_GRANTED event missing from ledger"
    assert grant_events[0]["actor_id"] == pat["patient_id"]

    # Revoke access via API endpoint logic
    api_module.revoke_patient_access_grant(doc["doctor_id"], current_user=pat)

    revoke_events = ledger_module.get_audit_trail(
        entity_id=f"ACCESS-{pat['patient_id']}-{doc['doctor_id']}",
        event_type="DOCTOR_ACCESS_REVOKED"
    )
    assert len(revoke_events) >= 1, "DOCTOR_ACCESS_REVOKED event missing from ledger"
    assert revoke_events[0]["actor_id"] == pat["patient_id"]
    print("PASS test_11_audit_event_recording_on_grant_and_revoke")


if __name__ == "__main__":
    tests = [
        test_01_genesis_block_creation,
        test_02_record_audit_event_hash_chaining,
        test_03_verify_ledger_chain_intact,
        test_04_tamper_detection_modified_payload,
        test_05_tamper_detection_modified_prev_hash,
        test_06_sha256_report_verification_authentic,
        test_07_sha256_report_verification_tampered,
        test_08_audit_trail_patient_isolation,
        test_09_audit_trail_doctor_consent_access,
        test_10_fabric_tx_id_format,
        test_11_audit_event_recording_on_grant_and_revoke,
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
    print(f"Phase 4 Audit Ledger Tests: {passed}/{len(tests)} PASS  |  {failed} FAIL")
    if errors:
        print("\nFailures:")
        for name, err in errors:
            print(f"  {name}: {err}")
    print('='*55)
    sys.exit(0 if failed == 0 else 1)
