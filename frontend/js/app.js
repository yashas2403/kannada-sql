/**
 * Main UI Controller for Cross-Lingual NL->SQL Workbench
 */

(function () {
    const BACKEND_URL_KEY = 'nl2sql_backend_url';
    const INDIC_TOKEN_STORAGE = 'nl2sql_indictrans2_token';
    const INDIC_ENDPOINT_STORAGE = 'nl2sql_indictrans2_endpoint';
    const INDIC_PROVIDER_STORAGE = 'nl2sql_indictrans2_provider';

    const SAMPLE_QUESTIONS = [
        {
            id: 'Q001',
            domain: 'Film (questions.json)',
            difficulty: 'easy',
            english: 'How many films are there for each rating?',
            kanglish: 'Prati rating ge eshtu films ive count madi',
            kannada: 'ಪ್ರತಿ ರೇಟಿಂಗ್‌ಗೆ ಎಷ್ಟು ಚಲನಚಿತ್ರಗಳಿವೆ?',
            gold_sql:
                'SELECT f.rating, COUNT(*) AS film_count FROM film f GROUP BY f.rating ORDER BY film_count DESC LIMIT 20;',
        },
        {
            id: 'Q007',
            domain: 'Customer (questions.json)',
            difficulty: 'medium',
            english: 'Show the first name, last name, and total payment amount of the top 10 customers',
            kanglish: 'Total payment amount prakaara top 10 customers first name, last name mattu total amount show madi',
            kannada: 'ಒಟ್ಟು ಪಾವತಿ ಮೊತ್ತದ ಪ್ರಕಾರ ಟಾಪ್ 10 ಗ್ರಾಹಕರ ಮೊದಲ ಹೆಸರು, ಕೊನೆಯ ಹೆಸರು ಮತ್ತು ಒಟ್ಟು ಮೊತ್ತವನ್ನು ತೋರಿಸಿ',
            gold_sql:
                'SELECT c.first_name, c.last_name, SUM(p.amount) AS total_paid FROM customer c JOIN payment p ON c.customer_id = p.customer_id GROUP BY c.customer_id, c.first_name, c.last_name ORDER BY total_paid DESC LIMIT 10;',
        },
    ];

    const state = {
        mode: 'llm', // 'translator' | 'llm'
        questions: [...SAMPLE_QUESTIONS],
        lastResults: null,
        batchRunning: false,
        batchStopRequested: false,
        batchRecords: [],
    };

    const LANG_META = {
        english: { label: 'English', tag: 'EN', tagClass: 'en' },
        kanglish: { label: 'Kanglish', tag: 'KG', tagClass: 'kg' },
        kannada: { label: 'Kannada (ಕನ್ನಡ)', tag: 'KN', tagClass: 'kn' },
    };

    // DOM Elements
    const el = {};

    document.addEventListener('DOMContentLoaded', init);

    function cacheElements() {
        const ids = [
            'backendUrlInput', 'backendStatusBadge',
            'modeTranslatorBtn', 'modeLlmBtn', 'translatorConfigPanel', 'llmConfigPanel',
            'indicProviderSelect', 'indicEndpointGroup', 'indicEndpointInput',
            'indicHfModelGroup', 'indicHfModelSelect', 'indicApiTokenInput',
            'toggleApiKeyBtn', 'testTranslateBtn',
            'sourceLangSelect', 'kanglishHandlingSelect', 'translatorActionSelect', 'translatorApiStatus',
            'llmModelSelect', 'llmRouteSelect', 'evalJsonFileInput', 'showContractBtn',
            'presetQuestionSelect', 'prevQuestionBtn', 'nextQuestionBtn', 'questionsJsonInput',
            'inputEnglish', 'inputKanglish', 'inputKannada', 'goldSqlInput',
            'runAllBtn', 'runDatasetBtn', 'stopDatasetBtn', 'compareManualBtn', 'clearAllBtn', 'globalRunStatus',
            'batchResultsSection', 'batchProgressText', 'batchOverallBadge', 'batchSummaryCards', 'batchResultsBody',
            'summarySection', 'consistencyBadge', 'accuracySummaryCards', 'resultsSection',
            'importedBenchmarkSection', 'importedBenchmarkContent', 'closeImportedBtn',
            'contractModal', 'contractBackdrop', 'closeContractModalBtn',
            'manualCompareModal', 'manualBackdrop', 'closeManualModalBtn', 'cancelManualBtn',
            'manualEnglishSql', 'manualKanglishSql', 'manualKannadaSql', 'applyManualCompareBtn',
        ];
        for (const id of ids) {
            el[id] = document.getElementById(id);
        }
    }

    async function init() {
        cacheElements();
        restorePersistedSettings();
        setMode(state.mode);
        populatePresetSelect();
        bindEvents();
        await checkBackendAndLoadQuestions();
    }

    function restorePersistedSettings() {
        const defaultUrl =
            window.location && window.location.origin && window.location.origin.startsWith('http')
                ? window.location.origin
                : 'http://localhost:5000';
        const savedUrl = localStorage.getItem(BACKEND_URL_KEY);
        el.backendUrlInput.value = savedUrl || defaultUrl;

        const savedProvider = localStorage.getItem(INDIC_PROVIDER_STORAGE);
        if (savedProvider && ['ollama', 'indictrans2', 'local', 'huggingface'].includes(savedProvider)) {
            el.indicProviderSelect.value = savedProvider;
        }

        const savedEndpoint = localStorage.getItem(INDIC_ENDPOINT_STORAGE);
        el.indicEndpointInput.value =
            savedEndpoint && savedEndpoint !== 'http://localhost:8000/translate'
                ? savedEndpoint
                : `${el.backendUrlInput.value.replace(/\/+$/, '')}/translate`;

        const savedToken = sessionStorage.getItem(INDIC_TOKEN_STORAGE);
        if (savedToken) el.indicApiTokenInput.value = savedToken;

        syncIndicProviderUI();
    }

    function syncIndicProviderUI() {
        const isHf = el.indicProviderSelect.value === 'huggingface';
        el.indicEndpointGroup.style.display = isHf ? 'none' : 'flex';
        el.indicHfModelGroup.style.display = isHf ? 'flex' : 'none';
    }

    function populatePresetSelect() {
        el.presetQuestionSelect.innerHTML = '<option value="">-- Load Sample Question --</option>';
        state.questions.forEach((q, idx) => {
            const opt = document.createElement('option');
            opt.value = String(idx);
            opt.textContent = `[${q.id || idx + 1}] (${q.domain || 'General'}) ${q.english.slice(0, 52)}...`;
            el.presetQuestionSelect.appendChild(opt);
        });
    }

    function bindEvents() {
        // Mode buttons
        el.modeTranslatorBtn.addEventListener('click', () => setMode('translator'));
        el.modeLlmBtn.addEventListener('click', () => setMode('llm'));

        // Persist backend URL & IndicTrans2 settings
        el.backendUrlInput.addEventListener('change', () => {
            localStorage.setItem(BACKEND_URL_KEY, el.backendUrlInput.value.trim());
        });
        el.indicProviderSelect.addEventListener('change', () => {
            localStorage.setItem(INDIC_PROVIDER_STORAGE, el.indicProviderSelect.value);
            syncIndicProviderUI();
        });
        el.indicEndpointInput.addEventListener('change', () => {
            localStorage.setItem(INDIC_ENDPOINT_STORAGE, el.indicEndpointInput.value.trim());
        });
        el.indicApiTokenInput.addEventListener('input', () => {
            sessionStorage.setItem(INDIC_TOKEN_STORAGE, el.indicApiTokenInput.value.trim());
        });

        // Show/Hide API token
        el.toggleApiKeyBtn.addEventListener('click', () => {
            const isPwd = el.indicApiTokenInput.type === 'password';
            el.indicApiTokenInput.type = isPwd ? 'text' : 'password';
            el.toggleApiKeyBtn.innerHTML = isPwd
                ? '<i class="fas fa-eye-slash"></i>'
                : '<i class="fas fa-eye"></i>';
        });

        // Test IndicTrans2 API
        el.testTranslateBtn.addEventListener('click', handleTestTranslateApi);

        // Preset question & JSON upload
        el.presetQuestionSelect.addEventListener('change', handleSelectPreset);
        el.prevQuestionBtn.addEventListener('click', () => stepQuestion(-1));
        el.nextQuestionBtn.addEventListener('click', () => stepQuestion(1));
        el.questionsJsonInput.addEventListener('change', handleQuestionsJsonUpload);
        el.evalJsonFileInput.addEventListener('change', handleEvalJsonUpload);
        el.closeImportedBtn.addEventListener('click', () => {
            el.importedBenchmarkSection.style.display = 'none';
        });

        // Run & Clear
        el.runAllBtn.addEventListener('click', () => runEvaluation(['english', 'kanglish', 'kannada']));
        el.runDatasetBtn.addEventListener('click', runEntireDataset);
        el.stopDatasetBtn.addEventListener('click', () => {
            state.batchStopRequested = true;
            setGlobalStatus('Stopping after current question...', '');
        });
        document.querySelectorAll('.btn-mini-run').forEach((btn) => {
            btn.addEventListener('click', () => {
                const lang = btn.getAttribute('data-lang');
                runEvaluation([lang]);
            });
        });
        el.clearAllBtn.addEventListener('click', clearAllFields);

        // Contract modal
        el.showContractBtn.addEventListener('click', () => openModal(el.contractModal));
        el.closeContractModalBtn.addEventListener('click', () => closeModal(el.contractModal));
        el.contractBackdrop.addEventListener('click', () => closeModal(el.contractModal));

        // Offline manual compare modal
        el.compareManualBtn.addEventListener('click', () => openModal(el.manualCompareModal));
        el.closeManualModalBtn.addEventListener('click', () => closeModal(el.manualCompareModal));
        el.cancelManualBtn.addEventListener('click', () => closeModal(el.manualCompareModal));
        el.manualBackdrop.addEventListener('click', () => closeModal(el.manualCompareModal));
        el.applyManualCompareBtn.addEventListener('click', handleManualCompare);
    }

    function setMode(mode) {
        state.mode = mode;
        const isTranslator = mode === 'translator';
        el.modeTranslatorBtn.classList.toggle('active', isTranslator);
        el.modeLlmBtn.classList.toggle('active', !isTranslator);
        el.modeTranslatorBtn.setAttribute('aria-selected', String(isTranslator));
        el.modeLlmBtn.setAttribute('aria-selected', String(!isTranslator));
        el.translatorConfigPanel.style.display = isTranslator ? 'block' : 'none';
        el.llmConfigPanel.style.display = isTranslator ? 'none' : 'block';
    }

    async function checkBackendAndLoadQuestions() {
        try {
            const health = await BackendApi.fetchHealth(el.backendUrlInput.value);
            if (el.backendStatusBadge) {
                el.backendStatusBadge.className = health.sql_enabled ? 'status-pill online' : 'status-pill offline';
                el.backendStatusBadge.innerHTML = health.sql_enabled
                    ? `<i class="fas fa-circle"></i> Connected (${escapeHtml(health.database || 'DB')})`
                    : '<i class="fas fa-circle"></i> SQL Disabled';
            }
            const qs = await BackendApi.fetchQuestions(el.backendUrlInput.value);
            if (Array.isArray(qs) && qs.length > 0) {
                state.questions = qs;
                populatePresetSelect();
                el.presetQuestionSelect.value = '0';
                handleSelectPreset();
            }
        } catch (_) {
            if (el.backendStatusBadge) {
                el.backendStatusBadge.className = 'status-pill offline';
                el.backendStatusBadge.innerHTML = '<i class="fas fa-circle"></i> Backend Offline';
            }
        }
    }

    function getIndicTrans2Config() {
        return {
            provider: el.indicProviderSelect.value,
            endpointUrl: el.indicEndpointInput.value.trim(),
            hfModel: el.indicHfModelSelect.value,
            apiToken: el.indicApiTokenInput.value.trim(),
            srcLang: el.sourceLangSelect.value,
            tgtLang: 'eng_Latn',
        };
    }
    async function handleTestTranslateApi() {
        el.translatorApiStatus.textContent = 'Testing IndicTrans2...';
        el.translatorApiStatus.className = 'inline-status';
        try {
            const res = await IndicTrans2Client.testConnection(getIndicTrans2Config());
            el.translatorApiStatus.textContent = `Connected ("ನಮಸ್ಕಾರ" → "${res.translatedText}")`;
            el.translatorApiStatus.className = 'inline-status ok';
        } catch (err) {
            el.translatorApiStatus.textContent = `Error: ${err.message}`;
            el.translatorApiStatus.className = 'inline-status err';
        }
    }

    function handleSelectPreset() {
        const idx = el.presetQuestionSelect.value;
        if (idx === '') return;
        const q = state.questions[Number(idx)];
        if (!q) return;
        el.inputEnglish.value = q.english || '';
        el.inputKanglish.value = q.kanglish || '';
        el.inputKannada.value = q.kannada || '';
        el.goldSqlInput.value = q.gold_sql || '';
        setGlobalStatus(`Loaded question ${q.id || Number(idx) + 1}`, 'success');
    }

    function handleQuestionsJsonUpload(e) {
        const file = e.target.files?.[0];
        if (!file) return;
        const reader = new FileReader();
        reader.onload = () => {
            try {
                const parsed = JSON.parse(String(reader.result));
                if (!Array.isArray(parsed)) {
                    throw new Error('questions.json must be a JSON array.');
                }
                state.questions = parsed;
                populatePresetSelect();
                if (parsed.length > 0) {
                    el.presetQuestionSelect.value = '0';
                    handleSelectPreset();
                }
                setGlobalStatus(`Imported ${parsed.length} questions from ${file.name}`, 'success');
            } catch (err) {
                setGlobalStatus(`Invalid JSON: ${err.message}`, 'error');
            }
        };
        reader.readAsText(file);
    }

    function handleEvalJsonUpload(e) {
        const file = e.target.files?.[0];
        if (!file) return;
        const reader = new FileReader();
        reader.onload = () => {
            try {
                const data = JSON.parse(String(reader.result));
                renderImportedBenchmark(data, file.name);
            } catch (err) {
                setGlobalStatus(`Invalid benchmark JSON: ${err.message}`, 'error');
            }
        };
        reader.readAsText(file);
    }

    function renderImportedBenchmark(data, filename) {
        el.importedBenchmarkSection.style.display = 'block';
        let html = `<p class="muted" style="margin-bottom:0.8rem;">Loaded file: <strong>${escapeHtml(filename)}</strong></p>`;

        // Case 1: summary.json shape (by_model_language)
        if (data.by_model_language) {
            html += `<div class="db-rows-box"><table class="db-table">
                <thead>
                    <tr>
                        <th>Model</th><th>Language</th><th>Questions</th>
                        <th>Valid SQL</th><th>Exact Match</th><th>Partial Match</th>
                        <th>Exec Accuracy</th><th>Avg Latency (s)</th>
                    </tr>
                </thead><tbody>`;
            for (const [model, langs] of Object.entries(data.by_model_language)) {
                for (const [lang, m] of Object.entries(langs)) {
                    html += `<tr>
                        <td><code>${escapeHtml(model)}</code></td>
                        <td>${escapeHtml(lang)}</td>
                        <td>${m.total_questions ?? '-'}</td>
                        <td>${pct(m.valid_sql_rate)}</td>
                        <td>${pct(m.exact_match_rate)}</td>
                        <td>${pct(m.partial_match_avg)}</td>
                        <td><strong>${pct(m.execution_accuracy)}</strong></td>
                        <td>${m.avg_latency_s ?? '-'}</td>
                    </tr>`;
                }
            }
            html += '</tbody></table></div>';
        } else if (Array.isArray(data)) {
            // Case 2: evaluation.json array
            html += `<div class="db-rows-box"><table class="db-table">
                <thead>
                    <tr>
                        <th>Q-ID</th><th>Model</th><th>Language</th>
                        <th>Valid SQL</th><th>Exact Match</th><th>Partial Match</th>
                        <th>Exec Match</th><th>Latency (s)</th>
                    </tr>
                </thead><tbody>`;
            data.slice(0, 100).forEach((row) => {
                html += `<tr>
                    <td>${escapeHtml(row.question_id || '')}</td>
                    <td><code>${escapeHtml(row.model_tag || row.model_name || '')}</code></td>
                    <td>${escapeHtml(row.language || '')}</td>
                    <td>${boolBadge(row.is_valid_sql)}</td>
                    <td>${boolBadge(row.exact_match)}</td>
                    <td>${row.partial_match != null ? `${Math.round(row.partial_match * 100)}%` : '-'}</td>
                    <td>${row.execution_match === null || row.execution_match === undefined ? 'N/A' : boolBadge(row.execution_match)}</td>
                    <td>${row.latency_seconds ?? '-'}</td>
                </tr>`;
            });
            html += '</tbody></table></div>';
        } else {
            html += `<pre class="code-preview">${escapeHtml(JSON.stringify(data, null, 2))}</pre>`;
        }

        el.importedBenchmarkContent.innerHTML = html;
        el.importedBenchmarkSection.scrollIntoView({ behavior: 'smooth' });
    }

    function stepQuestion(delta) {
        if (!state.questions.length) return;
        const current = el.presetQuestionSelect.value === '' ? -1 : Number(el.presetQuestionSelect.value);
        const nextIdx = (current + delta + state.questions.length) % state.questions.length;
        el.presetQuestionSelect.value = String(nextIdx);
        handleSelectPreset();
    }

    async function evaluateQuestion(inputs, goldSql, activeLangs) {
        const perLangResults = {};
        if (state.mode === 'llm' && el.llmRouteSelect.value === 'evaluator_endpoint') {
            const payload = {
                model: el.llmModelSelect.value,
                gold_sql: goldSql,
                questions: activeLangs.reduce((acc, l) => {
                    acc[l] = inputs[l];
                    return acc;
                }, {}),
            };
            const resp = await BackendApi.runEvaluatorEndpoint(
                el.backendUrlInput.value,
                payload
            );
            for (const lang of activeLangs) {
                const r = resp.results?.[lang] || {};
                const evaluation = SqlEvaluator.evaluatePair(r.generated_sql || '', goldSql, {
                    is_valid_sql: r.is_valid_sql,
                    execution_match: r.execution_match,
                });
                perLangResults[lang] = {
                    lang,
                    originalQuestion: inputs[lang],
                    translatedText: null,
                    generatedSql: r.generated_sql || '',
                    explanation: r.explanation || '',
                    rows: r.rows || [],
                    columns: r.columns || [],
                    rowCount: r.row_count ?? (r.rows ? r.rows.length : 0),
                    latencySeconds: r.latency_seconds ?? 0,
                    error: r.error || null,
                    evaluation,
                };
            }
        } else {
            for (const lang of activeLangs) {
                perLangResults[lang] = await processSingleLanguage(lang, inputs[lang], goldSql);
            }
        }
        return perLangResults;
    }

    async function runEvaluation(languages) {
        const inputs = {
            english: el.inputEnglish.value.trim(),
            kanglish: el.inputKanglish.value.trim(),
            kannada: el.inputKannada.value.trim(),
        };
        const goldSql = el.goldSqlInput.value.trim();

        const activeLangs = languages.filter((lang) => Boolean(inputs[lang]));
        if (activeLangs.length === 0) {
            setGlobalStatus('Please enter at least one question before running.', 'error');
            return;
        }

        el.runAllBtn.disabled = true;
        el.runDatasetBtn.disabled = true;
        setGlobalStatus(
            state.mode === 'translator'
                ? 'Running IndicTrans2 + Backend NL→SQL...'
                : 'Running LLM evaluation...',
            ''
        );

        try {
            const perLangResults = await evaluateQuestion(inputs, goldSql, activeLangs);
            state.lastResults = perLangResults;
            renderResults(perLangResults, goldSql);
            setGlobalStatus('Evaluation & SQL comparison completed.', 'success');
        } catch (err) {
            setGlobalStatus(err.message, 'error');
        } finally {
            el.runAllBtn.disabled = false;
            el.runDatasetBtn.disabled = false;
        }
    }

    async function runEntireDataset() {
        if (!state.questions.length || state.batchRunning) return;

        state.batchRunning = true;
        state.batchStopRequested = false;
        state.batchRecords = [];
        el.runAllBtn.disabled = true;
        el.runDatasetBtn.disabled = true;
        el.stopDatasetBtn.style.display = 'inline-flex';
        el.batchResultsSection.style.display = 'block';
        el.batchResultsBody.innerHTML = '';
        el.batchSummaryCards.innerHTML = '';
        el.batchResultsSection.scrollIntoView({ behavior: 'smooth', block: 'start' });

        const langs = ['english', 'kanglish', 'kannada'];
        const total = state.questions.length;

        try {
            for (let i = 0; i < total; i++) {
                if (state.batchStopRequested) break;
                const q = state.questions[i];
                el.presetQuestionSelect.value = String(i);
                handleSelectPreset();

                el.batchProgressText.textContent = `Running ${i + 1} / ${total}: ${q.id || `Q${i + 1}`} — ${q.english.slice(0, 60)}`;
                setGlobalStatus(`Running dataset question ${i + 1}/${total} (${q.id || i + 1})...`, '');

                const inputs = {
                    english: (q.english || '').trim(),
                    kanglish: (q.kanglish || '').trim(),
                    kannada: (q.kannada || '').trim(),
                };
                const goldSql = (q.gold_sql || '').trim();
                const activeLangs = langs.filter((l) => Boolean(inputs[l]));

                let perLangResults = {};
                try {
                    perLangResults = await evaluateQuestion(inputs, goldSql, activeLangs);
                } catch (err) {
                    for (const l of activeLangs) {
                        perLangResults[l] = {
                            lang: l,
                            originalQuestion: inputs[l],
                            translatedText: null,
                            generatedSql: '',
                            explanation: '',
                            rows: [],
                            columns: [],
                            rowCount: 0,
                            latencySeconds: 0,
                            error: err.message,
                            evaluation: SqlEvaluator.evaluatePair('', goldSql),
                        };
                    }
                }

                state.batchRecords.push({ index: i, question: q, results: perLangResults });
                renderBatchSummary(state.batchRecords, total);
                renderResults(perLangResults, goldSql, { autoScroll: false });
            }

            const doneCount = state.batchRecords.length;
            const statusMsg = state.batchStopRequested
                ? `Stopped after ${doneCount} / ${total} questions.`
                : `Completed all ${doneCount} / ${total} questions!`;
            el.batchProgressText.textContent = statusMsg;
            setGlobalStatus(statusMsg, 'success');
        } finally {
            state.batchRunning = false;
            el.runAllBtn.disabled = false;
            el.runDatasetBtn.disabled = false;
            el.stopDatasetBtn.style.display = 'none';
        }
    }

    function formatBatchCell(res) {
        if (!res) return '<span class="badge badge-neutral">-</span>';
        const ev = res.evaluation;
        if (ev.executionMatch === true) {
            return `<span class="badge badge-success">✓ Match (${res.latencySeconds}s)</span>`;
        }
        if (ev.executionMatch === false) {
            return `<span class="badge badge-danger">${ev.isValidSql ? '✗ Diff' : '✗ Invalid'} (${res.latencySeconds}s)</span>`;
        }
        return `<span class="badge badge-warning">${ev.accuracyPercent}% (${res.latencySeconds}s)</span>`;
    }

    function renderBatchSummary(records, total) {
        const langs = ['english', 'kanglish', 'kannada'];
        let totalRuns = 0;
        let totalExecMatch = 0;

        el.batchSummaryCards.innerHTML = langs
            .map((lang) => {
                const meta = LANG_META[lang];
                let count = 0;
                let validCount = 0;
                let execHits = 0;
                let execTotal = 0;
                let latSum = 0;

                records.forEach((rec) => {
                    const r = rec.results[lang];
                    if (!r) return;
                    count += 1;
                    totalRuns += 1;
                    if (r.evaluation.isValidSql) validCount += 1;
                    if (typeof r.evaluation.executionMatch === 'boolean') {
                        execTotal += 1;
                        if (r.evaluation.executionMatch) {
                            execHits += 1;
                            totalExecMatch += 1;
                        }
                    }
                    latSum += Number(r.latencySeconds || 0);
                });

                const acc = execTotal > 0 ? Math.round((execHits / execTotal) * 100) : 0;
                const validPct = count > 0 ? Math.round((validCount / count) * 100) : 0;
                const avgLat = count > 0 ? (latSum / count).toFixed(2) : '0.00';
                const tier = acc >= 70 ? 'high' : acc >= 40 ? 'mid' : 'low';

                return `
                <div class="summary-card">
                    <div class="summary-card-top">
                        <span class="lang-tag ${meta.tagClass}">${meta.tag} • ${meta.label}</span>
                        <span class="summary-score">${execTotal > 0 ? `${acc}%` : 'N/A'}</span>
                    </div>
                    <div class="progress-track">
                        <div class="progress-fill ${tier}" style="width:${acc}%"></div>
                    </div>
                    <div class="summary-metrics-row">
                        <div class="summary-metric">
                            <span>Exec Match</span>
                            <strong>${execHits}/${execTotal}</strong>
                        </div>
                        <div class="summary-metric">
                            <span>Valid SQL</span>
                            <strong>${validPct}%</strong>
                        </div>
                        <div class="summary-metric">
                            <span>Avg Lat</span>
                            <strong>${avgLat}s</strong>
                        </div>
                    </div>
                </div>`;
            })
            .join('');

        const overallPct = totalRuns > 0 ? Math.round((totalExecMatch / totalRuns) * 100) : 0;
        el.batchOverallBadge.textContent = `${records.length}/${total} Questions • Overall Exec Accuracy: ${overallPct}%`;

        el.batchResultsBody.innerHTML = records
            .map(
                (rec, idx) => `
                <tr>
                    <td><strong>${escapeHtml(rec.question.id || `Q${idx + 1}`)}</strong></td>
                    <td>${escapeHtml(rec.question.domain || '-')}</td>
                    <td>${escapeHtml(rec.question.difficulty || '-')}</td>
                    <td>${formatBatchCell(rec.results.english)}</td>
                    <td>${formatBatchCell(rec.results.kanglish)}</td>
                    <td>${formatBatchCell(rec.results.kannada)}</td>
                    <td><button type="button" class="btn btn-outline btn-sm btn-inspect-batch" data-rec-idx="${idx}">Inspect</button></td>
                </tr>`
            )
            .join('');

        el.batchResultsBody.querySelectorAll('.btn-inspect-batch').forEach((btn) => {
            btn.addEventListener('click', () => {
                const rec = state.batchRecords[Number(btn.getAttribute('data-rec-idx'))];
                if (!rec) return;
                el.presetQuestionSelect.value = String(rec.index);
                handleSelectPreset();
                renderResults(rec.results, (rec.question.gold_sql || '').trim());
            });
        });
    }

    async function processSingleLanguage(lang, questionText, goldSql) {
        let queryTextForSql = questionText;
        let translatedText = null;
        let detectedSource = null;

        // Step 1: If IndicTrans2 mode, translate Kannada (and optionally Kanglish) via IndicTrans2
        const shouldTranslate =
            state.mode === 'translator' &&
            (lang === 'kannada' ||
                (lang === 'kanglish' && el.kanglishHandlingSelect.value === 'translate_via_indic'));

        if (shouldTranslate) {
            try {
                const cfg = getIndicTrans2Config();
                const tr = await IndicTrans2Client.translateText({
                    ...cfg,
                    text: questionText,
                });
                translatedText = tr.translatedText;
                detectedSource = `${tr.srcLang} (${tr.provider})`;
                queryTextForSql = translatedText;
            } catch (err) {
                return {
                    lang,
                    originalQuestion: questionText,
                    translatedText: null,
                    detectedSource: null,
                    generatedSql: '',
                    explanation: '',
                    rows: [],
                    columns: [],
                    rowCount: 0,
                    latencySeconds: 0,
                    error: `IndicTrans2 error: ${err.message}`,
                    evaluation: SqlEvaluator.evaluatePair('', goldSql),
                };
            }
        }

        if (state.mode === 'translator' && el.translatorActionSelect.value === 'translate_only') {
            return {
                lang,
                originalQuestion: questionText,
                translatedText,
                detectedSource,
                generatedSql: '',
                explanation: shouldTranslate
                    ? 'Translate-only mode selected (SQL generation skipped).'
                    : `${LANG_META[lang].label} skipped translation in translate-only mode.`,
                rows: [],
                columns: [],
                rowCount: 0,
                latencySeconds: 0,
                error: null,
                evaluation: SqlEvaluator.evaluatePair('', goldSql),
            };
        }

        // Step 2: Evaluate via Backend /api/evaluate (generates SQL, runs PostgreSQL, compares against gold_sql)
        try {
            const resp = await BackendApi.runEvaluatorEndpoint(el.backendUrlInput.value, {
                model: el.llmModelSelect.value,
                gold_sql: goldSql,
                questions: { [lang]: queryTextForSql },
            });
            const r = resp.results?.[lang] || {};
            const generatedSql = r.generated_sql || '';
            const evaluation = SqlEvaluator.evaluatePair(generatedSql, goldSql, {
                is_valid_sql: r.is_valid_sql,
                execution_match: r.execution_match,
            });

            return {
                lang,
                originalQuestion: questionText,
                translatedText,
                detectedSource,
                generatedSql,
                explanation: r.explanation || '',
                rows: r.rows || [],
                columns: r.columns || [],
                rowCount: r.row_count ?? (r.rows ? r.rows.length : 0),
                latencySeconds: r.latency_seconds ?? 0,
                error: r.error || null,
                evaluation,
            };
        } catch (err) {
            return {
                lang,
                originalQuestion: questionText,
                translatedText,
                detectedSource,
                generatedSql: '',
                explanation: '',
                rows: [],
                columns: [],
                rowCount: 0,
                latencySeconds: 0,
                error: err.message,
                evaluation: SqlEvaluator.evaluatePair('', goldSql),
            };
        }
    }

    function handleManualCompare() {
        const goldSql = el.goldSqlInput.value.trim();
        const manualMap = {
            english: el.manualEnglishSql.value.trim(),
            kanglish: el.manualKanglishSql.value.trim(),
            kannada: el.manualKannadaSql.value.trim(),
        };

        const results = {};
        for (const [lang, genSql] of Object.entries(manualMap)) {
            if (!genSql) continue;
            results[lang] = {
                lang,
                originalQuestion: document.getElementById(`input${capitalize(lang)}`).value.trim() || `(Manual ${lang} SQL)`,
                translatedText: null,
                generatedSql: genSql,
                explanation: 'Evaluated offline via client-side evaluator.py mirror.',
                rows: [],
                columns: [],
                rowCount: 0,
                latencySeconds: 0,
                error: null,
                evaluation: SqlEvaluator.evaluatePair(genSql, goldSql),
            };
        }

        if (Object.keys(results).length === 0) {
            setGlobalStatus('Enter at least one generated SQL in the manual compare modal.', 'error');
            return;
        }

        closeModal(el.manualCompareModal);
        renderResults(results, goldSql);
        setGlobalStatus('Offline SQL comparison complete.', 'success');
    }

    function renderResults(resultsMap, goldSql, { autoScroll = true } = {}) {
        const langs = Object.keys(resultsMap);
        if (langs.length === 0) return;

        el.summarySection.style.display = 'block';
        el.resultsSection.style.display = 'flex';

        // Compute cross-lingual consistency (do generated SQLs match English's normalised SQL?)
        const normSqls = langs
            .map((l) => SqlEvaluator.normaliseSql(resultsMap[l].generatedSql))
            .filter(Boolean);
        const allConsistent = normSqls.length > 1 && new Set(normSqls).size === 1;
        el.consistencyBadge.textContent =
            normSqls.length <= 1
                ? 'Single-Language Run'
                : allConsistent
                  ? 'Cross-Lingual SQL: 100% Consistent'
                  : `Cross-Lingual Variance: ${new Set(normSqls).size} distinct queries`;

        // Render Summary Cards
        el.accuracySummaryCards.innerHTML = langs
            .map((lang) => {
                const item = resultsMap[lang];
                const ev = item.evaluation;
                const meta = LANG_META[lang];
                const score = ev.hasGold ? ev.accuracyPercent : ev.isValidSql ? 100 : 0;
                const tier = score >= 80 ? 'high' : score >= 50 ? 'mid' : 'low';

                return `
                <div class="summary-card">
                    <div class="summary-card-top">
                        <span class="lang-tag ${meta.tagClass}">${meta.tag} • ${meta.label}</span>
                        <span class="summary-score">${ev.hasGold ? `${score}%` : item.error ? 'ERR' : 'N/A'}</span>
                    </div>
                    <div class="progress-track">
                        <div class="progress-fill ${tier}" style="width:${score}%"></div>
                    </div>
                    <div class="summary-metrics-row">
                        <div class="summary-metric">
                            <span>Exact Match</span>
                            <strong>${ev.hasGold ? (ev.exactMatch ? 'Yes' : 'No') : '-'}</strong>
                        </div>
                        <div class="summary-metric">
                            <span>Table Match</span>
                            <strong>${ev.hasGold ? `${Math.round(ev.partialMatch * 100)}%` : '-'}</strong>
                        </div>
                        <div class="summary-metric">
                            <span>Latency</span>
                            <strong>${item.latencySeconds}s</strong>
                        </div>
                    </div>
                </div>`;
            })
            .join('');

        // Render Per-Language Comparison Cards
        el.resultsSection.innerHTML = langs
            .map((lang) => renderSingleResultCard(resultsMap[lang], goldSql))
            .join('');

        // Bind copy buttons
        el.resultsSection.querySelectorAll('.btn-copy-sql').forEach((btn) => {
            btn.addEventListener('click', () => {
                const code = btn.getAttribute('data-sql') || '';
                navigator.clipboard?.writeText(code);
                const prev = btn.textContent;
                btn.textContent = 'Copied!';
                setTimeout(() => {
                    btn.textContent = prev;
                }, 1500);
            });
        });

        if (autoScroll) {
            el.summarySection.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }
    }

    function renderSingleResultCard(item, goldSql) {
        const meta = LANG_META[item.lang];
        const ev = item.evaluation;

        const validityBadge = ev.isValidSql
            ? '<span class="badge badge-success"><i class="fas fa-shield-alt"></i> Valid SELECT</span>'
            : `<span class="badge badge-danger"><i class="fas fa-exclamation-triangle"></i> ${escapeHtml(ev.validationReason)}</span>`;

        let accuracyBadge = '<span class="badge badge-neutral">No Gold SQL Provided</span>';
        if (ev.hasGold) {
            if (ev.exactMatch) {
                accuracyBadge = '<span class="badge badge-success"><i class="fas fa-check-double"></i> Exact Match (100%)</span>';
            } else if (ev.executionMatch === true) {
                accuracyBadge = '<span class="badge badge-success"><i class="fas fa-check"></i> Execution Match (100%)</span>';
            } else if (ev.accuracyPercent >= 70) {
                accuracyBadge = `<span class="badge badge-warning">Partial Match (${ev.accuracyPercent}%)</span>`;
            } else {
                accuracyBadge = `<span class="badge badge-danger">Low Match (${ev.accuracyPercent}%)</span>`;
            }
        }

        const translatedHtml = item.translatedText
            ? `<div class="translated-banner">
                    <i class="fas fa-language"></i>
                    <span><strong>Translated (${escapeHtml(item.detectedSource || 'kan_Knda')} → eng_Latn):</strong> ${escapeHtml(item.translatedText)}</span>
               </div>`
            : '';

        const errorHtml = item.error
            ? `<div class="translated-banner" style="background:var(--danger-soft);border-color:#fca5a5;color:var(--danger);">
                    <i class="fas fa-times-circle"></i>
                    <span><strong>Backend / Execution Note:</strong> ${escapeHtml(item.error)}</span>
               </div>`
            : '';

        const tableChipsHtml = ev.hasGold
            ? `<div class="diff-details">
                    <strong>Evaluator Metrics:</strong>
                    <span>PG Exec Match: <strong>${ev.executionMatch === null ? 'N/A' : ev.executionMatch ? 'Yes' : 'No'}</strong></span>
                    <span>Exact: <strong>${ev.exactMatch ? '100%' : '0%'}</strong></span>
                    <span>Partial (Tables): <strong>${Math.round(ev.partialMatch * 100)}%</strong></span>
                    <span>Clauses: <strong>${Math.round(ev.clauseScore * 100)}%</strong></span>
                    <span>Token Jaccard: <strong>${Math.round(ev.tokenSimilarity * 100)}%</strong></span>
                    <div class="diff-chip-list">
                        ${ev.matchedTables.map((t) => `<span class="chip matched">✓ ${escapeHtml(t)}</span>`).join('')}
                        ${ev.missingTables.map((t) => `<span class="chip missing">- ${escapeHtml(t)}</span>`).join('')}
                        ${ev.extraTables.map((t) => `<span class="chip extra">+ ${escapeHtml(t)}</span>`).join('')}
                    </div>
               </div>`
            : '';

        const rowsHtml = renderDbRowsTable(item.rows, item.columns, item.rowCount);

        return `
        <article class="result-lang-card">
            <div class="result-card-header">
                <div class="result-title-group">
                    <span class="lang-tag ${meta.tagClass}">${meta.tag}</span>
                    <strong>${meta.label}</strong>
                    <span class="muted" style="margin:0;">"${escapeHtml(item.originalQuestion)}"</span>
                </div>
                <div class="result-title-group">
                    ${validityBadge}
                    ${accuracyBadge}
                    <span class="badge badge-neutral">${item.latencySeconds}s</span>
                </div>
            </div>

            ${translatedHtml}
            ${errorHtml}

            <div class="sql-compare-grid">
                <div class="sql-pane">
                    <div class="sql-pane-header">
                        <span>Generated SQL (${meta.label})</span>
                        <button type="button" class="btn-copy-sql" data-sql="${escapeAttr(item.generatedSql)}">Copy</button>
                    </div>
                    <pre><code>${escapeHtml(item.generatedSql || '-- No SQL generated --')}</code></pre>
                </div>
                <div class="sql-pane">
                    <div class="sql-pane-header">
                        <span>Reference / Gold SQL (DB Ground Truth)</span>
                        <button type="button" class="btn-copy-sql" data-sql="${escapeAttr(goldSql)}">Copy</button>
                    </div>
                    <pre><code>${escapeHtml(goldSql || '-- No Reference SQL provided --')}</code></pre>
                </div>
            </div>

            ${tableChipsHtml}
            ${item.explanation ? `<p class="muted" style="margin-bottom:0.5rem;"><strong>Explanation:</strong> ${escapeHtml(item.explanation)}</p>` : ''}
            ${rowsHtml}
        </article>`;
    }

    function renderDbRowsTable(rows, columns, rowCount) {
        if (!Array.isArray(rows) || rows.length === 0) return '';
        const cols = columns && columns.length ? columns : Object.keys(rows[0]);
        const preview = rows.slice(0, 10);

        return `
        <div class="db-rows-box">
            <p class="muted" style="margin-bottom:0.4rem;">
                <i class="fas fa-table"></i> Live PostgreSQL Result (${rowCount} row(s)${rows.length > 10 ? ', showing first 10' : ''})
            </p>
            <table class="db-table">
                <thead>
                    <tr>${cols.map((c) => `<th>${escapeHtml(c)}</th>`).join('')}</tr>
                </thead>
                <tbody>
                    ${preview
                        .map(
                            (r) =>
                                `<tr>${cols
                                    .map((c) => `<td>${r[c] === null ? '<em>NULL</em>' : escapeHtml(String(r[c]))}</td>`)
                                    .join('')}</tr>`
                        )
                        .join('')}
                </tbody>
            </table>
        </div>`;
    }

    function clearAllFields() {
        el.inputEnglish.value = '';
        el.inputKanglish.value = '';
        el.inputKannada.value = '';
        el.goldSqlInput.value = '';
        el.presetQuestionSelect.value = '';
        el.summarySection.style.display = 'none';
        el.resultsSection.style.display = 'none';
        setGlobalStatus('', '');
    }

    function openModal(modal) {
        modal.style.display = 'flex';
    }

    function closeModal(modal) {
        modal.style.display = 'none';
    }

    function setGlobalStatus(msg, type) {
        el.globalRunStatus.textContent = msg;
        el.globalRunStatus.className = `global-status ${type || ''}`.trim();
    }

    function pct(val) {
        if (val === null || val === undefined) return '-';
        return `${Math.round(val * 100)}%`;
    }

    function boolBadge(val) {
        return val
            ? '<span class="badge badge-success">Yes</span>'
            : '<span class="badge badge-danger">No</span>';
    }

    function capitalize(s) {
        return s.charAt(0).toUpperCase() + s.slice(1);
    }

    function escapeHtml(str) {
        return String(str)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function escapeAttr(str) {
        return escapeHtml(str);
    }
})();
