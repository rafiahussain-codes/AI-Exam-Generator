(() => {
    const api = window.ExamCraftAPI;

    const alertEl = document.getElementById("subject-admin-alert");
    const classSelect = document.getElementById("subject-admin-class-select");
    const classSummaryEl = document.getElementById("subject-admin-class-summary");
    const checklistEl = document.getElementById("subject-admin-checklist");
    const saveClassBtn = document.getElementById("subject-admin-save-class-btn");
    const previewSuggestedBtn = document.getElementById("subject-admin-preview-suggested-btn");
    const tableBody = document.getElementById("subject-admin-table-body");

    if (!classSelect || !checklistEl || !tableBody) {
        return;
    }

    let matrixState = null;

    function showAlert(type, message) {
        alertEl.className = `alert alert-${type}`;
        alertEl.textContent = message;
        alertEl.hidden = false;
    }

    function hideAlert() {
        alertEl.hidden = true;
        alertEl.textContent = "";
    }

    function createEl(tag, className, text) {
        const el = document.createElement(tag);
        if (className) el.className = className;
        if (text !== undefined && text !== null) el.textContent = String(text);
        return el;
    }

    function getSelectedClassEntry() {
        if (!matrixState || !Array.isArray(matrixState.classes)) return null;
        const selectedId = Number(classSelect.value);
        return matrixState.classes.find((c) => Number(c.class_id) === selectedId) || null;
    }

    function renderClassSelector() {
        const prevVal = classSelect.value;
        classSelect.replaceChildren();
        const classes = (matrixState && matrixState.classes) || [];
        if (classes.length === 0) {
            classSelect.appendChild(createEl("option", "", "No classes available"));
            return;
        }
        classes.forEach((c) => {
            const opt = createEl(
                "option",
                "",
                `${c.class_name} (${(c.assigned_subject_ids || []).length} confirmed)`
            );
            opt.value = String(c.class_id);
            classSelect.appendChild(opt);
        });
        if (prevVal && classes.some((c) => String(c.class_id) === String(prevVal))) {
            classSelect.value = prevVal;
        } else {
            const class9 = classes.find((c) => Number(c.grade_level) === 9);
            classSelect.value = String((class9 || classes[0]).class_id);
        }
    }

    function renderChecklist(checkedIdsOverride = null, previewNote = "") {
        checklistEl.replaceChildren();
        const clsEntry = getSelectedClassEntry();
        const subjects = (matrixState && matrixState.subjects) || [];
        if (!clsEntry || subjects.length === 0) {
            classSummaryEl.textContent = "";
            return;
        }

        const checkedSet = new Set(
            (checkedIdsOverride !== null ? checkedIdsOverride : clsEntry.assigned_subject_ids || []).map(
                Number
            )
        );
        const confirmedCount = (clsEntry.assigned_subject_ids || []).length;
        classSummaryEl.textContent =
            previewNote ||
            `${clsEntry.class_name}: ${confirmedCount} confirmed subject(s) active.`;

        subjects.forEach((sub) => {
            const isActive = Number(sub.is_active) === 1;
            const card = createEl(
                "label",
                `subject-check-card${isActive ? "" : " is-inactive"}`
            );
            const cb = document.createElement("input");
            cb.type = "checkbox";
            cb.value = String(sub.id);
            cb.checked = checkedSet.has(Number(sub.id)) && isActive;
            cb.disabled = !isActive;

            const meta = createEl("div", "subject-check-meta");
            const title = createEl("strong", "", `${sub.display_name || sub.name}`);
            const badges = createEl(
                "span",
                "subject-check-badges",
                `${sub.code} • ${sub.default_language || "English"} (${String(
                    sub.text_direction || "ltr"
                ).toUpperCase()})${isActive ? "" : " • Inactive"}`
            );
            meta.append(title, badges);
            card.append(cb, meta);
            checklistEl.appendChild(card);
        });
    }

    function renderSubjectSettingsTable() {
        tableBody.replaceChildren();
        const subjects = (matrixState && matrixState.subjects) || [];
        if (subjects.length === 0) {
            const tr = document.createElement("tr");
            const td = createEl("td", "text-muted", "No subjects registered.");
            td.colSpan = 6;
            tr.appendChild(td);
            tableBody.appendChild(tr);
            return;
        }

        subjects.forEach((sub) => {
            const tr = document.createElement("tr");

            const tdName = createEl("td", "", `${sub.name} (${sub.code})`);
            const tdDisplay = document.createElement("td");
            const displayInput = document.createElement("input");
            displayInput.type = "text";
            displayInput.maxLength = 100;
            displayInput.value = sub.display_name || sub.name;
            tdDisplay.appendChild(displayInput);

            const tdLang = document.createElement("td");
            const langInput = document.createElement("input");
            langInput.type = "text";
            langInput.maxLength = 40;
            langInput.value = sub.default_language || "English";
            tdLang.appendChild(langInput);

            const tdDir = document.createElement("td");
            const dirSelect = document.createElement("select");
            [
                { value: "ltr", label: "LTR" },
                { value: "rtl", label: "RTL" },
            ].forEach((optItem) => {
                const opt = createEl("option", "", optItem.label);
                opt.value = optItem.value;
                dirSelect.appendChild(opt);
            });
            dirSelect.value = sub.text_direction === "rtl" ? "rtl" : "ltr";
            tdDir.appendChild(dirSelect);

            const tdActive = document.createElement("td");
            const activeCb = document.createElement("input");
            activeCb.type = "checkbox";
            activeCb.checked = Number(sub.is_active) === 1;
            activeCb.title = "Toggle subject active status";
            tdActive.appendChild(activeCb);

            const tdAction = document.createElement("td");
            const saveRowBtn = createEl("button", "btn btn-secondary btn-sm", "Save");
            saveRowBtn.type = "button";
            saveRowBtn.addEventListener("click", async () => {
                hideAlert();
                const payload = {
                    display_name: displayInput.value.trim(),
                    default_language: langInput.value.trim(),
                    text_direction: dirSelect.value,
                    is_active: activeCb.checked,
                };
                if (!payload.display_name || !payload.default_language) {
                    showAlert("error", "Display name and language are required.");
                    return;
                }
                saveRowBtn.disabled = true;
                saveRowBtn.textContent = "Saving...";
                try {
                    const res = await api.updateSubjectConfig(sub.id, payload);
                    showAlert("success", res.message || `Updated ${sub.name}.`);
                    await loadMatrix();
                    notifyOtherViews();
                } catch (error) {
                    showAlert("error", error.message || "Unable to update subject configuration.");
                } finally {
                    saveRowBtn.disabled = false;
                    saveRowBtn.textContent = "Save";
                }
            });
            tdAction.appendChild(saveRowBtn);

            tr.append(tdName, tdDisplay, tdLang, tdDir, tdActive, tdAction);
            tableBody.appendChild(tr);
        });
    }

    function notifyOtherViews() {
        if (window.ExamCraftGenerator && typeof window.ExamCraftGenerator.refreshSubjectsForSelectedClass === "function") {
            window.ExamCraftGenerator.refreshSubjectsForSelectedClass();
        }
        if (window.ExamCraftDocuments && typeof window.ExamCraftDocuments.refreshSubjectsForSelectedClass === "function") {
            window.ExamCraftDocuments.refreshSubjectsForSelectedClass();
        }
        if (window.ExamCraftRetrieval && typeof window.ExamCraftRetrieval.refreshSubjectsForSelectedClass === "function") {
            window.ExamCraftRetrieval.refreshSubjectsForSelectedClass();
        }
    }

    async function loadMatrix() {
        try {
            const res = await api.getClassSubjectMatrix();
            matrixState = res.data || null;
            renderClassSelector();
            renderChecklist();
            renderSubjectSettingsTable();
            return matrixState;
        } catch (error) {
            showAlert("error", `Failed to load subject configuration matrix: ${error.message}`);
            return null;
        }
    }

    async function handleSaveClassSubjects() {
        hideAlert();
        const clsEntry = getSelectedClassEntry();
        if (!clsEntry) {
            showAlert("error", "Select a class first.");
            return;
        }
        const selectedIds = Array.from(
            checklistEl.querySelectorAll('input[type="checkbox"]:checked')
        ).map((cb) => Number(cb.value));

        saveClassBtn.disabled = true;
        saveClassBtn.textContent = "Saving...";
        try {
            const res = await api.updateClassSubjects(clsEntry.class_id, selectedIds);
            showAlert(
                "success",
                res.message || `Confirmed ${selectedIds.length} subject(s) for ${clsEntry.class_name}.`
            );
            await loadMatrix();
            notifyOtherViews();
        } catch (error) {
            showAlert("error", error.message || "Failed to save class subjects.");
        } finally {
            saveClassBtn.disabled = false;
            saveClassBtn.textContent = "Save Class Subjects";
        }
    }

    function handlePreviewSuggested() {
        hideAlert();
        const clsEntry = getSelectedClassEntry();
        if (!clsEntry) return;
        const suggestedIds = clsEntry.suggested_subject_ids || [];
        renderChecklist(
            suggestedIds,
            `Previewing unconfirmed PCTB suggestion for ${clsEntry.class_name} (${suggestedIds.length} subjects). Click 'Save Class Subjects' to confirm.`
        );
        showAlert(
            "info",
            `Loaded unconfirmed PCTB reference suggestion for ${clsEntry.class_name}. Review and click Save Class Subjects to apply.`
        );
    }

    classSelect.addEventListener("change", () => {
        hideAlert();
        renderChecklist();
    });
    saveClassBtn.addEventListener("click", handleSaveClassSubjects);
    if (previewSuggestedBtn) {
        previewSuggestedBtn.addEventListener("click", handlePreviewSuggested);
    }

    window.ExamCraftSubjectAdmin = {
        initSubjectAdmin: loadMatrix,
        loadMatrix,
    };
})();
