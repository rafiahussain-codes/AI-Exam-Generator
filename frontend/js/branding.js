(() => {
    const api = window.ExamCraftAPI;

    const form = document.getElementById("branding-form");
    const alertEl = document.getElementById("branding-alert");
    const schoolNameInput = document.getElementById("branding-school-name");
    const addressInput = document.getElementById("branding-address");
    const contactInput = document.getElementById("branding-contact");
    const sessionInput = document.getElementById("branding-session");
    const headingInput = document.getElementById("branding-heading");
    const footerInput = document.getElementById("branding-footer");
    const saveBtn = document.getElementById("branding-save-btn");

    const logoPreviewImg = document.getElementById("branding-logo-preview");
    const logoPlaceholder = document.getElementById("branding-logo-placeholder");
    const logoInput = document.getElementById("branding-logo-input");
    const logoUploadBtn = document.getElementById("branding-logo-upload-btn");
    const logoRemoveBtn = document.getElementById("branding-logo-remove-btn");

    let cachedBranding = null;

    function showAlert(type, message) {
        alertEl.className = `alert alert-${type}`;
        alertEl.textContent = message;
        alertEl.hidden = false;
    }

    function hideAlert() {
        alertEl.hidden = true;
        alertEl.textContent = "";
    }

    function renderBrandingState(info) {
        cachedBranding = info || null;
        if (!info) return;

        schoolNameInput.value = info.school_name || "ALAMS SCHOOLING PAKISTAN";
        addressInput.value = info.address || "";
        contactInput.value = info.contact_information || "";
        sessionInput.value = info.default_academic_session || "";
        headingInput.value = info.default_exam_heading || "";
        footerInput.value = info.default_footer_text || "";

        if (info.has_logo && info.logo_url) {
            logoPreviewImg.src = `${api.API_BASE_URL}${info.logo_url}?t=${Date.now()}`;
            logoPreviewImg.hidden = false;
            logoPlaceholder.hidden = true;
            logoRemoveBtn.disabled = false;
        } else {
            logoPreviewImg.removeAttribute("src");
            logoPreviewImg.hidden = true;
            logoPlaceholder.hidden = false;
            logoRemoveBtn.disabled = true;
        }

        // Reflect current school name cleanly in workspace header badges
        document.querySelectorAll(".topbar-org, .brand-org").forEach((el) => {
            el.textContent = info.school_name || "ALAMS SCHOOLING PAKISTAN";
        });
    }

    async function loadBranding() {
        try {
            const res = await api.getBrandingSettings();
            renderBrandingState(res.data);
            return res.data;
        } catch (error) {
            showAlert("error", `Unable to load school branding settings: ${error.message}`);
            return null;
        }
    }

    async function handleSaveBranding(event) {
        event.preventDefault();
        hideAlert();

        const schoolName = schoolNameInput.value.trim();
        if (!schoolName) {
            showAlert("error", "School Name is required.");
            return;
        }

        saveBtn.disabled = true;
        saveBtn.textContent = "Saving...";
        try {
            const res = await api.updateBrandingSettings({
                school_name: schoolName,
                address: addressInput.value.trim(),
                contact_information: contactInput.value.trim(),
                default_academic_session: sessionInput.value.trim(),
                default_exam_heading: headingInput.value.trim(),
                default_footer_text: footerInput.value.trim(),
            });
            renderBrandingState(res.data);
            showAlert("success", res.message || "School branding settings saved.");
        } catch (error) {
            showAlert("error", error.message || "Failed to save branding settings.");
        } finally {
            saveBtn.disabled = false;
            saveBtn.textContent = "Save Branding Settings";
        }
    }

    async function handleLogoUpload() {
        hideAlert();
        const file = logoInput.files && logoInput.files[0];
        if (!file) {
            showAlert("error", "Please select a PNG, JPEG, or WEBP logo image file first.");
            return;
        }

        const formData = new FormData();
        formData.append("logo", file);

        logoUploadBtn.disabled = true;
        logoUploadBtn.textContent = "Uploading...";
        try {
            const res = await api.uploadBrandingLogo(formData);
            logoInput.value = "";
            renderBrandingState(res.data);
            showAlert("success", res.message || "School logo uploaded successfully.");
        } catch (error) {
            showAlert("error", error.message || "Failed to upload school logo.");
        } finally {
            logoUploadBtn.disabled = false;
            logoUploadBtn.textContent = "Upload / Replace Logo";
        }
    }

    async function handleLogoRemove() {
        hideAlert();
        if (!window.confirm("Remove the uploaded school logo and revert to placeholder?")) {
            return;
        }
        logoRemoveBtn.disabled = true;
        try {
            const res = await api.deleteBrandingLogo();
            renderBrandingState(res.data);
            showAlert("success", res.message || "School logo removed.");
        } catch (error) {
            showAlert("error", error.message || "Failed to remove school logo.");
        }
    }

    form.addEventListener("submit", handleSaveBranding);
    logoUploadBtn.addEventListener("click", handleLogoUpload);
    logoRemoveBtn.addEventListener("click", handleLogoRemove);

    window.ExamCraftBranding = {
        initBranding: loadBranding,
        loadBranding,
        getCachedBranding: () => cachedBranding,
    };
})();
