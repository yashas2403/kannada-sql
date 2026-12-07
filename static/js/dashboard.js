// Dashboard JavaScript

let currentUser = null;

// Global variables
const AUTH_KEY = 'sql_access_token';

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
    if (t) {
        opts.headers['Authorization'] = 'Bearer ' + t;
    }
    const res = await fetch(url, opts);
    if (res.status === 401 && localStorage.getItem(AUTH_KEY)) {
        localStorage.removeItem(AUTH_KEY);
        currentUser = null;
        window.location.href = '/login';
    }
    return res;
}

document.addEventListener('DOMContentLoaded', function() {
    initDashboard();
});

async function initDashboard() {
    // Check authentication
    const token = localStorage.getItem(AUTH_KEY);
    if (!token) {
        window.location.href = '/login';
        return;
    }

    // Load user info
    await loadUserInfo();

    // Setup navigation
    setupNavigation();

    // Setup SQL functionality
    setupSQLFeatures();

    // Setup admin features if applicable
    setupAdminFeatures();

    // Load initial content
    showSection('dashboard');
}

async function loadUserInfo() {
    try {
        const res = await authFetch('/api/auth/me', { method: 'GET' });
        const data = await res.json();
        if (!data.success) {
            window.location.href = '/login';
            return;
        }
        currentUser = data.user;
        updateUserDisplay();
        updatePermissions();
    } catch (error) {
        console.error('Error loading user info:', error);
        window.location.href = '/login';
    }
}

function updateUserDisplay() {
    const badge = document.getElementById('userBadge');
    if (badge && currentUser) {
        badge.innerHTML = `<i class="fas fa-user"></i> ${currentUser.username} (${currentUser.role})`;
    }

    // Update database name
    const dbName = document.getElementById('dbName');
    if (dbName) {
        dbName.textContent = 'dvdrental'; // You can make this dynamic if needed
    }
}

function updatePermissions() {
    if (!currentUser) return;

    const canQuery = currentUser.permissions?.includes('query:run') || ['superadmin', 'admin', 'analyst'].includes(currentUser.role);
    const canViewSchema = currentUser.permissions?.includes('schema:view') || ['superadmin', 'admin', 'analyst', 'viewer'].includes(currentUser.role);
    const isAdmin = ['superadmin', 'admin'].includes(currentUser.role);

    // Update menu visibility
    document.getElementById('sqlQueryMenu').style.display = canQuery ? '' : 'none';
    document.getElementById('schemaMenu').style.display = canViewSchema ? '' : 'none';
    document.getElementById('adminMenu').style.display = isAdmin ? '' : 'none';

    // Update button states
    if (document.getElementById('sqlQueryBtn')) {
        document.getElementById('sqlQueryBtn').disabled = !canQuery;
    }
    if (document.getElementById('viewSchemaBtn')) {
        document.getElementById('viewSchemaBtn').disabled = !canViewSchema;
    }
}

function setupNavigation() {
    // Sidebar menu clicks
    document.querySelectorAll('.sidebar-menu a').forEach(link => {
        link.addEventListener('click', function(e) {
            e.preventDefault();
            const section = this.getAttribute('href').substring(1);
            showSection(section);
        });
    });

    // Logout
    document.getElementById('logoutBtn').addEventListener('click', async function() {
        try {
            await authFetch('/api/auth/logout', { method: 'POST' });
        } catch (_) {
            /* ignore logout failures */
        }
        localStorage.removeItem(AUTH_KEY);
        localStorage.removeItem('sql_refresh_token');
        window.location.href = '/login';
    });
}

function showSection(sectionName) {
    // Hide all sections
    document.querySelectorAll('.content-section').forEach(section => {
        section.classList.remove('active');
    });

    // Remove active class from menu
    document.querySelectorAll('.sidebar-menu li').forEach(li => {
        li.classList.remove('active');
    });

    // Normalize section IDs for legacy and dashed names
    const sectionIds = {
        'dashboard': 'dashboardContent',
        'sql-query': 'sqlQueryContent',
        'sqlQuery': 'sqlQueryContent',
        'schema': 'schemaContent',
        'admin': 'adminContent'
    };
    const sectionId = sectionIds[sectionName] || `${sectionName}Content`;
    const sectionElement = document.getElementById(sectionId);
    if (sectionElement) {
        sectionElement.classList.add('active');
    }

    // Update menu active state
    const menuLink = document.querySelector(`.sidebar-menu a[href="#${sectionName}"]`);
    if (menuLink) {
        menuLink.parentElement.classList.add('active');
    }

    // Update page title
    const titles = {
        'dashboard': 'Dashboard',
        'sql-query': 'Query Database',
        'schema': 'Database Schema',
        'admin': 'Admin Panel'
    };
    const titleElement = document.getElementById('pageTitle');
    if (titleElement) {
        titleElement.textContent = titles[sectionName] || 'Dashboard';
    }
}

function setupSQLFeatures() {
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
    const schemaContentText = document.getElementById('schemaContentText');
    const sqlFeatureStatus = document.getElementById('sqlFeatureStatus');

    // Check SQL Feature Status
    checkSQLFeatureStatus();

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

    async function checkSQLFeatureStatus() {
        const canRunSQL = currentUser && (
            currentUser.permissions?.includes('query:run') ||
            ['superadmin', 'admin', 'analyst'].includes(currentUser.role)
        );
        if (!canRunSQL) {
            if (sqlFeatureStatus) {
                showStatus(sqlFeatureStatus, '⚠️ SQL queries require admin or analyst role.', 'error');
            }
            return;
        }
        try {
            const response = await authFetch('/database-schema', { method: 'GET' });
            const data = await response.json();

            if (data.success) {
                showStatus(sqlFeatureStatus, '✓ SQL Query feature is enabled and ready!', 'success');
            } else {
                showStatus(sqlFeatureStatus, '⚠️ SQL Query feature is not enabled. Please configure PostgreSQL in .env file.', 'error');
            }
        } catch (error) {
            showStatus(sqlFeatureStatus, '⚠️ SQL Query feature is not available.', 'error');
        }
    }

    async function askSQLQuery() {
        const question = sqlQueryInput.value.trim();
        if (!question) {
            showStatus(sqlQueryStatus, 'Please enter a question', 'error');
            return;
        }

        sqlQueryBtn.disabled = true;
        sqlQueryBtn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Generating SQL...';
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
            sqlQueryBtn.innerHTML = '<i class="fas fa-play"></i> Ask Database';
        }
    }

    function displaySQLResults(data) {
        sqlCodeContainer.textContent = data.sql;
        sqlExplanationContainer.textContent = data.explanation;

        const hasMore = data.has_more ? ` (more rows available)` : '';
        sqlResultsInfo.textContent = `${data.row_count} row(s) returned${hasMore} • Execution time: ${data.execution_time}s`;

        if (data.results && data.results.length > 0) {
            sqlTableContainer.innerHTML = '';
            sqlTableContainer.appendChild(createResultsTable(data.results, data.columns));
        } else {
            sqlTableContainer.innerHTML = '<p class="no-results"><i class="fas fa-info-circle"></i> No results found</p>';
        }

        sqlResultsSection.style.display = 'block';
        sqlResultsSection.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }

    function createResultsTable(rows, columns) {
        const table = document.createElement('table');
        table.className = 'results-table';

        const thead = document.createElement('thead');
        const headRow = document.createElement('tr');
        columns.forEach(col => {
            const th = document.createElement('th');
            th.textContent = col;
            headRow.appendChild(th);
        });
        thead.appendChild(headRow);
        table.appendChild(thead);

        const tbody = document.createElement('tbody');
        rows.forEach(row => {
            const tr = document.createElement('tr');
            columns.forEach(col => {
                const td = document.createElement('td');
                const value = row[col];
                if (value === null || value === undefined) {
                    const em = document.createElement('em');
                    em.textContent = 'NULL';
                    td.appendChild(em);
                } else {
                    td.textContent = String(value);
                }
                tr.appendChild(td);
            });
            tbody.appendChild(tr);
        });
        table.appendChild(tbody);
        return table;
    }

    async function viewDatabaseSchema() {
        viewSchemaBtn.disabled = true;
        viewSchemaBtn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Loading...';

        try {
            const response = await authFetch('/database-schema', { method: 'GET' });
            const data = await response.json();

            if (data.success) {
                schemaContentText.textContent = data.description;
                schemaContainer.style.display = 'block';
                viewSchemaBtn.innerHTML = '<i class="fas fa-eye-slash"></i> Hide Schema';
                viewSchemaBtn.onclick = () => {
                    if (schemaContainer.style.display === 'none') {
                        schemaContainer.style.display = 'block';
                        viewSchemaBtn.innerHTML = '<i class="fas fa-eye-slash"></i> Hide Schema';
                    } else {
                        schemaContainer.style.display = 'none';
                        viewSchemaBtn.innerHTML = '<i class="fas fa-eye"></i> View Schema';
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
}

function setupAdminFeatures() {
    if (!currentUser || !['superadmin', 'admin'].includes(currentUser.role)) {
        return;
    }

    const listUsersBtn = document.getElementById('listUsersBtn');
    const usersList = document.getElementById('usersList');
    const usersTableBody = document.getElementById('usersTableBody');
    const registerUserBtn = document.getElementById('registerUserBtn');
    const registerStatus = document.getElementById('registerStatus');

    if (listUsersBtn) {
        listUsersBtn.addEventListener('click', async function() {
            try {
                const response = await authFetch('/api/admin/users', { method: 'GET' });
                const data = await response.json();

                if (data.success) {
                    usersTableBody.innerHTML = '';
                    data.users.forEach(user => {
                        const row = document.createElement('tr');
                        row.innerHTML = `
                            <td>${user.username}</td>
                            <td>${user.roles ? user.roles[0] : 'viewer'}</td>
                            <td><span class="status-${user.is_active ? 'active' : 'inactive'}">${user.is_active ? 'Active' : 'Inactive'}</span></td>
                            <td>
                                <button class="btn btn-sm btn-secondary" onclick="assignRole('${user.id}', '${user.username}')">
                                    <i class="fas fa-edit"></i> Edit
                                </button>
                            </td>
                        `;
                        usersTableBody.appendChild(row);
                    });
                    usersList.style.display = 'block';
                } else {
                    alert(`Error: ${data.error}`);
                }
            } catch (error) {
                alert(`Error: ${error.message}`);
            }
        });
    }

    if (registerUserBtn) {
        registerUserBtn.addEventListener('click', async function() {
            const username = document.getElementById('regUsername').value.trim();
            const password = document.getElementById('regPassword').value;
            const role = document.getElementById('regRole').value;

            if (!username || !password) {
                showStatus(registerStatus, 'Username and password required', 'error');
                return;
            }

            try {
                const response = await authFetch('/api/auth/register', {
                    method: 'POST',
                    body: JSON.stringify({ username, password, role })
                });

                const data = await response.json();

                if (data.success) {
                    showStatus(registerStatus, `Created user ${username} (${data.role})`, 'success');
                    document.getElementById('regUsername').value = '';
                    document.getElementById('regPassword').value = '';
                } else {
                    showStatus(registerStatus, data.error || 'Failed', 'error');
                }
            } catch (error) {
                showStatus(registerStatus, error.message || 'Failed', 'error');
            }
        });
    }
}

function assignRole(userId, username) {
    const newRole = prompt(`Assign new role to ${username}:`, 'viewer');
    if (!newRole) return;

    authFetch(`/api/admin/users/${userId}/roles`, {
        method: 'POST',
        body: JSON.stringify({ role: newRole })
    }).then(response => response.json()).then(data => {
        if (data.success) {
            alert('Role updated successfully');
            document.getElementById('listUsersBtn').click(); // Refresh list
        } else {
            alert(`Error: ${data.error}`);
        }
    }).catch(error => {
        alert(`Error: ${error.message}`);
    });
}

function copySQLToClipboard(btn) {
    const sql = document.getElementById('sqlCodeContainer').textContent;
    navigator.clipboard.writeText(sql).then(() => {
        if (!btn) return;
        const originalHTML = btn.innerHTML;
        btn.innerHTML = '<i class="fas fa-check"></i> Copied!';
        btn.classList.add('success');
        setTimeout(() => {
            btn.innerHTML = originalHTML;
            btn.classList.remove('success');
        }, 2000);
    }).catch(() => {
        alert('Failed to copy SQL to clipboard');
    });
}

function showStatus(element, message, type) {
    if (!element) return;
    element.textContent = message;
    element.className = 'status-message show ' + type;

    // Auto-hide success messages after 5 seconds
    if (type === 'success') {
        setTimeout(() => {
            element.className = 'status-message';
        }, 5000);
    }
}