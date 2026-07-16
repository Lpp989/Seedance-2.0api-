window.AppModules = window.AppModules || {};

window.AppModules.theme = {
    data() {
        let savedTheme = 'dark';
        try {
            savedTheme = localStorage.getItem('seedance_theme') || 'dark';
        } catch (_) {}

        return {
            themeMode: savedTheme === 'light' ? 'light' : 'dark',
        };
    },

    methods: {
        initTheme() {
            this.applyTheme(this.themeMode);
        },

        applyTheme(mode) {
            this.themeMode = mode === 'light' ? 'light' : 'dark';
            document.documentElement.classList.toggle('light-mode', this.themeMode === 'light');
            document.documentElement.style.colorScheme = this.themeMode;
            try {
                localStorage.setItem('seedance_theme', this.themeMode);
            } catch (_) {}
        },

        toggleTheme() {
            this.applyTheme(this.themeMode === 'dark' ? 'light' : 'dark');
        },
    },
};
