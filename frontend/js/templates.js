(() => {
    const api = window.ExamCraftAPI;
    const viewer = window.ExamCraftPaperViewer;

    const alertEl = document.getElementById("templates-alert");
    const createBtn = document.getElementById("create-template-btn");
    const searchInput = document.getElementById("tpl-search-input");
    const categoryFilter = document.getElementById("tpl-category-filter");
    const subjectFilter = document.getElementById("tpl-subject-filter");
    const patternFilter = document.getElementById("tpl-pattern-filter");
    const typeFilter = document.getElementById("tpl-type-filter");
    const resetFiltersBtn = document.getElementById("tpl-reset-filters-btn");

    const loadingEl = document.getElementById("templates-loading");
    const emptyEl = document.getElementById("templates-empty");
    const gridEl = document.getElementById("templates-grid");

    const previewPanel = document.getElementById("template-preview-panel");
    const previewTitleEl = document.getElementById("template-preview-title");
    const previewContainer = document.getElementById("template-preview-container");
    const closePreviewBtn = document.getElementById("close-template-preview-btn");

    const versionsPanel = document.getElementById("template-versions-panel");
    const versionsTitleEl = document.getElementById("template-versions-title");
    const versionsTbody = document.getElementById("template-versions-tbody");
    const closeVersionsBtn = document.getElementById("close-template-versions-btn");

    const designerPanel = document.getElementById("template-designer-panel");
    const designerTitleEl = document.getElementById("template-designer-title");
    const designerForm = document.getElementById("template-designer-form");
    const designerLivePreview = document.getElementById("designer-live-preview-container");
    const designerSaveBtn = document.getElementById("designer-save-btn");
    const designerCancelBtn = document.getElementById("designer-cancel-btn");

    // Designer fields
    const dName = document.getElementById("designer-name");
    const dDesc = document.getElementById("designer-description");
    const dCategory = document.getElementById("designer-category");
    const dPattern = document.getElementById("designer-pattern");
    const dSubject = document.getElementById("designer-subject");
    const dClass = document.getElementById("designer-class");
    const dChangeNote = document.getElementById("designer-change-note");

    const dPageSize = document.getElementById("designer-page-size");
    const dOrientation = document.getElementById("designer-orientation");
    const dMarginTop = document.getElementById("designer-margin-top");
    const dMarginBottom = document.getElementById("designer-margin-bottom");
    const dMarginLeft = document.getElementById("designer-margin-left");
    const dMarginRight = document.getElementById("designer-margin-right");

    const dHdrSchoolName = document.getElementById("designer-hdr-school-name");
    const dHdrLogo = document.getElementById("designer-hdr-logo");
    const dHdrTitle = document.getElementById("designer-hdr-title");
    const dHdrSession = document.getElementById("designer-hdr-session");
    const dHdrClass = document.getElementById("designer-hdr-class");
    const dHdrSubject = document.getElementById("designer-hdr-subject");
    const dHdrStudentName = document.getElementById("designer-hdr-student-name");
    const dHdrRollNo = document.getElementById("designer-hdr-roll-number");
    const dHdrDate = document.getElementById("designer-hdr-date");
    const dHdrTime = document.getElementById("designer-hdr-time");
    const dHdrMarks = document.getElementById("designer-hdr-marks");

    const dFontFamily = document.getElementById("designer-font-family");
    const dSchoolSize = document.getElementById("designer-school-size");
    const dHeadingSize = document.getElementById("designer-heading-size");
    const dSecHeadingSize = document.getElementById("designer-sec-heading-size");
    const dQuestionSize = document.getElementById("designer-question-size");
    const dInstrSize = document.getElementById("designer-instruction-size");
    const dLineSpacing = document.getElementById("designer-line-spacing");
    const dParaSpacing = document.getElementById("designer-paragraph-spacing");

    const dFtrPageNumber = document.getElementById("designer-ftr-page-number");
    const dFtrSchoolName = document.getElementById("designer-ftr-school-name");
    const dFtrExamId = document.getElementById("designer-ftr-exam-id");
    const dFtrCustomText = document.getElementById("designer-ftr-custom-text");

    const dNumberingStyle = document.getElementById("designer-numbering-style");
    const dShowMarks = document.getElementById("designer-show-marks");
    const dShowSecHeadings = document.getElementById("designer-show-sec-headings");
    const dMcqLayout = document.getElementById("designer-mcq-layout");
    const dShortLayout = document.getElementById("designer-short-layout");
    const dLongLayout = document.getElementById("designer-long-layout");
    const dNumericalLayout = document.getElementById("designer-numerical-layout");
    const dAnswerLines = document.getElementById("designer-answer-lines");
    const dAnswerLineCount = document.getElementById("designer-answer-line-count");
    const dTableSupport = document.getElementById("designer-table-support");

    const dMathWorking = document.getElementById("designer-math-working");
    const dMathFormula = document.getElementById("designer-math-formula");
    const dEngComp = document.getElementById("designer-eng-comprehension");
    const dEngWriting = document.getElementById("designer-eng-writing");
    const dUrduDirection = document.getElementById("designer-urdu-direction");
    const dUrduAlignment = document.getElementById("designer-urdu-alignment");
    const dUrduNumbering = document.getElementById("designer-urdu-numbering");
    const dUrduScale = document.getElementById("designer-urdu-scale");
    const dSciDiagram = document.getElementById("designer-sci-diagram");
    const dSciTable = document.getElementById("designer-sci-table");
    const dCsCode = document.getElementById("designer-cs-code");
    const dCsOutput = document.getElementById("designer-cs-output");

    const dUseSchoolDefaults = document.getElementById("designer-use-school-defaults");
    const dCustomSchoolName = document.getElementById("designer-custom-school-name");
    const dCustomFooterText = document.getElementById("designer-custom-footer-text");

    let metaCache = null;
    let brandingCache = null;
    let editingTemplateId = null;

    function createEl(tag, className, text) {
        const el = document.createElement(tag);
        if (className) el.className = className;
        if (text !== undefined && text !== null) el.textContent = String(text);
        return el;
    }

    function showAlert(type, message) {
        alertEl.className = `alert alert-${type}`;
        alertEl.textContent = message;
        alertEl.hidden = false;
        alertEl.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }

    function hideAlert() {
        alertEl.hidden = true;
        alertEl.textContent = "";
    }

    function fillSelect(selectEl, items, emptyLabel, valueFn, labelFn) {
        selectEl.replaceChildren();
        const def = createEl("option", "", emptyLabel);
        def.value = "";
        selectEl.appendChild(def);
        (items || []).forEach((item) => {
            const opt = createEl("option", "", labelFn(item));
            opt.value = String(valueFn(item));
            selectEl.appendChild(opt);
        });
    }

    async function ensureMetadataAndBranding() {
        const [metaRes, brandRes] = await Promise.all([
            metaCache ? Promise.resolve({ data: metaCache }) : api.getTemplatesMeta(),
            window.ExamCraftBranding
                ? window.ExamCraftBranding.loadBranding().then((d) => ({ data: d }))
                : api.getBrandingSettings(),
        ]);

        brandingCache = brandRes.data || brandingCache;
        if (!metaCache && metaRes.data) {
            metaCache = metaRes.data;
            fillSelect(categoryFilter, metaCache.categories, "All Categories", (c) => c, (c) => c);
            fillSelect(subjectFilter, metaCache.subjects, "All Subjects", (s) => s.id, (s) => s.name);
            fillSelect(patternFilter, metaCache.examination_patterns, "All Patterns", (p) => p.id, (p) => p.name);

            fillSelect(dCategory, metaCache.categories, "Select category", (c) => c, (c) => c);
            fillSelect(dSubject, metaCache.subjects, "All / General Subjects", (s) => s.id, (s) => s.name);
            fillSelect(dPattern, metaCache.examination_patterns, "Any Pattern", (p) => p.id, (p) => p.name);
            fillSelect(dClass, metaCache.classes, "All Classes", (c) => c.id, (c) => c.name);
        }
    }

    function buildDesignerPayload() {
        const defaultCfg = (metaCache && metaCache.default_configuration) || {};
        const schemaVersion = defaultCfg.schema_version || "1.0";

        return {
            name: dName.value.trim(),
            description: dDesc.value.trim(),
            category: dCategory.value,
            examination_pattern_id: dPattern.value ? Number(dPattern.value) : null,
            subject_id: dSubject.value ? Number(dSubject.value) : null,
            class_id: dClass.value ? Number(dClass.value) : null,
            change_note: dChangeNote.value.trim(),
            configuration: {
                schema_version: schemaVersion,
                page: {
                    size: dPageSize.value,
                    orientation: dOrientation.value,
                    margins: {
                        top: Number(dMarginTop.value),
                        bottom: Number(dMarginBottom.value),
                        left: Number(dMarginLeft.value),
                        right: Number(dMarginRight.value),
                    },
                },
                header: {
                    show_school_name: Boolean(dHdrSchoolName.checked),
                    show_logo: Boolean(dHdrLogo.checked),
                    show_exam_title: Boolean(dHdrTitle.checked),
                    show_academic_session: Boolean(dHdrSession.checked),
                    show_class: Boolean(dHdrClass.checked),
                    show_subject: Boolean(dHdrSubject.checked),
                    show_student_name: Boolean(dHdrStudentName.checked),
                    show_roll_number: Boolean(dHdrRollNo.checked),
                    show_date: Boolean(dHdrDate.checked),
                    show_time_allowed: Boolean(dHdrTime.checked),
                    show_total_marks: Boolean(dHdrMarks.checked),
                },
                footer: {
                    show_page_number: Boolean(dFtrPageNumber.checked),
                    show_school_name: Boolean(dFtrSchoolName.checked),
                    show_exam_identifier: Boolean(dFtrExamId.checked),
                    custom_text: dFtrCustomText.value.trim(),
                },
                typography: {
                    school_name_size: Number(dSchoolSize.value),
                    heading_size: Number(dHeadingSize.value),
                    section_heading_size: Number(dSecHeadingSize.value),
                    question_size: Number(dQuestionSize.value),
                    instruction_size: Number(dInstrSize.value),
                    line_spacing: Number(dLineSpacing.value),
                    paragraph_spacing: Number(dParaSpacing.value),
                    font_family: dFontFamily.value,
                },
                question_layout: {
                    numbering_style: dNumberingStyle.value,
                    show_marks: Boolean(dShowMarks.checked),
                    show_section_headings: Boolean(dShowSecHeadings.checked),
                    mcq_layout: dMcqLayout.value,
                    short_question_layout: dShortLayout.value,
                    long_question_layout: dLongLayout.value,
                    numerical_layout: dNumericalLayout.value,
                    answer_lines: Boolean(dAnswerLines.checked),
                    answer_line_count: Number(dAnswerLineCount.value),
                    table_support: Boolean(dTableSupport.checked),
                },
                subject_options: {
                    math: {
                        working_space: Boolean(dMathWorking.checked),
                        formula_friendly: Boolean(dMathFormula.checked),
                        numerical_spacing: Boolean(dMathWorking.checked),
                    },
                    english: {
                        comprehension_layout: Boolean(dEngComp.checked),
                        grammar_section: Boolean(dEngComp.checked),
                        writing_space: Boolean(dEngWriting.checked),
                    },
                    urdu: {
                        direction: dUrduDirection.value,
                        alignment: dUrduAlignment.value,
                        numbering_style: dUrduNumbering.value,
                        urdu_font_scale: Number(dUrduScale.value),
                    },
                    science: {
                        diagram_space: Boolean(dSciDiagram.checked),
                        table_support: Boolean(dSciTable.checked),
                        definition_highlight: Boolean(dSciDiagram.checked),
                    },
                    computer_science: {
                        code_block_support: Boolean(dCsCode.checked),
                        output_question_support: Boolean(dCsOutput.checked),
                        table_support: true,
                    },
                },
                branding: {
                    use_school_defaults: Boolean(dUseSchoolDefaults.checked),
                    custom_school_name: dCustomSchoolName.value.trim() || null,
                    custom_footer_text: dCustomFooterText.value.trim() || null,
                },
            },
        };
    }

    function updateDesignerLivePreview() {
        if (designerPanel.hidden) return;
        const payload = buildDesignerPayload();
        const subjOption = dSubject.options[dSubject.selectedIndex];
        const subjCode =
            metaCache && payload.subject_id
                ? (metaCache.subjects.find((s) => s.id === payload.subject_id) || {}).code
                : "";
        const fakeTemplateObj = {
            name: payload.name || "Draft Custom Template",
            category: payload.category || "General Purpose",
            subject_code: subjCode || "",
            subject_name: subjOption ? subjOption.textContent : "",
            current_version: editingTemplateId ? "Next" : 1,
            configuration: payload.configuration,
        };
        viewer.renderTemplatePreviewSheet(fakeTemplateObj, brandingCache, designerLivePreview);
    }

    function populateDesignerForm(templateObj) {
        const cfg = (templateObj && templateObj.configuration) || (metaCache && metaCache.default_configuration) || {};
        const page = cfg.page || {};
        const margins = page.margins || {};
        const hdr = cfg.header || {};
        const ftr = cfg.footer || {};
        const typ = cfg.typography || {};
        const ql = cfg.question_layout || {};
        const so = cfg.subject_options || {};
        const br = cfg.branding || {};

        editingTemplateId = templateObj ? templateObj.id : null;
        designerTitleEl.textContent = editingTemplateId
            ? `Edit Custom Template — ${templateObj.name} (Currently v${templateObj.current_version})`
            : "Create New Custom Template";
        designerSaveBtn.textContent = editingTemplateId
            ? "Save as New Version"
            : "Create Custom Template";

        dName.value = templateObj ? templateObj.name : "";
        dDesc.value = templateObj ? templateObj.description : "";
        dCategory.value = templateObj ? templateObj.category : "School Examination";
        dPattern.value = templateObj && templateObj.examination_pattern_id ? String(templateObj.examination_pattern_id) : "";
        dSubject.value = templateObj && templateObj.subject_id ? String(templateObj.subject_id) : "";
        dClass.value = templateObj && templateObj.class_id ? String(templateObj.class_id) : "";
        dChangeNote.value = "";

        dPageSize.value = page.size || "A4";
        dOrientation.value = page.orientation || "portrait";
        dMarginTop.value = margins.top ?? 20;
        dMarginBottom.value = margins.bottom ?? 20;
        dMarginLeft.value = margins.left ?? 20;
        dMarginRight.value = margins.right ?? 20;

        dHdrSchoolName.checked = hdr.show_school_name !== false;
        dHdrLogo.checked = hdr.show_logo !== false;
        dHdrTitle.checked = hdr.show_exam_title !== false;
        dHdrSession.checked = hdr.show_academic_session !== false;
        dHdrClass.checked = hdr.show_class !== false;
        dHdrSubject.checked = hdr.show_subject !== false;
        dHdrStudentName.checked = hdr.show_student_name !== false;
        dHdrRollNo.checked = hdr.show_roll_number !== false;
        dHdrDate.checked = hdr.show_date !== false;
        dHdrTime.checked = hdr.show_time_allowed !== false;
        dHdrMarks.checked = hdr.show_total_marks !== false;

        dFontFamily.value = typ.font_family || "serif";
        dSchoolSize.value = typ.school_name_size ?? 18;
        dHeadingSize.value = typ.heading_size ?? 16;
        dSecHeadingSize.value = typ.section_heading_size ?? 14;
        dQuestionSize.value = typ.question_size ?? 12;
        dInstrSize.value = typ.instruction_size ?? 11;
        dLineSpacing.value = typ.line_spacing ?? 1.25;
        dParaSpacing.value = typ.paragraph_spacing ?? 6;

        dFtrPageNumber.checked = ftr.show_page_number !== false;
        dFtrSchoolName.checked = Boolean(ftr.show_school_name);
        dFtrExamId.checked = ftr.show_exam_identifier !== false;
        dFtrCustomText.value = ftr.custom_text || "";

        dNumberingStyle.value = ql.numbering_style || "numeric";
        dShowMarks.checked = ql.show_marks !== false;
        dShowSecHeadings.checked = ql.show_section_headings !== false;
        dMcqLayout.value = ql.mcq_layout || "two_column";
        dShortLayout.value = ql.short_question_layout || "standard";
        dLongLayout.value = ql.long_question_layout || "standard";
        dNumericalLayout.value = ql.numerical_layout || "standard";
        dAnswerLines.checked = Boolean(ql.answer_lines);
        dAnswerLineCount.value = ql.answer_line_count ?? 3;
        dTableSupport.checked = ql.table_support !== false;

        const math = so.math || {};
        const eng = so.english || {};
        const urd = so.urdu || {};
        const sci = so.science || {};
        const cs = so.computer_science || {};

        dMathWorking.checked = Boolean(math.working_space);
        dMathFormula.checked = Boolean(math.formula_friendly);
        dEngComp.checked = Boolean(eng.comprehension_layout);
        dEngWriting.checked = Boolean(eng.writing_space);
        dUrduDirection.value = urd.direction || "ltr";
        dUrduAlignment.value = urd.alignment || "left";
        dUrduNumbering.value = urd.numbering_style || "numeric";
        dUrduScale.value = urd.urdu_font_scale ?? 1.0;
        dSciDiagram.checked = Boolean(sci.diagram_space);
        dSciTable.checked = sci.table_support !== false;
        dCsCode.checked = Boolean(cs.code_block_support);
        dCsOutput.checked = Boolean(cs.output_question_support);

        dUseSchoolDefaults.checked = br.use_school_defaults !== false;
        dCustomSchoolName.value = br.custom_school_name || "";
        dCustomFooterText.value = br.custom_footer_text || "";

        designerPanel.hidden = false;
        updateDesignerLivePreview();
        designerPanel.scrollIntoView({ behavior: "smooth", block: "start" });
    }

    function openTemplatePreview(templateObj) {
        previewTitleEl.textContent = `Preview: ${templateObj.name} (v${templateObj.current_version})`;
        viewer.renderTemplatePreviewSheet(templateObj, brandingCache, previewContainer);
        previewPanel.hidden = false;
        previewPanel.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }

    async function openVersionHistory(templateObj) {
        hideAlert();
        try {
            const res = await api.getTemplateVersions(templateObj.id);
            const versions = res.data || [];
            versionsTitleEl.textContent = `Version History — ${templateObj.name}`;
            versionsTbody.replaceChildren();

            versions.forEach((v) => {
                const tr = document.createElement("tr");
                tr.appendChild(createEl("td", "", `v${v.version_number}`));
                tr.appendChild(createEl("td", "", v.created_at || "-"));
                tr.appendChild(createEl("td", "", v.change_note || "-"));
                tr.appendChild(
                    createEl("td", "", v.is_current ? "Current" : "Historical")
                );

                const actionTd = document.createElement("td");
                if (!templateObj.is_system && !v.is_current) {
                    const restoreBtn = createEl("button", "btn btn-ghost", "Restore as New Version");
                    restoreBtn.type = "button";
                    restoreBtn.addEventListener("click", async () => {
                        try {
                            const r = await api.restoreTemplateVersion(templateObj.id, v.version_number);
                            showAlert("success", r.message || `Restored v${v.version_number}.`);
                            await loadTemplates();
                            await openVersionHistory(r.data);
                        } catch (err) {
                            showAlert("error", err.message);
                        }
                    });
                    actionTd.appendChild(restoreBtn);
                } else {
                    actionTd.textContent = templateObj.is_system ? "System Protected" : "Active";
                }
                tr.appendChild(actionTd);
                versionsTbody.appendChild(tr);
            });

            versionsPanel.hidden = false;
            versionsPanel.scrollIntoView({ behavior: "smooth", block: "nearest" });
        } catch (error) {
            showAlert("error", `Failed to load version history: ${error.message}`);
        }
    }

    function renderTemplatesGrid(items) {
        gridEl.replaceChildren();
        if (!items || items.length === 0) {
            gridEl.hidden = true;
            emptyEl.hidden = false;
            return;
        }

        emptyEl.hidden = true;
        gridEl.hidden = false;

        items.forEach((tpl) => {
            const card = createEl("article", `template-card${tpl.is_active ? "" : " is-inactive"}`);

            const top = createEl("div");
            const badges = createEl("div", "template-card-badges");
            badges.appendChild(
                createEl(
                    "span",
                    tpl.is_system ? "badge-system" : "badge-custom",
                    tpl.is_system ? "System Template" : "Custom Template"
                )
            );
            badges.appendChild(createEl("span", "q-pill", tpl.category));
            badges.appendChild(createEl("span", "q-pill", `v${tpl.current_version}`));
            if (!tpl.is_active) {
                badges.appendChild(createEl("span", "badge-inactive", "Inactive"));
            }
            top.appendChild(badges);

            top.appendChild(createEl("h4", "", tpl.name));
            const scopeParts = [
                tpl.examination_pattern_name || "Any Pattern",
                tpl.subject_name || "All Subjects",
                tpl.class_name || "All Classes",
            ];
            top.appendChild(createEl("p", "template-card-meta", scopeParts.join(" · ")));
            top.appendChild(
                createEl("p", "template-card-meta", tpl.description || "No description provided.")
            );

            const actions = createEl("div", "template-card-actions");

            const previewBtn = createEl("button", "btn btn-ghost", "Preview");
            previewBtn.type = "button";
            previewBtn.addEventListener("click", () => openTemplatePreview(tpl));
            actions.appendChild(previewBtn);

            if (tpl.is_active) {
                const selectBtn = createEl("button", "btn btn-primary", "Select for Paper");
                selectBtn.type = "button";
                selectBtn.addEventListener("click", () => {
                    if (window.ExamCraftGenerator && window.ExamCraftGenerator.selectTemplateForPaper) {
                        window.ExamCraftGenerator.selectTemplateForPaper(tpl.id);
                    }
                    if (window.ExamCraftApp && window.ExamCraftApp.navigateTo) {
                        window.ExamCraftApp.navigateTo("generator");
                    }
                });
                actions.appendChild(selectBtn);
            }

            if (!tpl.is_system) {
                const editBtn = createEl("button", "btn btn-secondary", "Edit");
                editBtn.type = "button";
                editBtn.addEventListener("click", () => populateDesignerForm(tpl));
                actions.appendChild(editBtn);
            }

            const dupBtn = createEl("button", "btn btn-ghost", "Duplicate");
            dupBtn.type = "button";
            dupBtn.addEventListener("click", async () => {
                hideAlert();
                try {
                    const res = await api.duplicateTemplate(tpl.id);
                    showAlert("success", res.message || `Duplicated template "${tpl.name}".`);
                    await loadTemplates();
                    populateDesignerForm(res.data);
                } catch (err) {
                    showAlert("error", err.message);
                }
            });
            actions.appendChild(dupBtn);

            const versBtn = createEl("button", "btn btn-ghost", "Versions");
            versBtn.type = "button";
            versBtn.addEventListener("click", () => openVersionHistory(tpl));
            actions.appendChild(versBtn);

            const toggleBtn = createEl(
                "button",
                "btn btn-ghost",
                tpl.is_active ? "Deactivate" : "Activate"
            );
            toggleBtn.type = "button";
            toggleBtn.addEventListener("click", async () => {
                hideAlert();
                try {
                    const res = tpl.is_active
                        ? await api.deactivateTemplate(tpl.id)
                        : await api.activateTemplate(tpl.id);
                    showAlert("success", res.message || "Template status updated.");
                    await loadTemplates();
                } catch (err) {
                    showAlert("error", err.message);
                }
            });
            actions.appendChild(toggleBtn);

            if (!tpl.is_system) {
                const delBtn = createEl("button", "btn btn-danger-outline", "Delete");
                delBtn.type = "button";
                delBtn.addEventListener("click", async () => {
                    if (!window.confirm(`Delete custom template "${tpl.name}"? This cannot be undone.`)) {
                        return;
                    }
                    hideAlert();
                    try {
                        const res = await api.deleteTemplate(tpl.id);
                        if (editingTemplateId === tpl.id) {
                            designerPanel.hidden = true;
                            editingTemplateId = null;
                        }
                        showAlert("success", res.message || `Deleted "${tpl.name}".`);
                        await loadTemplates();
                    } catch (err) {
                        showAlert("error", err.message);
                    }
                });
                actions.appendChild(delBtn);
            }

            card.append(top, actions);
            gridEl.appendChild(card);
        });
    }

    async function loadTemplates() {
        loadingEl.hidden = false;
        emptyEl.hidden = true;
        gridEl.hidden = true;

        try {
            const filters = {
                search: searchInput.value.trim(),
                category: categoryFilter.value,
                subject_id: subjectFilter.value,
                pattern_id: patternFilter.value,
                is_system: typeFilter.value,
            };
            const res = await api.listTemplates(filters);
            renderTemplatesGrid(res.data || []);
        } catch (error) {
            showAlert("error", `Failed to load examination templates: ${error.message}`);
        } finally {
            loadingEl.hidden = true;
        }
    }

    async function handleDesignerSubmit(event) {
        event.preventDefault();
        hideAlert();

        const payload = buildDesignerPayload();
        if (!payload.name) {
            showAlert("error", "Template Name is required.");
            return;
        }

        designerSaveBtn.disabled = true;
        try {
            const res = editingTemplateId
                ? await api.updateTemplate(editingTemplateId, payload)
                : await api.createTemplate(payload);
            showAlert("success", res.message || "Template saved successfully.");
            designerPanel.hidden = true;
            editingTemplateId = null;
            await loadTemplates();
            openTemplatePreview(res.data);
        } catch (error) {
            showAlert("error", error.message || "Failed to save template.");
        } finally {
            designerSaveBtn.disabled = false;
        }
    }

    async function initTemplates() {
        await ensureMetadataAndBranding();
        await loadTemplates();
    }

    createBtn.addEventListener("click", async () => {
        await ensureMetadataAndBranding();
        populateDesignerForm(null);
    });

    designerForm.addEventListener("submit", handleDesignerSubmit);
    designerForm.addEventListener("input", updateDesignerLivePreview);
    designerForm.addEventListener("change", updateDesignerLivePreview);

    designerCancelBtn.addEventListener("click", () => {
        designerPanel.hidden = true;
        editingTemplateId = null;
    });

    closePreviewBtn.addEventListener("click", () => {
        previewPanel.hidden = true;
    });

    closeVersionsBtn.addEventListener("click", () => {
        versionsPanel.hidden = true;
    });

    [searchInput, categoryFilter, subjectFilter, patternFilter, typeFilter].forEach((el) => {
        el.addEventListener("input", loadTemplates);
        el.addEventListener("change", loadTemplates);
    });

    resetFiltersBtn.addEventListener("click", () => {
        searchInput.value = "";
        categoryFilter.value = "";
        subjectFilter.value = "";
        patternFilter.value = "";
        typeFilter.value = "";
        loadTemplates();
    });

    window.ExamCraftTemplates = {
        initTemplates,
        loadTemplates,
    };
})();
