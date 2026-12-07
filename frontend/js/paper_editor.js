(() => {
    const api = window.ExamCraftAPI;
    const viewer = window.ExamCraftPaperViewer;
    const LAST_PAPER_STORAGE_KEY = "examcraft_last_saved_paper_id";

    const QTYPE_LABELS = {
        mcq: "MCQ",
        short: "Short",
        long: "Long",
        numerical: "Numerical",
        definition: "Definition",
        fill_in_blank: "Fill in the Blank",
    };

    const QTYPE_HINTS = {
        mcq: "Provide at least 4 distinct options (one per line) and enter the matching option in the Answer Key.",
        fill_in_blank: "Use '____' where the blank appears and supply the exact missing word/phrase in the Answer Key.",
        numerical: "Include all numeric given data and specify measurement units cleanly.",
        short: "Concise short-answer prompt; optional subquestions allowed if marks sum matches.",
        long: "Structured long question; subquestions (a), (b) supported below.",
        definition: "Clear term or concept definition prompt.",
    };

    const paperSelect = document.getElementById("editor-paper-select");
    const loadPaperBtn = document.getElementById("editor-load-paper-btn");
    const alertEl = document.getElementById("editor-alert");
    const emptyStateEl = document.getElementById("editor-empty-state");
    const workspaceEl = document.getElementById("editor-workspace");

    const titleEl = document.getElementById("editor-paper-title");
    const subtitleEl = document.getElementById("editor-paper-subtitle");
    const revBadgeEl = document.getElementById("editor-revision-badge");
    const readinessBadgeEl = document.getElementById("editor-readiness-badge");
    const validateBtn = document.getElementById("editor-validate-btn");
    const showAddBtn = document.getElementById("editor-show-add-btn");

    const tabEditBtn = document.getElementById("editor-tab-edit");
    const tabPreviewBtn = document.getElementById("editor-tab-preview");
    const tabAnswerPreviewBtn = document.getElementById("editor-tab-answer-preview");
    const tabCompareBtn = document.getElementById("editor-tab-compare");
    const tabExportBtn = document.getElementById("editor-tab-export");
    const modeEditEl = document.getElementById("editor-mode-edit");
    const modePreviewEl = document.getElementById("editor-mode-preview");
    const modeCompareEl = document.getElementById("editor-mode-compare");
    const modeExportEl = document.getElementById("editor-mode-export");
    const studentPreviewContainer = document.getElementById("editor-student-preview-container");
    const answerPreviewContainer = document.getElementById("editor-answer-preview-container");

    const marksSummaryEl = document.getElementById("editor-marks-summary");
    const detailsForm = document.getElementById("editor-details-form");
    const paperTitleInput = document.getElementById("edit-paper-title-input");
    const paperA4PagesSel = document.getElementById("edit-paper-a4-pages");
    const paperInstrInput = document.getElementById("edit-paper-instructions-input");
    const saveDetailsBtn = document.getElementById("editor-save-details-btn");
    const sectionsListEl = document.getElementById("editor-sections-list");

    const qCountEl = document.getElementById("editor-question-count");
    const qListEl = document.getElementById("editor-questions-list");

    const addCardEl = document.getElementById("editor-add-card");
    const addForm = document.getElementById("editor-add-form");
    const cancelAddBtn = document.getElementById("editor-cancel-add-btn");
    const addSectionSel = document.getElementById("add-q-section");
    const addTypeSel = document.getElementById("add-q-type");
    const addMarksInput = document.getElementById("add-q-marks");
    const addDiffSel = document.getElementById("add-q-difficulty");
    const addTextInput = document.getElementById("add-q-text");
    const addTypeHintEl = document.getElementById("add-q-type-hint");
    const addOptsWrap = document.getElementById("add-q-options-wrap");
    const addOptsInput = document.getElementById("add-q-options");
    const addSubqBtn = document.getElementById("add-q-add-subq-btn");
    const addSubqListEl = document.getElementById("add-q-subq-list");
    const addAnswerInput = document.getElementById("add-q-answer");
    const addChapterInput = document.getElementById("add-q-chapter");
    const addTopicInput = document.getElementById("add-q-topic");
    const submitAddBtn = document.getElementById("editor-submit-add-btn");

    const questionCardEl = document.getElementById("editor-question-card");
    const selectedHeadingEl = document.getElementById("editor-selected-heading");
    const deleteQuestionBtn = document.getElementById("editor-delete-question-btn");
    const editForm = document.getElementById("editor-question-form");
    const editTypeSel = document.getElementById("edit-q-type");
    const editMarksInput = document.getElementById("edit-q-marks");
    const editDiffSel = document.getElementById("edit-q-difficulty");
    const editChapterInput = document.getElementById("edit-q-chapter");
    const editTextInput = document.getElementById("edit-q-text");
    const editTypeHintEl = document.getElementById("edit-q-type-hint");
    const editSecInstrInput = document.getElementById("edit-q-sec-instructions");
    const editOptsWrap = document.getElementById("edit-q-options-wrap");
    const editOptsInput = document.getElementById("edit-q-options");
    const editAddSubqBtn = document.getElementById("edit-q-add-subq-btn");
    const editSubqSumHintEl = document.getElementById("edit-q-subq-sum-hint");
    const editSubqListEl = document.getElementById("edit-q-subq-list");
    const editAnswerInput = document.getElementById("edit-q-answer");
    const editTopicInput = document.getElementById("edit-q-topic");
    const editNoteInput = document.getElementById("edit-q-note");
    const saveQuestionBtn = document.getElementById("editor-save-question-btn");

    const regenModeSel = document.getElementById("regen-mode-select");
    const regenTargetTypeWrap = document.getElementById("regen-target-type-wrap");
    const regenTargetTypeSel = document.getElementById("regen-target-type");
    const regenInstrInput = document.getElementById("regen-instruction-input");
    const requestRegenBtn = document.getElementById("editor-request-regen-btn");
    const proposalBoxEl = document.getElementById("editor-proposal-box");
    const proposalRationaleEl = document.getElementById("editor-proposal-rationale");
    const proposalOrigTextEl = document.getElementById("proposal-orig-text");
    const proposalNewTextEl = document.getElementById("proposal-new-text");
    const proposalNewMetaEl = document.getElementById("proposal-new-meta");
    const proposalNewAnswerEl = document.getElementById("proposal-new-answer");
    const acceptProposalBtn = document.getElementById("editor-accept-proposal-btn");
    const rejectProposalBtn = document.getElementById("editor-reject-proposal-btn");

    const ackWarningsBtn = document.getElementById("editor-ack-warnings-btn");
    const validationSummaryEl = document.getElementById("editor-validation-summary");
    const validationIssuesEl = document.getElementById("editor-validation-issues");
    const revisionsBodyEl = document.getElementById("editor-revisions-body");

    const compareFromSel = document.getElementById("compare-from-select");
    const compareToSel = document.getElementById("compare-to-select");
    const runCompareBtn = document.getElementById("editor-run-compare-btn");
    const compareResultsEl = document.getElementById("editor-compare-results");

    const exportRevSel = document.getElementById("export-revision-select");
    const exportDocTypeSel = document.getElementById("export-doc-type-select");
    const exportDocTypeHint = document.getElementById("export-doc-type-hint");
    const exportFormatSel = document.getElementById("export-format-select");
    const exportA4PagesSel = document.getElementById("export-target-a4-pages");
    const exportReadinessBox = document.getElementById("export-readiness-box");
    const exportWarningsPanel = document.getElementById("export-warnings-panel");
    const exportWarningsList = document.getElementById("export-warnings-list");
    const exportAckWarningsBtn = document.getElementById("export-ack-warnings-btn");
    const exportStatusEl = document.getElementById("editor-export-status");
    const exportPreviewBtn = document.getElementById("editor-export-preview-btn");
    const exportRunBtn = document.getElementById("editor-export-run-btn");
    const exportDownloadLatestBtn = document.getElementById("editor-export-download-latest-btn");
    const refreshExportsBtn = document.getElementById("editor-refresh-exports-btn");
    const exportsBodyEl = document.getElementById("editor-exports-body");
    let latestExportRecord = null;

    if (!paperSelect || !workspaceEl) {
        return;
    }

    let activePaper = null;
    let selectedQuestionId = null;
    let activeProposal = null;
    let cachedBranding = null;
    let revisionsCache = [];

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
    }

    function hideAlert() {
        alertEl.hidden = true;
        alertEl.textContent = "";
    }

    function parseOptionsTextarea(raw) {
        return String(raw || "")
            .split(/\r?\n/)
            .map((line) => line.trim())
            .filter(Boolean);
    }

    function getAllowedQuestionTypes() {
        const cfg = activePaper && activePaper.subject_config;
        const raw = cfg && Array.isArray(cfg.supported_question_types)
            ? cfg.supported_question_types
            : Object.keys(QTYPE_LABELS);
        const filtered = raw.filter((t) => Object.prototype.hasOwnProperty.call(QTYPE_LABELS, t));
        return filtered.length > 0 ? filtered : Object.keys(QTYPE_LABELS);
    }

    function populateQuestionTypeSelects() {
        const allowed = getAllowedQuestionTypes();
        [editTypeSel, addTypeSel, regenTargetTypeSel].forEach((sel) => {
            if (!sel) return;
            const prev = sel.value;
            sel.replaceChildren();
            allowed.forEach((code) => {
                const opt = createEl("option", "", QTYPE_LABELS[code] || code);
                opt.value = code;
                sel.appendChild(opt);
            });
            if (prev && allowed.includes(prev)) {
                sel.value = prev;
            } else if (allowed.includes("short")) {
                sel.value = "short";
            } else if (allowed.length > 0) {
                sel.value = allowed[0];
            }
        });
    }

    function findAnswerEntry(questionId) {
        if (!activePaper || !Array.isArray(activePaper.answer_key)) return null;
        return (
            activePaper.answer_key.find(
                (a) => String(a.question_id || "") === String(questionId || "")
            ) || null
        );
    }

    function getSelectedQuestion() {
        if (!activePaper || !activePaper.paper || !Array.isArray(activePaper.paper.questions)) {
            return null;
        }
        return (
            activePaper.paper.questions.find(
                (q) => String(q.question_id || "") === String(selectedQuestionId || "")
            ) || null
        );
    }

    function setActiveWorkspaceTab(tabName) {
        [tabEditBtn, tabPreviewBtn, tabAnswerPreviewBtn, tabCompareBtn, tabExportBtn].forEach((b) => {
            if (b) b.classList.remove("is-active");
        });
        modeEditEl.hidden = true;
        modePreviewEl.hidden = true;
        modeCompareEl.hidden = true;
        if (modeExportEl) modeExportEl.hidden = true;

        if (tabName === "preview") {
            tabPreviewBtn.classList.add("is-active");
            modePreviewEl.hidden = false;
            // Strict isolation: clear Answer Key container completely when rendering Student Preview
            answerPreviewContainer.replaceChildren();
            answerPreviewContainer.hidden = true;
            studentPreviewContainer.hidden = false;
            renderStudentPreview();
        } else if (tabName === "answer_preview") {
            tabAnswerPreviewBtn.classList.add("is-active");
            modePreviewEl.hidden = false;
            studentPreviewContainer.replaceChildren();
            studentPreviewContainer.hidden = true;
            answerPreviewContainer.hidden = false;
            renderIsolatedAnswerPreview();
        } else if (tabName === "compare") {
            tabCompareBtn.classList.add("is-active");
            modeCompareEl.hidden = false;
            populateCompareSelectors();
        } else if (tabName === "export") {
            if (tabExportBtn) tabExportBtn.classList.add("is-active");
            if (modeExportEl) modeExportEl.hidden = false;
            populateExportSelectors();
            if (activePaper) {
                refreshExportReadinessAndPreview();
                loadPaperExportsHistory(activePaper.id);
            }
        } else {
            tabEditBtn.classList.add("is-active");
            modeEditEl.hidden = false;
            studentPreviewContainer.replaceChildren();
            answerPreviewContainer.replaceChildren();
        }
    }

    async function ensureBrandingLoaded() {
        if (cachedBranding) return cachedBranding;
        if (window.ExamCraftBranding && window.ExamCraftBranding.getCachedBranding) {
            cachedBranding = window.ExamCraftBranding.getCachedBranding();
            if (cachedBranding) return cachedBranding;
        }
        try {
            const res = await api.getBrandingSettings();
            cachedBranding = res.data || null;
        } catch {
            cachedBranding = null;
        }
        return cachedBranding;
    }

    async function renderStudentPreview() {
        if (!activePaper || !activePaper.paper || !viewer) return;
        const branding = await ensureBrandingLoaded();
        // Create deep clean copy stripped of any accidental answer key keys before rendering
        const studentCopy = JSON.parse(JSON.stringify(activePaper.paper));
        if (Array.isArray(studentCopy.questions)) {
            studentCopy.questions.forEach((q) => {
                delete q.correct_answer;
                if (Array.isArray(q.subquestions)) {
                    q.subquestions.forEach((sq) => delete sq.correct_answer);
                }
            });
        }
        viewer.applyTemplatePresentation(
            studentCopy,
            activePaper.selected_template || null,
            branding,
            activePaper.blueprint || null,
            studentPreviewContainer,
            {
                subjectConfig: activePaper.subject_config || null,
                targetA4Pages: activePaper.target_a4_pages ?? null,
            }
        );
    }

    function renderIsolatedAnswerPreview() {
        if (!activePaper || !viewer) return;
        viewer.renderAnswerKey(
            Array.isArray(activePaper.answer_key) ? activePaper.answer_key : [],
            activePaper.title,
            answerPreviewContainer
        );
    }

    function createSubquestionRow(container, sumHintEl, parentMarksInput, subData = {}) {
        const row = createEl("div", "editor-subq-row");
        const nextIdx = container.querySelectorAll(".editor-subq-row").length;
        const defaultLabel = nextIdx < 26 ? `(${String.fromCharCode(97 + nextIdx)})` : `(${nextIdx + 1})`;
        const lblInput = document.createElement("input");
        lblInput.type = "text";
        lblInput.placeholder = "(a)";
        lblInput.value = subData.label || defaultLabel;

        const txtInput = document.createElement("input");
        txtInput.type = "text";
        txtInput.placeholder = "Subquestion text";
        txtInput.value = subData.question_text || "";

        const mrkInput = document.createElement("input");
        mrkInput.type = "number";
        mrkInput.min = "1";
        mrkInput.max = "100";
        mrkInput.placeholder = "Marks";
        mrkInput.value = String(subData.marks || 1);

        const ansInput = document.createElement("input");
        ansInput.type = "text";
        ansInput.placeholder = "Isolated subquestion answer (optional)";
        ansInput.value = subData.correct_answer || "";

        const rmBtn = createEl("button", "btn btn-danger-outline btn-sm", "Remove");
        rmBtn.type = "button";

        const updateSum = () => {
            if (!sumHintEl) return;
            const rows = container.querySelectorAll(".editor-subq-row");
            if (rows.length === 0) {
                sumHintEl.textContent = "";
                return;
            }
            const subTotal = Array.from(rows).reduce(
                (acc, r) => acc + Number(r.children[2].value || 0),
                0
            );
            const parentM = Number((parentMarksInput && parentMarksInput.value) || 0);
            sumHintEl.textContent =
                subTotal === parentM
                    ? `Subquestions sum: ${subTotal} / ${parentM} marks (matches).`
                    : `Subquestions sum: ${subTotal} marks (must equal parent ${parentM} marks).`;
        };

        mrkInput.addEventListener("input", updateSum);
        rmBtn.addEventListener("click", () => {
            row.remove();
            updateSum();
        });

        row.append(lblInput, txtInput, mrkInput, ansInput, rmBtn);
        container.appendChild(row);
        updateSum();
    }

    function readSubquestionsFromContainer(container) {
        const rows = Array.from(container.querySelectorAll(".editor-subq-row"));
        if (rows.length === 0) return null;
        return rows.map((row) => {
            const rawM = String(row.children[2].value || "").trim();
            return {
                label: row.children[0].value.trim(),
                question_text: row.children[1].value.trim(),
                marks: rawM === "" ? null : Number(rawM),
                correct_answer: row.children[3].value.trim() || null,
            };
        });
    }

    function renderSummaryHeader() {
        if (!activePaper) return;
        const revNum = activePaper.current_revision_number || 1;
        titleEl.textContent = activePaper.title || "Examination Paper";
        const totalMarksText =
            activePaper.total_marks !== null && activePaper.total_marks !== undefined
                ? `Total Marks: ${activePaper.total_marks}`
                : "Unmarked (Optional)";
        subtitleEl.textContent = `${activePaper.class_name || "Class"} • ${
            activePaper.subject_name || "Subject"
        } • ${totalMarksText} • Time: ${activePaper.time_allowed} mins`;
        revBadgeEl.textContent = `Revision ${revNum}`;
        if (activePaper.is_export_ready) {
            readinessBadgeEl.textContent = "Ready for Export";
            readinessBadgeEl.className = "badge status-connected";
        } else if (activePaper.status === "needs_fixes") {
            readinessBadgeEl.textContent = "Needs Fixes";
            readinessBadgeEl.className = "badge status-disconnected";
        } else {
            readinessBadgeEl.textContent = "Draft Review";
            readinessBadgeEl.className = "badge status-checking";
        }
    }

    function renderDetailsAndSectionsPanel() {
        if (!activePaper || !activePaper.paper) return;
        const paper = activePaper.paper;
        paperTitleInput.value = paper.examination_title || activePaper.title || "";
        paperInstrInput.value = paper.general_instructions || paper.instructions || "";
        if (paperA4PagesSel) {
            const rawPages =
                activePaper.target_a4_pages !== undefined && activePaper.target_a4_pages !== null
                    ? activePaper.target_a4_pages
                    : paper.target_a4_pages;
            const pageStr = rawPages != null ? String(rawPages) : "";
            paperA4PagesSel.value = pageStr;
            if (exportA4PagesSel) exportA4PagesSel.value = pageStr;
        }

        const sections = Array.isArray(paper.sections) ? paper.sections : [];
        const secSum = sections.reduce((acc, s) => acc + Number(s.section_marks || 0), 0);
        const printedSum = (paper.questions || []).reduce((acc, q) => acc + Number(q.marks || 0), 0);
        marksSummaryEl.textContent = `Sections Attempted Sum: ${secSum} • Printed Questions Sum: ${printedSum} • Paper Total: ${activePaper.total_marks}`;

        const bpSecMap = {};
        if (activePaper.blueprint && Array.isArray(activePaper.blueprint.sections)) {
            activePaper.blueprint.sections.forEach((bs) => {
                if (bs && bs.section_id) bpSecMap[bs.section_id] = bs;
            });
        }

        sectionsListEl.replaceChildren();
        sections.forEach((sec, idx) => {
            const row = createEl("div", "editor-section-row");
            const bpSec = bpSecMap[sec.section_id];
            const choiceNote =
                bpSec && bpSec.is_compulsory === false
                    ? `Optional: Attempt ${bpSec.questions_to_attempt} of ${bpSec.total_questions}`
                    : "Compulsory";
            const info = createEl(
                "div",
                "",
                `${sec.section_id}: ${sec.section_title || ""} (${sec.section_marks} marks · ${choiceNote})`
            );
            const btnWrap = createEl("div", "action-buttons");
            const upBtn = createEl("button", "btn btn-ghost btn-sm", "Move Section Up");
            upBtn.type = "button";
            upBtn.disabled = idx === 0;
            upBtn.addEventListener("click", () => moveSectionOrder(idx, -1));

            const downBtn = createEl("button", "btn btn-ghost btn-sm", "Move Section Down");
            downBtn.type = "button";
            downBtn.disabled = idx === sections.length - 1;
            downBtn.addEventListener("click", () => moveSectionOrder(idx, 1));

            btnWrap.append(upBtn, downBtn);
            row.append(info, btnWrap);
            sectionsListEl.appendChild(row);
        });
    }

    async function moveSectionOrder(index, delta) {
        if (!activePaper || !activePaper.paper) return;
        const sections = activePaper.paper.sections || [];
        const targetIdx = index + delta;
        if (targetIdx < 0 || targetIdx >= sections.length) return;
        const nextSections = sections.map((s) => s.section_id);
        const tmp = nextSections[index];
        nextSections[index] = nextSections[targetIdx];
        nextSections[targetIdx] = tmp;

        hideAlert();
        try {
            const res = await api.updatePaperStructure(activePaper.id, {
                expected_revision_number: activePaper.current_revision_number,
                section_order: nextSections,
                change_note: `Reordered section ${tmp}`,
            });
            applyLoadedPaper(res.data);
            await loadPaperDropdown(activePaper.id);
            showAlert("success", res.message || "Section order updated in new revision.");
        } catch (err) {
            showAlert("error", err.message || "Unable to reorder sections.");
        }
    }

    async function moveQuestionOrder(index, delta) {
        if (!activePaper || !activePaper.paper) return;
        const questions = activePaper.paper.questions || [];
        const targetIdx = index + delta;
        if (targetIdx < 0 || targetIdx >= questions.length) return;
        const nextOrder = questions.map((q) => q.question_id);
        const movedId = nextOrder[index];
        nextOrder[index] = nextOrder[targetIdx];
        nextOrder[targetIdx] = movedId;

        hideAlert();
        try {
            const res = await api.updatePaperStructure(activePaper.id, {
                expected_revision_number: activePaper.current_revision_number,
                question_order: nextOrder,
                change_note: `Reordered question ${movedId}`,
            });
            selectedQuestionId = movedId;
            applyLoadedPaper(res.data);
            await loadPaperDropdown(activePaper.id);
            showAlert("success", res.message || "Question order updated in new revision.");
        } catch (err) {
            showAlert("error", err.message || "Unable to reorder questions.");
        }
    }

    function renderAddSectionSelect() {
        addSectionSel.replaceChildren();
        const sections = (activePaper && activePaper.paper && activePaper.paper.sections) || [];
        sections.forEach((sec) => {
            const opt = createEl(
                "option",
                "",
                `${sec.section_id} — ${sec.section_title || sec.question_type} (${sec.section_marks} marks)`
            );
            opt.value = sec.section_id;
            addSectionSel.appendChild(opt);
        });
    }

    function renderQuestionsList() {
        qListEl.replaceChildren();
        const questions = (activePaper && activePaper.paper && activePaper.paper.questions) || [];
        qCountEl.textContent = `${questions.length} question(s)`;

        const report = (activePaper && activePaper.validation_report) || null;
        const issuesByQid = {};
        if (report && Array.isArray(report.issues)) {
            report.issues.forEach((iss) => {
                (iss.affected_question_ids || []).forEach((qid) => {
                    issuesByQid[qid] = issuesByQid[qid] || [];
                    issuesByQid[qid].push(iss.severity);
                });
            });
        }

        if (questions.length === 0) {
            qListEl.appendChild(createEl("p", "field-hint", "No questions found in this paper."));
            return;
        }

        if (!getSelectedQuestion()) {
            selectedQuestionId = questions[0].question_id;
        }

        questions.forEach((q, idx) => {
            const wrap = createEl("div", "editor-q-row-wrap");
            const btn = createEl(
                "button",
                `editor-q-item${q.question_id === selectedQuestionId ? " is-selected" : ""}`
            );
            btn.type = "button";
            const sevs = issuesByQid[q.question_id] || [];
            const flagLabel = sevs.includes("error")
                ? " [Error]"
                : sevs.includes("warning")
                ? " [Warning]"
                : "";
            const headerLine = createEl(
                "strong",
                "",
                `Q${q.question_number} (${q.question_id}) • ${q.question_type} • ${q.marks}m${flagLabel}`
            );
            const previewText = String(q.question_text || "").slice(0, 95);
            const subLine = createEl("div", "field-hint", previewText);
            btn.append(headerLine, subLine);
            btn.addEventListener("click", () => {
                selectedQuestionId = q.question_id;
                activeProposal = null;
                renderQuestionsList();
                populateSelectedQuestionForm();
                renderProposalBox();
            });

            const moveBtns = createEl("div", "editor-q-move-btns");
            const upBtn = createEl("button", "btn btn-ghost btn-sm", "↑");
            upBtn.type = "button";
            upBtn.title = `Move ${q.question_id} up`;
            upBtn.disabled = idx === 0;
            upBtn.addEventListener("click", () => moveQuestionOrder(idx, -1));

            const downBtn = createEl("button", "btn btn-ghost btn-sm", "↓");
            downBtn.type = "button";
            downBtn.title = `Move ${q.question_id} down`;
            downBtn.disabled = idx === questions.length - 1;
            downBtn.addEventListener("click", () => moveQuestionOrder(idx, 1));

            moveBtns.append(upBtn, downBtn);
            wrap.append(btn, moveBtns);
            qListEl.appendChild(wrap);
        });
    }

    function updateTypeFormVisibility(typeSel, optsWrap, hintEl) {
        const val = typeSel.value;
        if (optsWrap) optsWrap.hidden = val !== "mcq";
        if (hintEl) hintEl.textContent = QTYPE_HINTS[val] || "";
    }

    function populateSelectedQuestionForm() {
        const q = getSelectedQuestion();
        if (!q) {
            selectedHeadingEl.textContent = "Select a Question";
            deleteQuestionBtn.disabled = true;
            saveQuestionBtn.disabled = true;
            requestRegenBtn.disabled = true;
            editSubqListEl.replaceChildren();
            return;
        }
        const ak = findAnswerEntry(q.question_id);
        selectedHeadingEl.textContent = `Editing Q${q.question_number} (${q.question_id} · ${q.section_id || ""})`;

        const allowed = getAllowedQuestionTypes();
        editTypeSel.value = allowed.includes(q.question_type) ? q.question_type : allowed[0];
        editMarksInput.value = String(q.marks || 1);
        editDiffSel.value = q.difficulty_level || "Medium";
        editChapterInput.value = q.chapter || "";
        editTopicInput.value = q.topic || "";
        editTextInput.value = q.question_text || "";
        editOptsInput.value = Array.isArray(q.options) ? q.options.join("\n") : "";
        editAnswerInput.value = (ak && ak.correct_answer) || "";
        editNoteInput.value = "";
        updateTypeFormVisibility(editTypeSel, editOptsWrap, editTypeHintEl);

        const secObj = ((activePaper.paper && activePaper.paper.sections) || []).find(
            (s) => s.section_id === q.section_id
        );
        editSecInstrInput.value = (secObj && secObj.instructions) || "";

        editSubqListEl.replaceChildren();
        editSubqSumHintEl.textContent = "";
        const subAnswersByLabel = {};
        if (ak && Array.isArray(ak.subquestion_answers)) {
            ak.subquestion_answers.forEach((sa) => {
                if (sa && sa.label) subAnswersByLabel[sa.label] = sa.correct_answer || "";
            });
        }
        if (Array.isArray(q.subquestions)) {
            q.subquestions.forEach((sq) => {
                createSubquestionRow(editSubqListEl, editSubqSumHintEl, editMarksInput, {
                    label: sq.label,
                    question_text: sq.question_text,
                    marks: sq.marks,
                    correct_answer: subAnswersByLabel[sq.label] || "",
                });
            });
        }

        deleteQuestionBtn.disabled = false;
        saveQuestionBtn.disabled = false;
        requestRegenBtn.disabled = false;
    }

    function renderProposalBox() {
        if (!activeProposal || activeProposal.status !== "pending") {
            proposalBoxEl.hidden = true;
            return;
        }
        proposalRationaleEl.textContent =
            activeProposal.rationale ||
            `Mode: ${activeProposal.mode} (${activeProposal.provider || "LLM"} / ${activeProposal.model || ""})`;
        proposalOrigTextEl.textContent =
            (activeProposal.original_question && activeProposal.original_question.question_text) || "";
        const pq = activeProposal.proposed_question || {};
        proposalNewTextEl.textContent = pq.question_text || "";
        const optsText = Array.isArray(pq.options) && pq.options.length
            ? ` | Options: ${pq.options.join(" / ")}`
            : "";
        proposalNewMetaEl.textContent = `Type: ${pq.question_type} • Marks: ${pq.marks} • Difficulty: ${pq.difficulty_level}${optsText}`;
        const pak = activeProposal.proposed_answer_key;
        proposalNewAnswerEl.textContent =
            pak && pak.correct_answer
                ? `Proposed Answer Key: ${pak.correct_answer}`
                : "No answer key entry provided.";
        proposalBoxEl.hidden = false;
    }

    function jumpToQuestion(qid) {
        if (!qid) return;
        selectedQuestionId = qid;
        activeProposal = null;
        renderQuestionsList();
        populateSelectedQuestionForm();
        renderProposalBox();
        if (questionCardEl && typeof questionCardEl.scrollIntoView === "function") {
            questionCardEl.scrollIntoView({ behavior: "smooth", block: "nearest" });
        }
    }

    function renderValidationPanel() {
        validationIssuesEl.replaceChildren();
        const report = activePaper && activePaper.validation_report;
        if (!report) {
            validationSummaryEl.textContent =
                "Validation has not been run for this revision yet. Click 'Run Validation' above.";
            ackWarningsBtn.hidden = true;
            return;
        }
        const sum = report.summary || {};
        validationSummaryEl.textContent = `Status: ${report.status} • Errors: ${
            sum.errors || 0
        } • Warnings: ${sum.warnings || 0} (Unacknowledged: ${
            sum.unacknowledged_warnings || 0
        }) • Suggestions: ${sum.suggestions || 0}`;

        const ackSet = new Set(activePaper.acknowledged_warning_ids || []);
        const issues = report.issues || [];
        const unackWarnIds = issues
            .filter((i) => i.severity === "warning" && !ackSet.has(i.issue_id))
            .map((i) => i.issue_id);
        ackWarningsBtn.hidden = unackWarnIds.length === 0;

        if (issues.length === 0) {
            validationIssuesEl.appendChild(
                createEl("p", "field-hint", "No validation issues reported.")
            );
            return;
        }

        issues.forEach((iss) => {
            const firstQid =
                Array.isArray(iss.affected_question_ids) && iss.affected_question_ids.length > 0
                    ? iss.affected_question_ids[0]
                    : null;
            const card = createEl(
                "div",
                `validation-issue-card sev-${iss.severity}${firstQid ? " is-clickable" : ""}`
            );
            const isAck = iss.severity === "warning" && ackSet.has(iss.issue_id);
            const affectedText = firstQid
                ? ` · Questions: ${iss.affected_question_ids.join(", ")}`
                : "";
            const title = createEl(
                "strong",
                "",
                `[${String(iss.severity || "").toUpperCase()}${isAck ? " · ACKNOWLEDGED" : ""}] ${
                    iss.rule_code
                }${affectedText}`
            );
            const msg = createEl("div", "", iss.message);
            const rec = createEl("div", "field-hint", iss.recommended_action || "");
            card.append(title, msg, rec);
            if (firstQid) {
                card.setAttribute("role", "button");
                card.setAttribute("tabindex", "0");
                card.addEventListener("click", () => jumpToQuestion(firstQid));
                card.addEventListener("keydown", (ev) => {
                    if (ev.key === "Enter" || ev.key === " ") {
                        ev.preventDefault();
                        jumpToQuestion(firstQid);
                    }
                });
            }
            validationIssuesEl.appendChild(card);
        });
    }

    function populateCompareSelectors() {
        const prevFrom = compareFromSel.value;
        const prevTo = compareToSel.value;
        compareFromSel.replaceChildren();
        compareToSel.replaceChildren();
        const sortedAsc = [...revisionsCache].sort(
            (a, b) => Number(a.revision_number) - Number(b.revision_number)
        );
        sortedAsc.forEach((rev) => {
            const label = `Rev ${rev.revision_number} (${rev.change_source})`;
            const o1 = createEl("option", "", label);
            o1.value = String(rev.revision_number);
            const o2 = createEl("option", "", label);
            o2.value = String(rev.revision_number);
            compareFromSel.appendChild(o1);
            compareToSel.appendChild(o2);
        });
        if (sortedAsc.length >= 2) {
            compareFromSel.value = prevFrom || String(sortedAsc[0].revision_number);
            compareToSel.value =
                prevTo || String(sortedAsc[sortedAsc.length - 1].revision_number);
        } else if (sortedAsc.length === 1) {
            compareFromSel.value = String(sortedAsc[0].revision_number);
            compareToSel.value = String(sortedAsc[0].revision_number);
        }
    }

    function renderComparisonResult(diff) {
        compareResultsEl.replaceChildren();
        if (!diff) return;
        const sum = diff.summary || {};
        const head = createEl(
            "p",
            "alert alert-info",
            `Comparing Revision ${diff.from_revision} -> Revision ${diff.to_revision}: `
                + `${sum.added || 0} added, ${sum.deleted || 0} deleted, ${sum.modified || 0} modified, `
                + `${sum.marks_changed || 0} marks changed, ${sum.answer_keys_changed || 0} answer keys changed.`
        );
        compareResultsEl.appendChild(head);

        const grid = createEl("div", "diff-grid");
        const addCard = (heading, lines) => {
            const card = createEl("div", "diff-card");
            card.appendChild(createEl("strong", "", heading));
            if (lines.length === 0) {
                card.appendChild(createEl("p", "field-hint", "None"));
            } else {
                const ul = document.createElement("ul");
                lines.forEach((line) => ul.appendChild(createEl("li", "", line)));
                card.appendChild(ul);
            }
            grid.appendChild(card);
        };

        addCard(
            "Added Questions",
            (diff.added_questions || []).map(
                (q) => `${q.question_id} (${q.marks}m): ${String(q.question_text || "").slice(0, 80)}`
            )
        );
        addCard(
            "Deleted Questions",
            (diff.deleted_questions || []).map(
                (q) => `${q.question_id} (${q.marks}m): ${String(q.question_text || "").slice(0, 80)}`
            )
        );
        addCard(
            "Modified Questions",
            (diff.modified_questions || []).map(
                (m) => `${m.question_id}: changed ${Object.keys(m.changes || {}).join(", ")}`
            )
        );
        addCard(
            "Changed Marks",
            (diff.changed_marks || []).map(
                (m) => `${m.question_id}: ${m.from_marks} -> ${m.to_marks} marks`
            )
        );
        addCard(
            "Changed Answer Keys",
            (diff.changed_answer_keys || []).map(
                (a) => `${a.question_id}: "${a.from_answer || "(none)"}" -> "${a.to_answer || "(none)"}"`
            )
        );
        compareResultsEl.appendChild(grid);
    }

    async function loadRevisionsTable(paperId) {
        revisionsBodyEl.replaceChildren();
        try {
            const res = await api.getPaperRevisions(paperId);
            revisionsCache = res.data || [];
            revisionsCache.forEach((rev) => {
                const tr = document.createElement("tr");
                tr.append(
                    createEl("td", "", `Rev ${rev.revision_number}`),
                    createEl("td", "", rev.change_source),
                    createEl("td", "", rev.change_note || "-"),
                    createEl("td", "", rev.created_at || "")
                );
                const tdAct = document.createElement("td");
                if (activePaper && rev.revision_number !== activePaper.current_revision_number) {
                    const restoreBtn = createEl("button", "btn btn-secondary btn-sm", "Restore");
                    restoreBtn.type = "button";
                    restoreBtn.addEventListener("click", async () => {
                        if (
                            !window.confirm(
                                `Restore Revision ${rev.revision_number} as a new revision? Existing history will remain intact.`
                            )
                        ) {
                            return;
                        }
                        hideAlert();
                        try {
                            const r = await api.restorePaperRevision(paperId, rev.revision_number);
                            applyLoadedPaper(r.data);
                            showAlert("success", r.message || "Revision restored as new revision.");
                        } catch (err) {
                            showAlert("error", err.message || "Unable to restore revision.");
                        }
                    });
                    tdAct.appendChild(restoreBtn);
                } else {
                    tdAct.appendChild(createEl("span", "field-hint", "Current"));
                }
                tr.appendChild(tdAct);
                revisionsBodyEl.appendChild(tr);
            });
            populateCompareSelectors();
            populateExportSelectors();
        } catch (err) {
            showAlert("error", `Failed to load revision history: ${err.message}`);
        }
    }

    function showExportStatus(type, msg) {
        if (!exportStatusEl) return;
        exportStatusEl.className = `alert alert-${type} form-field-spaced`;
        exportStatusEl.textContent = msg;
        exportStatusEl.hidden = false;
    }

    function hideExportStatus() {
        if (!exportStatusEl) return;
        exportStatusEl.hidden = true;
        exportStatusEl.textContent = "";
    }

    function populateExportSelectors() {
        if (!exportRevSel) return;
        const prev = exportRevSel.value;
        exportRevSel.replaceChildren();
        const sortedDesc = [...revisionsCache].sort(
            (a, b) => Number(b.revision_number) - Number(a.revision_number)
        );
        sortedDesc.forEach((rev) => {
            const opt = createEl(
                "option",
                "",
                `Revision ${rev.revision_number} (${rev.change_source})`
            );
            opt.value = String(rev.revision_number);
            exportRevSel.appendChild(opt);
        });
        if (prev && sortedDesc.some((r) => String(r.revision_number) === prev)) {
            exportRevSel.value = prev;
        } else if (activePaper && activePaper.current_revision_number) {
            exportRevSel.value = String(activePaper.current_revision_number);
        }

        if (exportA4PagesSel && activePaper) {
            const paperObj = activePaper.paper || {};
            const rawPages =
                activePaper.target_a4_pages != null
                    ? activePaper.target_a4_pages
                    : paperObj.target_a4_pages;
            exportA4PagesSel.value = rawPages != null ? String(rawPages) : "";
        }
    }

    function renderExportReadinessBox(previewData) {
        if (!exportReadinessBox || !previewData) return;
        exportReadinessBox.replaceChildren();
        const ready = Boolean(previewData.is_export_ready);
        const r = previewData.readiness || {};
        const sum = r.summary || {};

        let statusText = "Ready to Export";
        let boxClass = "phase-notice is-ready form-field-spaced";
        if (!ready) {
            if ((sum.errors || 0) > 0 || r.paper_status === "needs_fixes") {
                statusText = `Needs Fixes (${sum.errors || 0} blocking error(s))`;
                boxClass = "phase-notice is-missing form-field-spaced";
            } else {
                statusText = `Warnings Requiring Acknowledgement (${sum.unacknowledged_warnings || 0} warning(s))`;
                boxClass = "phase-notice is-warn form-field-spaced";
            }
        }
        exportReadinessBox.className = boxClass;
        const strong = createEl("strong", "", `Revision ${previewData.revision_number}: ${statusText}`);
        exportReadinessBox.appendChild(strong);

        const reqTxt =
            previewData.requested_a4_pages != null
                ? `${previewData.requested_a4_pages}`
                : "Automatic Pagination";
        const pMeta = createEl("p", "", `Page Size: A4 (210mm × 297mm) · Requested pages: ${reqTxt}`);
        exportReadinessBox.appendChild(pMeta);

        if (ready) {
            if (previewData.format === "pdf" && previewData.page_count_verified) {
                const targetStatus =
                    previewData.requested_a4_pages == null
                        ? "Automatic Pagination"
                        : previewData.pagination_target_achieved
                        ? "Pagination target achieved."
                        : "Pagination target not achieved.";
                exportReadinessBox.appendChild(
                    createEl(
                        "p",
                        "",
                        `Actual PDF pages: ${previewData.actual_page_count} · Status: ${targetStatus}`
                    )
                );
            } else if (previewData.format === "docx") {
                exportReadinessBox.appendChild(
                    createEl("p", "", "Actual DOCX pages: Page count not verified (no document renderer)")
                );
            }
            if (previewData.pagination_warning) {
                exportReadinessBox.appendChild(
                    createEl("p", "field-hint", `Pagination Warning: ${previewData.pagination_warning}`)
                );
            }
            if (previewData.font_warning) {
                exportReadinessBox.appendChild(
                    createEl("p", "field-hint", previewData.font_warning)
                );
            }
        }
    }

    async function refreshExportReadinessAndPreview() {
        if (!activePaper || !exportReadinessBox) return;
        const revNum = Number((exportRevSel && exportRevSel.value) || activePaper.current_revision_number);
        const fmt = (exportFormatSel && exportFormatSel.value) || "pdf";
        const docType = (exportDocTypeSel && exportDocTypeSel.value) || "student_paper";
        const reqPages = exportA4PagesSel && exportA4PagesSel.value ? Number(exportA4PagesSel.value) : null;

        exportReadinessBox.className = "phase-notice form-field-spaced";
        exportReadinessBox.textContent = "Checking export readiness and A4 pagination...";
        try {
            const [res, valRes] = await Promise.all([
                api.previewPaperExport(activePaper.id, {
                    revision_number: revNum,
                    format: fmt,
                    document_type: docType,
                    target_a4_pages: reqPages,
                }),
                api.getPaperValidation(activePaper.id, revNum).catch(() => null),
            ]);
            renderExportReadinessBox(res.data);
            renderExportWarningsPanel(valRes && valRes.data ? valRes.data : null);
        } catch (err) {
            exportReadinessBox.className = "phase-notice is-missing form-field-spaced";
            exportReadinessBox.textContent = err.message || "Unable to verify export readiness.";
        }
    }

    function renderExportWarningsPanel(valWrapper) {
        if (!exportWarningsPanel || !exportWarningsList || !exportAckWarningsBtn) return;
        exportWarningsList.replaceChildren();
        const report = valWrapper && valWrapper.validation_report ? valWrapper.validation_report : null;
        const issues = report && Array.isArray(report.issues) ? report.issues : [];
        const ackSet = new Set(
            (valWrapper && valWrapper.acknowledged_warning_ids) ||
                (report && report.acknowledged_warning_ids) ||
                []
        );
        const blockingOrWarn = issues.filter(
            (i) => i.severity === "error" || (i.severity === "warning" && !ackSet.has(i.issue_id))
        );
        if (blockingOrWarn.length === 0) {
            exportWarningsPanel.hidden = true;
            exportAckWarningsBtn.hidden = true;
            return;
        }
        exportWarningsPanel.hidden = false;
        const unackWarnings = blockingOrWarn.filter((i) => i.severity === "warning");
        exportAckWarningsBtn.hidden = unackWarnings.length === 0;
        exportAckWarningsBtn.dataset.warnIds = JSON.stringify(unackWarnings.map((w) => w.issue_id));

        blockingOrWarn.slice(0, 30).forEach((iss) => {
            const card = createEl("div", `validation-issue-card sev-${iss.severity}`);
            const qids =
                Array.isArray(iss.affected_question_ids) && iss.affected_question_ids.length
                    ? ` · Questions: ${iss.affected_question_ids.join(", ")}`
                    : "";
            card.append(
                createEl("strong", "", `[${String(iss.severity || "").toUpperCase()}] ${iss.rule_code}${qids}`),
                createEl("div", "", iss.message || "")
            );
            exportWarningsList.appendChild(card);
        });
    }

    async function loadPaperExportsHistory(paperId) {
        if (!exportsBodyEl) return;
        exportsBodyEl.replaceChildren();
        try {
            const res = await api.listPaperExports(paperId);
            const items = res.data || [];
            if (items.length === 0) {
                const tr = document.createElement("tr");
                const td = createEl("td", "field-hint", "No exports generated for this paper yet.");
                td.colSpan = 8;
                tr.appendChild(td);
                exportsBodyEl.appendChild(tr);
                return;
            }
            items.forEach((item) => {
                const tr = document.createElement("tr");
                const reqTxt =
                    item.requested_a4_pages != null
                        ? `${item.requested_a4_pages} Page(s)`
                        : "Automatic";
                const actTxt =
                    item.page_count_verified && item.actual_page_count != null
                        ? `${item.actual_page_count} Page(s)`
                        : "Page count not verified";
                const statusTxt =
                    item.pagination_target_achieved === false
                        ? "Target Not Achieved"
                        : item.pagination_target_achieved === true
                        ? "Target Achieved"
                        : "Generated";
                tr.append(
                    createEl("td", "", item.created_at || ""),
                    createEl("td", "", `Rev ${item.revision_number}`),
                    createEl(
                        "td",
                        "",
                        item.document_type === "answer_key" ? "Answer Key" : "Student Paper"
                    ),
                    createEl("td", "", String(item.format || "").toUpperCase()),
                    createEl("td", "", reqTxt),
                    createEl("td", "", actTxt),
                    createEl("td", "", statusTxt)
                );
                const tdDl = document.createElement("td");
                const dlBtn = createEl("button", "btn btn-secondary btn-sm", "Download");
                dlBtn.type = "button";
                dlBtn.addEventListener("click", async () => {
                    hideExportStatus();
                    dlBtn.disabled = true;
                    try {
                        await api.downloadPaperExport(paperId, item.export_uid, item.filename);
                    } catch (err) {
                        showExportStatus("error", `Download Failed: ${err.message}`);
                    } finally {
                        dlBtn.disabled = false;
                    }
                });
                tdDl.appendChild(dlBtn);
                tr.appendChild(tdDl);
                exportsBodyEl.appendChild(tr);
            });
        } catch (err) {
            const tr = document.createElement("tr");
            const td = createEl("td", "field-hint", err.message || "Unable to load export history.");
            td.colSpan = 8;
            tr.appendChild(td);
            exportsBodyEl.appendChild(tr);
        }
    }

    function applyLoadedPaper(paperObj) {
        activePaper = paperObj;
        try {
            window.localStorage.setItem(LAST_PAPER_STORAGE_KEY, String(paperObj.id));
        } catch {
            // ignore
        }
        emptyStateEl.hidden = true;
        workspaceEl.hidden = false;
        populateQuestionTypeSelects();
        renderSummaryHeader();
        renderDetailsAndSectionsPanel();
        renderAddSectionSelect();
        renderQuestionsList();
        populateSelectedQuestionForm();
        renderProposalBox();
        renderValidationPanel();
        loadRevisionsTable(paperObj.id);
        if (modeExportEl && !modeExportEl.hidden) {
            populateExportSelectors();
            refreshExportReadinessAndPreview();
            loadPaperExportsHistory(paperObj.id);
        }
        if (!modePreviewEl.hidden) {
            if (!studentPreviewContainer.hidden) {
                renderStudentPreview();
            } else if (!answerPreviewContainer.hidden) {
                renderIsolatedAnswerPreview();
            }
        }
    }

    async function loadPaperDropdown(selectedId = null) {
        try {
            const res = await api.listPapers({ per_page: 50 });
            const items = res.data || [];
            paperSelect.replaceChildren();
            if (items.length === 0) {
                paperSelect.appendChild(createEl("option", "", "No saved papers yet"));
                return items;
            }
            const placeholder = createEl("option", "", "Select saved paper...");
            placeholder.value = "";
            paperSelect.appendChild(placeholder);
            items.forEach((p) => {
                const opt = createEl(
                    "option",
                    "",
                    `#${p.id}: ${p.title} (Rev ${p.current_revision_number})`
                );
                opt.value = String(p.id);
                paperSelect.appendChild(opt);
            });
            if (selectedId && items.some((p) => String(p.id) === String(selectedId))) {
                paperSelect.value = String(selectedId);
            }
            return items;
        } catch (err) {
            showAlert("error", `Failed to list saved papers: ${err.message}`);
            return [];
        }
    }

    async function openPaperInEditor(paperId) {
        hideAlert();
        try {
            const res = await api.getSavedPaper(paperId);
            if (!res || !res.data) return;
            selectedQuestionId = null;
            activeProposal = null;
            await loadPaperDropdown(paperId);
            applyLoadedPaper(res.data);
            setActiveWorkspaceTab("edit");
        } catch (err) {
            showAlert("error", err.message || "Unable to load selected paper.");
        }
    }

    async function initPaperEditor() {
        hideAlert();
        let targetId = activePaper ? activePaper.id : null;
        if (!targetId) {
            try {
                const raw = window.localStorage.getItem(LAST_PAPER_STORAGE_KEY);
                if (raw && Number(raw) > 0) targetId = Number(raw);
            } catch {
                // ignore
            }
        }
        const items = await loadPaperDropdown(targetId);
        if (targetId && items.some((p) => Number(p.id) === Number(targetId))) {
            await openPaperInEditor(targetId);
        } else if (items.length > 0 && !activePaper) {
            paperSelect.value = String(items[0].id);
            await openPaperInEditor(items[0].id);
        }
    }

    tabEditBtn.addEventListener("click", () => setActiveWorkspaceTab("edit"));
    tabPreviewBtn.addEventListener("click", () => setActiveWorkspaceTab("preview"));
    tabAnswerPreviewBtn.addEventListener("click", () => setActiveWorkspaceTab("answer_preview"));
    tabCompareBtn.addEventListener("click", () => setActiveWorkspaceTab("compare"));
    if (tabExportBtn) {
        tabExportBtn.addEventListener("click", () => setActiveWorkspaceTab("export"));
    }

    editTypeSel.addEventListener("change", () =>
        updateTypeFormVisibility(editTypeSel, editOptsWrap, editTypeHintEl)
    );
    addTypeSel.addEventListener("change", () =>
        updateTypeFormVisibility(addTypeSel, addOptsWrap, addTypeHintEl)
    );
    regenModeSel.addEventListener("change", () => {
        regenTargetTypeWrap.hidden = regenModeSel.value !== "change_question_type";
    });

    editAddSubqBtn.addEventListener("click", () =>
        createSubquestionRow(editSubqListEl, editSubqSumHintEl, editMarksInput, {})
    );
    addSubqBtn.addEventListener("click", () =>
        createSubquestionRow(addSubqListEl, null, addMarksInput, {})
    );

    loadPaperBtn.addEventListener("click", () => {
        if (paperSelect.value) openPaperInEditor(Number(paperSelect.value));
    });

    showAddBtn.addEventListener("click", () => {
        setActiveWorkspaceTab("edit");
        addCardEl.hidden = false;
        addSubqListEl.replaceChildren();
        updateTypeFormVisibility(addTypeSel, addOptsWrap, addTypeHintEl);
    });
    cancelAddBtn.addEventListener("click", () => {
        addCardEl.hidden = true;
    });

    detailsForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        hideAlert();
        if (!activePaper) return;
        const newTitle = paperTitleInput.value.trim();
        if (!newTitle) {
            showAlert("error", "Paper title is required.");
            return;
        }
        saveDetailsBtn.disabled = true;
        try {
            const selectedPages =
                paperA4PagesSel && paperA4PagesSel.value ? Number(paperA4PagesSel.value) : null;
            const res = await api.updatePaperStructure(activePaper.id, {
                expected_revision_number: activePaper.current_revision_number,
                title: newTitle,
                general_instructions: paperInstrInput.value.trim(),
                target_a4_pages: selectedPages,
                change_note: "Updated paper title, instructions, and A4 page count",
            });
            applyLoadedPaper(res.data);
            await loadPaperDropdown(activePaper.id);
            showAlert("success", res.message || "Paper details saved in new revision.");
        } catch (err) {
            showAlert("error", err.message || "Failed to save paper details.");
        } finally {
            saveDetailsBtn.disabled = false;
        }
    });

    editForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        hideAlert();
        const q = getSelectedQuestion();
        if (!activePaper || !q) return;

        const subqs = readSubquestionsFromContainer(editSubqListEl);
        const payload = {
            expected_revision_number: activePaper.current_revision_number,
            question_type: editTypeSel.value,
            marks: String(editMarksInput.value || "").trim() === "" ? null : Number(editMarksInput.value),
            difficulty_level: editDiffSel.value,
            question_text: editTextInput.value.trim(),
            correct_answer: editAnswerInput.value.trim() || null,
            instructions: editSecInstrInput.value.trim(),
            chapter: editChapterInput.value.trim() || null,
            topic: editTopicInput.value.trim() || null,
            subquestions: subqs,
            change_note: editNoteInput.value.trim() || `Edited ${q.question_id}`,
        };
        if (editTypeSel.value === "mcq") {
            payload.options = parseOptionsTextarea(editOptsInput.value);
        } else {
            payload.options = null;
        }

        saveQuestionBtn.disabled = true;
        saveQuestionBtn.textContent = "Saving...";
        try {
            const res = await api.editPaperQuestion(activePaper.id, q.question_id, payload);
            activeProposal = null;
            applyLoadedPaper(res.data);
            await loadPaperDropdown(activePaper.id);
            showAlert("success", res.message || "Question updated in new revision.");
        } catch (err) {
            showAlert("error", err.message || "Failed to save question edit.");
        } finally {
            saveQuestionBtn.disabled = false;
            saveQuestionBtn.textContent = "Save Question Edit";
        }
    });

    addForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        hideAlert();
        if (!activePaper) return;
        const subqs = readSubquestionsFromContainer(addSubqListEl);
        const payload = {
            expected_revision_number: activePaper.current_revision_number,
            section_id: addSectionSel.value,
            question_type: addTypeSel.value,
            marks: String(addMarksInput.value || "").trim() === "" ? null : Number(addMarksInput.value),
            difficulty_level: addDiffSel.value,
            question_text: addTextInput.value.trim(),
            correct_answer: addAnswerInput.value.trim() || null,
            subquestions: subqs,
            chapter: addChapterInput.value.trim() || null,
            topic: addTopicInput.value.trim() || null,
        };
        if (addTypeSel.value === "mcq") {
            payload.options = parseOptionsTextarea(addOptsInput.value);
        }

        submitAddBtn.disabled = true;
        submitAddBtn.textContent = "Adding...";
        try {
            const res = await api.addPaperQuestion(activePaper.id, payload);
            addForm.reset();
            addSubqListEl.replaceChildren();
            addCardEl.hidden = true;
            addOptsWrap.hidden = true;
            const addedList = (res.data && res.data.paper && res.data.paper.questions) || [];
            if (addedList.length > 0) {
                selectedQuestionId = addedList[addedList.length - 1].question_id;
            }
            applyLoadedPaper(res.data);
            await loadPaperDropdown(activePaper.id);
            showAlert("success", res.message || "Question added as new revision.");
        } catch (err) {
            showAlert("error", err.message || "Failed to add question.");
        } finally {
            submitAddBtn.disabled = false;
            submitAddBtn.textContent = "Save New Question";
        }
    });

    deleteQuestionBtn.addEventListener("click", async () => {
        hideAlert();
        const q = getSelectedQuestion();
        if (!activePaper || !q) return;
        if (!window.confirm(`Delete question ${q.question_id}? A new revision will be saved without altering earlier revisions.`)) {
            return;
        }
        deleteQuestionBtn.disabled = true;
        try {
            const res = await api.deletePaperQuestion(activePaper.id, q.question_id, {
                expected_revision_number: activePaper.current_revision_number,
            });
            selectedQuestionId = null;
            activeProposal = null;
            applyLoadedPaper(res.data);
            await loadPaperDropdown(activePaper.id);
            showAlert("success", res.message || "Question deleted in new revision.");
        } catch (err) {
            showAlert("error", err.message || "Failed to delete question.");
            deleteQuestionBtn.disabled = false;
        }
    });

    requestRegenBtn.addEventListener("click", async () => {
        hideAlert();
        const q = getSelectedQuestion();
        if (!activePaper || !q) return;
        const payload = {
            mode: regenModeSel.value,
            instruction: regenInstrInput.value.trim(),
        };
        if (regenModeSel.value === "change_question_type") {
            payload.target_question_type = regenTargetTypeSel.value;
        }

        requestRegenBtn.disabled = true;
        requestRegenBtn.textContent = "Generating Proposal...";
        try {
            const res = await api.regeneratePaperQuestion(activePaper.id, q.question_id, payload);
            activeProposal = res.data || null;
            renderProposalBox();
            showAlert("info", res.message || "AI proposal ready. Accept or reject below.");
        } catch (err) {
            showAlert("error", err.message || "AI question regeneration failed.");
        } finally {
            requestRegenBtn.disabled = false;
            requestRegenBtn.textContent = "Propose AI Regeneration";
        }
    });

    acceptProposalBtn.addEventListener("click", async () => {
        hideAlert();
        if (!activePaper || !activeProposal) return;
        acceptProposalBtn.disabled = true;
        try {
            const res = await api.acceptQuestionProposal(
                activePaper.id,
                activeProposal.proposal_uid,
                { expected_revision_number: activePaper.current_revision_number }
            );
            activeProposal = null;
            applyLoadedPaper(res.data);
            await loadPaperDropdown(activePaper.id);
            showAlert("success", res.message || "AI proposal accepted into new revision.");
        } catch (err) {
            showAlert("error", err.message || "Failed to accept AI proposal.");
        } finally {
            acceptProposalBtn.disabled = false;
        }
    });

    rejectProposalBtn.addEventListener("click", async () => {
        hideAlert();
        if (!activePaper || !activeProposal) return;
        rejectProposalBtn.disabled = true;
        try {
            await api.rejectQuestionProposal(activePaper.id, activeProposal.proposal_uid);
            activeProposal = null;
            renderProposalBox();
            showAlert("info", "AI proposal rejected. Paper remains unchanged.");
        } catch (err) {
            showAlert("error", err.message || "Failed to reject proposal.");
        } finally {
            rejectProposalBtn.disabled = false;
        }
    });

    validateBtn.addEventListener("click", async () => {
        hideAlert();
        if (!activePaper) return;
        validateBtn.disabled = true;
        validateBtn.textContent = "Validating...";
        try {
            const res = await api.validatePaper(activePaper.id, {});
            activePaper.validation_report = res.data;
            activePaper.is_export_ready = Boolean(res.data && res.data.export_ready);
            activePaper.status =
                res.data && res.data.status === "blocked"
                    ? "needs_fixes"
                    : res.data && res.data.status === "ready_for_export"
                    ? "ready_for_export"
                    : "draft_review";
            renderSummaryHeader();
            renderQuestionsList();
            renderValidationPanel();
            showAlert("success", res.message || "Validation completed.");
        } catch (err) {
            showAlert("error", err.message || "Validation failed.");
        } finally {
            validateBtn.disabled = false;
            validateBtn.textContent = "Run Validation";
        }
    });

    ackWarningsBtn.addEventListener("click", async () => {
        hideAlert();
        if (!activePaper || !activePaper.validation_report) return;
        const ackSet = new Set(activePaper.acknowledged_warning_ids || []);
        const warnIds = (activePaper.validation_report.issues || [])
            .filter((i) => i.severity === "warning" && !ackSet.has(i.issue_id))
            .map((i) => i.issue_id);
        if (warnIds.length === 0) return;
        ackWarningsBtn.disabled = true;
        try {
            const res = await api.acknowledgePaperWarnings(
                activePaper.id,
                warnIds,
                activePaper.current_revision_number
            );
            activePaper.validation_report = res.data;
            activePaper.acknowledged_warning_ids = (res.data && res.data.acknowledged_warning_ids) || [];
            activePaper.is_export_ready = Boolean(res.data && res.data.export_ready);
            activePaper.status = activePaper.is_export_ready ? "ready_for_export" : activePaper.status;
            renderSummaryHeader();
            renderValidationPanel();
            showAlert("success", res.message || "Warnings acknowledged.");
        } catch (err) {
            showAlert("error", err.message || "Failed to acknowledge warnings.");
        } finally {
            ackWarningsBtn.disabled = false;
        }
    });

    runCompareBtn.addEventListener("click", async () => {
        hideAlert();
        if (!activePaper) return;
        const fromRev = Number(compareFromSel.value);
        const toRev = Number(compareToSel.value);
        if (!fromRev || !toRev) return;
        runCompareBtn.disabled = true;
        try {
            const res = await api.comparePaperRevisions(activePaper.id, fromRev, toRev);
            renderComparisonResult(res.data);
        } catch (err) {
            showAlert("error", err.message || "Unable to compare revisions.");
        } finally {
            runCompareBtn.disabled = false;
        }
    });

    if (exportDocTypeSel) {
        exportDocTypeSel.addEventListener("change", () => {
            const isAk = exportDocTypeSel.value === "answer_key";
            if (exportDocTypeHint) {
                exportDocTypeHint.textContent = isAk
                    ? "Answer Key exports separately and paginates independently."
                    : "Student exports never include answer keys.";
            }
            if (exportA4PagesSel) {
                exportA4PagesSel.disabled = isAk;
            }
            refreshExportReadinessAndPreview();
        });
    }
    if (exportRevSel) {
        exportRevSel.addEventListener("change", () => refreshExportReadinessAndPreview());
    }
    if (exportFormatSel) {
        exportFormatSel.addEventListener("change", () => refreshExportReadinessAndPreview());
    }
    if (exportA4PagesSel) {
        exportA4PagesSel.addEventListener("change", async () => {
            if (!activePaper) return;
            const nextPages = exportA4PagesSel.value ? Number(exportA4PagesSel.value) : null;
            if (paperA4PagesSel) {
                paperA4PagesSel.value = exportA4PagesSel.value;
            }
            try {
                const res = await api.updatePaperStructure(activePaper.id, {
                    expected_revision_number: activePaper.current_revision_number,
                    target_a4_pages: nextPages,
                    change_note: "Updated Number of Pages (A4) for export",
                });
                applyLoadedPaper(res.data);
                populateExportSelectors();
            } catch {
                // Still preview with requested target even if non-current revision is selected
            }
            refreshExportReadinessAndPreview();
        });
    }
    if (exportPreviewBtn) {
        exportPreviewBtn.addEventListener("click", () => {
            hideExportStatus();
            refreshExportReadinessAndPreview();
        });
    }
    if (exportRunBtn) {
        exportRunBtn.addEventListener("click", async () => {
            if (!activePaper) return;
            hideExportStatus();
            const revNum = Number(
                (exportRevSel && exportRevSel.value) || activePaper.current_revision_number
            );
            const fmt = (exportFormatSel && exportFormatSel.value) || "pdf";
            const docType = (exportDocTypeSel && exportDocTypeSel.value) || "student_paper";
            const reqPages =
                exportA4PagesSel && exportA4PagesSel.value ? Number(exportA4PagesSel.value) : null;

            exportRunBtn.disabled = true;
            exportRunBtn.textContent = "Exporting...";
            showExportStatus("info", "Exporting document...");
            try {
                const res = await api.exportPaper(activePaper.id, {
                    revision_number: revNum,
                    format: fmt,
                    document_type: docType,
                    target_a4_pages: reqPages,
                });
                const exp = res.data;
                latestExportRecord = exp;
                if (exportDownloadLatestBtn) {
                    exportDownloadLatestBtn.hidden = false;
                }
                const pageNote =
                    exp.format === "pdf" && exp.page_count_verified
                        ? ` (${exp.actual_page_count} A4 page(s))`
                        : " (Page count not verified)";
                const msg =
                    exp.pagination_target_achieved === false && exp.pagination_warning
                        ? `Export Successful: ${exp.filename}${pageNote}. Warning: ${exp.pagination_warning}`
                        : `Export Successful: ${exp.filename}${pageNote}`;
                showExportStatus(
                    exp.pagination_target_achieved === false ? "warning" : "success",
                    msg
                );
                await api.downloadPaperExport(activePaper.id, exp.export_uid, exp.filename);
                await loadPaperExportsHistory(activePaper.id);
                await refreshExportReadinessAndPreview();
            } catch (err) {
                showExportStatus(
                    "error",
                    `Export Failed: ${err.message || "Paper is not ready for export."}`
                );
            } finally {
                exportRunBtn.disabled = false;
                exportRunBtn.textContent = "Export";
            }
        });
    }
    if (exportDownloadLatestBtn) {
        exportDownloadLatestBtn.addEventListener("click", async () => {
            if (!activePaper || !latestExportRecord) return;
            hideExportStatus();
            exportDownloadLatestBtn.disabled = true;
            try {
                await api.downloadPaperExport(
                    activePaper.id,
                    latestExportRecord.export_uid,
                    latestExportRecord.filename
                );
            } catch (err) {
                showExportStatus("error", `Download Failed: ${err.message}`);
            } finally {
                exportDownloadLatestBtn.disabled = false;
            }
        });
    }
    if (exportAckWarningsBtn) {
        exportAckWarningsBtn.addEventListener("click", async () => {
            if (!activePaper) return;
            const revNum = Number(
                (exportRevSel && exportRevSel.value) || activePaper.current_revision_number
            );
            let warnIds = [];
            try {
                warnIds = JSON.parse(exportAckWarningsBtn.dataset.warnIds || "[]");
            } catch {
                warnIds = [];
            }
            if (!Array.isArray(warnIds) || warnIds.length === 0) return;
            exportAckWarningsBtn.disabled = true;
            try {
                const res = await api.acknowledgePaperWarnings(activePaper.id, warnIds, revNum);
                if (revNum === Number(activePaper.current_revision_number) && res && res.data) {
                    activePaper.validation_report = res.data;
                    activePaper.acknowledged_warning_ids = res.data.acknowledged_warning_ids || [];
                    activePaper.is_export_ready = Boolean(res.data.export_ready);
                    activePaper.status = activePaper.is_export_ready ? "ready_for_export" : activePaper.status;
                    renderSummaryHeader();
                    renderValidationPanel();
                }
                showExportStatus("success", `Acknowledged ${warnIds.length} warning(s) for Revision ${revNum}.`);
                await refreshExportReadinessAndPreview();
            } catch (err) {
                showExportStatus("error", err.message || "Failed to acknowledge warnings.");
            } finally {
                exportAckWarningsBtn.disabled = false;
            }
        });
    }
    if (refreshExportsBtn) {
        refreshExportsBtn.addEventListener("click", () => {
            if (activePaper) loadPaperExportsHistory(activePaper.id);
        });
    }

    window.ExamCraftPaperEditor = {
        initPaperEditor,
        openPaperInEditor,
    };
})();
