(() => {
    const api = window.ExamCraftAPI;
    const viewer = window.ExamCraftPaperViewer;

    const form = document.getElementById("paper-config-form");
    const alertEl = document.getElementById("generator-alert");
    const providerBadgeEl = document.getElementById("llm-provider-badge");
    const providerBadgeTextEl = document.getElementById("llm-provider-badge-text");

    const classSelect = document.getElementById("config-class");
    const subjectSelect = document.getElementById("config-subject");
    const subjectHint = document.getElementById("subject-hint");
    const curriculumSelect = document.getElementById("config-curriculum");
    const patternSelect = document.getElementById("config-pattern");
    const titleInput = document.getElementById("config-title");
    const sessionInput = document.getElementById("config-session");
    const marksInput = document.getElementById("config-marks");
    const timeInput = document.getElementById("config-time");
    const difficultySelect = document.getElementById("config-difficulty");
    const mcqInput = document.getElementById("config-mcq");
    const shortInput = document.getElementById("config-short");
    const longInput = document.getElementById("config-long");
    const targetA4PagesSelect = document.getElementById("config-target-a4-pages");
    const instructionsInput = document.getElementById("config-instructions");

    const genTemplateSelect = document.getElementById("gen-template-select");
    const genSelectedTemplateBadge = document.getElementById("gen-selected-template-badge");
    const genPreviewTemplateBtn = document.getElementById("gen-preview-template-btn");
    const genSaveTemplateLinkBtn = document.getElementById("gen-save-template-link-btn");
    const genTemplatePreviewWrap = document.getElementById("gen-template-preview-wrap");
    const genTemplatePreviewContainer = document.getElementById("gen-template-preview-container");
    const closeGenTemplatePreviewBtn = document.getElementById("close-gen-template-preview-btn");

    const genMcqMarksInput = document.getElementById("gen-mcq-marks");
    const genShortMarksInput = document.getElementById("gen-short-marks");
    const genLongMarksInput = document.getElementById("gen-long-marks");
    const genNumericalMarksInput = document.getElementById("gen-numerical-marks");
    const genChaptersInput = document.getElementById("gen-chapters-input");
    const genCustomInstructionsInput = document.getElementById("gen-custom-instructions");
    const genMaxDistanceInput = document.getElementById("gen-max-distance");
    const genCustomSectionsInput = document.getElementById("gen-custom-sections");
    const genAllowSuppCheckbox = document.getElementById("gen-allow-supplementary");
    const suppWarningBanner = document.getElementById("supplementary-compliance-warning");
    const marksPreviewBox = document.getElementById("marks-preview-box");

    const scopeReadinessBox = document.getElementById("scope-readiness-box");
    const chapterToolbarEl = document.getElementById("chapter-selection-toolbar");
    const chapterSummaryEl = document.getElementById("chapter-selection-summary");
    const selectAllChaptersBtn = document.getElementById("select-all-chapters-btn");
    const clearChaptersBtn = document.getElementById("clear-chapters-btn");
    const chapterContainerEl = document.getElementById("chapter-selection-container");

    const submitBtn = document.getElementById("submit-config-btn");
    const generateBtn = document.getElementById("generate-paper-btn");
    const resetBtn = document.getElementById("reset-form-btn");
    const cancelEditConfigBtn = document.getElementById("cancel-edit-config-btn");
    const editingConfigBanner = document.getElementById("editing-config-banner");
    const editingConfigBannerText = document.getElementById("editing-config-banner-text");

    const statusPanelEl = document.getElementById("generation-status-panel");
    const statusMsgEl = document.getElementById("generation-status-message");
    const statusDetailsEl = document.getElementById("generation-status-details");
    const retryGenerateBtn = document.getElementById("retry-generate-btn");

    const refreshConfigsBtn = document.getElementById("refresh-configs-btn");
    const configsLoadingEl = document.getElementById("configs-loading");
    const configsEmptyEl = document.getElementById("configs-empty");
    const configsTableWrapEl = document.getElementById("configs-table-wrap");
    const configsTableBodyEl = document.getElementById("configs-table-body");

    const detailPanelEl = document.getElementById("config-detail-panel");
    const detailTitleEl = document.getElementById("detail-title");
    const detailGridEl = document.getElementById("detail-grid");
    const detailGenerateBtn = document.getElementById("detail-generate-btn");
    const closeDetailBtn = document.getElementById("close-detail-btn");

    const viewerElements = {
        outputSection: document.getElementById("paper-output-section"),
        complianceBanner: document.getElementById("paper-compliance-banner"),
        diagnosticsBox: document.getElementById("paper-diagnostics-box"),
        blueprintSummaryBox: document.getElementById("paper-blueprint-summary"),
        tokenUsageBox: document.getElementById("paper-token-usage"),
        sourceAttributionBox: document.getElementById("paper-source-attribution"),
        tabStudentPaper: document.getElementById("tab-student-paper"),
        tabAnswerKey: document.getElementById("tab-answer-key"),
        printStudentPaperBtn: document.getElementById("print-student-paper-btn"),
        printAnswerKeyBtn: document.getElementById("print-answer-key-btn"),
        openPaperEditorBtn: document.getElementById("open-paper-editor-btn"),
        studentPaperContainer: document.getElementById("student-paper-container"),
        answerKeyContainer: document.getElementById("answer-key-container"),
    };

    let referenceDataLoaded = false;
    let referenceSectionStatus = {
        classes: false,
        curricula: false,
        patterns: false,
    };
    let initInFlightPromise = null;
    let selectedConfig = null;
    let isGenerating = false;
    const LAST_PAPER_STORAGE_KEY = "examcraft_last_saved_paper_id";
    let lastGenerationRequest = null;
    let lastGeneratedResponse = null;

    function getStoredLastPaperId() {
        try {
            const raw = window.localStorage.getItem(LAST_PAPER_STORAGE_KEY);
            const parsed = Number(raw);
            return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
        } catch {
            return null;
        }
    }

    function setStoredLastPaperId(paperId) {
        try {
            if (paperId && Number.isInteger(Number(paperId)) && Number(paperId) > 0) {
                window.localStorage.setItem(LAST_PAPER_STORAGE_KEY, String(paperId));
            } else {
                window.localStorage.removeItem(LAST_PAPER_STORAGE_KEY);
            }
        } catch {
            // Storage unavailable
        }
    }
    let currentHasAnswerKey = false;
    let availableTemplatesCache = [];
    let generatorBrandingCache = null;
    let pendingSelectTemplateId = null;
    let currentScopeSummary = null;
    let preselectedChapterIds = [];
    let editingConfigId = null;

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

    function clearFieldErrors() {
        form.querySelectorAll(".field-error").forEach((el) => {
            el.textContent = "";
        });
    }

    function setFieldError(fieldName, message) {
        const errorNode = form.querySelector(`[data-error-for="${fieldName}"]`);
        if (errorNode) {
            errorNode.textContent = message;
        }
    }

    function populateSelect(selectEl, items, placeholder, labelFn) {
        if (!selectEl) return;
        selectEl.textContent = "";
        const defaultOpt = document.createElement("option");
        defaultOpt.value = "";
        defaultOpt.textContent = placeholder;
        selectEl.appendChild(defaultOpt);

        const safeItems = Array.isArray(items) ? items : [];
        safeItems.forEach((item) => {
            if (!item || item.id === undefined || item.id === null) return;
            const opt = document.createElement("option");
            opt.value = String(item.id);
            opt.textContent = String(labelFn(item) ?? item.id);
            selectEl.appendChild(opt);
        });
    }

    async function refreshProviderStatus() {
        if (!providerBadgeEl || !providerBadgeTextEl) return;
        providerBadgeEl.className = "status-pill status-checking";
        providerBadgeTextEl.textContent = "Checking LLM provider...";
        try {
            const res = await api.getLLMProviderStatus();
            const info = res && res.data && typeof res.data === "object" ? res.data : null;
            if (!info) {
                providerBadgeEl.className = "status-pill status-disconnected";
                providerBadgeTextEl.textContent = "LLM Status Unavailable (Invalid payload)";
                return;
            }
            if (info.configured) {
                providerBadgeEl.className = "status-pill status-connected";
                providerBadgeTextEl.textContent = `LLM Ready: ${info.provider} (${info.model || "default"})`;
            } else {
                providerBadgeEl.className = "status-pill status-disconnected";
                providerBadgeTextEl.textContent = "LLM Not Configured";
            }
        } catch (error) {
            providerBadgeEl.className = "status-pill status-disconnected";
            providerBadgeTextEl.textContent =
                error && error.message
                    ? `LLM Status Unavailable (${error.message})`
                    : "LLM Status Unavailable";
        }
    }

    async function loadSingleDropdown({
        key,
        selectEl,
        fetcher,
        loadingLabel,
        placeholderLabel,
        emptyLabel,
        errorLabel,
        labelFn,
    }) {
        if (!selectEl) return { ok: false, key, error: `${key} select element missing.` };
        selectEl.disabled = true;
        populateSelect(selectEl, [], loadingLabel, labelFn);

        try {
            const response = await fetcher();
            if (!response || !Array.isArray(response.data)) {
                throw new Error(`Invalid ${key} response structure from backend.`);
            }
            const items = response.data;
            if (items.length === 0) {
                populateSelect(selectEl, [], emptyLabel, labelFn);
                selectEl.disabled = true;
                referenceSectionStatus[key] = true;
                return { ok: true, key, empty: true };
            }
            populateSelect(selectEl, items, placeholderLabel, labelFn);
            selectEl.disabled = false;
            referenceSectionStatus[key] = true;
            return { ok: true, key, count: items.length };
        } catch (error) {
            populateSelect(selectEl, [], errorLabel, labelFn);
            selectEl.disabled = true;
            referenceSectionStatus[key] = false;
            return {
                ok: false,
                key,
                error: error && error.message ? error.message : `Failed to load ${key}.`,
            };
        }
    }

    async function loadReferenceDropdowns() {
        const tasks = [];
        if (!referenceSectionStatus.classes) {
            tasks.push(
                loadSingleDropdown({
                    key: "classes",
                    selectEl: classSelect,
                    fetcher: () => api.getClasses(),
                    loadingLabel: "Loading classes...",
                    placeholderLabel: "Select class",
                    emptyLabel: "No classes available",
                    errorLabel: "Failed to load classes",
                    labelFn: (item) => item.name,
                })
            );
        }
        if (!referenceSectionStatus.curricula) {
            tasks.push(
                loadSingleDropdown({
                    key: "curricula",
                    selectEl: curriculumSelect,
                    fetcher: () => api.getCurricula(),
                    loadingLabel: "Loading curricula...",
                    placeholderLabel: "Select curriculum",
                    emptyLabel: "No curricula available",
                    errorLabel: "Failed to load curricula",
                    labelFn: (item) => item.name,
                })
            );
        }
        if (!referenceSectionStatus.patterns) {
            tasks.push(
                loadSingleDropdown({
                    key: "patterns",
                    selectEl: patternSelect,
                    fetcher: () => api.getExaminationPatterns(),
                    loadingLabel: "Loading patterns...",
                    placeholderLabel: "Select examination pattern",
                    emptyLabel: "No examination patterns available",
                    errorLabel: "Failed to load patterns",
                    labelFn: (item) => item.name,
                })
            );
        }

        if (tasks.length === 0) {
            referenceDataLoaded = true;
            return;
        }

        const results = await Promise.all(tasks);
        const failures = results.filter((r) => r && !r.ok);
        referenceDataLoaded =
            referenceSectionStatus.classes &&
            referenceSectionStatus.curricula &&
            referenceSectionStatus.patterns;

        if (failures.length > 0) {
            const detailMsg = failures.map((f) => `${f.key}: ${f.error}`).join("; ");
            showAlert("error", `Unable to load reference options (${detailMsg})`);
        }
    }

    async function handleClassChange(options = {}) {
        const preserveSubject = Boolean(options && options.preserveSubject);
        const prevSubjectId = preserveSubject ? subjectSelect.value : "";
        if (!preserveSubject) {
            selectedConfig = null;
        }
        const classId = classSelect.value;
        setFieldError("class_id", "");
        setFieldError("subject_id", "");

        if (!classId) {
            subjectSelect.disabled = true;
            populateSelect(subjectSelect, [], "Select a class first", (item) => item.name);
            subjectHint.textContent = "Subjects load dynamically for the selected class.";
            return;
        }

        subjectSelect.disabled = true;
        populateSelect(subjectSelect, [], "Loading subjects...", (item) => item.name);
        subjectHint.textContent = "Fetching configured subjects...";

        try {
            const response = await api.getClassSubjects(classId);
            const subjects = response.data || [];

            if (subjects.length === 0) {
                populateSelect(
                    subjectSelect,
                    [],
                    "No subjects configured for this class",
                    (item) => item.name
                );
                subjectSelect.disabled = true;
                subjectHint.textContent =
                    "No subjects are mapped to this class yet. Configure subjects under Settings.";
                return;
            }

            populateSelect(
                subjectSelect,
                subjects,
                "Select subject",
                (item) => item.display_name || item.name
            );
            subjectSelect.disabled = false;
            if (
                preserveSubject &&
                prevSubjectId &&
                subjects.some((item) => String(item.id) === String(prevSubjectId))
            ) {
                subjectSelect.value = String(prevSubjectId);
            }
            subjectHint.textContent = `${subjects.length} subject(s) configured for this class.`;
        } catch (error) {
            populateSelect(subjectSelect, [], "Failed to load subjects", (item) => item.name);
            subjectSelect.disabled = true;
            subjectHint.textContent = error.message;
        }
    }

    function parseWholeNumber(raw) {
        if (raw === "" || raw === null || raw === undefined) return null;
        const num = Number(raw);
        if (!Number.isInteger(num)) return NaN;
        return num;
    }

    function readSectionMarksOverrides() {
        const marks = {};
        const pairs = [
            ["mcq_marks", genMcqMarksInput.value],
            ["short_marks", genShortMarksInput.value],
            ["long_marks", genLongMarksInput.value],
            ["numerical_marks", genNumericalMarksInput.value],
        ];
        pairs.forEach(([key, raw]) => {
            const parsed = parseWholeNumber(String(raw || "").trim());
            if (parsed !== null && Number.isInteger(parsed) && parsed > 0) {
                marks[key] = parsed;
            }
        });
        return marks;
    }

    function getActiveMarksPreviewSnapshot() {
        if (selectedConfig) {
            return selectedConfig;
        }
        return {
            title: titleInput.value.trim() || "Current Form Draft",
            total_marks: parseWholeNumber(marksInput.value),
            mcq_count: parseWholeNumber(mcqInput.value) || 0,
            short_question_count: parseWholeNumber(shortInput.value) || 0,
            long_question_count: parseWholeNumber(longInput.value) || 0,
        };
    }

    function updateMarksPreview() {
        const snapshot = getActiveMarksPreviewSnapshot();
        const sectionMarks = readSectionMarksOverrides();
        const customSectionsText = genCustomSectionsInput.value;

        if (snapshot.total_marks === null && Object.keys(sectionMarks).length === 0 && !String(customSectionsText || "").trim()) {
            marksPreviewBox.className = "marks-preview-box is-match";
            const msgEl = document.createElement("div");
            msgEl.textContent = "Total Marks: Optional / Unmarked (leave blank to generate without marks, or enter Total Marks above).";
            marksPreviewBox.appendChild(msgEl);
            return;
        }

        const preview = viewer.computeBlueprintMarksPreview(snapshot, {
            sectionMarks,
            customSectionsText,
        });

        marksPreviewBox.replaceChildren();
        const sourceLabel = selectedConfig
            ? `Active Saved Config #${selectedConfig.id}: "${selectedConfig.title}"`
            : "Current Form Draft";

        const headerEl = document.createElement("div");
        headerEl.textContent = sourceLabel;
        headerEl.style.fontSize = "0.8rem";
        headerEl.style.marginBottom = "4px";
        marksPreviewBox.appendChild(headerEl);

        if (!preview.validPreview) {
            marksPreviewBox.className = "marks-preview-box is-error";
            const msgEl = document.createElement("div");
            msgEl.textContent = preview.errorMessage;
            marksPreviewBox.appendChild(msgEl);
            return;
        }

        const metrics = document.createElement("div");
        metrics.className = "marks-preview-metrics";
        const printedSpan = document.createElement("span");
        printedSpan.textContent = `Printed Marks: ${preview.printedMarks}`;
        const attemptedSpan = document.createElement("span");
        attemptedSpan.textContent = `Attempted Marks: ${preview.attemptedMarks}`;
        const targetSpan = document.createElement("span");
        targetSpan.textContent = `Configured Total Marks: ${preview.configuredTotalMarks ?? "-"}`;
        metrics.append(printedSpan, attemptedSpan, targetSpan);
        marksPreviewBox.appendChild(metrics);

        const noteEl = document.createElement("div");
        if (preview.hasOptionalSections) {
            noteEl.textContent = preview.matchesTotal
                ? `Optional sections active: students attempt ${preview.attemptedMarks} marks out of ${preview.printedMarks} printed marks (matches total_marks).`
                : `Optional sections active: attempted marks (${preview.attemptedMarks}, printed=${preview.printedMarks}) do not equal configured total_marks (${preview.configuredTotalMarks ?? "-"}).`;
        } else if (preview.matchesTotal) {
            noteEl.textContent = `Compulsory sections: printed marks and attempted marks both equal configured total_marks (${preview.configuredTotalMarks}).`;
        } else {
            noteEl.textContent = `Mismatch: computed attempted marks (${preview.attemptedMarks}, printed=${preview.printedMarks}) do not equal configured total_marks (${preview.configuredTotalMarks ?? "-"}). Adjust section marks overrides or custom sections.`;
        }
        marksPreviewBox.appendChild(noteEl);

        marksPreviewBox.className = preview.matchesTotal
            ? "marks-preview-box is-match"
            : "marks-preview-box is-mismatch";
    }

    function updateSupplementaryWarningVisibility() {
        suppWarningBanner.hidden = !genAllowSuppCheckbox.checked;
    }

    function validateForm() {
        clearFieldErrors();
        const errors = {};

        const classId = parseWholeNumber(classSelect.value);
        const subjectId = parseWholeNumber(subjectSelect.value);
        const curriculumId = parseWholeNumber(curriculumSelect.value);
        const patternId = parseWholeNumber(patternSelect.value);
        const title = titleInput.value.trim();
        const academicSession = sessionInput.value.trim();
        const totalMarks = parseWholeNumber(marksInput.value);
        const timeAllowed = parseWholeNumber(timeInput.value);
        const difficultyLevel = difficultySelect.value;
        const mcqCount = parseWholeNumber(mcqInput.value);
        const shortCount = parseWholeNumber(shortInput.value);
        const longCount = parseWholeNumber(longInput.value);
        const rawTargetPages = targetA4PagesSelect ? targetA4PagesSelect.value : "";
        const targetA4Pages = rawTargetPages ? parseWholeNumber(rawTargetPages) : null;
        const instructions = instructionsInput.value.trim();

        if (!classId || classId <= 0) errors.class_id = "Please select a class.";
        if (!subjectId || subjectId <= 0) {
            errors.subject_id = subjectSelect.disabled
                ? "Selected class has no configured subject."
                : "Please select a subject.";
        }
        if (!curriculumId || curriculumId <= 0) errors.curriculum_id = "Please select a curriculum.";
        if (!patternId || patternId <= 0) errors.pattern_id = "Please select an examination pattern.";
        if (!title) errors.title = "Examination title is required.";
        if (!academicSession) errors.academic_session = "Academic session is required.";

        const rawMarksStr = String(marksInput.value || "").trim();
        if (rawMarksStr !== "" && (totalMarks === null || Number.isNaN(totalMarks) || totalMarks <= 0 || totalMarks > 500)) {
            errors.total_marks = "Total marks must be a whole number between 1 and 500.";
        }
        if (timeAllowed === null || Number.isNaN(timeAllowed) || timeAllowed < 5 || timeAllowed > 360) {
            errors.time_allowed_minutes = "Time allowed must be between 5 and 360 minutes.";
        }
        if (!difficultyLevel) {
            errors.difficulty_level = "Please select a difficulty level.";
        }

        if (mcqCount === null || Number.isNaN(mcqCount) || mcqCount < 0) {
            errors.mcq_count = "MCQs must be 0 or greater.";
        }
        if (shortCount === null || Number.isNaN(shortCount) || shortCount < 0) {
            errors.short_question_count = "Short questions must be 0 or greater.";
        }
        if (longCount === null || Number.isNaN(longCount) || longCount < 0) {
            errors.long_question_count = "Long questions must be 0 or greater.";
        }

        if (
            !errors.mcq_count &&
            !errors.short_question_count &&
            !errors.long_question_count &&
            mcqCount + shortCount + longCount <= 0
        ) {
            errors.question_counts = "Specify at least 1 question (MCQ, short, or long).";
        }

        Object.entries(errors).forEach(([field, msg]) => setFieldError(field, msg));

        if (Object.keys(errors).length > 0) {
            return null;
        }

        return {
            class_id: classId,
            subject_id: subjectId,
            curriculum_id: curriculumId,
            pattern_id: patternId,
            title,
            academic_session: academicSession,
            total_marks: totalMarks,
            time_allowed_minutes: timeAllowed,
            difficulty_level: difficultyLevel,
            mcq_count: mcqCount,
            short_question_count: shortCount,
            long_question_count: longCount,
            target_a4_pages: targetA4Pages,
            instructions,
        };
    }

    function getSelectedChaptersFromUI() {
        if (!chapterContainerEl) {
            return { chapterIds: [], chapterTitles: [] };
        }
        const checked = Array.from(
            chapterContainerEl.querySelectorAll('input[type="checkbox"]:checked')
        );
        const chapterIds = [];
        const chapterTitles = [];
        checked.forEach((cb) => {
            const cid = Number(cb.dataset.chapterId);
            const title = String(cb.dataset.chapterTitle || "").trim();
            if (Number.isInteger(cid) && cid > 0) {
                chapterIds.push(cid);
            }
            if (title) {
                chapterTitles.push(title);
            }
        });
        return { chapterIds, chapterTitles };
    }

    function updateChapterSelectionSummary() {
        if (!chapterSummaryEl || !chapterContainerEl) return;
        const total = chapterContainerEl.querySelectorAll('input[type="checkbox"]').length;
        const { chapterTitles } = getSelectedChaptersFromUI();
        chapterSummaryEl.textContent =
            chapterTitles.length > 0
                ? `${chapterTitles.length} of ${total} chapter(s) selected: ${chapterTitles.join(", ")}`
                : `0 of ${total} chapter(s) selected (leave all unchecked to cover entire active syllabus scope).`;
    }

    function renderScopeReadinessAndChapters(summary, selectedIdsOverride = null) {
        currentScopeSummary = summary;
        if (!scopeReadinessBox || !chapterContainerEl || !chapterToolbarEl) return;

        scopeReadinessBox.replaceChildren();
        if (!summary) {
            scopeReadinessBox.className = "phase-notice";
            const st = document.createElement("strong");
            st.textContent = "Select Class, Subject, and Curriculum above";
            const p = document.createElement("p");
            p.textContent =
                "ExamCraft AI will automatically reuse previously uploaded syllabus and textbook documents and display discovered chapters here.";
            scopeReadinessBox.append(st, p);
            chapterToolbarEl.hidden = true;
            chapterContainerEl.hidden = true;
            chapterContainerEl.replaceChildren();
            return;
        }

        const scenarioTitles = {
            syllabus_and_textbook: "Scenario A Ready — Official Syllabus + Textbook Active",
            syllabus_only: "Scenario B — Official Syllabus Only (No Textbook Active)",
            textbook_or_supplementary_only: "Scenario C — Textbook / Notes Only (No Official Syllabus)",
            no_documents: "No Reusable Documents Found for Selected Scope",
        };
        const scenarioClasses = {
            syllabus_and_textbook: "phase-notice is-ready",
            syllabus_only: "phase-notice is-warn",
            textbook_or_supplementary_only: "phase-notice is-warn",
            no_documents: "phase-notice is-missing",
        };

        scopeReadinessBox.className = scenarioClasses[summary.scenario] || "phase-notice";
        const heading = document.createElement("strong");
        heading.textContent = scenarioTitles[summary.scenario] || "Reference Document Status";
        scopeReadinessBox.appendChild(heading);

        const docs = Array.isArray(summary.active_documents) ? summary.active_documents : [];
        if (docs.length > 0) {
            const pDocs = document.createElement("p");
            const desc = docs
                .map((d) => `${d.original_filename} (${d.document_type}, v${d.version_number ?? 1}, ${d.vectors_count ?? 0} vectors)`)
                .join(" · ");
            pDocs.textContent = `Automatically reusing active documents: ${desc}`;
            scopeReadinessBox.appendChild(pDocs);
        }

        const warnings = Array.isArray(summary.warnings) ? summary.warnings : [];
        warnings.forEach((w) => {
            const pw = document.createElement("p");
            pw.textContent = w;
            pw.style.marginTop = "6px";
            scopeReadinessBox.appendChild(pw);
        });

        const chapters = Array.isArray(summary.chapters) ? summary.chapters : [];
        chapterContainerEl.replaceChildren();
        if (chapters.length === 0) {
            chapterToolbarEl.hidden = true;
            chapterContainerEl.hidden = true;
            return;
        }

        const chosenSet = new Set(
            (Array.isArray(selectedIdsOverride) ? selectedIdsOverride : preselectedChapterIds).map(Number)
        );

        chapters.forEach((ch) => {
            const labelEl = document.createElement("label");
            labelEl.className = "chapter-check-item";

            const cb = document.createElement("input");
            cb.type = "checkbox";
            cb.dataset.chapterId = String(ch.chapter_id);
            cb.dataset.chapterTitle = String(ch.chapter_title);
            const allIds = Array.isArray(ch.chapter_ids) ? ch.chapter_ids.map(Number) : [Number(ch.chapter_id)];
            cb.checked = allIds.some((idVal) => chosenSet.has(idVal));
            cb.addEventListener("change", updateChapterSelectionSummary);

            const titleSpan = document.createElement("span");
            titleSpan.className = "chapter-check-title";
            titleSpan.textContent = ch.chapter_title;

            const badgeSpan = document.createElement("span");
            badgeSpan.className = "chapter-source-pill";
            if (ch.in_syllabus && ch.in_textbook) {
                badgeSpan.textContent = `Syllabus + Textbook (${ch.chunk_count} chunks)`;
            } else if (ch.in_syllabus) {
                badgeSpan.textContent = `Syllabus Only (${ch.chunk_count} chunks)`;
            } else if (ch.in_textbook) {
                badgeSpan.textContent = `Textbook Only (${ch.chunk_count} chunks)`;
            } else {
                badgeSpan.textContent = `Notes / Ref (${ch.chunk_count} chunks)`;
            }

            labelEl.append(cb, titleSpan, badgeSpan);
            chapterContainerEl.appendChild(labelEl);
        });

        chapterToolbarEl.hidden = false;
        chapterContainerEl.hidden = false;
        updateChapterSelectionSummary();
    }

    async function refreshScopeSummaryForSelection(explicitScope = null) {
        const cId = explicitScope ? explicitScope.class_id : parseWholeNumber(classSelect.value);
        const sId = explicitScope ? explicitScope.subject_id : parseWholeNumber(subjectSelect.value);
        const curId = explicitScope ? explicitScope.curriculum_id : parseWholeNumber(curriculumSelect.value);

        if (!cId || cId <= 0 || !sId || sId <= 0 || !curId || curId <= 0) {
            renderScopeReadinessAndChapters(null);
            return;
        }

        try {
            const res = await api.getScopeSummary({
                class_id: cId,
                subject_id: sId,
                curriculum_id: curId,
            });
            renderScopeReadinessAndChapters(res.data || null, explicitScope ? explicitScope.selected_chapter_ids : null);
        } catch {
            renderScopeReadinessAndChapters(null);
        }
    }

    function buildGenerationPayload(configId) {
        const allowSupplementaryOnly = Boolean(genAllowSuppCheckbox.checked);

        // Payload keys strictly adhere to Phase 6.6/7 ALLOWED_GENERATE_FIELDS
        const payload = {
            config_id: configId,
            allow_supplementary_only: allowSupplementaryOnly,
        };

        const chosenTplId = parseWholeNumber(genTemplateSelect ? genTemplateSelect.value : "");
        if (chosenTplId && chosenTplId > 0) {
            payload.template_id = chosenTplId;
        }
        const { chapterIds, chapterTitles } = getSelectedChaptersFromUI();
        const customInstr = genCustomInstructionsInput ? String(genCustomInstructionsInput.value || "").trim() : "";
        if (customInstr) {
            payload.custom_instructions = customInstr;
        }
        if (targetA4PagesSelect) {
            payload.target_a4_pages = targetA4PagesSelect.value ? Number(targetA4PagesSelect.value) : null;
        }

        const rawDistance = String(genMaxDistanceInput.value || "").trim();
        if (rawDistance !== "") {
            const dist = Number(rawDistance);
            if (!Number.isFinite(dist) || dist <= 0 || dist > 2.0) {
                throw new Error("Max Semantic Distance must be greater than 0 and at most 2.0.");
            }
            payload.max_distance = dist;
        }

        // Override keys strictly adhere to Phase 6.6 ALLOWED_OVERRIDE_FIELDS
        const overrides = {};
        const sectionMarks = {};
        const markPairs = [
            ["mcq_marks", genMcqMarksInput.value],
            ["short_marks", genShortMarksInput.value],
            ["long_marks", genLongMarksInput.value],
            ["numerical_marks", genNumericalMarksInput.value],
        ];
        for (const [key, rawVal] of markPairs) {
            const trimmed = String(rawVal || "").trim();
            if (trimmed !== "") {
                const parsed = parseWholeNumber(trimmed);
                if (!Number.isInteger(parsed) || parsed <= 0) {
                    throw new Error(`${key} must be a positive integer.`);
                }
                sectionMarks[key] = parsed;
            }
        }
        if (Object.keys(sectionMarks).length > 0) {
            overrides.section_marks = sectionMarks;
        }

        if (chapterIds.length > 0) {
            overrides.selected_chapter_ids = chapterIds;
        }

        const rawChapters = String(genChaptersInput.value || "").trim();
        const manualTopics = rawChapters
            ? rawChapters.split(/[,\n]+/).map((s) => s.trim()).filter(Boolean)
            : [];
        const combinedChapters = Array.from(new Set([...chapterTitles, ...manualTopics]));
        if (combinedChapters.length > 0) {
            overrides.chapters_or_topics = combinedChapters;
        }

        const rawSections = String(genCustomSectionsInput.value || "").trim();
        if (rawSections) {
            let parsedSections = null;
            try {
                parsedSections = JSON.parse(rawSections);
            } catch (err) {
                throw new Error(`Invalid Custom Sections JSON: ${err.message}`);
            }
            if (!Array.isArray(parsedSections) || parsedSections.length === 0) {
                throw new Error("Custom Sections JSON must be a non-empty JSON array.");
            }
            overrides.sections = parsedSections;
        }

        if (Object.keys(overrides).length > 0) {
            payload.overrides = overrides;
        }

        return payload;
    }

    function setGeneratingState(active) {
        isGenerating = Boolean(active);
        generateBtn.disabled = isGenerating;
        submitBtn.disabled = isGenerating;
        detailGenerateBtn.disabled = isGenerating;
        retryGenerateBtn.disabled = isGenerating;
        generateBtn.textContent = isGenerating ? "Generating Paper..." : "Generate Paper";
        detailGenerateBtn.textContent = isGenerating ? "Generating..." : "Generate from Config";

        configsTableBodyEl.querySelectorAll(".js-row-generate-btn").forEach((btn) => {
            btn.disabled = isGenerating;
        });
    }

    function showGenerationStatus(kind, messageText, detailItems = [], { showRetry = false, loading = false } = {}) {
        statusPanelEl.className = `card generation-status-panel is-${kind}`;
        statusMsgEl.replaceChildren();

        if (loading) {
            const spinner = document.createElement("span");
            spinner.className = "spinner-inline";
            statusMsgEl.appendChild(spinner);
        }

        const textSpan = document.createElement("strong");
        textSpan.textContent = messageText;
        statusMsgEl.appendChild(textSpan);

        statusDetailsEl.replaceChildren();
        if (detailItems.length > 0) {
            detailItems.forEach((line) => {
                const li = document.createElement("li");
                li.textContent = line;
                statusDetailsEl.appendChild(li);
            });
            statusDetailsEl.hidden = false;
        } else {
            statusDetailsEl.hidden = true;
        }

        retryGenerateBtn.hidden = !showRetry;
        statusPanelEl.hidden = false;
        statusPanelEl.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }

    function formatGenerationError(error) {
        const items = [];
        let kind = "error";
        let headline = error.message || "Paper generation failed.";

        if (error.status === 504 || error.error === "LLM Request Timeout") {
            headline = `LLM Request Timeout: ${error.message}`;
            items.push("The backend reached the upstream LLM provider timeout while waiting for a model response.");
            items.push("No automatic retry was sent to avoid duplicate LLM calls. Click 'Retry Generation' to try again manually.");
        } else if (error.isTimeout) {
            headline = `Browser Request Timed Out: ${error.message}`;
            items.push("The browser stopped waiting after the client timeout limit while the backend may still have been loading embeddings or generating.");
            items.push("No automatic retry was sent to avoid duplicate requests. Click 'Retry Generation' to try again manually.");
        } else if (
            error.error === "Missing Official Syllabus" ||
            (error.details && error.details.syllabus_status === "missing_syllabus_blocked")
        ) {
            kind = "warning";
            headline = "Blocked: Official Syllabus Required";
            items.push(error.message);
            items.push(
                "Upload and index an official Syllabus document in Document Library, or check allow_supplementary_only above for technical testing."
            );
        } else if (
            error.error === "Out of Syllabus Chapter Error" ||
            (error.details && error.details.syllabus_status === "out_of_syllabus_chapter_blocked")
        ) {
            kind = "warning";
            headline = "Blocked: Selected Chapter Outside Official Syllabus";
            items.push(error.message);
            items.push("Select chapters included in the active official syllabus or update the syllabus document in Document Library.");
        } else if (error.error === "Token Budget Exceeded") {
            kind = "warning";
            headline = `Token Budget Exceeded: ${error.message}`;
            if (error.details && error.details.recommended_strategy) {
                items.push(`Recommended Strategy: ${error.details.recommended_strategy}`);
            }
            const b = error.details && error.details.budget;
            if (b && typeof b === "object") {
                items.push(
                    `Estimated Input: ${b.estimated_input_tokens ?? "-"} tokens (limit ${b.available_input_tokens ?? "-"}) | Estimated Output: ${b.estimated_output_tokens ?? "-"} tokens (limit ${b.effective_output_limit ?? "-"})`
                );
            }
        } else if (error.error === "Blueprint Validation Error") {
            headline = `Blueprint Validation Error: ${error.message}`;
            if (error.details && typeof error.details === "object") {
                Object.entries(error.details).forEach(([k, v]) => items.push(`${k}: ${v}`));
            }
        } else if (error.error === "Exam Output Validation Error") {
            headline = `Exam Output Validation Error: ${error.message}`;
            const errList = error.details && Array.isArray(error.details.errors) ? error.details.errors : [];
            errList.slice(0, 6).forEach((e) => {
                items.push(`[${e.stage || "validation"}] ${e.path || "$"}: ${e.message || e.code}`);
            });
            const tu = error.details && error.details.token_usage;
            if (tu && typeof tu === "object") {
                const act = tu.actual || {};
                const est = tu.estimated || {};
                items.push(
                    `Token Telemetry — Est. Input: ${est.input_tokens ?? "-"}, Actual Input: ${act.input_tokens ?? "Unavailable"}, Actual Output: ${act.output_tokens ?? "Unavailable"}, API Calls: ${tu.total_api_calls ?? "-"}, Repairs: ${tu.repair_attempts ?? "-"}, Status: ${tu.final_status || "failed"}`
                );
            }
        } else if (error.status === 503 || error.status === 502 || error.status === 429 || error.status === 402 || error.status === 0) {
            headline = `Provider / Network Error (${error.status || "Connection"}): ${error.message}`;
        }

        return { kind, headline, items };
    }

    async function runGenerationRequest(configId, title, explicitPayload = null) {
        if (isGenerating) {
            return;
        }
        hideAlert();

        let payload = explicitPayload;
        if (!payload) {
            try {
                payload = buildGenerationPayload(configId);
            } catch (err) {
                showGenerationStatus("error", err.message, [], { showRetry: false });
                return;
            }
        }

        lastGenerationRequest = { configId, title, payload };
        setGeneratingState(true);
        showGenerationStatus(
            "loading",
            `Generating examination paper for "${title}" (Config #${configId})... Up to 120s timeout.`,
            [],
            { loading: true, showRetry: false }
        );

        try {
            // Single request only; timeout or error never auto-retries
            const response = await api.generateExamPaper(payload);
            lastGeneratedResponse = response;
            const resData = (response && response.data) || {};
            const persistedPaperId = resData.paper_id || null;
            const persistedRevision = resData.revision_number || 1;
            if (persistedPaperId) {
                setStoredLastPaperId(persistedPaperId);
                if (viewerElements.openPaperEditorBtn) {
                    viewerElements.openPaperEditorBtn.hidden = false;
                    viewerElements.openPaperEditorBtn.dataset.paperId = String(persistedPaperId);
                }
            }

            const activeTpl = getSelectedTemplateObject();
            const renderInfo = viewer.renderGeneratedExamResult(response, viewerElements, {
                template: activeTpl,
                branding: generatorBrandingCache,
            });
            currentHasAnswerKey = Boolean(renderInfo && renderInfo.hasAnswerKey);

            const statusNotes = [
                currentHasAnswerKey
                    ? "Student paper and isolated answer key are ready below."
                    : "Student paper generated. Backend returned no separate answer key entries.",
            ];
            if (persistedPaperId) {
                statusNotes.push(
                    `Saved permanently as Paper #${persistedPaperId} (Revision ${persistedRevision}).`
                );
            }
            showGenerationStatus(
                "success",
                response.message || "Examination paper generated and validated successfully.",
                statusNotes,
                { showRetry: false }
            );
            viewerElements.outputSection.scrollIntoView({ behavior: "smooth", block: "start" });
        } catch (error) {
            if (
                error.details &&
                error.details.token_usage &&
                viewerElements.tokenUsageBox &&
                viewer.renderTokenUsageSection
            ) {
                viewer.renderTokenUsageSection(
                    { token_usage: error.details.token_usage, generation_id: error.details.generation_id },
                    viewerElements.tokenUsageBox
                );
                viewerElements.outputSection.hidden = false;
                viewerElements.complianceBanner.hidden = true;
                viewerElements.diagnosticsBox.hidden = true;
                viewerElements.blueprintSummaryBox.hidden = true;
                viewerElements.sourceAttributionBox.hidden = true;
                viewerElements.studentPaperContainer.replaceChildren();
                viewerElements.answerKeyContainer.replaceChildren();
                viewerElements.tabAnswerKey.disabled = true;
                viewerElements.printAnswerKeyBtn.disabled = true;
            }
            const formatted = formatGenerationError(error);
            showGenerationStatus(formatted.kind, formatted.headline, formatted.items, {
                showRetry: true,
                loading: false,
            });
        } finally {
            setGeneratingState(false);
        }
    }

    function renderDetailPanel(config) {
        if (!config || !detailPanelEl || !detailGridEl) return;
        selectedConfig = config;
        detailTitleEl.textContent = config.title || `Configuration #${config.id}`;
        detailGridEl.textContent = "";

        const chapList = Array.isArray(config.selected_chapters) && config.selected_chapters.length > 0
            ? config.selected_chapters.join(", ")
            : (Array.isArray(config.selected_chapter_ids) && config.selected_chapter_ids.length > 0
                ? config.selected_chapter_ids.map((id) => `Chapter #${id}`).join(", ")
                : "All Active Syllabus Scope (None specific)");

        const fields = [
            ["Draft Title", config.title || "-"],
            ["Config ID", `#${config.id}`],
            ["Class", config.class_name || "-"],
            ["Subject", config.subject_name || "-"],
            ["Curriculum & Board", config.curriculum_name || "-"],
            ["Examination Pattern", config.pattern_name || "-"],
            ["Academic Session", config.academic_session || "-"],
            [
                "Total Marks",
                config.total_marks !== null && config.total_marks !== undefined
                    ? String(config.total_marks)
                    : "Unmarked (Optional)",
            ],
            ["Time Allowed", `${config.time_allowed_minutes} minutes`],
            ["Difficulty Level", config.difficulty_level || "-"],
            [
                "Question Breakdown",
                `${config.mcq_count} MCQs, ${config.short_question_count} Short, ${config.long_question_count} Long`,
            ],
            ["Selected Chapters", chapList],
            [
                "Selected Template",
                config.template_name
                    ? `${config.template_name} (v${config.template_version_number || 1})`
                    : "Default (None)",
            ],
            [
                "Page Settings",
                config.target_a4_pages
                    ? `A4 (210mm × 297mm) · Target ${config.target_a4_pages} page(s)`
                    : "A4 (210mm × 297mm) · Automatic Pagination",
            ],
            ["Status", config.status || "draft"],
            ["Instructions", config.instructions || "None"],
            ["Custom Instructions", config.custom_instructions || "None"],
        ];

        fields.forEach(([label, value]) => {
            const wrapper = document.createElement("div");
            wrapper.className = "detail-item";
            const dt = document.createElement("dt");
            dt.textContent = label;
            const dd = document.createElement("dd");
            dd.textContent = value;
            wrapper.append(dt, dd);
            detailGridEl.appendChild(wrapper);
        });

        detailPanelEl.hidden = false;
        if (genTemplateSelect) {
            genTemplateSelect.value = config.template_id ? String(config.template_id) : "";
        }
        if (genCustomInstructionsInput) {
            genCustomInstructionsInput.value = config.custom_instructions || "";
        }
        if (targetA4PagesSelect) {
            targetA4PagesSelect.value =
                config.target_a4_pages != null ? String(config.target_a4_pages) : "";
        }
        preselectedChapterIds = Array.isArray(config.selected_chapter_ids) ? config.selected_chapter_ids : [];
        if (genSaveTemplateLinkBtn) {
            genSaveTemplateLinkBtn.hidden = false;
        }
        updateSelectedTemplateUI();
        updateMarksPreview();
        refreshScopeSummaryForSelection({
            class_id: config.class_id,
            subject_id: config.subject_id,
            curriculum_id: config.curriculum_id,
            selected_chapter_ids: preselectedChapterIds,
        });
    }

    async function handleViewConfiguration(configId) {
        hideAlert();
        const parsedId = Number(configId);
        if (!Number.isInteger(parsedId) || parsedId <= 0) {
            showAlert("error", "Invalid configuration ID.");
            return;
        }
        try {
            const response = await api.getPaperConfiguration(parsedId);
            if (!response || !response.data) {
                showAlert("error", "Configuration details could not be loaded.");
                return;
            }
            renderDetailPanel(response.data);
            if (detailPanelEl && typeof detailPanelEl.scrollIntoView === "function") {
                detailPanelEl.scrollIntoView({ behavior: "smooth", block: "nearest" });
            }
        } catch (error) {
            showAlert("error", `Could not load configuration details: ${error.message}`);
        }
    }

    async function handleDeleteConfiguration(configId, title) {
        hideAlert();
        try {
            await api.deletePaperConfiguration(configId);
            if (selectedConfig && selectedConfig.id === configId) {
                selectedConfig = null;
                detailPanelEl.hidden = true;
                updateMarksPreview();
            }
            showAlert("success", `Deleted draft configuration "${title}".`);
            await loadSavedConfigurations();
            if (window.ExamCraftDashboard) {
                window.ExamCraftDashboard.loadDashboard();
            }
        } catch (error) {
            showAlert("error", `Failed to delete configuration: ${error.message}`);
        }
    }

    function renderSavedConfigurations(items) {
        configsTableBodyEl.textContent = "";

        if (!items || items.length === 0) {
            configsTableWrapEl.hidden = true;
            configsEmptyEl.hidden = false;
            return;
        }

        configsEmptyEl.hidden = true;
        configsTableWrapEl.hidden = false;

        items.forEach((item) => {
            const tr = document.createElement("tr");

            const titleTd = document.createElement("td");
            const strong = document.createElement("strong");
            strong.textContent = item.title;
            const session = document.createElement("span");
            session.className = "activity-submeta";
            session.textContent = item.academic_session;
            titleTd.append(strong, session);

            const csTd = document.createElement("td");
            csTd.textContent = `${item.class_name} — ${item.subject_name}`;

            const cpTd = document.createElement("td");
            cpTd.textContent = `${item.curriculum_code} / ${item.pattern_name}`;

            const specsTd = document.createElement("td");
            const marksSummaryText =
                item.total_marks !== null && item.total_marks !== undefined
                    ? `${item.total_marks} Marks`
                    : "Unmarked (Optional)";
            specsTd.textContent = `${marksSummaryText} (${item.difficulty_level})`;

            const statusTd = document.createElement("td");
            const badge = document.createElement("span");
            badge.className = "badge-status";
            badge.textContent = item.status;
            statusTd.appendChild(badge);

            const actionsTd = document.createElement("td");
            const actionsDiv = document.createElement("div");
            actionsDiv.className = "table-actions";

            const genRowBtn = document.createElement("button");
            genRowBtn.type = "button";
            genRowBtn.className = "btn btn-primary js-row-generate-btn";
            genRowBtn.textContent = "Generate";
            genRowBtn.disabled = isGenerating;
            genRowBtn.addEventListener("click", () => {
                renderDetailPanel(item);
                runGenerationRequest(item.id, item.title);
            });

            const viewBtn = document.createElement("button");
            viewBtn.type = "button";
            viewBtn.className = "btn btn-ghost js-row-view-btn";
            viewBtn.textContent = "View";
            viewBtn.addEventListener("click", () => handleViewConfiguration(item.id));

            const delBtn = document.createElement("button");
            delBtn.type = "button";
            delBtn.className = "btn btn-danger-outline js-row-delete-btn";
            delBtn.textContent = "Delete";
            delBtn.addEventListener("click", () => handleDeleteConfiguration(item.id, item.title));

            actionsDiv.append(genRowBtn, viewBtn, delBtn);
            actionsTd.appendChild(actionsDiv);

            tr.append(titleTd, csTd, cpTd, specsTd, statusTd, actionsTd);
            configsTableBodyEl.appendChild(tr);
        });
    }

    async function loadSavedConfigurations() {
        configsLoadingEl.hidden = false;
        configsEmptyEl.hidden = true;
        configsTableWrapEl.hidden = true;
        refreshConfigsBtn.disabled = true;

        try {
            const response = await api.listPaperConfigurations();
            renderSavedConfigurations(response.data || []);
        } catch (error) {
            showAlert("error", `Failed to load saved configurations: ${error.message}`);
        } finally {
            configsLoadingEl.hidden = true;
            refreshConfigsBtn.disabled = false;
        }
    }

    async function saveCurrentFormDraft() {
        const payload = validateForm();
        if (!payload) {
            showAlert("error", "Please fix the highlighted validation errors before submitting.");
            return null;
        }
        const chosenTplId = parseWholeNumber(genTemplateSelect ? genTemplateSelect.value : "");
        if (chosenTplId && chosenTplId > 0) {
            payload.template_id = chosenTplId;
        }
        const { chapterIds } = getSelectedChaptersFromUI();
        if (chapterIds.length > 0) {
            payload.selected_chapter_ids = chapterIds;
        }
        const customInstr = genCustomInstructionsInput ? String(genCustomInstructionsInput.value || "").trim() : "";
        if (customInstr) {
            payload.custom_instructions = customInstr;
        }
        if (targetA4PagesSelect) {
            payload.target_a4_pages = targetA4PagesSelect.value ? Number(targetA4PagesSelect.value) : null;
        }

        const isUpdating = Number.isInteger(editingConfigId) && editingConfigId > 0;
        submitBtn.disabled = true;
        submitBtn.textContent = isUpdating ? "Updating Configuration..." : "Saving Configuration...";

        try {
            const response = isUpdating
                ? await api.updatePaperConfiguration(editingConfigId, payload)
                : await api.createPaperConfiguration(payload);
            exitEditConfigurationMode();
            showAlert(
                "success",
                response.message ||
                    (isUpdating
                        ? "Examination paper configuration updated successfully."
                        : "Examination paper configuration saved successfully.")
            );
            renderDetailPanel(response.data);
            await loadSavedConfigurations();
            if (window.ExamCraftDashboard) {
                window.ExamCraftDashboard.loadDashboard();
            }
            return response.data;
        } catch (error) {
            if (error.details && typeof error.details === "object") {
                Object.entries(error.details).forEach(([field, msg]) => setFieldError(field, msg));
            }
            showAlert("error", error.message || "Failed to save examination configuration.");
            return null;
        } finally {
            submitBtn.disabled = isGenerating;
            submitBtn.textContent = editingConfigId ? "Update Configuration" : "Save Configuration";
        }
    }

    async function handleFormSubmit(event) {
        event.preventDefault();
        hideAlert();
        await saveCurrentFormDraft();
    }

    async function handlePrimaryGenerateClick() {
        if (isGenerating) return;
        hideAlert();

        if (editingConfigId) {
            const updatedConfig = await saveCurrentFormDraft();
            if (!updatedConfig) return;
            await runGenerationRequest(updatedConfig.id, updatedConfig.title);
            return;
        }

        if (selectedConfig) {
            await runGenerationRequest(selectedConfig.id, selectedConfig.title);
            return;
        }

        const saved = await saveCurrentFormDraft();
        if (saved && saved.id) {
            await runGenerationRequest(saved.id, saved.title);
        }
    }

    function triggerIsolatedPrint(mode) {
        if (mode === "answer_key" && !currentHasAnswerKey) {
            return;
        }
        viewer.setActivePaperTab(mode, viewerElements, currentHasAnswerKey);
        document.body.classList.remove("printing-student-paper", "printing-answer-key");
        document.body.classList.add(
            mode === "answer_key" ? "printing-answer-key" : "printing-student-paper"
        );
        window.print();
    }

    window.addEventListener("afterprint", () => {
        document.body.classList.remove("printing-student-paper", "printing-answer-key");
    });

    function exitEditConfigurationMode() {
        editingConfigId = null;
        if (editingConfigBanner) {
            editingConfigBanner.hidden = true;
        }
        if (cancelEditConfigBtn) {
            cancelEditConfigBtn.hidden = true;
        }
        if (submitBtn) {
            submitBtn.textContent = "Save Configuration";
        }
    }

    async function enterEditConfigurationMode(configId) {
        hideAlert();
        clearFieldErrors();
        try {
            const res = await api.getPaperConfiguration(configId);
            const cfg = res && res.data ? res.data : null;
            if (!cfg) {
                showAlert("error", "Unable to load configuration details for editing.");
                return;
            }
            editingConfigId = cfg.id;
            selectedConfig = cfg;

            titleInput.value = cfg.title || "";
            sessionInput.value = cfg.academic_session || "";
            classSelect.value = cfg.class_id ? String(cfg.class_id) : "";
            await handleClassChange({ preserveSubject: false });
            if (cfg.subject_id) {
                subjectSelect.value = String(cfg.subject_id);
            }
            curriculumSelect.value = cfg.curriculum_id ? String(cfg.curriculum_id) : "";
            patternSelect.value = cfg.pattern_id ? String(cfg.pattern_id) : "";
            marksInput.value =
                cfg.total_marks !== null && cfg.total_marks !== undefined
                    ? String(cfg.total_marks)
                    : "";
            timeInput.value =
                cfg.time_allowed_minutes !== null && cfg.time_allowed_minutes !== undefined
                    ? String(cfg.time_allowed_minutes)
                    : "";
            difficultySelect.value = cfg.difficulty_level || "Mixed";
            mcqInput.value = String(cfg.mcq_count ?? 0);
            shortInput.value = String(cfg.short_question_count ?? 0);
            longInput.value = String(cfg.long_question_count ?? 0);
            instructionsInput.value = cfg.instructions || "";
            if (genCustomInstructionsInput) {
                genCustomInstructionsInput.value = cfg.custom_instructions || "";
            }
            if (genTemplateSelect) {
                genTemplateSelect.value = cfg.template_id ? String(cfg.template_id) : "";
            }
            if (targetA4PagesSelect) {
                targetA4PagesSelect.value = cfg.target_a4_pages ? String(cfg.target_a4_pages) : "";
            }
            preselectedChapterIds = Array.isArray(cfg.selected_chapter_ids)
                ? [...cfg.selected_chapter_ids]
                : [];
            await refreshScopeSummaryForSelection();
            updateSelectedTemplateUI();
            updateMarksPreview();
            renderDetailPanel(cfg);

            if (editingConfigBanner) {
                editingConfigBanner.hidden = false;
            }
            if (editingConfigBannerText) {
                editingConfigBannerText.textContent = `Editing Draft Configuration #${cfg.id}: ${cfg.title} (saving will update this draft in place without duplicating it)`;
            }
            if (cancelEditConfigBtn) {
                cancelEditConfigBtn.hidden = false;
            }
            if (submitBtn) {
                submitBtn.textContent = "Update Configuration";
            }
            if (form && typeof form.scrollIntoView === "function") {
                form.scrollIntoView({ behavior: "smooth", block: "start" });
            }
        } catch (error) {
            showAlert("error", error.message || "Failed to load configuration for editing.");
        }
    }

    function resetGeneratorForm() {
        exitEditConfigurationMode();
        selectedConfig = null;
        preselectedChapterIds = [];
        form.reset();
        clearFieldErrors();
        hideAlert();
        subjectSelect.disabled = true;
        populateSelect(subjectSelect, [], "Select a class first", (item) => item.name);
        subjectHint.textContent = "Subjects load dynamically for the selected class.";
        genAllowSuppCheckbox.checked = false;
        if (genCustomInstructionsInput) genCustomInstructionsInput.value = "";
        if (targetA4PagesSelect) targetA4PagesSelect.value = "";
        updateSupplementaryWarningVisibility();
        updateMarksPreview();
        renderScopeReadinessAndChapters(null);
    }

    function getSelectedTemplateObject() {
        if (!genTemplateSelect || !genTemplateSelect.value) {
            return null;
        }
        const tplId = Number(genTemplateSelect.value);
        return availableTemplatesCache.find((t) => t.id === tplId) || null;
    }

    function updateSelectedTemplateUI() {
        const tpl = getSelectedTemplateObject();
        if (genSelectedTemplateBadge) {
            genSelectedTemplateBadge.textContent = tpl
                ? `Selected Template: ${tpl.name} (${tpl.category} · v${tpl.current_version})`
                : "Template: Default Presentation (No Template)";
        }
        if (genSaveTemplateLinkBtn) {
            genSaveTemplateLinkBtn.hidden = !selectedConfig;
        }
        if (genTemplatePreviewWrap && !genTemplatePreviewWrap.hidden) {
            if (tpl) {
                viewer.renderTemplatePreviewSheet(
                    tpl,
                    generatorBrandingCache,
                    genTemplatePreviewContainer
                );
            } else {
                genTemplatePreviewWrap.hidden = true;
            }
        }
    }

    async function loadGeneratorTemplatesAndBranding() {
        const [tplResult, brandResult] = await Promise.allSettled([
            api.listTemplates({ is_active: "1" }),
            api.getBrandingSettings(),
        ]);

        if (tplResult.status === "fulfilled" && tplResult.value && Array.isArray(tplResult.value.data)) {
            availableTemplatesCache = tplResult.value.data;
            if (genTemplateSelect) {
                const previousVal = pendingSelectTemplateId
                    ? String(pendingSelectTemplateId)
                    : genTemplateSelect.value;
                pendingSelectTemplateId = null;
                populateSelect(
                    genTemplateSelect,
                    availableTemplatesCache,
                    "Default Presentation (No Template)",
                    (item) =>
                        `${item.name} [${item.category} · v${item.current_version}${item.is_system ? " · System" : " · Custom"}]`
                );
                if (previousVal && availableTemplatesCache.some((t) => String(t.id) === previousVal)) {
                    genTemplateSelect.value = previousVal;
                }
            }
        }

        if (brandResult.status === "fulfilled" && brandResult.value && brandResult.value.data) {
            generatorBrandingCache = brandResult.value.data;
        }

        updateSelectedTemplateUI();
    }

    function handleTemplateSelectionChange() {
        updateSelectedTemplateUI();
        if (lastGeneratedResponse) {
            // Re-render validated paper with newly selected template without regenerating LLM questions
            const activeTpl = getSelectedTemplateObject();
            const renderInfo = viewer.renderGeneratedExamResult(
                lastGeneratedResponse,
                viewerElements,
                {
                    template: activeTpl,
                    branding: generatorBrandingCache,
                }
            );
            currentHasAnswerKey = Boolean(renderInfo && renderInfo.hasAnswerKey);
        }
    }

    function selectTemplateForPaper(templateId) {
        pendingSelectTemplateId = templateId;
        if (genTemplateSelect && availableTemplatesCache.some((t) => String(t.id) === String(templateId))) {
            genTemplateSelect.value = String(templateId);
            handleTemplateSelectionChange();
        }
    }

    async function refreshSubjectsForSelectedClass() {
        if (!classSelect || !classSelect.value) return;
        await handleClassChange({ preserveSubject: true });
    }

    async function restoreLastSavedPaperIfPresent() {
        if (lastGeneratedResponse !== null || isGenerating) return;
        const savedId = getStoredLastPaperId();
        if (!savedId) return;
        try {
            const res = await api.getSavedPaper(savedId);
            if (!res || !res.data || !res.data.paper) return;
            lastGeneratedResponse = res;
            const tplObj =
                res.data.selected_template ||
                (res.data.template_id
                    ? availableTemplatesCache.find((t) => Number(t.id) === Number(res.data.template_id))
                    : null);
            const renderInfo = viewer.renderGeneratedExamResult(res, viewerElements, {
                template: tplObj || null,
                branding: generatorBrandingCache,
            });
            currentHasAnswerKey = Boolean(renderInfo && renderInfo.hasAnswerKey);
            if (viewerElements.openPaperEditorBtn) {
                viewerElements.openPaperEditorBtn.hidden = false;
                viewerElements.openPaperEditorBtn.dataset.paperId = String(savedId);
            }
            showGenerationStatus(
                "info",
                `Loaded saved Paper #${savedId} (Revision ${res.data.current_revision_number || 1}).`,
                ["Retrieved permanently stored paper and isolated answer key from database."],
                { showRetry: false }
            );
        } catch (error) {
            if (error && error.status === 404) {
                setStoredLastPaperId(null);
            }
        }
    }

    async function initGenerator() {
        if (initInFlightPromise) {
            return initInFlightPromise;
        }
        initInFlightPromise = (async () => {
            try {
                await Promise.allSettled([
                    loadReferenceDropdowns(),
                    refreshProviderStatus(),
                    loadSavedConfigurations(),
                    loadGeneratorTemplatesAndBranding(),
                ]);
                if (classSelect && classSelect.value) {
                    await refreshSubjectsForSelectedClass();
                }
                await restoreLastSavedPaperIfPresent();
                updateSupplementaryWarningVisibility();
                updateMarksPreview();
            } finally {
                initInFlightPromise = null;
            }
        })();
        return initInFlightPromise;
    }

    // Clear selectedConfig when draft form fields are edited so preview reflects active edits
    [
        subjectSelect,
        curriculumSelect,
        patternSelect,
        titleInput,
        sessionInput,
        marksInput,
        timeInput,
        difficultySelect,
        mcqInput,
        shortInput,
        longInput,
        instructionsInput,
    ].forEach((el) => {
        el.addEventListener("input", () => {
            if (!editingConfigId) {
                selectedConfig = null;
            }
            updateMarksPreview();
        });
        el.addEventListener("change", () => {
            if (!editingConfigId) {
                selectedConfig = null;
            }
            updateMarksPreview();
        });
    });

    // Generation overrides keep selectedConfig active while recalculating preview
    [
        genMcqMarksInput,
        genShortMarksInput,
        genLongMarksInput,
        genNumericalMarksInput,
        genCustomSectionsInput,
    ].forEach((el) => {
        el.addEventListener("input", updateMarksPreview);
    });

    genAllowSuppCheckbox.addEventListener("change", updateSupplementaryWarningVisibility);

    classSelect.addEventListener("change", () => {
        preselectedChapterIds = [];
        handleClassChange().then(() => {
            updateMarksPreview();
            refreshScopeSummaryForSelection();
        });
    });
    subjectSelect.addEventListener("change", () => {
        preselectedChapterIds = [];
        refreshScopeSummaryForSelection();
    });
    curriculumSelect.addEventListener("change", () => {
        preselectedChapterIds = [];
        refreshScopeSummaryForSelection();
    });
    if (selectAllChaptersBtn) {
        selectAllChaptersBtn.addEventListener("click", () => {
            if (!chapterContainerEl) return;
            chapterContainerEl.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
                cb.checked = true;
            });
            updateChapterSelectionSummary();
        });
    }
    if (clearChaptersBtn) {
        clearChaptersBtn.addEventListener("click", () => {
            if (!chapterContainerEl) return;
            chapterContainerEl.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
                cb.checked = false;
            });
            updateChapterSelectionSummary();
        });
    }
    form.addEventListener("submit", handleFormSubmit);
    generateBtn.addEventListener("click", handlePrimaryGenerateClick);
    detailGenerateBtn.addEventListener("click", () => {
        if (selectedConfig) {
            runGenerationRequest(selectedConfig.id, selectedConfig.title);
        }
    });
    retryGenerateBtn.addEventListener("click", () => {
        if (lastGenerationRequest) {
            runGenerationRequest(
                lastGenerationRequest.configId,
                lastGenerationRequest.title,
                lastGenerationRequest.payload
            );
        }
    });

    viewerElements.tabStudentPaper.addEventListener("click", () => {
        viewer.setActivePaperTab("student", viewerElements, currentHasAnswerKey);
    });
    viewerElements.tabAnswerKey.addEventListener("click", () => {
        viewer.setActivePaperTab("answer_key", viewerElements, currentHasAnswerKey);
    });
    viewerElements.printStudentPaperBtn.addEventListener("click", () => {
        triggerIsolatedPrint("student");
    });
    viewerElements.printAnswerKeyBtn.addEventListener("click", () => {
        triggerIsolatedPrint("answer_key");
    });
    if (viewerElements.openPaperEditorBtn) {
        viewerElements.openPaperEditorBtn.addEventListener("click", () => {
            const pid =
                Number(viewerElements.openPaperEditorBtn.dataset.paperId || 0) ||
                getStoredLastPaperId();
            if (window.ExamCraftApp && typeof window.ExamCraftApp.navigateTo === "function") {
                window.ExamCraftApp.navigateTo("paper-editor");
            }
            if (pid && window.ExamCraftPaperEditor && typeof window.ExamCraftPaperEditor.openPaperInEditor === "function") {
                window.ExamCraftPaperEditor.openPaperInEditor(pid);
            }
        });
    }

    resetBtn.addEventListener("click", resetGeneratorForm);
    if (cancelEditConfigBtn) {
        cancelEditConfigBtn.addEventListener("click", () => {
            resetGeneratorForm();
            showAlert("info", "Cancelled draft editing.");
        });
    }
    refreshConfigsBtn.addEventListener("click", loadSavedConfigurations);
    closeDetailBtn.addEventListener("click", () => {
        detailPanelEl.hidden = true;
        if (genSaveTemplateLinkBtn) {
            genSaveTemplateLinkBtn.hidden = true;
        }
    });

    if (genTemplateSelect) {
        genTemplateSelect.addEventListener("change", handleTemplateSelectionChange);
    }
    if (genPreviewTemplateBtn) {
        genPreviewTemplateBtn.addEventListener("click", () => {
            const tpl = getSelectedTemplateObject();
            if (!tpl) {
                showAlert("error", "Select a template from the dropdown to preview its layout.");
                return;
            }
            hideAlert();
            viewer.renderTemplatePreviewSheet(
                tpl,
                generatorBrandingCache,
                genTemplatePreviewContainer
            );
            genTemplatePreviewWrap.hidden = false;
        });
    }
    if (closeGenTemplatePreviewBtn) {
        closeGenTemplatePreviewBtn.addEventListener("click", () => {
            genTemplatePreviewWrap.hidden = true;
        });
    }
    if (genSaveTemplateLinkBtn) {
        genSaveTemplateLinkBtn.addEventListener("click", async () => {
            if (!selectedConfig) return;
            hideAlert();
            const tplVal = genTemplateSelect.value ? Number(genTemplateSelect.value) : null;
            try {
                const res = await api.associateConfigurationTemplate(selectedConfig.id, tplVal);
                renderDetailPanel(res.data);
                await loadSavedConfigurations();
                showAlert("success", res.message || "Template associated with configuration.");
            } catch (error) {
                showAlert("error", error.message || "Unable to update configuration template.");
            }
        });
    }

    window.ExamCraftGenerator = {
        initGenerator,
        loadSavedConfigurations,
        buildGenerationPayload,
        selectTemplateForPaper,
        refreshSubjectsForSelectedClass,
    };
})();
