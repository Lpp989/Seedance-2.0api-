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
            landingTasks: [],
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
                    fetch(`/api/media/library?user_id=${this.user.id}&file_type=video&source_type=generated&limit=6`),
                ]);

                if (tasksResp.ok) {
                    const { tasks = [] } = await tasksResp.json();
                    const activeStatuses = new Set([
                        'submitting', 'submission_unknown', 'processing',
                        'queued', 'running', 'finalizing',
                    ]);
                    this.landingTasks = tasks;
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

        async submitFromLanding() {
            if (typeof this.submitTask !== 'function') return;
            await this.submitTask();
            this.currentView = 'landing';
            await this.loadLandingOverview();
        },

        async cancelLandingTask(taskId) {
            if (!taskId || typeof this.cancelTask !== 'function') return;
            await this.cancelTask(taskId);
            await this.loadLandingOverview();
        },

        getLandingActiveTask() {
            const activeStatuses = new Set([
                'submitting', 'submission_unknown', 'processing',
                'queued', 'running', 'finalizing',
            ]);
            const liveTaskId = Object.keys(this.activeTasks || {}).find(id => {
                const task = this.activeTasks[id];
                return task && !['succeeded', 'failed', 'cancelled', 'expired', 'timeout', 'error'].includes(task.volcanoStatus);
            });

            if (liveTaskId) {
                const live = this.activeTasks[liveTaskId];
                const persisted = this.landingTasks.find(task => task.id === liveTaskId) || {};
                return {
                    ...persisted,
                    ...live,
                    id: liveTaskId,
                    status: live.volcanoStatus || persisted.status,
                    progress: live.progressPercent ?? persisted.progress ?? 0,
                };
            }

            return this.landingTasks.find(task => activeStatuses.has(task.status)) || null;
        },

        getLandingProgress(task) {
            if (!task) return 0;
            const value = Number(task.progressPercent ?? task.progress ?? 0);
            if (Number.isFinite(value) && value > 0) return Math.min(100, Math.round(value));
            if (task.status === 'finalizing') return 92;
            if (task.status === 'running' || task.status === 'processing') return 64;
            if (task.status === 'queued') return 18;
            return 8;
        },

        getLandingStatusLabel(status) {
            const labels = {
                submitting: '提交中', submission_unknown: '确认中', queued: '排队中',
                processing: '生成中', running: '生成中', finalizing: '整理中',
                succeeded: '已完成', failed: '失败', cancelled: '已取消',
                expired: '已过期', timeout: '已超时', error: '异常',
            };
            return labels[status] || status || '等待中';
        },

        getLandingMediaForTask(task) {
            if (!task) return null;
            return this.landingRecentVideos.find(media => media.task_id === task.id) || null;
        },

        getLandingTaskTitle(task) {
            const title = String(task?.prompt || '').trim();
            return title && !/^[?？\s]+$/.test(title) ? title : '未命名视频';
        },

        formatLandingDuration(media) {
            const seconds = Number(media?.duration || media?.metadata?.duration || 0);
            if (!seconds) return '00:05';
            const mins = Math.floor(seconds / 60);
            const secs = Math.round(seconds % 60);
            return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
        },

        playLandingVideo(media) {
            if (media?.signed_url) this.playInCurrentVideo(media.signed_url);
        },
    },
};
