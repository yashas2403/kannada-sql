/**
 * Backend API Client for Flask app (app.py) + Future evaluator.py Hook.
 * Matches existing routes in app.py without requiring backend modifications.
 */

window.BackendApi = (function () {
    function normalizeBaseUrl(url) {
        return (url || 'http://localhost:5000').trim().replace(/\/+$/, '');
    }

    function authHeaders(token) {
        const headers = { 'Content-Type': 'application/json' };
        if (token) {
            headers['Authorization'] = `Bearer ${token}`;
        }
        return headers;
    }

    async function login(baseUrl, { tenantSlug = '_platform', username, password }) {
        const res = await fetch(`${normalizeBaseUrl(baseUrl)}/api/auth/login`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                tenant_slug: tenantSlug || '_platform',
                username,
                password,
            }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok || !data.success) {
            throw new Error(data.error || `Login failed (HTTP ${res.status})`);
        }
        return data;
    }

    async function fetchMe(baseUrl, token) {
        const res = await fetch(`${normalizeBaseUrl(baseUrl)}/api/auth/me`, {
            method: 'GET',
            headers: authHeaders(token),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok || !data.success) {
            throw new Error(data.error || `Session invalid (HTTP ${res.status})`);
        }
        return data;
    }

    async function runSqlQuery(baseUrl, token, question) {
        const t0 = performance.now();
        const res = await fetch(`${normalizeBaseUrl(baseUrl)}/sql-query`, {
            method: 'POST',
            headers: authHeaders(token),
            body: JSON.stringify({ question }),
        });
        const elapsed = (performance.now() - t0) / 1000;
        const data = await res.json().catch(() => ({}));

        if (res.status === 401 || res.status === 403) {
            throw new Error(data.error || `Unauthorized (HTTP ${res.status}). Sign in first.`);
        }

        return {
            httpStatus: res.status,
            clientLatencySeconds: Number(elapsed.toFixed(3)),
            ...data,
        };
    }

    /**
     * Future hook for when POST /api/evaluate is added to app.py
     * delegating directly to packages/benchmark/evaluator.py.
     */
    async function runEvaluatorEndpoint(baseUrl, token, payload) {
        const res = await fetch(`${normalizeBaseUrl(baseUrl)}/api/evaluate`, {
            method: 'POST',
            headers: authHeaders(token),
            body: JSON.stringify(payload),
        });
        if (res.status === 404) {
            throw new Error(
                'Backend /api/evaluate route is not enabled yet (HTTP 404). Use "Live /sql-query + Client Evaluator" or add /api/evaluate to app.py.'
            );
        }
        const data = await res.json().catch(() => ({}));
        if (!res.ok || !data.success) {
            throw new Error(data.error || `Evaluator endpoint failed (HTTP ${res.status})`);
        }
        return data;
    }

    return {
        login,
        fetchMe,
        runSqlQuery,
        runEvaluatorEndpoint,
    };
})();
