import io
import os
import sys
import unittest
from pathlib import Path

# Add project root to path
BASE_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(BASE_DIR))

from fastapi import HTTPException, UploadFile
from backend import database
from backend.auth import (
    hash_password, verify_password, create_access_token, decode_access_token
)
from backend import api


class TestAuthAndRBAC(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        database.init_db()

    def setUp(self):
        # Generate unique usernames for test isolation
        import uuid
        self.rand_id = uuid.uuid4().hex[:8]
        self.pat_username = f"pat_{self.rand_id}"
        self.pat_email = f"pat_{self.rand_id}@test.com"
        self.pat_password = "SecurePassword123!"

        self.doc_username = f"doc_{self.rand_id}"
        self.doc_email = f"doc_{self.rand_id}@test.com"
        self.doc_password = "DoctorPassword123!"

    # 1. Test Password Hashing and Verification
    def test_01_password_hashing_and_verification(self):
        plain = "MySecretPass_2026"
        hashed = hash_password(plain)
        self.assertTrue(hashed.startswith("scrypt$"))
        self.assertTrue(verify_password(plain, hashed))
        self.assertFalse(verify_password("WrongPassword", hashed))
        self.assertFalse(verify_password("", hashed))

    # 2. Test JWT Token Creation and Decoding
    def test_02_jwt_token_lifecycle(self):
        payload = {"user_id": 999, "username": "jwt_user", "role": "patient"}
        token = create_access_token(payload)
        self.assertIsInstance(token, str)
        self.assertEqual(len(token.split(".")), 3)

        decoded = decode_access_token(token)
        self.assertEqual(decoded["user_id"], 999)
        self.assertEqual(decoded["username"], "jwt_user")
        self.assertEqual(decoded["role"], "patient")
        self.assertIn("exp", decoded)

        # Invalid token signature
        tampered_token = token[:-5] + "XXXXX"
        with self.assertRaises(HTTPException) as ctx:
            decode_access_token(tampered_token)
        self.assertEqual(ctx.exception.status_code, 401)

    # 3. Test Patient and Doctor Registration
    def test_03_registration_and_profiles(self):
        # Register Patient
        reg_pat = api.RegisterRequest(
            username=self.pat_username,
            email=self.pat_email,
            password=self.pat_password,
            role="patient",
            full_name="Alice Smith",
            dob="1955-04-12",
            gender="Female",
            contact_phone="555-0199",
            emergency_contact="Bob Smith (Son) 555-0198",
            medical_notes="Mild hypertension, regular checkups"
        )
        res_pat = api.register(reg_pat)
        self.assertIn("access_token", res_pat)
        self.assertEqual(res_pat["user"]["role"], "patient")
        pat_id = res_pat["user"]["profile"]["patient_id"]
        self.assertTrue(pat_id.startswith("PAT-"))

        # Register Doctor
        reg_doc = api.RegisterRequest(
            username=self.doc_username,
            email=self.doc_email,
            password=self.doc_password,
            role="doctor",
            full_name="Dr. Gregory House",
            license_number=f"MED-{self.rand_id}",
            specialization="Behavioral Neurology",
            hospital_clinic="University Memory Care Center"
        )
        res_doc = api.register(reg_doc)
        self.assertIn("access_token", res_doc)
        self.assertEqual(res_doc["user"]["role"], "doctor")
        doc_id = res_doc["user"]["profile"]["doctor_id"]
        self.assertTrue(doc_id.startswith("DOC-"))

    # 4. Test Login Validation
    def test_04_login_validation(self):
        # Register user first
        reg_req = api.RegisterRequest(
            username=f"login_{self.rand_id}",
            email=f"login_{self.rand_id}@test.com",
            password="CorrectPassword123",
            role="patient",
            full_name="Login Tester"
        )
        api.register(reg_req)

        # Valid login
        login_ok = api.login(api.LoginRequest(username=f"login_{self.rand_id}", password="CorrectPassword123"))
        self.assertIn("access_token", login_ok)
        self.assertEqual(login_ok["user"]["username"], f"login_{self.rand_id}")

        # Invalid password
        with self.assertRaises(HTTPException) as ctx:
            api.login(api.LoginRequest(username=f"login_{self.rand_id}", password="WrongPassword!"))
        self.assertEqual(ctx.exception.status_code, 401)

        # Nonexistent user
        with self.assertRaises(HTTPException) as ctx:
            api.login(api.LoginRequest(username="ghost_user_does_not_exist", password="any"))
        self.assertEqual(ctx.exception.status_code, 401)

    # 5. Test Patient-to-Patient Data Isolation & RBAC
    def test_05_patient_data_isolation(self):
        # Register Patient A
        res_a = api.register(api.RegisterRequest(
            username=f"pat_a_{self.rand_id}",
            email=f"pata_{self.rand_id}@test.com",
            password="Password123",
            role="patient",
            full_name="Patient A"
        ))
        pat_a_user = res_a["user"]
        pat_a_id = pat_a_user["profile"]["patient_id"]

        # Register Patient B
        res_b = api.register(api.RegisterRequest(
            username=f"pat_b_{self.rand_id}",
            email=f"patb_{self.rand_id}@test.com",
            password="Password123",
            role="patient",
            full_name="Patient B"
        ))
        pat_b_user = res_b["user"]
        pat_b_id = pat_b_user["profile"]["patient_id"]

        # Insert analysis for Patient A
        analysis_a_id = database.save_analysis(
            filename="rec_a.wav",
            duration_seconds=12.5,
            prediction="CN",
            cn_score=0.88,
            ad_score=0.12,
            quality_status="Good Quality",
            device_type="Headset Mic",
            environment="Quiet Room",
            passage_task="Cookie Theft Picture Description",
            patient_id=pat_a_id
        )

        # Insert analysis for Patient B
        analysis_b_id = database.save_analysis(
            filename="rec_b.wav",
            duration_seconds=15.0,
            prediction="AD",
            cn_score=0.35,
            ad_score=0.65,
            quality_status="Good Quality",
            device_type="Laptop Mic",
            environment="Clinical Office",
            passage_task="Grandfather Passage",
            patient_id=pat_b_id
        )

        # Patient A queries history -> should ONLY see record A
        user_a_dict = {"id": pat_a_user["id"], "username": pat_a_user["username"], "role": "patient", "patient_id": pat_a_id}
        hist_a = api.list_history(current_user=user_a_dict)
        a_ids = [item["id"] for item in hist_a["analyses"]]
        self.assertIn(analysis_a_id, a_ids)
        self.assertNotIn(analysis_b_id, a_ids)

        # Patient A attempts to view Patient B's analysis directly -> 403 Forbidden!
        with self.assertRaises(HTTPException) as ctx:
            api.get_history_detail(analysis_id=analysis_b_id, current_user=user_a_dict)
        self.assertEqual(ctx.exception.status_code, 403)

        # Patient A attempts to download Patient B's report -> 403 Forbidden!
        with self.assertRaises(HTTPException) as ctx:
            api.download_pdf_report(analysis_id=analysis_b_id, current_user=user_a_dict)
        self.assertEqual(ctx.exception.status_code, 403)

        # Patient A attempts to delete Patient B's record -> 403 Forbidden!
        with self.assertRaises(HTTPException) as ctx:
            api.delete_history_item(analysis_id=analysis_b_id, current_user=user_a_dict)
        self.assertEqual(ctx.exception.status_code, 403)

    # 6. Test Doctor Access Control: Unauthorized -> Granted -> Revoked
    def test_06_doctor_access_lifecycle(self):
        # Create Patient
        res_p = api.register(api.RegisterRequest(
            username=f"pat_c_{self.rand_id}",
            email=f"patc_{self.rand_id}@test.com",
            password="Password123",
            role="patient",
            full_name="Patient Charlie"
        ))
        pat_user = res_p["user"]
        pat_id = pat_user["profile"]["patient_id"]

        # Create Doctor
        res_d = api.register(api.RegisterRequest(
            username=f"doc_d_{self.rand_id}",
            email=f"docd_{self.rand_id}@test.com",
            password="Password123",
            role="doctor",
            full_name="Dr. Dana Scully",
            license_number=f"LIC-{self.rand_id}",
            specialization="Cognitive Assessment"
        ))
        doc_user = res_d["user"]
        doc_id = doc_user["profile"]["doctor_id"]

        # Save an analysis for Patient Charlie
        rec_id = database.save_analysis(
            filename="charlie_session.wav",
            duration_seconds=18.2,
            prediction="CN",
            cn_score=0.91,
            ad_score=0.09,
            quality_status="Good Quality",
            device_type="External USB Mic",
            environment="Quiet Room",
            passage_task="Cookie Theft Picture Description",
            patient_id=pat_id
        )

        doc_dict = {"id": doc_user["id"], "username": doc_user["username"], "role": "doctor", "doctor_id": doc_id}
        pat_dict = {"id": pat_user["id"], "username": pat_user["username"], "role": "patient", "patient_id": pat_id}

        # Step 6a: Doctor tries to access Patient Charlie's analyses WITHOUT permission -> 403 Forbidden
        with self.assertRaises(HTTPException) as ctx:
            api.get_authorized_patient_analyses(patient_id=pat_id, current_user=doc_dict)
        self.assertEqual(ctx.exception.status_code, 403)

        with self.assertRaises(HTTPException) as ctx:
            api.get_history_detail(analysis_id=rec_id, current_user=doc_dict)
        self.assertEqual(ctx.exception.status_code, 403)

        # Step 6b: Unverified doctor cannot be granted active clinical access -> 403
        with self.assertRaises(HTTPException) as ctx_unv:
            api.create_patient_access_grant(
                api.GrantAccessRequest(doctor_id=doc_id, notes="Attempt before admin verification"),
                current_user=pat_dict
            )
        self.assertEqual(ctx_unv.exception.status_code, 403)

        # Admin verifies Dr. Scully, then Patient Charlie GRANTS access
        database.verify_doctor(doc_id)
        grant_res = api.create_patient_access_grant(
            api.GrantAccessRequest(doctor_id=doc_id, notes="Authorized for 6-month cognitive monitoring"),
            current_user=pat_dict
        )
        self.assertEqual(grant_res["status"], "granted")

        # Step 6c: Doctor accesses Patient Charlie's analyses WITH permission -> 200 OK!
        doc_view = api.get_authorized_patient_analyses(patient_id=pat_id, current_user=doc_dict)
        self.assertEqual(doc_view["total"], 1)
        self.assertEqual(doc_view["analyses"][0]["id"], rec_id)

        # Doctor accesses detail
        detail_view = api.get_history_detail(analysis_id=rec_id, current_user=doc_dict)
        self.assertEqual(detail_view["id"], rec_id)

        # Doctor generates report
        rep_resp = api.download_pdf_report(analysis_id=rec_id, current_user=doc_dict)
        self.assertEqual(rep_resp.media_type, "application/pdf")
        self.assertGreater(len(rep_resp.body), 1000)

        # Step 6d: Patient Charlie REVOKES access from Dr. Scully
        rev_res = api.revoke_patient_access_grant(doctor_id=doc_id, current_user=pat_dict)
        self.assertEqual(rev_res["status"], "revoked")

        # Step 6e: Doctor attempts to access again after revocation -> 403 Forbidden!
        with self.assertRaises(HTTPException) as ctx:
            api.get_authorized_patient_analyses(patient_id=pat_id, current_user=doc_dict)
        self.assertEqual(ctx.exception.status_code, 403)

        with self.assertRaises(HTTPException) as ctx:
            api.get_history_detail(analysis_id=rec_id, current_user=doc_dict)
        self.assertEqual(ctx.exception.status_code, 403)

    # 7. Test Legacy Analyses Remain Intact and Readable
    def test_07_legacy_data_preservation(self):
        # Insert a legacy row with patient_id = NULL
        legacy_id = database.save_analysis(
            filename="legacy_sample_1990.wav",
            duration_seconds=20.0,
            prediction="AD",
            cn_score=0.40,
            ad_score=0.60,
            quality_status="Good Quality",
            patient_id=None
        )
        self.assertIsNotNone(legacy_id)

        # Unauthenticated user queries history -> gets legacy records
        pub_hist = api.list_history(current_user=None)
        pub_ids = [item["id"] for item in pub_hist["analyses"]]
        self.assertIn(legacy_id, pub_ids)

        # Detail can be retrieved
        leg_item = api.get_history_detail(analysis_id=legacy_id, current_user=None)
        self.assertEqual(leg_item["id"], legacy_id)
        self.assertIsNone(leg_item["patient_id"])

    # 8. Complete Workflow: Patient Registration -> Audio Analysis -> Saved Report -> Doctor Review
    def test_08_end_to_end_screening_workflow(self):
        # 1. Register Patient
        pat_reg = api.register(api.RegisterRequest(
            username=f"flow_pat_{self.rand_id}",
            email=f"flow_{self.rand_id}@test.com",
            password="FlowPassword123!",
            role="patient",
            full_name="Eleanor Vance"
        ))
        pat_token = pat_reg["access_token"]
        pat_user = pat_reg["user"]
        pat_id = pat_user["profile"]["patient_id"]

        # Decode token to simulate FastAPI dependency injection
        pat_auth_user = decode_access_token(pat_token)
        pat_auth_user["id"] = pat_user["id"]
        pat_auth_user["patient_id"] = pat_id

        # 2. Upload and analyze audio with Phase 1 metadata
        test_wav = BASE_DIR / "dataset" / "ADReSSo21" / "diagnosis" / "train" / "audio" / "ad" / "adrso024.wav"
        self.assertTrue(test_wav.exists(), f"Test WAV {test_wav} must exist.")

        with open(test_wav, "rb") as f:
            audio_bytes = f.read()

        upload = UploadFile(filename="eleanor_check.wav", file=io.BytesIO(audio_bytes))
        analysis_res = api.analyze_audio(
            file=upload,
            device_type="Studio Condenser Mic",
            environment="Clinic Examination Room",
            passage_task="Cookie Theft Picture Description",
            notes="Baseline annual assessment",
            patient_id=None,
            current_user=pat_auth_user
        )

        self.assertIn("analysis_id", analysis_res)
        self.assertEqual(analysis_res["patient_id"], pat_id)
        self.assertIn("recording_metadata", analysis_res)
        self.assertEqual(analysis_res["recording_metadata"]["device_type"], "Studio Condenser Mic")
        self.assertEqual(analysis_res["recording_metadata"]["environment"], "Clinic Examination Room")
        self.assertIn(analysis_res["prediction"], ["CN", "AD"])

        # 3. Verify Patient's history now contains the screening
        pat_history = api.list_history(current_user=pat_auth_user)
        self.assertEqual(pat_history["total"], 1)
        self.assertEqual(pat_history["analyses"][0]["id"], analysis_res["analysis_id"])
        self.assertEqual(pat_history["analyses"][0]["patient_id"], pat_id)

        # 4. Verify PDF report generation includes patient ID and metadata
        pdf_resp = api.download_pdf_report(analysis_id=analysis_res["analysis_id"], current_user=pat_auth_user)
        self.assertEqual(pdf_resp.media_type, "application/pdf")
        self.assertGreater(len(pdf_resp.body), 1000)

        # 5. Doctor registration & Access grant verification
        doc_reg = api.register(api.RegisterRequest(
            username=f"flow_doc_{self.rand_id}",
            email=f"doc_flow_{self.rand_id}@test.com",
            password="DocPassword123!",
            role="doctor",
            full_name="Dr. Leonard McCoy",
            license_number=f"DOC-LIC-{self.rand_id}",
            specialization="Geriatric Cognitive Medicine"
        ))
        doc_token = doc_reg["access_token"]
        doc_user = doc_reg["user"]
        doc_id = doc_user["profile"]["doctor_id"]

        doc_auth_user = decode_access_token(doc_token)
        doc_auth_user["id"] = doc_user["id"]
        doc_auth_user["doctor_id"] = doc_id

        # Doctor has NO access before grant
        with self.assertRaises(HTTPException) as ctx:
            api.get_authorized_patient_analyses(patient_id=pat_id, current_user=doc_auth_user)
        self.assertEqual(ctx.exception.status_code, 403)

        # Admin verifies doctor before patient grants access
        database.verify_doctor(doc_id)

        # Patient grants access
        grant_result = api.create_patient_access_grant(
            api.GrantAccessRequest(doctor_id=doc_id, notes="Authorized for clinical review"),
            current_user=pat_auth_user
        )
        self.assertEqual(grant_result["status"], "granted")

        # Doctor now successfully reviews patient records
        doc_view = api.get_authorized_patient_analyses(patient_id=pat_id, current_user=doc_auth_user)
        self.assertEqual(doc_view["total"], 1)
        self.assertEqual(doc_view["analyses"][0]["id"], analysis_res["analysis_id"])

        # Doctor successfully downloads patient's report
        doc_report = api.download_authorized_patient_report(
            patient_id=pat_id,
            analysis_id=analysis_res["analysis_id"],
            current_user=doc_auth_user
        )
        self.assertEqual(doc_report.media_type, "application/pdf")
        self.assertGreater(len(doc_report.body), 1000)


if __name__ == "__main__":
    unittest.main(verbosity=2)
