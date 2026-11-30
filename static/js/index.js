/**
 * 首页 - 直播监控控制台逻辑
 */
const ONBOARDING_DISMISSED_KEY = 'douyin_hub_onboarding_dismissed_v1';
const ONBOARDING_RETENTION_ACK_KEY = 'douyin_hub_retention_reviewed_v1';

function readStorageFlag(key) {
    try {
        return window.localStorage?.getItem(key) === '1';
    } catch {
        return false;
    }
}

function writeStorageFlag(key, enabled) {
    try {
        if (!window.localStorage) return;
        if (enabled) {
            window.localStorage.setItem(key, '1');
        } else {
            window.localStorage.removeItem(key);
        }
    } catch {
        // 忽略受限存储环境
    }
}

const app = new Vue({
    el: '#app',
    data: {
        dashboardLoaded: false,
        onboardingDismissed: readStorageFlag(ONBOARDING_DISMISSED_KEY),
        onboardingRetentionReviewed: readStorageFlag(ONBOARDING_RETENTION_ACK_KEY),
        onboardingChecklistForceShow: false,
        tourActive: false,
        tourStepIndex: 0,
        tourAnchorMode: 'js',
        tourSpotlightStyle: null,
        tourPopoverFallbackStyle: null,
        tourSteps: [
            {
                id: 'add-room',
                selector: '[data-tour-step="add-room"]',
                title: '第一步：添加要监控的直播间',
                description: '支持直接粘贴抖音直播间分享口令、网页链接或房间号，系统会自动提取房间标识并开始 24 小时自动监测开播与录制消息。',
                tip: '提示：添加后即可自动监听开播状态，开播时自动连接并记录弹幕、礼物和场次统计。',
                actionLabel: '立即添加',
                action: 'addRoom'
            },
            {
                id: 'cookie',
                selector: '[data-tour-step="cookie"]',
                title: '第二步：配置抖音 Cookie（接收礼物必备）',
                description: '抖音游客身份可能无法接收礼物推送。点击这里可配置登录态 Cookie，并支持添加多账号组成 Cookie 池，自动轮询、测活与失活切换。',
                tip: '提示：从已登录 live.douyin.com 的浏览器复制完整 Cookie 粘贴即可，系统会即时测活。',
                actionLabel: '配置 Cookie',
                action: 'cookie'
            },
            {
                id: 'retention',
                selector: '[data-tour-step="retention"]',
                title: '第三步：设置明细保留周期',
                description: '可自由设定逐条弹幕、礼物明细与状态快照的自动清理天数，或选择「永久保留」。保存后立即生效并自动持久化。',
                tip: '说明：无论明细保留几天，用户的历史累计贡献（总钻石/总弹幕/总礼物/总点赞）与直播场次汇总都会永久保存。',
                actionLabel: '调整保留天数',
                action: 'retention'
            },
            {
                id: 'proxy',
                selector: '[data-tour-step="proxy"]',
                title: '第四步：按需配置网络代理',
                description: '如果部署环境需要通过 HTTP 或 SOCKS5 代理访问抖音直播间，可在此一键开启并填写代理地址与端口。',
                tip: '提示：国内直连环境保持未启用即可，无需额外配置。',
                actionLabel: '代理设置',
                action: 'proxy'
            },
            {
                id: 'filters',
                selector: '[data-tour-step="filters"]',
                title: '第五步：状态筛选与实时大屏',
                description: '点击任意状态统计卡即可按「直播监控中 / 等待开播 / 已停止」快速筛选，正在直播的房间会自动置顶；点击房间名称可进入实时弹幕大屏。',
                tip: '提示：房间页支持搜索历史观众发言、查看当前场次与全历史消息记录。'
            },
            {
                id: 'nav-links',
                selector: '[data-tour-step="nav-links"]',
                title: '第六步：数据统计与归档管理',
                description: '前往「数据统计」查看多日收入趋势、场次报表、贡献榜与用户全历史弹幕；暂不常驻监控的房间可归档到「归档管理」，历史数据完整保留。',
                tip: '提示：随时可点击右上角「使用指引」重新打开本导览。'
            }
        ],
        showAddModal: false,
        showProxyModal: false,
        showCookieModal: false,
        showRetentionModal: false,
        addingRoom: false,
        savingProxy: false,
        savingRetention: false,
        retention: {
            loaded: false,
            days: 0
        },
        retentionForm: {
            days: 0
        },
        retentionPresets: [
            { days: 0, label: '永久保留' },
            { days: 30, label: '30 天' },
            { days: 90, label: '90 天' },
            { days: 180, label: '180 天' },
            { days: 365, label: '365 天' }
        ],
        cookieSaving: false,
        cookiePoolSaving: false,
        cookieChecking: false,
        cookieRotating: false,
        busyRooms: {},
        busyCookieEntries: {},
        cookieFormError: '',
        refreshTimer: null,
        refreshInFlight: false,
        statusFilter: 'all',  // 'all' | 'monitoring' | 'waiting' | 'stopped'
        searchKeyword: '',
        newRoom: {
            live_id: ''
        },
        rooms: [],
        stats: {
            total_rooms: 0,
            monitoring_rooms: 0,
            waiting_rooms: 0,
            stopped_rooms: 0,
            archived_rooms: 0
        },
        proxy: {
            enabled: false,
            host: '127.0.0.1',
            port: 7890,
            type: 'http'
        },
        douyinCookie: {
            configured: false,
            length: 0,
            health: {
                status: 'unknown',
                last_check_time: null,
                last_ok_time: null,
                last_error: null
            },
            pool: null
        },
        cookiePool: {
            strategy: 'round_robin',
            available_strategies: [],
            auto_failover: true,
            cooldown_seconds: 300,
            total_count: 0,
            enabled_count: 0,
            healthy_count: 0,
            suspect_count: 0,
            dead_count: 0,
            unknown_count: 0,
            cooling_count: 0,
            aggregate_status: 'unconfigured',
            entries: []
        },
        cookiePoolSettings: {
            strategy: 'round_robin',
            auto_failover: true,
            cooldown_seconds: '300'
        },
        cookieForm: {
            label: '',
            cookie: '',
            user_agent: '',
            proxy_url: '',
            note: '',
            probe_now: true,
            rebalance: false,
            reconnect_active: true
        }
    },
    watch: {
        showAddModal(val) {
            this.$nextTick(() => {
                window.HubUI.syncModalDialog(this.$refs.addModal, val, {
                    getClosedBy: () => (this.addingRoom ? 'none' : 'any'),
                    onDismiss: () => this.closeAddModal()
                });
                if (val) {
                    document.getElementById('add-room-input')?.focus();
                }
            });
        },
        showProxyModal(val) {
            this.$nextTick(() => {
                window.HubUI.syncModalDialog(this.$refs.proxyModal, val, {
                    getClosedBy: () => (this.savingProxy ? 'none' : 'any'),
                    onDismiss: () => this.closeProxyModal()
                });
            });
        },
        showCookieModal(val) {
            this.$nextTick(() => {
                window.HubUI.syncModalDialog(this.$refs.cookieModal, val, {
                    getClosedBy: () => ((this.cookieSaving || this.cookiePoolSaving) ? 'none' : 'any'),
                    onDismiss: () => this.closeCookieModal()
                });
            });
        },
        showRetentionModal(val) {
            this.$nextTick(() => {
                window.HubUI.syncModalDialog(this.$refs.retentionModal, val, {
                    getClosedBy: () => (this.savingRetention ? 'none' : 'any'),
                    onDismiss: () => this.closeRetentionModal()
                });
            });
        }
    },
    mounted() {
        this._addRoomCompEndAt = null;
        this.refreshDashboard();
        this.loadProxyConfig();
        this.loadRetentionConfig();

        this._visibilityHandler = () => {
            if (!document.hidden) {
                this.refreshDashboard({ background: true });
            }
        };
        document.addEventListener('visibilitychange', this._visibilityHandler);

        // 定时刷新状态（页面在后台时暂停请求，切回前台立即同步）
        this.refreshTimer = setInterval(() => {
            if (!document.hidden) {
                this.refreshDashboard({ background: true });
            }
        }, 5000);
    },
    beforeDestroy() {
        if (this.refreshTimer) {
            clearInterval(this.refreshTimer);
            this.refreshTimer = null;
        }
        if (this._visibilityHandler) {
            document.removeEventListener('visibilitychange', this._visibilityHandler);
        }
        this.teardownTourListeners();
        this.clearTourAnchor();
    },
    computed: {
        currentTourStep() {
            return this.tourSteps[this.tourStepIndex] || null;
        },
        onboardingStepsStatus() {
            const pool = this.douyinCookie?.pool || this.cookieHealth?.pool || null;
            const cookieConfigured = Boolean(this.douyinCookie.configured || (pool && pool.enabled_count > 0));
            const cookieHealthy = cookieConfigured && this.cookieHealth.status !== 'dead';
            let cookieText = '尚未配置';
            if (cookieConfigured) {
                cookieText = this.cookieHealth.status === 'dead'
                    ? '已失活，请更新'
                    : `已配置（${this.cookieHealthText}）`;
            }
            const totalRoomsCount = this.rooms.length + Number(this.stats.archived_rooms || 0);
            const roomDone = totalRoomsCount > 0;
            const retentionDone = this.retention.loaded && (this.retention.days === 0 || this.onboardingRetentionReviewed);
            return {
                cookieDone: cookieHealthy,
                cookieText,
                retentionDone,
                roomDone
            };
        },
        onboardingCompletedCount() {
            const s = this.onboardingStepsStatus;
            return (s.cookieDone ? 1 : 0) + (s.retentionDone ? 1 : 0) + (s.roomDone ? 1 : 0);
        },
        onboardingProgressPercent() {
            return Math.round((this.onboardingCompletedCount / 3) * 100);
        },
        showOnboardingChecklist() {
            if (this.onboardingChecklistForceShow) return true;
            if (!this.dashboardLoaded || !this.retention.loaded) return false;
            if (this.onboardingDismissed) return false;
            return !this.onboardingStepsStatus.roomDone || !this.onboardingStepsStatus.cookieDone;
        },
        cookieHealth() {
            return this.douyinCookie?.health || { status: 'unknown' };
        },
        cookieHealthText() {
            const pool = this.douyinCookie?.pool || this.cookieHealth?.pool || null;
            if (!this.douyinCookie.configured && (!pool || pool.enabled_count === 0)) return '未配置';
            const map = { healthy: '正常', suspect: '确认中', dead: '已失活', unknown: '未知', unconfigured: '未配置' };
            const base = map[this.cookieHealth.status] || '未知';
            if (pool && pool.total_count > 1) {
                return `${base} · ${pool.healthy_count}/${pool.enabled_count}`;
            }
            return base;
        },
        cookiePillClass() {
            if (!this.douyinCookie.configured) return '';
            const map = { healthy: 'is-ready', suspect: 'is-warn', dead: 'is-danger' };
            return map[this.cookieHealth.status] || '';
        },
        retentionStatusText() {
            if (!this.retention.loaded) return '...';
            return this.retention.days === 0 ? '永久' : `近 ${this.retention.days} 天`;
        },
        retentionPillClass() {
            if (!this.retention.loaded) return '';
            return this.retention.days === 0 ? 'is-ready' : 'is-warn';
        },
        cookiePoolStrategies() {
            if (Array.isArray(this.cookiePool.available_strategies) && this.cookiePool.available_strategies.length > 0) {
                return this.cookiePool.available_strategies;
            }
            return [
                { id: 'round_robin', label: '顺序轮询', description: '按顺序依次分配可用 Cookie。' },
                { id: 'least_loaded', label: '最少负载', description: '优先分配给挂载房间最少的 Cookie。' },
                { id: 'failover', label: '主备切换', description: '固定优先主 Cookie，失活时自动顺延。' }
            ];
        },
        extractedLiveIdPreview() {
            return window.HubUI.extractLiveId(this.newRoom.live_id);
        },
        statusFilterLabel() {
            const labels = {
                all: '全部',
                monitoring: '直播监控中',
                waiting: '等待开播',
                stopped: '已停止 / 异常'
            };
            return labels[this.statusFilter] || '全部';
        },
        filteredRooms() {
            const kw = (this.searchKeyword || '').trim().toLowerCase();
            const list = this.rooms.filter((room) => {
                if (this.statusFilter === 'monitoring') {
                    if (room.status !== 'monitoring' && room.live_status !== 'live') return false;
                } else if (this.statusFilter === 'waiting') {
                    if (!['offline', 'waiting'].includes(room.status) || room.live_status === 'live') return false;
                } else if (this.statusFilter === 'stopped') {
                    if (!['stopped', 'error'].includes(room.status)) return false;
                }

                if (kw) {
                    const name = String(room.anchor_name || '').toLowerCase();
                    const lid = String(room.live_id || '').toLowerCase();
                    if (!name.includes(kw) && !lid.includes(kw)) return false;
                }
                return true;
            });

            const weight = (room) => {
                if (room.live_status === 'live' || room.status === 'monitoring') return 0;
                if (['offline', 'waiting'].includes(room.status)) return 1;
                if (room.status === 'error') return 2;
                return 3;
            };
            return list.toSorted((a, b) => weight(a) - weight(b));
        }
    },
    methods: {
        onDialogCancel(event, kind) {
            if (
                (kind === 'add' && this.addingRoom) ||
                (kind === 'proxy' && this.savingProxy) ||
                (kind === 'retention' && this.savingRetention) ||
                (kind === 'cookie' && (this.cookieSaving || this.cookiePoolSaving))
            ) {
                event.preventDefault();
            }
        },
        onDialogClose(kind) {
            if (kind === 'add') {
                this.showAddModal = false;
            } else if (kind === 'proxy') {
                this.showProxyModal = false;
            } else if (kind === 'retention') {
                this.showRetentionModal = false;
            } else if (kind === 'cookie') {
                this.showCookieModal = false;
            }
        },
        onAddRoomCompositionEnd(event) {
            this._addRoomCompEndAt = event.timeStamp;
        },
        onAddRoomEnter(event) {
            event.preventDefault();
            if (window.HubUI.isImeComposing(event, this._addRoomCompEndAt)) {
                return;
            }
            this.addRoom();
        },
        setStatusFilter(target) {
            if (target !== 'all' && this.statusFilter === target) {
                this.statusFilter = 'all';
            } else {
                this.statusFilter = target;
            }
        },
        formatNumber(value) {
            return window.HubUI.formatInteger(value);
        },
        isRoomBusy(liveId) {
            return Boolean(this.busyRooms[liveId]);
        },
        setRoomBusy(liveId, busy) {
            if (busy) {
                this.$set(this.busyRooms, liveId, true);
            } else {
                this.$delete(this.busyRooms, liveId);
            }
        },
        async refreshDashboard(options = {}) {
            if (this.refreshInFlight) return;
            this.refreshInFlight = true;
            try {
                await Promise.all([
                    this.loadRooms(options),
                    this.loadStats(options),
                    this.loadCookieConfig(options)
                ]);
                this.dashboardLoaded = true;
            } finally {
                this.refreshInFlight = false;
            }
        },
        async loadRooms(options = {}) {
            try {
                const { data } = await window.HubUI.requestJson(
                    '/api/rooms',
                    options.background ? { priority: 'low' } : {}
                );
                if (data.rooms) {
                    this.rooms = data.rooms;
                }
            } catch (error) {
                console.error('加载房间列表失败:', error);
            }
        },
        async loadStats(options = {}) {
            try {
                const { ok, data } = await window.HubUI.requestJson(
                    '/api/rooms/stats/summary',
                    options.background ? { priority: 'low' } : {}
                );
                if (ok && data) {
                    this.stats = data;
                }
            } catch (error) {
                console.error('加载统计数据失败:', error);
            }
        },
        async loadProxyConfig() {
            try {
                const { ok, data } = await window.HubUI.requestJson('/api/proxy');
                if (ok && data) {
                    this.proxy = data;
                }
            } catch (error) {
                console.error('加载代理配置失败:', error);
            }
        },
        async loadCookieConfig(options = {}) {
            try {
                const { data } = await window.HubUI.requestJson(
                    '/api/douyin-cookie',
                    options.background ? { priority: 'low' } : {}
                );
                if (!data.health) {
                    data.health = { status: 'unknown', last_check_time: null, last_ok_time: null, last_error: null };
                }
                this.douyinCookie = data;
            } catch (error) {
                console.error('加载Cookie配置失败:', error);
            }
        },
        async checkCookieHealth() {
            if (this.cookieChecking) return;
            this.cookieChecking = true;
            try {
                const { ok, data } = await window.HubUI.requestJson('/api/douyin-cookie/check', {
                    method: 'POST',
                    timeoutMs: 30000
                });
                if (ok) {
                    this.douyinCookie = { ...this.douyinCookie, health: data };
                    window.HubUI.toast(
                        data.status === 'healthy' ? 'Cookie 测活通过' : 'Cookie 当前不可用，请检查',
                        data.status === 'healthy' ? 'success' : 'warning'
                    );
                } else {
                    window.HubUI.toast(data.error || '检测失败', 'error');
                }
            } catch (error) {
                window.HubUI.toast('检测失败: ' + error.message, 'error');
            } finally {
                this.cookieChecking = false;
            }
        },
        openAddModal() {
            this.newRoom = {
                live_id: ''
            };
            this.showAddModal = true;
        },
        closeAddModal() {
            if (!this.addingRoom) {
                this.showAddModal = false;
            }
        },
        openProxyModal() {
            this.showProxyModal = true;
        },
        closeProxyModal() {
            if (!this.savingProxy) {
                this.showProxyModal = false;
            }
        },
        isCookieEntryBusy(cookieId) {
            return Boolean(this.busyCookieEntries[cookieId]);
        },
        setCookieEntryBusy(cookieId, busy) {
            if (busy) {
                this.$set(this.busyCookieEntries, cookieId, true);
            } else {
                this.$delete(this.busyCookieEntries, cookieId);
            }
        },
        applyCookiePoolData(poolData, healthData = null) {
            if (!poolData || typeof poolData !== 'object') return;
            this.cookiePool = {
                ...this.cookiePool,
                ...poolData,
                entries: Array.isArray(poolData.entries) ? poolData.entries : []
            };
            this.cookiePoolSettings = {
                strategy: this.cookiePool.strategy || 'round_robin',
                auto_failover: Boolean(this.cookiePool.auto_failover),
                cooldown_seconds: String(this.cookiePool.cooldown_seconds ?? 300)
            };
            const nextHealth = healthData || poolData.health || this.douyinCookie.health;
            this.douyinCookie = {
                ...this.douyinCookie,
                configured: this.cookiePool.enabled_count > 0 || this.douyinCookie.configured,
                health: nextHealth,
                pool: {
                    strategy: this.cookiePool.strategy,
                    total_count: this.cookiePool.total_count,
                    enabled_count: this.cookiePool.enabled_count,
                    healthy_count: this.cookiePool.healthy_count,
                    suspect_count: this.cookiePool.suspect_count,
                    dead_count: this.cookiePool.dead_count,
                    cooling_count: this.cookiePool.cooling_count
                }
            };
        },
        async loadCookiePool() {
            try {
                const { ok, data } = await window.HubUI.requestJson('/api/cookie-pool');
                if (ok && data) {
                    this.applyCookiePoolData(data, data.health);
                }
            } catch (error) {
                console.error('加载 Cookie 池失败:', error);
            }
        },
        getPoolEntryStatusText(entry) {
            if (!entry.enabled) return '已停用';
            if (entry.in_cooldown) return `冷却中 (${entry.cooldown_remaining_seconds}s)`;
            const map = { healthy: '正常', suspect: '确认中', dead: '已失活', unknown: '未测活' };
            return map[entry.status] || '未知';
        },
        getPoolEntryBadgeClass(entry) {
            if (!entry.enabled) return 'is-stopped';
            if (entry.in_cooldown || entry.status === 'suspect') return 'is-waiting';
            if (entry.status === 'healthy') return 'is-ok';
            if (entry.status === 'dead') return 'is-error';
            return 'is-stopped';
        },
        async saveCookiePoolSettings() {
            if (this.cookiePoolSaving) return;
            const rawCd = String(this.cookiePoolSettings.cooldown_seconds ?? '').trim();
            if (!/^\d+$/.test(rawCd)) {
                window.HubUI.toast('冷却时间必须为非负整数（0-86400 秒）', 'warning');
                return;
            }
            const cooldownSeconds = Number(rawCd);
            if (cooldownSeconds < 0 || cooldownSeconds > 86400) {
                window.HubUI.toast('冷却时间必须在 0-86400 秒之间', 'warning');
                return;
            }
            this.cookiePoolSaving = true;
            try {
                const { ok, data } = await window.HubUI.requestJson('/api/cookie-pool/settings', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        strategy: this.cookiePoolSettings.strategy,
                        auto_failover: Boolean(this.cookiePoolSettings.auto_failover),
                        cooldown_seconds: cooldownSeconds
                    })
                });
                if (ok) {
                    this.applyCookiePoolData(data.pool, data.health);
                    const persistWarn = data.persisted ? '' : '（持久化失败，仅当前运行时生效）';
                    window.HubUI.toast(`轮询策略已保存${persistWarn}`, data.persisted ? 'success' : 'warning');
                } else {
                    window.HubUI.toast(data.error || '保存策略失败', 'error');
                }
            } catch (error) {
                window.HubUI.toast('保存策略失败: ' + error.message, 'error');
            } finally {
                this.cookiePoolSaving = false;
            }
        },
        async addPoolCookie() {
            if (this.cookieSaving) return;
            const cookie = (this.cookieForm.cookie || '').trim();
            if (!cookie) {
                this.cookieFormError = '请粘贴完整的抖音 Cookie 字符串';
                this.$refs.cookieTextarea?.focus();
                return;
            }
            this.cookieFormError = '';
            this.cookieSaving = true;
            try {
                const payload = {
                    label: this.cookieForm.label,
                    cookie,
                    user_agent: this.cookieForm.user_agent || null,
                    proxy_url: this.cookieForm.proxy_url || null,
                    note: this.cookieForm.note,
                    probe_now: Boolean(this.cookieForm.probe_now),
                    rebalance: Boolean(this.cookieForm.rebalance)
                };
                const { ok, data } = await window.HubUI.requestJson('/api/cookie-pool/entries', {
                    method: 'POST',
                    timeoutMs: 30000,
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload)
                });
                if (ok) {
                    this.applyCookiePoolData(data.pool, data.health);
                    this.cookieForm = {
                        ...this.cookieForm,
                        label: '',
                        cookie: '',
                        user_agent: '',
                        proxy_url: '',
                        note: ''
                    };
                    const entryStatus = data.entry?.status;
                    const probeText = this.cookieForm.probe_now
                        ? (entryStatus === 'healthy' ? '，测活通过' : (entryStatus === 'dead' ? '，但测活未通过' : ''))
                        : '';
                    const toastType = entryStatus === 'dead' ? 'warning' : 'success';
                    window.HubUI.toast(`已添加「${data.entry?.label || 'Cookie'}」${probeText}`, toastType, 4200);
                    await this.loadCookieConfig();
                } else {
                    this.cookieFormError = data.error || '添加失败';
                    window.HubUI.toast(data.error || '添加失败', 'error');
                }
            } catch (error) {
                this.cookieFormError = error.message;
                window.HubUI.toast('添加失败: ' + error.message, 'error');
            } finally {
                this.cookieSaving = false;
            }
        },
        async checkPoolEntry(entry) {
            if (!entry || this.isCookieEntryBusy(entry.id)) return;
            this.setCookieEntryBusy(entry.id, true);
            try {
                const { ok, data } = await window.HubUI.requestJson(`/api/cookie-pool/entries/${encodeURIComponent(entry.id)}/check`, {
                    method: 'POST',
                    timeoutMs: 30000
                });
                if (ok) {
                    this.applyCookiePoolData(data.pool, data.health);
                    const status = data.entry?.status;
                    const rotatedText = data.rotated_rooms > 0 ? `，已自动切换 ${data.rotated_rooms} 个房间` : '';
                    window.HubUI.toast(
                        status === 'healthy'
                            ? `「${entry.label}」测活通过`
                            : `「${entry.label}」当前不可用${rotatedText}`,
                        status === 'healthy' ? 'success' : 'warning'
                    );
                } else {
                    window.HubUI.toast(data.error || '测活失败', 'error');
                }
            } catch (error) {
                window.HubUI.toast('测活失败: ' + error.message, 'error');
            } finally {
                this.setCookieEntryBusy(entry.id, false);
            }
        },
        async togglePoolEntry(entry) {
            if (!entry || this.isCookieEntryBusy(entry.id)) return;
            this.setCookieEntryBusy(entry.id, true);
            try {
                const { ok, data } = await window.HubUI.requestJson(`/api/cookie-pool/entries/${encodeURIComponent(entry.id)}`, {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ enabled: !entry.enabled, probe_now: false })
                });
                if (ok) {
                    this.applyCookiePoolData(data.pool, data.health);
                    const actionText = entry.enabled ? '已停用' : '已启用';
                    const rotatedText = data.rotated_rooms > 0 ? `，已切换 ${data.rotated_rooms} 个房间` : '';
                    window.HubUI.toast(`${actionText}「${entry.label}」${rotatedText}`, 'info');
                    await this.loadCookieConfig();
                } else {
                    window.HubUI.toast(data.error || '操作失败', 'error');
                }
            } catch (error) {
                window.HubUI.toast('操作失败: ' + error.message, 'error');
            } finally {
                this.setCookieEntryBusy(entry.id, false);
            }
        },
        async deletePoolEntry(entry) {
            if (!entry || this.isCookieEntryBusy(entry.id)) return;
            const confirmed = await window.HubUI.confirm({
                title: '删除 Cookie',
                message: `确定从轮询池删除「${entry.label}」吗？若该 Cookie 正在挂载直播间，将自动切换到其他可用 Cookie。`,
                confirmText: '确认删除',
                danger: true
            });
            if (!confirmed) return;

            this.setCookieEntryBusy(entry.id, true);
            try {
                const { ok, data } = await window.HubUI.requestJson(`/api/cookie-pool/entries/${encodeURIComponent(entry.id)}`, {
                    method: 'DELETE'
                });
                if (ok) {
                    this.applyCookiePoolData(data.pool, data.health);
                    window.HubUI.toast(`已删除「${entry.label}」`, 'info');
                    await this.loadCookieConfig();
                } else {
                    window.HubUI.toast(data.error || '删除失败', 'error');
                }
            } catch (error) {
                window.HubUI.toast('删除失败: ' + error.message, 'error');
            } finally {
                this.setCookieEntryBusy(entry.id, false);
            }
        },
        async checkAllPoolCookies() {
            if (this.cookieChecking) return;
            if (this.cookiePool.total_count === 0) {
                return this.checkCookieHealth();
            }
            this.cookieChecking = true;
            try {
                const { ok, data } = await window.HubUI.requestJson('/api/cookie-pool/check', {
                    method: 'POST',
                    timeoutMs: 60000
                });
                if (ok) {
                    this.applyCookiePoolData(data.pool, data.health);
                    const healthy = data.pool?.healthy_count || 0;
                    const enabled = data.pool?.enabled_count || 0;
                    window.HubUI.toast(
                        `测活完成：${healthy}/${enabled} 个 Cookie 可用`,
                        healthy > 0 ? 'success' : 'warning'
                    );
                } else {
                    window.HubUI.toast(data.error || '测活失败', 'error');
                }
            } catch (error) {
                window.HubUI.toast('测活失败: ' + error.message, 'error');
            } finally {
                this.cookieChecking = false;
            }
        },
        async rotatePoolRooms() {
            if (this.cookieRotating) return;
            this.cookieRotating = true;
            try {
                const { ok, data } = await window.HubUI.requestJson('/api/cookie-pool/rotate', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ reconnect_active: true })
                });
                if (ok) {
                    this.applyCookiePoolData(data.pool, data.health);
                    window.HubUI.toast(`已按当前策略轮换 ${data.rotated_rooms} 个活跃房间`, 'success');
                } else {
                    window.HubUI.toast(data.error || '轮换失败', 'error');
                }
            } catch (error) {
                window.HubUI.toast('轮换失败: ' + error.message, 'error');
            } finally {
                this.cookieRotating = false;
            }
        },
        openCookieModal() {
            this.cookieForm = {
                label: '',
                cookie: '',
                user_agent: '',
                proxy_url: '',
                note: '',
                probe_now: true,
                rebalance: false,
                reconnect_active: true
            };
            this.cookieFormError = '';
            this.showCookieModal = true;
            this.loadCookieConfig();
            this.loadCookiePool();
        },
        closeCookieModal() {
            if (!this.cookieSaving && !this.cookiePoolSaving) {
                this.showCookieModal = false;
            }
        },
        async updateProxyConfig() {
            if (this.savingProxy) return;
            this.savingProxy = true;
            try {
                const { ok, data } = await window.HubUI.requestJson('/api/proxy', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(this.proxy)
                });

                if (ok) {
                    this.proxy = data;
                    this.savingProxy = false;
                    this.closeProxyModal();
                    window.HubUI.toast('代理配置已更新（新连接立即生效，已接入房间需重启监控）', 'success', 4200);
                } else {
                    window.HubUI.toast(data.error || '更新失败', 'error');
                }
            } catch (error) {
                window.HubUI.toast('更新失败: ' + error.message, 'error');
            } finally {
                this.savingProxy = false;
            }
        },
        async loadRetentionConfig() {
            try {
                const { ok, data } = await window.HubUI.requestJson('/api/settings/retention');
                if (ok && typeof data.retention_days === 'number') {
                    this.retention.days = data.retention_days;
                    this.retention.loaded = true;
                }
            } catch (error) {
                console.error('加载数据保留配置失败:', error);
            }
        },
        openRetentionModal() {
            this.retentionForm.days = this.retention.days;
            this.showRetentionModal = true;
            this.loadRetentionConfig().then(() => {
                if (!this.savingRetention) {
                    this.retentionForm.days = this.retention.days;
                }
            });
        },
        closeRetentionModal() {
            if (!this.savingRetention) {
                this.showRetentionModal = false;
            }
        },
        async saveRetentionConfig() {
            if (this.savingRetention) return;
            const days = Number(this.retentionForm.days);
            if (!Number.isInteger(days) || days < 0 || days > 3650) {
                window.HubUI.toast('请输入 0 到 3650 之间的整数（0 表示永久保留）', 'warning');
                return;
            }

            this.savingRetention = true;
            try {
                const { ok, data } = await window.HubUI.requestJson('/api/settings/retention', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ retention_days: days })
                });
                if (ok) {
                    this.retention.days = data.retention_days;
                    this.retention.loaded = true;
                    this.onboardingRetentionReviewed = true;
                    writeStorageFlag(ONBOARDING_RETENTION_ACK_KEY, true);
                    this.savingRetention = false;
                    this.closeRetentionModal();
                    const persistNote = data.persisted ? '' : '（写入 .env 失败，仅当前运行时生效）';
                    const summary = data.retention_days === 0
                        ? '已设置为永久保留明细，已停止自动清理'
                        : `已设置为保留近 ${data.retention_days} 天明细`;
                    window.HubUI.toast(`${summary}${persistNote}`, data.persisted ? 'success' : 'warning', 4200);
                } else {
                    window.HubUI.toast(data.error || '保存失败', 'error');
                }
            } catch (error) {
                window.HubUI.toast('保存失败: ' + error.message, 'error');
            } finally {
                this.savingRetention = false;
            }
        },
        dismissOnboardingChecklist() {
            this.onboardingDismissed = true;
            this.onboardingChecklistForceShow = false;
            writeStorageFlag(ONBOARDING_DISMISSED_KEY, true);
            window.HubUI.toast('已收起配置清单，随时可点击右上角「使用指引」重新查看', 'info', 3600);
        },
        openOnboardingGuide() {
            if (this.tourActive) {
                this.endTour();
                return;
            }
            this.startTour(0, { returnFocusEl: this.$refs.guideTriggerBtn });
        },
        supportsNativeTourAnchor() {
            return Boolean(
                window.CSS?.supports?.('position-area: block-end') &&
                window.CSS?.supports?.('anchor-name: --hub-tour-target')
            );
        },
        clearTourAnchor() {
            if (this._activeTourTargetEl) {
                this._activeTourTargetEl.removeAttribute('data-tour-anchor');
                this._activeTourTargetEl = null;
            }
        },
        setupTourListeners() {
            if (this._tourBound) return;
            this._tourBound = true;
            this._tourKeyHandler = (event) => {
                if (!this.tourActive) return;
                if (event.key === 'Escape') {
                    event.preventDefault();
                    this.endTour();
                    return;
                }
                const tag = event.target?.tagName;
                if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
                if (event.key === 'ArrowRight') {
                    event.preventDefault();
                    this.nextTourStep();
                } else if (event.key === 'ArrowLeft') {
                    event.preventDefault();
                    this.prevTourStep();
                }
            };
            this._tourViewportHandler = () => {
                if (!this.tourActive) return;
                if (this._tourPositionRaf) {
                    window.cancelAnimationFrame(this._tourPositionRaf);
                }
                this._tourPositionRaf = window.requestAnimationFrame(() => {
                    this._tourPositionRaf = null;
                    this.positionTourOverlay();
                });
            };
            document.addEventListener('keydown', this._tourKeyHandler);
            window.addEventListener('resize', this._tourViewportHandler);
            window.addEventListener('scroll', this._tourViewportHandler, true);
        },
        teardownTourListeners() {
            if (!this._tourBound) return;
            this._tourBound = false;
            if (this._tourPositionRaf) {
                window.cancelAnimationFrame(this._tourPositionRaf);
                this._tourPositionRaf = null;
            }
            if (this._tourKeyHandler) {
                document.removeEventListener('keydown', this._tourKeyHandler);
            }
            if (this._tourViewportHandler) {
                window.removeEventListener('resize', this._tourViewportHandler);
                window.removeEventListener('scroll', this._tourViewportHandler, true);
            }
        },
        startTour(stepIndex = 0, options = {}) {
            this._tourReturnFocusEl = options.returnFocusEl || document.activeElement || this.$refs.guideTriggerBtn;
            this.tourStepIndex = Math.max(0, Math.min(stepIndex, this.tourSteps.length - 1));
            this.tourActive = true;
            this.setupTourListeners();
            this.$nextTick(() => {
                this.activateTourStep({ focusPrimary: true });
            });
        },
        activateTourStep({ focusPrimary = false } = {}) {
            this.clearTourAnchor();
            const step = this.currentTourStep;
            const targetEl = step?.selector ? document.querySelector(step.selector) : null;
            if (targetEl) {
                const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches;
                targetEl.scrollIntoView({
                    behavior: reduced ? 'auto' : 'smooth',
                    block: 'nearest',
                    inline: 'nearest'
                });
                targetEl.setAttribute('data-tour-anchor', 'active');
                this._activeTourTargetEl = targetEl;
            }

            const popoverEl = this.$refs.tourPopover;
            const useCssAnchor = Boolean(
                targetEl &&
                window.innerWidth > 640 &&
                this.supportsNativeTourAnchor() &&
                typeof popoverEl?.showPopover === 'function'
            );
            this.tourAnchorMode = useCssAnchor ? 'css' : 'js';
            if (useCssAnchor) {
                this.tourPopoverFallbackStyle = null;
            }

            if (popoverEl) {
                popoverEl.removeAttribute('data-closing');
                if (typeof popoverEl.showPopover === 'function') {
                    try {
                        if (!popoverEl.matches(':popover-open')) {
                            popoverEl.showPopover();
                        }
                    } catch {
                        popoverEl.classList.add('is-fallback-open');
                    }
                } else {
                    popoverEl.classList.add('is-fallback-open');
                }
            }

            this.positionTourOverlay();
            window.setTimeout(() => {
                if (this.tourActive) {
                    this.positionTourOverlay();
                }
            }, 220);

            if (focusPrimary) {
                this.$nextTick(() => {
                    this.$refs.tourPrimaryBtn?.focus();
                });
            }
        },
        positionTourOverlay() {
            const targetEl = this._activeTourTargetEl;
            const popoverEl = this.$refs.tourPopover;
            if (!targetEl || !document.body.contains(targetEl)) {
                this.tourSpotlightStyle = null;
                return;
            }

            const rect = targetEl.getBoundingClientRect();
            const pad = 6;
            this.tourSpotlightStyle = {
                top: `${Math.max(4, rect.top - pad)}px`,
                left: `${Math.max(4, rect.left - pad)}px`,
                width: `${Math.max(24, rect.width + pad * 2)}px`,
                height: `${Math.max(24, rect.height + pad * 2)}px`
            };

            const shouldUseCssAnchor = Boolean(
                window.innerWidth > 640 &&
                this.supportsNativeTourAnchor() &&
                typeof popoverEl?.showPopover === 'function'
            );
            this.tourAnchorMode = shouldUseCssAnchor ? 'css' : 'js';
            if (shouldUseCssAnchor) {
                this.tourPopoverFallbackStyle = null;
                return;
            }
            if (!popoverEl) {
                return;
            }

            const vw = window.innerWidth;
            const vh = window.innerHeight;
            const margin = 12;
            const gap = 12;
            const popWidth = Math.min(368, vw - margin * 2);
            const popHeight = Math.min(popoverEl.offsetHeight || 220, vh - margin * 2);

            if (vw <= 640) {
                this.tourPopoverFallbackStyle = {
                    inset: 'auto',
                    margin: '0',
                    left: `${margin}px`,
                    right: `${margin}px`,
                    bottom: `${margin}px`,
                    top: 'auto'
                };
                return;
            }

            let top = rect.bottom + gap;
            if (top + popHeight > vh - margin && rect.top - gap - popHeight >= margin) {
                top = rect.top - gap - popHeight;
            } else {
                top = Math.max(margin, Math.min(top, vh - popHeight - margin));
            }

            let left = rect.left;
            if (left + popWidth > vw - margin) {
                left = vw - popWidth - margin;
            }
            left = Math.max(margin, left);

            this.tourPopoverFallbackStyle = {
                inset: 'auto',
                margin: '0',
                top: `${Math.round(top)}px`,
                left: `${Math.round(left)}px`
            };
        },
        nextTourStep() {
            if (!this.tourActive) return;
            if (this.tourStepIndex < this.tourSteps.length - 1) {
                this.tourStepIndex += 1;
                this.$nextTick(() => {
                    this.activateTourStep({ focusPrimary: true });
                });
            } else {
                this.endTour();
            }
        },
        prevTourStep() {
            if (!this.tourActive || this.tourStepIndex <= 0) return;
            this.tourStepIndex -= 1;
            this.$nextTick(() => {
                this.activateTourStep({ focusPrimary: true });
            });
        },
        async triggerTourStepAction() {
            const action = this.currentTourStep?.action;
            await this.endTour({ restoreFocus: false });
            if (action === 'addRoom') {
                this.openAddModal();
            } else if (action === 'cookie') {
                this.openCookieModal();
            } else if (action === 'retention') {
                this.openRetentionModal();
            } else if (action === 'proxy') {
                this.openProxyModal();
            }
        },
        async endTour({ restoreFocus = true } = {}) {
            if (!this.tourActive) return;
            const popoverEl = this.$refs.tourPopover;
            const returnEl = this._tourReturnFocusEl;
            this.teardownTourListeners();
            this.tourSpotlightStyle = null;
            await window.HubUI.hideTopLayerPopover(popoverEl);
            this.clearTourAnchor();
            this.tourActive = false;
            this.tourPopoverFallbackStyle = null;
            this._tourReturnFocusEl = null;
            if (restoreFocus && returnEl && typeof returnEl.focus === 'function' && document.body.contains(returnEl)) {
                returnEl.focus();
            }
        },
        async updateCookieConfig() {
            if (this.cookieSaving) return;
            const cookie = (this.cookieForm.cookie || '').trim();
            if (!cookie) {
                window.HubUI.toast('请粘贴完整 Cookie；如需清空请点击“清空 Cookie”', 'warning');
                return;
            }

            this.cookieSaving = true;
            try {
                const { ok, data } = await window.HubUI.requestJson('/api/douyin-cookie', {
                    method: 'POST',
                    timeoutMs: 30000,
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        cookie,
                        reconnect_active: this.cookieForm.reconnect_active
                    })
                });

                if (ok) {
                    this.douyinCookie = {
                        configured: data.configured,
                        length: data.length,
                        health: data.health || this.douyinCookie.health
                    };
                    this.cookieForm.cookie = '';
                    this.cookieSaving = false;
                    this.closeCookieModal();
                    const persistText = data.persisted ? '' : '；但写入 .env 失败';
                    const healthText = data.health?.status === 'healthy'
                        ? '，测活通过' : (data.health?.status === 'dead' ? '，但测活未通过' : '');
                    const toastType = data.health?.status === 'dead' ? 'warning' : 'success';
                    window.HubUI.toast(`Cookie 已更新（同步 ${data.updated_rooms} 个房间${healthText}${persistText}）`, toastType, 4500);
                } else {
                    window.HubUI.toast(data.error || '更新失败', 'error');
                }
            } catch (error) {
                window.HubUI.toast('更新失败: ' + error.message, 'error');
            } finally {
                this.cookieSaving = false;
            }
        },
        async clearCookieConfig() {
            if (this.cookieSaving) return;
            const confirmed = await window.HubUI.confirm({
                title: '清空抖音 Cookie',
                message: '清空后可能无法接收直播间礼物消息，确定要清空吗？',
                confirmText: '确认清空',
                danger: true
            });
            if (!confirmed) return;

            this.cookieSaving = true;
            try {
                const { ok, data } = await window.HubUI.requestJson('/api/douyin-cookie', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        cookie: '',
                        reconnect_active: this.cookieForm.reconnect_active
                    })
                });

                if (ok) {
                    this.douyinCookie = {
                        configured: data.configured,
                        length: data.length,
                        health: data.health || this.douyinCookie.health,
                        pool: null
                    };
                    this.cookieForm.cookie = '';
                    this.cookieSaving = false;
                    await this.loadCookiePool();
                    this.closeCookieModal();
                    window.HubUI.toast(`Cookie 已清空（同步 ${data.updated_rooms} 个房间）`, 'info');
                } else {
                    window.HubUI.toast(data.error || '清空失败', 'error');
                }
            } catch (error) {
                window.HubUI.toast('清空失败: ' + error.message, 'error');
            } finally {
                this.cookieSaving = false;
            }
        },
        async addRoom() {
            if (this.addingRoom) return;
            const extracted = window.HubUI.extractLiveId(this.newRoom.live_id);
            const liveId = extracted.liveId;
            if (!liveId) {
                window.HubUI.toast('请输入直播间 ID 或粘贴直播间链接', 'warning');
                return;
            }

            this.addingRoom = true;
            try {
                const { ok, data } = await window.HubUI.requestJson('/api/rooms', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ live_id: liveId })
                });

                if (ok) {
                    this.addingRoom = false;
                    this.closeAddModal();
                    window.HubUI.toast(`已添加直播间 ${liveId} 并启动监控`, 'success');
                    await this.refreshDashboard();
                } else {
                    window.HubUI.toast(data.error || '添加失败', 'error');
                }
            } catch (error) {
                window.HubUI.toast('添加失败: ' + error.message, 'error');
            } finally {
                this.addingRoom = false;
            }
        },
        async startRoom(liveId) {
            if (this.isRoomBusy(liveId)) return;
            this.setRoomBusy(liveId, true);
            try {
                const { ok, data } = await window.HubUI.requestJson(`/api/rooms/${encodeURIComponent(liveId)}/start`, {
                    method: 'POST'
                });

                if (ok) {
                    window.HubUI.toast(`已启动房间 ${liveId} 监控`, 'success');
                    await this.refreshDashboard();
                } else {
                    window.HubUI.toast(data.error || '启动失败', 'error');
                }
            } catch (error) {
                window.HubUI.toast('启动失败: ' + error.message, 'error');
            } finally {
                this.setRoomBusy(liveId, false);
            }
        },
        async stopRoom(liveId) {
            if (this.isRoomBusy(liveId)) return;
            const confirmed = await window.HubUI.confirm({
                title: '停止房间监控',
                message: `确定要停止监控直播间 ${liveId} 吗？`,
                confirmText: '停止监控',
                danger: true
            });
            if (!confirmed) return;

            this.setRoomBusy(liveId, true);
            try {
                const { ok, data } = await window.HubUI.requestJson(`/api/rooms/${encodeURIComponent(liveId)}/stop`, {
                    method: 'POST'
                });

                if (ok) {
                    window.HubUI.toast(`已停止房间 ${liveId} 监控`, 'info');
                    await this.refreshDashboard();
                } else {
                    window.HubUI.toast(data.error || '停止失败', 'error');
                }
            } catch (error) {
                window.HubUI.toast('停止失败: ' + error.message, 'error');
            } finally {
                this.setRoomBusy(liveId, false);
            }
        },
        async archiveRoom(roomOrLiveId) {
            const liveId = typeof roomOrLiveId === 'string' ? roomOrLiveId : roomOrLiveId.live_id;
            const label = typeof roomOrLiveId === 'string' ? liveId : (roomOrLiveId.anchor_name || roomOrLiveId.live_id);
            if (this.isRoomBusy(liveId)) return;

            const confirmed = await window.HubUI.confirm({
                title: '归档直播间',
                message: `确定要归档「${label}」吗？归档后会从主页控制台移出，历史弹幕、礼物和统计数据全部保留，可在“归档管理”查看或恢复。`,
                confirmText: '确认归档',
                danger: true
            });
            if (!confirmed) return;

            this.setRoomBusy(liveId, true);
            try {
                const { ok, data } = await window.HubUI.requestJson(`/api/rooms/${encodeURIComponent(liveId)}`, {
                    method: 'DELETE'
                });

                if (ok) {
                    window.HubUI.toast(`已归档「${label}」`, 'success');
                    await this.refreshDashboard();
                } else {
                    window.HubUI.toast(data.error || '归档失败', 'error');
                }
            } catch (error) {
                window.HubUI.toast('归档失败: ' + error.message, 'error');
            } finally {
                this.setRoomBusy(liveId, false);
            }
        },
        goToRoom(liveId) {
            window.location.href = `/room/${encodeURIComponent(liveId)}`;
        },
        getMonitorBadgeClass(roomOrStatus) {
            const status = typeof roomOrStatus === 'string'
                ? roomOrStatus
                : roomOrStatus?.status;
            switch (status) {
                case 'monitoring': return 'is-live';
                case 'offline':
                case 'waiting': return 'is-waiting';
                case 'error': return 'is-error';
                default: return 'is-stopped';
            }
        },
        getMonitorStatusText(roomOrStatus) {
            const status = typeof roomOrStatus === 'string'
                ? roomOrStatus
                : roomOrStatus?.status;
            switch (status) {
                case 'monitoring': return '运行中';
                case 'offline':
                case 'waiting': return '等待开播';
                case 'stopped': return '已停止';
                case 'error': return '异常';
                default: return '未知';
            }
        },
        getRoomStatusNote(room) {
            if (!room?.error_message) {
                return '';
            }
            if (['offline', 'waiting', 'error'].includes(room.status)) {
                return room.error_message;
            }
            return '';
        },
        getRoomStatusNoteClass(room) {
            if (!room) {
                return '';
            }
            return room.status === 'error' ? 'is-danger' : 'is-warning';
        },
        getIsMonitoring(room) {
            return room.is_monitor_alive === true;
        }
    }
});
