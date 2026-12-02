# VoiceCheck – AI-Based Cognitive Impairment Screening Using Voice Analysis

VoiceCheck is an AI-powered web application designed to support the early screening of cognitive impairment through speech analysis. It analyzes voice recordings, extracts acoustic and linguistic features, and generates preliminary screening results.

The platform also provides secure medical record management, allowing patients to manage their screening history and share records with doctors through permission-based access.

## 🌐 Live Website

**[Visit VoiceCheck](https://ai-cognitive-speech-screening.onrender.com)**

## ✨ Key Features

- **AI Voice Analysis:** Analyze uploaded or recorded voice samples.
- **Audio Quality Check:** Evaluate recording quality before analysis.
- **Screening Reports:** Generate and download PDF reports.
- **Patient Dashboard:** Manage profiles, reports and screening history.
- **Doctor Dashboard:** Review authorized patient records.
- **Patient-Doctor Access:** Patients can approve or reject doctor access requests.
- **Longitudinal Analysis:** Compare previous screening results and observe trends.
- **Secure Medical Records:** Encrypted storage and protected access.
- **Audit Trail:** SHA-256 hash-linked records for tracking important system activities.

## 👨‍⚕️ How to Use

### Patient Workflow
1. Open the live website.
2. Register as a Patient and log in.
3. Upload a voice recording or record audio directly.
4. Complete the audio quality check.
5. Start AI voice analysis.
6. View screening results and download the PDF report.
7. Access previous screening history.
8. Approve or reject doctor access requests.

### Doctor Workflow
1. Register as a Doctor and log in.
2. Complete the required verification process.
3. Open the Doctor Dashboard.
4. Send an access request to a patient.
5. Wait for patient approval.
6. Review authorized patient records and screening reports.
7. Compare screening history and provide clinical feedback where available.

## 🛠️ Technologies Used

| Category | Technologies |
|---|---|
| Backend | Python, FastAPI |
| Frontend | HTML, CSS, JavaScript |
| Machine Learning | Scikit-learn, Logistic Regression |
| Audio Processing | Librosa, Praat-Parselmouth, NumPy, SciPy |
| Data Processing | Pandas |
| Database | SQLite |
| Authentication | JWT, Scrypt |
| Encryption | AES-256-GCM |
| Audit Integrity | SHA-256 Hashing |
| PDF Reports | ReportLab |
| Deployment | Render |

## 🧠 Machine Learning

The project uses a Logistic Regression classification model trained using speech-related features.

The feature extraction process includes:
- Pitch and frequency characteristics
- Jitter and shimmer
- Harmonic-to-noise ratio
- Speech pauses and silence
- Word count and speech rate
- Linguistic features

The model analyzes these features to generate preliminary screening predictions.

## 🔐 Security Features

- Password hashing using Scrypt.
- JWT-based authentication.
- Role-based access control.
- AES-256-GCM encrypted record storage.
- Patient-controlled doctor permissions.
- Protected PDF downloads.
- SHA-256 hash-linked audit records.

## 📊 Project Objective

The main objective is to develop an accessible AI-based screening platform that uses voice analysis to support early identification of possible cognitive impairment and enables secure collaboration between patients and healthcare professionals.

## ⚠️ Disclaimer

VoiceCheck is an academic and research prototype intended for preliminary screening purposes only. It is not a medical diagnostic tool and must not replace professional medical evaluation or clinical diagnosis.

## 👨‍💻 Developer

**Imran**

B.Tech – Computer Science Engineering  
Specialization: Data Science

Khushi Kumari
Md Imran Ansari
Harshvardhan Sikroriya
Rohit Singh



---

⭐ If you find this project interesting, consider giving the repository a star!
