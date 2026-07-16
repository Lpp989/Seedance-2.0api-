window.AppModules = window.AppModules || {};

window.AppModules.home = {
    data() {
        return {
            landingLoading: false,
            landingStats: {
                total: 0,
                succeeded: 0,
                processing: 0,
            },
            landingRecentVideos: [],
        };
    },

    methods: {
        async loadLandingOverview() {
            if (!this.user || this.landingLoading) return;
            this.landingLoading = true;
            try {
                const [tasksResp, mediaResp] = await Promise.all([
                    fetch(`/api/tasks?user_id=${this.user.id}&limit=100`),
                    fetch(`/api/media/library?user_id=${this.user.id}&file_type=video&source_type=generated&limit=3`),
                ]);

                if (tasksResp.ok) {
                    const { tasks = [] } = await tasksResp.json();
                    const activeStatuses = new Set([
                        'submitting', 'submission_unknown', 'processing',
                        'queued', 'running', 'finalizing',
                    ]);
                    this.landingStats = {
                        total: tasks.length,
                        succeeded: tasks.filter(task => task.status === 'succeeded').length,
                        processing: tasks.filter(task => activeStatuses.has(task.status)).length,
                    };
                }

                if (mediaResp.ok) {
                    const { media = [] } = await mediaResp.json();
                    this.landingRecentVideos = media;
                }
            } catch (error) {
                console.error('加载首页概览失败:', error);
            } finally {
                this.landingLoading = false;
            }
        },

        async enterWorkspace(destination = 'generator') {
            if (destination === 'generator' && !this.currentConversation && this.conversations?.length) {
                await this.switchConversation(this.conversations[0]);
            } else {
                this.currentView = destination;
            }

            if (destination === 'media' && typeof this.loadMediaLibrary === 'function') {
                await this.loadMediaLibrary();
            }
            if (destination === 'history' && typeof this.loadTasks === 'function') {
                await this.loadTasks();
            }
        },

        returnToLanding() {
            this.currentView = 'landing';
            this.loadLandingOverview();
        },

        playLandingVideo(media) {
            if (media?.signed_url) this.playInCurrentVideo(media.signed_url);
        },
    },
};
