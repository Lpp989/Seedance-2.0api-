window.AppModules = window.AppModules || {};
window.AppModules.admin = {
    data() {
        return {
            adminUsers: [], adminStats: null, adminSearch: '', adminLoading: false,
            adminError: '', adminTotal: 0,
        };
    },
    methods: {
        async loadAdminUsers() {
            if (!this.user?.is_admin) return;
            this.adminLoading = true;
            this.adminError = '';
            try {
                const query = new URLSearchParams({q: this.adminSearch || '', limit: '100'});
                const [usersResponse, statsResponse] = await Promise.all([
                    window.apiFetch(`/api/admin/users?${query}`),
                    window.apiFetch('/api/admin/stats'),
                ]);
                if (!usersResponse.ok) throw new Error(await window.apiErrorMessage(usersResponse));
                if (!statsResponse.ok) throw new Error(await window.apiErrorMessage(statsResponse));
                const result = await usersResponse.json();
                this.adminUsers = result.users || [];
                this.adminTotal = result.total || 0;
                this.adminStats = await statsResponse.json();
            } catch (error) {
                this.adminError = error.message || '管理员数据加载失败。';
            } finally {
                this.adminLoading = false;
            }
        },
        async adminUserAction(item, action) {
            const labels = {disable: '禁用', restore: '恢复', delete: '软删除'};
            const label = labels[action] || action;
            if (!window.confirm(`确认${label}用户“${item.username}”？该操作会写入安全审计日志。`)) return;
            this.adminError = '';
            try {
                const response = await window.apiFetch(`/api/admin/users/${item.id}/action`, {
                    method: 'POST', headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({action, confirmed: true}),
                });
                if (!response.ok) throw new Error(await window.apiErrorMessage(response));
                await this.loadAdminUsers();
            } catch (error) {
                this.adminError = error.message || `${label}失败。`;
            }
        },
    },
};
