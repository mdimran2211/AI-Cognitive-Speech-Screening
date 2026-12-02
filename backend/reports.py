import os
import tempfile
os.environ.setdefault("MPLCONFIGDIR", tempfile.gettempdir())
import io
from datetime import datetime
from typing import Dict, Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image, KeepTogether, HRFlowable
)
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle


def generate_pdf_report(analysis: Dict[str, Any]) -> bytes:
    """
    Generates a complete, professional downloadable PDF report using reportlab.
    Includes analysis metadata, screening result, AI scores, acoustic biomarkers,
    linguistic metrics (if available), speech visuals chart, and health cautions.
    """
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=36,
        leftMargin=36,
        topMargin=36,
        bottomMargin=36
    )

    styles = getSampleStyleSheet()

    # Custom styles
    title_style = ParagraphStyle(
        "DocTitle",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=18,
        leading=22,
        textColor=colors.HexColor("#102a45")
    )

    subtitle_style = ParagraphStyle(
        "DocSubtitle",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9.5,
        leading=13,
        textColor=colors.HexColor("#556980")
    )

    h2_style = ParagraphStyle(
        "SectionHeading",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=12,
        leading=16,
        textColor=colors.HexColor("#1b395a"),
        spaceBefore=8,
        spaceAfter=5
    )

    body_style = ParagraphStyle(
        "BodyDark",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=13,
        textColor=colors.HexColor("#223344")
    )

    caution_style = ParagraphStyle(
        "CautionText",
        parent=styles["Normal"],
        fontName="Helvetica-Oblique",
        fontSize=8.5,
        leading=12,
        textColor=colors.HexColor("#8a3800")
    )

    elements = []

    # 1. Header Banner
    elements.append(Paragraph("Voice Check &mdash; Screening Summary Report", title_style))
    elements.append(Paragraph(
        "AI-Based Speech Pattern Exploration &bull; Research Prototype &bull; Not a Medical Diagnosis",
        subtitle_style
    ))
    elements.append(Spacer(1, 8))
    elements.append(HRFlowable(width="100%", thickness=1.5, color=colors.HexColor("#2b5278"), spaceAfter=10))

    # 2. Recording Metadata Table
    pred = str(analysis.get("prediction", "")).upper()
    is_typical = (pred == "CN")
    duration = float(analysis.get("duration_seconds", 0.0))
    created_at = analysis.get("created_at", datetime.now().isoformat())
    filename = analysis.get("filename", "audio_recording")
    cn_score = float(analysis.get("cn_score", 0.0))
    ad_score = float(analysis.get("ad_score", 0.0))

    meta_data = [
        [
            Paragraph("<b>File Checked:</b>", body_style),
            Paragraph(str(filename), body_style),
            Paragraph("<b>Recording Length:</b>", body_style),
            Paragraph(f"{duration:.1f} seconds", body_style),
        ],
        [
            Paragraph("<b>Date & Time:</b>", body_style),
            Paragraph(str(created_at).replace("T", " ")[:19], body_style),
            Paragraph("<b>Audio Quality:</b>", body_style),
            Paragraph(str(analysis.get("quality_status", "Clear")), body_style),
        ],
        [
            Paragraph("<b>Recording Device:</b>", body_style),
            Paragraph(str(analysis.get("device_type", "Unspecified")), body_style),
            Paragraph("<b>Environment:</b>", body_style),
            Paragraph(str(analysis.get("environment", "Unspecified")), body_style),
        ],
        [
            Paragraph("<b>Speech Task:</b>", body_style),
            Paragraph(str(analysis.get("passage_task", "Unspecified")), body_style),
            Paragraph("<b>Patient ID:</b>", body_style),
            Paragraph(str(analysis.get("patient_id") or "Unassigned / Legacy"), body_style),
        ]
    ]

    meta_table = Table(meta_data, colWidths=[90, 180, 110, 160])
    meta_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f0f4f8")),
        ("PADDING", (0, 0), (-1, -1), 5),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.5, colors.HexColor("#d0dbe5")),
    ]))
    elements.append(meta_table)
    elements.append(Spacer(1, 10))

    # 3. Screening Result Banner
    result_title = "Patterns Similar to Typical Voice Samples" if is_typical else "Patterns Similar to Voice Samples with Cognitive Changes"
    result_bg = colors.HexColor("#eef7f2") if is_typical else colors.HexColor("#fff8ee")
    result_border = colors.HexColor("#389e6e") if is_typical else colors.HexColor("#d9822b")

    result_box = [
        [Paragraph(f"<b>Screening Result:</b> {result_title}", ParagraphStyle(
            "ResTitle", fontName="Helvetica-Bold", fontSize=12, leading=16,
            textColor=colors.HexColor("#1b5e3b") if is_typical else colors.HexColor("#8a4700")
        ))],
        [Paragraph(
            "The AI model examined acoustic patterns (pitch variation, pauses, steadiness, and sound features) and compared them with research study recordings.",
            body_style
        )]
    ]
    res_table = Table(result_box, colWidths=[540])
    res_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), result_bg),
        ("BOX", (0, 0), (-1, -1), 1.5, result_border),
        ("PADDING", (0, 0), (-1, -1), 7),
    ]))
    elements.append(res_table)
    elements.append(Spacer(1, 10))

    # 4. AI Result Scores Table
    elements.append(Paragraph("AI Result Scores", h2_style))
    score_data = [
        [Paragraph("<b>Study Group Pattern</b>", body_style), Paragraph("<b>Similarity Score</b>", body_style), Paragraph("<b>Explanation</b>", body_style)],
        [
            Paragraph("Typical voice pattern", body_style),
            Paragraph(f"<b>{cn_score * 100:.1f}%</b>", body_style),
            Paragraph("Resemblance to speech samples from participants with typical cognitive health.", body_style)
        ],
        [
            Paragraph("Pattern with cognitive changes", body_style),
            Paragraph(f"<b>{ad_score * 100:.1f}%</b>", body_style),
            Paragraph("Resemblance to speech samples from participants with memory or thinking changes.", body_style)
        ],
    ]
    score_table = Table(score_data, colWidths=[150, 95, 295])
    score_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2b4a6f")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#d0dbe5")),
        ("PADDING", (0, 0), (-1, -1), 5),
    ]))
    elements.append(score_table)
    elements.append(Spacer(1, 10))

    # 5. Acoustic Biomarkers & Voice Details
    features = analysis.get("features", {})
    if features:
        elements.append(Paragraph("Voice Details &amp; Acoustic Biomarkers", h2_style))

        def _fmt(val, dec=1, suffix=""):
            if val is None or str(val) == "":
                return "&mdash;"
            try:
                num = float(val)
                return f"{num:.{dec}f}{suffix}"
            except (ValueError, TypeError):
                return str(val)

        f0_min = _fmt(features.get("f0_min"), 0, " Hz")
        f0_max = _fmt(features.get("f0_max"), 0, " Hz")

        jit = features.get("jitter_local")
        jitter_str = "&mdash;"
        if jit is not None:
            try:
                j_val = float(jit)
                jitter_str = "&lt;0.01%" if j_val == 0 else f"{j_val * 100:.2f}%"
            except (ValueError, TypeError):
                jitter_str = str(jit)

        shim = features.get("shimmer_local")
        shimmer_str = "&mdash;"
        if shim is not None:
            try:
                shimmer_str = f"{float(shim) * 100:.2f}%"
            except (ValueError, TypeError):
                shimmer_str = str(shim)

        hnr = _fmt(features.get("hnr_mean"), 1, " dB")
        pause_cnt = str(features.get("pause_count", "&mdash;"))
        pause_dur = _fmt(features.get("pause_duration_mean"), 2, "s")
        pause_pct = _fmt((float(features["pause_ratio"]) * 100) if "pause_ratio" in features else None, 1, "%")
        voiced_ratio = _fmt(features.get("voiced_unvoiced_ratio"), 2)

        bio_data = [
            [
                Paragraph("<b>Biomarker</b>", body_style),
                Paragraph("<b>Measured</b>", body_style),
                Paragraph("<b>Biomarker</b>", body_style),
                Paragraph("<b>Measured</b>", body_style),
            ],
            [
                Paragraph("Pitch Low (F0 Min)", body_style),
                Paragraph(f0_min, body_style),
                Paragraph("Pitch High (F0 Max)", body_style),
                Paragraph(f0_max, body_style),
            ],
            [
                Paragraph("Pitch Steadiness (Jitter)", body_style),
                Paragraph(jitter_str, body_style),
                Paragraph("Loudness Steadiness (Shimmer)", body_style),
                Paragraph(shimmer_str, body_style),
            ],
            [
                Paragraph("Voice Clarity (HNR)", body_style),
                Paragraph(hnr, body_style),
                Paragraph("Voiced / Unvoiced Ratio", body_style),
                Paragraph(voiced_ratio, body_style),
            ],
            [
                Paragraph("Audible Pauses", body_style),
                Paragraph(pause_cnt, body_style),
                Paragraph("Average Pause Length", body_style),
                Paragraph(f"{pause_dur} ({pause_pct} of audio)", body_style),
            ]
        ]

        bio_table = Table(bio_data, colWidths=[150, 120, 150, 120])
        bio_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#37557a")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#d0dbe5")),
            ("PADDING", (0, 0), (-1, -1), 4.5),
        ]))
        elements.append(bio_table)
        elements.append(Spacer(1, 10))

    # 6. Linguistic & Spoken Words Analysis (if present)
    ling = features.get("_linguistic") or analysis.get("linguistic_features")
    stt = features.get("_transcription") or analysis.get("transcription")
    if ling and isinstance(ling, dict) and ling.get("total_words", 0) > 0:
        elements.append(Paragraph("Words Spoken &amp; Speech Rhythm", h2_style))
        transcript_text = stt.get("transcript", "") if isinstance(stt, dict) else ""
        if transcript_text:
            elements.append(Paragraph(f"<b>Recognized Words:</b> &ldquo;{transcript_text}&rdquo;", body_style))
            elements.append(Spacer(1, 4))

        ling_data = [
            [
                Paragraph("<b>Total Words Spoken</b>", body_style),
                Paragraph(str(ling.get("total_words", "&mdash;")), body_style),
                Paragraph("<b>Vocabulary Variety (TTR)</b>", body_style),
                Paragraph(f"{ling.get('type_token_ratio', 0):.3f}", body_style),
            ],
            [
                Paragraph("<b>Filler Word Ratio</b>", body_style),
                Paragraph(f"{ling.get('filler_ratio', 0) * 100:.1f}%", body_style),
                Paragraph("<b>Speaking Speed</b>", body_style),
                Paragraph(f"{ling.get('speaking_rate_wpm', 0):.0f} WPM", body_style),
            ]
        ]
        ling_table = Table(ling_data, colWidths=[150, 120, 150, 120])
        ling_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f4f9f5")),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cce5d4")),
            ("PADDING", (0, 0), (-1, -1), 4),
        ]))
        elements.append(ling_table)
        elements.append(Spacer(1, 10))

    # 7. Speech Visuals Chart (rendered via matplotlib into PNG)
    visuals = analysis.get("speech_visuals", {})
    waveform = visuals.get("waveform", [])
    pitch_contour = visuals.get("pitch_contour", [])

    if waveform or pitch_contour:
        try:
            fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(7.2, 2.2), dpi=150)
            fig.patch.set_facecolor("#f8fafc")

            if waveform:
                ax1.plot(waveform, color="#2f69b3", lw=1.1)
                ax1.fill_between(range(len(waveform)), waveform, color="#8bbcff", alpha=0.3)
                ax1.set_title("Voice Energy Envelope (Waveform)", fontsize=7.5, color="#1e293b", pad=2)
                ax1.set_ylim(0, 1.05)
                ax1.tick_params(labelsize=6)
                ax1.set_facecolor("#ffffff")

            if pitch_contour:
                valid_pitch = [p if p > 0 else np.nan for p in pitch_contour]
                ax2.plot(valid_pitch, color="#059669", lw=1.3, marker="o", markersize=1.8)
                ax2.set_title("Pitch Variation Contour (Hz)", fontsize=7.5, color="#1e293b", pad=2)
                ax2.set_ylim(50, 350)
                ax2.tick_params(labelsize=6)
                ax2.set_facecolor("#ffffff")

            plt.tight_layout()
            img_buf = io.BytesIO()
            plt.savefig(img_buf, format="png", bbox_inches="tight")
            plt.close(fig)
            img_buf.seek(0)

            chart_img = Image(img_buf, width=540, height=165)
            elements.append(Paragraph("Speech Visuals (Recorded Acoustic Data)", h2_style))
            elements.append(chart_img)
            elements.append(Spacer(1, 8))
        except Exception:
            pass

    # 8. Important Health Caution
    caution_content = [
        [Paragraph("<b>IMPORTANT HEALTH NOTICE &amp; LIMITATIONS</b>", ParagraphStyle(
            "CautionH", fontName="Helvetica-Bold", fontSize=8.5, textColor=colors.HexColor("#8a3800")
        ))],
        [Paragraph(
            "AI-generated screening results are intended for clinical decision support and research purposes. "
            "They are not a medical diagnosis. Final interpretation and diagnosis must be performed by a qualified healthcare professional. "
            "Everyday factors such as microphone quality, fatigue, background noise, or emotional state can influence voice features.",
            caution_style
        )]
    ]
    caution_table = Table(caution_content, colWidths=[540])
    caution_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fff9f2")),
        ("BOX", (0, 0), (-1, -1), 1, colors.HexColor("#f0b875")),
        ("PADDING", (0, 0), (-1, -1), 6),
    ]))
    elements.append(caution_table)

    doc.build(elements)
    return buffer.getvalue()


def generate_comparison_pdf_report(comparison_data: Dict[str, Any], patient_profile: Dict[str, Any] = None) -> bytes:
    """
    Generate a downloadable longitudinal speech screening comparison PDF report.
    Summarizes selected sessions, condition variance warnings, metric deltas, and medical safety disclaimers.
    """
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=36,
        leftMargin=36,
        topMargin=36,
        bottomMargin=36
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "CompTitle", parent=styles["Heading1"], fontName="Helvetica-Bold",
        fontSize=17, leading=21, textColor=colors.HexColor("#102a45")
    )
    subtitle_style = ParagraphStyle(
        "CompSub", parent=styles["Normal"], fontName="Helvetica",
        fontSize=9.5, leading=13, textColor=colors.HexColor("#556980")
    )
    h2_style = ParagraphStyle(
        "CompH2", parent=styles["Heading2"], fontName="Helvetica-Bold",
        fontSize=11.5, leading=15, textColor=colors.HexColor("#1b395a"),
        spaceBefore=8, spaceAfter=5
    )
    body_style = ParagraphStyle(
        "CompBody", parent=styles["Normal"], fontName="Helvetica",
        fontSize=8.5, leading=12, textColor=colors.HexColor("#223344")
    )
    caution_style = ParagraphStyle(
        "CompCaution", parent=styles["Normal"], fontName="Helvetica-Oblique",
        fontSize=8.5, leading=12, textColor=colors.HexColor("#8a3800")
    )

    elements = []
    elements.append(Paragraph("VoiceCheck &mdash; Longitudinal Comparison Report", title_style))
    elements.append(Paragraph(
        "Sequential Acoustic &amp; Linguistic Comparison &bull; Clinical Decision Support &bull; Not a Medical Diagnosis",
        subtitle_style
    ))
    elements.append(Spacer(1, 8))
    elements.append(HRFlowable(width="100%", thickness=1.5, color=colors.HexColor("#2b5278"), spaceAfter=10))

    patient_id = comparison_data.get("patient_id", "Unknown")
    pat_name = (patient_profile or {}).get("full_name") or "Patient"
    sessions = comparison_data.get("sessions", [])
    comparisons = comparison_data.get("comparisons", [])

    info_data = [
        [
            Paragraph("<b>Patient ID:</b>", body_style),
            Paragraph(str(patient_id), body_style),
            Paragraph("<b>Patient Name:</b>", body_style),
            Paragraph(str(pat_name), body_style),
        ],
        [
            Paragraph("<b>Sessions Compared:</b>", body_style),
            Paragraph(str(len(sessions)), body_style),
            Paragraph("<b>Generated On:</b>", body_style),
            Paragraph(datetime.now().strftime("%Y-%m-%d %H:%M"), body_style),
        ]
    ]
    info_table = Table(info_data, colWidths=[105, 165, 105, 165])
    info_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f0f4f8")),
        ("PADDING", (0, 0), (-1, -1), 5),
        ("LINEBELOW", (0, 0), (-1, -1), 0.5, colors.HexColor("#d0dbe5")),
    ]))
    elements.append(info_table)
    elements.append(Spacer(1, 10))

    # Selected Sessions Summary Table
    elements.append(Paragraph("Selected Screening Sessions", h2_style))
    sess_rows = [[
        Paragraph("<b>Session</b>", body_style),
        Paragraph("<b>Date</b>", body_style),
        Paragraph("<b>Task</b>", body_style),
        Paragraph("<b>Device &amp; Env</b>", body_style),
        Paragraph("<b>AI Pattern</b>", body_style),
    ]]
    for s in sessions:
        pred_lbl = "Typical Voice Pattern" if s.get("prediction") == "CN" else "Cognitive Change Pattern"
        date_str = str(s.get("created_at", "")).replace("T", " ")[:16]
        cond_str = f"{s.get('device_type', 'Unspecified')} / {s.get('environment', 'Unspecified')}"
        sess_rows.append([
            Paragraph(f"#{s.get('id')}", body_style),
            Paragraph(date_str, body_style),
            Paragraph(str(s.get("passage_task", "Unspecified")), body_style),
            Paragraph(cond_str, body_style),
            Paragraph(pred_lbl, body_style),
        ])
    sess_table = Table(sess_rows, colWidths=[55, 95, 120, 145, 125])
    sess_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2b4a6f")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#d0dbe5")),
        ("PADDING", (0, 0), (-1, -1), 4.5),
    ]))
    elements.append(sess_table)
    elements.append(Spacer(1, 10))

    # Condition Variance Warnings
    all_warnings = []
    for c in comparisons:
        for w in c.get("condition_warnings", []):
            if w not in all_warnings:
                all_warnings.append(w)

    if all_warnings:
        warn_rows = [[Paragraph("<b>Recording Condition Differences Detected:</b>", body_style)]]
        for w in all_warnings:
            warn_rows.append([Paragraph(f"&bull; {w}", body_style)])
        warn_tbl = Table(warn_rows, colWidths=[540])
        warn_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fff8e6")),
            ("BOX", (0, 0), (-1, -1), 1, colors.HexColor("#d9822b")),
            ("PADDING", (0, 0), (-1, -1), 5),
        ]))
        elements.append(warn_tbl)
        elements.append(Spacer(1, 10))

    # Baseline vs Latest Comparison Deltas
    if comparisons:
        elements.append(Paragraph("Acoustic &amp; Linguistic Metric Comparison (Baseline vs. Latest)", h2_style))
        m_first = comparisons[0].get("metrics", {})
        m_last = comparisons[-1].get("metrics", {})
        metric_specs = [
            ("f0_mean", "Mean Pitch (F0)", "Hz", 1.0, 1),
            ("f0_std", "Pitch Variation (F0 SD)", "Hz", 1.0, 1),
            ("jitter_local", "Pitch Steadiness (Jitter)", "%", 100.0, 2),
            ("shimmer_local", "Loudness Steadiness (Shimmer)", "%", 100.0, 2),
            ("hnr_mean", "Voice Clarity (HNR)", "dB", 1.0, 1),
            ("pause_duration_mean", "Average Pause Length", "s", 1.0, 2),
            ("pause_ratio", "Total Pause Ratio", "%", 100.0, 1),
            ("wpm", "Speaking Rate (WPM)", "WPM", 1.0, 1),
            ("ttr", "Vocabulary Diversity (TTR)", "", 1.0, 3),
            ("filler_pct", "Filler Words (%)", "%", 1.0, 1),
            ("cn_score", "Typical Pattern Similarity", "%", 100.0, 1),
            ("ad_score", "Cognitive Change Pattern Similarity", "%", 100.0, 1),
        ]

        delta_rows = [[
            Paragraph("<b>Metric</b>", body_style),
            Paragraph("<b>Baseline</b>", body_style),
            Paragraph("<b>Latest</b>", body_style),
            Paragraph("<b>Change (&Delta;)</b>", body_style),
            Paragraph("<b>Change (%)</b>", body_style),
        ]]
        for key, label, unit, mult, dec in metric_specs:
            val_a = (m_first.get(key) or {}).get("session_a")
            val_b = (m_last.get(key) or {}).get("session_b")
            if val_a is None or val_b is None:
                delta_rows.append([
                    Paragraph(label, body_style),
                    Paragraph("Not measured", body_style),
                    Paragraph("Not measured", body_style),
                    Paragraph("&mdash;", body_style),
                    Paragraph("&mdash;", body_style),
                ])
                continue
            a_num = float(val_a) * mult
            b_num = float(val_b) * mult
            d_num = b_num - a_num
            sign = "+" if d_num >= 0 else ""
            pct_str = "&mdash;"
            if float(val_a) != 0:
                pct_val = ((float(val_b) - float(val_a)) / float(val_a)) * 100.0
                pct_str = f"{'+' if pct_val >= 0 else ''}{pct_val:.1f}%"
            u_suffix = f" {unit}" if unit else ""
            delta_rows.append([
                Paragraph(label, body_style),
                Paragraph(f"{a_num:.{dec}f}{u_suffix}", body_style),
                Paragraph(f"{b_num:.{dec}f}{u_suffix}", body_style),
                Paragraph(f"{sign}{d_num:.{dec}f}{u_suffix}", body_style),
                Paragraph(pct_str, body_style),
            ])

        delta_tbl = Table(delta_rows, colWidths=[185, 90, 90, 95, 80])
        delta_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#37557a")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#d0dbe5")),
            ("PADDING", (0, 0), (-1, -1), 4.5),
        ]))
        elements.append(delta_tbl)
        elements.append(Spacer(1, 12))

    # Required Medical Disclaimer
    caution_content = [
        [Paragraph("<b>IMPORTANT HEALTH NOTICE &amp; LIMITATIONS</b>", ParagraphStyle(
            "CompCautionH", fontName="Helvetica-Bold", fontSize=8.5, textColor=colors.HexColor("#8a3800")
        ))],
        [Paragraph(
            "AI-generated screening results are intended for clinical decision support and research purposes. "
            "They are not a medical diagnosis. Final interpretation and diagnosis must be performed by a qualified healthcare professional. "
            "Differences in microphone hardware, room environment, background noise, or speaker fatigue can significantly alter acoustic speech metrics.",
            caution_style
        )]
    ]
    caution_table = Table(caution_content, colWidths=[540])
    caution_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fff9f2")),
        ("BOX", (0, 0), (-1, -1), 1, colors.HexColor("#f0b875")),
        ("PADDING", (0, 0), (-1, -1), 6),
    ]))
    elements.append(caution_table)

    doc.build(elements)
    return buffer.getvalue()
