(() => {
    const api = window.ExamCraftAPI;

    const ROLE_LABELS = {
        syllabus_source: "Syllabus Scope (Chapters & Topics)",
        content_source: "Textbook Content (Explanations)",
        supplementary: "Supplementary Material",
    };

    const STATUS_CLASS_MAP = {
        Uploaded: "status-badge-uploaded",
        Processing: "status-badge-processing",
        Processed: "status-badge-processed",
        Failed: "status-badge-failed",
        "Requires Attention": "status-badge-attention",
    };

    const alertEl = document.getElementById("documents-alert");
    const openUploadBtn = document.getElementById("open-upload-btn");
    const emptyUploadBtn = document.getElementById("empty-upload-btn");
    const uploadCardEl = document.getElementById("document-upload-card");
    const uploadFormTitleEl = document.getElementById("upload-form-title");
    const uploadFormSubtitleEl = document.getElementById("upload-form-subtitle");
    const closeUploadBtn = document.getElementById("close-upload-btn");
    const cancelUploadBtn = document.getElementById("cancel-upload-btn");

    const uploadForm = document.getElementById("document-upload-form");
    const classSelect = document.getElementById("doc-class");
    const subjectSelect = document.getElementById("doc-subject");
    const subjectHintEl = document.getElementById("doc-subject-hint");
    const curriculumSelect = document.getElementById("doc-curriculum");
    const typeSelect = document.getElementById("doc-type");
    const yearInput = document.getElementById("doc-academic-year");
    const editionInput = document.getElementById("doc-edition");
    const fileInput = document.getElementById("doc-file");
    const submitUploadBtn = document.getElementById("submit-upload-btn");

    const filterSearchInput = document.getElementById("doc-filter-search");
    const filterClassSelect = document.getElementById("doc-filter-class");
    const filterTypeSelect = document.getElementById("doc-filter-type");
    const filterStatusSelect = document.getElementById("doc-filter-status");
    const applyFiltersBtn = document.getElementById("apply-doc-filters-btn");
    const clearFiltersBtn = document.getElementById("clear-doc-filters-btn");
    const refreshBtn = document.getElementById("refresh-documents-btn");

    const loadingEl = document.getElementById("documents-loading");
    const emptyEl = document.getElementById("documents-empty");
    const tableWrapEl = document.getElementById("documents-table-wrap");
    const tableBodyEl = document.getElementById("documents-table-body");

    const detailPanelEl = document.getElementById("document-detail-panel");
    const detailTitleEl = document.getElementById("doc-detail-title");
    const detailSubtitleEl = document.getElementById("doc-detail-subtitle");
    const detailWarningEl = document.getElementById("doc-detail-warning");
    const detailGridEl = document.getElementById("doc-detail-grid");
    const extractedTextEl = document.getElementById("doc-extracted-text");
    const closeDetailBtn = document.getElementById("close-doc-detail-btn");

    let referenceLoaded = false;
    let replacingDocumentId = null;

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
        uploadForm.querySelectorAll("[data-doc-error-for]").forEach((el) => {
            el.textContent = "";
        });
    }

    function setFieldError(fieldName, message) {
        const node = uploadForm.querySelector(`[data-doc-error-for="${fieldName}"]`);
        if (node) {
            node.textContent = message;
        }
    }

    function populateSelect(selectEl, items, placeholder, valueFn, labelFn) {
        selectEl.textContent = "";
        const defaultOpt = document.createElement("option");
        defaultOpt.value = "";
        defaultOpt.textContent = placeholder;
        selectEl.appendChild(defaultOpt);

        items.forEach((item) => {
            const opt = document.createElement("option");
            opt.value = String(valueFn(item));
            opt.textContent = labelFn(item);
            selectEl.appendChild(opt);
        });
    }

    function formatFileSize(bytes) {
        const size = Number(bytes) || 0;
        if (size < 1024) return `${size} B`;
        if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
        return `${(size / (1024 * 1024)).toFixed(2)} MB`;
    }

    function formatTimestamp(raw) {
        if (!raw) return "—";
        const normalized = raw.includes("T") ? raw : `${raw.replace(" ", "T")}Z`;
        const parsed = new Date(normalized);
        if (Number.isNaN(parsed.getTime())) return raw;
        return parsed.toLocaleString();
    }

    async function loadReferenceOptions() {
        try {
            const [classesRes, curriculaRes, metaRes] = await Promise.all([
                api.getClasses(),
                api.getCurricula(),
                api.getDocumentsMeta(),
            ]);

            const classes = classesRes.data || [];
            const curricula = curriculaRes.data || [];
            const meta = metaRes.data || {};
            const docTypes = meta.document_types || [];
            const statuses = meta.processing_statuses || [];

            populateSelect(
                classSelect,
                classes,
                "Select class",
                (c) => c.id,
                (c) => c.name
            );
            populateSelect(
                filterClassSelect,
                classes,
                "All Classes",
                (c) => c.id,
                (c) => c.name
            );
            populateSelect(
                curriculumSelect,
                curricula,
                "Select curriculum",
                (cur) => cur.id,
                (cur) => cur.name
            );
            populateSelect(
                typeSelect,
                docTypes,
                "Select document type",
                (t) => t,
                (t) => t
            );
            populateSelect(
                filterTypeSelect,
                docTypes,
                "All Types",
                (t) => t,
                (t) => t
            );
            populateSelect(
                filterStatusSelect,
                statuses,
                "All Statuses",
                (s) => s,
                (s) => s
            );

            referenceLoaded = true;
        } catch (error) {
            showAlert("error", `Failed to load document library options: ${error.message}`);
        }
    }

    async function loadSubjectsForClass(classId, selectedSubjectId = "") {
        setFieldError("class_id", "");
        setFieldError("subject_id", "");

        if (!classId) {
            subjectSelect.disabled = true;
            populateSelect(subjectSelect, [], "Select a class first", (s) => s.id, (s) => s.name);
            subjectHintEl.textContent = "Only subjects configured for the selected class are allowed.";
            return;
        }

        subjectSelect.disabled = true;
        populateSelect(subjectSelect, [], "Loading subjects...", (s) => s.id, (s) => s.name);
        subjectHintEl.textContent = "Fetching configured subjects...";

        try {
            const response = await api.getClassSubjects(classId);
            const subjects = response.data || [];

            if (subjects.length === 0) {
                populateSelect(
                    subjectSelect,
                    [],
                    "No subjects configured for this class",
                    (s) => s.id,
                    (s) => s.name
                );
                subjectSelect.disabled = true;
                subjectHintEl.textContent =
                    "No subjects are mapped to this class yet. Select a configured class (e.g., Class 9).";
                return;
            }

            populateSelect(
                subjectSelect,
                subjects,
                "Select subject",
                (s) => s.id,
                (s) => s.display_name || s.name
            );
            subjectSelect.disabled = false;
            subjectHintEl.textContent = `${subjects.length} subject(s) configured for this class.`;
            if (
                selectedSubjectId &&
                subjects.some((s) => String(s.id) === String(selectedSubjectId))
            ) {
                subjectSelect.value = String(selectedSubjectId);
            }
        } catch (error) {
            populateSelect(subjectSelect, [], "Failed to load subjects", (s) => s.id, (s) => s.name);
            subjectSelect.disabled = true;
            subjectHintEl.textContent = error.message;
        }
    }

    function openUploadCard(docToReplace = null) {
        clearFieldErrors();
        hideAlert();
        uploadForm.reset();

        if (docToReplace) {
            replacingDocumentId = docToReplace.id;
            uploadFormTitleEl.textContent = `Edit / Replace Document: ${docToReplace.original_filename}`;
            uploadFormSubtitleEl.textContent =
                "Update metadata (e.g., Notes to Syllabus) directly without re-uploading, or choose a replacement PDF, DOCX, or TXT file.";
            submitUploadBtn.textContent = "Save Document Updates";

            classSelect.value = String(docToReplace.class_id);
            curriculumSelect.value = String(docToReplace.curriculum_id);
            typeSelect.value = docToReplace.document_type;
            yearInput.value = docToReplace.academic_year || "";
            editionInput.value = docToReplace.edition || "";
            loadSubjectsForClass(docToReplace.class_id, docToReplace.subject_id);
        } else {
            replacingDocumentId = null;
            uploadFormTitleEl.textContent = "Upload Educational Document";
            uploadFormSubtitleEl.textContent =
                "Supported formats: PDF, DOCX, TXT (max 25 MB). Text extraction runs automatically after upload.";
            submitUploadBtn.textContent = "Upload & Extract Text";
            loadSubjectsForClass("");
        }

        uploadCardEl.hidden = false;
        uploadCardEl.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }

    function closeUploadCard() {
        uploadCardEl.hidden = true;
        uploadForm.reset();
        clearFieldErrors();
        replacingDocumentId = null;
    }

    function validateUploadForm() {
        clearFieldErrors();
        const errors = {};

        const classId = classSelect.value;
        const subjectId = subjectSelect.value;
        const curriculumId = curriculumSelect.value;
        const docType = typeSelect.value;
        const file = fileInput.files && fileInput.files[0];
        const isEditMode = replacingDocumentId !== null;

        if (!classId) errors.class_id = "Please select a class.";
        if (!subjectId) {
            errors.subject_id = subjectSelect.disabled
                ? "Selected class has no configured subject."
                : "Please select a subject.";
        }
        if (!curriculumId) errors.curriculum_id = "Please select a curriculum.";
        if (!docType) errors.document_type = "Please select a document type.";

        if (!file && !isEditMode) {
            errors.file = "Please choose a PDF, DOCX, or TXT file.";
        } else if (file) {
            const ext = file.name.split(".").pop().toLowerCase();
            if (!["pdf", "docx", "txt"].includes(ext)) {
                errors.file = "Unsupported file format. Please select a PDF, DOCX, or TXT file.";
            } else if (file.size <= 0) {
                errors.file = "Selected file is empty (0 bytes).";
            }
        }

        Object.entries(errors).forEach(([field, msg]) => setFieldError(field, msg));
        if (Object.keys(errors).length > 0) {
            return null;
        }

        if (isEditMode && !file) {
            return {
                mode: "metadata",
                metadata: {
                    class_id: Number(classId),
                    subject_id: Number(subjectId),
                    curriculum_id: Number(curriculumId),
                    document_type: docType,
                    academic_year: yearInput.value.trim(),
                    edition: editionInput.value.trim(),
                },
            };
        }

        const formData = new FormData();
        formData.append("class_id", classId);
        formData.append("subject_id", subjectId);
        formData.append("curriculum_id", curriculumId);
        formData.append("document_type", docType);
        formData.append("academic_year", yearInput.value.trim());
        formData.append("edition", editionInput.value.trim());
        formData.append("file", file);
        return {
            mode: isEditMode ? "replace" : "upload",
            formData,
        };
    }

    function renderDocumentDetail(doc) {
        detailTitleEl.textContent = doc.original_filename;
        detailSubtitleEl.textContent = `${doc.class_name} — ${doc.subject_name} • ${doc.document_type}`;

        if (doc.error_message) {
            detailWarningEl.textContent = `${doc.processing_status}: ${doc.error_message}`;
            detailWarningEl.hidden = false;
        } else {
            detailWarningEl.hidden = true;
            detailWarningEl.textContent = "";
        }

        detailGridEl.textContent = "";
        const fields = [
            ["Document Name", doc.original_filename],
            ["Class & Subject", `${doc.class_name} — ${doc.subject_name}`],
            ["Curriculum / Board", doc.curriculum_name],
            ["Document Type", doc.document_type],
            ["Content Role", ROLE_LABELS[doc.document_role] || doc.document_role],
            ["Version & Status", `v${doc.version_number ?? 1} • ${doc.is_active !== false ? "Active (Reusable)" : "Inactive"}`],
            ["Vector Index", doc.is_indexed ? `Indexed (${doc.vectors_count} vectors)` : "Not Indexed"],
            ["Detected Chapters", String(doc.chapter_count ?? 0)],
            ["Academic Year", doc.academic_year || "Not specified"],
            ["Edition", doc.edition || "Not specified"],
            ["File Format & Size", `${doc.file_format.toUpperCase()} (${formatFileSize(doc.file_size)})`],
            ["Processing Status", doc.processing_status],
            ["Pages / Sections", String(doc.page_count ?? 0)],
            ["Extracted Characters", String(doc.extracted_char_count ?? 0)],
            ["Uploaded At", formatTimestamp(doc.uploaded_at)],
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

        extractedTextEl.textContent = doc.extracted_text
            ? doc.extracted_text
            : "No extracted text is available for this document.";

        detailPanelEl.hidden = false;
        detailPanelEl.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }

    async function handleViewDocument(docId) {
        hideAlert();
        try {
            const response = await api.getDocumentDetail(docId);
            renderDocumentDetail(response.data);
        } catch (error) {
            showAlert("error", `Unable to load document details: ${error.message}`);
        }
    }

    async function handleIndexDocument(docId, filename) {
        hideAlert();
        try {
            const response = await api.indexDocument(docId);
            const idxInfo = response.data || {};
            showAlert(
                "success",
                `Indexed "${filename}" (${idxInfo.vectors_stored ?? 0} vectors stored in ChromaDB). Now reusable for paper generation.`
            );
            await loadDocuments();
            if (!detailPanelEl.hidden && detailTitleEl.textContent === filename) {
                const refreshed = await api.getDocumentDetail(docId);
                renderDocumentDetail(refreshed.data);
            }
        } catch (error) {
            showAlert("error", `Failed to index "${filename}": ${error.message}`);
        }
    }

    async function handleToggleActive(doc) {
        hideAlert();
        const nextActive = !doc.is_active;
        try {
            await api.updateDocumentMetadata(doc.id, { is_active: nextActive });
            showAlert(
                "success",
                `Marked "${doc.original_filename}" as ${nextActive ? "Active" : "Inactive"}.`
            );
            await loadDocuments();
            if (!detailPanelEl.hidden && detailTitleEl.textContent === doc.original_filename) {
                const refreshed = await api.getDocumentDetail(doc.id);
                renderDocumentDetail(refreshed.data);
            }
        } catch (error) {
            showAlert("error", `Failed to update active state for "${doc.original_filename}": ${error.message}`);
        }
    }

    async function handleReprocessDocument(docId, filename) {
        hideAlert();
        try {
            const response = await api.reprocessDocument(docId);
            let doc = response.data;
            if (doc && doc.processing_status === "Processed" && doc.is_indexed === false) {
                await api.indexDocument(doc.id);
                const refreshed = await api.getDocumentDetail(doc.id);
                doc = refreshed.data || doc;
            }
            const alertType = doc.processing_status === "Processed" ? "success" : "error";
            showAlert(
                alertType,
                doc.error_message
                    ? `Reprocessed "${filename}" (${doc.processing_status}): ${doc.error_message}`
                    : `Reprocessed "${filename}" (${doc.extracted_char_count} chars; ${doc.vectors_count ?? doc.chunk_count} vectors indexed).`
            );
            await loadDocuments();
            if (!detailPanelEl.hidden && detailTitleEl.textContent === filename) {
                renderDocumentDetail(doc);
            }
        } catch (error) {
            showAlert("error", `Failed to reprocess "${filename}": ${error.message}`);
        }
    }

    async function handleDeleteDocument(docId, filename) {
        hideAlert();
        try {
            await api.deleteDocument(docId);
            if (!detailPanelEl.hidden && detailTitleEl.textContent === filename) {
                detailPanelEl.hidden = true;
            }
            showAlert("success", `Deleted document "${filename}".`);
            await loadDocuments();
            if (window.ExamCraftDashboard) {
                window.ExamCraftDashboard.loadDashboard();
            }
        } catch (error) {
            showAlert("error", `Failed to delete "${filename}": ${error.message}`);
        }
    }

    function renderDocumentsTable(items) {
        tableBodyEl.textContent = "";

        if (!items || items.length === 0) {
            tableWrapEl.hidden = true;
            emptyEl.hidden = false;
            return;
        }

        emptyEl.hidden = true;
        tableWrapEl.hidden = false;

        items.forEach((item) => {
            const tr = document.createElement("tr");

            const nameTd = document.createElement("td");
            const strong = document.createElement("strong");
            strong.textContent = item.original_filename;
            const metaParts = [
                item.file_format.toUpperCase(),
                formatFileSize(item.file_size),
                item.academic_year || null,
                item.edition || null,
            ].filter(Boolean);
            const submeta = document.createElement("span");
            submeta.className = "doc-submeta";
            submeta.textContent = metaParts.join(" • ");
            nameTd.append(strong, submeta);

            const csTd = document.createElement("td");
            csTd.textContent = `${item.class_name} — ${item.subject_name}`;

            const curTd = document.createElement("td");
            curTd.textContent = item.curriculum_code || item.curriculum_name;

            const typeTd = document.createElement("td");
            const typeText = document.createElement("div");
            typeText.textContent = item.document_type;
            const roleTag = document.createElement("span");
            roleTag.className = "role-tag";
            roleTag.textContent = ROLE_LABELS[item.document_role] || item.document_role;
            typeTd.append(typeText, roleTag);

            const dateTd = document.createElement("td");
            dateTd.textContent = formatTimestamp(item.uploaded_at);

            const statusTd = document.createElement("td");
            const statusBadge = document.createElement("span");
            const badgeVariant = STATUS_CLASS_MAP[item.processing_status] || "status-badge-uploaded";
            statusBadge.className = `status-badge ${badgeVariant}`;
            statusBadge.textContent = item.processing_status;
            statusTd.appendChild(statusBadge);

            const idxMeta = document.createElement("span");
            idxMeta.className = "doc-submeta";
            const vecCount = item.vectors_count ?? 0;
            const activeLabel = item.is_active !== false ? "Active" : "Inactive";
            const verLabel = `v${item.version_number ?? 1}`;
            const chapLabel = `${item.chapter_count ?? 0} ch`;
            idxMeta.textContent = `${verLabel} • ${activeLabel} • ${item.is_indexed ? `Indexed (${vecCount})` : "Not Indexed"} • ${chapLabel}`;
            statusTd.appendChild(idxMeta);

            if (item.error_message) {
                const errHint = document.createElement("span");
                errHint.className = "doc-submeta";
                errHint.textContent = item.error_message;
                statusTd.appendChild(errHint);
            }

            const actionsTd = document.createElement("td");
            const actionsDiv = document.createElement("div");
            actionsDiv.className = "doc-actions";

            const viewBtn = document.createElement("button");
            viewBtn.type = "button";
            viewBtn.className = "btn btn-ghost";
            viewBtn.textContent = "View";
            viewBtn.addEventListener("click", () => handleViewDocument(item.id));

            const replaceBtn = document.createElement("button");
            replaceBtn.type = "button";
            replaceBtn.className = "btn btn-secondary";
            replaceBtn.textContent = "Edit / Replace";
            replaceBtn.addEventListener("click", () => openUploadCard(item));

            const toggleActiveBtn = document.createElement("button");
            toggleActiveBtn.type = "button";
            toggleActiveBtn.className = "btn btn-ghost";
            toggleActiveBtn.textContent = item.is_active !== false ? "Deactivate" : "Activate";
            toggleActiveBtn.addEventListener("click", () => handleToggleActive(item));

            const reprocessBtn = document.createElement("button");
            reprocessBtn.type = "button";
            reprocessBtn.className = "btn btn-ghost";
            reprocessBtn.textContent = "Reprocess";
            reprocessBtn.addEventListener("click", () =>
                handleReprocessDocument(item.id, item.original_filename)
            );

            const deleteBtn = document.createElement("button");
            deleteBtn.type = "button";
            deleteBtn.className = "btn btn-danger-outline";
            deleteBtn.textContent = "Delete";
            deleteBtn.addEventListener("click", () =>
                handleDeleteDocument(item.id, item.original_filename)
            );

            if (item.processing_status === "Processed" && !item.is_indexed) {
                const indexBtn = document.createElement("button");
                indexBtn.type = "button";
                indexBtn.className = "btn btn-primary";
                indexBtn.textContent = "Index";
                indexBtn.addEventListener("click", () =>
                    handleIndexDocument(item.id, item.original_filename)
                );
                actionsDiv.append(viewBtn, indexBtn, replaceBtn, toggleActiveBtn, reprocessBtn, deleteBtn);
            } else {
                actionsDiv.append(viewBtn, replaceBtn, toggleActiveBtn, reprocessBtn, deleteBtn);
            }
            actionsTd.appendChild(actionsDiv);

            tr.append(nameTd, csTd, curTd, typeTd, dateTd, statusTd, actionsTd);
            tableBodyEl.appendChild(tr);
        });
    }

    async function loadDocuments() {
        loadingEl.hidden = false;
        emptyEl.hidden = true;
        tableWrapEl.hidden = true;
        refreshBtn.disabled = true;

        try {
            const response = await api.listDocuments({
                search: filterSearchInput.value,
                class_id: filterClassSelect.value,
                document_type: filterTypeSelect.value,
                processing_status: filterStatusSelect.value,
            });
            renderDocumentsTable(response.data || []);
        } catch (error) {
            showAlert("error", `Failed to load documents: ${error.message}`);
        } finally {
            loadingEl.hidden = true;
            refreshBtn.disabled = false;
        }
    }

    async function handleUploadSubmit(event) {
        event.preventDefault();
        hideAlert();

        const validation = validateUploadForm();
        if (!validation) {
            showAlert("error", "Please correct the highlighted fields before submitting.");
            return;
        }

        const isReplace = replacingDocumentId !== null;
        const isMetadataOnly = validation.mode === "metadata";
        submitUploadBtn.disabled = true;
        submitUploadBtn.textContent = isMetadataOnly
            ? "Saving Metadata..."
            : isReplace
                ? "Replacing..."
                : "Uploading & Extracting...";

        try {
            let response;
            if (isMetadataOnly) {
                response = await api.updateDocumentMetadata(replacingDocumentId, validation.metadata);
            } else if (validation.mode === "replace") {
                response = await api.replaceDocument(replacingDocumentId, validation.formData);
            } else {
                response = await api.uploadDocument(validation.formData);
            }

            let doc = response.data;
            if (!isMetadataOnly && doc && doc.processing_status === "Processed" && doc.is_indexed === false) {
                try {
                    await api.indexDocument(doc.id);
                    const refreshed = await api.getDocumentDetail(doc.id);
                    doc = refreshed.data || doc;
                } catch {
                    // Non-fatal fallback; auto-sync during generation will still recover
                }
            }
            closeUploadCard();

            const alertType = doc.processing_status === "Processed" || isMetadataOnly ? "success" : "error";
            const msg = isMetadataOnly
                ? `Updated metadata for "${doc.original_filename}" (${doc.document_type}, role: ${doc.document_role}, ${doc.is_active !== false ? "Active" : "Inactive"}).`
                : doc.error_message
                    ? `Document "${doc.original_filename}" saved with status "${doc.processing_status}": ${doc.error_message}`
                    : `Document "${doc.original_filename}" saved & ready (${doc.extracted_char_count} chars, ${doc.chapter_count ?? 0} chapters, ${doc.vectors_count ?? 0} indexed vectors).`;

            showAlert(alertType, msg);
            renderDocumentDetail(doc);
            await loadDocuments();
            if (window.ExamCraftDashboard) {
                window.ExamCraftDashboard.loadDashboard();
            }
        } catch (error) {
            if (error.details && typeof error.details === "object") {
                Object.entries(error.details).forEach(([field, msg]) => setFieldError(field, msg));
            }
            showAlert("error", error.message || "Document update failed.");
        } finally {
            submitUploadBtn.disabled = false;
            submitUploadBtn.textContent = replacingDocumentId !== null
                ? "Save Document Updates"
                : "Upload & Extract Text";
        }
    }

    async function refreshSubjectsForSelectedClass() {
        if (!classSelect || !classSelect.value) return;
        const prevSubjectId = subjectSelect.value;
        await loadSubjectsForClass(classSelect.value, prevSubjectId);
    }

    async function initDocuments() {
        if (!referenceLoaded) {
            await loadReferenceOptions();
        } else if (classSelect && classSelect.value) {
            await refreshSubjectsForSelectedClass();
        }
        await loadDocuments();
    }

    openUploadBtn.addEventListener("click", () => openUploadCard(null));
    emptyUploadBtn.addEventListener("click", () => openUploadCard(null));
    closeUploadBtn.addEventListener("click", closeUploadCard);
    cancelUploadBtn.addEventListener("click", closeUploadCard);
    classSelect.addEventListener("change", () => loadSubjectsForClass(classSelect.value));
    uploadForm.addEventListener("submit", handleUploadSubmit);

    applyFiltersBtn.addEventListener("click", loadDocuments);
    clearFiltersBtn.addEventListener("click", () => {
        filterSearchInput.value = "";
        filterClassSelect.value = "";
        filterTypeSelect.value = "";
        filterStatusSelect.value = "";
        loadDocuments();
    });
    filterClassSelect.addEventListener("change", loadDocuments);
    filterTypeSelect.addEventListener("change", loadDocuments);
    filterStatusSelect.addEventListener("change", loadDocuments);
    filterSearchInput.addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
            event.preventDefault();
            loadDocuments();
        }
    });
    refreshBtn.addEventListener("click", loadDocuments);
    closeDetailBtn.addEventListener("click", () => {
        detailPanelEl.hidden = true;
    });

    window.ExamCraftDocuments = {
        initDocuments,
        loadDocuments,
        refreshSubjectsForSelectedClass,
    };
})();
