(() => {
    const api = window.ExamCraftAPI;

    const ROLE_LABELS = {
        syllabus_source: "Syllabus Scope (syllabus_source)",
        content_source: "Textbook Content (content_source)",
        supplementary: "Supplementary Material (supplementary)",
    };

    const form = document.getElementById("retrieval-search-form");
    const statusSummaryEl = document.getElementById("retrieval-status-summary");
    const alertEl = document.getElementById("retrieval-alert");
    const classSelect = document.getElementById("ret-class");
    const subjectSelect = document.getElementById("ret-subject");
    const curriculumSelect = document.getElementById("ret-curriculum");
    const roleSelect = document.getElementById("ret-role");
    const topKInput = document.getElementById("ret-top-k");
    const maxDistanceInput = document.getElementById("ret-max-distance");
    const queryInput = document.getElementById("ret-query");
    const searchBtn = document.getElementById("ret-search-btn");
    const loadingEl = document.getElementById("retrieval-loading");
    const emptyEl = document.getElementById("retrieval-empty");
    const emptyDescEl = document.getElementById("retrieval-empty-desc");
    const resultsListEl = document.getElementById("retrieval-results-list");

    let initialized = false;

    function showAlert(type, message) {
        alertEl.className = `alert alert-${type}`;
        alertEl.textContent = message;
        alertEl.hidden = false;
    }

    function hideAlert() {
        alertEl.hidden = true;
        alertEl.textContent = "";
    }

    function populateSelect(selectEl, items, placeholder, valueFn, labelFn) {
        selectEl.textContent = "";
        const opt0 = document.createElement("option");
        opt0.value = "";
        opt0.textContent = placeholder;
        selectEl.appendChild(opt0);

        items.forEach((item) => {
            const opt = document.createElement("option");
            opt.value = String(valueFn(item));
            opt.textContent = labelFn(item);
            selectEl.appendChild(opt);
        });
    }

    function renderStatusSummary(st) {
        const data = st || {};
        const thresholdNote =
            data.default_max_distance !== null && data.default_max_distance !== undefined
                ? ` • Default max_distance: ${data.default_max_distance}`
                : "";
        statusSummaryEl.textContent = `Collection '${data.collection_name || "examcraft_document_chunks"}' • Indexed vectors: ${data.total_vectors ?? 0} • Metric: ${data.distance_metric || "cosine"}${thresholdNote}`;
        if (
            maxDistanceInput &&
            data.default_max_distance !== null &&
            data.default_max_distance !== undefined &&
            !maxDistanceInput.value
        ) {
            maxDistanceInput.placeholder = `Default: ${data.default_max_distance}`;
        }
    }

    async function loadOptionsAndStatus() {
        try {
            const [classesRes, curriculaRes, statusRes] = await Promise.all([
                api.getClasses(),
                api.getCurricula(),
                api.getRetrievalStatus(),
            ]);

            populateSelect(
                classSelect,
                classesRes.data || [],
                "All Classes",
                (c) => c.id,
                (c) => c.name
            );
            populateSelect(
                curriculumSelect,
                curriculaRes.data || [],
                "All Curricula",
                (cur) => cur.id,
                (cur) => cur.name
            );

            renderStatusSummary(statusRes.data);
            initialized = true;
        } catch (error) {
            showAlert("error", `Unable to load retrieval options: ${error.message}`);
        }
    }

    async function handleClassChange() {
        const classId = classSelect.value;
        if (!classId) {
            subjectSelect.disabled = true;
            populateSelect(subjectSelect, [], "Select a class first", (s) => s.id, (s) => s.name);
            return;
        }

        subjectSelect.disabled = true;
        populateSelect(subjectSelect, [], "Loading subjects...", (s) => s.id, (s) => s.name);

        try {
            const res = await api.getClassSubjects(classId);
            const subjects = res.data || [];
            if (subjects.length === 0) {
                populateSelect(
                    subjectSelect,
                    [],
                    "No subjects configured for this class",
                    (s) => s.id,
                    (s) => s.name
                );
                subjectSelect.disabled = true;
                return;
            }
            populateSelect(subjectSelect, subjects, "All Configured Subjects", (s) => s.id, (s) => s.name);
            subjectSelect.disabled = false;
        } catch (error) {
            populateSelect(subjectSelect, [], "Failed to load subjects", (s) => s.id, (s) => s.name);
            subjectSelect.disabled = true;
            showAlert("error", error.message);
        }
    }

    function renderResults(payload) {
        resultsListEl.textContent = "";
        const items = payload.results || [];

        if (items.length === 0) {
            resultsListEl.hidden = true;
            if (emptyDescEl) {
                emptyDescEl.textContent =
                    payload.max_distance !== null && payload.max_distance !== undefined
                        ? `No indexed chunks matched your filters within cosine distance <= ${payload.max_distance}.`
                        : "Try broadening your metadata filters or ensure documents have been indexed into ChromaDB.";
            }
            emptyEl.hidden = false;
            return;
        }

        emptyEl.hidden = true;
        resultsListEl.hidden = false;

        items.forEach((item, index) => {
            const card = document.createElement("article");
            card.className = "retrieval-hit-card";

            const header = document.createElement("div");
            header.className = "retrieval-hit-header";

            const src = item.source || {};
            const titleWrap = document.createElement("div");
            const titleStrong = document.createElement("strong");
            titleStrong.textContent = `#${index + 1} • ${src.filename || "Document"} (${item.chunk_id})`;
            const metaRow = document.createElement("div");
            metaRow.className = "retrieval-hit-meta";
            const metaParts = [
                item.document_id !== undefined && item.document_id !== null ? `Doc ID: ${item.document_id}` : null,
                item.chunk_index !== undefined && item.chunk_index !== null ? `Chunk Index: ${item.chunk_index}` : null,
                src.class_name || (src.class_id ? `Class ${src.class_id}` : null),
                src.subject_name || (src.subject_id ? `Subject ${src.subject_id}` : null),
                src.curriculum_code || null,
                src.document_type || null,
                ROLE_LABELS[src.document_role] || src.document_role || null,
                src.chapter ? `Chapter: ${src.chapter}` : null,
                src.topic ? `Topic: ${src.topic}` : null,
            ].filter(Boolean);
            metaRow.textContent = metaParts.join(" • ");
            titleWrap.append(titleStrong, metaRow);

            const scorePill = document.createElement("span");
            scorePill.className = "retrieval-score-pill";
            scorePill.textContent = `Cosine Distance: ${item.cosine_distance} | Similarity: ${item.cosine_similarity}`;

            header.append(titleWrap, scorePill);

            const contentPre = document.createElement("pre");
            contentPre.className = "retrieval-hit-content";
            contentPre.textContent = item.content || "";

            card.append(header, contentPre);
            resultsListEl.appendChild(card);
        });
    }

    async function handleSearchSubmit(event) {
        event.preventDefault();
        hideAlert();

        const query = queryInput.value.trim();
        const topK = Number(topKInput.value);
        const rawMaxDist = maxDistanceInput ? maxDistanceInput.value.trim() : "";

        if (!query) {
            showAlert("error", "Please enter a non-empty search query.");
            return;
        }
        if (!Number.isInteger(topK) || topK < 1 || topK > 25) {
            showAlert("error", "Results (top_k) must be a whole number between 1 and 25.");
            return;
        }
        if (rawMaxDist !== "") {
            const parsedDist = Number(rawMaxDist);
            if (!Number.isFinite(parsedDist) || parsedDist < 0 || parsedDist > 2) {
                showAlert("error", "Max Distance must be a number between 0.0 and 2.0.");
                return;
            }
        }

        const payload = {
            query,
            top_k: topK,
        };
        if (rawMaxDist !== "") payload.max_distance = Number(rawMaxDist);
        if (classSelect.value) payload.class_id = Number(classSelect.value);
        if (!subjectSelect.disabled && subjectSelect.value) {
            payload.subject_id = Number(subjectSelect.value);
        }
        if (curriculumSelect.value) payload.curriculum_id = Number(curriculumSelect.value);
        if (roleSelect.value) payload.document_role = roleSelect.value;

        searchBtn.disabled = true;
        searchBtn.textContent = "Searching...";
        loadingEl.hidden = false;
        emptyEl.hidden = true;
        resultsListEl.hidden = true;

        try {
            const response = await api.searchRetrieval(payload);
            renderResults(response);
        } catch (error) {
            showAlert("error", error.message || "Semantic search failed.");
        } finally {
            loadingEl.hidden = true;
            searchBtn.disabled = false;
            searchBtn.textContent = "Search Content";
        }
    }

    async function refreshSubjectsForSelectedClass() {
        const classId = classSelect.value;
        if (!classId) return;
        const prevSubjectId = subjectSelect.value;
        await handleClassChange();
        if (
            prevSubjectId &&
            Array.from(subjectSelect.options).some((opt) => opt.value === String(prevSubjectId))
        ) {
            subjectSelect.value = String(prevSubjectId);
        }
    }

    async function initRetrieval() {
        if (!initialized) {
            await loadOptionsAndStatus();
        } else {
            await refreshSubjectsForSelectedClass();
            try {
                const statusRes = await api.getRetrievalStatus();
                renderStatusSummary(statusRes.data);
            } catch {
                // Keep existing summary on transient check
            }
        }
    }

    classSelect.addEventListener("change", handleClassChange);
    form.addEventListener("submit", handleSearchSubmit);

    window.ExamCraftRetrieval = {
        initRetrieval,
        refreshSubjectsForSelectedClass,
    };
})();
