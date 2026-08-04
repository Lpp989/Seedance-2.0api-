window.AppModules = window.AppModules || {};
window.AppModules.diagnostics = {
    data() {
        return {
            diagnosticsLoading: false,
            diagnosticsError: '',
            diagnostics: null,
        };
    },
    methods: {
        async loadDiagnostics() {
            this.diagnosticsLoading = true;
            this.diagnosticsError = '';
            try {
                const response = await window.apiFetch('/api/diagnostics');
                if (!response.ok) throw new Error(`HTTP ${response.status}`);
                this.diagnostics = await response.json();
            } catch (error) {
                this.diagnosticsError = `诊断失败：${error.message}`;
            } finally {
                this.diagnosticsLoading = false;
            }
        },
    },
};
