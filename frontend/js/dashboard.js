(() => {
    const api = window.ExamCraftAPI;

    const statClassesEl = document.getElementById("stat-classes");
    const statSubjectsEl = document.getElementById("stat-subjects");
    const statMappingsEl = document.getElementById("stat-subject-mappings");
    const statDocumentsEl = document.getElementById("stat-documents");
    const statGeneratedEl = document.getElementById("stat-generated");
    const statDraftsEl = document.getElementById("stat-drafts");

    const errorEl = document.getElementById("dashboard-error");
    const loadingEl = document.getElementById("dashboard-loading");
    const emptyEl = document.getElementById("dashboard-empty");
    const tableWrapEl = document.getElementById("recent-activity-wrap");
    const tableBodyEl = document.getElementById("recent-activity-body");
    const refreshBtn = document.getElementById("refresh-dashboard-btn");

    function formatTimestamp(raw) {
        if (!raw) return "—";
        const normalized = raw.includes("T") ? raw : `${raw.replace(" ", "T")}Z`;
        const date = new Date(normalized);
        if (Number.isNaN(date.getTime())) return raw;
        return date.toLocaleString();
    }

    function renderRecentActivity(items) {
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

            const titleTd = document.createElement("td");
            const titleStrong = document.createElement("strong");
            titleStrong.textContent = item.title;
            const sessionSpan = document.createElement("span");
            sessionSpan.className = "activity-submeta";
            sessionSpan.textContent = `Session: ${item.academic_session}`;
            titleTd.append(titleStrong, sessionSpan);

            const classSubjectTd = document.createElement("td");
            classSubjectTd.textContent = `${item.class_name} — ${item.subject_name}`;

            const patternTd = document.createElement("td");
            patternTd.textContent = `${item.pattern_name} (${item.curriculum_code})`;

            const specsTd = document.createElement("td");
            specsTd.textContent = `${item.total_marks} Marks / ${item.time_allowed_minutes} min`;

            const statusTd = document.createElement("td");
            const badge = document.createElement("span");
            badge.className = "badge-status";
            badge.textContent = item.status;
            statusTd.appendChild(badge);

            const createdTd = document.createElement("td");
            createdTd.textContent = formatTimestamp(item.created_at);

            tr.append(titleTd, classSubjectTd, patternTd, specsTd, statusTd, createdTd);
            tableBodyEl.appendChild(tr);
        });
    }

    async function loadDashboard() {
        errorEl.hidden = true;
        errorEl.textContent = "";
        loadingEl.hidden = false;
        emptyEl.hidden = true;
        tableWrapEl.hidden = true;
        refreshBtn.disabled = true;

        try {
            const response = await api.getDashboardStats();
            const stats = response.data || {};

            statClassesEl.textContent = String(stats.total_classes ?? 0);
            statSubjectsEl.textContent = String(stats.total_subjects ?? 0);
            statMappingsEl.textContent = `Class-subject mappings: ${stats.configured_class_subjects ?? 0}`;
            statDocumentsEl.textContent = String(stats.uploaded_documents ?? 0);
            statGeneratedEl.textContent = String(stats.generated_papers ?? 0);
            statDraftsEl.textContent = `Draft configurations: ${stats.draft_configurations ?? 0}`;

            renderRecentActivity(stats.recent_activity || []);
        } catch (error) {
            errorEl.textContent = `Failed to load dashboard data: ${error.message}`;
            errorEl.hidden = false;
            statClassesEl.textContent = "—";
            statSubjectsEl.textContent = "—";
            statDocumentsEl.textContent = "—";
            statGeneratedEl.textContent = "—";
        } finally {
            loadingEl.hidden = true;
            refreshBtn.disabled = false;
        }
    }

    refreshBtn.addEventListener("click", loadDashboard);

    window.ExamCraftDashboard = {
        loadDashboard,
    };
})();
