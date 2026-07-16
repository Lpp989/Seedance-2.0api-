window.AppModules = window.AppModules || {};

window.AppModules.theme = {
    data() {
        let savedTheme = null;
        try {
            savedTheme = localStorage.getItem('seedance_theme');
        } catch (_) {}

        const systemDark = window.matchMedia?.('(prefers-color-scheme: dark)').matches ?? true;
        return {
            themeMode: savedTheme === 'light' || savedTheme === 'dark'
                ? savedTheme
                : (systemDark ? 'dark' : 'light'),
            themePreference: savedTheme === 'light' || savedTheme === 'dark' ? savedTheme : 'system',
            themeMediaQuery: null,
        };
    },

    methods: {
        initTheme() {
            this.applyTheme(this.themeMode, false);
            this.themeMediaQuery = window.matchMedia?.('(prefers-color-scheme: dark)') || null;
            this.themeMediaQuery?.addEventListener?.('change', event => {
                if (this.themePreference === 'system') {
                    this.applyTheme(event.matches ? 'dark' : 'light', false);
                }
            });
        },

        applyTheme(mode, persist = true) {
            this.themeMode = mode === 'light' ? 'light' : 'dark';
            document.documentElement.classList.toggle('light-mode', this.themeMode === 'light');
            document.documentElement.classList.toggle('dark', this.themeMode === 'dark');
            document.documentElement.dataset.theme = this.themeMode;
            document.documentElement.style.colorScheme = this.themeMode;

            if (persist) {
                this.themePreference = this.themeMode;
                try {
                    localStorage.setItem('seedance_theme', this.themeMode);
                } catch (_) {}
            }
        },

        toggleTheme() {
            this.applyTheme(this.themeMode === 'dark' ? 'light' : 'dark');
        },
    },
};
