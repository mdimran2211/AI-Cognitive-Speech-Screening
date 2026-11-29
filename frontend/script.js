// Dynamic API URL resolution (adapts to current port or URL params)
function getApiBase() {
    const params = new URLSearchParams(window.location.search);
    if (params.get("api")) return params.get("api").replace(/\/$/, "");
    if (params.get("port")) return `http://127.0.0.1:${params.get("port")}`;
    if (window.location.protocol.startsWith("http")) {
        if (window.location.port === "8000" || window.location.port === "8080" || !window.location.port) {
            return window.location.origin;
        }
    }
    return "http://127.0.0.1:8000";
}
const API_BASE = getApiBase();

// State
let currentFile = null;
let currentAnalysisData = null;
let isAnalyzing = false;
let mediaRecorder = null;
let recordedChunks = [];
let recordedBlob = null;
let recordInterval = null;
let recordSeconds = 0;
let audioContext = null;
let analyserNode = null;
let micStream = null;
let speechRecognizer = null;
let batchFilesList = [];
let historyCache = [];

// Phase 2: User Authentication & Role State
let authToken = localStorage.getItem("voicecheck_token") || null;
let authUser = JSON.parse(localStorage.getItem("voicecheck_user") || "null");

function getAuthHeaders() {
    const headers = {};
    if (authToken) {
        headers["Authorization"] = `Bearer ${authToken}`;
    }
    return headers;
}

// DOM Elements
const audioFile = document.getElementById("audioFile");
const dropZone = document.getElementById("dropZone");
const selectedFile = document.getElementById("selectedFile");
const fileName = document.getElementById("fileName");
const fileMeta = document.getElementById("fileMeta");
const removeFile = document.getElementById("removeFile");
const qualityBadge = document.getElementById("qualityBadge");
const badgeTag = document.getElementById("badgeTag");
const badgeSnr = document.getElementById("badgeSnr");
const qualityMessage = document.getElementById("qualityMessage");
const qualitySuggestions = document.getElementById("qualitySuggestions");
const audioPlaybackPreview = document.getElementById("audioPlaybackPreview");
const mainAudioPlayer = document.getElementById("mainAudioPlayer");
const prepInfoText = document.getElementById("prepInfoText");
const analyzeButton = document.getElementById("analyzeButton");
const buttonText = document.getElementById("buttonText");
const buttonArrow = document.getElementById("buttonArrow");
const buttonIcon = document.getElementById("buttonIcon");
const formError = document.getElementById("formError");

// Results Elements
const emptyResults = document.getElementById("emptyResults");
const resultContent = document.getElementById("resultContent");
const predictionLabel = document.getElementById("predictionLabel");
const predictionDescription = document.getElementById("predictionDescription");
const resultMark = document.getElementById("resultMark");
const cnValue = document.getElementById("cnValue");
const adValue = document.getElementById("adValue");
const cnBar = document.getElementById("cnBar");
const adBar = document.getElementById("adBar");
const audioDuration = document.getElementById("audioDuration");
const speakingRatioText = document.getElementById("speakingRatioText");
const pitchVariationText = document.getElementById("pitchVariationText");
const pauseCountText = document.getElementById("pauseCountText");
const resultExplanation = document.getElementById("resultExplanation");
const rawPrediction = document.getElementById("rawPrediction");
const rawScores = document.getElementById("rawScores");
const recordIdText = document.getElementById("recordIdText");
const analyzeAnother = document.getElementById("analyzeAnother");
const downloadPdfBtn = document.getElementById("downloadPdfBtn");

// Notes & STT
const analysisNotesInput = document.getElementById("analysisNotesInput");
const saveNotesBtn = document.getElementById("saveNotesBtn");
const notesStatusText = document.getElementById("notesStatusText");
const triggerTranscribeBtn = document.getElementById("triggerTranscribeBtn");
const sttTranscriptText = document.getElementById("sttTranscriptText");
const sttConfidenceText = document.getElementById("sttConfidenceText");

// Canvases
const waveformCanvas = document.getElementById("waveformCanvas");
const pitchCanvas = document.getElementById("pitchCanvas");
const spectrogramCanvas = document.getElementById("spectrogramCanvas");
const timelineBar = document.getElementById("timelineBar");

// Topbar & Navigation
const systemStatusText = document.getElementById("systemStatusText");
const sidebarStatusDot = document.getElementById("sidebarStatusDot");
const breadcrumbPage = document.getElementById("breadcrumbPage");

// Mic Elements
const micVisualizerCanvas = document.getElementById("micVisualizerCanvas");
const recordTimer = document.getElementById("recordTimer");
const micStatusMsg = document.getElementById("micStatusMsg");
const startRecordBtn = document.getElementById("startRecordBtn");
const stopRecordBtn = document.getElementById("stopRecordBtn");
const reRecordBtn = document.getElementById("reRecordBtn");
const recordedPreview = document.getElementById("recordedPreview");
const recordedAudioPlayer = document.getElementById("recordedAudioPlayer");
const submitRecordingBtn = document.getElementById("submitRecordingBtn");
const liveSttContent = document.getElementById("liveSttContent");

// Batch Elements
const batchAudioFiles = document.getElementById("batchAudioFiles");
const selectedBatchList = document.getElementById("selectedBatchList");
const batchFilesUl = document.getElementById("batchFilesUl");
const runBatchBtn = document.getElementById("runBatchBtn");
const batchResultsPanel = document.getElementById("batchResultsPanel");
const batchTotalCount = document.getElementById("batchTotalCount");
const batchTypicalCount = document.getElementById("batchTypicalCount");
const batchChangeCount = document.getElementById("batchChangeCount");
const batchTableBody = document.getElementById("batchTableBody");
const exportBatchCsvBtn = document.getElementById("exportBatchCsvBtn");
let lastBatchData = null;

// History Elements
const historySearchInput = document.getElementById("historySearchInput");
const historySortSelect = document.getElementById("historySortSelect");
const refreshHistoryBtn = document.getElementById("refreshHistoryBtn");
const clearAllHistoryBtn = document.getElementById("clearAllHistoryBtn");
const historyTableBody = document.getElementById("historyTableBody");

// Compare Elements
const compareSelectA = document.getElementById("compareSelectA");
const compareSelectB = document.getElementById("compareSelectB");
const runCompareBtn = document.getElementById("runCompareBtn");
const compareResultsGrid = document.getElementById("compareResultsGrid");
const compareBodyA = document.getElementById("compareBodyA");
const compareBodyB = document.getElementById("compareBodyB");

// Settings Elements
const settingRetentionDays = document.getElementById("settingRetentionDays");
const settingSaveAudio = document.getElementById("settingSaveAudio");
const settingFontSize = document.getElementById("settingFontSize");
const saveSettingsBtn = document.getElementById("saveSettingsBtn");
const settingsStatusText = document.getElementById("settingsStatusText");
const settingsClearDataBtn = document.getElementById("settingsClearDataBtn");

// -------------------------------------------------------------
// 1. TAB NAVIGATION
// -------------------------------------------------------------
const navItems = document.querySelectorAll(".nav-item");
const tabPanes = document.querySelectorAll(".tab-pane");

const TAB_ALIASES = {
    "dashboard": "home",
    "analysis": "home",
    "check": "home",
    "overview": "home",
    "reports": "history",
    "report": "history",
    "batch-analysis": "batch",
    "evaluation": "model-eval",
    "eval": "model-eval",
    "metrics": "model-eval",
    "model": "model-eval",
    "datasets": "dataset",
    "status": "system",
    "diagnostics": "system",
    "faq": "help",
    "faqs": "help",
    "patient": "patient",
    "patient-portal": "patient",
    "profile": "patient",
    "doctor": "doctor",
    "doctor-dashboard": "doctor",
    "clinic": "doctor"
};

function resolveTab(rawTab) {
    if (!rawTab) return "home";
    const cleaned = String(rawTab).replace(/^#\/?/, "").trim().toLowerCase();
    const mapped = TAB_ALIASES[cleaned] || cleaned;
    if (document.getElementById(`pane-${mapped}`)) {
        return mapped;
    }
    return "home";
}

function switchTab(rawTabId, updateHash = true) {
    const tabId = resolveTab(rawTabId);

    tabPanes.forEach(pane => {
        const isMatch = pane.id === `pane-${tabId}`;
        pane.classList.toggle("hidden", !isMatch);
        pane.classList.toggle("active", isMatch);
    });

    navItems.forEach(item => {
        const itemTab = item.getAttribute("data-tab");
        item.classList.toggle("active", itemTab === tabId);
    });

    // Update breadcrumb
    const pageNames = {
        "home": "Check a Voice Recording",
        "record": "Microphone Check",
        "batch": "Check Multiple Files",
        "history": "Past Results",
        "compare": "Compare Results",
        "model-eval": "How Well AI Works",
        "dataset": "Explore Dataset",
        "settings": "Settings & Privacy",
        "system": "App Status",
        "help": "Help & FAQs",
        "patient": "Patient Clinical Portal",
        "doctor": "Doctor Clinical Workspace"
    };
    const sectionNames = {
        "home": "Home",
        "record": "Screening",
        "batch": "Screening",
        "history": "Screening",
        "compare": "Screening",
        "model-eval": "Research & Tools",
        "dataset": "Research & Tools",
        "settings": "Preferences",
        "system": "Diagnostics",
        "help": "Support",
        "patient": "Clinical Portal",
        "doctor": "Clinical Portal"
    };

    if (breadcrumbPage) breadcrumbPage.textContent = pageNames[tabId] || "Voice Screening";
    if (breadcrumbSection) breadcrumbSection.textContent = sectionNames[tabId] || "VoiceCheck";

    // Update URL hash without breaking history
    if (updateHash && window.location.hash !== `#${tabId}`) {
        if (window.history && window.history.pushState) {
            window.history.pushState(null, "", `#${tabId}`);
        } else {
            window.location.hash = `#${tabId}`;
        }
    }

    // Trigger tab-specific data loads
    if (tabId === "history") loadHistory();
    if (tabId === "compare") {
        populateCompareSelectors();
        if (typeof initLongitudinalCompare === "function") initLongitudinalCompare();
    }
    if (tabId === "model-eval") loadModelEval();
    if (tabId === "dataset") loadDatasetInfo();
    if (tabId === "settings") loadSettings();
    if (tabId === "system") checkSystemHealth();
    if (tabId === "patient") loadPatientPortal();
    if (tabId === "doctor") loadDoctorDashboard();

    window.scrollTo({ top: 0, behavior: "smooth" });
}

navItems.forEach(item => {
    item.addEventListener("click", (e) => {
        e.preventDefault();
        const tabId = item.getAttribute("data-tab");
        switchTab(tabId);
    });
});

document.getElementById("brandLink")?.addEventListener("click", (e) => {
    e.preventDefault();
    switchTab("home");
});

window.addEventListener("hashchange", () => {
    const hash = window.location.hash.replace(/^#\/?/, "");
    if (hash) {
        switchTab(hash, false);
    }
});

// Run initial tab activation based on URL hash if present
const initialTabHash = window.location.hash ? window.location.hash.replace(/^#\/?/, "") : "";
if (initialTabHash) {
    switchTab(initialTabHash, false);
}

document.getElementById("chooseRecordingTopBtn")?.addEventListener("click", () => {
    switchTab("home");
    audioFile.click();
});
document.getElementById("recordMicTopBtn")?.addEventListener("click", () => switchTab("record"));
document.getElementById("getHelpTopBtn")?.addEventListener("click", () => {
    document.getElementById("how-it-works")?.scrollIntoView({ behavior: "smooth" });
});

// -------------------------------------------------------------
// 2. FILE HELPERS & QUALITY CHECK
// -------------------------------------------------------------
function showError(msg) {
    if (formError) {
        formError.textContent = msg;
        formError.classList.remove("hidden");
    }
}

function clearError() {
    if (formError) {
        formError.textContent = "";
        formError.classList.add("hidden");
    }
}

function formatFileSize(bytes) {
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}


// Reset results view so previous or stale results never linger
function resetResultsView() {
    currentAnalysisData = null;
    if (resultContent) resultContent.classList.add("hidden");
    if (emptyResults) emptyResults.classList.remove("hidden");
    const bio = document.getElementById("acousticBiomarkerCards");
    if (bio) {
        bio.classList.add("hidden");
        bio.innerHTML = "";
    }
    const ling = document.getElementById("linguisticFeaturesPanel");
    if (ling) ling.classList.add("hidden");

    if (waveformCanvas) {
        const ctx = waveformCanvas.getContext("2d");
        ctx.clearRect(0, 0, waveformCanvas.width, waveformCanvas.height);
    }
    if (pitchCanvas) {
        const ctx = pitchCanvas.getContext("2d");
        ctx.clearRect(0, 0, pitchCanvas.width, pitchCanvas.height);
    }
    if (spectrogramCanvas) {
        const ctx = spectrogramCanvas.getContext("2d");
        ctx.clearRect(0, 0, spectrogramCanvas.width, spectrogramCanvas.height);
    }
    if (timelineBar) timelineBar.innerHTML = "";
    if (sttTranscriptText) sttTranscriptText.textContent = "Click 'Transcribe Audio' to recognize words from this recording.";
    if (sttConfidenceText) sttConfidenceText.textContent = "";
    if (prepInfoText) prepInfoText.textContent = "";
    if (notesStatusText) notesStatusText.textContent = "";
    if (analysisNotesInput) analysisNotesInput.value = "";
}

async function handleFileSelect(file) {
    if (isAnalyzing || !file) return;
    clearError();
    resetResultsView();

    const allowed = [".wav", ".mp3", ".m4a", ".aac", ".ogg", ".flac", ".opus", ".webm", ".mp4", ".3gp"];
    const ext = "." + file.name.split(".").pop().toLowerCase();
    if (!allowed.includes(ext)) {
        showError("We could not open this file type. Please upload a WAV, MP3, M4A, AAC, OGG, FLAC, or WebM recording.");
        return;
    }

    if (file.size === 0) {
        showError("This file is empty. Please choose another voice recording.");
        return;
    }

    if (file.size > 25 * 1024 * 1024) {
        showError("This file is larger than 25 MB. Please choose a smaller recording.");
        return;
    }

    currentFile = file;
    fileName.textContent = file.name;
    fileMeta.textContent = `${formatFileSize(file.size)} · Getting recording ready...`;

    selectedFile.classList.remove("hidden");
    dropZone.classList.add("hidden");
    analyzeButton.disabled = false;
    buttonText.textContent = "Start Check";

    // Setup local audio preview
    const audioUrl = URL.createObjectURL(file);
    mainAudioPlayer.src = audioUrl;
    audioPlaybackPreview.classList.remove("hidden");

    // Fast Quality Check
    runFastQualityCheck(file);
}

async function runFastQualityCheck(file) {
    qualityBadge.classList.remove("hidden");
    badgeTag.textContent = "Checking quality...";
    badgeTag.className = "badge-tag checking";
    qualityMessage.textContent = "Evaluating clarity, background noise, and sound levels...";
    qualitySuggestions.innerHTML = "";

    const formData = new FormData();
    formData.append("file", file);

    try {
        const resp = await fetch(`${API_BASE}/quality-check`, { method: "POST", body: formData });
        if (resp.ok) {
            const q = await resp.json();
            badgeTag.textContent = q.status;
            badgeTag.className = `badge-tag ${q.status.toLowerCase().replace(/[^a-z]/g, "")}`;
            badgeSnr.textContent = `SNR: ${q.snr_db} dB`;
            qualityMessage.textContent = q.message;
            qualitySuggestions.innerHTML = q.suggestions.map(s => `<span>&bull; ${s}</span>`).join(" ");
            fileMeta.textContent = `${formatFileSize(file.size)} · Ready to check (${q.duration_seconds}s)`;
        } else {
            qualityBadge.classList.add("hidden");
            fileMeta.textContent = `${formatFileSize(file.size)} · Ready to check`;
        }
    } catch {
        qualityBadge.classList.add("hidden");
        fileMeta.textContent = `${formatFileSize(file.size)} · Ready to check`;
    }
}

function clearCurrentFile() {
    currentFile = null;
    audioFile.value = "";
    selectedFile.classList.add("hidden");
    dropZone.classList.remove("hidden");
    qualityBadge.classList.add("hidden");
    audioPlaybackPreview.classList.add("hidden");
    mainAudioPlayer.src = "";
    analyzeButton.disabled = true;
    clearError();
    resetResultsView();
}

audioFile.addEventListener("click", () => {
    audioFile.value = "";
});
audioFile.addEventListener("change", () => {
    if (audioFile.files && audioFile.files[0]) handleFileSelect(audioFile.files[0]);
});

removeFile.addEventListener("click", clearCurrentFile);
analyzeAnother.addEventListener("click", () => {
    clearCurrentFile();
    document.getElementById("check-recording")?.scrollIntoView({ behavior: "smooth" });
});

// Drag & drop
dropZone.addEventListener("dragover", e => { e.preventDefault(); dropZone.classList.add("drag-over"); });
dropZone.addEventListener("dragleave", e => { if (!dropZone.contains(e.relatedTarget)) dropZone.classList.remove("drag-over"); });
dropZone.addEventListener("drop", e => {
    e.preventDefault();
    dropZone.classList.remove("drag-over");
    if (e.dataTransfer.files && e.dataTransfer.files[0]) handleFileSelect(e.dataTransfer.files[0]);
});

// -------------------------------------------------------------
// 3. RUN FULL ANALYSIS
// -------------------------------------------------------------
async function runAnalysis() {
    if (!currentFile || isAnalyzing) return;
    clearError();
    resetResultsView();
    isAnalyzing = true;

    analyzeButton.classList.add("is-loading");
    analyzeButton.disabled = true;
    buttonText.textContent = "Checking your recording…";
    buttonArrow.textContent = "↻";
    buttonIcon.textContent = "⏳";

    const formData = new FormData();
    formData.append("file", currentFile);

    // Phase 1: Recording metadata parameters
    const devType = document.getElementById("metaDeviceType")?.value || "Unspecified";
    const envVal = document.getElementById("metaEnvironment")?.value || "Unspecified";
    const taskVal = document.getElementById("metaPassageTask")?.value || "Unspecified";
    const notesVal = document.getElementById("metaNotes")?.value || "";

    formData.append("device_type", devType);
    formData.append("environment", envVal);
    formData.append("passage_task", taskVal);
    formData.append("notes", notesVal);

    try {
        const resp = await fetch(`${API_BASE}/analyze-audio`, {
            method: "POST",
            headers: getAuthHeaders(),
            body: formData
        });

        const data = await resp.json();
        if (!resp.ok) {
            throw new Error(data.detail || "Audio analysis failed.");
        }

        renderResults(data);
    } catch (err) {
        resetResultsView();
        if (err instanceof TypeError) {
            showError(`Could not connect to the analysis server (${API_BASE}). Please ensure FastAPI is running on port 8000.`);
        } else {
            showError(err.message || "An error occurred while checking the recording.");
        }
    } finally {
        isAnalyzing = false;
        analyzeButton.classList.remove("is-loading");
        analyzeButton.disabled = false;
        buttonText.textContent = "Start Check";
        buttonArrow.textContent = "→";
        buttonIcon.textContent = "▶";
    }
}

analyzeButton.addEventListener("click", runAnalysis);

// -------------------------------------------------------------
// 4. RENDER SCREENING RESULTS & SPEECH VISUALS
// -------------------------------------------------------------
function renderResults(data) {
    currentAnalysisData = data;
    const isTypical = (String(data.prediction || "").toUpperCase() === "CN");
    const probs = data.class_probabilities || { CN: 0.5, AD: 0.5 };
    const cn = Number(probs.CN || 0);
    const ad = Number(probs.AD || 0);

    predictionLabel.textContent = isTypical
        ? "Patterns Similar to Typical Voice Samples"
        : "Patterns Similar to Voice Samples with Cognitive Changes";

    predictionDescription.textContent = isTypical
        ? "The AI noticed acoustic features that align closely with speech patterns seen in our control study recordings."
        : "The AI noticed acoustic features that align closely with speech patterns seen in recordings from individuals with memory or thinking changes.";

    resultMark.textContent = isTypical ? "✓" : "!";
    resultMark.style.color = isTypical ? "var(--green)" : "var(--amber)";
    resultMark.style.background = isTypical ? "#1c3d31" : "#3d2f1c";
    resultMark.style.borderColor = isTypical ? "#2d5a47" : "#6b4d24";

    cnValue.textContent = `${(cn * 100).toFixed(1)}%`;
    adValue.textContent = `${(ad * 100).toFixed(1)}%`;
    cnBar.style.width = `${Math.max(0, Math.min(100, cn * 100))}%`;
    adBar.style.width = `${Math.max(0, Math.min(100, ad * 100))}%`;

    const dur = Number(data.duration_seconds || 0);
    audioDuration.textContent = `${dur.toFixed(1)} seconds`;

    const v = data.voice_details || {};
    speakingRatioText.textContent = `${Math.round((v.speaking_ratio || 0.8) * 100)}% of recording`;
    pitchVariationText.textContent = `${v.pitch_std_hz || 0} Hz std dev`;
    pauseCountText.textContent = `${v.pause_count || 0} pauses (${v.total_pause_seconds || 0}s)`;

    // Populate extended acoustic biomarker cards
    renderAcousticBiomarkers(v);

    // Phase 1: Populate Recording Context & Metadata Card
    const metaCard = document.getElementById("metadataDisplayCard");
    const rm = data.recording_metadata || {};
    if (metaCard) {
        metaCard.classList.remove("hidden");
        const dispDev = document.getElementById("metaDispDevice");
        if (dispDev) dispDev.textContent = rm.device_type || "Unspecified";
        const dispEnv = document.getElementById("metaDispEnv");
        if (dispEnv) dispEnv.textContent = rm.environment || "Unspecified";
        const dispTask = document.getElementById("metaDispTask");
        if (dispTask) dispTask.textContent = rm.passage_task || "Unspecified";
        const dispSnr = document.getElementById("metaDispSnr");
        if (dispSnr) {
            dispSnr.textContent = (rm.snr_db !== undefined && rm.snr_db !== null)
                ? `${Number(rm.snr_db).toFixed(1)} dB (Measured)`
                : "Not measured";
        }
        const notesBox = document.getElementById("metaNotesDisplay");
        const dispNotes = document.getElementById("metaDispNotes");
        if (notesBox && dispNotes) {
            if (rm.notes && rm.notes.trim()) {
                notesBox.classList.remove("hidden");
                dispNotes.textContent = rm.notes;
            } else {
                notesBox.classList.add("hidden");
            }
        }
    }

    // Populate linguistic features if transcription succeeded
    const ling = data.linguistic_features || null;
    const transcript = data.transcription || null;
    renderLinguisticSection(ling, transcript);

    if (rawPrediction) rawPrediction.textContent = data.prediction === "CN" ? "CN (Control / Typical Comparison)" : "AD (Cognitive Changes Study Group)";
    if (rawScores) rawScores.textContent = `Typical (CN): ${(cn * 100).toFixed(2)}% | Cognitive Changes (AD): ${(ad * 100).toFixed(2)}%`;
    if (recordIdText) recordIdText.textContent = `#${data.analysis_id || "-"}`;

    if (prepInfoText && data.preprocessing) {
        prepInfoText.textContent = `Preprocessed: 16 kHz Mono | Peak: ${data.preprocessing.normalized_peak} | ${data.preprocessing.filter}`;
    }

    // Update speech transcription panel directly from analysis output
    if (transcript && transcript.transcript && transcript.status === "ok") {
        sttTranscriptText.textContent = transcript.transcript;
        const conf = Math.round((transcript.confidence_score || 0) * 100);
        sttConfidenceText.textContent = `Confidence: ${conf}% (${transcript.engine || "STT"}) • ${transcript.notes || "Speech processed"}`;
    } else if (transcript && transcript.status === "unavailable") {
        sttTranscriptText.textContent = "[Speech recognition unavailable offline]";
        sttConfidenceText.textContent = transcript.notes || "Offline notice: Speech transcription requires local model or internet connectivity.";
    } else if (transcript && transcript.status === "unclear") {
        sttTranscriptText.textContent = "[Speech was too quiet, unclear, or absent]";
        sttConfidenceText.textContent = transcript.notes || "";
    } else {
        sttTranscriptText.textContent = "Click 'Transcribe Audio' to recognize words from this recording.";
        sttConfidenceText.textContent = "";
    }

    // Reset notes input
    analysisNotesInput.value = "";
    notesStatusText.textContent = "";

    // Draw speech visuals
    drawWaveform(data.speech_visuals?.waveform || []);
    drawPitchContour(data.speech_visuals?.pitch_contour || []);
    drawSpectrogram(data.speech_visuals?.spectrogram || []);
    drawPauseTimeline(data.speech_visuals?.pauses || [], dur);

    emptyResults.classList.add("hidden");
    resultContent.classList.remove("hidden");
    document.getElementById("results")?.scrollIntoView({ behavior: "smooth" });
}

// Visuals Draw Functions
function drawWaveform(points) {
    if (!waveformCanvas || !points.length) return;
    const ctx = waveformCanvas.getContext("2d");
    const w = waveformCanvas.width;
    const h = waveformCanvas.height;
    ctx.clearRect(0, 0, w, h);

    ctx.fillStyle = "#142030";
    ctx.fillRect(0, 0, w, h);

    const step = w / points.length;
    ctx.fillStyle = "#6397db";
    ctx.beginPath();
    points.forEach((val, i) => {
        const barH = val * (h - 10);
        const y = (h - barH) / 2;
        ctx.fillRect(i * step, y, Math.max(1, step - 1), barH);
    });
}

function drawPitchContour(points) {
    if (!pitchCanvas || !points.length) return;
    const ctx = pitchCanvas.getContext("2d");
    const w = pitchCanvas.width;
    const h = pitchCanvas.height;
    ctx.clearRect(0, 0, w, h);

    ctx.fillStyle = "#142030";
    ctx.fillRect(0, 0, w, h);

    ctx.strokeStyle = "#40546c";
    ctx.lineWidth = 0.5;
    ctx.beginPath();
    ctx.moveTo(0, h / 2); ctx.lineTo(w, h / 2);
    ctx.stroke();

    ctx.strokeStyle = "#4ade80";
    ctx.lineWidth = 2;
    ctx.beginPath();

    const minPitch = 60;
    const maxPitch = 350;
    let started = false;

    points.forEach((p, idx) => {
        const x = (idx / points.length) * w;
        if (p > minPitch) {
            const normP = Math.max(0, Math.min(1, (p - minPitch) / (maxPitch - minPitch)));
            const y = h - (normP * (h - 20) + 10);
            if (!started) { ctx.moveTo(x, y); started = true; }
            else ctx.lineTo(x, y);
        } else {
            started = false;
        }
    });
    ctx.stroke();
}

function drawSpectrogram(matrix) {
    if (!spectrogramCanvas || !matrix.length) return;
    const ctx = spectrogramCanvas.getContext("2d");
    const w = spectrogramCanvas.width;
    const h = spectrogramCanvas.height;
    ctx.clearRect(0, 0, w, h);

    const rows = matrix.length;
    const cols = matrix[0].length;
    const cellW = w / cols;
    const cellH = h / rows;

    for (let r = 0; r < rows; r++) {
        for (let c = 0; c < cols; c++) {
            const intensity = matrix[rows - 1 - r][c]; // invert frequency axis
            const hue = 220 - (intensity * 180); // blue to amber
            const light = 15 + (intensity * 50);
            ctx.fillStyle = `hsl(${hue}, 85%, ${light}%)`;
            ctx.fillRect(c * cellW, r * cellH, cellW + 1, cellH + 1);
        }
    }
}

function drawPauseTimeline(pauses, totalDur) {
    if (!timelineBar || totalDur <= 0) return;
    timelineBar.innerHTML = "";

    // Speech background
    timelineBar.style.backgroundColor = "#2f69b3";

    pauses.forEach(p => {
        const leftPct = (p.start / totalDur) * 100;
        const widthPct = (p.duration / totalDur) * 100;
        const pauseSpan = document.createElement("span");
        pauseSpan.className = "timeline-pause-segment";
        pauseSpan.style.left = `${leftPct}%`;
        pauseSpan.style.width = `${Math.max(1.5, widthPct)}%`;
        pauseSpan.title = `Pause: ${p.duration}s at ${p.start}s`;
        timelineBar.appendChild(pauseSpan);
    });
}

// -------------------------------------------------------------
// 4b. ACOUSTIC BIOMARKERS & LINGUISTIC FEATURE CARDS
// -------------------------------------------------------------
function fmt(val, decimals) {
    if (val === undefined || val === null || val === "" || isNaN(Number(val))) return "—";
    return Number(val).toFixed(decimals);
}

function renderAcousticBiomarkers(v) {
    const container = document.getElementById("acousticBiomarkerCards");
    if (!container) return;

    const f0min = fmt(v.f0_min_hz, 0);
    const f0max = fmt(v.f0_max_hz, 0);
    const jitter = v.jitter_local !== undefined ? (Number(v.jitter_local) === 0 ? "<0.01%" : fmt(v.jitter_local * 100, 2) + "%") : "—";
    const shimmer = v.shimmer_local !== undefined ? fmt(v.shimmer_local * 100, 2) + "%" : "—";
    const hnr = v.hnr_mean_db !== undefined ? fmt(v.hnr_mean_db, 1) + " dB" : "—";
    const pauseMean = v.pause_duration_mean !== undefined ? fmt(v.pause_duration_mean, 2) + "s" : "—";
    const pauseRatio = v.pause_ratio !== undefined ? fmt(v.pause_ratio * 100, 1) + "%" : "—";

    container.innerHTML = `
        <div class="detail-card bio-card">
            <span class="detail-label" title="Lowest pitch frequency in the recording">Pitch Low (F0 Min)</span>
            <strong>${f0min === "—" ? f0min : f0min + " Hz"}</strong>
        </div>
        <div class="detail-card bio-card">
            <span class="detail-label" title="Highest pitch frequency in the recording">Pitch High (F0 Max)</span>
            <strong>${f0max === "—" ? f0max : f0max + " Hz"}</strong>
        </div>
        <div class="detail-card bio-card">
            <span class="detail-label" title="Jitter: small cycle-to-cycle pitch wobble. Low is normal.">Voice Steadiness (Jitter)</span>
            <strong>${jitter}</strong>
        </div>
        <div class="detail-card bio-card">
            <span class="detail-label" title="Shimmer: small cycle-to-cycle loudness wobble. Low is normal.">Loudness Steadiness (Shimmer)</span>
            <strong>${shimmer}</strong>
        </div>
        <div class="detail-card bio-card">
            <span class="detail-label" title="Harmonics-to-Noise Ratio: how clear vs. breathy the voice is. Higher is clearer.">Voice Clarity (HNR)</span>
            <strong>${hnr}</strong>
        </div>
        <div class="detail-card bio-card">
            <span class="detail-label" title="Average length of each pause in the recording">Average Pause Length</span>
            <strong>${pauseMean}</strong>
        </div>
        <div class="detail-card bio-card">
            <span class="detail-label" title="What fraction of recording time is pauses">Pause Time (% of Total)</span>
            <strong>${pauseRatio}</strong>
        </div>
    `;
    container.classList.remove("hidden");
}

function renderLinguisticSection(ling, transcript) {
    const panel = document.getElementById("linguisticFeaturesPanel");
    if (!panel) return;
    if (!ling || !transcript || transcript.status !== "ok") {
        panel.classList.add("hidden");
        return;
    }
    const words = ling.total_words !== undefined ? ling.total_words : "—";
    const ttr = ling.type_token_ratio !== undefined ? fmt(ling.type_token_ratio, 3) : "—";
    const fillers = ling.filler_ratio !== undefined ? fmt(ling.filler_ratio * 100, 1) + "%" : "—";
    const wpm = ling.speaking_rate_wpm !== undefined ? fmt(ling.speaking_rate_wpm, 0) + " words/min" : "—";

    document.getElementById("lingWordCount").textContent = words;
    document.getElementById("lingTTR").textContent = ttr;
    document.getElementById("lingFillers").textContent = fillers;
    document.getElementById("lingWPM").textContent = wpm;
    panel.classList.remove("hidden");
}

// -------------------------------------------------------------
// 5. SPEECH-TO-TEXT / TRANSCRIBE
// -------------------------------------------------------------
triggerTranscribeBtn?.addEventListener("click", async () => {
    if (!currentFile) return;
    sttTranscriptText.textContent = "Transcribing words spoken in recording...";
    sttConfidenceText.textContent = "";
    triggerTranscribeBtn.disabled = true;

    const fd = new FormData();
    fd.append("file", currentFile);

    try {
        const resp = await fetch(`${API_BASE}/transcribe`, { method: "POST", body: fd });
        const data = await resp.json();
        if (data.transcript) {
            sttTranscriptText.textContent = data.transcript;
            const conf = Math.round((data.confidence_score || 0) * 100);
            sttConfidenceText.textContent = `Confidence: ${conf}% (${data.engine || "STT"}) • ${data.notes || "Speech processed"}`;
        } else {
            sttTranscriptText.textContent = "[No words recognized in this audio]";
            sttConfidenceText.textContent = data.notes || "";
        }
    } catch (e) {
        sttTranscriptText.textContent = "[Speech recognition unavailable offline]";
        sttConfidenceText.textContent = "Offline notice: Speech transcription requires local Vosk/Whisper model or internet connectivity.";
    } finally {
        triggerTranscribeBtn.disabled = false;
    }
});

// -------------------------------------------------------------
// 6. RESEARCH NOTES & PDF DOWNLOAD
// -------------------------------------------------------------
saveNotesBtn?.addEventListener("click", async () => {
    if (!currentAnalysisData || !currentAnalysisData.analysis_id) return;
    const note = analysisNotesInput.value.trim();
    notesStatusText.textContent = "Saving...";

    const fd = new FormData();
    fd.append("notes", note);
    fd.append("feedback", "Screening completed");

    try {
        const resp = await fetch(`${API_BASE}/history/${currentAnalysisData.analysis_id}/notes`, {
            method: "PATCH",
            body: fd
        });
        if (resp.ok) {
            notesStatusText.textContent = "Saved to local database!";
            setTimeout(() => { notesStatusText.textContent = ""; }, 3000);
        }
    } catch {
        notesStatusText.textContent = "Could not save notes.";
    }
});

downloadPdfBtn?.addEventListener("click", () => {
    if (!currentAnalysisData || !currentAnalysisData.analysis_id) return;
    const downloadUrl = `${API_BASE}/history/${currentAnalysisData.analysis_id}/report`;
    window.open(downloadUrl, "_blank");
});

// -------------------------------------------------------------
// 7. MICROPHONE LIVE RECORDING
// -------------------------------------------------------------
startRecordBtn?.addEventListener("click", async () => {
    try {
        micStream = await navigator.mediaDevices.getUserMedia({ audio: true });
        audioContext = new (window.AudioContext || window.webkitAudioContext)();
        analyserNode = audioContext.createAnalyser();
        const source = audioContext.createMediaStreamSource(micStream);
        source.connect(analyserNode);
        analyserNode.fftSize = 64;

        recordedChunks = [];
        mediaRecorder = new MediaRecorder(micStream);
        mediaRecorder.ondataavailable = e => { if (e.data.size > 0) recordedChunks.push(e.data); };
        mediaRecorder.onstop = () => {
            recordedBlob = new Blob(recordedChunks, { type: "audio/webm" });
            const recordedUrl = URL.createObjectURL(recordedBlob);
            recordedAudioPlayer.src = recordedUrl;
            recordedPreview.classList.remove("hidden");
            reRecordBtn.classList.remove("hidden");
            micStatusMsg.textContent = "Recording complete! Listen below or submit for screening.";
        };

        mediaRecorder.start();
        recordSeconds = 0;
        recordTimer.textContent = "00:00";
        recordInterval = setInterval(() => {
            recordSeconds++;
            const m = String(Math.floor(recordSeconds / 60)).padStart(2, "0");
            const s = String(recordSeconds % 60).padStart(2, "0");
            recordTimer.textContent = `${m}:${s}`;
        }, 1000);

        startRecordBtn.classList.add("hidden");
        stopRecordBtn.classList.remove("hidden");
        reRecordBtn.classList.add("hidden");
        recordedPreview.classList.add("hidden");
        micStatusMsg.textContent = "Recording in progress... speak naturally.";

        // Start live Web Speech API if supported
        startLiveSpeechRecognition();

        // Draw live mic volume wave
        drawMicVisualizer();

    } catch (err) {
        micStatusMsg.textContent = "Microphone access denied. Please grant microphone permission in your browser.";
    }
});

stopRecordBtn?.addEventListener("click", () => {
    if (mediaRecorder && mediaRecorder.state !== "inactive") {
        mediaRecorder.stop();
    }
    if (micStream) micStream.getTracks().forEach(t => t.stop());
    clearInterval(recordInterval);
    if (speechRecognizer) speechRecognizer.stop();

    stopRecordBtn.classList.add("hidden");
    startRecordBtn.classList.remove("hidden");
});

reRecordBtn?.addEventListener("click", () => {
    recordedPreview.classList.add("hidden");
    reRecordBtn.classList.add("hidden");
    recordTimer.textContent = "00:00";
    micStatusMsg.textContent = "Ready to record again.";
    liveSttContent.textContent = "Spoken words will appear here...";
});

submitRecordingBtn?.addEventListener("click", async () => {
    if (!recordedBlob) return;
    const file = new File([recordedBlob], `microphone_check_${Date.now()}.webm`, { type: "audio/webm" });
    switchTab("home");
    await handleFileSelect(file);
    runAnalysis();
});

function drawMicVisualizer() {
    if (!micVisualizerCanvas || !analyserNode) return;
    const ctx = micVisualizerCanvas.getContext("2d");
    const dataArray = new Uint8Array(analyserNode.frequencyBinCount);

    function render() {
        if (mediaRecorder && mediaRecorder.state === "recording") {
            requestAnimationFrame(render);
            analyserNode.getByteFrequencyData(dataArray);

            ctx.fillStyle = "#111b27";
            ctx.fillRect(0, 0, micVisualizerCanvas.width, micVisualizerCanvas.height);

            const barWidth = (micVisualizerCanvas.width / dataArray.length) * 1.5;
            let x = 0;
            for (let i = 0; i < dataArray.length; i++) {
                const barHeight = (dataArray[i] / 255) * micVisualizerCanvas.height;
                ctx.fillStyle = "#38bdf8";
                ctx.fillRect(x, micVisualizerCanvas.height - barHeight, barWidth - 2, barHeight);
                x += barWidth;
            }
        }
    }
    render();
}

function startLiveSpeechRecognition() {
    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRecognition) return;

    speechRecognizer = new SpeechRecognition();
    speechRecognizer.continuous = true;
    speechRecognizer.interimResults = true;

    speechRecognizer.onresult = event => {
        let transcript = "";
        for (let i = 0; i < event.results.length; i++) {
            transcript += event.results[i][0].transcript + " ";
        }
        liveSttContent.textContent = transcript || "Listening...";
    };

    speechRecognizer.onerror = () => {};
    try { speechRecognizer.start(); } catch {}
}

// -------------------------------------------------------------
// 8. BATCH MULTIPLE RECORDINGS ANALYSIS
// -------------------------------------------------------------
batchAudioFiles?.addEventListener("change", () => {
    batchFilesList = Array.from(batchAudioFiles.files).slice(0, 10);
    if (!batchFilesList.length) return;

    batchFilesUl.innerHTML = batchFilesList.map(f => `<li>🎵 <b>${f.name}</b> (${formatFileSize(f.size)})</li>`).join("");
    selectedBatchList.classList.remove("hidden");
    batchResultsPanel.classList.add("hidden");
});

runBatchBtn?.addEventListener("click", async () => {
    if (!batchFilesList.length) return;
    runBatchBtn.disabled = true;
    runBatchBtn.textContent = "Checking recordings... please wait...";

    const fd = new FormData();
    batchFilesList.forEach(file => fd.append("files", file));

    try {
        const resp = await fetch(`${API_BASE}/batch-analyze`, { method: "POST", body: fd });
        const data = await resp.json();
        lastBatchData = data;

        batchTotalCount.textContent = data.total_files;
        batchTypicalCount.textContent = data.typical_pattern_count;
        batchChangeCount.textContent = data.cognitive_change_pattern_count;

        batchTableBody.innerHTML = data.results.map(r => {
            const isTyp = (r.prediction === "CN");
            const badgeCls = isTyp ? "badge-cn" : (r.status === "Error" ? "badge-err" : "badge-ad");
            const resTxt = isTyp ? "Typical Voice Pattern" : (r.status === "Error" ? r.error : "Cognitive Changes Pattern");
            return `<tr>
                <td><b>${r.filename}</b></td>
                <td>${r.duration_seconds ? r.duration_seconds + "s" : "-"}</td>
                <td><span class="table-badge ${badgeCls}">${resTxt}</span></td>
                <td>${(r.cn_score !== undefined && r.cn_score !== null) ? (r.cn_score * 100).toFixed(1) + "%" : "-"}</td>
                <td>${(r.ad_score !== undefined && r.ad_score !== null) ? (r.ad_score * 100).toFixed(1) + "%" : "-"}</td>
                <td>${r.status}</td>
            </tr>`;
        }).join("");

        batchResultsPanel.classList.remove("hidden");
    } catch {
        alert("Batch check failed. Please check backend status.");
    } finally {
        runBatchBtn.disabled = false;
        runBatchBtn.textContent = "Start Checking All Recordings";
    }
});

exportBatchCsvBtn?.addEventListener("click", () => {
    if (!lastBatchData || !lastBatchData.results) return;
    let csv = "Filename,Duration_Sec,Screening_Result,Typical_Score,Changes_Score,Status\n";
    lastBatchData.results.forEach(r => {
        csv += `"${r.filename}",${r.duration_seconds || ""},"${r.prediction || ""}",${r.cn_score || ""},${r.ad_score || ""},"${r.status}"\n`;
    });
    const blob = new Blob([csv], { type: "text/csv" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `VoiceCheck_Batch_Results_${Date.now()}.csv`;
    a.click();
});

// -------------------------------------------------------------
// 9. HISTORY TAB
// -------------------------------------------------------------
async function loadHistory() {
    const search = historySearchInput?.value || "";
    const sort = historySortSelect?.value || "date_desc";

    historyTableBody.innerHTML = `<tr><td colspan="7" class="text-center">Loading past results...</td></tr>`;

    try {
        const resp = await fetch(`${API_BASE}/history?search=${encodeURIComponent(search)}&sort=${sort}`);
        const data = await resp.json();
        historyCache = data.analyses || [];

        if (!historyCache.length) {
            historyTableBody.innerHTML = `<tr><td colspan="7" class="text-center">No past results found. Check a voice recording to save results.</td></tr>`;
            return;
        }

        historyTableBody.innerHTML = historyCache.map(row => {
            const isTyp = (row.prediction === "CN");
            const badgeCls = isTyp ? "badge-cn" : "badge-ad";
            const resTxt = isTyp ? "Typical Voice Pattern" : "Cognitive Changes Pattern";
            const dateStr = row.created_at.replace("T", " ").substring(0, 16);

            return `<tr>
                <td>${dateStr}</td>
                <td><b>${row.filename}</b></td>
                <td>${row.duration_seconds}s</td>
                <td><span class="table-badge ${badgeCls}">${resTxt}</span></td>
                <td>Typical: ${(row.cn_score * 100).toFixed(0)}% | Changes: ${(row.ad_score * 100).toFixed(0)}%</td>
                <td><small>${row.notes || "None"}</small></td>
                <td>
                    <button class="btn-icon" title="Download PDF Report" onclick="downloadReportById(${row.id})">📥</button>
                    <button class="btn-icon" title="Verify Cryptographic Report Integrity" onclick="quickVerifyReport(${row.id})">🔒</button>
                    <button class="btn-icon danger" title="Delete result" onclick="deleteHistoryItem(${row.id})">🗑️</button>
                </td>
            </tr>`;
        }).join("");

        // Check tamper-evident ledger integrity
        checkLedgerIntegrity();

    } catch {
        historyTableBody.innerHTML = `<tr><td colspan="7" class="text-center text-danger">Could not load history from server.</td></tr>`;
    }
}

historySearchInput?.addEventListener("input", debounce(loadHistory, 300));
historySortSelect?.addEventListener("change", loadHistory);
refreshHistoryBtn?.addEventListener("click", loadHistory);

window.downloadReportById = (id) => {
    window.open(`${API_BASE}/history/${id}/report`, "_blank");
};

window.deleteHistoryItem = async (id) => {
    if (!confirm("Are you sure you want to delete this screening result?")) return;
    try {
        const resp = await fetch(`${API_BASE}/history/${id}`, { method: "DELETE" });
        if (resp.ok) loadHistory();
    } catch {
        alert("Failed to delete record.");
    }
};

clearAllHistoryBtn?.addEventListener("click", async () => {
    if (!confirm("Are you sure you want to permanently delete ALL past screening results? This cannot be undone.")) return;
    try {
        const resp = await fetch(`${API_BASE}/history`, { method: "DELETE" });
        if (resp.ok) loadHistory();
    } catch {
        alert("Failed to clear history.");
    }
});

// -------------------------------------------------------------
// 10. COMPARE TWO RESULTS
// -------------------------------------------------------------
async function populateCompareSelectors() {
    try {
        const resp = await fetch(`${API_BASE}/history`);
        const data = await resp.json();
        const items = data.analyses || [];

        const optionsHtml = items.map(item => {
            const dateStr = item.created_at.substring(0, 10);
            return `<option value="${item.id}">#${item.id} - ${item.filename} (${dateStr}, ${item.prediction})</option>`;
        }).join("");

        compareSelectA.innerHTML = optionsHtml;
        compareSelectB.innerHTML = optionsHtml;

        if (items.length >= 2) {
            compareSelectB.selectedIndex = 1;
        }
    } catch {}
}

runCompareBtn?.addEventListener("click", async () => {
    const idA = compareSelectA.value;
    const idB = compareSelectB.value;
    if (!idA || !idB) return;

    try {
        const [respA, respB] = await Promise.all([
            fetch(`${API_BASE}/history/${idA}`).then(r => r.json()),
            fetch(`${API_BASE}/history/${idB}`).then(r => r.json())
        ]);

        compareBodyA.innerHTML = renderCompareCard(respA);
        compareBodyB.innerHTML = renderCompareCard(respB);
        compareResultsGrid.classList.remove("hidden");
    } catch {
        alert("Could not load comparative data.");
    }
});

function renderCompareCard(d) {
    const isTyp = (d.prediction === "CN");
    const pattern = isTyp ? "Typical Voice Pattern" : "Cognitive Changes Pattern";
    return `
        <div class="compare-item"><span>File Name:</span> <strong>${d.filename}</strong></div>
        <div class="compare-item"><span>Screening Pattern:</span> <strong>${pattern}</strong></div>
        <div class="compare-item"><span>AI Typical Score:</span> <strong>${(d.cn_score * 100).toFixed(1)}%</strong></div>
        <div class="compare-item"><span>AI Changes Score:</span> <strong>${(d.ad_score * 100).toFixed(1)}%</strong></div>
        <div class="compare-item"><span>Duration:</span> <strong>${d.duration_seconds}s</strong></div>
        <div class="compare-item"><span>Quality Status:</span> <strong>${d.quality_status}</strong></div>
        <div class="compare-item"><span>Notes:</span> <strong>${d.notes || "None"}</strong></div>
    `;
}

// -------------------------------------------------------------
// 10B. PHASE 3: LONGITUDINAL COMPARISON & TREND ANALYTICS
// -------------------------------------------------------------
let currentLongitudinalSessions = [];
let activeLongitudinalPatientId = null;

async function initLongitudinalCompare(preselectedPatientId = null) {
    const title = document.getElementById("longitudinalPatientTitle");
    const subtitle = document.getElementById("longitudinalPatientSubtitle");
    const selectGroup = document.getElementById("longitudinalPatientSelectorGroup");
    const patSelect = document.getElementById("longitudinalPatientSelect");
    const sessionPicker = document.getElementById("longitudinalSessionPicker");
    const resultsSec = document.getElementById("longitudinalResultsSection");
    const warnBanner = document.getElementById("conditionWarningsBanner");

    if (!title || !selectGroup || !patSelect) return;

    // Reset previous results
    if (resultsSec) resultsSec.classList.add("hidden");
    if (warnBanner) warnBanner.classList.add("hidden");

    if (!authToken || !authUser) {
        title.textContent = "Longitudinal Screening (Sign-in Required)";
        subtitle.innerHTML = `Please <a href="#" onclick="document.getElementById('openAuthModalBtn')?.click(); return false;" style="color:#60a5fa;text-decoration:underline;">log in as a patient or clinician</a> to access longitudinal tracking. Below you can use the direct two-recording comparison tool.`;
        selectGroup.style.display = "none";
        if (sessionPicker) sessionPicker.classList.add("hidden");
        return;
    }

    if (authUser.role === "patient") {
        activeLongitudinalPatientId = authUser.patient_id;
        title.textContent = `My Longitudinal Screenings (${authUser.patient_id})`;
        subtitle.textContent = "Review your sequential voice checks, acoustic deltas, and trajectory charts over time.";
        selectGroup.style.display = "none";
        await loadPatientLongitudinalSessions(authUser.patient_id);
    } else if (authUser.role === "doctor") {
        selectGroup.style.display = "flex";
        title.textContent = "Clinician Longitudinal Patient Comparison";
        subtitle.textContent = "Select an authorized patient to analyze speech trajectories across sessions.";

        try {
            const resp = await fetch(`${API_BASE}/doctor/patients`, { headers: getAuthHeaders() });
            if (resp.ok) {
                const data = await resp.json();
                const patients = data.patients || [];
                if (!patients.length) {
                    patSelect.innerHTML = `<option value="">No authorized patients</option>`;
                    if (sessionPicker) sessionPicker.classList.add("hidden");
                    return;
                }
                patSelect.innerHTML = patients.map(p =>
                    `<option value="${p.patient_id}">${p.full_name} (${p.patient_id}) - ${p.total_screenings || 0} checks</option>`
                ).join("");

                const targetPid = preselectedPatientId || patSelect.value;
                if (preselectedPatientId) {
                    patSelect.value = preselectedPatientId;
                }
                if (targetPid) {
                    activeLongitudinalPatientId = targetPid;
                    await loadPatientLongitudinalSessions(targetPid);
                }
            }
        } catch (e) {
            console.warn("Could not load authorized patients for compare:", e);
        }
    }
}
window.initLongitudinalCompare = initLongitudinalCompare;

document.getElementById("loadLongitudinalBtn")?.addEventListener("click", () => {
    const patSelect = document.getElementById("longitudinalPatientSelect");
    if (patSelect && patSelect.value) {
        activeLongitudinalPatientId = patSelect.value;
        loadPatientLongitudinalSessions(patSelect.value);
    }
});

async function loadPatientLongitudinalSessions(patientId) {
    const sessionPicker = document.getElementById("longitudinalSessionPicker");
    const listEl = document.getElementById("longitudinalSessionList");
    if (!sessionPicker || !listEl) return;

    listEl.innerHTML = `<div style="grid-column: 1/-1; padding: 12px; color: #94a3b8;">Loading chronological screening sessions...</div>`;
    sessionPicker.classList.remove("hidden");

    try {
        const resp = await fetch(`${API_BASE}/patients/${patientId}/longitudinal`, {
            headers: getAuthHeaders()
        });
        if (!resp.ok) {
            throw new Error(`Failed to load sessions (HTTP ${resp.status})`);
        }
        const data = await resp.json();
        const sessions = data.sessions || [];
        currentLongitudinalSessions = sessions;

        if (!sessions.length) {
            listEl.innerHTML = `<div style="grid-column: 1/-1; padding: 12px; color: #94a3b8;">No screening sessions recorded for patient <code>${patientId}</code> yet.</div>`;
            return;
        }

        listEl.innerHTML = sessions.map((s, idx) => {
            const isTyp = (s.prediction === "CN");
            const dateStr = s.created_at ? s.created_at.replace("T", " ").substring(0, 16) : `Session #${s.id}`;
            const badgeCls = isTyp ? "badge-cn" : "badge-ad";
            const badgeTxt = isTyp ? "Typical" : "Changes";
            // Pre-select first and last session if 2 or more exist
            const shouldCheck = (sessions.length >= 2 && (idx === 0 || idx === sessions.length - 1)) ? "checked" : "";

            return `
                <label class="session-check-card ${shouldCheck ? 'selected' : ''}" id="sessionCard_${s.id}">
                    <input type="checkbox" name="longitudinalSessionCheckbox" value="${s.id}" ${shouldCheck} onchange="toggleSessionCardHighlight(${s.id})">
                    <div class="session-check-meta">
                        <div class="session-check-title">#${s.id} &bull; ${s.filename}</div>
                        <div><strong>Date:</strong> ${dateStr}</div>
                        <div><strong>Task:</strong> ${s.passage_task || "General Speech"}</div>
                        <div><strong>Env:</strong> ${s.environment || "Unspecified"} (${s.device_type || "Unspecified"})</div>
                        <div style="margin-top: 4px;"><span class="badge ${badgeCls}">${badgeTxt} (${(s.cn_score * 100).toFixed(0)}% / ${(s.ad_score * 100).toFixed(0)}%)</span></div>
                    </div>
                </label>
            `;
        }).join("");
    } catch (err) {
        listEl.innerHTML = `<div style="grid-column: 1/-1; padding: 12px; color: #f87171;">Error loading sessions: ${err.message}</div>`;
    }
}
window.loadPatientLongitudinalSessions = loadPatientLongitudinalSessions;

function toggleSessionCardHighlight(sessionId) {
    const card = document.getElementById(`sessionCard_${sessionId}`);
    const cb = card?.querySelector("input[type='checkbox']");
    if (card && cb) {
        card.classList.toggle("selected", cb.checked);
    }
}
window.toggleSessionCardHighlight = toggleSessionCardHighlight;

document.getElementById("runLongitudinalCompareBtn")?.addEventListener("click", () => {
    const checkboxes = document.querySelectorAll("input[name='longitudinalSessionCheckbox']:checked");
    const selectedIds = Array.from(checkboxes).map(cb => parseInt(cb.value, 10));

    if (selectedIds.length < 2) {
        alert("Please select at least 2 sessions to run longitudinal comparison.");
        return;
    }
    if (!activeLongitudinalPatientId) {
        alert("No active patient selected.");
        return;
    }
    runLongitudinalComparison(activeLongitudinalPatientId, selectedIds);
});

async function runLongitudinalComparison(patientId, sessionIds) {
    const resultsSec = document.getElementById("longitudinalResultsSection");
    const warnBanner = document.getElementById("conditionWarningsBanner");
    const warnList = document.getElementById("conditionWarningsList");
    const tableBody = document.getElementById("longitudinalDeltaTableBody");
    const discText = document.getElementById("longitudinalDisclaimerText");

    try {
        const url = `${API_BASE}/patients/${patientId}/compare?session_ids=${sessionIds.join(",")}`;
        const resp = await fetch(url, { headers: getAuthHeaders() });
        if (!resp.ok) {
            const errData = await resp.json().catch(() => ({}));
            throw new Error(errData.detail || `Comparison request failed (HTTP ${resp.status})`);
        }

        const data = await resp.json();
        const comparisons = data.comparisons || [];
        const sessions = data.sessions || [];

        // 1. Condition Warnings
        const allWarnings = [];
        comparisons.forEach(c => {
            (c.condition_warnings || []).forEach(w => {
                if (!allWarnings.includes(w)) allWarnings.push(w);
            });
        });

        if (warnBanner && warnList) {
            if (allWarnings.length > 0) {
                warnList.innerHTML = allWarnings.map(w => `<li>${w}</li>`).join("");
                warnBanner.classList.remove("hidden");
            } else {
                warnBanner.classList.add("hidden");
            }
        }

        // 2. Render Delta Table
        if (tableBody && comparisons.length > 0) {
            // Display metrics from the comparison between the first (baseline) and last session
            const firstComp = comparisons[0];
            const lastComp = comparisons[comparisons.length - 1];
            // If multiple pairwise comparisons, compare overall baseline (first sess) vs latest (last sess)
            const mBaseline = firstComp.metrics;
            const mLatest = lastComp.metrics;

            const metricDefinitions = [
                { key: "f0_mean", label: "Fundamental Frequency (Mean Pitch)", unit: "Hz", context: "Baseline vocal pitch level; natural variations occur with mood and time of day." },
                { key: "f0_std", label: "Pitch Dynamic Variation (F0 SD)", unit: "Hz", context: "Degree of pitch modulation and intonation dynamic range during speech." },
                { key: "jitter_local", label: "Pitch Micro-Instability (Jitter)", unit: "%", context: "Cycle-to-cycle frequency variation; higher values may reflect vocal strain or tremor.", factor: 100 },
                { key: "shimmer_local", label: "Amplitude Micro-Instability (Shimmer)", unit: "%", context: "Cycle-to-cycle loudness variation; sensitive to breath control and phonation stability.", factor: 100 },
                { key: "hnr_mean", label: "Harmonics-to-Noise Ratio (Clarity)", unit: "dB", context: "Ratio of harmonic voice sound to ambient turbulence and breathiness." },
                { key: "pause_duration_mean", label: "Mean Pause Length", unit: "s", context: "Average duration of hesitation intervals during spontaneous speech." },
                { key: "pause_ratio", label: "Total Pause Ratio", unit: "%", context: "Proportion of total speech duration spent in pauses and hesitations.", factor: 100 },
                { key: "wpm", label: "Speech Rate (Words Per Minute)", unit: "WPM", context: "Articulatory pace and flow; influenced by cognitive processing and task familiarity." },
                { key: "ttr", label: "Type-Token Ratio (Vocabulary Diversity)", unit: "", context: "Ratio of unique words to total words; reflects lexical variety in picture description." },
                { key: "filler_pct", label: "Filler Words Fraction (Uh/Um)", unit: "%", context: "Percentage of total tokens identified as speech disfluency hesitations." },
                { key: "cn_score", label: "AI Typical Pattern Probability", unit: "%", context: "Research model estimated likelihood of typical speech characteristics.", factor: 100 },
                { key: "ad_score", label: "AI Cognitive Change Probability", unit: "%", context: "Research model estimated likelihood of speech acoustic alterations.", factor: 100 }
            ];

            tableBody.innerHTML = metricDefinitions.map(def => {
                const mA = mBaseline[def.key] || {};
                const mB = mLatest[def.key] || {};
                const rawValA = mA.session_a;
                const rawValB = mB.session_b;

                if (rawValA === null || rawValA === undefined || rawValB === null || rawValB === undefined) {
                    return `
                        <tr>
                            <td><strong>${def.label}</strong></td>
                            <td colspan="4" style="color: #64748b; font-style: italic;">Not measured in these sessions</td>
                            <td style="font-size: 0.8rem; color: #94a3b8;">${def.context}</td>
                        </tr>
                    `;
                }

                const mult = def.factor || 1;
                const valA = (rawValA * mult).toFixed(mult === 100 ? 2 : (def.unit === "" ? 3 : 1));
                const valB = (rawValB * mult).toFixed(mult === 100 ? 2 : (def.unit === "" ? 3 : 1));
                const absDeltaRaw = (rawValB - rawValA) * mult;
                const absDelta = (absDeltaRaw >= 0 ? "+" : "") + absDeltaRaw.toFixed(mult === 100 ? 2 : (def.unit === "" ? 3 : 1));

                let pctText = "â€”";
                if (rawValA !== 0) {
                    const pctVal = ((rawValB - rawValA) / rawValA) * 100;
                    pctText = (pctVal >= 0 ? "+" : "") + pctVal.toFixed(1) + "%";
                }

                const badgeClass = Math.abs(absDeltaRaw) < 0.001 ? "neutral" : (absDeltaRaw > 0 ? "increase" : "decrease");

                return `
                    <tr>
                        <td><strong>${def.label}</strong></td>
                        <td>${valA} ${def.unit}</td>
                        <td>${valB} ${def.unit}</td>
                        <td><span class="delta-badge ${badgeClass}">${absDelta} ${def.unit}</span></td>
                        <td><span class="delta-badge ${badgeClass}">${pctText}</span></td>
                        <td style="font-size: 0.82rem; color: #94a3b8; line-height: 1.4;">${def.context}</td>
                    </tr>
                `;
            }).join("");
        }

        // 3. Render Trend Charts
        renderLongitudinalTrendCharts(sessions);

        // 4. Update Disclaimer
        if (discText && data.disclaimer) {
            discText.innerHTML = `<strong>Research &amp; Longitudinal Monitoring Notice:</strong> ${data.disclaimer}`;
        }

        // 5. Unhide Results Section and scroll into view
        if (resultsSec) {
            resultsSec.classList.remove("hidden");
            resultsSec.scrollIntoView({ behavior: "smooth" });
        }
    } catch (err) {
        alert(`Longitudinal comparison error: ${err.message}`);
    }
}
window.runLongitudinalComparison = runLongitudinalComparison;

function renderLongitudinalTrendCharts(sessions) {
    if (!sessions || !sessions.length) return;

    const xLabels = sessions.map(s => {
        if (!s.created_at) return `#${s.id}`;
        return s.created_at.substring(5, 10); // MM-DD
    });

    // Chart 1: Pitch F0 Mean & Pitch SD
    const f0MeanSeries = {
        name: "F0 Mean (Hz)",
        color: "#3b82f6",
        values: sessions.map(s => s.metrics?.f0_mean)
    };
    const f0StdSeries = {
        name: "F0 SD (Hz)",
        color: "#60a5fa",
        values: sessions.map(s => s.metrics?.f0_std)
    };
    drawCanvasLineChart("chartF0", [f0MeanSeries, f0StdSeries], xLabels);

    // Chart 2: Stability (Jitter % x 100, HNR dB)
    const jitterSeries = {
        name: "Jitter (% x10)",
        color: "#f59e0b",
        values: sessions.map(s => s.metrics?.jitter_local !== null && s.metrics?.jitter_local !== undefined ? s.metrics.jitter_local * 1000 : null)
    };
    const hnrSeries = {
        name: "HNR (dB)",
        color: "#10b981",
        values: sessions.map(s => s.metrics?.hnr_mean)
    };
    drawCanvasLineChart("chartStability", [jitterSeries, hnrSeries], xLabels);

    // Chart 3: Pauses (Pause Duration s, Pause Ratio % x 100)
    const pauseDurSeries = {
        name: "Mean Pause (s x10)",
        color: "#8b5cf6",
        values: sessions.map(s => s.metrics?.pause_duration_mean !== null && s.metrics?.pause_duration_mean !== undefined ? s.metrics.pause_duration_mean * 10 : null)
    };
    const pauseRatioSeries = {
        name: "Pause Ratio (%)",
        color: "#ec4899",
        values: sessions.map(s => s.metrics?.pause_ratio !== null && s.metrics?.pause_ratio !== undefined ? s.metrics.pause_ratio * 100 : null)
    };
    drawCanvasLineChart("chartPauses", [pauseDurSeries, pauseRatioSeries], xLabels);

    // Chart 4: Linguistic Pace (WPM & TTR % x 100)
    const wpmSeries = {
        name: "Words / Min",
        color: "#06b6d4",
        values: sessions.map(s => s.metrics?.wpm)
    };
    const ttrSeries = {
        name: "Vocab TTR (%)",
        color: "#14b8a6",
        values: sessions.map(s => s.metrics?.ttr !== null && s.metrics?.ttr !== undefined ? s.metrics.ttr * 100 : null)
    };
    drawCanvasLineChart("chartLinguistic", [wpmSeries, ttrSeries], xLabels);
}

function drawCanvasLineChart(canvasId, seriesList, xLabels) {
    const canvas = document.getElementById(canvasId);
    if (!canvas || !canvas.getContext) return;

    const ctx = canvas.getContext("2d");
    const width = canvas.width;
    const height = canvas.height;

    // Clear canvas
    ctx.clearRect(0, 0, width, height);

    // Background fill
    ctx.fillStyle = "#0f172a";
    ctx.fillRect(0, 0, width, height);

    // Find min and max across all valid series points
    let minVal = Infinity;
    let maxVal = -Infinity;
    seriesList.forEach(s => {
        (s.values || []).forEach(v => {
            if (v !== null && v !== undefined && !isNaN(v)) {
                if (v < minVal) minVal = v;
                if (v > maxVal) maxVal = v;
            }
        });
    });

    if (minVal === Infinity || maxVal === -Infinity) {
        ctx.fillStyle = "#64748b";
        ctx.font = "12px sans-serif";
        ctx.textAlign = "center";
        ctx.fillText("Insufficient data points to plot", width / 2, height / 2);
        return;
    }

    if (minVal === maxVal) {
        minVal -= 1;
        maxVal += 1;
    }

    // Add padding to range
    const range = maxVal - minVal;
    minVal -= range * 0.1;
    maxVal += range * 0.1;

    const padLeft = 45;
    const padRight = 20;
    const padTop = 32;
    const padBottom = 28;
    const plotW = width - padLeft - padRight;
    const plotH = height - padTop - padBottom;

    // Draw gridlines (3 horizontal)
    ctx.strokeStyle = "#1e293b";
    ctx.lineWidth = 1;
    ctx.fillStyle = "#64748b";
    ctx.font = "10px sans-serif";
    ctx.textAlign = "right";

    for (let i = 0; i <= 3; i++) {
        const yVal = minVal + ((maxVal - minVal) * (i / 3));
        const yPos = padTop + plotH - (plotH * (i / 3));
        ctx.beginPath();
        ctx.moveTo(padLeft, yPos);
        ctx.lineTo(width - padRight, yPos);
        ctx.stroke();
        ctx.fillText(yVal.toFixed(1), padLeft - 6, yPos + 3);
    }

    // Draw series lines and points
    const n = xLabels.length;
    const stepX = n > 1 ? plotW / (n - 1) : plotW / 2;

    seriesList.forEach(series => {
        const pts = [];
        for (let i = 0; i < n; i++) {
            const val = series.values ? series.values[i] : null;
            if (val !== null && val !== undefined && !isNaN(val)) {
                const xPos = padLeft + (n > 1 ? i * stepX : plotW / 2);
                const yPos = padTop + plotH - (((val - minVal) / (maxVal - minVal)) * plotH);
                pts.push({ x: xPos, y: yPos, val: val, idx: i });
            }
        }

        if (pts.length > 0) {
            // Draw connecting line
            ctx.beginPath();
            ctx.strokeStyle = series.color;
            ctx.lineWidth = 2.2;
            pts.forEach((pt, idx) => {
                if (idx === 0) ctx.moveTo(pt.x, pt.y);
                else ctx.lineTo(pt.x, pt.y);
            });
            ctx.stroke();

            // Draw points and values
            pts.forEach(pt => {
                ctx.beginPath();
                ctx.arc(pt.x, pt.y, 4, 0, Math.PI * 2);
                ctx.fillStyle = series.color;
                ctx.fill();
                ctx.strokeStyle = "#0f172a";
                ctx.lineWidth = 1.5;
                ctx.stroke();

                // Point value label
                ctx.fillStyle = "#e2e8f0";
                ctx.font = "9px sans-serif";
                ctx.textAlign = "center";
                ctx.fillText(pt.val.toFixed(1), pt.x, pt.y - 7);
            });
        }
    });

    // Draw X-axis labels
    ctx.fillStyle = "#94a3b8";
    ctx.font = "10px sans-serif";
    ctx.textAlign = "center";
    for (let i = 0; i < n; i++) {
        const xPos = padLeft + (n > 1 ? i * stepX : plotW / 2);
        ctx.fillText(xLabels[i], xPos, height - 8);
    }

    // Draw legend at top
    let legX = padLeft;
    ctx.font = "10px sans-serif";
    ctx.textAlign = "left";
    seriesList.forEach(series => {
        ctx.fillStyle = series.color;
        ctx.fillRect(legX, 8, 12, 10);
        ctx.fillStyle = "#cbd5e1";
        ctx.fillText(series.name, legX + 16, 17);
        legX += ctx.measureText(series.name).width + 30;
    });
}

function openDoctorPatientCompare(patientId) {
    if (!patientId) return;
    switchTab("compare");
    setTimeout(() => {
        initLongitudinalCompare(patientId);
    }, 100);
}
window.openDoctorPatientCompare = openDoctorPatientCompare;

// -------------------------------------------------------------
// 10C. PHASE 4: CRYPTOGRAPHIC AUDIT TRAIL & REPORT INTEGRITY
// -------------------------------------------------------------

async function checkLedgerIntegrity() {
    const badge = document.getElementById("ledgerIntegrityBadge");
    if (!badge) return;

    badge.className = "delta-badge neutral";
    badge.textContent = "Verifying hash chain...";

    try {
        const resp = await fetch(`${API_BASE}/audit/ledger/integrity`, {
            headers: getAuthHeaders()
        });
        if (!resp.ok) {
            badge.className = "delta-badge neutral";
            badge.textContent = "Sign in to verify chain";
            return;
        }
        const data = await resp.json();
        if (data.is_valid) {
            badge.className = "delta-badge increase";
            badge.textContent = `✔ Chain Intact (${data.total_blocks} Blocks Verified)`;
        } else {
            badge.className = "delta-badge decrease";
            badge.textContent = `⚠ Chain Broken at Block #${data.broken_at_block}`;
        }
    } catch {
        badge.className = "delta-badge neutral";
        badge.textContent = "Chain check offline";
    }
}
window.checkLedgerIntegrity = checkLedgerIntegrity;

document.getElementById("checkLedgerIntegrityBtn")?.addEventListener("click", () => {
    checkLedgerIntegrity();
});

async function verifyReportFile(analysisId, file = null) {
    const resultCard = document.getElementById("verifyResultCard");
    if (!resultCard) return;

    resultCard.classList.remove("hidden");
    resultCard.style.background = "rgba(15,23,42,0.8)";
    resultCard.style.border = "1px solid #334155";
    resultCard.innerHTML = `<div style="color: #94a3b8;">Computing SHA-256 hash and verifying against tamper-evident ledger...</div>`;

    try {
        let resp;
        if (file) {
            const formData = new FormData();
            formData.append("file", file);
            resp = await fetch(`${API_BASE}/audit/verify-report/${analysisId}`, {
                method: "POST",
                headers: getAuthHeaders(),
                body: formData
            });
        } else {
            resp = await fetch(`${API_BASE}/audit/verify-report/${analysisId}`, {
                method: "POST",
                headers: getAuthHeaders()
            });
        }

        if (!resp.ok) {
            const err = await resp.json().catch(() => ({}));
            throw new Error(err.detail || `Verification request failed (HTTP ${resp.status})`);
        }

        const data = await resp.json();
        const isAuth = data.is_authentic;
        const bg = isAuth ? "rgba(16,185,129,0.12)" : "rgba(239,68,68,0.15)";
        const border = isAuth ? "rgba(16,185,129,0.4)" : "rgba(239,68,68,0.4)";
        const titleColor = isAuth ? "#34d399" : "#f87171";
        const icon = isAuth ? "✔" : "✖";

        resultCard.style.background = bg;
        resultCard.style.border = `1px solid ${border}`;
        resultCard.innerHTML = `
            <div style="display: flex; gap: 10px; align-items: flex-start;">
                <span style="font-size: 1.4rem; color: ${titleColor};">${icon}</span>
                <div style="flex: 1; font-size: 0.85rem; line-height: 1.5;">
                    <strong style="color: ${titleColor}; font-size: 0.95rem;">${data.status}: ${data.message}</strong>
                    <div style="margin-top: 8px; display: grid; gap: 4px; font-family: monospace; font-size: 0.78rem; color: #cbd5e1;">
                        <div><strong>Analysis ID:</strong> #${data.analysis_id}</div>
                        <div><strong>Calculated SHA-256:</strong> <code>${data.calculated_hash}</code></div>
                        <div><strong>Recorded Ledger Hash:</strong> <code>${data.recorded_hash || 'No prior record'}</code></div>
                        ${data.block_index !== undefined ? `<div><strong>Ledger Block #:</strong> Block #${data.block_index} &bull; <strong>Fabric Tx ID:</strong> <code>${data.fabric_tx_id || 'N/A'}</code></div>` : ''}
                        ${data.recorded_at ? `<div><strong>Registered At:</strong> ${data.recorded_at.replace('T', ' ')}</div>` : ''}
                        <div><strong>Cryptographic Hash Chain:</strong> ${data.ledger_chain_intact ? '<span style="color:#34d399;">VERIFIED INTACT</span>' : '<span style="color:#f87171;">BROKEN</span>'}</div>
                    </div>
                </div>
            </div>
        `;
    } catch (err) {
        resultCard.style.background = "rgba(239,68,68,0.15)";
        resultCard.style.border = "1px solid rgba(239,68,68,0.4)";
        resultCard.innerHTML = `<div style="color: #f87171;">Verification Error: ${err.message}</div>`;
    }
}
window.verifyReportFile = verifyReportFile;

document.getElementById("runReportVerifyBtn")?.addEventListener("click", () => {
    const fileInput = document.getElementById("verifyReportInput");
    const idInput = document.getElementById("verifyAnalysisIdInput");
    const aid = idInput ? parseInt(idInput.value, 10) : null;

    if (!aid || isNaN(aid)) {
        alert("Please enter a valid Analysis ID # to verify.");
        return;
    }

    const file = fileInput?.files?.[0] || null;
    verifyReportFile(aid, file);
});

function quickVerifyReport(analysisId) {
    const idInput = document.getElementById("verifyAnalysisIdInput");
    const panel = document.getElementById("reportVerifierPanel");
    if (idInput) idInput.value = analysisId;
    if (panel) panel.scrollIntoView({ behavior: "smooth" });
    verifyReportFile(analysisId, null);
}
window.quickVerifyReport = quickVerifyReport;

async function loadPatientAuditTrail() {
    const tbody = document.getElementById("patientAuditTrailTableBody");
    if (!tbody || !authToken) return;

    try {
        const resp = await fetch(`${API_BASE}/audit/trail?limit=25`, {
            headers: getAuthHeaders()
        });
        if (!resp.ok) return;
        const data = await resp.json();
        const trail = data.trail || [];

        if (!trail.length) {
            tbody.innerHTML = `<tr><td colspan="6" class="text-center">No cryptographic ledger events recorded for this account yet.</td></tr>`;
            return;
        }

        tbody.innerHTML = trail.map(b => {
            const dateStr = b.timestamp ? b.timestamp.replace("T", " ").substring(0, 19) : "—";
            const shortHash = b.payload_hash ? `${b.payload_hash.substring(0, 16)}...` : "—";
            const shortTx = b.fabric_tx_id ? b.fabric_tx_id.substring(0, 18) + "..." : "—";

            return `
                <tr>
                    <td><strong>#${b.block_index}</strong></td>
                    <td style="font-size:0.8rem;">${dateStr}</td>
                    <td><span class="portal-badge" style="font-size:0.75rem;padding:2px 6px;">${b.event_type}</span></td>
                    <td><code>${b.entity_id}</code></td>
                    <td title="${b.payload_hash}"><code>${shortHash}</code></td>
                    <td title="${b.fabric_tx_id}"><small>${shortTx}</small></td>
                </tr>
            `;
        }).join("");
    } catch (e) {
        console.warn("Could not load patient audit trail:", e);
    }
}
window.loadPatientAuditTrail = loadPatientAuditTrail;

async function loadDoctorAuditTrail() {
    const tbody = document.getElementById("doctorAuditTrailTableBody");
    if (!tbody || !authToken) return;

    try {
        const resp = await fetch(`${API_BASE}/audit/trail?limit=25`, {
            headers: getAuthHeaders()
        });
        if (!resp.ok) return;
        const data = await resp.json();
        const trail = data.trail || [];

        if (!trail.length) {
            tbody.innerHTML = `<tr><td colspan="6" class="text-center">No clinician audit events recorded yet.</td></tr>`;
            return;
        }

        tbody.innerHTML = trail.map(b => {
            const dateStr = b.timestamp ? b.timestamp.replace("T", " ").substring(0, 19) : "—";
            const shortHash = b.payload_hash ? `${b.payload_hash.substring(0, 16)}...` : "—";
            const shortTx = b.fabric_tx_id ? b.fabric_tx_id.substring(0, 18) + "..." : "—";

            return `
                <tr>
                    <td><strong>#${b.block_index}</strong></td>
                    <td style="font-size:0.8rem;">${dateStr}</td>
                    <td><span class="portal-badge" style="font-size:0.75rem;padding:2px 6px;">${b.event_type}</span></td>
                    <td><code>${b.entity_id}</code></td>
                    <td title="${b.payload_hash}"><code>${shortHash}</code></td>
                    <td title="${b.fabric_tx_id}"><small>${shortTx}</small></td>
                </tr>
            `;
        }).join("");
    } catch (e) {
        console.warn("Could not load doctor audit trail:", e);
    }
}
window.loadDoctorAuditTrail = loadDoctorAuditTrail;

// -------------------------------------------------------------
// 11. MODEL EVALUATION & DATASET EXPLORER
// -------------------------------------------------------------
// Map raw feature names → readable labels
const FEATURE_LABELS = {
    "f0_max": "Pitch (Highest, Hz)",
    "f0_min": "Pitch (Lowest, Hz)",
    "shimmer_local": "Loudness Steadiness (Shimmer)",
    "jitter_local": "Pitch Steadiness (Jitter)",
    "hnr_mean": "Voice Clarity (HNR)",
    "zero_crossing_mean": "Voice Texture (Zero Crossings)",
    "zero_crossing_std": "Voice Texture Variation",
    "voiced_unvoiced_ratio": "Voiced vs. Unvoiced Ratio",
    "pause_count": "Number of Pauses",
    "pause_duration_mean": "Average Pause Length",
    "pause_ratio": "Total Pause Time Ratio",
    "quiet_ratio": "Silence Fraction",
    "quiet_duration_seconds": "Total Silence (seconds)",
    "duration_seconds": "Recording Length",
    "rms_mean": "Average Volume (RMS)",
    "rms_std": "Volume Variation",
    "pitch_mean": "Average Pitch",
    "pitch_std": "Pitch Variation",
    "mfcc_1_mean": "Vocal Tone (MFCC 1 mean)",
    "mfcc_1_std": "Vocal Tone Variation (MFCC 1 std)",
    "mfcc_2_mean": "Vocal Colour (MFCC 2 mean)",
    "mfcc_2_std": "Vocal Colour Variation (MFCC 2 std)",
    "mfcc_3_mean": "Resonance Pattern (MFCC 3 mean)",
    "mfcc_3_std": "Resonance Variation (MFCC 3 std)",
    "mfcc_4_mean": "Frequency Shape (MFCC 4 mean)",
    "mfcc_4_std": "Frequency Shape Variation (MFCC 4 std)",
    "mfcc_5_mean": "Sound Quality (MFCC 5 mean)",
    "mfcc_5_std": "Sound Quality Variation (MFCC 5 std)",
    "mfcc_6_mean": "Spectral Feature 6",
    "mfcc_6_std": "Spectral Feature 6 Variation",
    "mfcc_7_mean": "Spectral Feature 7",
    "mfcc_7_std": "Spectral Feature 7 Variation",
    "mfcc_8_mean": "Spectral Feature 8",
    "mfcc_8_std": "Spectral Feature 8 Variation",
    "mfcc_9_mean": "Spectral Feature 9",
    "mfcc_9_std": "Spectral Feature 9 Variation",
    "mfcc_10_mean": "Spectral Feature 10",
    "mfcc_10_std": "Spectral Feature 10 Variation",
    "mfcc_11_mean": "Spectral Feature 11",
    "mfcc_11_std": "Spectral Feature 11 Variation",
    "mfcc_12_mean": "Spectral Feature 12",
    "mfcc_12_std": "Spectral Feature 12 Variation",
    "mfcc_13_mean": "Spectral Feature 13",
    "mfcc_13_std": "Spectral Feature 13 Variation",
    "parselmouth_available": "Voice Analysis Available"
};

function featureLabel(raw) {
    return FEATURE_LABELS[raw] || raw.replace(/_/g, " ").replace(/\w/g, c => c.toUpperCase());
}

async function loadModelEval() {
    try {
        const resp = await fetch(`${API_BASE}/model-evaluation`);
        const evalData = await resp.json();

        // Primary metric cards
        document.getElementById("evalBalancedAcc").textContent = `${(evalData.balanced_accuracy * 100).toFixed(1)}%`;
        document.getElementById("evalSensitivity").textContent = `${(evalData.sensitivity_recall_ad * 100).toFixed(1)}%`;
        document.getElementById("evalSpecificity").textContent = `${(evalData.specificity_recall_cn * 100).toFixed(1)}%`;

        // Selected model label
        const selModelEl = document.getElementById("evalSelectedModel");
        if (selModelEl) selModelEl.textContent = evalData.selected_model || "Logistic Regression";

        // Held-out confusion matrix (live from API)
        const cm = evalData.confusion_matrix || {};
        const tn = cm.true_negatives_cn !== undefined ? cm.true_negatives_cn : "—";
        const fp = cm.false_positives_ad !== undefined ? cm.false_positives_ad : "—";
        const fn_ = cm.false_negatives_cn !== undefined ? cm.false_negatives_cn : "—";
        const tp = cm.true_positives_ad !== undefined ? cm.true_positives_ad : "—";
        const cmTN = document.getElementById("cmTN"); if (cmTN) cmTN.textContent = tn;
        const cmFP = document.getElementById("cmFP"); if (cmFP) cmFP.textContent = fp;
        const cmFN = document.getElementById("cmFN"); if (cmFN) cmFN.textContent = fn_;
        const cmTP = document.getElementById("cmTP"); if (cmTP) cmTP.textContent = tp;

        // Additional held-out metrics
        const precision = evalData.precision !== undefined ? `${(evalData.precision * 100).toFixed(1)}%` : "—";
        const f1 = evalData.f1_score !== undefined ? `${(evalData.f1_score * 100).toFixed(1)}%` : "—";
        const rocAuc = evalData.roc_auc !== undefined ? `${(evalData.roc_auc * 100).toFixed(1)}%` : "—";
        const precEl = document.getElementById("evalPrecision"); if (precEl) precEl.textContent = precision;
        const f1El = document.getElementById("evalF1"); if (f1El) f1El.textContent = f1;
        const aucEl = document.getElementById("evalROCAUC"); if (aucEl) aucEl.textContent = rocAuc;

        // Model comparison table
        const modelsData = evalData.models_compared || [];
        const compTableBody = document.getElementById("modelCompTableBody");
        if (compTableBody && modelsData.length) {
            compTableBody.innerHTML = modelsData.map((m, idx) => {
                const isSelected = idx === 0;
                const rowClass = isSelected ? "selected-model-row" : "";
                const badge = isSelected ? ' <span class="badge-selected">Selected</span>' : "";
                return `<tr class="${rowClass}">
                    <td><strong>${m.name}${badge}</strong></td>
                    <td>${m.balanced_accuracy || "—"}</td>
                    <td>${m.f1_score || "—"}</td>
                    <td>${m.roc_auc || "—"}</td>
                </tr>`;
            }).join("");
            const compTable = document.getElementById("modelCompTablePanel");
            if (compTable) compTable.classList.remove("hidden");
        }

        // Feature importance
        const respFi = await fetch(`${API_BASE}/model-insights`);
        const fiData = await respFi.json();
        const fiList = document.getElementById("featureImportanceList");
        if (fiList && fiData.top_features && fiData.top_features.length) {
            // Scale bars relative to top feature
            const maxImp = fiData.top_features[0].importance || 0.1;
            fiList.innerHTML = fiData.top_features
                .filter(f => f.feature !== "parselmouth_available")
                .map(f => {
                    const widthPct = Math.min(100, (f.importance / maxImp) * 100);
                    const label = featureLabel(f.feature);
                    return `
                        <div class="fi-row" title="${f.feature}">
                            <span class="fi-name">${label}</span>
                            <div class="fi-track"><div class="fi-bar" style="width: ${widthPct}%"></div></div>
                            <span class="fi-val">${(f.importance * 100).toFixed(2)}%</span>
                        </div>
                    `;
                }).join("");
        }
    } catch(e) {
        console.warn("loadModelEval error:", e);
    }
}

async function loadDatasetInfo() {
    try {
        const resp = await fetch(`${API_BASE}/dataset-info`);
        const d = await resp.json();
        document.getElementById("datasetTotalFiles").textContent = d.total_recordings;
        document.getElementById("datasetControlFiles").textContent = d.control_group_count;
        document.getElementById("datasetAdFiles").textContent = d.cognitive_change_count;
        document.getElementById("datasetAvgDuration").textContent = `${d.average_duration_seconds}s`;
    } catch {}
}

// -------------------------------------------------------------
// 12. SETTINGS & PRIVACY
// -------------------------------------------------------------
async function loadSettings() {
    try {
        const resp = await fetch(`${API_BASE}/settings`);
        const s = await resp.json();
        if (settingRetentionDays) settingRetentionDays.value = s.retention_days || "30";
        if (settingSaveAudio) settingSaveAudio.checked = (s.save_audio_recordings === "true");
        if (settingFontSize) {
            settingFontSize.value = s.font_size || "medium";
            applyFontSize(s.font_size || "medium");
        }
    } catch {}
}

saveSettingsBtn?.addEventListener("click", async () => {
    const payload = {
        retention_days: settingRetentionDays.value,
        save_audio_recordings: settingSaveAudio.checked ? "true" : "false",
        font_size: settingFontSize.value
    };

    settingsStatusText.textContent = "Saving...";
    try {
        const resp = await fetch(`${API_BASE}/settings`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        if (resp.ok) {
            applyFontSize(payload.font_size);
            settingsStatusText.textContent = "Preferences saved!";
            setTimeout(() => { settingsStatusText.textContent = ""; }, 3000);
        }
    } catch {
        settingsStatusText.textContent = "Error saving settings.";
    }
});

settingsClearDataBtn?.addEventListener("click", async () => {
    if (!confirm("This will permanently remove all saved analysis records from the database. Proceed?")) return;
    try {
        const resp = await fetch(`${API_BASE}/history`, { method: "DELETE" });
        if (resp.ok) alert("All past records have been deleted.");
    } catch {
        alert("Failed to delete records.");
    }
});

function applyFontSize(size) {
    document.body.classList.remove("font-small", "font-medium", "font-large");
    document.body.classList.add(`font-${size}`);
}

// -------------------------------------------------------------
// 13. SYSTEM HEALTH CHECK
// -------------------------------------------------------------
async function checkSystemHealth() {
    try {
        const resp = await fetch(`${API_BASE}/system-health`);
        const data = await resp.json();
        if (resp.ok) {
            if (systemStatusText) systemStatusText.textContent = "Ready to check";
            if (sidebarStatusDot) sidebarStatusDot.style.backgroundColor = "#66c7a0";
            document.getElementById("sysBackendStatus").textContent = "Connected (Port 8000)";
            document.getElementById("sysModelStatus").textContent = `Active (${data.model_path})`;
            document.getElementById("sysPyavStatus").textContent = `Active (v${data.pyav_version})`;
            document.getElementById("sysDbStatus").textContent = `Active (${data.database_records} saved analyses)`;
            document.getElementById("sysCodecsList").textContent = data.supported_codecs.join(", ").toUpperCase();

            // Phase 5: Fetch vault encryption status
            try {
                const vaultResp = await fetch(`${API_BASE}/vault/status`);
                if (vaultResp.ok) {
                    const v = await vaultResp.json();
                    const el = document.getElementById("sysVaultStatus");
                    if (el) el.textContent = `Active: ${v.algorithm} (${v.total_encrypted_artifacts} encrypted files, ${v.key_source})`;
                }
            } catch {}
        }
    } catch {
        if (systemStatusText) systemStatusText.textContent = "Server offline";
        if (sidebarStatusDot) sidebarStatusDot.style.backgroundColor = "#ef4444";
        document.getElementById("sysBackendStatus").textContent = "Offline (Please start FastAPI)";
    }
}

function debounce(func, wait) {
    let timeout;
    return function(...args) {
        clearTimeout(timeout);
        timeout = setTimeout(() => func.apply(this, args), wait);
    };
}

// Initial check on load
checkSystemHealth();
setInterval(checkSystemHealth, 30000);

// =============================================================
// PHASE 2: AUTHENTICATION, PATIENT PORTAL & DOCTOR DASHBOARD
// =============================================================

// -------------------------------------------------------------
// A. Authentication UI State & Modal Handlers
// -------------------------------------------------------------
const userStatusText = document.getElementById("userStatusText");
const openAuthModalBtn = document.getElementById("openAuthModalBtn");
const logoutBtn = document.getElementById("logoutBtn");
const authModal = document.getElementById("authModal");
const closeAuthModalBtn = document.getElementById("closeAuthModalBtn");
const authTabLoginBtn = document.getElementById("authTabLoginBtn");
const authTabRegisterBtn = document.getElementById("authTabRegisterBtn");
const loginForm = document.getElementById("loginForm");
const registerForm = document.getElementById("registerForm");
const authMsgBanner = document.getElementById("authMsgBanner");
const roleOptionPatient = document.getElementById("roleOptionPatient");
const roleOptionDoctor = document.getElementById("roleOptionDoctor");
const patientExtraFields = document.getElementById("patientExtraFields");
const doctorExtraFields = document.getElementById("doctorExtraFields");
let selectedRegisterRole = "patient";

function showAuthMessage(msg, isError = true) {
    if (!authMsgBanner) return;
    authMsgBanner.textContent = msg;
    authMsgBanner.className = `auth-msg-banner ${isError ? "error" : "success"}`;
    authMsgBanner.classList.remove("hidden");
}

function clearAuthMessage() {
    if (!authMsgBanner) return;
    authMsgBanner.textContent = "";
    authMsgBanner.className = "auth-msg-banner hidden";
}

function updateAuthUI() {
    if (authToken && authUser) {
        const prefix = authUser.role === "doctor" ? "Dr. " : "";
        const displayName = authUser.profile?.full_name || authUser.username;
        const idBadge = authUser.role === "patient" ? (authUser.patient_id || "") : (authUser.doctor_id || "");
        if (userStatusText) {
            userStatusText.textContent = `${prefix}${displayName} (${idBadge || authUser.role})`;
        }
        if (openAuthModalBtn) openAuthModalBtn.classList.add("hidden");
        if (logoutBtn) logoutBtn.classList.remove("hidden");
    } else {
        if (userStatusText) userStatusText.textContent = "Guest Mode";
        if (openAuthModalBtn) openAuthModalBtn.classList.remove("hidden");
        if (logoutBtn) logoutBtn.classList.add("hidden");
    }
}

openAuthModalBtn?.addEventListener("click", () => {
    clearAuthMessage();
    authModal?.classList.remove("hidden");
});

closeAuthModalBtn?.addEventListener("click", () => {
    authModal?.classList.add("hidden");
});

authModal?.addEventListener("click", (e) => {
    if (e.target === authModal) {
        authModal.classList.add("hidden");
    }
});

authTabLoginBtn?.addEventListener("click", () => {
    authTabLoginBtn.classList.add("active");
    authTabRegisterBtn.classList.remove("active");
    loginForm?.classList.remove("hidden");
    registerForm?.classList.add("hidden");
    clearAuthMessage();
});

authTabRegisterBtn?.addEventListener("click", () => {
    authTabRegisterBtn.classList.add("active");
    authTabLoginBtn.classList.remove("active");
    registerForm?.classList.remove("hidden");
    loginForm?.classList.add("hidden");
    clearAuthMessage();
});

roleOptionPatient?.addEventListener("click", () => {
    selectedRegisterRole = "patient";
    roleOptionPatient.classList.add("active");
    roleOptionDoctor.classList.remove("active");
    patientExtraFields?.classList.remove("hidden");
    doctorExtraFields?.classList.add("hidden");
});

roleOptionDoctor?.addEventListener("click", () => {
    selectedRegisterRole = "doctor";
    roleOptionDoctor.classList.add("active");
    roleOptionPatient.classList.remove("active");
    doctorExtraFields?.classList.remove("hidden");
    patientExtraFields?.classList.add("hidden");
});

loginForm?.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearAuthMessage();
    const username = document.getElementById("loginUsername")?.value;
    const password = document.getElementById("loginPassword")?.value;

    try {
        const resp = await fetch(`${API_BASE}/auth/login`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ username, password })
        });
        const data = await resp.json();
        if (!resp.ok) {
            throw new Error(data.detail || "Login failed.");
        }

        authToken = data.access_token;
        authUser = data.user;
        localStorage.setItem("voicecheck_token", authToken);
        localStorage.setItem("voicecheck_user", JSON.stringify(authUser));

        updateAuthUI();
        showAuthMessage(`Signed in successfully as ${authUser.username}!`, false);
        setTimeout(() => {
            authModal?.classList.add("hidden");
            if (authUser.role === "patient") {
                switchTab("patient");
            } else if (authUser.role === "doctor") {
                switchTab("doctor");
            }
        }, 1000);
    } catch (err) {
        showAuthMessage(err.message || "Failed to sign in.");
    }
});

registerForm?.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearAuthMessage();

    const username = document.getElementById("regUsername")?.value;
    const email = document.getElementById("regEmail")?.value;
    const password = document.getElementById("regPassword")?.value;
    const fullName = document.getElementById("regFullName")?.value;

    const payload = {
        username,
        email,
        password,
        role: selectedRegisterRole,
        full_name: fullName
    };

    if (selectedRegisterRole === "patient") {
        payload.dob = document.getElementById("regDob")?.value || "";
        payload.emergency_contact = document.getElementById("regEmergency")?.value || "";
    } else {
        payload.license_number = document.getElementById("regLicense")?.value || "";
        payload.specialization = document.getElementById("regSpecialization")?.value || "";
        payload.hospital_clinic = document.getElementById("regHospital")?.value || "";
    }

    try {
        const resp = await fetch(`${API_BASE}/auth/register`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        const data = await resp.json();
        if (!resp.ok) {
            throw new Error(data.detail || "Registration failed.");
        }

        authToken = data.access_token;
        authUser = data.user;
        localStorage.setItem("voicecheck_token", authToken);
        localStorage.setItem("voicecheck_user", JSON.stringify(authUser));

        updateAuthUI();
        showAuthMessage(`Account created successfully! Welcome, ${fullName}.`, false);
        setTimeout(() => {
            authModal?.classList.add("hidden");
            if (authUser.role === "patient") {
                switchTab("patient");
            } else if (authUser.role === "doctor") {
                switchTab("doctor");
            }
        }, 1200);
    } catch (err) {
        showAuthMessage(err.message || "Failed to register.");
    }
});

logoutBtn?.addEventListener("click", () => {
    authToken = null;
    authUser = null;
    localStorage.removeItem("voicecheck_token");
    localStorage.removeItem("voicecheck_user");
    updateAuthUI();
    switchTab("home");
    alert("You have been signed out.");
});

// -------------------------------------------------------------
// B. Patient Portal Implementation
// -------------------------------------------------------------
async function loadPatientPortal() {
    if (!authToken || !authUser || authUser.role !== "patient") {
        const banner = document.getElementById("patientProfileDetails");
        if (banner) {
            banner.innerHTML = `
                <div style="background: rgba(239,68,68,0.15); border: 1px solid rgba(239,68,68,0.3); padding: 14px; border-radius: 8px; color: #fca5a5;">
                    🔒 <strong>Patient Sign-In Required:</strong> Please log in or create a patient account to view your profile, manage doctor permissions, and access personal screening history.
                    <div style="margin-top: 10px;">
                        <button type="button" class="btn-auth-action" onclick="document.getElementById('openAuthModalBtn')?.click()">Log In / Register Now</button>
                    </div>
                </div>
            `;
        }
        return;
    }

    // 1. Fetch & display profile
    try {
        const profResp = await fetch(`${API_BASE}/patient/profile`, { headers: getAuthHeaders() });
        if (profResp.ok) {
            const profData = await profResp.json();
            const p = profData.profile;
            document.getElementById("patientDisplayName").textContent = p.full_name || authUser.username;
            document.getElementById("patientDisplayId").textContent = p.patient_id;
            document.getElementById("patientProfileDetails").innerHTML = `
                <div><strong>DOB:</strong> ${p.dob || "Not specified"} &bull; <strong>Gender:</strong> ${p.gender || "Unspecified"} &bull; <strong>Emergency:</strong> ${p.emergency_contact || "None"}</div>
                <div style="margin-top: 4px;"><strong>Clinical / Medical Notes:</strong> ${p.medical_notes || "None entered."}</div>
            `;
        }
    } catch (e) {
        console.warn("Could not load patient profile:", e);
    }

    // 2. Fetch & display access grants
    try {
        const grantsResp = await fetch(`${API_BASE}/patient/access-grants`, { headers: getAuthHeaders() });
        const grantsBody = document.getElementById("patientGrantsTableBody");
        if (grantsResp.ok && grantsBody) {
            const data = await grantsResp.json();
            const grants = data.grants || [];
            if (!grants.length) {
                grantsBody.innerHTML = `<tr><td colspan="6" class="text-center">No doctor permissions granted yet. Choose a doctor below to share your screening reports.</td></tr>`;
            } else {
                grantsBody.innerHTML = grants.map(g => {
                    const isGranted = (g.status === "granted");
                    const statusClass = isGranted ? "granted" : "revoked";
                    const dateStr = g.granted_at ? g.granted_at.replace("T", " ").substring(0, 16) : "—";
                    const actionBtn = isGranted
                        ? `<button type="button" class="btn-portal-small revoke" onclick="revokeDoctorPermission('${g.doctor_id}')">Revoke Access</button>`
                        : `<span style="color: #94a3b8; font-size: 0.8rem;">Revoked</span>`;

                    return `<tr>
                        <td><strong>Dr. ${g.doctor_name || "Doctor"}</strong></td>
                        <td><code>${g.doctor_id}</code></td>
                        <td>${g.specialization || "Neurology"}</td>
                        <td>${dateStr}</td>
                        <td><span class="portal-status-pill ${statusClass}">${g.status.toUpperCase()}</span></td>
                        <td>${actionBtn}</td>
                    </tr>`;
                }).join("");
            }
        }
    } catch (e) {
        console.warn("Could not load access grants:", e);
    }

    // 3. Fetch verified doctors for dropdown
    try {
        const docResp = await fetch(`${API_BASE}/patient/doctors`, { headers: getAuthHeaders() });
        const selectDoc = document.getElementById("selectDoctorToGrant");
        if (docResp.ok && selectDoc) {
            const docData = await docResp.json();
            const docs = docData.doctors || [];
            if (!docs.length) {
                selectDoc.innerHTML = `<option value="">No verified doctors currently registered</option>`;
            } else {
                selectDoc.innerHTML = `<option value="">-- Choose a Verified Doctor --</option>` +
                    docs.map(d => `<option value="${d.doctor_id}">Dr. ${d.full_name} (${d.specialization}) - ${d.doctor_id}</option>`).join("");
            }
        }
    } catch (e) {
        console.warn("Could not load doctors list:", e);
    }

    // 4. Fetch personal screening history
    try {
        const histResp = await fetch(`${API_BASE}/history`, { headers: getAuthHeaders() });
        const histBody = document.getElementById("patientHistoryTableBody");
        if (histResp.ok && histBody) {
            const data = await histResp.json();
            const items = data.analyses || [];
            if (!items.length) {
                histBody.innerHTML = `<tr><td colspan="6" class="text-center">No personal screenings on record yet. Complete a speech screening above to save results.</td></tr>`;
            } else {
                histBody.innerHTML = items.map(item => {
                    const isTyp = (item.prediction === "CN");
                    const dateStr = item.created_at ? item.created_at.replace("T", " ").substring(0, 16) : "—";
                    const badgeCls = isTyp ? "badge-cn" : "badge-ad";
                    const resTxt = isTyp ? "Typical Voice Pattern" : "Cognitive Changes Pattern";

                    return `<tr>
                        <td>${dateStr}</td>
                        <td><b>${item.passage_task || "General Speech"}</b></td>
                        <td>${item.device_type || "Unspecified"} (${item.environment || "Unspecified"})</td>
                        <td><span class="badge ${badgeCls}">${resTxt}</span></td>
                        <td>${item.quality_status || "Good"}</td>
                        <td>
                            <a href="${API_BASE}/history/${item.id}/report" target="_blank" class="btn-portal-small view">
                                Download PDF
                            </a>
                        </td>
                    </tr>`;
                }).join("");
            }
        }
    } catch (e) {
        console.warn("Could not load patient history:", e);
    }

    // 5. Fetch cryptographic audit trail (Phase 4)
    loadPatientAuditTrail();
}

document.getElementById("submitGrantAccessBtn")?.addEventListener("click", async () => {
    const doctorId = document.getElementById("selectDoctorToGrant")?.value;
    const notes = document.getElementById("grantConsentNotes")?.value || "";
    const msgSpan = document.getElementById("grantStatusMessage");

    if (!doctorId) {
        if (msgSpan) {
            msgSpan.style.color = "#f87171";
            msgSpan.textContent = "Please select a doctor to grant consent.";
        }
        return;
    }

    try {
        const resp = await fetch(`${API_BASE}/patient/access-grants`, {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                ...getAuthHeaders()
            },
            body: JSON.stringify({ doctor_id: doctorId, notes })
        });
        const data = await resp.json();
        if (resp.ok) {
            if (msgSpan) {
                msgSpan.style.color = "#4ade80";
                msgSpan.textContent = data.message || "Access granted!";
            }
            loadPatientPortal();
        } else {
            if (msgSpan) {
                msgSpan.style.color = "#f87171";
                msgSpan.textContent = data.detail || "Could not grant access.";
            }
        }
    } catch (err) {
        if (msgSpan) {
            msgSpan.style.color = "#f87171";
            msgSpan.textContent = "Request failed.";
        }
    }
});

async function revokeDoctorPermission(doctorId) {
    if (!confirm(`Are you sure you want to revoke screening access for doctor ${doctorId}?`)) return;
    try {
        const resp = await fetch(`${API_BASE}/patient/access-grants/${doctorId}`, {
            method: "DELETE",
            headers: getAuthHeaders()
        });
        if (resp.ok) {
            loadPatientPortal();
        } else {
            alert("Could not revoke access.");
        }
    } catch {
        alert("Request failed.");
    }
}
window.revokeDoctorPermission = revokeDoctorPermission;

// -------------------------------------------------------------
// C. Doctor Dashboard Implementation
// -------------------------------------------------------------
async function loadDoctorDashboard() {
    if (!authToken || !authUser || authUser.role !== "doctor") {
        const banner = document.getElementById("doctorProfileDetails");
        if (banner) {
            banner.innerHTML = `
                <div style="background: rgba(239,68,68,0.15); border: 1px solid rgba(239,68,68,0.3); padding: 14px; border-radius: 8px; color: #fca5a5;">
                    🔒 <strong>Doctor Sign-In Required:</strong> Please log in or register a doctor account to access the clinician workspace and view authorized patient speech screenings.
                    <div style="margin-top: 10px;">
                        <button type="button" class="btn-auth-action" onclick="document.getElementById('openAuthModalBtn')?.click()">Log In as Doctor</button>
                    </div>
                </div>
            `;
        }
        return;
    }

    // 1. Fetch & display Doctor profile
    try {
        const profResp = await fetch(`${API_BASE}/doctor/profile`, { headers: getAuthHeaders() });
        if (profResp.ok) {
            const data = await profResp.json();
            const d = data.profile;
            document.getElementById("doctorDisplayName").textContent = `Dr. ${d.full_name || authUser.username}`;
            document.getElementById("doctorDisplayId").textContent = d.doctor_id;
            document.getElementById("doctorProfileDetails").innerHTML = `
                <div><strong>Medical License:</strong> ${d.license_number || "Verified"} &bull; <strong>Specialization:</strong> ${d.specialization || "Neurology"}</div>
                <div style="margin-top: 4px;"><strong>Hospital / Clinic:</strong> ${d.hospital_clinic || "University Clinical Center"}</div>
            `;
        }
    } catch (e) {
        console.warn("Could not load doctor profile:", e);
    }

    // 2. Fetch authorized patients
    try {
        const patResp = await fetch(`${API_BASE}/doctor/patients`, { headers: getAuthHeaders() });
        const patBody = document.getElementById("doctorPatientsTableBody");
        if (patResp.ok && patBody) {
            const data = await patResp.json();
            const patients = data.patients || [];
            if (!patients.length) {
                patBody.innerHTML = `<tr><td colspan="6" class="text-center">No patients have granted consent to your doctor account yet. Patients can grant consent from their portal using your ID: <code>${authUser.doctor_id}</code>.</td></tr>`;
            } else {
                patBody.innerHTML = patients.map(p => {
                    const grantedDate = p.granted_at ? p.granted_at.replace("T", " ").substring(0, 10) : "—";
                    return `<tr>
                        <td><code>${p.patient_id}</code></td>
                        <td><strong>${p.full_name}</strong></td>
                        <td>${p.dob || "—"}</td>
                        <td>${p.total_screenings || 0}</td>
                        <td>${grantedDate}</td>
                        <td>
                            <button type="button" class="btn-portal-small view" onclick="inspectDoctorPatient('${p.patient_id}', '${p.full_name.replace(/'/g, "\\'")}')">
                                Review Screenings &rarr;
                            </button>
                        </td>
                    </tr>`;
                }).join("");
            }
        }
    } catch (e) {
        console.warn("Could not load doctor patients:", e);
    }

    // 3. Fetch clinician cryptographic access log (Phase 4)
    loadDoctorAuditTrail();
}

async function inspectDoctorPatient(patientId, patientName) {
    const section = document.getElementById("doctorPatientReviewSection");
    const title = document.getElementById("doctorSelectedPatientTitle");
    const tableBody = document.getElementById("doctorPatientScreeningsTableBody");

    if (!section || !tableBody) return;
    section.classList.remove("hidden");
    title.innerHTML = `Screenings for ${patientName} (<code>${patientId}</code>) <button type="button" class="btn-portal-small view" style="margin-left: 12px; font-size: 0.82rem;" onclick="openDoctorPatientCompare('${patientId}')">&#x1F4CA; Compare Longitudinal Trends &rarr;</button>`;
    tableBody.innerHTML = `<tr><td colspan="6" class="text-center">Loading patient screenings...</td></tr>`;

    try {
        const resp = await fetch(`${API_BASE}/doctor/patients/${patientId}/analyses`, {
            headers: getAuthHeaders()
        });
        if (!resp.ok) {
            throw new Error("Could not retrieve patient records.");
        }
        const data = await resp.json();
        const analyses = data.analyses || [];

        if (!analyses.length) {
            tableBody.innerHTML = `<tr><td colspan="6" class="text-center">No screenings recorded for this patient yet.</td></tr>`;
            return;
        }

        tableBody.innerHTML = analyses.map(item => {
            const isTyp = (item.prediction === "CN");
            const badgeCls = isTyp ? "badge-cn" : "badge-ad";
            const resTxt = isTyp ? "Typical Voice Pattern" : "Cognitive Changes Pattern";
            const dateStr = item.created_at ? item.created_at.replace("T", " ").substring(0, 16) : "—";

            return `<tr>
                <td>${dateStr}</td>
                <td><b>${item.passage_task || "General Reading"}</b></td>
                <td>${item.device_type || "Unspecified"} (${item.environment || "Unspecified"})</td>
                <td><span class="badge ${badgeCls}">${resTxt}</span></td>
                <td>${item.quality_status || "Good"}</td>
                <td>
                    <button type="button" class="btn-portal-small view" onclick="downloadAuthorizedReport('${patientId}', ${item.id})">
                        Download Clinical PDF
                    </button>
                </td>
            </tr>`;
        }).join("");

        section.scrollIntoView({ behavior: "smooth" });
    } catch (err) {
        tableBody.innerHTML = `<tr><td colspan="6" class="text-center" style="color: #f87171;">Failed to load patient records: ${err.message}</td></tr>`;
    }
}
window.inspectDoctorPatient = inspectDoctorPatient;

async function downloadAuthorizedReport(patientId, analysisId) {
    try {
        const resp = await fetch(`${API_BASE}/doctor/patients/${patientId}/analyses/${analysisId}/report`, {
            headers: getAuthHeaders()
        });
        if (!resp.ok) {
            alert("Could not download report: Access forbidden or expired.");
            return;
        }
        const blob = await resp.blob();
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = `Patient_${patientId}_Analysis_${analysisId}.pdf`;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        window.URL.revokeObjectURL(url);
    } catch {
        alert("Failed to download PDF report.");
    }
}
window.downloadAuthorizedReport = downloadAuthorizedReport;

// Initialize Auth state on page load
updateAuthUI();

