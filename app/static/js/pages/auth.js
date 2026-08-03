/** Cookie authentication and a single-flight refresh wrapper. */
window.AppModules = window.AppModules || {};

const nativeFetch = window.fetch.bind(window);
let refreshPromise = null;

async function refreshSession() {
    if (!refreshPromise) {
        refreshPromise = nativeFetch('/api/auth/refresh', {
            method: 'POST', credentials: 'include', headers: {'Content-Type': 'application/json'},
        }).finally(() => { refreshPromise = null; });
    }
    return refreshPromise;
}

window.apiFetch = async function apiFetch(input, init = {}, retry = true) {
    const options = {...init, credentials: 'include'};
    let response = await nativeFetch(input, options);
    const path = typeof input === 'string' ? input : input.url;
    const refreshExcluded = new Set([
        '/api/auth/login', '/api/auth/register', '/api/auth/refresh',
        '/api/auth/logout', '/api/auth/logout-all',
    ]);
    if (response.status === 401 && retry && !refreshExcluded.has(path)) {
        const refreshed = await refreshSession();
        if (refreshed.ok) response = await nativeFetch(input, options);
        else location.replace('/login');
    }
    return response;
};

const STATUS_MESSAGES = {
    401: '登录状态已失效，请重新登录。',
    403: '你没有执行此操作的权限。',
    404: '请求的资源不存在或已不可访问。',
    409: '当前状态发生冲突，请刷新后重试。',
    422: '提交内容未通过校验，请检查表单。',
    428: '请先完成所需的确认步骤。',
    429: '操作过于频繁，请稍后再试。',
};

window.apiErrorMessage = async function apiErrorMessage(response, fallback = '请求失败，请稍后再试。') {
    let payload = {};
    try { payload = await response.clone().json(); } catch (_) {}
    return payload?.error?.message || STATUS_MESSAGES[response.status] || fallback;
};

window.AppModules.auth = {
    data() {
        return {
            user: null,
            userProfile: null,
            showProfileModal: false,
            profileDisplayName: '',
            profileSaving: false,
            profileError: '',
        };
    },
    methods: {
        async initAuth() {
            const response = await window.apiFetch('/api/auth/me');
            if (!response.ok) { location.replace('/login'); return; }
            this.user = await response.json();
            this.userProfile = {display_name: this.user.username};
            await this.onUserLoggedIn();
        },
        async onUserLoggedIn() {
            if (typeof this.loadConversations === 'function') {
                await this.loadConversations();
                if (this.conversations?.length) await this.switchConversation(this.conversations[0]);
            }
        },
        async logout() {
            await nativeFetch('/api/auth/logout', {method: 'POST', credentials: 'include'});
            location.replace('/login');
        },
        onUserLoggedOut() { this.user = null; },
        openProfileModal() {},
        closeProfileModal() { this.showProfileModal = false; },
        async saveProfile() {},
    },
};
