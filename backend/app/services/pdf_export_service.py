"""Print-ready A4 PDF exporter using Microsoft Edge headless rendering and PyMuPDF verification (Phase 9)."""

from __future__ import annotations

import base64
import html
import os
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pymupdf

from app.services.docx_export_service import (
    _contains_rtl_script,
    _resolve_font_name,
    _resolve_is_rtl,
    format_question_label,
)
from app.services.exceptions import ApiError
from app.services.template_schema import DEFAULT_SCHOOL_NAME, build_default_template_config

_BROWSER_CANDIDATES: tuple[str, ...] = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
)

OVERFLOW_PAGINATION_WARNING: str = (
    "Your paper requires more pages than the selected page count. "
    "Please increase the page count or adjust the formatting."
)


def find_pdf_browser_executable() -> str | None:
    """Locate an installed Chromium-based browser executable for headless A4 PDF printing."""
    configured = os.getenv("PDF_BROWSER_PATH", "").strip()
    if configured and Path(configured).is_file():
        return configured
    for candidate in _BROWSER_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    return shutil.which("msedge") or shutil.which("chrome") or shutil.which("chromium")


def _encode_logo_data_uri(logo_path: Path | None) -> str | None:
    if not logo_path or not logo_path.is_file():
        return None
    suffix = logo_path.suffix.lower().lstrip(".")
    mime = "image/jpeg" if suffix in {"jpg", "jpeg"} else f"image/{suffix}"
    raw = logo_path.read_bytes()
    if not raw:
        return None
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


def _compute_tier_style(
    template_config: Mapping[str, Any], *, tier: int, is_rtl: bool
) -> dict[str, Any]:
    page_cfg = template_config.get("page") or {}
    margins = page_cfg.get("margins") or {}
    typo = template_config.get("typography") or {}

    base_font = max(9.5, float(typo.get("question_size") or 12))
    heading_font = max(12.0, float(typo.get("heading_size") or 16))
    sec_font = max(10.5, float(typo.get("section_heading_size") or 13))
    school_font = max(13.0, float(typo.get("school_name_size") or 17))
    instr_font = max(9.5, float(typo.get("instruction_size") or 10.5))
    line_spacing = max(1.1, float(typo.get("line_spacing") or 1.25))
    para_spacing = max(2.0, float(typo.get("paragraph_spacing") or 6))

    m_top = max(10.0, float(margins.get("top") or 18))
    m_bottom = max(10.0, float(margins.get("bottom") or 18))
    m_left = max(10.0, float(margins.get("left") or 18))
    m_right = max(10.0, float(margins.get("right") or 18))

    if tier == 1:
        base_font = max(9.5, base_font - 0.8)
        instr_font = max(9.5, instr_font - 0.5)
        sec_font = max(10.5, sec_font - 1.0)
        heading_font = max(12.0, heading_font - 1.0)
        line_spacing = max(1.12, line_spacing - 0.08)
        para_spacing = max(2.0, para_spacing * 0.65)
        m_top = min(m_top, 13.0)
        m_bottom = min(m_bottom, 14.0)
        m_left = min(m_left, 13.0)
        m_right = min(m_right, 13.0)
    elif tier == 2:
        base_font = max(9.5, base_font - 1.5)
        instr_font = max(9.5, instr_font - 1.0)
        sec_font = max(10.5, sec_font - 1.5)
        heading_font = max(12.0, heading_font - 1.5)
        school_font = max(13.0, school_font - 1.5)
        line_spacing = 1.12
        para_spacing = 2.0
        m_top, m_bottom, m_left, m_right = 10.5, 12.0, 10.5, 10.5
    elif tier >= 3:
        base_font = 9.5
        instr_font = 9.5
        sec_font = 10.5
        heading_font = 12.0
        school_font = 13.0
        line_spacing = 1.08
        para_spacing = 1.5
        m_top, m_bottom, m_left, m_right = 10.0, 11.0, 10.0, 10.0

    fam = str(typo.get("font_family") or "serif")
    urdu_pref = os.getenv("URDU_FONT_FAMILY", "").strip()
    if is_rtl or fam == "urdu_nastaliq":
        custom = f'"{urdu_pref}", ' if urdu_pref else ""
        css_font = f'{custom}"Jameel Noori Nastaleeq", "Noto Nastaliq Urdu", "Noto Naskh Arabic", "Tahoma", "Arial", sans-serif'
    elif fam == "sans-serif":
        css_font = '"Segoe UI", "Calibri", "Arial", sans-serif'
    elif fam == "monospace_mixed":
        css_font = '"Consolas", "Courier New", monospace'
    else:
        css_font = '"Times New Roman", Georgia, serif'

    return {
        "orientation": str(page_cfg.get("orientation") or "portrait"),
        "margins": {"top": m_top, "bottom": m_bottom, "left": m_left, "right": m_right},
        "base_font": base_font,
        "heading_font": heading_font,
        "sec_font": sec_font,
        "school_font": school_font,
        "instr_font": instr_font,
        "line_spacing": line_spacing,
        "para_spacing": para_spacing,
        "css_font": css_font,
    }


def _build_common_css(
    style: Mapping[str, Any],
    *,
    footer_left_text: str,
    show_page_number: bool,
    is_rtl: bool,
) -> str:
    m = style["margins"]
    esc_footer = footer_left_text.replace('"', '\\"')
    page_counter_rule = (
        '@bottom-right { content: "Page " counter(page) " of " counter(pages); font-size: 8.5pt; color: #555; }'
        if show_page_number
        else ""
    )
    footer_center_rule = (
        f'@bottom-left {{ content: "{esc_footer}"; font-size: 8.5pt; color: #555; }}'
        if esc_footer
        else ""
    )
    dir_css = "rtl" if is_rtl else "ltr"
    align_css = "right" if is_rtl else "left"

    return f"""
@page {{
  size: A4 {style["orientation"]};
  margin: {m["top"]}mm {m["right"]}mm {m["bottom"]}mm {m["left"]}mm;
  {footer_center_rule}
  {page_counter_rule}
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0;
  padding: 0;
  font-family: {style["css_font"]};
  font-size: {style["base_font"]}pt;
  line-height: {style["line_spacing"]};
  color: #111827;
  direction: {dir_css};
}}
.paper-header {{
  text-align: center;
  border-bottom: 1.5px solid #1f2937;
  padding-bottom: 6pt;
  margin-bottom: {style["para_spacing"] + 2}pt;
  direction: ltr;
}}
.paper-logo {{
  max-height: 44pt;
  max-width: 110pt;
  margin-bottom: 4pt;
}}
.school-name {{
  font-size: {style["school_font"]}pt;
  font-weight: 700;
  letter-spacing: 0.4pt;
  margin: 0;
}}
.school-sub {{
  font-size: {max(9.5, style["instr_font"] - 1.0)}pt;
  color: #4b5563;
  margin: 2pt 0;
}}
.exam-title {{
  font-size: {style["heading_font"]}pt;
  font-weight: 700;
  margin: 4pt 0 2pt;
  unicode-bidi: plaintext;
}}
.meta-row {{
  font-size: {style["instr_font"]}pt;
  font-weight: 600;
  margin: 3pt 0;
}}
.student-fields {{
  font-size: {max(9.5, style["instr_font"] - 0.5)}pt;
  margin: 4pt 0 0;
  color: #1f2937;
}}
.general-instructions {{
  border: 1px solid #d1d5db;
  background: #f9fafb;
  padding: 5pt 8pt;
  margin-bottom: {style["para_spacing"]}pt;
  font-size: {style["instr_font"]}pt;
  font-style: italic;
  text-align: {align_css};
  unicode-bidi: plaintext;
  break-inside: avoid;
}}
.section-block {{
  margin-top: {style["para_spacing"] + 2}pt;
}}
.section-header {{
  border-bottom: 1px solid #9ca3af;
  padding-bottom: 2pt;
  margin-bottom: 4pt;
  break-after: avoid;
  page-break-after: avoid;
  text-align: {align_css};
  unicode-bidi: plaintext;
}}
.section-title {{
  font-size: {style["sec_font"]}pt;
  font-weight: 700;
  margin: 0;
}}
.section-instr {{
  font-size: {style["instr_font"]}pt;
  font-style: italic;
  color: #374151;
  margin: 2pt 0 0;
}}
.question-card {{
  margin-bottom: {style["para_spacing"]}pt;
  break-inside: avoid;
  page-break-inside: avoid;
  text-align: {align_css};
}}
.question-line {{
  unicode-bidi: plaintext;
}}
.q-marks {{
  font-weight: 600;
  color: #374151;
  unicode-bidi: isolate;
}}
.mcq-grid-2 {{
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 2pt 12pt;
  margin-top: 2pt;
  padding-inline-start: 14pt;
}}
.mcq-grid-4 {{
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 2pt 8pt;
  margin-top: 2pt;
  padding-inline-start: 14pt;
}}
.mcq-vertical {{
  margin-top: 2pt;
  padding-inline-start: 14pt;
}}
.mcq-opt, .subq-line {{
  font-size: {max(9.5, style["base_font"] - 0.5)}pt;
  unicode-bidi: plaintext;
}}
.subq-list {{
  margin-top: 2pt;
  padding-inline-start: 14pt;
}}
table.ak-table {{
  width: 100%;
  border-collapse: collapse;
  margin-top: 6pt;
  direction: ltr;
}}
table.ak-table th, table.ak-table td {{
  border: 1px solid #9ca3af;
  padding: 5pt 6pt;
  vertical-align: top;
  text-align: left;
  font-size: {style["instr_font"]}pt;
}}
table.ak-table th {{
  background: #f3f4f6;
  font-weight: 700;
}}
.ak-ans-cell {{
  unicode-bidi: plaintext;
}}
"""


def _build_header_html(
    *,
    template_config: Mapping[str, Any],
    branding: Mapping[str, Any],
    paper_meta: Mapping[str, Any],
    logo_data_uri: str | None,
    subtitle_badge: str | None = None,
) -> tuple[str, str, bool]:
    header_cfg = template_config.get("header") or {}
    footer_cfg = template_config.get("footer") or {}
    t_brand = template_config.get("branding") or {}
    use_defaults = t_brand.get("use_school_defaults", True) is not False

    school_name = (
        str(branding.get("school_name") or DEFAULT_SCHOOL_NAME)
        if use_defaults
        else str(t_brand.get("custom_school_name") or branding.get("school_name") or DEFAULT_SCHOOL_NAME)
    )
    address = str(branding.get("address") or "").strip()
    contact = str(branding.get("contact_information") or "").strip()

    parts: list[str] = ['<header class="paper-header">']
    if header_cfg.get("show_logo", True) and logo_data_uri:
        parts.append(f'<img class="paper-logo" src="{logo_data_uri}" alt="School Logo" />')
    if header_cfg.get("show_school_name", True):
        parts.append(f'<div class="school-name">{html.escape(school_name)}</div>')
    if address or contact:
        sub = " · ".join(x for x in (address, contact) if x)
        parts.append(f'<div class="school-sub">{html.escape(sub)}</div>')

    exam_title = str(paper_meta.get("title") or paper_meta.get("examination_title") or "Examination Paper")
    if subtitle_badge:
        exam_title = f"{exam_title} — {subtitle_badge}"
    if header_cfg.get("show_exam_title", True):
        parts.append(f'<div class="exam-title">{html.escape(exam_title)}</div>')

    meta_items: list[str] = []
    if header_cfg.get("show_class", True) and paper_meta.get("class_name"):
        meta_items.append(f"Class: {paper_meta['class_name']}")
    if header_cfg.get("show_subject", True) and paper_meta.get("subject_name"):
        meta_items.append(f"Subject: {paper_meta['subject_name']}")
    if header_cfg.get("show_academic_session", True) and paper_meta.get("academic_session"):
        meta_items.append(f"Session: {paper_meta['academic_session']}")
    if header_cfg.get("show_time_allowed", True) and paper_meta.get("time_allowed"):
        meta_items.append(f"Time: {paper_meta['time_allowed']} mins")
    if header_cfg.get("show_total_marks", True) and paper_meta.get("total_marks"):
        meta_items.append(f"Total Marks: {paper_meta['total_marks']}")
    if meta_items:
        parts.append(f'<div class="meta-row">{html.escape("  |  ".join(meta_items))}</div>')

    if subtitle_badge is None:
        sfields: list[str] = []
        if header_cfg.get("show_student_name", True):
            sfields.append("Student Name: ______________________")
        if header_cfg.get("show_roll_number", True):
            sfields.append("Roll No: __________")
        if header_cfg.get("show_date", True):
            sfields.append("Date: ____________")
        if sfields:
            parts.append(f'<div class="student-fields">{html.escape("    ".join(sfields))}</div>')
    parts.append("</header>")

    footer_bits: list[str] = []
    if footer_cfg.get("show_school_name"):
        footer_bits.append(school_name)
    custom_ft = (
        str(footer_cfg.get("custom_text") or branding.get("default_footer_text") or "").strip()
        if use_defaults
        else str(t_brand.get("custom_footer_text") or footer_cfg.get("custom_text") or "").strip()
    )
    if custom_ft:
        footer_bits.append(custom_ft)
    if footer_cfg.get("show_exam_identifier", True) and paper_meta.get("revision_number"):
        footer_bits.append(f"Rev {paper_meta['revision_number']}")

    show_page_num = footer_cfg.get("show_page_number", True) is not False
    return "\n".join(parts), " · ".join(footer_bits), show_page_num


def _build_student_body_html(
    *,
    student_paper: Mapping[str, Any],
    template_config: Mapping[str, Any],
    blueprint: Mapping[str, Any] | None,
    is_rtl: bool,
) -> str:
    ql = template_config.get("question_layout") or {}
    numbering_style = str(ql.get("numbering_style") or ("urdu" if is_rtl else "numeric"))
    if is_rtl and (template_config.get("subject_options") or {}).get("urdu", {}).get("numbering_style") == "urdu":
        numbering_style = "urdu"
    show_marks = ql.get("show_marks", True) is not False
    mcq_layout = str(ql.get("mcq_layout") or "two_column")

    out: list[str] = []
    gen_instr = str(
        student_paper.get("general_instructions") or student_paper.get("instructions") or ""
    ).strip()
    if gen_instr:
        out.append(
            f'<div class="general-instructions"><strong>Instructions:</strong> {html.escape(gen_instr)}</div>'
        )

    bp_sec_map: dict[str, Mapping[str, Any]] = {}
    if isinstance(blueprint, Mapping) and isinstance(blueprint.get("sections"), list):
        for bs in blueprint["sections"]:
            if isinstance(bs, Mapping) and bs.get("section_id"):
                bp_sec_map[str(bs["section_id"])] = bs

    questions = [q for q in (student_paper.get("questions") or []) if isinstance(q, Mapping)]
    sections = [s for s in (student_paper.get("sections") or []) if isinstance(s, Mapping)]
    sec_ids = {str(s.get("section_id") or "") for s in sections}
    questions_by_sec: dict[str, list[Mapping[str, Any]]] = {}
    orphan_questions: list[Mapping[str, Any]] = []
    for q in questions:
        sid = str(q.get("section_id") or "")
        if sid in sec_ids:
            questions_by_sec.setdefault(sid, []).append(q)
        else:
            orphan_questions.append(q)

    def _render_q_html(q: Mapping[str, Any]) -> str:
        qnum = int(q.get("question_number") or 1)
        qlabel = format_question_label(qnum, numbering_style)
        qtext = str(q.get("question_text") or "").strip()
        qmarks = q.get("marks")
        marks_span = (
            f' <span class="q-marks">[{qmarks} Mark{"s" if qmarks != 1 else ""}]</span>'
            if show_marks and qmarks is not None
            else ""
        )
        q_dir = "rtl" if (is_rtl or _contains_rtl_script(qtext)) else "ltr"
        parts = [
            f'<div class="question-card" dir="{q_dir}">',
            f'<div class="question-line"><strong>{html.escape(qlabel)}.</strong> {html.escape(qtext)}{marks_span}</div>',
        ]
        options = q.get("options")
        if isinstance(options, list) and options:
            opt_labels = ["(a)", "(b)", "(c)", "(d)", "(e)", "(f)"]
            cls = (
                "mcq-grid-4"
                if mcq_layout == "inline_table" and len(options) <= 4
                else ("mcq-grid-2" if mcq_layout in {"two_column", "inline_table"} else "mcq-vertical")
            )
            parts.append(f'<div class="{cls}">')
            for idx_o, opt in enumerate(options):
                lbl = opt_labels[idx_o] if idx_o < len(opt_labels) else f"({idx_o + 1})"
                parts.append(f'<div class="mcq-opt">{html.escape(lbl)} {html.escape(str(opt))}</div>')
            parts.append("</div>")

        subs = q.get("subquestions")
        if isinstance(subs, list) and subs:
            parts.append('<div class="subq-list">')
            for sq in subs:
                if not isinstance(sq, Mapping):
                    continue
                sq_lbl = str(sq.get("label") or "").strip()
                sq_txt = str(sq.get("question_text") or "").strip()
                sq_m = sq.get("marks")
                sq_m_span = (
                    f' <span class="q-marks">({sq_m}m)</span>'
                    if show_marks and sq_m is not None
                    else ""
                )
                parts.append(
                    f'<div class="subq-line"><strong>{html.escape(sq_lbl)}</strong> {html.escape(sq_txt)}{sq_m_span}</div>'
                )
            parts.append("</div>")
        parts.append("</div>")
        return "\n".join(parts)

    for sec in sections:
        sid = str(sec.get("section_id") or "")
        sec_qs = questions_by_sec.get(sid, [])
        if not sec_qs:
            continue
        out.append('<section class="section-block">')
        if ql.get("show_section_headings", True):
            bp_sec = bp_sec_map.get(sid)
            choice_note = ""
            if bp_sec and bp_sec.get("is_compulsory") is False:
                choice_note = f" — Attempt any {bp_sec.get('questions_to_attempt')} of {bp_sec.get('total_questions')}"
            sec_title = str(sec.get("section_title") or sid)
            sec_marks = sec.get("section_marks")
            sec_marks_txt = f" ({sec_marks} Marks)" if show_marks and sec_marks is not None else ""
            sec_instr = str(sec.get("instructions") or "").strip()
            out.append('<div class="section-header">')
            out.append(
                f'<div class="section-title">{html.escape(sec_title + sec_marks_txt + choice_note)}</div>'
            )
            if sec_instr:
                out.append(f'<div class="section-instr">{html.escape(sec_instr)}</div>')
            out.append("</div>")
        for q in sec_qs:
            out.append(_render_q_html(q))
        out.append("</section>")

    for q in orphan_questions:
        out.append(_render_q_html(q))

    return "\n".join(out)


def _render_html_to_pdf_via_edge(
    *,
    html_content: str,
    output_path: Path,
    browser_exe: str,
    expected_landscape: bool = False,
) -> dict[str, Any]:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
        tmp_base = Path(tmp_dir)
        html_file = tmp_base / "render.html"
        profile_dir = tmp_base / "edge_profile"
        tmp_pdf = tmp_base / "out.pdf"
        html_file.write_text(html_content, encoding="utf-8")

        cmd = [
            browser_exe,
            "--headless=new",
            "--no-sandbox",
            "--disable-gpu",
            "--no-first-run",
            "--disable-extensions",
            "--disable-background-networking",
            "--disable-default-apps",
            "--no-pdf-header-footer",
            f"--user-data-dir={profile_dir}",
            f"--print-to-pdf={tmp_pdf}",
            html_file.as_uri(),
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=60,
            )
        except subprocess.TimeoutExpired as exc:
            raise ApiError(
                "PDF rendering via Microsoft Edge timed out.",
                status_code=504,
                error="PDF Rendering Timeout",
            ) from exc
        if proc.returncode != 0 or not tmp_pdf.is_file():
            raise ApiError(
                "PDF rendering via Microsoft Edge failed.",
                status_code=500,
                error="PDF Rendering Error",
                details={"stderr": (proc.stderr or "").strip()[:400]},
            )
        shutil.copy2(tmp_pdf, output_path)

    with pymupdf.open(str(output_path)) as doc:
        page_count = int(doc.page_count)
        rect = doc[0].rect if page_count > 0 else pymupdf.paper_rect("a4")
        width_pt = float(rect.width)
        height_pt = float(rect.height)
        exp_w, exp_h = (842.0, 595.0) if expected_landscape else (595.0, 842.0)
        is_a4 = abs(width_pt - exp_w) <= 6.0 and abs(height_pt - exp_h) <= 6.0

    return {
        "actual_page_count": page_count,
        "page_count_verified": True,
        "is_a4": is_a4,
        "width_pt": width_pt,
        "height_pt": height_pt,
    }


def render_student_paper_pdf(
    *,
    student_paper: Mapping[str, Any],
    output_path: Path,
    template_config: Mapping[str, Any] | None = None,
    branding: Mapping[str, Any] | None = None,
    subject_config: Mapping[str, Any] | None = None,
    paper_meta: Mapping[str, Any] | None = None,
    blueprint: Mapping[str, Any] | None = None,
    logo_path: Path | None = None,
    target_a4_pages: int | None = None,
) -> dict[str, Any]:
    """Render a print-ready A4 PDF student paper via headless Edge and verify page count with PyMuPDF."""
    browser_exe = find_pdf_browser_executable()
    if not browser_exe:
        raise ApiError(
            "PDF rendering requires Microsoft Edge or Chrome installed on this machine.",
            status_code=503,
            error="PDF Renderer Unavailable",
        )

    tpl = dict(template_config or build_default_template_config())
    brand = dict(branding or {})
    meta = dict(paper_meta or {})
    meta.setdefault("title", student_paper.get("examination_title") or "Examination Paper")
    meta.setdefault("total_marks", student_paper.get("total_marks"))
    meta.setdefault("time_allowed", student_paper.get("time_allowed_minutes"))

    questions = [q for q in (student_paper.get("questions") or []) if isinstance(q, Mapping)]
    is_rtl = _resolve_is_rtl(tpl, subject_config, questions)
    _, font_warning = _resolve_font_name(tpl, is_rtl=is_rtl)
    logo_uri = _encode_logo_data_uri(logo_path)
    header_html, footer_txt, show_page_num = _build_header_html(
        template_config=tpl,
        branding=brand,
        paper_meta=meta,
        logo_data_uri=logo_uri,
    )
    body_html = _build_student_body_html(
        student_paper=student_paper,
        template_config=tpl,
        blueprint=blueprint,
        is_rtl=is_rtl,
    )

    tiers = (0, 1, 2, 3) if target_a4_pages is not None else (0,)
    last_info: dict[str, Any] = {}
    last_style: dict[str, Any] = {}
    lang_attr = "ur" if is_rtl else "en"
    dir_attr = "rtl" if is_rtl else "ltr"

    for tier in tiers:
        style = _compute_tier_style(tpl, tier=tier, is_rtl=is_rtl)
        css = _build_common_css(
            style,
            footer_left_text=footer_txt,
            show_page_number=show_page_num,
            is_rtl=is_rtl,
        )
        full_html = (
            f'<!doctype html><html lang="{lang_attr}" dir="{dir_attr}">'
            f"<head><meta charset=\"utf-8\"><style>{css}</style></head>"
            f"<body>{header_html}{body_html}</body></html>"
        )
        info = _render_html_to_pdf_via_edge(
            html_content=full_html,
            output_path=output_path,
            browser_exe=browser_exe,
            expected_landscape=(style["orientation"] == "landscape"),
        )
        last_info = info
        last_style = style
        if target_a4_pages is None or info["actual_page_count"] <= target_a4_pages:
            break

    pagination_warning = ""
    if target_a4_pages is not None and last_info["actual_page_count"] > target_a4_pages:
        pagination_warning = OVERFLOW_PAGINATION_WARNING

    return {
        "format": "pdf",
        "document_type": "student_paper",
        "page_size": "A4",
        "requested_a4_pages": target_a4_pages,
        "actual_page_count": last_info["actual_page_count"],
        "page_count_verified": True,
        "is_a4_verified": last_info["is_a4"],
        "pagination_warning": pagination_warning,
        "font_warning": font_warning,
        "applied_font_pt": last_style["base_font"],
    }


def render_answer_key_pdf(
    *,
    answer_key: list[Mapping[str, Any]],
    output_path: Path,
    template_config: Mapping[str, Any] | None = None,
    branding: Mapping[str, Any] | None = None,
    subject_config: Mapping[str, Any] | None = None,
    paper_meta: Mapping[str, Any] | None = None,
    logo_path: Path | None = None,
) -> dict[str, Any]:
    """Render a separate print-ready A4 PDF Answer Key (paginates independently)."""
    browser_exe = find_pdf_browser_executable()
    if not browser_exe:
        raise ApiError(
            "PDF rendering requires Microsoft Edge or Chrome installed on this machine.",
            status_code=503,
            error="PDF Renderer Unavailable",
        )

    tpl = dict(template_config or build_default_template_config())
    brand = dict(branding or {})
    meta = dict(paper_meta or {})
    entries = [e for e in (answer_key or []) if isinstance(e, Mapping)]
    is_rtl = _resolve_is_rtl(tpl, subject_config, None)
    _, font_warning = _resolve_font_name(tpl, is_rtl=is_rtl)
    logo_uri = _encode_logo_data_uri(logo_path)
    header_html, footer_txt, show_page_num = _build_header_html(
        template_config=tpl,
        branding=brand,
        paper_meta=meta,
        logo_data_uri=logo_uri,
        subtitle_badge="Teacher Answer Key",
    )
    style = _compute_tier_style(tpl, tier=0, is_rtl=is_rtl)
    css = _build_common_css(
        style,
        footer_left_text=footer_txt,
        show_page_number=show_page_num,
        is_rtl=False,
    )

    if not entries:
        body_html = "<p>No answer key entries available for this revision.</p>"
    else:
        rows_html: list[str] = [
            '<table class="ak-table"><thead><tr>'
            "<th>Q#</th><th>Section / Type</th><th>Marks</th><th>Marking Key / Correct Answer</th>"
            "</tr></thead><tbody>"
        ]
        for entry in entries:
            qnum = html.escape(str(entry.get("question_number") or entry.get("question_id") or "-"))
            sec_type = html.escape(f"{entry.get('section_id') or '-'} ({entry.get('question_type') or '-'})")
            marks = html.escape(str(entry.get("marks") if entry.get("marks") is not None else "-"))
            ans_parts: list[str] = []
            main_ans = str(entry.get("correct_answer") or "").strip()
            if main_ans:
                ans_parts.append(f"<div>{html.escape(main_ans)}</div>")
            for sub in entry.get("subquestion_answers") or []:
                if not isinstance(sub, Mapping):
                    continue
                ans_parts.append(
                    f"<div><strong>{html.escape(str(sub.get('label') or ''))}:</strong> "
                    f"{html.escape(str(sub.get('correct_answer') or ''))}</div>"
                )
            rows_html.append(
                f"<tr><td><strong>{qnum}</strong></td><td>{sec_type}</td>"
                f'<td>{marks}</td><td class="ak-ans-cell">{"".join(ans_parts)}</td></tr>'
            )
        rows_html.append("</tbody></table>")
        body_html = "\n".join(rows_html)

    full_html = (
        '<!doctype html><html lang="en" dir="ltr">'
        f"<head><meta charset=\"utf-8\"><style>{css}</style></head>"
        f"<body>{header_html}{body_html}</body></html>"
    )
    info = _render_html_to_pdf_via_edge(
        html_content=full_html,
        output_path=output_path,
        browser_exe=browser_exe,
        expected_landscape=(style["orientation"] == "landscape"),
    )

    return {
        "format": "pdf",
        "document_type": "answer_key",
        "page_size": "A4",
        "requested_a4_pages": None,
        "actual_page_count": info["actual_page_count"],
        "page_count_verified": True,
        "is_a4_verified": info["is_a4"],
        "pagination_warning": "",
        "font_warning": font_warning,
        "applied_font_pt": style["base_font"],
    }
