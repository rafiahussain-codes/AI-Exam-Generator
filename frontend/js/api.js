(() => {
    const apiHost = window.location.hostname || "127.0.0.1";
    const API_BASE_URL = `http://${apiHost}:5000`;
    const DEFAULT_TIMEOUT_MS = 10000;
    const DOCUMENT_PROCESSING_TIMEOUT_MS = 180000;
    const RETRIEVAL_TIMEOUT_MS = 90000;
    const EXAM_GENERATION_TIMEOUT_MS = 120000;

    const ENDPOINTS = {
        health: "/api/health",
        dashboardStats: "/api/dashboard/stats",
        classes: "/api/classes",
        classSubjectMatrix: "/api/classes/subject-matrix",
        classSubjects: (classId) => `/api/classes/${encodeURIComponent(classId)}/subjects`,
        subjects: "/api/subjects",
        subjectById: (subjectId) => `/api/subjects/${encodeURIComponent(subjectId)}`,
        curricula: "/api/curricula",
        examinationPatterns: "/api/examination-patterns",
        paperConfigurations: "/api/paper-configurations",
        paperConfigurationById: (id) => `/api/paper-configurations/${encodeURIComponent(id)}`,
        paperConfigurationTemplate: (id) => `/api/paper-configurations/${encodeURIComponent(id)}/template`,
        documentsMeta: "/api/documents/meta",
        documentsChapters: "/api/documents/chapters",
        documentsScopeSummary: "/api/documents/scope-summary",
        documents: "/api/documents",
        documentById: (id) => `/api/documents/${encodeURIComponent(id)}`,
        indexDocument: (id) => `/api/documents/${encodeURIComponent(id)}/index`,
        reprocessDocument: (id) => `/api/documents/${encodeURIComponent(id)}/reprocess`,
        retrievalStatus: "/api/retrieval/status",
        retrievalSearch: "/api/retrieval/search",
        examsProviderStatus: "/api/exams/provider-status",
        examsGenerate: "/api/exams/generate",
        templatesMeta: "/api/templates/meta",
        templates: "/api/templates",
        templateById: (id) => `/api/templates/${encodeURIComponent(id)}`,
        duplicateTemplate: (id) => `/api/templates/${encodeURIComponent(id)}/duplicate`,
        activateTemplate: (id) => `/api/templates/${encodeURIComponent(id)}/activate`,
        deactivateTemplate: (id) => `/api/templates/${encodeURIComponent(id)}/deactivate`,
        templateVersions: (id) => `/api/templates/${encodeURIComponent(id)}/versions`,
        restoreTemplateVersion: (id, ver) =>
            `/api/templates/${encodeURIComponent(id)}/versions/${encodeURIComponent(ver)}/restore`,
        brandingSettings: "/api/settings/branding",
        brandingLogo: "/api/settings/branding/logo",
        papers: "/api/papers",
        paperById: (id) => `/api/papers/${encodeURIComponent(id)}`,
        paperRevisions: (id) => `/api/papers/${encodeURIComponent(id)}/revisions`,
        paperRevisionByNumber: (id, rev) =>
            `/api/papers/${encodeURIComponent(id)}/revisions/${encodeURIComponent(rev)}`,
        paperRestoreRevision: (id, rev) =>
            `/api/papers/${encodeURIComponent(id)}/restore/${encodeURIComponent(rev)}`,
        paperCompareRevisions: (id, fromRev, toRev) =>
            `/api/papers/${encodeURIComponent(id)}/revisions/compare?from=${encodeURIComponent(fromRev)}&to=${encodeURIComponent(toRev)}`,
        paperStructure: (id) => `/api/papers/${encodeURIComponent(id)}/structure`,
        paperValidate: (id) => `/api/papers/${encodeURIComponent(id)}/validate`,
        paperValidation: (id) => `/api/papers/${encodeURIComponent(id)}/validation`,
        paperAcknowledgeWarnings: (id) =>
            `/api/papers/${encodeURIComponent(id)}/validation/acknowledge`,
        paperQuestions: (id) => `/api/papers/${encodeURIComponent(id)}/questions`,
        paperQuestionById: (id, qid) =>
            `/api/papers/${encodeURIComponent(id)}/questions/${encodeURIComponent(qid)}`,
        paperQuestionRegenerate: (id, qid) =>
            `/api/papers/${encodeURIComponent(id)}/questions/${encodeURIComponent(qid)}/regenerate`,
        paperProposalAccept: (id, uid) =>
            `/api/papers/${encodeURIComponent(id)}/proposals/${encodeURIComponent(uid)}/accept`,
        paperProposalReject: (id, uid) =>
            `/api/papers/${encodeURIComponent(id)}/proposals/${encodeURIComponent(uid)}/reject`,
        paperExportPreview: (id) => `/api/papers/${encodeURIComponent(id)}/export/preview`,
        paperExport: (id) => `/api/papers/${encodeURIComponent(id)}/export`,
        paperExports: (id) => `/api/papers/${encodeURIComponent(id)}/exports`,
        paperExportDownload: (id, uid) =>
            `/api/papers/${encodeURIComponent(id)}/exports/${encodeURIComponent(uid)}/download`,
    };

    class ApiClientError extends Error {
        constructor(message, { status = 0, error = "", details = {}, isTimeout = false } = {}) {
            super(message);
            this.name = "ApiClientError";
            this.status = status;
            this.error = error;
            this.details = details;
            this.isTimeout = Boolean(isTimeout);
        }
    }

    async function requestJson(path, options = {}) {
        const timeoutMs = options.timeoutMs || DEFAULT_TIMEOUT_MS;
        const controller = new AbortController();
        const timeoutId = window.setTimeout(() => controller.abort(), timeoutMs);

        const isFormData = options.formData instanceof FormData;
        const headers = {
            Accept: "application/json",
            ...(!isFormData && options.body !== undefined
                ? { "Content-Type": "application/json" }
                : {}),
            ...(options.headers || {}),
        };

        const fetchOptions = {
            method: options.method || "GET",
            headers,
            signal: controller.signal,
        };

        if (isFormData) {
            fetchOptions.body = options.formData;
        } else if (options.body !== undefined) {
            fetchOptions.body = JSON.stringify(options.body);
        }

        try {
            const response = await fetch(`${API_BASE_URL}${path}`, fetchOptions);
            let payload = null;
            try {
                payload = await response.json();
            } catch {
                payload = null;
            }

            if (!response.ok) {
                const message =
                    (payload && payload.message) ||
                    `Request failed with HTTP ${response.status}`;
                const errorCode = (payload && payload.error) || "";
                const details = (payload && payload.details) || {};
                throw new ApiClientError(message, {
                    status: response.status,
                    error: errorCode,
                    details,
                });
            }

            if (!payload || typeof payload !== "object") {
                throw new ApiClientError(
                    "Invalid JSON response returned by backend server.",
                    { status: response.status, error: "Invalid Response" }
                );
            }
            if (payload.status === "error") {
                throw new ApiClientError(
                    payload.message || "Backend returned an error response.",
                    {
                        status: response.status,
                        error: payload.error || "API Error",
                        details: payload.details || {},
                    }
                );
            }

            return payload;
        } catch (error) {
            if (error instanceof ApiClientError) {
                throw error;
            }
            if (error.name === "AbortError") {
                const seconds = Math.round(timeoutMs / 1000);
                throw new ApiClientError(
                    `Request aborted in the browser after waiting ${seconds} seconds for the backend response.`,
                    { isTimeout: true }
                );
            }
            throw new ApiClientError(
                `Unable to reach backend server (${error.message}).`
            );
        } finally {
            window.clearTimeout(timeoutId);
        }
    }

    window.ExamCraftAPI = {
        API_BASE_URL,
        ENDPOINTS,
        ApiClientError,
        checkHealth: () => requestJson(ENDPOINTS.health),
        getDashboardStats: () => requestJson(ENDPOINTS.dashboardStats),
        getClasses: () => requestJson(ENDPOINTS.classes),
        getClassSubjectMatrix: () => requestJson(ENDPOINTS.classSubjectMatrix),
        getClassSubjects: (classId) => requestJson(ENDPOINTS.classSubjects(classId)),
        updateClassSubjects: (classId, subjectIds) =>
            requestJson(ENDPOINTS.classSubjects(classId), {
                method: "PUT",
                body: { subject_ids: subjectIds },
            }),
        listSubjects: (includeInactive = false) =>
            requestJson(
                includeInactive ? `${ENDPOINTS.subjects}?include_inactive=1` : ENDPOINTS.subjects
            ),
        getSubjectConfig: (subjectId) => requestJson(ENDPOINTS.subjectById(subjectId)),
        updateSubjectConfig: (subjectId, data) =>
            requestJson(ENDPOINTS.subjectById(subjectId), { method: "PATCH", body: data }),
        getCurricula: () => requestJson(ENDPOINTS.curricula),
        getExaminationPatterns: () => requestJson(ENDPOINTS.examinationPatterns),
        createPaperConfiguration: (data) =>
            requestJson(ENDPOINTS.paperConfigurations, { method: "POST", body: data }),
        updatePaperConfiguration: (id, data) =>
            requestJson(ENDPOINTS.paperConfigurationById(id), { method: "PUT", body: data }),
        listPaperConfigurations: () => requestJson(ENDPOINTS.paperConfigurations),
        getPaperConfiguration: (id) =>
            requestJson(ENDPOINTS.paperConfigurationById(id)),
        deletePaperConfiguration: (id) =>
            requestJson(ENDPOINTS.paperConfigurationById(id), { method: "DELETE" }),
        getDocumentsMeta: () => requestJson(ENDPOINTS.documentsMeta),
        getScopeChapters: (paramsObj = {}) => {
            const params = new URLSearchParams();
            Object.entries(paramsObj).forEach(([key, val]) => {
                if (val !== undefined && val !== null && String(val).trim() !== "") {
                    params.set(key, String(val).trim());
                }
            });
            const query = params.toString();
            const path = query ? `${ENDPOINTS.documentsChapters}?${query}` : ENDPOINTS.documentsChapters;
            return requestJson(path);
        },
        getScopeSummary: (paramsObj = {}) => {
            const params = new URLSearchParams();
            Object.entries(paramsObj).forEach(([key, val]) => {
                if (val !== undefined && val !== null && String(val).trim() !== "") {
                    params.set(key, String(val).trim());
                }
            });
            return requestJson(`${ENDPOINTS.documentsScopeSummary}?${params.toString()}`);
        },
        listDocuments: (filters = {}) => {
            const params = new URLSearchParams();
            Object.entries(filters).forEach(([key, val]) => {
                if (val !== undefined && val !== null && String(val).trim() !== "") {
                    params.set(key, String(val).trim());
                }
            });
            const query = params.toString();
            const path = query ? `${ENDPOINTS.documents}?${query}` : ENDPOINTS.documents;
            return requestJson(path);
        },
        uploadDocument: (formData) =>
            requestJson(ENDPOINTS.documents, {
                method: "POST",
                formData,
                timeoutMs: DOCUMENT_PROCESSING_TIMEOUT_MS,
            }),
        getDocumentDetail: (id) => requestJson(ENDPOINTS.documentById(id)),
        updateDocumentMetadata: (id, data) =>
            requestJson(ENDPOINTS.documentById(id), {
                method: "PATCH",
                body: data,
                timeoutMs: RETRIEVAL_TIMEOUT_MS,
            }),
        replaceDocument: (id, formData) =>
            requestJson(ENDPOINTS.documentById(id), {
                method: "PUT",
                formData,
                timeoutMs: DOCUMENT_PROCESSING_TIMEOUT_MS,
            }),
        deleteDocument: (id) =>
            requestJson(ENDPOINTS.documentById(id), { method: "DELETE" }),
        reprocessDocument: (id) =>
            requestJson(ENDPOINTS.reprocessDocument(id), {
                method: "POST",
                timeoutMs: DOCUMENT_PROCESSING_TIMEOUT_MS,
            }),
        indexDocument: (id) =>
            requestJson(ENDPOINTS.indexDocument(id), {
                method: "POST",
                body: {},
                timeoutMs: DOCUMENT_PROCESSING_TIMEOUT_MS,
            }),
        getRetrievalStatus: () => requestJson(ENDPOINTS.retrievalStatus),
        searchRetrieval: (payload) =>
            requestJson(ENDPOINTS.retrievalSearch, {
                method: "POST",
                body: payload,
                timeoutMs: RETRIEVAL_TIMEOUT_MS,
            }),
        getLLMProviderStatus: () => requestJson(ENDPOINTS.examsProviderStatus),
        generateExamPaper: (payload) =>
            requestJson(ENDPOINTS.examsGenerate, {
                method: "POST",
                body: payload,
                timeoutMs: EXAM_GENERATION_TIMEOUT_MS,
            }),
        associateConfigurationTemplate: (configId, templateId) =>
            requestJson(ENDPOINTS.paperConfigurationTemplate(configId), {
                method: "PATCH",
                body: { template_id: templateId },
            }),
        getTemplatesMeta: () => requestJson(ENDPOINTS.templatesMeta),
        listTemplates: (filters = {}) => {
            const params = new URLSearchParams();
            Object.entries(filters).forEach(([key, val]) => {
                if (val !== undefined && val !== null && String(val).trim() !== "") {
                    params.set(key, String(val).trim());
                }
            });
            const query = params.toString();
            const path = query ? `${ENDPOINTS.templates}?${query}` : ENDPOINTS.templates;
            return requestJson(path);
        },
        getTemplate: (id) => requestJson(ENDPOINTS.templateById(id)),
        createTemplate: (data) =>
            requestJson(ENDPOINTS.templates, { method: "POST", body: data }),
        updateTemplate: (id, data) =>
            requestJson(ENDPOINTS.templateById(id), { method: "PUT", body: data }),
        deleteTemplate: (id) =>
            requestJson(ENDPOINTS.templateById(id), { method: "DELETE" }),
        duplicateTemplate: (id, data = {}) =>
            requestJson(ENDPOINTS.duplicateTemplate(id), { method: "POST", body: data }),
        activateTemplate: (id) =>
            requestJson(ENDPOINTS.activateTemplate(id), { method: "POST" }),
        deactivateTemplate: (id) =>
            requestJson(ENDPOINTS.deactivateTemplate(id), { method: "POST" }),
        getTemplateVersions: (id) => requestJson(ENDPOINTS.templateVersions(id)),
        restoreTemplateVersion: (id, versionNumber) =>
            requestJson(ENDPOINTS.restoreTemplateVersion(id, versionNumber), {
                method: "POST",
            }),
        getBrandingSettings: () => requestJson(ENDPOINTS.brandingSettings),
        updateBrandingSettings: (data) =>
            requestJson(ENDPOINTS.brandingSettings, { method: "PUT", body: data }),
        uploadBrandingLogo: (formData) =>
            requestJson(ENDPOINTS.brandingLogo, {
                method: "POST",
                formData,
                timeoutMs: RETRIEVAL_TIMEOUT_MS,
            }),
        deleteBrandingLogo: () =>
            requestJson(ENDPOINTS.brandingLogo, { method: "DELETE" }),
        listPapers: (filters = {}) => {
            const params = new URLSearchParams();
            Object.entries(filters).forEach(([key, val]) => {
                if (val !== undefined && val !== null && String(val).trim() !== "") {
                    params.set(key, String(val).trim());
                }
            });
            const query = params.toString();
            const path = query ? `${ENDPOINTS.papers}?${query}` : ENDPOINTS.papers;
            return requestJson(path);
        },
        getSavedPaper: (id) => requestJson(ENDPOINTS.paperById(id)),
        getPaperRevisions: (id) => requestJson(ENDPOINTS.paperRevisions(id)),
        getPaperRevision: (id, rev) =>
            requestJson(ENDPOINTS.paperRevisionByNumber(id, rev)),
        createPaperRevision: (id, data) =>
            requestJson(ENDPOINTS.paperRevisions(id), { method: "POST", body: data }),
        restorePaperRevision: (id, rev, data = {}) =>
            requestJson(ENDPOINTS.paperRestoreRevision(id, rev), {
                method: "POST",
                body: data,
            }),
        comparePaperRevisions: (id, fromRev, toRev) =>
            requestJson(ENDPOINTS.paperCompareRevisions(id, fromRev, toRev)),
        updatePaperStructure: (id, data) =>
            requestJson(ENDPOINTS.paperStructure(id), { method: "PATCH", body: data }),
        validatePaper: (id, data = {}) =>
            requestJson(ENDPOINTS.paperValidate(id), {
                method: "POST",
                body: data,
                timeoutMs: EXAM_GENERATION_TIMEOUT_MS,
            }),
        getPaperValidation: (id, rev = null) =>
            requestJson(
                rev !== null
                    ? `${ENDPOINTS.paperValidation(id)}?revision_number=${encodeURIComponent(rev)}`
                    : ENDPOINTS.paperValidation(id)
            ),
        acknowledgePaperWarnings: (id, issueIds, revisionNumber = null) =>
            requestJson(ENDPOINTS.paperAcknowledgeWarnings(id), {
                method: "POST",
                body: {
                    issue_ids: issueIds,
                    ...(revisionNumber !== null ? { revision_number: revisionNumber } : {}),
                },
            }),
        editPaperQuestion: (id, qid, data) =>
            requestJson(ENDPOINTS.paperQuestionById(id, qid), {
                method: "PATCH",
                body: data,
            }),
        addPaperQuestion: (id, data) =>
            requestJson(ENDPOINTS.paperQuestions(id), {
                method: "POST",
                body: data,
            }),
        deletePaperQuestion: (id, qid, data = {}) =>
            requestJson(ENDPOINTS.paperQuestionById(id, qid), {
                method: "DELETE",
                body: data,
            }),
        regeneratePaperQuestion: (id, qid, data = {}) =>
            requestJson(ENDPOINTS.paperQuestionRegenerate(id, qid), {
                method: "POST",
                body: data,
                timeoutMs: EXAM_GENERATION_TIMEOUT_MS,
            }),
        acceptQuestionProposal: (id, uid, data = {}) =>
            requestJson(ENDPOINTS.paperProposalAccept(id, uid), {
                method: "POST",
                body: data,
            }),
        rejectQuestionProposal: (id, uid) =>
            requestJson(ENDPOINTS.paperProposalReject(id, uid), {
                method: "POST",
                body: {},
            }),
        previewPaperExport: (id, data) =>
            requestJson(ENDPOINTS.paperExportPreview(id), {
                method: "POST",
                body: data,
                timeoutMs: RETRIEVAL_TIMEOUT_MS,
            }),
        exportPaper: (id, data) =>
            requestJson(ENDPOINTS.paperExport(id), {
                method: "POST",
                body: data,
                timeoutMs: RETRIEVAL_TIMEOUT_MS,
            }),
        listPaperExports: (id) => requestJson(ENDPOINTS.paperExports(id)),
        getPaperExportDownloadUrl: (id, uid) =>
            `${API_BASE_URL}${ENDPOINTS.paperExportDownload(id, uid)}`,
        downloadPaperExport: async (id, uid, fallbackFilename = "examcraft_export") => {
            const url = `${API_BASE_URL}${ENDPOINTS.paperExportDownload(id, uid)}`;
            const response = await fetch(url, { method: "GET" });
            if (!response.ok) {
                let errMsg = `Download failed (HTTP ${response.status}).`;
                try {
                    const errJson = await response.json();
                    if (errJson && errJson.message) errMsg = errJson.message;
                } catch {
                    // ignore non-JSON error
                }
                throw new ApiClientError(errMsg, { status: response.status });
            }
            const blob = await response.blob();
            let filename = fallbackFilename;
            const cd = response.headers.get("Content-Disposition") || "";
            const match = /filename\*?=(?:UTF-8''|")?([^\";]+)/i.exec(cd);
            if (match && match[1]) {
                filename = decodeURIComponent(match[1].replace(/\"/g, "").trim());
            }
            const blobUrl = window.URL.createObjectURL(blob);
            try {
                const a = document.createElement("a");
                a.href = blobUrl;
                a.download = filename;
                a.style.display = "none";
                document.body.appendChild(a);
                a.click();
                a.remove();
            } finally {
                window.setTimeout(() => window.URL.revokeObjectURL(blobUrl), 1500);
            }
            return { filename, size: blob.size };
        },
    };
})();
