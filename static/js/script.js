// Global variables
const AUTH_KEY = 'sql_access_token';
let currentUser = null;

function authJsonHeaders() {
    const h = { 'Content-Type': 'application/json' };
    const t = localStorage.getItem(AUTH_KEY);
    if (t) {
        h['Authorization'] = 'Bearer ' + t;
    }
    return h;
}

async function authFetch(url, options = {}) {
    const opts = { ...options, headers: { ...(options.headers || {}) } };
    const isForm = options.body instanceof FormData;
    if (!isForm) {
        opts.headers['Content-Type'] = opts.headers['Content-Type'] || 'application/json';
    }
    const t = localStorage.getItem(AUTH_KEY);
    console.log('authFetch:', url, 'hasToken:', !!t);
    if (t) {
        opts.headers['Authorization'] = 'Bearer ' + t;
    }
    const res = await fetch(url, opts);
    if (res.status === 401 && localStorage.getItem(AUTH_KEY)) {
        console.log('Token invalid, clearing');
        localStorage.removeItem(AUTH_KEY);
        currentUser = null;
        showAuthView();
    }
    return res;
}

function showAuthView() {
    const modal = document.getElementById('loginModal');
    if (modal) modal.style.display = 'block';
    refreshAuthStatus();
}

function hideAuthView() {
    const modal = document.getElementById('loginModal');
    if (modal) modal.style.display = 'none';
}

function showAppView() {
    hideAuthView();
    // Dashboard is already shown
}

function showAdminRegisterModal() {
    const modal = document.getElementById('adminRegisterModal');
    if (modal) modal.style.display = 'block';
}

async function refreshAuthStatus() {
    try {
        const r = await fetch('/api/auth/status');
        const d = await r.json();
        const regFirst = document.getElementById('registerFirstBtn');
        const hint = document.getElementById('authHint');
        if (regFirst && hint) {
            if (!d.has_users) {
                regFirst.style.display = '';
                hint.textContent =
                    'No accounts yet. Create the first administrator account, or sign in if an admin was created from the server environment.';
            } else {
                regFirst.style.display = 'none';
                hint.textContent = 'Sign in with your username and password.';
            }
        }
    } catch (_) {
        /* ignore */
    }
}

async function enterAppFromSession() {
    console.log('enterAppFromSession: checking /api/auth/me');
    const res = await authFetch('/api/auth/me', { method: 'GET' });
    const data = await res.json();
    if (!data.success) {
        console.log('enterAppFromSession: failed, showing auth view');
        showAuthView();
        return;
    }
    currentUser = data.user;
    console.log('enterAppFromSession: success, user:', currentUser.username);
    const badge = document.getElementById('userBadge');
    if (badge) {
        badge.textContent = `${currentUser.username} (${currentUser.role})`;
    }
    const adminPanel = document.getElementById('adminMenu');
    if (adminPanel) {
        adminPanel.style.display = ['superadmin', 'admin'].includes(currentUser.role) ? '' : 'none';
    }
    showAppView();
    checkSQLFeatureStatus();
}

async function initAuth() {
    await refreshAuthStatus();
    if (localStorage.getItem(AUTH_KEY)) {
        await enterAppFromSession();
    } else {
        showAuthView();
    }
}

// Helper Functions
function showStatus(element, message, type) {
    element.textContent = message;
    element.className = 'status-message show ' + type;
}

// ============= SQL QUERY FUNCTIONALITY =============

const sqlQueryInput = document.getElementById('sqlQueryInput');
const sqlQueryBtn = document.getElementById('sqlQueryBtn');
const sqlQueryStatus = document.getElementById('sqlQueryStatus');
const sqlResultsSection = document.getElementById('sqlResultsSection');
const sqlCodeContainer = document.getElementById('sqlCodeContainer');
const sqlExplanationContainer = document.getElementById('sqlExplanationContainer');
const sqlTableContainer = document.getElementById('sqlTableContainer');
const sqlResultsInfo = document.getElementById('sqlResultsInfo');
const viewSchemaBtn = document.getElementById('viewSchemaBtn');
const schemaContainer = document.getElementById('schemaContainer');
const schemaContent = document.getElementById('schemaContent');
const sqlFeatureStatus = document.getElementById('sqlFeatureStatus');

// Check SQL Feature Status
async function checkSQLFeatureStatus() {
    const canRunSQL = currentUser && (
        currentUser.permissions?.includes('query:run') ||
        ['superadmin', 'admin', 'analyst'].includes(currentUser.role)
    );
    if (!canRunSQL) {
        if (sqlFeatureStatus) {
            showStatus(sqlFeatureStatus, '⚠️ SQL queries require admin or analyst role.', 'error');
        }
        if (sqlQueryBtn) sqlQueryBtn.disabled = true;
        if (viewSchemaBtn) viewSchemaBtn.disabled = true;
        return;
    }
    try {
        const response = await authFetch('/database-schema', { method: 'GET' });
        const data = await response.json();

        if (data.success) {
            showStatus(sqlFeatureStatus, '✓ SQL Query feature is enabled and ready!', 'success');
            if (sqlQueryBtn) sqlQueryBtn.disabled = false;
            if (viewSchemaBtn) viewSchemaBtn.disabled = false;
        } else {
            showStatus(sqlFeatureStatus, '⚠️ SQL Query feature is not enabled. Please configure PostgreSQL in .env file.', 'error');
            if (sqlQueryBtn) sqlQueryBtn.disabled = true;
            if (viewSchemaBtn) viewSchemaBtn.disabled = true;
        }
    } catch (error) {
        showStatus(sqlFeatureStatus, '⚠️ SQL Query feature is not available.', 'error');
        if (sqlQueryBtn) sqlQueryBtn.disabled = true;
        if (viewSchemaBtn) viewSchemaBtn.disabled = true;
    }
}

// SQL Query Event Listeners
if (sqlQueryBtn) {
    sqlQueryBtn.addEventListener('click', askSQLQuery);
}

if (viewSchemaBtn) {
    viewSchemaBtn.addEventListener('click', viewDatabaseSchema);
}

if (sqlQueryInput) {
    sqlQueryInput.addEventListener('keypress', (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            if (!sqlQueryBtn.disabled) {
                askSQLQuery();
            }
        }
    });
}

// Ask SQL Query
async function askSQLQuery() {
    const question = sqlQueryInput.value.trim();
    if (!question) {
        showStatus(sqlQueryStatus, 'Please enter a question', 'error');
        return;
    }

    sqlQueryBtn.disabled = true;
    sqlQueryBtn.innerHTML = '<span class="spinner"></span> Generating SQL...';
    showStatus(sqlQueryStatus, 'Generating SQL query...', 'loading');
    sqlResultsSection.style.display = 'none';

    try {
        const response = await authFetch('/sql-query', {
            method: 'POST',
            body: JSON.stringify({ question })
        });

        const data = await response.json();

        if (data.success) {
            showStatus(sqlQueryStatus, `✓ Query executed in ${data.execution_time}s`, 'success');
            displaySQLResults(data);
        } else {
            showStatus(sqlQueryStatus, `✗ Error: ${data.error}`, 'error');
            if (data.sql) {
                sqlCodeContainer.textContent = data.sql;
                if (data.explanation) {
                    sqlExplanationContainer.textContent = data.explanation;
                }
                sqlResultsSection.style.display = 'block';
            }
        }
    } catch (error) {
        showStatus(sqlQueryStatus, `✗ Error: ${error.message}`, 'error');
    } finally {
        sqlQueryBtn.disabled = false;
        sqlQueryBtn.textContent = 'Ask Database';
    }
}

// Display SQL Results
function displaySQLResults(data) {
    sqlCodeContainer.textContent = data.sql;
    sqlExplanationContainer.textContent = data.explanation;

    const hasMore = data.has_more ? ` (showing first ${data.max_rows})` : '';
    sqlResultsInfo.textContent = `${data.row_count} row(s) returned${hasMore} • Execution time: ${data.execution_time}s`;

    if (data.results && data.results.length > 0) {
        const table = createResultsTable(data.results, data.columns);
        sqlTableContainer.innerHTML = table;
    } else {
        sqlTableContainer.innerHTML = '<p class="no-results">No results found</p>';
    }

    sqlResultsSection.style.display = 'block';
    sqlResultsSection.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

// Create Results Table
function createResultsTable(rows, columns) {
    if (!rows || rows.length === 0) {
        return '<p class="no-results">No results found</p>';
    }

    let html = '<table class="results-table"><thead><tr>';
    columns.forEach(col => {
        html += `<th>${col}</th>`;
    });
    html += '</tr></thead><tbody>';

    rows.forEach(row => {
        html += '<tr>';
        columns.forEach(col => {
            const value = row[col];
            const displayValue = value === null ? '<em>NULL</em>' : value;
            html += `<td>${displayValue}</td>`;
        });
        html += '</tr>';
    });

    html += '</tbody></table>';
    return html;
}

// View Database Schema
async function viewDatabaseSchema() {
    viewSchemaBtn.disabled = true;
    viewSchemaBtn.textContent = 'Loading...';

    try {
        const response = await authFetch('/database-schema', { method: 'GET' });
        const data = await response.json();

        if (data.success) {
            schemaContent.textContent = data.description;
            schemaContainer.style.display = 'block';
            viewSchemaBtn.textContent = 'Hide Schema';

            viewSchemaBtn.onclick = () => {
                if (schemaContainer.style.display === 'none') {
                    schemaContainer.style.display = 'block';
                    viewSchemaBtn.textContent = 'Hide Schema';
                } else {
                    schemaContainer.style.display = 'none';
                    viewSchemaBtn.textContent = 'View Schema';
                }
            };
        } else {
            alert(`Error: ${data.error}`);
        }
    } catch (error) {
        alert(`Error: ${error.message}`);
    } finally {
        viewSchemaBtn.disabled = false;
    }
}

// Copy SQL to Clipboard
function copySQLToClipboard() {
    const sql = sqlCodeContainer.textContent;
    navigator.clipboard.writeText(sql).then(() => {
        const btn = event.target;
        const originalText = btn.textContent;
        btn.textContent = '✓ Copied!';
        btn.classList.add('success');
        setTimeout(() => {
            btn.textContent = originalText;
            btn.classList.remove('success');
        }, 2000);
    }).catch(() => {
        alert('Failed to copy SQL to clipboard');
    });
}

// ============= AUTH UI =============

const loginBtn = document.getElementById('loginBtn');
const registerFirstBtn = document.getElementById('registerFirstBtn');
const logoutBtn = document.getElementById('logoutBtn');
const registerUserBtn = document.getElementById('registerUserBtn');

if (loginBtn) {
    loginBtn.addEventListener('click', async () => {
        const username = document.getElementById('loginUsername').value.trim();
        const password = document.getElementById('loginPassword').value;
        const authStatus = document.getElementById('authStatus');
        const authForm = document.getElementById('authForm');
        const authLoading = document.getElementById('authLoading');
        if (!username || !password) {
            showStatus(authStatus, 'Enter username and password', 'error');
            return;
        }
        // Show loading
        if (authForm) authForm.style.display = 'none';
        if (authLoading) authLoading.style.display = 'block';
        loginBtn.disabled = true;
        try {
            const res = await fetch('/api/auth/login', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ username, password }),
            });
            const data = await res.json();
            if (data.success && data.access_token) {
                console.log('Login successful, setting token');
                localStorage.setItem(AUTH_KEY, data.access_token);
                currentUser = data.user;
                showStatus(authStatus, 'Signed in', 'success');
                hideAuthView();
                await enterAppFromSession();
            } else {
                showStatus(authStatus, data.error || 'Login failed', 'error');
            }
        } catch (e) {
            showStatus(authStatus, e.message || 'Login failed', 'error');
        } finally {
            // Hide loading
            if (authForm) authForm.style.display = 'block';
            if (authLoading) authLoading.style.display = 'none';
            loginBtn.disabled = false;
        }
    });
}

if (registerFirstBtn) {
    registerFirstBtn.addEventListener('click', async () => {
        const username = document.getElementById('loginUsername').value.trim();
        const password = document.getElementById('loginPassword').value;
        const authStatus = document.getElementById('authStatus');
        if (!username || !password) {
            showStatus(authStatus, 'Enter username and password for the new admin', 'error');
            return;
        }
        try {
            const res = await fetch('/api/auth/register', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ username, password }),
            });
            const data = await res.json();
            if (data.success) {
                showStatus(authStatus, 'Account created. You can log in now.', 'success');
                await refreshAuthStatus();
            } else {
                showStatus(authStatus, data.error || 'Registration failed', 'error');
            }
        } catch (e) {
            showStatus(authStatus, e.message || 'Registration failed', 'error');
        }
    });
}

if (registerUserBtn) {
    registerUserBtn.addEventListener('click', async () => {
        const username = document.getElementById('regUsername').value.trim();
        const password = document.getElementById('regPassword').value;
        const role = document.getElementById('regRole').value;
        const registerStatus = document.getElementById('registerStatus');
        if (!username || !password) {
            showStatus(registerStatus, 'Username and password required', 'error');
            return;
        }
        try {
            const res = await authFetch('/api/auth/register', {
                method: 'POST',
                body: JSON.stringify({ username, password, role }),
            });
            const data = await res.json();
            if (data.success) {
                showStatus(registerStatus, `Created user ${username} (${data.role})`, 'success');
                document.getElementById('regUsername').value = '';
                document.getElementById('regPassword').value = '';
            } else {
                showStatus(registerStatus, data.error || 'Failed', 'error');
            }
        } catch (e) {
            showStatus(registerStatus, e.message || 'Failed', 'error');
        }
    });
}

if (logoutBtn) {
    logoutBtn.addEventListener('click', async () => {
        try {
            await authFetch('/api/auth/logout', { method: 'POST' });
        } catch (_) {
            /* ignore logout failures */
        }
        localStorage.removeItem(AUTH_KEY);
        currentUser = null;
        showAuthView();
        window.location.reload();
    });
}

// Modal close functionality
document.addEventListener('DOMContentLoaded', () => {
    const modals = document.querySelectorAll('.modal');
    modals.forEach(modal => {
        const closeBtn = modal.querySelector('.modal-close');
        if (closeBtn) {
            closeBtn.addEventListener('click', () => {
                modal.style.display = 'none';
            });
        }
        modal.addEventListener('click', (e) => {
            if (e.target === modal) {
                modal.style.display = 'none';
            }
        });
    });
});

initAuth();
