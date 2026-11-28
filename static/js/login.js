// Login Page JavaScript

document.addEventListener('DOMContentLoaded', function() {
    initLoginPage();
});

async function initLoginPage() {
    // Check if user is already logged in
    const token = localStorage.getItem('sql_access_token');
    if (token) {
        // Redirect to dashboard if already logged in
        window.location.href = '/dashboard';
        return;
    }

    // Check if first user setup is needed
    await checkFirstUserStatus();

    // Setup form handlers
    setupLoginForm();
    setupFirstUserForm();
}

async function checkFirstUserStatus() {
    try {
        const response = await fetch('/api/auth/status');
        const data = await response.json();

        if (!data.has_users) {
            document.getElementById('loginForm').style.display = 'none';
            document.getElementById('firstUserPanel').style.display = 'block';
        } else {
            document.getElementById('loginForm').style.display = 'block';
            document.getElementById('firstUserPanel').style.display = 'none';
        }
    } catch (error) {
        console.error('Error checking auth status:', error);
        showStatus('loginStatus', 'Unable to reach the server. Please start the backend and refresh this page.', 'error');
    }
}

function setupLoginForm() {
    const form = document.getElementById('loginFormElement');
    if (!form) return;

    form.addEventListener('submit', async function(e) {
        e.preventDefault();

        const username = document.getElementById('username').value.trim();
        const password = document.getElementById('password').value;

        if (!username || !password) {
            showStatus('loginStatus', 'Please enter both username and password', 'error');
            return;
        }

        showStatus('loginStatus', 'Signing in...', 'loading');

        try {
            const response = await fetch('/api/auth/login', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ username, password })
            });

            const data = await response.json();

            if (data.success) {
                localStorage.setItem('sql_access_token', data.access_token);
                localStorage.setItem('sql_refresh_token', data.refresh_token);
                showStatus('loginStatus', 'Login successful! Redirecting...', 'success');

                // Redirect to dashboard after a short delay
                setTimeout(() => {
                    window.location.href = '/dashboard';
                }, 1000);
            } else {
                showStatus('loginStatus', data.error || 'Login failed', 'error');
            }
        } catch (error) {
            console.error('Login request failed:', error);
            showStatus('loginStatus', 'Unable to reach the server. Please make sure the backend is running and try again.', 'error');
        }
    });
}

function setupFirstUserForm() {
    const form = document.getElementById('firstUserForm');
    if (!form) return;

    form.addEventListener('submit', async function(e) {
        e.preventDefault();

        const username = document.getElementById('firstUsername').value.trim();
        const password = document.getElementById('firstPassword').value;

        if (!username || !password) {
            showStatus('firstUserStatus', 'Please enter both username and password', 'error');
            return;
        }

        if (password.length < 8) {
            showStatus('firstUserStatus', 'Password must be at least 8 characters', 'error');
            return;
        }

        showStatus('firstUserStatus', 'Creating admin account...', 'loading');

        try {
            const response = await fetch('/api/auth/register', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ username, password })
            });

            const data = await response.json();

            if (data.success) {
                showStatus('firstUserStatus', 'Admin account created! You can now log in.', 'success');

                // Switch to login form after success
                setTimeout(() => {
                    document.getElementById('firstUserPanel').style.display = 'none';
                    document.getElementById('loginForm').style.display = 'block';
                    document.getElementById('firstUsername').value = '';
                    document.getElementById('firstPassword').value = '';
                }, 2000);
            } else {
                showStatus('firstUserStatus', data.error || 'Failed to create account', 'error');
            }
        } catch (error) {
            console.error('First user registration request failed:', error);
            showStatus('firstUserStatus', 'Unable to reach the server. Please make sure the backend is running and try again.', 'error');
        }
    });
}

function showStatus(elementId, message, type) {
    const element = document.getElementById(elementId);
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