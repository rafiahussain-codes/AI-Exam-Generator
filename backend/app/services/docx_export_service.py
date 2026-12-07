"""Editable Microsoft Word (.docx) examination paper and answer-key exporter (Phase 9)."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import docx
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Mm, Pt, RGBColor

from app.services.template_schema import DEFAULT_SCHOOL_NAME, build_default_template_config

_ARABIC_CHAR_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")
_SCRIPT_SEGMENT_RE = re.compile(
    r"([\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF][\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF\s\d.,!?:؛،؟\-()]*)"
)
_URDU_DIGITS = "۰۱۲۳۴۵۶۷۸۹"


def _to_urdu_digits(num: int) -> str:
    return "".join(_URDU_DIGITS[int(ch)] if "0" <= ch <= "9" else ch for ch in str(num))


def _to_roman(num: int) -> str:
    pairs = (
        (1000, "M"), (900, "CM"), (500, "D"), (400, "CD"),
        (100, "C"), (90, "XC"), (50, "L"), (40, "XL"),
        (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I"),
    )
    val = max(1, int(num))
    out: list[str] = []
    for n, sym in pairs:
        while val >= n:
            out.append(sym)
            val -= n
    return "".join(out)


def format_question_label(num: int, numbering_style: str) -> str:
    if numbering_style == "urdu":
        return f"سوال {_to_urdu_digits(num)}"
    if numbering_style == "roman":
        return f"Q{_to_roman(num)}"
    if numbering_style == "alphabetic":
        return f"Q{chr(65 + ((num - 1) % 26))}"
    return f"Q{num}"


def _contains_rtl_script(text: str) -> bool:
    return bool(_ARABIC_CHAR_RE.search(text or ""))


def _resolve_is_rtl(
    template_config: Mapping[str, Any],
    subject_config: Mapping[str, Any] | None,
    questions: list[Mapping[str, Any]] | None = None,
) -> bool:
    if isinstance(subject_config, Mapping) and subject_config.get("text_direction") == "rtl":
        return True
    urdu_opts = (template_config.get("subject_options") or {}).get("urdu") or {}
    if urdu_opts.get("direction") == "rtl":
        return True
    subj_code = str((subject_config or {}).get("code") or "").upper()
    if subj_code in {"URD", "ISL", "WQA"}:
        return True
    for q in questions or []:
        if _contains_rtl_script(str(q.get("question_text") or "")):
            return True
    return False


def _resolve_font_name(
    template_config: Mapping[str, Any],
    *,
    is_rtl: bool,
    urdu_font_override: str | None = None,
) -> tuple[str, str]:
    typo = template_config.get("typography") or {}
    fam = str(typo.get("font_family") or "serif")
    if is_rtl or fam == "urdu_nastaliq":
        configured = urdu_font_override or os.getenv("URDU_FONT_FAMILY", "").strip() or "Tahoma"
        warning = (
            ""
            if configured != "Tahoma"
            else "Using Tahoma Unicode Arabic/Urdu font fallback (no local Nastaliq TTF configured)."
        )
        return configured, warning
    if fam == "sans-serif":
        return "Calibri", ""
    if fam == "monospace_mixed":
        return "Consolas", ""
    return "Times New Roman", ""


def _set_paragraph_bidi(paragraph: Any, *, align_right: bool = True) -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    if p_pr.find(qn("w:bidi")) is None:
        p_pr.append(OxmlElement("w:bidi"))
    if align_right:
        paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT


def _add_mixed_runs(
    paragraph: Any,
    text: str,
    *,
    font_name: str,
    font_pt: float,
    bold: bool = False,
    italic: bool = False,
    color: RGBColor | None = None,
    is_rtl_context: bool = False,
) -> None:
    """Split text into RTL Arabic/Urdu runs and LTR Latin runs so English never reverses in Word."""
    raw = str(text or "")
    if not raw:
        return

    if is_rtl_context or _contains_rtl_script(raw):
        _set_paragraph_bidi(paragraph, align_right=True)

    segments = _SCRIPT_SEGMENT_RE.split(raw)
    for seg in segments:
        if not seg:
            continue
        run = paragraph.add_run(seg)
        run.bold = bold
        run.italic = italic
        run.font.name = font_name
        run.font.size = Pt(font_pt)
        if color is not None:
            run.font.color.rgb = color
        if _contains_rtl_script(seg):
            r_pr = run._r.get_or_add_rPr()
            if r_pr.find(qn("w:rtl")) is None:
                r_pr.append(OxmlElement("w:rtl"))
            r_fonts = r_pr.find(qn("w:rFonts"))
            if r_fonts is None:
                r_fonts = OxmlElement("w:rFonts")
                r_pr.append(r_fonts)
            r_fonts.set(qn("w:cs"), font_name)


def _append_word_page_number_fields(paragraph: Any, *, font_name: str, font_pt: float) -> None:
    def _add_field(instr: str) -> None:
        fld = OxmlElement("w:fldSimple")
        fld.set(qn("w:instr"), instr)
        r = OxmlElement("w:r")
        r_pr = OxmlElement("w:rPr")
        sz = OxmlElement("w:sz")
        sz.set(qn("w:val"), str(int(font_pt * 2)))
        r_pr.append(sz)
        r.append(r_pr)
        t = OxmlElement("w:t")
        t.text = "1"
        r.append(t)
        fld.append(r)
        paragraph._p.append(fld)

    r1 = paragraph.add_run("Page ")
    r1.font.name = font_name
    r1.font.size = Pt(font_pt)
    _add_field("PAGE")
    r2 = paragraph.add_run(" of ")
    r2.font.name = font_name
    r2.font.size = Pt(font_pt)
    _add_field("NUMPAGES")


def _compute_docx_layout_params(
    template_config: Mapping[str, Any],
    *,
    target_a4_pages: int | None,
    question_count: int,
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

    # Non-destructive compression when an explicit A4 target page count is dense
    if target_a4_pages is not None and question_count > target_a4_pages * 5:
        base_font = max(9.5, base_font - 1.5)
        instr_font = max(9.5, instr_font - 1.0)
        sec_font = max(10.5, sec_font - 1.5)
        line_spacing = 1.12
        para_spacing = 3.0
        m_top = max(10.0, min(m_top, 12.0))
        m_bottom = max(10.0, min(m_bottom, 12.0))
        m_left = max(10.0, min(m_left, 12.0))
        m_right = max(10.0, min(m_right, 12.0))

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
    }


def _configure_a4_section(section: Any, layout: Mapping[str, Any]) -> None:
    if layout["orientation"] == "landscape":
        section.page_width = Mm(297)
        section.page_height = Mm(210)
    else:
        section.page_width = Mm(210)
        section.page_height = Mm(297)
    m = layout["margins"]
    section.top_margin = Mm(m["top"])
    section.bottom_margin = Mm(m["bottom"])
    section.left_margin = Mm(m["left"])
    section.right_margin = Mm(m["right"])


def _set_cell_border_none(table: Any) -> None:
    tbl_pr = table._tbl.tblPr
    borders = parse_xml(
        f'<w:tblBorders {nsdecls("w")}>'
        '<w:top w:val="none"/><w:left w:val="none"/><w:bottom w:val="none"/>'
        '<w:right w:val="none"/><w:insideH w:val="none"/><w:insideV w:val="none"/>'
        "</w:tblBorders>"
    )
    tbl_pr.append(borders)


def _render_header_and_footer(
    doc: docx.Document,
    *,
    template_config: Mapping[str, Any],
    branding: Mapping[str, Any],
    paper_meta: Mapping[str, Any],
    layout: Mapping[str, Any],
    font_name: str,
    is_rtl: bool,
    logo_path: Path | None,
    subtitle_badge: str | None = None,
) -> None:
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

    if header_cfg.get("show_logo", True) and logo_path and logo_path.is_file():
        logo_p = doc.add_paragraph()
        logo_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        logo_p.paragraph_format.space_after = Pt(2)
        try:
            logo_p.add_run().add_picture(str(logo_path), width=Mm(16))
        except Exception:
            pass

    if header_cfg.get("show_school_name", True):
        sp = doc.add_paragraph()
        sp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        sp.paragraph_format.space_after = Pt(2)
        _add_mixed_runs(
            sp,
            school_name,
            font_name=font_name,
            font_pt=layout["school_font"],
            bold=True,
            is_rtl_context=False,
        )

    if address or contact:
        sub = " · ".join(x for x in (address, contact) if x)
        ap = doc.add_paragraph()
        ap.alignment = WD_ALIGN_PARAGRAPH.CENTER
        ap.paragraph_format.space_after = Pt(4)
        _add_mixed_runs(
            ap,
            sub,
            font_name=font_name,
            font_pt=max(9.5, layout["instr_font"] - 1.0),
            color=RGBColor(90, 98, 110),
        )

    exam_title = str(paper_meta.get("title") or paper_meta.get("examination_title") or "Examination Paper")
    if subtitle_badge:
        exam_title = f"{exam_title} — {subtitle_badge}"
    if header_cfg.get("show_exam_title", True):
        tp = doc.add_paragraph()
        tp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        tp.paragraph_format.space_after = Pt(4)
        _add_mixed_runs(
            tp,
            exam_title,
            font_name=font_name,
            font_pt=layout["heading_font"],
            bold=True,
            is_rtl_context=_contains_rtl_script(exam_title),
        )

    meta_parts: list[str] = []
    if header_cfg.get("show_class", True) and paper_meta.get("class_name"):
        meta_parts.append(f"Class: {paper_meta['class_name']}")
    if header_cfg.get("show_subject", True) and paper_meta.get("subject_name"):
        meta_parts.append(f"Subject: {paper_meta['subject_name']}")
    if header_cfg.get("show_academic_session", True) and paper_meta.get("academic_session"):
        meta_parts.append(f"Session: {paper_meta['academic_session']}")
    if header_cfg.get("show_time_allowed", True) and paper_meta.get("time_allowed"):
        meta_parts.append(f"Time: {paper_meta['time_allowed']} mins")
    if header_cfg.get("show_total_marks", True) and paper_meta.get("total_marks"):
        meta_parts.append(f"Total Marks: {paper_meta['total_marks']}")

    if meta_parts:
        mp = doc.add_paragraph()
        mp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        mp.paragraph_format.space_after = Pt(4)
        _add_mixed_runs(
            mp,
            "   |   ".join(meta_parts),
            font_name=font_name,
            font_pt=layout["instr_font"],
            bold=True,
        )

    if subtitle_badge is None:
        student_fields: list[str] = []
        if header_cfg.get("show_student_name", True):
            student_fields.append("Student Name: ______________________")
        if header_cfg.get("show_roll_number", True):
            student_fields.append("Roll No: __________")
        if header_cfg.get("show_date", True):
            student_fields.append("Date: ____________")
        if student_fields:
            sfp = doc.add_paragraph()
            sfp.alignment = WD_ALIGN_PARAGRAPH.CENTER
            sfp.paragraph_format.space_after = Pt(6)
            _add_mixed_runs(
                sfp,
                "    ".join(student_fields),
                font_name=font_name,
                font_pt=max(9.5, layout["instr_font"] - 0.5),
            )

    # Footer with page numbers
    footer = doc.sections[0].footer
    fp = footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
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
    if footer_bits:
        _add_mixed_runs(
            fp,
            " · ".join(footer_bits) + "   |   ",
            font_name=font_name,
            font_pt=9.5,
            color=RGBColor(100, 108, 120),
        )
    if footer_cfg.get("show_page_number", True):
        _append_word_page_number_fields(fp, font_name=font_name, font_pt=9.5)


def render_student_paper_docx(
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
    """Generate an editable A4 Word (.docx) student paper strictly without answer keys."""
    tpl = dict(template_config or build_default_template_config())
    brand = dict(branding or {})
    meta = dict(paper_meta or {})
    meta.setdefault("title", student_paper.get("examination_title") or "Examination Paper")
    meta.setdefault("total_marks", student_paper.get("total_marks"))
    meta.setdefault("time_allowed", student_paper.get("time_allowed_minutes"))

    questions = [q for q in (student_paper.get("questions") or []) if isinstance(q, Mapping)]
    sections = [s for s in (student_paper.get("sections") or []) if isinstance(s, Mapping)]
    is_rtl = _resolve_is_rtl(tpl, subject_config, questions)
    font_name, font_warning = _resolve_font_name(tpl, is_rtl=is_rtl)
    layout = _compute_docx_layout_params(
        tpl, target_a4_pages=target_a4_pages, question_count=len(questions)
    )

    doc = docx.Document()
    _configure_a4_section(doc.sections[0], layout)
    _render_header_and_footer(
        doc,
        template_config=tpl,
        branding=brand,
        paper_meta=meta,
        layout=layout,
        font_name=font_name,
        is_rtl=is_rtl,
        logo_path=logo_path,
    )

    gen_instr = str(
        student_paper.get("general_instructions") or student_paper.get("instructions") or ""
    ).strip()
    if gen_instr:
        gp = doc.add_paragraph()
        gp.paragraph_format.space_before = Pt(2)
        gp.paragraph_format.space_after = Pt(layout["para_spacing"])
        gp.paragraph_format.keep_together = True
        _add_mixed_runs(
            gp,
            f"Instructions: {gen_instr}",
            font_name=font_name,
            font_pt=layout["instr_font"],
            italic=True,
            is_rtl_context=is_rtl or _contains_rtl_script(gen_instr),
        )

    bp_sec_map: dict[str, Mapping[str, Any]] = {}
    if isinstance(blueprint, Mapping) and isinstance(blueprint.get("sections"), list):
        for bs in blueprint["sections"]:
            if isinstance(bs, Mapping) and bs.get("section_id"):
                bp_sec_map[str(bs["section_id"])] = bs

    ql = tpl.get("question_layout") or {}
    numbering_style = str(ql.get("numbering_style") or ("urdu" if is_rtl else "numeric"))
    if is_rtl and (tpl.get("subject_options") or {}).get("urdu", {}).get("numbering_style") == "urdu":
        numbering_style = "urdu"
    show_marks = ql.get("show_marks", True) is not False
    mcq_layout = str(ql.get("mcq_layout") or "two_column")

    questions_by_sec: dict[str, list[Mapping[str, Any]]] = {}
    orphan_questions: list[Mapping[str, Any]] = []
    sec_ids = {str(s.get("section_id") or "") for s in sections}
    for q in questions:
        sid = str(q.get("section_id") or "")
        if sid in sec_ids:
            questions_by_sec.setdefault(sid, []).append(q)
        else:
            orphan_questions.append(q)

    def _write_question_block(q: Mapping[str, Any]) -> None:
        qnum = int(q.get("question_number") or 1)
        qlabel = format_question_label(qnum, numbering_style)
        qtext = str(q.get("question_text") or "").strip()
        qmarks = q.get("marks")
        marks_suffix = f"  [{qmarks} Mark{'s' if qmarks != 1 else ''}]" if show_marks and qmarks is not None else ""

        qp = doc.add_paragraph()
        qp.paragraph_format.space_before = Pt(max(2.0, layout["para_spacing"] * 0.7))
        qp.paragraph_format.space_after = Pt(2)
        qp.paragraph_format.line_spacing = layout["line_spacing"]
        qp.paragraph_format.keep_together = True
        if q.get("options") or q.get("subquestions"):
            qp.paragraph_format.keep_with_next = True

        q_rtl = is_rtl or _contains_rtl_script(qtext)
        _add_mixed_runs(
            qp,
            f"{qlabel}. {qtext}{marks_suffix}",
            font_name=font_name,
            font_pt=layout["base_font"],
            is_rtl_context=q_rtl,
        )

        options = q.get("options")
        if isinstance(options, list) and options:
            opt_labels = ["(a)", "(b)", "(c)", "(d)", "(e)", "(f)"]
            if mcq_layout in {"two_column", "inline_table"}:
                cols = 4 if mcq_layout == "inline_table" and len(options) <= 4 else 2
                rows_needed = (len(options) + cols - 1) // cols
                tbl = doc.add_table(rows=rows_needed, cols=cols)
                tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
                _set_cell_border_none(tbl)
                for idx_o, opt_val in enumerate(options):
                    r_idx = idx_o // cols
                    c_idx = idx_o % cols
                    cell_p = tbl.rows[r_idx].cells[c_idx].paragraphs[0]
                    cell_p.paragraph_format.space_before = Pt(1)
                    cell_p.paragraph_format.space_after = Pt(1)
                    lbl = opt_labels[idx_o] if idx_o < len(opt_labels) else f"({idx_o + 1})"
                    _add_mixed_runs(
                        cell_p,
                        f"{lbl} {opt_val}",
                        font_name=font_name,
                        font_pt=max(9.5, layout["base_font"] - 0.5),
                        is_rtl_context=q_rtl or _contains_rtl_script(str(opt_val)),
                    )
            else:
                for idx_o, opt_val in enumerate(options):
                    op = doc.add_paragraph()
                    op.paragraph_format.left_indent = Mm(6)
                    op.paragraph_format.space_after = Pt(1)
                    lbl = opt_labels[idx_o] if idx_o < len(opt_labels) else f"({idx_o + 1})"
                    _add_mixed_runs(
                        op,
                        f"{lbl} {opt_val}",
                        font_name=font_name,
                        font_pt=max(9.5, layout["base_font"] - 0.5),
                        is_rtl_context=q_rtl or _contains_rtl_script(str(opt_val)),
                    )

        subs = q.get("subquestions")
        if isinstance(subs, list):
            for sq in subs:
                if not isinstance(sq, Mapping):
                    continue
                sp = doc.add_paragraph()
                sp.paragraph_format.left_indent = Mm(6)
                sp.paragraph_format.space_after = Pt(1.5)
                sp.paragraph_format.keep_together = True
                sq_text = str(sq.get("question_text") or "").strip()
                sq_lbl = str(sq.get("label") or "").strip()
                sq_marks = sq.get("marks")
                sq_m_txt = f" ({sq_marks}m)" if show_marks and sq_marks is not None else ""
                _add_mixed_runs(
                    sp,
                    f"{sq_lbl} {sq_text}{sq_m_txt}",
                    font_name=font_name,
                    font_pt=max(9.5, layout["base_font"] - 0.5),
                    is_rtl_context=q_rtl or _contains_rtl_script(sq_text),
                )

    for sec in sections:
        sid = str(sec.get("section_id") or "")
        sec_qs = questions_by_sec.get(sid, [])
        if not sec_qs:
            continue
        if ql.get("show_section_headings", True):
            bp_sec = bp_sec_map.get(sid)
            choice_note = ""
            if bp_sec and bp_sec.get("is_compulsory") is False:
                choice_note = f" — Attempt any {bp_sec.get('questions_to_attempt')} of {bp_sec.get('total_questions')}"
            sec_title = str(sec.get("section_title") or sid)
            sec_marks = sec.get("section_marks")
            sec_marks_txt = f" ({sec_marks} Marks)" if show_marks and sec_marks is not None else ""
            hp = doc.add_paragraph()
            hp.paragraph_format.space_before = Pt(layout["para_spacing"])
            hp.paragraph_format.space_after = Pt(2)
            hp.paragraph_format.keep_with_next = True
            _add_mixed_runs(
                hp,
                f"{sec_title}{sec_marks_txt}{choice_note}",
                font_name=font_name,
                font_pt=layout["sec_font"],
                bold=True,
                is_rtl_context=is_rtl or _contains_rtl_script(sec_title),
            )

        sec_instr = str(sec.get("instructions") or "").strip()
        if sec_instr:
            ip = doc.add_paragraph()
            ip.paragraph_format.space_after = Pt(3)
            ip.paragraph_format.keep_with_next = True
            _add_mixed_runs(
                ip,
                sec_instr,
                font_name=font_name,
                font_pt=layout["instr_font"],
                italic=True,
                is_rtl_context=is_rtl or _contains_rtl_script(sec_instr),
            )

        for q in sec_qs:
            _write_question_block(q)

    for q in orphan_questions:
        _write_question_block(q)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))

    return {
        "format": "docx",
        "document_type": "student_paper",
        "page_size": "A4",
        "requested_a4_pages": target_a4_pages,
        "actual_page_count": None,
        "page_count_verified": False,
        "pagination_warning": (
            "Actual DOCX page count cannot be verified without a Word or LibreOffice rendering engine."
        ),
        "font_warning": font_warning,
        "applied_font_pt": layout["base_font"],
    }


def render_answer_key_docx(
    *,
    answer_key: list[Mapping[str, Any]],
    output_path: Path,
    template_config: Mapping[str, Any] | None = None,
    branding: Mapping[str, Any] | None = None,
    subject_config: Mapping[str, Any] | None = None,
    paper_meta: Mapping[str, Any] | None = None,
    logo_path: Path | None = None,
) -> dict[str, Any]:
    """Generate a separate editable Word (.docx) Answer Key document."""
    tpl = dict(template_config or build_default_template_config())
    brand = dict(branding or {})
    meta = dict(paper_meta or {})
    entries = [e for e in (answer_key or []) if isinstance(e, Mapping)]
    is_rtl = _resolve_is_rtl(tpl, subject_config, None)
    font_name, font_warning = _resolve_font_name(tpl, is_rtl=is_rtl)
    layout = _compute_docx_layout_params(tpl, target_a4_pages=None, question_count=len(entries))

    doc = docx.Document()
    _configure_a4_section(doc.sections[0], layout)
    _render_header_and_footer(
        doc,
        template_config=tpl,
        branding=brand,
        paper_meta=meta,
        layout=layout,
        font_name=font_name,
        is_rtl=is_rtl,
        logo_path=logo_path,
        subtitle_badge="Teacher Answer Key",
    )

    if not entries:
        ep = doc.add_paragraph()
        _add_mixed_runs(ep, "No answer key entries available for this revision.", font_name=font_name, font_pt=layout["base_font"])
    else:
        tbl = doc.add_table(rows=1, cols=4)
        tbl.style = "Table Grid"
        tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
        hdr = tbl.rows[0].cells
        for idx, htxt in enumerate(("Q#", "Section / Type", "Marks", "Marking Key / Correct Answer")):
            p = hdr[idx].paragraphs[0]
            _add_mixed_runs(p, htxt, font_name=font_name, font_pt=layout["instr_font"], bold=True)

        for entry in entries:
            row_cells = tbl.add_row().cells
            qnum = entry.get("question_number") or entry.get("question_id") or "-"
            sec_type = f"{entry.get('section_id') or '-'} ({entry.get('question_type') or '-'})"
            marks = str(entry.get("marks") if entry.get("marks") is not None else "-")
            _add_mixed_runs(row_cells[0].paragraphs[0], str(qnum), font_name=font_name, font_pt=layout["base_font"], bold=True)
            _add_mixed_runs(row_cells[1].paragraphs[0], sec_type, font_name=font_name, font_pt=layout["instr_font"])
            _add_mixed_runs(row_cells[2].paragraphs[0], marks, font_name=font_name, font_pt=layout["instr_font"])

            ans_p = row_cells[3].paragraphs[0]
            main_ans = str(entry.get("correct_answer") or "").strip()
            if main_ans:
                _add_mixed_runs(
                    ans_p,
                    main_ans,
                    font_name=font_name,
                    font_pt=layout["base_font"],
                    is_rtl_context=is_rtl or _contains_rtl_script(main_ans),
                )
            for sub in entry.get("subquestion_answers") or []:
                if not isinstance(sub, Mapping):
                    continue
                sp = row_cells[3].add_paragraph()
                sub_txt = f"{sub.get('label') or ''}: {sub.get('correct_answer') or ''}"
                _add_mixed_runs(
                    sp,
                    sub_txt,
                    font_name=font_name,
                    font_pt=max(9.5, layout["base_font"] - 0.5),
                    is_rtl_context=is_rtl or _contains_rtl_script(sub_txt),
                )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))

    return {
        "format": "docx",
        "document_type": "answer_key",
        "page_size": "A4",
        "requested_a4_pages": None,
        "actual_page_count": None,
        "page_count_verified": False,
        "pagination_warning": (
            "Actual DOCX page count cannot be verified without a Word or LibreOffice rendering engine."
        ),
        "font_warning": font_warning,
        "applied_font_pt": layout["base_font"],
    }
