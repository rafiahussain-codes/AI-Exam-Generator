(() => {
    const api = window.ExamCraftAPI;

    const VIEW_TITLES = {
        dashboard: "Dashboard",
        generator: "Generate Examination Paper",
        documents: "Document Library",
        "question-bank": "Question Bank",
        templates: "Template Library",
        "paper-editor": "Paper Editor",
        "paper-history": "Paper History",
        settings: "Settings",
    };

    const sidebarEl = document.getElementById("sidebar");
    const backdropEl = document.getElementById("sidebar-backdrop");
    const menuToggleBtn = document.getElementById("menu-toggle");
    const pageTitleEl = document.getElementById("page-title");
    const badgeEl = document.getElementById("connection-badge");
    const badgeLabelEl = document.getElementById("connection-label");

    const navButtons = document.querySelectorAll(".nav-item[data-view]");
    const viewPanels = document.querySelectorAll(".view-section[data-view-panel]");

    const quickGenerateBtn = document.getElementById("quick-generate-btn");
    const emptyGenerateBtn = document.getElementById("empty-generate-btn");
    const quickDocumentsBtn = document.getElementById("quick-documents-btn");

    function closeMobileSidebar() {
        sidebarEl.classList.remove("open");
        backdropEl.hidden = true;
        menuToggleBtn.setAttribute("aria-expanded", "false");
    }

    function openMobileSidebar() {
        sidebarEl.classList.add("open");
        backdropEl.hidden = false;
        menuToggleBtn.setAttribute("aria-expanded", "true");
    }

    function navigateTo(viewName) {
        const targetView = VIEW_TITLES[viewName] ? viewName : "dashboard";

        navButtons.forEach((btn) => {
            btn.classList.toggle("active", btn.dataset.view === targetView);
        });

        viewPanels.forEach((panel) => {
            const isActive = panel.dataset.viewPanel === targetView;
            panel.hidden = !isActive;
            panel.classList.toggle("active", isActive);
        });

        pageTitleEl.textContent = VIEW_TITLES[targetView];
        closeMobileSidebar();

        if (targetView === "dashboard" && window.ExamCraftDashboard) {
            Promise.resolve(window.ExamCraftDashboard.loadDashboard()).catch(() => {});
        } else if (targetView === "generator") {
            if (window.ExamCraftGenerator && window.ExamCraftGenerator.initGenerator) {
                Promise.resolve(window.ExamCraftGenerator.initGenerator()).catch(() => {});
            } else {
                const genAlertEl = document.getElementById("generator-alert");
                if (genAlertEl) {
                    genAlertEl.className = "alert alert-error";
                    genAlertEl.textContent = "Generator module failed to initialize. Refresh the page and check browser console.";
                    genAlertEl.hidden = false;
                }
            }
        } else if (targetView === "documents" && window.ExamCraftDocuments) {
            Promise.resolve(window.ExamCraftDocuments.initDocuments()).catch(() => {});
            if (window.ExamCraftRetrieval) {
                Promise.resolve(window.ExamCraftRetrieval.initRetrieval()).catch(() => {});
            }
        } else if (targetView === "templates" && window.ExamCraftTemplates) {
            Promise.resolve(window.ExamCraftTemplates.initTemplates()).catch(() => {});
        } else if (targetView === "paper-editor" && window.ExamCraftPaperEditor) {
            Promise.resolve(window.ExamCraftPaperEditor.initPaperEditor()).catch(() => {});
        } else if (targetView === "settings") {
            if (window.ExamCraftBranding) {
                Promise.resolve(window.ExamCraftBranding.initBranding()).catch(() => {});
            }
            if (window.ExamCraftSubjectAdmin) {
                Promise.resolve(window.ExamCraftSubjectAdmin.initSubjectAdmin()).catch(() => {});
            }
        }
    }

    async function checkBackendHealth() {
        badgeEl.classList.remove("status-connected", "status-disconnected");
        badgeEl.classList.add("status-checking");
        badgeLabelEl.textContent = "Checking API...";

        try {
            const payload = await api.checkHealth();
            if (payload && payload.status === "success") {
                badgeEl.classList.remove("status-checking", "status-disconnected");
                badgeEl.classList.add("status-connected");
                badgeLabelEl.textContent = "Backend Connected";
                return;
            }
            throw new Error("Unexpected health payload");
        } catch {
            badgeEl.classList.remove("status-checking", "status-connected");
            badgeEl.classList.add("status-disconnected");
            badgeLabelEl.textContent = "Backend Disconnected";
        }
    }

    navButtons.forEach((btn) => {
        btn.addEventListener("click", () => navigateTo(btn.dataset.view));
    });

    menuToggleBtn.addEventListener("click", () => {
        if (sidebarEl.classList.contains("open")) {
            closeMobileSidebar();
        } else {
            openMobileSidebar();
        }
    });

    backdropEl.addEventListener("click", closeMobileSidebar);

    if (quickGenerateBtn) {
        quickGenerateBtn.addEventListener("click", () => navigateTo("generator"));
    }
    if (emptyGenerateBtn) {
        emptyGenerateBtn.addEventListener("click", () => navigateTo("generator"));
    }
    if (quickDocumentsBtn) {
        quickDocumentsBtn.addEventListener("click", () => navigateTo("documents"));
    }

    document.addEventListener("DOMContentLoaded", () => {
        checkBackendHealth();
        if (window.ExamCraftBranding) {
            window.ExamCraftBranding.loadBranding();
        }
        navigateTo("dashboard");
    });

    window.ExamCraftApp = {
        navigateTo,
    };
})();
