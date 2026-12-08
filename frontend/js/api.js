/**
 * Backend API Client for Flask app (app.py).
 * Direct access without login/JWT.
 */

window.BackendApi = (function () {
    function normalizeBaseUrl(url) {
        const fallback =
            window.location && window.location.origin && window.location.origin.startsWith('http')
                ? window.location.origin
                : 'http://localhost:5000';
        return (url || fallback).trim().replace(/\/+$/, '');
    }

    async function fetchHealth(baseUrl) {
        const res = await fetch(`${normalizeBaseUrl(baseUrl)}/api/health`, { method: 'GET' });
        const data = await res.json().catch(() => ({}));
        if (!res.ok || !data.success) {
            throw new Error(data.error || `Backend health check failed (HTTP ${res.status})`);
        }
        return data;
    }

    async function fetchModels(baseUrl) {
        const res = await fetch(`${normalizeBaseUrl(baseUrl)}/api/models`, { method: 'GET' });
        const data = await res.json().catch(() => ({}));
        if (!res.ok || !data.success) {
            throw new Error(data.error || `Failed to load models (HTTP ${res.status})`);
        }
        return data;
    }

    async function fetchQuestions(baseUrl) {
        const res = await fetch(`${normalizeBaseUrl(baseUrl)}/api/questions`, { method: 'GET' });
        const data = await res.json().catch(() => ({}));
        if (!res.ok || !data.success) {
            throw new Error(data.error || `Failed to load questions (HTTP ${res.status})`);
        }
        return data.questions || [];
    }

    async function runSqlQuery(baseUrl, question, model) {
        const t0 = performance.now();
        const body = { question };
        if (model) body.model = model;
        const res = await fetch(`${normalizeBaseUrl(baseUrl)}/sql-query`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
        });
        const elapsed = (performance.now() - t0) / 1000;
        const data = await res.json().catch(() => ({}));

        return {
            httpStatus: res.status,
            clientLatencySeconds: Number(elapsed.toFixed(3)),
            ...data,
        };
    }

    async function runEvaluatorEndpoint(baseUrl, payload) {
        const res = await fetch(`${normalizeBaseUrl(baseUrl)}/api/evaluate`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok || !data.success) {
            throw new Error(data.error || `Evaluator endpoint failed (HTTP ${res.status})`);
        }
        return data;
    }

    return {
        fetchHealth,
        fetchModels,
        fetchQuestions,
        runSqlQuery,
        runEvaluatorEndpoint,
    };
})();
