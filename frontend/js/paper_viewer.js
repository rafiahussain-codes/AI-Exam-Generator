(() => {
    const DEFAULT_SECTION_MARKS = {
        mcq_marks: 1,
        short_marks: 2,
        long_marks: 5,
        numerical_marks: 4,
    };

    const URDU_DIGITS = ["۰", "۱", "۲", "۳", "۴", "۵", "۶", "۷", "۸", "۹"];

    function createEl(tag, className, text) {
        const el = document.createElement(tag);
        if (className) {
            el.className = className;
        }
        if (text !== undefined && text !== null) {
            el.textContent = String(text);
        }
        return el;
    }

    function isPositiveInt(value) {
        return Number.isInteger(value) && value > 0;
    }

    function toUrduNumber(num) {
        return String(num)
            .split("")
            .map((ch) => (ch >= "0" && ch <= "9" ? URDU_DIGITS[Number(ch)] : ch))
            .join("");
    }

    function toRoman(num) {
        const pairs = [
            [1000, "M"], [900, "CM"], [500, "D"], [400, "CD"],
            [100, "C"], [90, "XC"], [50, "L"], [40, "XL"],
            [10, "X"], [9, "IX"], [5, "V"], [4, "IV"], [1, "I"],
        ];
        let val = Math.max(1, Math.floor(num));
        let out = "";
        for (const [n, sym] of pairs) {
            while (val >= n) {
                out += sym;
                val -= n;
            }
        }
        return out;
    }

    function formatQuestionNumber(num, numberingStyle) {
        if (!Number.isInteger(num) || num <= 0) {
            return String(num ?? "?");
        }
        if (numberingStyle === "urdu") {
            return `سوال ${toUrduNumber(num)}`;
        }
        if (numberingStyle === "roman") {
            return `Q${toRoman(num)}`;
        }
        if (numberingStyle === "alphabetic") {
            const idx = (num - 1) % 26;
            return `Q${String.fromCharCode(65 + idx)}`;
        }
        return `Q${num}`;
    }

    function computeCustomSectionsPreview(rawSections, configuredTotalMarks) {
        if (!Array.isArray(rawSections) || rawSections.length === 0) {
            return {
                validPreview: false,
                errorMessage: "Custom sections JSON must be a non-empty JSON array.",
                printedMarks: 0,
                attemptedMarks: 0,
                configuredTotalMarks,
                hasOptionalSections: false,
                matchesTotal: false,
                breakdown: [],
            };
        }

        let totalPrintedMarks = 0;
        let totalAttemptedMarks = 0;
        let hasOptionalSections = false;
        const breakdown = [];

        for (let idx = 0; idx < rawSections.length; idx += 1) {
            const sec = rawSections[idx];
            if (!sec || typeof sec !== "object" || Array.isArray(sec)) {
                return {
                    validPreview: false,
                    errorMessage: `sections[${idx}] must be an object.`,
                    printedMarks: 0,
                    attemptedMarks: 0,
                    configuredTotalMarks,
                    hasOptionalSections: false,
                    matchesTotal: false,
                    breakdown: [],
                };
            }

            const secId = String(sec.section_id || `Section ${idx + 1}`).trim();
            let specs = [];

            if (Array.isArray(sec.question_type_specs)) {
                if (sec.question_type_specs.length === 0) {
                    return {
                        validPreview: false,
                        errorMessage: `Section '${secId}' question_type_specs cannot be empty.`,
                        printedMarks: 0,
                        attemptedMarks: 0,
                        configuredTotalMarks,
                        hasOptionalSections: false,
                        matchesTotal: false,
                        breakdown: [],
                    };
                }
                specs = sec.question_type_specs;
            } else {
                const count = sec.total_questions ?? sec.question_count;
                const marks = sec.marks_per_question;
                if (!isPositiveInt(count) || !isPositiveInt(marks)) {
                    return {
                        validPreview: false,
                        errorMessage: `Section '${secId}' needs positive integer question_count/total_questions and marks_per_question.`,
                        printedMarks: 0,
                        attemptedMarks: 0,
                        configuredTotalMarks,
                        hasOptionalSections: false,
                        matchesTotal: false,
                        breakdown: [],
                    };
                }
                specs = [{ question_type: sec.question_type || "custom", question_count: count, marks_per_question: marks }];
            }

            let secPrintedQuestions = 0;
            let secPrintedMarks = 0;
            const distinctMarks = new Set();

            for (let sIdx = 0; sIdx < specs.length; sIdx += 1) {
                const spec = specs[sIdx];
                if (!spec || !isPositiveInt(spec.question_count) || !isPositiveInt(spec.marks_per_question)) {
                    return {
                        validPreview: false,
                        errorMessage: `Section '${secId}' spec[${sIdx}] needs positive integer question_count and marks_per_question.`,
                        printedMarks: 0,
                        attemptedMarks: 0,
                        configuredTotalMarks,
                        hasOptionalSections: false,
                        matchesTotal: false,
                        breakdown: [],
                    };
                }
                secPrintedQuestions += spec.question_count;
                secPrintedMarks += spec.question_count * spec.marks_per_question;
                distinctMarks.add(spec.marks_per_question);
            }

            const isCompulsory = sec.is_compulsory !== undefined ? Boolean(sec.is_compulsory) : true;
            if (sec.is_compulsory !== undefined && typeof sec.is_compulsory !== "boolean") {
                return {
                    validPreview: false,
                    errorMessage: `Section '${secId}' is_compulsory must be boolean.`,
                    printedMarks: 0,
                    attemptedMarks: 0,
                    configuredTotalMarks,
                    hasOptionalSections: false,
                    matchesTotal: false,
                    breakdown: [],
                };
            }

            const qAttempt = sec.questions_to_attempt !== undefined ? sec.questions_to_attempt : secPrintedQuestions;
            if (!isPositiveInt(qAttempt) || qAttempt > secPrintedQuestions) {
                return {
                    validPreview: false,
                    errorMessage: `Section '${secId}' questions_to_attempt (${qAttempt}) must be between 1 and ${secPrintedQuestions}.`,
                    printedMarks: 0,
                    attemptedMarks: 0,
                    configuredTotalMarks,
                    hasOptionalSections: false,
                    matchesTotal: false,
                    breakdown: [],
                };
            }

            if (isCompulsory && qAttempt !== secPrintedQuestions) {
                return {
                    validPreview: false,
                    errorMessage: `Compulsory section '${secId}' must attempt all ${secPrintedQuestions} questions.`,
                    printedMarks: 0,
                    attemptedMarks: 0,
                    configuredTotalMarks,
                    hasOptionalSections: false,
                    matchesTotal: false,
                    breakdown: [],
                };
            }

            if (qAttempt < secPrintedQuestions) {
                hasOptionalSections = true;
                if (distinctMarks.size > 1) {
                    return {
                        validPreview: false,
                        errorMessage: `Optional section '${secId}' has unequal marks per question type; attempted marks would be ambiguous.`,
                        printedMarks: 0,
                        attemptedMarks: 0,
                        configuredTotalMarks,
                        hasOptionalSections: true,
                        matchesTotal: false,
                        breakdown: [],
                    };
                }
            }

            const secAttemptedMarks =
                qAttempt === secPrintedQuestions
                    ? secPrintedMarks
                    : qAttempt * Array.from(distinctMarks)[0];

            totalPrintedMarks += secPrintedMarks;
            totalAttemptedMarks += secAttemptedMarks;
            breakdown.push({
                sectionId: secId,
                totalQuestions: secPrintedQuestions,
                questionsToAttempt: qAttempt,
                isCompulsory,
                printedMarks: secPrintedMarks,
                attemptedMarks: secAttemptedMarks,
            });
        }

        const matchesTotal =
            isPositiveInt(configuredTotalMarks) && totalAttemptedMarks === configuredTotalMarks;

        return {
            validPreview: true,
            errorMessage: "",
            printedMarks: totalPrintedMarks,
            attemptedMarks: totalAttemptedMarks,
            configuredTotalMarks: isPositiveInt(configuredTotalMarks) ? configuredTotalMarks : null,
            hasOptionalSections,
            matchesTotal,
            breakdown,
        };
    }

    function computeBlueprintMarksPreview(configSnapshot, options = {}) {
        const totalMarks =
            configSnapshot &&
            configSnapshot.total_marks !== undefined &&
            configSnapshot.total_marks !== null &&
            String(configSnapshot.total_marks).trim() !== ""
                ? Number(configSnapshot.total_marks)
                : null;
        const sectionMarks = options.sectionMarks || {};
        const customSectionsText = String(options.customSectionsText || "").trim();

        if (customSectionsText) {
            try {
                const parsed = JSON.parse(customSectionsText);
                return computeCustomSectionsPreview(parsed, totalMarks);
            } catch (err) {
                return {
                    validPreview: false,
                    errorMessage: `Invalid Custom Sections JSON: ${err.message}`,
                    printedMarks: 0,
                    attemptedMarks: 0,
                    configuredTotalMarks: totalMarks,
                    hasOptionalSections: false,
                    matchesTotal: false,
                    breakdown: [],
                };
            }
        }

        if (!configSnapshot) {
            return {
                validPreview: false,
                errorMessage: "Select or enter a paper configuration to preview printed and attempted marks.",
                printedMarks: 0,
                attemptedMarks: 0,
                configuredTotalMarks: null,
                hasOptionalSections: false,
                matchesTotal: false,
                breakdown: [],
            };
        }

        const mcqCount = Number(configSnapshot.mcq_count || 0);
        const shortCount = Number(configSnapshot.short_question_count || 0);
        const longCount = Number(configSnapshot.long_question_count || 0);

        const mcqMarks = isPositiveInt(sectionMarks.mcq_marks)
            ? sectionMarks.mcq_marks
            : DEFAULT_SECTION_MARKS.mcq_marks;
        const shortMarks = isPositiveInt(sectionMarks.short_marks)
            ? sectionMarks.short_marks
            : DEFAULT_SECTION_MARKS.short_marks;
        const longMarks = isPositiveInt(sectionMarks.long_marks)
            ? sectionMarks.long_marks
            : DEFAULT_SECTION_MARKS.long_marks;

        const breakdown = [];
        if (mcqCount > 0) {
            const m = mcqCount * mcqMarks;
            breakdown.push({
                sectionId: "SEC-A (MCQs)",
                totalQuestions: mcqCount,
                questionsToAttempt: mcqCount,
                isCompulsory: true,
                printedMarks: m,
                attemptedMarks: m,
            });
        }
        if (shortCount > 0) {
            const m = shortCount * shortMarks;
            breakdown.push({
                sectionId: "SEC-B (Short)",
                totalQuestions: shortCount,
                questionsToAttempt: shortCount,
                isCompulsory: true,
                printedMarks: m,
                attemptedMarks: m,
            });
        }
        if (longCount > 0) {
            const m = longCount * longMarks;
            breakdown.push({
                sectionId: "SEC-C (Long)",
                totalQuestions: longCount,
                questionsToAttempt: longCount,
                isCompulsory: true,
                printedMarks: m,
                attemptedMarks: m,
            });
        }

        const printedMarks = mcqCount * mcqMarks + shortCount * shortMarks + longCount * longMarks;
        const attemptedMarks = printedMarks;
        const matchesTotal = isPositiveInt(totalMarks) && attemptedMarks === totalMarks;

        return {
            validPreview: breakdown.length > 0,
            errorMessage: breakdown.length === 0 ? "Specify at least one question count." : "",
            printedMarks,
            attemptedMarks,
            configuredTotalMarks: isPositiveInt(totalMarks) ? totalMarks : null,
            hasOptionalSections: false,
            matchesTotal,
            breakdown,
        };
    }

    function resolvePresentationViewModel(templateObj, brandingObj) {
        const cfg = (templateObj && templateObj.configuration) || {};
        const page = cfg.page || {};
        const margins = page.margins || {};
        const header = cfg.header || {};
        const footer = cfg.footer || {};
        const typo = cfg.typography || {};
        const ql = cfg.question_layout || {};
        const subj = cfg.subject_options || {};
        const tBrand = cfg.branding || {};
        const b = brandingObj || {};

        const useSchoolDefaults = tBrand.use_school_defaults !== false;
        const schoolName = useSchoolDefaults
            ? b.school_name || "ALAMS SCHOOLING PAKISTAN"
            : tBrand.custom_school_name || b.school_name || "ALAMS SCHOOLING PAKISTAN";
        const footerCustomText = useSchoolDefaults
            ? footer.custom_text || b.default_footer_text || ""
            : tBrand.custom_footer_text || footer.custom_text || "";

        const urduOpts = subj.urdu || {};
        const isRtl = urduOpts.direction === "rtl";

        return {
            templateName: (templateObj && templateObj.name) || "Standard Presentation",
            templateVersion: templateObj ? templateObj.version_number ?? templateObj.current_version ?? 1 : null,
            pageSize: page.size || "A4",
            orientation: page.orientation || "portrait",
            margins: {
                top: margins.top ?? 20,
                bottom: margins.bottom ?? 20,
                left: margins.left ?? 20,
                right: margins.right ?? 20,
            },
            schoolName,
            schoolAddress: b.address || "",
            schoolContact: b.contact_information || "",
            hasLogo: Boolean(b.has_logo && b.logo_url),
            logoUrl: b.logo_url || null,
            defaultAcademicSession: b.default_academic_session || "2026-2027",
            header: {
                showSchoolName: header.show_school_name !== false,
                showLogo: header.show_logo !== false,
                showExamTitle: header.show_exam_title !== false,
                showAcademicSession: header.show_academic_session !== false,
                showClass: header.show_class !== false,
                showSubject: header.show_subject !== false,
                showStudentName: header.show_student_name !== false,
                showRollNumber: header.show_roll_number !== false,
                showDate: header.show_date !== false,
                showTimeAllowed: header.show_time_allowed !== false,
                showTotalMarks: header.show_total_marks !== false,
            },
            footer: {
                showPageNumber: footer.show_page_number !== false,
                showSchoolName: Boolean(footer.show_school_name),
                showExamIdentifier: footer.show_exam_identifier !== false,
                customText: footerCustomText,
            },
            typography: {
                schoolNameSize: typo.school_name_size || 18,
                headingSize: typo.heading_size || 16,
                sectionHeadingSize: typo.section_heading_size || 14,
                questionSize: typo.question_size || 12,
                instructionSize: typo.instruction_size || 11,
                lineSpacing: typo.line_spacing || 1.25,
                paragraphSpacing: typo.paragraph_spacing ?? 6,
                fontFamily: typo.font_family || "serif",
            },
            questionLayout: {
                numberingStyle:
                    isRtl && urduOpts.numbering_style === "urdu"
                        ? "urdu"
                        : ql.numbering_style || "numeric",
                showMarks: ql.show_marks !== false,
                showSectionHeadings: ql.show_section_headings !== false,
                mcqLayout: ql.mcq_layout || "two_column",
                shortLayout: ql.short_question_layout || "standard",
                longLayout: ql.long_question_layout || "standard",
                numericalLayout: ql.numerical_layout || "standard",
                answerLines: Boolean(ql.answer_lines),
                answerLineCount: ql.answer_line_count || 3,
                tableSupport: ql.table_support !== false,
            },
            subjectOptions: {
                isRtl,
                alignment: urduOpts.alignment || (isRtl ? "right" : "left"),
                urduFontScale: urduOpts.urdu_font_scale || 1.0,
                mathWorkingSpace: Boolean((subj.math || {}).working_space),
                englishWritingSpace: Boolean((subj.english || {}).writing_space),
                scienceDiagramSpace: Boolean((subj.science || {}).diagram_space),
                csCodeSupport: Boolean((subj.computer_science || {}).code_block_support),
            },
        };
    }

    function buildA4PageFooter(vm, pageNumber, totalPages) {
        const footer = createEl("footer", "paper-footer-block");
        const leftFooterParts = [];
        if (vm.footer.showSchoolName) leftFooterParts.push(vm.schoolName);
        if (vm.footer.customText) leftFooterParts.push(vm.footer.customText);
        if (vm.footer.showExamIdentifier) {
            leftFooterParts.push(`${vm.pageSize} · ${vm.orientation}`);
        }
        footer.appendChild(createEl("span", "", leftFooterParts.join(" | ") || vm.schoolName));
        footer.appendChild(
            createEl("span", "paper-page-number", vm.footer.showPageNumber ? `Page ${pageNumber} of ${totalPages}` : "")
        );
        return footer;
    }

    function buildA4ContinuationHeader(paper) {
        const cont = createEl("div", "paper-continuation-header");
        const titleTxt = (paper && paper.examination_title) || "Examination Paper";
        const subjTxt = (paper && paper.subject_name) || "";
        cont.appendChild(createEl("strong", "", titleTxt));
        if (subjTxt) {
            cont.appendChild(createEl("span", "", subjTxt));
        }
        return cont;
    }

    function measureNodeOuterHeight(node) {
        const rect = node.getBoundingClientRect();
        const cs = window.getComputedStyle(node);
        const mt = parseFloat(cs.marginTop) || 0;
        const mb = parseFloat(cs.marginBottom) || 0;
        return Math.ceil(rect.height + mt + mb);
    }

    function paginateAndRenderA4Sheets(container, cfg) {
        const {
            paper,
            vm,
            sheetClasses,
            sheetStyle,
            page1TopNodes,
            flowEntries,
            targetA4Pages,
        } = cfg;

        const maxTier = targetA4Pages && targetA4Pages >= 1 && targetA4Pages <= 6 ? 2 : 0;
        let bestPages = null;
        let bestTier = 0;

        for (let tier = 0; tier <= maxTier; tier++) {
            const sandbox = createEl("div", "paper-pages-stack");
            sandbox.style.position = "fixed";
            sandbox.style.left = "-99999px";
            sandbox.style.top = "0";
            sandbox.style.visibility = "hidden";
            sandbox.style.pointerEvents = "none";
            sandbox.style.zIndex = "-1";

            const tierClasses = [...sheetClasses, "a4-page-sheet"];
            if (tier > 0) tierClasses.push(`compact-tier-${tier}`);
            const probeSheet = createEl("article", tierClasses.join(" "));
            Object.assign(probeSheet.style, sheetStyle);
            if (vm.subjectOptions.isRtl) {
                probeSheet.dir = "rtl";
                probeSheet.style.textAlign = vm.subjectOptions.alignment;
            }

            const probeContent = createEl("div", "paper-page-content");
            const probeTopWrap = createEl("div", "paper-page-top-probe");
            page1TopNodes.forEach((n) => probeTopWrap.appendChild(n));
            const probeContHeader = buildA4ContinuationHeader(paper);
            const probeBody = createEl("div", "paper-page-body");
            flowEntries.forEach((entry) => probeBody.appendChild(entry.node));
            const probeFooter = buildA4PageFooter(vm, 1, 1);

            probeContent.append(probeTopWrap, probeContHeader, probeBody);
            probeSheet.append(probeContent, probeFooter);
            sandbox.appendChild(probeSheet);
            document.body.appendChild(sandbox);

            const sheetRect = probeSheet.getBoundingClientRect();
            const sheetCs = window.getComputedStyle(probeSheet);
            const padV = (parseFloat(sheetCs.paddingTop) || 0) + (parseFloat(sheetCs.paddingBottom) || 0);
            const usableSheetH = Math.max(200, sheetRect.height - padV);
            const footerH = measureNodeOuterHeight(probeFooter);
            const page1TopH = measureNodeOuterHeight(probeTopWrap);
            const contHeaderH = measureNodeOuterHeight(probeContHeader);
            const heights = flowEntries.map((entry) => measureNodeOuterHeight(entry.node));

            document.body.removeChild(sandbox);

            const page1Capacity = Math.max(120, usableSheetH - page1TopH - footerH - 8);
            const nextPageCapacity = Math.max(120, usableSheetH - contHeaderH - footerH - 8);

            const pages = [[]];
            let currentH = 0;
            let currentCap = page1Capacity;

            for (let i = 0; i < flowEntries.length; i++) {
                const entry = flowEntries[i];
                const h = heights[i];
                const curPage = pages[pages.length - 1];

                // Keep section header paired with its first question so headings are never orphaned
                let requiredH = h;
                if (
                    entry.kind === "section_header" &&
                    i + 1 < flowEntries.length &&
                    flowEntries[i + 1].kind === "question"
                ) {
                    requiredH += heights[i + 1];
                }

                const forceBreak = Boolean(entry.pageBreakBefore) && curPage.length > 0;
                const overflows = curPage.length > 0 && currentH + requiredH > currentCap;

                if (forceBreak || overflows) {
                    pages.push([entry]);
                    currentH = h;
                    currentCap = nextPageCapacity;
                } else {
                    curPage.push(entry);
                    currentH += h;
                }
            }

            bestPages = pages;
            bestTier = tier;
            if (!targetA4Pages || pages.length <= targetA4Pages) {
                break;
            }
        }

        const totalPages = bestPages.length;
        const bar = createEl("div", "paper-pagination-bar");
        const leftInfo = createEl(
            "span",
            "",
            `A4 Page-Wise Preview: ${totalPages} ${totalPages === 1 ? "Page" : "Pages"}`
        );
        const pill = createEl("span", "pagination-status-pill");
        if (targetA4Pages && targetA4Pages >= 1 && targetA4Pages <= 6) {
            if (totalPages <= targetA4Pages) {
                pill.classList.add("is-met");
                pill.textContent = `Target: ${targetA4Pages} A4 Pages — Target Met`;
            } else {
                pill.classList.add("is-over");
                pill.textContent = `Target: ${targetA4Pages} A4 Pages — ${totalPages} Pages Required (No Content Removed)`;
            }
        } else {
            pill.textContent = "Automatic Pagination";
        }
        bar.append(leftInfo, pill);

        const stack = createEl("div", "paper-pages-stack");
        stack.dataset.pageCount = String(totalPages);
        if (targetA4Pages) {
            stack.dataset.targetPages = String(targetA4Pages);
        }

        const finalClasses = [...sheetClasses, "a4-page-sheet"];
        if (bestTier > 0) finalClasses.push(`compact-tier-${bestTier}`);

        bestPages.forEach((entries, idx) => {
            const pageNum = idx + 1;
            const sheet = createEl("article", finalClasses.join(" "));
            sheet.dataset.pageNumber = String(pageNum);
            sheet.dataset.totalPages = String(totalPages);
            Object.assign(sheet.style, sheetStyle);
            if (vm.subjectOptions.isRtl) {
                sheet.dir = "rtl";
                sheet.style.textAlign = vm.subjectOptions.alignment;
            }

            const content = createEl("div", "paper-page-content");
            if (idx === 0) {
                page1TopNodes.forEach((n) => content.appendChild(n));
            } else {
                content.appendChild(buildA4ContinuationHeader(paper));
            }
            const body = createEl("div", "paper-page-body");
            entries.forEach((e) => body.appendChild(e.node));
            content.appendChild(body);

            const footer = buildA4PageFooter(vm, pageNum, totalPages);
            sheet.append(content, footer);
            stack.appendChild(sheet);
        });

        container.replaceChildren(bar, stack);
    }

    function applyTemplatePresentation(paper, templateObj, brandingObj, blueprint, container, options = {}) {
        container.replaceChildren();
        const vm = resolvePresentationViewModel(templateObj, brandingObj);
        const subjectCfg = options.subjectConfig || null;
        const subjectNameLower = String((paper && paper.subject_name) || "").trim().toLowerCase();
        const subjectRequiresRtl =
            Boolean(options.isRtl) ||
            Boolean(subjectCfg && subjectCfg.text_direction === "rtl") ||
            subjectNameLower === "urdu" ||
            subjectNameLower === "islamiat";
        if (subjectRequiresRtl && !vm.subjectOptions.isRtl) {
            vm.subjectOptions.isRtl = true;
            vm.subjectOptions.alignment = "right";
            if (subjectNameLower === "urdu") {
                vm.typography.fontFamily = "urdu_nastaliq";
            }
        }
        const apiBaseUrl = (window.ExamCraftAPI && window.ExamCraftAPI.API_BASE_URL) || "";

        const sheetClasses = ["paper-sheet", `font-${vm.typography.fontFamily}`];
        if (vm.orientation === "landscape") sheetClasses.push("is-landscape");
        if (vm.subjectOptions.isRtl) sheetClasses.push("is-rtl");

        const sheetStyle = {
            padding: `${vm.margins.top}px ${vm.margins.right}px ${vm.margins.bottom}px ${vm.margins.left}px`,
            lineHeight: String(vm.typography.lineSpacing),
        };
        const page1TopNodes = [];
        const flowEntries = [];

        if (options.isSamplePreview) {
            const samplePill = createEl(
                "div",
                "alert alert-warn",
                `SAMPLE TEMPLATE PREVIEW — NOT A GENERATED EXAMINATION (${vm.templateName}${vm.templateVersion ? ` v${vm.templateVersion}` : ""})`
            );
            samplePill.style.marginBottom = "14px";
            page1TopNodes.push(samplePill);
        }

        const header = createEl("header", "paper-header-block");
        const schoolBar = createEl("div", "paper-school-bar");

        if (vm.header.showLogo) {
            const logoBox = createEl("div", "paper-logo-box");
            if (vm.hasLogo && vm.logoUrl) {
                const img = document.createElement("img");
                img.src = `${apiBaseUrl}${vm.logoUrl}?t=${Date.now()}`;
                img.alt = "School Logo";
                logoBox.appendChild(img);
            } else {
                logoBox.textContent = "LOGO";
            }
            schoolBar.appendChild(logoBox);
        }

        const headingGroup = createEl("div", "");
        headingGroup.style.flex = "1";
        if (vm.header.showSchoolName) {
            const orgEl = createEl("div", "paper-header-org", vm.schoolName);
            orgEl.style.fontSize = `${vm.typography.schoolNameSize}px`;
            orgEl.style.color = "var(--text)";
            headingGroup.appendChild(orgEl);
        }
        if (vm.schoolAddress || vm.schoolContact) {
            const subLine = [vm.schoolAddress, vm.schoolContact].filter(Boolean).join(" · ");
            headingGroup.appendChild(createEl("div", "field-hint", subLine));
        }
        if (vm.header.showExamTitle) {
            const titleEl = createEl("h3", "paper-header-title", paper.examination_title || "Examination Paper");
            titleEl.style.fontSize = `${vm.typography.headingSize}px`;
            headingGroup.appendChild(titleEl);
        }
        schoolBar.appendChild(headingGroup);
        header.appendChild(schoolBar);

        const metaRow = createEl("div", "paper-header-meta");
        if (vm.header.showAcademicSession) {
            metaRow.appendChild(createEl("span", "", `Session: ${vm.defaultAcademicSession}`));
        }
        if (vm.header.showClass) {
            metaRow.appendChild(createEl("span", "", `Class: ${paper.class_name || "-"}`));
        }
        if (vm.header.showSubject) {
            metaRow.appendChild(createEl("span", "", `Subject: ${paper.subject_name || "-"}`));
        }
        metaRow.appendChild(createEl("span", "", `Curriculum: ${paper.curriculum || "-"}`));
        metaRow.appendChild(createEl("span", "", `Pattern: ${paper.examination_pattern || "-"}`));
        if (vm.header.showTotalMarks && paper.total_marks !== null && paper.total_marks !== undefined) {
            metaRow.appendChild(createEl("span", "", `Total Marks (Attempted): ${paper.total_marks}`));
            if (blueprint && blueprint.total_printed_marks !== undefined && blueprint.total_printed_marks !== null && blueprint.total_printed_marks !== paper.total_marks) {
                metaRow.appendChild(createEl("span", "", `Total Printed Marks: ${blueprint.total_printed_marks}`));
            }
        }
        if (vm.header.showTimeAllowed) {
            metaRow.appendChild(createEl("span", "", `Time Allowed: ${paper.time_allowed_minutes ?? "-"} Minutes`));
        }
        if (vm.header.showDate) {
            metaRow.appendChild(createEl("span", "", "Date: ______________"));
        }
        header.appendChild(metaRow);

        if (vm.header.showStudentName || vm.header.showRollNumber) {
            const studentRow = createEl("div", "student-fields-strip");
            if (vm.header.showStudentName) {
                studentRow.appendChild(createEl("span", "", "Student Name: ________________________"));
            }
            if (vm.header.showRollNumber) {
                studentRow.appendChild(createEl("span", "", "Roll No: ______________"));
            }
            header.appendChild(studentRow);
        }

        if (Array.isArray(paper.selected_chapters) && paper.selected_chapters.length > 0) {
            const chaptersLine = createEl(
                "p",
                "field-hint",
                `Chapters / Topics: ${paper.selected_chapters.join(", ")}`
            );
            chaptersLine.style.marginTop = "8px";
            header.appendChild(chaptersLine);
        }
        const generalInstr = String(
            paper.general_instructions || paper.instructions || ""
        ).trim();
        if (generalInstr) {
            const genInstrEl = createEl(
                "p",
                "paper-general-instructions",
                `General Instructions: ${generalInstr}`
            );
            genInstrEl.style.fontSize = `${vm.typography.instructionSize}px`;
            genInstrEl.style.marginTop = "8px";
            header.appendChild(genInstrEl);
        }
        page1TopNodes.push(header);

        const blueprintSecMap = new Map();
        if (blueprint && Array.isArray(blueprint.sections)) {
            blueprint.sections.forEach((bs) => {
                if (bs && bs.section_id) {
                    blueprintSecMap.set(bs.section_id, bs);
                }
            });
        }

        const sections = Array.isArray(paper.sections) ? paper.sections : [];
        const allQuestions = Array.isArray(paper.questions) ? paper.questions : [];
        const renderedQIds = new Set();

        sections.forEach((sec) => {
            const hasSecHeading = vm.questionLayout.showSectionHeadings || Boolean(sec.instructions);
            if (hasSecHeading) {
                const secHeaderWrap = createEl("div", "paper-section-header");
                if (vm.questionLayout.showSectionHeadings) {
                    const secHeading = createEl("div", "paper-section-heading");
                    const secTitle = createEl("h4", "", sec.section_title || sec.section_id || "Section");
                    secTitle.style.fontSize = `${vm.typography.sectionHeadingSize}px`;
                    secHeading.appendChild(secTitle);

                    const bpSec = blueprintSecMap.get(sec.section_id);
                    let secMarksText = sec.section_marks !== null && sec.section_marks !== undefined
                        ? `Marks: ${sec.section_marks}`
                        : "";
                    if (bpSec && bpSec.section_printed_marks !== undefined && bpSec.section_printed_marks !== null && bpSec.section_printed_marks !== sec.section_marks) {
                        secMarksText = `Attempt ${bpSec.questions_to_attempt} of ${bpSec.total_questions} · Attempted Marks: ${sec.section_marks} (Printed: ${bpSec.section_printed_marks})`;
                    } else if (bpSec && bpSec.is_compulsory === false && sec.section_marks !== null && sec.section_marks !== undefined) {
                        secMarksText = `Attempt ${bpSec.questions_to_attempt} of ${bpSec.total_questions} · Marks: ${sec.section_marks}`;
                    }
                    if (secMarksText) {
                        secHeading.appendChild(createEl("span", "q-pill", secMarksText));
                    }
                    secHeaderWrap.appendChild(secHeading);
                }

                if (sec.instructions) {
                    const instrEl = createEl("p", "paper-section-instructions", sec.instructions);
                    instrEl.style.fontSize = `${vm.typography.instructionSize}px`;
                    secHeaderWrap.appendChild(instrEl);
                }

                flowEntries.push({
                    kind: "section_header",
                    node: secHeaderWrap,
                    sectionId: sec.section_id || "",
                    pageBreakBefore: Boolean(sec.page_break_before),
                });
            }

            const secQuestions = allQuestions.filter((q) => q.section_id === sec.section_id);
            secQuestions.forEach((q) => {
                if (q.question_id) renderedQIds.add(q.question_id);
                flowEntries.push({
                    kind: "question",
                    node: buildStudentQuestionCard(q, vm),
                    sectionId: sec.section_id || "",
                    pageBreakBefore: Boolean(q.page_break_before),
                });
            });
        });

        const ungrouped = allQuestions.filter((q) => !renderedQIds.has(q.question_id));
        if (ungrouped.length > 0) {
            const extraHeaderWrap = createEl("div", "paper-section-header");
            const extraHeading = createEl("div", "paper-section-heading");
            extraHeading.appendChild(createEl("h4", "", "Additional Questions"));
            extraHeaderWrap.appendChild(extraHeading);
            flowEntries.push({
                kind: "section_header",
                node: extraHeaderWrap,
                sectionId: "__ungrouped__",
                pageBreakBefore: false,
            });
            ungrouped.forEach((q) => {
                flowEntries.push({
                    kind: "question",
                    node: buildStudentQuestionCard(q, vm),
                    sectionId: "__ungrouped__",
                    pageBreakBefore: Boolean(q.page_break_before),
                });
            });
        }

        const rawTargetPages =
            options.targetA4Pages !== undefined
                ? options.targetA4Pages
                : paper.target_a4_pages;
        const parsedTargetPages =
            rawTargetPages !== null && rawTargetPages !== undefined && rawTargetPages !== ""
                ? Number(rawTargetPages)
                : null;

        paginateAndRenderA4Sheets(container, {
            paper,
            vm,
            sheetClasses,
            sheetStyle,
            page1TopNodes,
            flowEntries,
            targetA4Pages:
                Number.isInteger(parsedTargetPages) && parsedTargetPages >= 1 && parsedTargetPages <= 6
                    ? parsedTargetPages
                    : null,
        });
    }

    function buildStudentQuestionCard(q, vm) {
        const card = createEl("div", "question-card");
        card.style.marginBottom = `${vm.typography.paragraphSpacing}px`;

        const qFontPx = Math.round(vm.typography.questionSize * (vm.subjectOptions.isRtl ? vm.subjectOptions.urduFontScale : 1));
        card.style.fontSize = `${qFontPx}px`;

        const topRow = createEl("div", "question-top-row");
        const qLabel = formatQuestionNumber(q.question_number, vm.questionLayout.numberingStyle);
        const qText = createEl(
            "div",
            "question-title-text",
            `${qLabel}. ${q.question_text || ""}`
        );

        const badges = createEl("div", "question-meta-badges");
        if (q.question_type) {
            badges.appendChild(createEl("span", "q-pill", String(q.question_type).toUpperCase()));
        }
        if (vm.questionLayout.showMarks && q.marks !== undefined && q.marks !== null) {
            badges.appendChild(createEl("span", "q-pill", `${q.marks} Marks`));
        }
        if (q.difficulty_level) {
            badges.appendChild(createEl("span", "q-pill", q.difficulty_level));
        }

        topRow.append(qText, badges);
        card.appendChild(topRow);

        if (Array.isArray(q.options) && q.options.length > 0) {
            const optClass = `mcq-options-list layout-${vm.questionLayout.mcqLayout}`;
            const optList = createEl("ul", optClass);
            const letters = vm.subjectOptions.isRtl
                ? ["الف", "ب", "ج", "د", "ہ"]
                : ["A", "B", "C", "D", "E", "F"];
            q.options.forEach((opt, idx) => {
                const prefix = letters[idx] || String(idx + 1);
                const li = createEl("li", "", `(${prefix}) ${opt}`);
                optList.appendChild(li);
            });
            card.appendChild(optList);
        }

        if (Array.isArray(q.subquestions) && q.subquestions.length > 0) {
            const subList = createEl("ul", "subquestions-list");
            q.subquestions.forEach((sub) => {
                const marksPart =
                    vm.questionLayout.showMarks && sub.marks !== undefined && sub.marks !== null
                        ? ` [${sub.marks} Marks]`
                        : "";
                const li = createEl(
                    "li",
                    "",
                    `${sub.label || ""} ${sub.question_text || ""}${marksPart}`.trim()
                );
                subList.appendChild(li);
            });
            card.appendChild(subList);
        }

        const isSubjective = q.question_type && q.question_type !== "mcq";
        if (
            isSubjective &&
            (vm.questionLayout.answerLines ||
                vm.questionLayout.shortLayout === "lined" ||
                vm.questionLayout.longLayout === "lined")
        ) {
            const linesWrap = createEl("div", "answer-writing-lines");
            const count = vm.questionLayout.answerLineCount || 3;
            for (let i = 0; i < count; i += 1) {
                linesWrap.appendChild(createEl("div", "answer-writing-line"));
            }
            card.appendChild(linesWrap);
        }

        if (vm.subjectOptions.mathWorkingSpace && (q.question_type === "numerical" || q.question_type === "long")) {
            card.appendChild(createEl("div", "subject-helper-box", "Rough / Mathematical Working Space"));
        }
        if (vm.subjectOptions.scienceDiagramSpace && q.question_type === "long") {
            card.appendChild(createEl("div", "subject-helper-box", "Diagram / Labelled Sketch Placeholder"));
        }
        if (vm.subjectOptions.csCodeSupport && (q.question_type === "short" || q.question_type === "long")) {
            card.appendChild(createEl("div", "subject-helper-box", "Code Trace / Output Table Layout Enabled"));
        }

        // Student view explicitly never reads or renders any answer-key fields.
        return card;
    }

    function buildSamplePaperForTemplate(templateObj) {
        const subjCode = (templateObj && templateObj.subject_code) || "";
        const category = (templateObj && templateObj.category) || "";
        const isUrdu = subjCode === "URD" || category === "Urdu";
        const isMath = subjCode === "MATH" || category === "Mathematics";

        if (isUrdu) {
            return {
                examination_title: "نمونہ امتحان — اردو (جماعت نہم)",
                class_name: "Class 9",
                subject_name: "Urdu",
                curriculum: "PCTB",
                examination_pattern: (templateObj && templateObj.examination_pattern_name) || "School Examination",
                total_marks: 10,
                time_allowed_minutes: 45,
                sections: [
                    {
                        section_id: "SEC-A",
                        section_title: "حصہ معروضی",
                        instructions: "تمام سوالات کے جوابات دیں۔",
                        section_marks: 2,
                    },
                    {
                        section_id: "SEC-B",
                        section_title: "حصہ انشائیہ",
                        instructions: "مختصر اور واضح جواب تحریر کریں۔",
                        section_marks: 8,
                    },
                ],
                questions: [
                    {
                        question_id: "SMP1",
                        question_number: 1,
                        section_id: "SEC-A",
                        question_type: "mcq",
                        question_text: "اردو زبان کا پہلا صاحبِ دیوان شاعر کسے کہا جاتا ہے؟",
                        marks: 2,
                        options: ["قلی قطب شاہ", "ولی دکنی", "میر تقی میر", "غالب"],
                    },
                    {
                        question_id: "SMP2",
                        question_number: 2,
                        section_id: "SEC-B",
                        question_type: "short",
                        question_text: "نظم اور غزل میں بنیادی فرق تحریر کریں۔",
                        marks: 8,
                    },
                ],
            };
        }

        return {
            examination_title: isMath ? "Sample Mathematics Paper (Preview)" : "Sample Examination Paper (Preview)",
            class_name: (templateObj && templateObj.class_name) || "Class 9",
            subject_name: (templateObj && templateObj.subject_name) || "Mathematics",
            curriculum: "PCTB",
            examination_pattern: (templateObj && templateObj.examination_pattern_name) || "School Examination",
            total_marks: 10,
            time_allowed_minutes: 45,
            sections: [
                {
                    section_id: "SEC-A",
                    section_title: "Section A — Objective (Sample)",
                    instructions: "Attempt all sample multiple-choice items.",
                    section_marks: 2,
                },
                {
                    section_id: "SEC-B",
                    section_title: "Section B — Subjective / Problem Solving (Sample)",
                    instructions: "Show clear steps where applicable.",
                    section_marks: 8,
                },
            ],
            questions: [
                {
                    question_id: "SMP1",
                    question_number: 1,
                    section_id: "SEC-A",
                    question_type: "mcq",
                    question_text: "Which layout style is demonstrated in this section?",
                    marks: 2,
                    options: ["Sample Option A", "Sample Option B", "Sample Option C", "Sample Option D"],
                },
                {
                    question_id: "SMP2",
                    question_number: 2,
                    section_id: "SEC-B",
                    question_type: "long",
                    question_text: isMath
                        ? "Sample Matrix / Numerical demonstration problem for layout verification."
                        : "Sample extended-response demonstration question for typography and spacing review.",
                    marks: 8,
                },
            ],
        };
    }

    function renderTemplatePreviewSheet(templateObj, brandingObj, container) {
        const samplePaper = buildSamplePaperForTemplate(templateObj);
        applyTemplatePresentation(samplePaper, templateObj, brandingObj, null, container, {
            isSamplePreview: true,
        });
    }

    function renderAnswerKey(answerKey, paperTitle, container) {
        container.replaceChildren();
        const sheet = createEl("article", "paper-sheet");

        const header = createEl("header", "paper-header-block");
        header.appendChild(
            createEl("div", "paper-header-org", "Teacher Reference Only — Answer Key")
        );
        header.appendChild(
            createEl("h3", "paper-header-title", `${paperTitle || "Examination"} — Answer Key`)
        );
        sheet.appendChild(header);

        if (!Array.isArray(answerKey) || answerKey.length === 0) {
            const empty = createEl(
                "div",
                "state-box empty-state",
                "No answer key entries were returned by the backend for this examination."
            );
            sheet.appendChild(empty);
            container.appendChild(sheet);
            return;
        }

        const list = createEl("div", "answer-key-list");
        answerKey.forEach((entry) => {
            const item = createEl("div", "answer-key-item");
            const row = createEl("div", "question-top-row");
            row.appendChild(
                createEl(
                    "strong",
                    "",
                    `Q${entry.question_number ?? "?"} (${entry.question_id || "-"})`
                )
            );
            const badges = createEl("div", "question-meta-badges");
            if (entry.section_id) badges.appendChild(createEl("span", "q-pill", entry.section_id));
            if (entry.question_type) {
                badges.appendChild(createEl("span", "q-pill", String(entry.question_type).toUpperCase()));
            }
            if (entry.marks !== undefined && entry.marks !== null) {
                badges.appendChild(createEl("span", "q-pill", `${entry.marks} Marks`));
            }
            row.appendChild(badges);
            item.appendChild(row);

            if (entry.correct_answer) {
                const ansP = createEl("p", "", `Answer: ${entry.correct_answer}`);
                ansP.style.margin = "8px 0 0";
                item.appendChild(ansP);
            }

            if (Array.isArray(entry.subquestion_answers) && entry.subquestion_answers.length > 0) {
                const subUl = createEl("ul", "subquestions-list");
                entry.subquestion_answers.forEach((sa) => {
                    subUl.appendChild(
                        createEl(
                            "li",
                            "",
                            `${sa.label || ""} [${sa.marks ?? "-"} Marks]: ${sa.correct_answer || ""}`.trim()
                        )
                    );
                });
                item.appendChild(subUl);
            }

            list.appendChild(item);
        });

        sheet.appendChild(list);
        container.appendChild(sheet);
    }

    function renderComplianceAndDiagnostics(data, templateObj, elements) {
        const complianceEl = elements.complianceBanner;
        complianceEl.replaceChildren();
        const status = data.syllabus_status;
        const genMode = data.generation_mode;
        const isCompliant = data.is_officially_syllabus_compliant;

        if (status === "syllabus_verified" && genMode === "syllabus_only") {
            complianceEl.className = "alert alert-warn";
            complianceEl.textContent =
                "Syllabus Verified (Syllabus-Only Mode): Questions were generated solely from indexed Official Syllabus content without textbook detail.";
            complianceEl.hidden = false;
        } else if (status === "syllabus_verified") {
            complianceEl.className = "alert alert-success";
            complianceEl.textContent =
                "Syllabus Verified (Syllabus + Textbook): Official syllabus topics validated and grounded with active textbook content.";
            complianceEl.hidden = false;
        } else if (status === "missing_syllabus_supplementary_only" || isCompliant === false) {
            complianceEl.className = "alert alert-warn";
            complianceEl.textContent =
                "UNVERIFIED SYLLABUS COMPLIANCE (Testing Mode): No official syllabus was available; textbook/supplementary content was used without official syllabus validation.";
            complianceEl.hidden = false;
        } else {
            complianceEl.className = "alert";
            complianceEl.textContent = `Syllabus Status: ${status || "Not retrieved"}`;
            complianceEl.hidden = false;
        }

        const diagEl = elements.diagnosticsBox;
        diagEl.replaceChildren();
        const warnings = Array.isArray(data.warnings) ? data.warnings : [];
        const conflicts = Array.isArray(data.conflicts) ? data.conflicts : [];
        if (warnings.length === 0 && conflicts.length === 0) {
            diagEl.hidden = true;
        } else {
            diagEl.className = "card";
            if (warnings.length > 0) {
                diagEl.appendChild(createEl("strong", "", "Generation Warnings"));
                const ul = createEl("ul", "status-detail-list");
                warnings.forEach((w) => ul.appendChild(createEl("li", "", w)));
                diagEl.appendChild(ul);
            }
            if (conflicts.length > 0) {
                const cTitle = createEl("strong", "", "Detected Scope / Syllabus Conflicts");
                cTitle.style.display = "block";
                cTitle.style.marginTop = warnings.length > 0 ? "10px" : "0";
                diagEl.appendChild(cTitle);
                const cUl = createEl("ul", "status-detail-list");
                conflicts.forEach((c) => {
                    const desc = typeof c === "string" ? c : `${c.type || "conflict"}: ${c.detail || JSON.stringify(c)}`;
                    cUl.appendChild(createEl("li", "", desc));
                });
                diagEl.appendChild(cUl);
            }
            diagEl.hidden = false;
        }

        const summaryEl = elements.blueprintSummaryBox;
        summaryEl.replaceChildren();
        const bp = data.blueprint || {};
        const meta = data.generation_meta || {};
        summaryEl.className = "card";
        summaryEl.appendChild(createEl("h3", "", "Blueprint & Template Presentation Summary"));

        const activeTplLabel = templateObj
            ? `${templateObj.name} (v${templateObj.version_number ?? templateObj.current_version ?? 1})`
            : "Default Unstyled Layout";

        const grid = createEl("dl", "detail-grid");
        grid.style.marginTop = "12px";
        const pairs = [
            ["Selected Template", activeTplLabel],
            ["Source Mode", bp.source_mode || "-"],
            ["Printed Marks", bp.total_printed_marks !== undefined ? String(bp.total_printed_marks) : "-"],
            ["Attempted Total Marks", bp.total_marks !== undefined ? String(bp.total_marks) : "-"],
            [
                "Questions (Attempt / Printed)",
                bp.total_questions_to_attempt !== undefined
                    ? `${bp.total_questions_to_attempt} / ${bp.total_printed_questions}`
                    : "-",
            ],
            ["Chapter Validation", bp.chapter_validation_status || "-"],
            ["LLM Provider / Model", `${meta.provider || "-"} (${meta.model || "-"})`],
            ["Attempts / Retries", `${meta.attempts ?? "-"} / ${meta.retry_count ?? "-"}`],
        ];
        pairs.forEach(([k, v]) => {
            const item = createEl("div", "detail-item");
            item.append(createEl("dt", "", k), createEl("dd", "", v));
            grid.appendChild(item);
        });
        summaryEl.appendChild(grid);
        summaryEl.hidden = false;

        if (elements.tokenUsageBox) {
            renderTokenUsageSection(data, elements.tokenUsageBox);
        }

        const attrEl = elements.sourceAttributionBox;
        attrEl.replaceChildren();
        const sources = Array.isArray(data.source_attribution) ? data.source_attribution : [];
        if (sources.length === 0) {
            attrEl.hidden = true;
        } else {
            const details = createEl("details", "diagnostics-details");
            details.appendChild(
                createEl("summary", "", `Source Attribution (${sources.length} retrieved chunks)`)
            );
            const ul = createEl("ul", "attribution-list");
            sources.forEach((src) => {
                const sim =
                    src.cosine_similarity !== undefined && src.cosine_similarity !== null
                        ? ` · similarity ${src.cosine_similarity}`
                        : "";
                const chap = src.chapter ? ` · ${src.chapter}` : "";
                const text = `${src.filename || "Unknown"} [${src.document_role || "-"} / ${src.document_type || "-"}]${chap} (chunk: ${src.chunk_id || "-"}${sim})`;
                ul.appendChild(createEl("li", "", text));
            });
            details.appendChild(ul);
            attrEl.appendChild(details);
            attrEl.hidden = false;
        }
    }

    function formatTokenValue(value, unavailableText = "Unavailable") {
        if (value === null || value === undefined || value === "") {
            return unavailableText;
        }
        const num = Number(value);
        return Number.isFinite(num) ? num.toLocaleString() : String(value);
    }

    function renderTokenUsageSection(data, container) {
        if (!container) return;
        container.replaceChildren();

        const tok = (data && data.token_usage && typeof data.token_usage === "object") ? data.token_usage : {};
        const meta = (data && data.generation_meta && typeof data.generation_meta === "object") ? data.generation_meta : {};
        const est = (tok.estimated && typeof tok.estimated === "object") ? tok.estimated : {};
        const act = (tok.actual && typeof tok.actual === "object") ? tok.actual : {};
        const metaUsage = (meta.usage && typeof meta.usage === "object") ? meta.usage : {};

        const actualIn = act.input_tokens !== undefined ? act.input_tokens : metaUsage.prompt_tokens;
        const actualOut = act.output_tokens !== undefined ? act.output_tokens : metaUsage.completion_tokens;
        const actualThink = act.thinking_tokens !== undefined ? act.thinking_tokens : metaUsage.thoughts_tokens;
        const actualTotal = act.total_tokens !== undefined ? act.total_tokens : metaUsage.total_tokens;
        const usageAvailable =
            act.usage_available !== undefined
                ? Boolean(act.usage_available)
                : [actualIn, actualOut, actualThink, actualTotal].some((v) => v !== null && v !== undefined);

        const apiCalls = tok.total_api_calls ?? meta.attempts;
        const repairCount = tok.repair_attempts ?? meta.retry_count;
        const genStatus = tok.final_status || meta.validation_status || "unknown";
        const genId = tok.generation_id || data.generation_id || meta.generation_id || "-";

        container.className = "card no-print";
        container.appendChild(createEl("h3", "", "Token Usage & Budget Summary"));
        container.appendChild(
            createEl(
                "p",
                "card-subtitle",
                `Generation ID: ${genId} · Estimated values are computed pre-flight; actual counts reflect provider-reported telemetry (${usageAvailable ? "Reported" : "Unavailable"}).`
            )
        );

        const grid = createEl("dl", "detail-grid");
        grid.style.marginTop = "12px";
        const pairs = [
            ["Generation Status", String(genStatus)],
            ["Provider Telemetry Status", usageAvailable ? "Reported by Provider" : "Unavailable from Provider"],
            ["Estimated Input Tokens (Pre-flight)", formatTokenValue(est.input_tokens, "Not Estimated")],
            [
                "Estimated Output / Reserved Limit",
                est.output_tokens !== null && est.output_tokens !== undefined
                    ? `${formatTokenValue(est.output_tokens)} (limit: ${formatTokenValue(est.allocated_output_tokens, "-")})`
                    : "Not Estimated",
            ],
            ["Actual Input Tokens (Provider)", formatTokenValue(actualIn)],
            ["Actual Output Tokens (Provider)", formatTokenValue(actualOut)],
            ["Thinking Tokens (Provider)", formatTokenValue(actualThink, "Not Reported")],
            ["Provider-Reported Total Tokens", formatTokenValue(actualTotal)],
            ["Total API Calls", formatTokenValue(apiCalls, "-")],
            ["Repair Attempts", formatTokenValue(repairCount, "-")],
        ];
        pairs.forEach(([k, v]) => {
            const item = createEl("div", "detail-item");
            item.append(createEl("dt", "", k), createEl("dd", "", v));
            grid.appendChild(item);
        });
        container.appendChild(grid);

        if (tok.strategy_recommendation) {
            const strat = createEl("p", "field-hint", `Budget Strategy Note: ${tok.strategy_recommendation}`);
            strat.style.marginTop = "10px";
            container.appendChild(strat);
        }

        const reqs = Array.isArray(tok.requests) ? tok.requests : [];
        if (reqs.length > 0) {
            const details = createEl("details", "diagnostics-details");
            details.style.marginTop = "12px";
            details.appendChild(
                createEl("summary", "", `Per-Stage API Call Breakdown (${reqs.length} call(s))`)
            );
            const ul = createEl("ul", "attribution-list");
            reqs.forEach((r) => {
                const line = `#${r.call_sequence ?? "?"} [${r.stage || "other"} · attempt ${r.attempt_number ?? 1}] `
                    + `status=${r.request_status || "-"} · finish=${r.finish_reason || "-"} · `
                    + `in=${formatTokenValue(r.prompt_tokens)} · out=${formatTokenValue(r.candidates_tokens)} · `
                    + `think=${formatTokenValue(r.thoughts_tokens, "N/A")} · total=${formatTokenValue(r.total_tokens)}`;
                ul.appendChild(createEl("li", "", line));
            });
            details.appendChild(ul);
            container.appendChild(details);
        }

        container.hidden = false;
    }

    function setActivePaperTab(mode, elements, hasAnswerKey) {
        if (mode === "answer_key" && hasAnswerKey) {
            elements.studentPaperContainer.hidden = true;
            elements.answerKeyContainer.hidden = false;
            elements.tabStudentPaper.classList.remove("is-active");
            elements.tabAnswerKey.classList.add("is-active");
        } else {
            elements.studentPaperContainer.hidden = false;
            elements.answerKeyContainer.hidden = true;
            elements.tabStudentPaper.classList.add("is-active");
            elements.tabAnswerKey.classList.remove("is-active");
        }
    }

    function renderGeneratedExamResult(apiResponse, elements, options = {}) {
        const data = (apiResponse && apiResponse.data) || {};
        const paper = data.paper || {};
        const blueprint = data.blueprint || null;
        const answerKey = Array.isArray(data.answer_key) ? data.answer_key : [];
        const hasAnswerKey = answerKey.length > 0;
        const activeTemplate = options.template || data.selected_template || null;
        const activeBranding = options.branding || null;

        renderComplianceAndDiagnostics(data, activeTemplate, elements);
        applyTemplatePresentation(
            paper,
            activeTemplate,
            activeBranding,
            blueprint,
            elements.studentPaperContainer,
            {
                subjectConfig: data.subject_config || null,
                targetA4Pages:
                    options.targetA4Pages !== undefined
                        ? options.targetA4Pages
                        : data.target_a4_pages,
            }
        );
        renderAnswerKey(answerKey, paper.examination_title, elements.answerKeyContainer);

        elements.tabAnswerKey.disabled = !hasAnswerKey;
        elements.tabAnswerKey.textContent = hasAnswerKey
            ? `Answer Key (${answerKey.length})`
            : "Answer Key (Not Returned)";
        elements.printAnswerKeyBtn.disabled = !hasAnswerKey;

        setActivePaperTab("student", elements, hasAnswerKey);
        elements.outputSection.hidden = false;
        return { hasAnswerKey };
    }

    window.ExamCraftPaperViewer = {
        DEFAULT_SECTION_MARKS,
        computeBlueprintMarksPreview,
        applyTemplatePresentation,
        renderAnswerKey,
        renderTemplatePreviewSheet,
        renderComplianceAndDiagnostics,
        renderTokenUsageSection,
        renderGeneratedExamResult,
        setActivePaperTab,
    };
})();
