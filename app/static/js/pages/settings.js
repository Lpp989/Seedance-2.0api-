window.AppModules = window.AppModules || {};
window.AppModules.settings = {
    data() {
        return {
            credentials: [], providersCatalog: [], credentialModels: [], selectedCredential: null,
            credentialForm: {name: '', provider_type: 'microflow', base_url: 'https://gateway.microflow.ai', extra_config: {}, is_default: false, is_enabled: true},
            credentialMessage: '', credentialBusy: false,
            modelForm: {display_name: '', upstream_model: ''},
        };
    },
    methods: {
        async loadCredentialSettings() {
            this.credentialMessage = '';
            const [credentials, providers] = await Promise.all([
                window.apiFetch('/api/settings/api-credentials'), window.apiFetch('/api/providers'),
            ]);
            if (credentials.ok) this.credentials = await credentials.json();
            if (providers.ok) this.providersCatalog = (await providers.json()).providers || [];
            this.needsCredentialSetup = this.credentials.length === 0;
        },
        editCredential(item) {
            this.selectedCredential = item;
            this.credentialForm = {name: item.name, provider_type: item.provider_type, base_url: item.base_url, extra_config: item.extra_config || {}, is_default: item.is_default, is_enabled: item.is_enabled};
            this.$nextTick(() => { if (this.$refs.credentialKey) this.$refs.credentialKey.value = ''; });
            this.loadCredentialModels(item.id);
        },
        newCredential() {
            this.selectedCredential = null; this.credentialModels = [];
            this.credentialForm = {name: '', provider_type: 'microflow', base_url: 'https://gateway.microflow.ai', extra_config: {}, is_default: false, is_enabled: true};
            this.$nextTick(() => { if (this.$refs.credentialKey) this.$refs.credentialKey.value = ''; });
        },
        async saveCredential() {
            this.credentialBusy = true; this.credentialMessage = '';
            const key = this.$refs.credentialKey?.value || '';
            const body = {...this.credentialForm};
            if (key) body.api_key = key;
            if (!this.selectedCredential && !key) { this.credentialMessage = '新配置必须填写 API Key'; this.credentialBusy = false; return; }
            const path = this.selectedCredential ? `/api/settings/api-credentials/${this.selectedCredential.id}` : '/api/settings/api-credentials';
            const response = await window.apiFetch(path, {method: this.selectedCredential ? 'PUT' : 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
            if (this.$refs.credentialKey) this.$refs.credentialKey.value = '';
            if (response.ok) {
                await this.loadCredentialSettings();
                if (typeof this.initGenerator === 'function') await this.initGenerator();
                this.newCredential();
                this.credentialMessage = '已安全保存';
            }
            else this.credentialMessage = await window.apiErrorMessage(response, '保存失败');
            this.credentialBusy = false;
        },
        async testCredential(item) {
            const response = await window.apiFetch(`/api/settings/api-credentials/${item.id}/test`, {method: 'POST'});
            const data = await response.json().catch(() => ({}));
            this.credentialMessage = response.ok ? (data.message || '测试完成') : (data.error?.message || '测试失败');
            await this.loadCredentialSettings();
        },
        async removeCredential(item) {
            if (!confirm(`删除 API 配置“${item.name}”？`)) return;
            const response = await window.apiFetch(`/api/settings/api-credentials/${item.id}`, {method: 'DELETE'});
            await this.loadCredentialSettings();
            this.credentialMessage = response.ok ? '配置已删除' : await window.apiErrorMessage(response, '删除失败');
        },
        async loadCredentialModels(id) {
            const response = await window.apiFetch(`/api/settings/api-credentials/${id}/models`);
            this.credentialModels = response.ok ? await response.json() : [];
        },
        async addCredentialModel() {
            if (!this.selectedCredential) return;
            const response = await window.apiFetch(`/api/settings/api-credentials/${this.selectedCredential.id}/models`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(this.modelForm)});
            if (response.ok) {
                this.modelForm = {display_name: '', upstream_model: ''};
                await this.loadCredentialModels(this.selectedCredential.id);
                if (typeof this.initGenerator === 'function') await this.initGenerator();
            }
            else this.credentialMessage = await window.apiErrorMessage(response, '模型保存失败');
        },
        async toggleCredential(item) {
            const response = await window.apiFetch(`/api/settings/api-credentials/${item.id}`, {
                method: 'PUT', headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({is_enabled: !item.is_enabled}),
            });
            this.credentialMessage = response.ok ? '配置状态已更新' : await window.apiErrorMessage(response);
            await this.loadCredentialSettings();
        },
        async makeDefault(item) {
            const response = await window.apiFetch(`/api/settings/api-credentials/${item.id}`, {
                method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({is_default: true}),
            });
            this.credentialMessage = response.ok ? '默认配置已更新' : await window.apiErrorMessage(response);
            await this.loadCredentialSettings();
        },
        async toggleModel(model) {
            const response = await window.apiFetch(`/api/settings/api-models/${model.id}`, {
                method: 'PUT', headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({is_enabled: !model.is_enabled}),
            });
            if (response.ok) await this.loadCredentialModels(this.selectedCredential.id);
            else this.credentialMessage = await window.apiErrorMessage(response);
        },
        async removeModel(model) {
            if (!confirm(`删除模型“${model.display_name}”？`)) return;
            const response = await window.apiFetch(`/api/settings/api-models/${model.id}`, {method: 'DELETE'});
            if (response.ok) await this.loadCredentialModels(this.selectedCredential.id);
            else this.credentialMessage = await window.apiErrorMessage(response);
        },
    },
};
