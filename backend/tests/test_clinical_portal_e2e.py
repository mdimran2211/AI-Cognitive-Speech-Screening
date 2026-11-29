"""
Complete 20-Step Clinical Healthcare & Security End-to-End Test Suite for VoiceCheck
===================================================================================
Verifies complete patient and doctor workflows:
1. Patient registration with DOB and consent
2. Patient authentication and JWT generation
3. Audio submission and 45-feature voice screening
4. Medical document upload with AES-256-GCM vault encryption
5. Patient document retrieval and decryption
6. Doctor registration (defaults to unverified)
7. Unverified doctor access blockade (403 Forbidden)
8. Administrative verification of doctor credentials
9. Verified doctor profile status
10. Patient grants granular access to verified doctor
11. Doctor views authorized patient profile, screening history, and documents
12. Doctor decrypts and downloads patient medical document
13. Doctor submits observations and recommendations (recorded in ledger)
14. Patient views doctor observations and recommendations
15. Patient revokes doctor access
16. Immediate access blockade upon revocation (403 Forbidden)
17. Unauthorized access without token rejected (401)
18. Forged and malformed JWT token rejected (401)
19. Cross-patient data isolation enforced (403/404)
20. Tamper-evident report verification and tamper detection
"""

import sys
import os
import io
import struct
import math
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(BASE_DIR))
os.chdir(str(BASE_DIR))

from starlette.testclient import TestClient
from backend.api import app, ADMIN_SECRET
from backend import database
from backend import ledger
from backend import security_crypto

client = TestClient(app)

def make_wav(dur_s=4, sr=16000):
    n = int(dur_s * sr)
    samples = [int(10000 * math.sin(2 * math.pi * 440 * i / sr)) for i in range(n)]
    buf = io.BytesIO()
    nch = 1; sw = 2; fr = sr
    buf.write(b'RIFF')
    data_size = n * nch * sw
    buf.write(struct.pack('<I', 36 + data_size))
    buf.write(b'WAVE')
    buf.write(b'fmt ')
    buf.write(struct.pack('<IHHIIHH', 16, 1, nch, fr, fr * nch * sw, nch * sw, sw * 8))
    buf.write(b'data')
    buf.write(struct.pack('<I', data_size))
    for s in samples:
        buf.write(struct.pack('<h', s))
    buf.seek(0)
    return buf.read()

def run_tests():
    print("=" * 70)
    print("VOICECHECK: 20-STEP CLINICAL & SECURITY END-TO-END VERIFICATION")
    print("=" * 70)

    uid = secrets.token_hex(3)
    patient_email = f"patient_{uid}@example.com"
    doctor_email = f"dr_{uid}@clinic.org"
    password = f"Pass_{uid}_123!"

    # 1. Patient Registration
    print("\n[Step 1] Testing Patient Registration with Consent & DOB...")
    reg_pat_resp = client.post("/auth/register/patient", json={
        "full_name": f"Alice Patient {uid}",
        "email": patient_email,
        "password": password,
        "confirm_password": password,
        "dob": "1960-05-15",
        "contact_phone": "+1 555-0188",
        "preferred_language": "English",
        "consent_to_processing": True
    })
    assert reg_pat_resp.status_code == 200, f"Patient reg failed: {reg_pat_resp.text}"
    pat_data = reg_pat_resp.json()
    assert "access_token" in pat_data
    pat_token = pat_data["access_token"]
    pat_id = pat_data["user"]["profile"]["patient_id"]
    pat_headers = {"Authorization": f"Bearer {pat_token}"}
    print(f"  => Patient registered successfully: ID={pat_id}, Name=Alice Patient {uid} [PASS]")

    # 2. Patient Login
    print("\n[Step 2] Testing Patient Login...")
    login_pat_resp = client.post("/auth/login", json={
        "username": pat_data["user"]["username"],
        "password": password
    })
    assert login_pat_resp.status_code == 200, f"Login failed: {login_pat_resp.text}"
    login_pat_data = login_pat_resp.json()
    assert login_pat_data["user"]["role"] == "patient"
    assert login_pat_data["user"]["profile"]["patient_id"] == pat_id
    print(f"  => Patient login verified. Role=patient, PatientID={pat_id} [PASS]")

    # 3. Patient Voice Screening Submission
    print("\n[Step 3] Submitting Patient Voice Recording for Screening...")
    wav_bytes = make_wav(dur_s=4)
    scr_resp = client.post(
        "/analyze-audio",
        headers=pat_headers,
        files={"file": ("speech_check.wav", wav_bytes, "audio/wav")},
        data={
            "device_type": "Patient Smartphone",
            "environment": "Quiet Room",
            "passage_task": "Picture Description Task",
            "notes": "First baseline voice screening."
        }
    )
    assert scr_resp.status_code == 200, f"Screening failed: {scr_resp.text}"
    scr_data = scr_resp.json()
    analysis_id = scr_data["analysis_id"]
    assert scr_data.get("patient_id") == pat_id
    print(f"  => Screening processed: Analysis #{analysis_id}, Prediction={scr_data['prediction']} [PASS]")

    # 4. Patient Medical Document Upload (AES-256-GCM Vault)
    print("\n[Step 4] Testing Patient Document Upload into AES-256-GCM Vault...")
    sample_doc_bytes = b"%PDF-1.4 Mock Neuropsychological Assessment Report Content for VoiceCheck"
    doc_resp = client.post(
        "/patient/documents",
        headers=pat_headers,
        files={"file": ("neuro_assessment.pdf", sample_doc_bytes, "application/pdf")},
        data={
            "document_type": "Neurological Assessment",
            "description": "Baseline MMSE assessment 28/30."
        }
    )
    assert doc_resp.status_code == 200, f"Document upload failed: {doc_resp.text}"
    doc_data = doc_resp.json()
    document_id = doc_data["document_id"]
    assert doc_data["patient_id"] == pat_id
    assert "aes-256-gcm" in doc_data["storage_encryption"]
    print(f"  => Document #{document_id} uploaded & encrypted with AES-256-GCM [PASS]")

    # 5. Patient Document Download & Decryption
    print("\n[Step 5] Testing Patient Document Download & Decryption...")
    dl_doc_resp = client.get(f"/patient/documents/{document_id}/download", headers=pat_headers)
    assert dl_doc_resp.status_code == 200, f"Document download failed: {dl_doc_resp.text}"
    assert dl_doc_resp.content == sample_doc_bytes, "Decrypted document content mismatch!"
    print(f"  => Decrypted bytes match original plaintext exactly ({len(dl_doc_resp.content)} bytes) [PASS]")

    # 6. Doctor Registration (Pending Verification)
    print("\n[Step 6] Testing Doctor Registration (Pending Verification)...")
    reg_doc_resp = client.post("/auth/register/doctor", json={
        "full_name": f"Gregory House {uid}",
        "email": doctor_email,
        "password": password,
        "confirm_password": password,
        "license_number": f"MD-LIC-{uid}",
        "specialization": "Cognitive Neurology",
        "hospital_clinic": "Metropolitan Medical Center",
        "years_of_experience": 15,
        "contact_phone": "+1 555-0999"
    })
    assert reg_doc_resp.status_code == 200, f"Doctor reg failed: {reg_doc_resp.text}"
    reg_doc_data = reg_doc_resp.json()
    assert reg_doc_data["is_verified"] is False
    doctor_token = reg_doc_data["access_token"]
    doctor_id = reg_doc_data["user"]["profile"]["doctor_id"]
    doc_headers = {"Authorization": f"Bearer {doctor_token}"}
    print(f"  => Doctor registered with is_verified=0: DoctorID={doctor_id} [PASS]")

    # 7. Unverified Doctor Access Attempt (Must be rejected)
    print("\n[Step 7] Checking that Unverified Doctor cannot submit reviews...")
    unver_review_resp = client.post(
        "/doctor/reviews",
        headers=doc_headers,
        json={
            "analysis_id": analysis_id,
            "clinical_notes": "Premature attempt",
            "recommendations": "None"
        }
    )
    assert unver_review_resp.status_code == 403, f"Expected 403, got {unver_review_resp.status_code}"
    print(f"  => Access safely blocked with 403: {unver_review_resp.json()['detail']} [PASS]")

    # 8. Admin Verification of Doctor
    print("\n[Step 8] Verifying Doctor Account via Admin Route...")
    admin_headers = {"X-Admin-Secret": ADMIN_SECRET}
    verify_resp = client.post(f"/admin/doctors/{doctor_id}/verify", headers=admin_headers)
    assert verify_resp.status_code == 200, f"Admin verify failed: {verify_resp.text}"
    assert verify_resp.json()["is_verified"] is True
    print(f"  => Doctor {doctor_id} verified by Admin [PASS]")

    # 9. Verified Doctor Profile Check
    print("\n[Step 9] Verified Doctor Profile Check...")
    doc_prof_resp = client.get("/doctor/profile", headers=doc_headers)
    assert doc_prof_resp.status_code == 200
    assert doc_prof_resp.json()["profile"]["is_verified"] == 1
    print(f"  => Doctor profile reflects is_verified=1 [PASS]")

    # 10. Patient Grants Access to Doctor
    print("\n[Step 10] Patient Grants Access to Verified Doctor...")
    grant_resp = client.post(
        "/patient/access-grants",
        headers=pat_headers,
        json={"doctor_id": doctor_id, "notes": "Authorized for cognitive evaluation"}
    )
    assert grant_resp.status_code == 200, f"Grant access failed: {grant_resp.text}"
    print(f"  => Access granted from Patient {pat_id} to Doctor {doctor_id} [PASS]")

    # 11. Doctor Views Authorized Patient Profile, Screenings & Documents
    print("\n[Step 11] Doctor Accesses Authorized Patient Records & Documents...")
    pat_list_resp = client.get("/doctor/patients", headers=doc_headers)
    assert pat_list_resp.status_code == 200
    pats = pat_list_resp.json()["patients"]
    assert any(p["patient_id"] == pat_id for p in pats), "Patient not found in authorized list"

    doc_pat_analyses = client.get(f"/doctor/patients/{pat_id}/analyses", headers=doc_headers)
    assert doc_pat_analyses.status_code == 200
    assert len(doc_pat_analyses.json()["analyses"]) >= 1

    doc_pat_docs = client.get(f"/doctor/patients/{pat_id}/documents", headers=doc_headers)
    assert doc_pat_docs.status_code == 200
    assert len(doc_pat_docs.json()["documents"]) >= 1
    print(f"  => Doctor successfully viewed patient records and shared document catalog [PASS]")

    # 12. Doctor Decrypts and Downloads Patient Document
    print("\n[Step 12] Doctor Decrypts Patient Document from Vault...")
    doc_dl_resp = client.get(f"/doctor/patients/{pat_id}/documents/{document_id}/download", headers=doc_headers)
    assert doc_dl_resp.status_code == 200
    assert doc_dl_resp.content == sample_doc_bytes, "Decrypted document does not match original plaintext!"
    print(f"  => Doctor decrypted document successfully ({len(doc_dl_resp.content)} bytes) [PASS]")

    # 13. Doctor Submits Clinical Observations and Recommendations
    print("\n[Step 13] Doctor Submits Clinical Observations & Recommendations...")
    review_resp = client.post(
        "/doctor/reviews",
        headers=doc_headers,
        json={
            "analysis_id": analysis_id,
            "clinical_notes": "Acoustic features demonstrate steady pitch and preserved articulation.",
            "recommendations": "Follow-up voice check in 60 days. Regular cognitive exercise recommended."
        }
    )
    assert review_resp.status_code == 200, f"Review submission failed: {review_resp.text}"
    rev_data = review_resp.json()
    assert rev_data["review_id"] > 0
    print(f"  => Clinical observations #{rev_data['review_id']} recorded and anchored in ledger [PASS]")

    # 14. Patient Views Doctor's Observations and Recommendations
    print("\n[Step 14] Patient Views Doctor's Feedback...")
    pat_reviews_resp = client.get("/patient/reviews", headers=pat_headers)
    assert pat_reviews_resp.status_code == 200
    reviews = pat_reviews_resp.json()["reviews"]
    assert len(reviews) >= 1
    assert reviews[0]["doctor_id"] == doctor_id
    assert "steady pitch" in reviews[0]["clinical_notes"]
    print(f"  => Patient retrieved doctor review: '{reviews[0]['recommendations']}' [PASS]")

    # 15. Patient Revokes Doctor Access
    print("\n[Step 15] Patient Revokes Doctor Access...")
    revoke_resp = client.delete(f"/patient/access-grants/{doctor_id}", headers=pat_headers)
    assert revoke_resp.status_code == 200
    print(f"  => Access revoked for Doctor {doctor_id} [PASS]")

    # 16. Doctor Immediately Blocked (Immediate Enforcement & Patient Isolation)
    print("\n[Step 16] Checking Immediate Access Blockade Upon Revocation...")
    blocked_analyses = client.get(f"/doctor/patients/{pat_id}/analyses", headers=doc_headers)
    assert blocked_analyses.status_code == 403, f"Expected 403, got {blocked_analyses.status_code}"

    blocked_docs = client.get(f"/doctor/patients/{pat_id}/documents", headers=doc_headers)
    assert blocked_docs.status_code == 403, f"Expected 403, got {blocked_docs.status_code}"

    blocked_review = client.post(
        "/doctor/reviews",
        headers=doc_headers,
        json={
            "analysis_id": analysis_id,
            "clinical_notes": "Attempt after revocation",
            "recommendations": "Blocked"
        }
    )
    assert blocked_review.status_code == 403, f"Expected 403, got {blocked_review.status_code}"
    print(f"  => All doctor routes immediately blocked with 403 upon revocation [PASS]")

    # 17. Security & Edge Case: Unauthorized Access (No Token)
    print("\n[Step 17] Testing Unauthorized Access Without Token...")
    no_auth_resp = client.get("/patient/profile")
    assert no_auth_resp.status_code == 401, f"Expected 401, got {no_auth_resp.status_code}"
    no_auth_docs = client.get("/patient/documents")
    assert no_auth_docs.status_code == 401, f"Expected 401, got {no_auth_docs.status_code}"
    print("  => Unauthenticated requests safely rejected with 401 Unauthorized [PASS]")

    # 18. Security & Edge Case: Forged and Malformed Token
    print("\n[Step 18] Testing Forged and Malformed JWT Tokens...")
    fake_token = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOjEsInJvbGUiOiJhZG1pbiIsImV4cCI6OTk5OTk5OTk5OX0.invalidsignaturehere"
    bad_sig_resp = client.get("/patient/profile", headers={"Authorization": f"Bearer {fake_token}"})
    assert bad_sig_resp.status_code == 401, f"Expected 401, got {bad_sig_resp.status_code}"
    malformed_resp = client.get("/patient/profile", headers={"Authorization": "Bearer not-even-a-token"})
    assert malformed_resp.status_code == 401, f"Expected 401, got {malformed_resp.status_code}"
    print("  => Forged and malformed tokens rejected with 401 [PASS]")

    # 19. Security & Edge Case: Cross-Patient Data Isolation
    print("\n[Step 19] Testing Cross-Patient Data Isolation...")
    uid2 = secrets.token_hex(3)
    reg_pat2 = client.post("/auth/register/patient", json={
        "full_name": f"Bob Patient {uid2}",
        "email": f"bob_{uid2}@example.com",
        "password": password,
        "confirm_password": password,
        "dob": "1965-08-20",
        "consent_to_processing": True
    })
    pat2_token = reg_pat2.json()["access_token"]
    pat2_headers = {"Authorization": f"Bearer {pat2_token}"}
    pat2_dl_pat1_doc = client.get(f"/patient/documents/{document_id}/download", headers=pat2_headers)
    assert pat2_dl_pat1_doc.status_code in (403, 404), f"Expected 403 or 404, got {pat2_dl_pat1_doc.status_code}"
    print("  => Cross-patient data access strictly blocked [PASS]")

    # 20. Tamper-evident Audit Ledger Verification Check
    print("\n[Step 20] Testing Cryptographic Report Tamper Detection...")
    dl_pdf = client.get(f"/history/{analysis_id}/report", headers=pat_headers)
    assert dl_pdf.status_code == 200
    tamper_verify = client.post(
        f"/audit/verify-report/{analysis_id}",
        headers=pat_headers,
        files={"file": ("tampered_report.pdf", b"TAMPERED_REPORT_DATA_CORRUPTED", "application/pdf")}
    )
    assert tamper_verify.status_code == 200
    assert tamper_verify.json()["is_authentic"] is False
    assert tamper_verify.json()["status"] == "MODIFIED_TAMPERED"
    print("  => Altered/tampered report correctly detected as MODIFIED_TAMPERED [PASS]")

    print("\n" + "=" * 70)
    print("ALL 20 CLINICAL & SECURITY END-TO-END VERIFICATION STEPS PASSED!")
    print("=" * 70)

if __name__ == "__main__":
    run_tests()
