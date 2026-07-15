window.AppModules = window.AppModules || {};
window.AppModules.diagnostics = {
    data() {
        return {
            diagnosticsLoading: false,
            diagnosticsError: '',
            diagnostics: null,
            seedanceSettings: {
                url: '',
                key: '',
                keyConfigured: false,
                keyHint: '未配置',
            },
            seedanceSettingsSaving: false,
            seedanceSettingsMessage: '',
            showSeedanceKey: false,
        };
    },
    methods: {
        async loadDiagnostics() {
            this.diagnosticsLoading = true;
            this.diagnosticsError = '';
            try {
                const [response] = await Promise.all([
                    fetch('/api/diagnostics'),
                    this.loadSeedanceSettings(),
                ]);
                if (!response.ok) throw new Error(`HTTP ${response.status}`);
                this.diagnostics = await response.json();
            } catch (error) {
                this.diagnosticsError = `诊断失败：${error.message}`;
            } finally {
                this.diagnosticsLoading = false;
            }
        },
        async loadSeedanceSettings() {
            const response = await fetch('/api/settings/seedance');
            const text = await response.text();
            let data = null;
            try { data = text ? JSON.parse(text) : null; } catch (_) {}
            if (!response.ok || !data) throw new Error(data?.detail || `读取 API 配置失败：HTTP ${response.status}`);
            this.seedanceSettings.url = data.url || '';
            this.seedanceSettings.key = '';
            this.seedanceSettings.keyConfigured = !!data.key_configured;
            this.seedanceSettings.keyHint = data.key_hint || '未配置';
        },
        async saveSeedanceSettings() {
            this.seedanceSettingsSaving = true;
            this.seedanceSettingsMessage = '';
            try {
                const response = await fetch('/api/settings/seedance', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        url: this.seedanceSettings.url,
                        key: this.seedanceSettings.key || null,
                    }),
                });
                const text = await response.text();
                let data = null;
                try { data = text ? JSON.parse(text) : null; } catch (_) {}
                if (!response.ok) {
                    const detail = data?.detail;
                    throw new Error(typeof detail === 'string' ? detail : (detail?.message || text || `HTTP ${response.status}`));
                }
                this.seedanceSettings.url = data.url;
                this.seedanceSettings.key = '';
                this.seedanceSettings.keyConfigured = !!data.key_configured;
                this.seedanceSettings.keyHint = data.key_hint;
                this.seedanceSettingsMessage = data.message;
                await this.loadDiagnostics();
            } catch (error) {
                this.seedanceSettingsMessage = `保存失败：${error.message}`;
            } finally {
                this.seedanceSettingsSaving = false;
            }
        },
    },
};
