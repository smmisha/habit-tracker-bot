// Инициализация Telegram WebApp SDK
const tg = window.Telegram?.WebApp;
if (tg) {
    tg.expand(); // Разворачиваем на весь экран
    tg.ready();
    try {
        if (typeof tg.setHeaderColor === 'function') tg.setHeaderColor('#0b0c10');
        if (typeof tg.setBackgroundColor === 'function') tg.setBackgroundColor('#0b0c10');
    } catch (e) {
        console.debug('Telegram theme color sync skipped:', e);
    }
}

// Функции тактильного виброотклика (Haptic Feedback: Telegram или нативный мост PurePath)
function hasTelegramHaptic() {
    return Boolean(tg && tg.initData && tg.HapticFeedback);
}

function hapticImpact(style = 'light') {
    try {
        if (hasTelegramHaptic() && typeof tg.HapticFeedback.impactOccurred === 'function') {
            tg.HapticFeedback.impactOccurred(style);
        } else if (window.__PUREPATH_NATIVE__ || window.webkit?.messageHandlers?.purepath) {
            notifyNative({ type: 'haptic', kind: 'impact', style });
        }
    } catch (e) {
        console.debug('Haptic impact error:', e);
    }
}

function hapticSelection() {
    try {
        if (hasTelegramHaptic() && typeof tg.HapticFeedback.selectionChanged === 'function') {
            tg.HapticFeedback.selectionChanged();
        } else if (window.__PUREPATH_NATIVE__ || window.webkit?.messageHandlers?.purepath) {
            notifyNative({ type: 'haptic', kind: 'selection' });
        }
    } catch (e) {
        console.debug('Haptic selection error:', e);
    }
}

function hapticNotification(type = 'success') {
    try {
        if (hasTelegramHaptic() && typeof tg.HapticFeedback.notificationOccurred === 'function') {
            tg.HapticFeedback.notificationOccurred(type);
        } else if (window.__PUREPATH_NATIVE__ || window.webkit?.messageHandlers?.purepath) {
            notifyNative({ type: 'haptic', kind: 'notification', style: type });
        }
    } catch (e) {
        console.debug('Haptic notification error:', e);
    }
}

const TOKEN_FORMAT_RE = /^pp1\.\d+\.\d+\.[0-9a-f]{32}$/i;
const OFFLINE_SNAPSHOT_KEY = 'purepath_offline_snapshot';

function consumeUrlToken() {
    let foundToken = '';
    let newSearch = window.location.search || '';
    let newHash = window.location.hash || '';
    let changed = false;

    const searchParams = new URLSearchParams(newSearch);
    const searchToken = (searchParams.get('token') || '').trim();
    if (TOKEN_FORMAT_RE.test(searchToken)) {
        foundToken = searchToken;
        searchParams.delete('token');
        const qs = searchParams.toString();
        newSearch = qs ? `?${qs}` : '';
        changed = true;
    }

    if (newHash.startsWith('#token=')) {
        const hashParams = new URLSearchParams(newHash.slice(1));
        const hashToken = (hashParams.get('token') || '').trim();
        if (TOKEN_FORMAT_RE.test(hashToken)) {
            if (!foundToken) foundToken = hashToken;
            hashParams.delete('token');
            const hs = hashParams.toString();
            newHash = hs ? `#${hs}` : '';
            changed = true;
        }
    } else if (newHash.startsWith('#intercept')) {
        const qIdx = newHash.indexOf('?');
        if (qIdx >= 0) {
            const hp = new URLSearchParams(newHash.slice(qIdx + 1));
            const hashToken = (hp.get('token') || '').trim();
            if (TOKEN_FORMAT_RE.test(hashToken)) {
                if (!foundToken) foundToken = hashToken;
                hp.delete('token');
                const hqs = hp.toString();
                newHash = hqs ? `#intercept?${hqs}` : '#intercept';
                changed = true;
            }
        }
        const rawSuffix = newHash;
        const tokIdx = rawSuffix.indexOf('#token=');
        if (tokIdx >= 0) {
            const candidate = rawSuffix.slice(tokIdx + 7).split('&')[0].trim();
            if (TOKEN_FORMAT_RE.test(candidate)) {
                if (!foundToken) foundToken = candidate;
                newHash = rawSuffix.slice(0, tokIdx);
                changed = true;
            }
        }
    }

    if (foundToken) {
        setAppToken(foundToken);
    }
    if (changed && window.history && typeof window.history.replaceState === 'function') {
        const cleanUrl = `${window.location.pathname}${newSearch}${newHash}`;
        window.history.replaceState(null, '', cleanUrl);
    }
}

function saveOfflineSnapshot(data) {
    if (!data || typeof data !== 'object') return;
    try {
        const snapshot = {
            streak_str: data.streak_str || '',
            total_relapses: data.total_relapses ?? null,
            plans: data.plans || null,
            quote: data.quote || '',
            updated_at: Date.now()
        };
        localStorage.setItem(OFFLINE_SNAPSHOT_KEY, JSON.stringify(snapshot));
    } catch (e) {
        console.debug('Offline snapshot save skipped:', e);
    }
}

function loadOfflineSnapshot() {
    try {
        const raw = localStorage.getItem(OFFLINE_SNAPSHOT_KEY);
        if (!raw) return null;
        return JSON.parse(raw);
    } catch (e) {
        return null;
    }
}

function hydrateOfflineSnapshot(snap) {
    if (!snap || typeof snap !== 'object') return;
    if (snap.plans) {
        renderPlans(snap.plans);
    }
    const streakEl = document.getElementById('current-streak');
    if (streakEl && snap.streak_str) {
        streakEl.textContent = snap.streak_str;
    }
    const relapsesEl = document.getElementById('total-relapses');
    if (relapsesEl && snap.total_relapses !== undefined && snap.total_relapses !== null) {
        relapsesEl.textContent = String(snap.total_relapses);
    }
    const quoteEl = document.getElementById('daily-quote');
    if (quoteEl && snap.quote) {
        quoteEl.textContent = snap.quote;
    }
}

function setOfflineBannerVisible(visible) {
    document.getElementById('offline-status-banner')?.classList.toggle('hidden', !visible);
}

// Управление токеном приложения PurePath (для работы на iPhone вне Telegram)
const APP_TOKEN_STORAGE_KEY = 'purepath_app_token';

function getAppToken() {
    if (typeof window.__PUREPATH_TOKEN__ === 'string' && window.__PUREPATH_TOKEN__.trim()) {
        return window.__PUREPATH_TOKEN__.trim();
    }
    try {
        return (localStorage.getItem(APP_TOKEN_STORAGE_KEY) || '').trim();
    } catch (e) {
        return '';
    }
}

function setAppToken(token) {
    const clean = (token || '').trim();
    window.__PUREPATH_TOKEN__ = clean;
    try {
        if (clean) {
            localStorage.setItem(APP_TOKEN_STORAGE_KEY, clean);
        } else {
            localStorage.removeItem(APP_TOKEN_STORAGE_KEY);
        }
    } catch (e) {
        console.debug('localStorage skipped:', e);
    }
    notifyNative({ type: clean ? 'saveToken' : 'clearToken', token: clean });
}

function notifyNative(payload) {
    try {
        window.webkit?.messageHandlers?.purepath?.postMessage(payload);
    } catch (e) {
        console.debug('Native bridge skipped:', e);
    }
}

// Обертка над fetch для автоматической передачи Telegram initData или PurePath токена в заголовках
async function apiFetch(url, options = {}) {
    const headers = options.headers ? { ...options.headers } : {};
    if (tg && tg.initData) {
        headers['X-Telegram-Init-Data'] = tg.initData;
    } else {
        const appToken = getAppToken();
        if (appToken) {
            headers['X-App-Token'] = appToken;
        }
    }
    return fetch(url, { ...options, headers });
}

// Навигация и нативная кнопка «Назад» в Telegram
function updateBackButton() {
    if (!tg || !tg.BackButton) return;

    const activeTab = document.querySelector('.tab-content.active')?.id;

    if (activeTab === 'tab-dashboard') {
        tg.BackButton.hide();
    } else {
        tg.BackButton.show();
    }
}

function handleNativeBack() {
    hapticImpact('light');

    const activeTab = document.querySelector('.tab-content.active')?.id;

    // 1. Если открыта вкладка «Дневник» -> возврат на дашборд
    if (activeTab === 'tab-journal') {
        switchTab('dashboard');
        updateBackButton();
        return;
    }

    // 2. Если открыта вкладка «SOS» -> плавный возврат по глубине шагов
    if (activeTab === 'tab-sos') {
        // Форма фиксации срыва
        const relapseForm = document.getElementById('relapse-form');
        if (relapseForm && !relapseForm.classList.contains('hidden')) {
            relapseForm.classList.add('hidden');
            updateBackButton();
            return;
        }

        // Раунд 3: Напарник -> возврат в Раунд 2
        const stepPartner = document.getElementById('spiritual-step-partner');
        if (stepPartner && !stepPartner.classList.contains('hidden')) {
            stepPartner.classList.add('hidden');
            document.getElementById('spiritual-step-round2')?.classList.remove('hidden');
            updateBackButton();
            return;
        }

        // Раунд 2: Углубленное чтение -> возврат в Раунд 1
        const stepRound2 = document.getElementById('spiritual-step-round2');
        if (stepRound2 && !stepRound2.classList.contains('hidden')) {
            stepRound2.classList.add('hidden');
            document.getElementById('spiritual-step-study')?.classList.remove('hidden');
            updateBackButton();
            return;
        }

        // Раунд 1: Изучение статьи -> возврат к выбору темы искушения
        const stepStudy = document.getElementById('spiritual-step-study');
        if (stepStudy && !stepStudy.classList.contains('hidden')) {
            stepStudy.classList.add('hidden');
            document.getElementById('spiritual-step-select')?.classList.remove('hidden');
            updateBackButton();
            return;
        }

        // Блок духовной помощи (выбор темы) -> возврат к базовым советам SOS
        const spiritualContent = document.getElementById('sos-spiritual-content');
        if (spiritualContent && !spiritualContent.classList.contains('hidden')) {
            spiritualContent.classList.add('hidden');
            document.getElementById('panic-relapse-section')?.classList.remove('hidden');
            document.getElementById('sos-dynamic-content')?.classList.remove('hidden');
            updateBackButton();
            return;
        }

        // Базовые советы SOS -> возврат на начальный экран SOS
        const dynamicContent = document.getElementById('sos-dynamic-content');
        if (dynamicContent && !dynamicContent.classList.contains('hidden')) {
            dynamicContent.classList.add('hidden');
            document.getElementById('sos-start-screen')?.classList.remove('hidden');
            updateBackButton();
            return;
        }

        // Начальный экран SOS -> возврат на дашборд
        switchTab('dashboard');
        updateBackButton();
        return;
    }

    // Резервный возврат на дашборд
    switchTab('dashboard');
    updateBackButton();
}

// Регистрируем слушатель нативной кнопки «Назад»
if (tg && tg.BackButton) {
    try {
        tg.BackButton.onClick(handleNativeBack);
    } catch (e) {
        console.debug('BackButton registration error:', e);
    }
}

// Пользователя сервер определяет только по подписанному initData (заголовок ставит apiFetch)
const NO_ACCESS_TEXT = 'Откройте приложение заново через бота в Telegram';

let relapseSource = 'direct'; // 'direct' или 'panic'

// Уведомления (Toast)
function showToast(message, type = 'success') {
    const container = document.getElementById('toast-container');
    const toast = document.createElement('div');
    toast.className = `toast ${type}`;
    
    let icon = '✅';
    if (type === 'error') icon = '❌';
    if (type === 'info') icon = 'ℹ️';
    
    toast.innerHTML = `<span>${icon}</span> <span>${message}</span>`;
    container.appendChild(toast);
    
    setTimeout(() => {
        toast.style.transition = 'opacity 0.25s ease, transform 0.25s ease';
        toast.style.opacity = '0';
        toast.style.transform = 'translateY(-12px)';
        setTimeout(() => toast.remove(), 260);
    }, 3000);
}

// Переключение вкладок (Tabs Routing)
function switchTab(tabId) {
    hapticSelection();

    // Скрываем все вкладки
    document.querySelectorAll('.tab-content').forEach(el => el.classList.remove('active'));
    // Убираем активный класс у кнопок
    document.querySelectorAll('.nav-item').forEach(el => el.classList.remove('active'));
    
    // Показываем целевую вкладку
    const targetTab = document.getElementById(`tab-${tabId}`);
    if (targetTab) {
        targetTab.classList.add('active');
    }
    
    // Делаем кнопку меню активной
    const targetBtn = document.querySelector(`.nav-item[data-tab="${tabId}"]`);
    if (targetBtn) {
        targetBtn.classList.add('active');
    }
    
    // Обновляем заголовки
    const headerTitle = document.getElementById('header-title');
    if (tabId === 'dashboard') {
        headerTitle.textContent = 'DASHBOARD';
    } else if (tabId === 'journal') {
        headerTitle.textContent = 'ДНЕВНИК';
    } else if (tabId === 'sos') {
        headerTitle.textContent = 'HELP / SOS';
        notifySosOpened();
    }

    updateBackButton();
}

// Слушатели для Bottom Nav
document.querySelectorAll('.nav-item').forEach(button => {
    button.addEventListener('click', () => {
        const tabId = button.getAttribute('data-tab');
        switchTab(tabId);
    });
});

// Проверяем GET-параметр tab или start_param для автоматического перехода
function checkDefaultTab() {
    let tabParam = null;
    
    // Сначала пробуем получить из initDataUnsafe.start_param (для нативных ссылок t.me/bot/app?startapp=xxx)
    if (tg?.initDataUnsafe?.start_param) {
        tabParam = tg.initDataUnsafe.start_param;
    }
    
    // Если нет, пробуем получить из GET-параметра URL
    if (!tabParam) {
        const urlParams = new URLSearchParams(window.location.search);
        tabParam = urlParams.get('tab');
    }
    
    if (tabParam && ['dashboard', 'journal', 'sos'].includes(tabParam)) {
        switchTab(tabParam);
    } else {
        switchTab('dashboard');
    }
}

// Загрузка всей статистики и данных с бэкенда
async function loadAllData() {
    const pairingCard = document.getElementById('app-pairing-card');
    try {
        const hasAuth = Boolean((tg && tg.initData) || getAppToken());
        const response = hasAuth ? await apiFetch('/api/stats') : null;
        if (!response || response.status === 401) {
            setOfflineBannerVisible(false);
            if (!tg?.initData) {
                pairingCard?.classList.remove('hidden');
                document.getElementById('header-subtitle').textContent = 'Подключите профиль через команду /app в боте';
                document.getElementById('daily-quote').textContent = 'После ввода токена из /app все данные синхронизируются с Telegram.';
                return;
            }
            document.getElementById('header-subtitle').textContent = NO_ACCESS_TEXT;
            document.getElementById('daily-quote').textContent = 'Личные данные видны только вам и только из Telegram.';
            showToast(NO_ACCESS_TEXT, 'error');
            return;
        }
        pairingCard?.classList.add('hidden');
        if (!response.ok) {
            throw new Error(`Ошибка: ${response.status}`);
        }
        
        const data = await response.json();
        setOfflineBannerVisible(false);
        saveOfflineSnapshot(data);
        
        // 1. Сводка заголовка
        document.getElementById('header-subtitle').textContent = `Ваш стрик чистоты: ${data.streak_str || '0 дней'}`;
        
        // 2. Рендер дашборда
        renderRecoveryTask(data.recovery_task);
        renderTiming(data.relapse_timing);
        renderIdleStats(data.idle_time);
        renderPlans(data.plans);
        renderDailyVerseUI(data.daily_verse);
        renderStats(data);
        renderCalendar(data.calendar_days);
        renderChart(data.triggers);
        
        // 2.5. Рендер цитаты
        if (data.quote) {
            document.getElementById('daily-quote').textContent = data.quote;
        }
        
        // 3. Рендер истории дневника
        renderJournalHistory(data.journal_history);
        
    } catch (error) {
        console.error('Ошибка загрузки данных:', error);
        const snap = loadOfflineSnapshot();
        if (snap) {
            hydrateOfflineSnapshot(snap);
        }
        setOfflineBannerVisible(true);
        document.getElementById('header-subtitle').textContent = snap?.streak_str
            ? `Офлайн-режим • серия: ${snap.streak_str}`
            : 'Офлайн-режим • защита и SOS доступны';
        showToast('Нет связи с сервером — включён офлайн-режим', 'info');
    }
}

// Задание после срыва: статья и пересказ
let recoveryTaskId = null;

function renderRecoveryTask(task) {
    const card = document.getElementById('recovery-task-card');
    const done = document.getElementById('recovery-task-done');
    if (!task) {
        // Только что выполненное задание остается на экране с отметкой «Выполнено»
        if (done.classList.contains('hidden')) card.classList.add('hidden');
        return;
    }

    // Набранный текст сохраняется, пока задание то же самое
    if (recoveryTaskId !== task.id) {
        document.getElementById('recovery-summary-input').value = '';
        document.getElementById('recovery-feedback').classList.add('hidden');
    }
    recoveryTaskId = task.id;

    const link = document.getElementById('recovery-task-link');
    link.textContent = `${task.title} ↗`;
    link.href = task.url;

    const deadline = document.getElementById('recovery-task-deadline');
    deadline.textContent = task.overdue
        ? 'Срок вышел. Задание всё ещё можно выполнить.'
        : `Прочитай статью и напиши пересказ: осталось ${task.hours_left} ч.`;

    deadline.classList.remove('hidden');
    done.classList.add('hidden');
    document.getElementById('recovery-task-form').classList.remove('hidden');
    card.classList.remove('hidden');
}

document.getElementById('recovery-task-link').addEventListener('click', (e) => {
    if (tg && typeof tg.openLink === 'function') {
        e.preventDefault();
        tg.openLink(e.currentTarget.href);
    }
});

document.getElementById('btn-save-recovery').addEventListener('click', async () => {
    const btn = document.getElementById('btn-save-recovery');
    const input = document.getElementById('recovery-summary-input');
    const feedback = document.getElementById('recovery-feedback');

    btn.disabled = true;
    btn.querySelector('.spinner').classList.remove('hidden');
    btn.querySelector('.btn-text').textContent = 'Сохранение...';
    feedback.classList.add('hidden');

    try {
        const response = await apiFetch('/api/recovery_task', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ task_id: recoveryTaskId, summary: input.value.trim() })
        });
        const resData = await response.json();

        if (response.ok && resData.success) {
            hapticNotification('success');
            const done = document.getElementById('recovery-task-done');
            done.textContent = resData.late ? 'Выполнено ✅ Засчитано с опозданием.' : 'Выполнено ✅';
            done.classList.remove('hidden');
            document.getElementById('recovery-task-form').classList.add('hidden');
            document.getElementById('recovery-task-deadline').classList.add('hidden');
            input.value = '';
            await loadAllData();
            return;
        }

        hapticNotification('error');
        if (response.status === 404 || response.status === 409) {
            // Задание закрыто в другом месте: показываем актуальное состояние
            showToast(resData.error, 'info');
            await loadAllData();
            return;
        }
        feedback.textContent = resData.error || 'Не удалось сохранить пересказ';
        feedback.classList.remove('hidden');
    } catch (err) {
        console.error(err);
        hapticNotification('error');
        showToast('Ошибка сети при сохранении пересказа', 'error');
    } finally {
        btn.disabled = false;
        btn.querySelector('.spinner').classList.add('hidden');
        btn.querySelector('.btn-text').textContent = 'Сохранить пересказ';
    }
});

// Когда чаще срывы: по частям суток и дням недели
function renderTiming(timing) {
    if (!timing) return;
    const hasData = timing.total > 0;
    document.getElementById('timing-empty').classList.toggle('hidden', hasData);
    document.getElementById('timing-charts').classList.toggle('hidden', !hasData);
    document.getElementById('timing-note').classList.toggle('hidden', !timing.late_excluded);
    renderBars('timing-parts', timing.parts, timing.total);
    renderBars('timing-weekdays', timing.weekdays, timing.total);
}

function renderBars(listId, rows, total) {
    const list = document.getElementById(listId);
    list.innerHTML = '';
    const max = Math.max(1, ...rows.map(row => row.count));

    rows.forEach(row => {
        const item = document.createElement('li');
        item.className = 'bar-row';
        item.title = `${row.label}: ${row.count} из ${total}`;

        const label = document.createElement('span');
        label.textContent = row.label;

        const track = document.createElement('span');
        track.className = 'bar-track';
        if (row.count > 0) {
            const fill = document.createElement('span');
            fill.className = 'bar-fill';
            fill.style.width = `${(row.count / max) * 100}%`;
            track.appendChild(fill);
        }

        const value = document.createElement('span');
        value.className = 'bar-value';
        value.textContent = String(row.count);

        item.append(label, track, value);
        list.appendChild(item);
    });
}

// Статистика пустого времяпрепровождения по периодам и приложениям
let cachedIdleStats = null;
let selectedIdlePeriod = 'today';
let selectedIdleBreakdown = 'daily';

function formatIdleSessionsWord(count) {
    const n = Math.abs(Number(count) || 0) % 100;
    const rem = n % 10;
    if (n > 10 && n < 20) return `${count} заходов`;
    if (rem === 1) return `${count} заход`;
    if (rem >= 2 && rem <= 4) return `${count} захода`;
    return `${count} заходов`;
}

function formatIdleMinutesClient(mins) {
    const m = Math.max(0, Number(mins) || 0);
    const hours = Math.floor(m / 60);
    const rem = m % 60;
    if (hours > 0 && rem > 0) return `${hours} ч ${rem} мин`;
    if (hours > 0) return `${hours} ч`;
    return `${rem} мин`;
}

function renderIdleBarRows(listId, rows, labelKey) {
    const list = document.getElementById(listId);
    if (!list) return;
    list.innerHTML = '';
    const items = Array.isArray(rows) ? rows : [];
    if (items.length === 0) {
        const empty = document.createElement('li');
        empty.className = 'sos-text';
        empty.textContent = 'Нет записей за этот период.';
        list.appendChild(empty);
        return;
    }

    const maxMinutes = Math.max(1, ...items.map((row) => Number(row.minutes) || 0));
    items.forEach((row) => {
        const li = document.createElement('li');
        li.className = 'bar-row';
        const name = row[labelKey] || 'PurePath';
        const mins = Number(row.minutes) || 0;
        const formatted = row.formatted || formatIdleMinutesClient(mins);
        const sessions = Number(row.sessions) || 0;
        li.title = `${name}: ${formatted} (${formatIdleSessionsWord(sessions)})`;

        const labelEl = document.createElement('span');
        labelEl.textContent = name;

        const trackEl = document.createElement('span');
        trackEl.className = 'bar-track';
        if (mins > 0) {
            const fillEl = document.createElement('span');
            fillEl.className = 'bar-fill';
            fillEl.style.width = `${(mins / maxMinutes) * 100}%`;
            trackEl.appendChild(fillEl);
        }

        const valEl = document.createElement('span');
        valEl.className = 'bar-value';
        valEl.textContent = sessions > 0 && mins > 0 ? `${formatted} (${sessions})` : formatted;

        li.append(labelEl, trackEl, valEl);
        list.appendChild(li);
    });
}

function renderIdleStats(idleData) {
    if (idleData) {
        cachedIdleStats = idleData;
    }
    const stats = cachedIdleStats;
    if (!stats || !stats.periods) return;

    const activeBanner = document.getElementById('idle-active-banner');
    const activeBannerText = document.getElementById('idle-active-banner-text');
    const activeDashBtn = document.getElementById('btn-idle-finish-dashboard');
    const active = stats.active_session;
    if (activeBanner && activeBannerText) {
        if (active) {
            const remMin = Math.max(1, Math.ceil((active.remaining_seconds || 60) / 60));
            activeBannerText.textContent = `⏳ Идёт сессия (${active.source_app || 'PurePath'}): план ${active.planned_minutes} мин, осталось ~${remMin} мин`;
            if (activeDashBtn) activeDashBtn.dataset.idleLogId = String(active.id || '');
            activeBanner.classList.remove('hidden');
        } else {
            activeBanner.classList.add('hidden');
        }
    }

    const periodInfo = stats.periods[selectedIdlePeriod] || { minutes: 0, sessions: 0, formatted: '0 мин' };
    const durEl = document.getElementById('idle-summary-duration');
    const sessEl = document.getElementById('idle-summary-sessions');
    const compEl = document.getElementById('idle-summary-compare');
    if (durEl) durEl.textContent = periodInfo.formatted || formatIdleMinutesClient(periodInfo.minutes);
    if (sessEl) sessEl.textContent = formatIdleSessionsWord(periodInfo.sessions || 0);

    if (compEl) {
        if (selectedIdlePeriod === 'week' && stats.periods.prev_week) {
            const diff = (periodInfo.minutes || 0) - (stats.periods.prev_week.minutes || 0);
            if (diff > 0) {
                compEl.textContent = `На ${formatIdleMinutesClient(diff)} больше, чем на прошлых 7 днях.`;
                compEl.classList.remove('hidden');
            } else if (diff < 0) {
                compEl.textContent = `На ${formatIdleMinutesClient(Math.abs(diff))} меньше, чем на прошлых 7 днях.`;
                compEl.classList.remove('hidden');
            } else if ((periodInfo.minutes || 0) > 0) {
                compEl.textContent = 'Столько же, сколько на прошлых 7 днях.';
                compEl.classList.remove('hidden');
            } else {
                compEl.classList.add('hidden');
            }
        } else {
            compEl.classList.add('hidden');
        }
    }

    const weekQuoteEl = document.getElementById('idle-week-quote');
    if (weekQuoteEl) {
        if (selectedIdlePeriod === 'week' && stats.weekly_opportunity_quote) {
            weekQuoteEl.textContent = `💭 ${stats.weekly_opportunity_quote}`;
            weekQuoteEl.classList.remove('hidden');
        } else {
            weekQuoteEl.textContent = '';
            weekQuoteEl.classList.add('hidden');
        }
    }

    const hasAnyAllTime = (stats.periods.all_time?.sessions || 0) > 0;
    const emptyMsg = document.getElementById('idle-empty-msg');
    const detailsWrap = document.getElementById('idle-details-wrap');
    if (emptyMsg) {
        if ((periodInfo.sessions || 0) === 0 && !hasAnyAllTime) {
            emptyMsg.textContent = 'Пока нет записей пустого времяпрепровождения. Кнопка есть на стоп-экране после выбора верности.';
            emptyMsg.classList.remove('hidden');
        } else if ((periodInfo.sessions || 0) === 0) {
            emptyMsg.textContent = 'За этот выбранный период записей пока нет.';
            emptyMsg.classList.remove('hidden');
        } else {
            emptyMsg.classList.add('hidden');
        }
    }
    if (detailsWrap) {
        detailsWrap.classList.toggle('hidden', !hasAnyAllTime);
    }

    if (hasAnyAllTime) {
        const appRows = stats.by_app?.[selectedIdlePeriod] || [];
        renderIdleBarRows('idle-apps-list', appRows, 'app');

        let periodRows = stats.daily_7d || [];
        if (selectedIdleBreakdown === 'weekly') {
            periodRows = stats.weekly_4w || [];
        } else if (selectedIdleBreakdown === 'monthly') {
            periodRows = stats.monthly_6m || [];
        }
        renderIdleBarRows('idle-periods-list', periodRows, 'label');
    }
}

document.querySelectorAll('#idle-period-tabs .idle-tab-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
        hapticSelection();
        selectedIdlePeriod = btn.dataset.idlePeriod || 'today';
        document.querySelectorAll('#idle-period-tabs .idle-tab-btn').forEach((b) => {
            b.classList.toggle('active', b === btn);
        });
        renderIdleStats();
    });
});

document.querySelectorAll('#idle-breakdown-tabs .idle-subtab-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
        hapticSelection();
        selectedIdleBreakdown = btn.dataset.idleBreakdown || 'daily';
        document.querySelectorAll('#idle-breakdown-tabs .idle-subtab-btn').forEach((b) => {
            b.classList.toggle('active', b === btn);
        });
        renderIdleStats();
    });
});

async function finishActiveIdleSession(logId, triggerBtn, { closeModal = false } = {}) {
    if (triggerBtn) triggerBtn.disabled = true;
    try {
        const body = logId ? { log_id: Number(logId) } : {};
        const resp = await apiFetch('/api/idle_time/finish', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body)
        });
        const payload = await resp.json().catch(() => null);
        if (!resp.ok || !payload?.success) {
            hapticNotification('error');
            showToast(payload?.error || 'Не удалось завершить сессию.', 'error');
            return false;
        }
        hapticNotification('success');
        if (payload.idle_time) {
            renderIdleStats(payload.idle_time);
        }
        showToast(payload.message || 'Время зафиксировано.', 'success');
        if (closeModal) {
            closeIntercept();
            switchTab('dashboard');
        }
        return true;
    } catch (e) {
        console.error('Finish idle session error:', e);
        hapticNotification('error');
        showToast('Ошибка сети при завершении сессии.', 'error');
        return false;
    } finally {
        if (triggerBtn) triggerBtn.disabled = false;
    }
}

document.getElementById('btn-idle-finish-dashboard')?.addEventListener('click', (e) => {
    const btn = e.currentTarget;
    finishActiveIdleSession(btn.dataset.idleLogId || '', btn);
});

// Планы «если…, то…» и причины «Ради чего»
const MAX_PLANS_PER_KIND = 5;
let cachedPlans = { if_then: [], reason: [] };

function renderPlans(plans) {
    if (!plans) return;
    cachedPlans = {
        if_then: Array.isArray(plans.if_then) ? plans.if_then : [],
        reason: Array.isArray(plans.reason) ? plans.reason : []
    };
    document.querySelectorAll('.plan-group').forEach(group => {
        const items = plans[group.dataset.kind] || [];
        const list = group.querySelector('.plan-list');
        list.innerHTML = '';
        items.forEach(item => list.appendChild(createPlanItem(item)));

        const full = items.length >= MAX_PLANS_PER_KIND;
        group.querySelector('.plan-empty').classList.toggle('hidden', items.length > 0);
        group.querySelector('.plan-form').classList.toggle('hidden', full);
        group.querySelector('.plan-full').classList.toggle('hidden', !full);
    });
}

function createPlanItem(item) {
    const li = document.createElement('li');
    li.className = 'plan-item';

    const text = document.createElement('span');
    text.textContent = item.text;

    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'plan-delete';
    button.textContent = '✕';
    button.setAttribute('aria-label', 'Удалить');

    // Удаление вторым нажатием, чтобы запись не пропала от случайного касания
    button.addEventListener('click', () => {
        hapticImpact('light');
        if (!button.classList.contains('confirm')) {
            button.classList.add('confirm');
            button.textContent = 'Удалить?';
            setTimeout(() => {
                button.classList.remove('confirm');
                button.textContent = '✕';
            }, 4000);
            return;
        }
        sendPlanRequest('/api/plans/delete', { plan_id: item.id }, button);
    });

    li.append(text, button);
    return li;
}

async function sendPlanRequest(url, body, button) {
    button.disabled = true;
    try {
        const response = await apiFetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body)
        });
        const resData = await response.json();

        if (response.ok && resData.success) {
            hapticNotification('success');
            renderPlans(resData.plans);
            return true;
        }

        hapticNotification('error');
        showToast(resData.error || 'Не удалось сохранить изменения', 'error');
        // Список изменился в другом месте: показываем актуальный
        if (response.status === 404 || response.status === 409) await loadAllData();
    } catch (err) {
        console.error(err);
        hapticNotification('error');
        showToast('Ошибка сети', 'error');
    } finally {
        button.disabled = false;
    }
    return false;
}

document.querySelectorAll('.plan-group').forEach(group => {
    const button = group.querySelector('.plan-add');
    const input = group.querySelector('.plan-input');
    button.addEventListener('click', async () => {
        const text = input.value.trim();
        if (!text) {
            hapticNotification('error');
            showToast('Напиши хотя бы несколько слов.', 'error');
            input.focus();
            return;
        }
        if (await sendPlanRequest('/api/plans', { kind: group.dataset.kind, text }, button)) {
            input.value = '';
        }
    });
});

// Отображение карточек статистики
function renderStats(data) {
    document.getElementById('current-streak').textContent = data.streak_str || '0 дн.';
    document.getElementById('total-relapses').textContent = data.total_relapses ?? '0';
}

// Рендеринг календаря
function renderCalendar(days) {
    const grid = document.getElementById('calendar-grid');
    grid.innerHTML = '';
    
    if (!days || days.length === 0) {
        grid.innerHTML = '<div style="grid-column: span 7; text-align: center; color: var(--text-secondary);">Нет данных за 30 дней</div>';
        return;
    }
    
    // Добавляем заголовки дней недели
    const weekdays = ['пн', 'вт', 'ср', 'чт', 'пт', 'сб', 'вс'];
    weekdays.forEach(wd => {
        const wdEl = document.createElement('div');
        wdEl.className = 'calendar-weekday-header';
        wdEl.textContent = wd;
        grid.appendChild(wdEl);
    });
    
    // Вычисляем отступ для первого дня, чтобы выровнять по дням недели
    const firstDayDate = new Date(days[0].date);
    const startWeekday = (firstDayDate.getDay() + 6) % 7;
    
    for (let i = 0; i < startWeekday; i++) {
        const emptyEl = document.createElement('div');
        emptyEl.className = 'calendar-day-empty';
        grid.appendChild(emptyEl);
    }
    
    days.forEach(day => {
        const dayEl = document.createElement('div');
        dayEl.className = 'calendar-day';
        
        const dateObj = new Date(day.date);
        const dayNumber = dateObj.getDate();
        dayEl.innerHTML = `<span>${dayNumber}</span>`;
        
        if (day.status === 'clean') {
            if (day.excuse_reason) {
                dayEl.classList.add('day-late');
            } else {
                dayEl.classList.add('day-clean');
            }
        } else if (day.status === 'relapsed') {
            dayEl.classList.add('day-relapse');
            if (day.relapse_count > 1) {
                const subLabel = document.createElement('span');
                subLabel.className = 'day-label-sub';
                subLabel.innerHTML = `x${day.relapse_count}`;
                dayEl.appendChild(subLabel);
            }
        } else {
            dayEl.classList.add('day-no-data');
        }
        
        const formattedDate = dateObj.toLocaleDateString('ru-RU', { day: 'numeric', month: 'long' });
        let tooltipText = `${formattedDate}: `;
        if (day.status === 'clean') {
            if (day.excuse_reason) {
                tooltipText += `Чисто (${day.excuse_reason}) ⏰`;
            } else {
                tooltipText += 'Чистый день! 💪';
            }
        }
        else if (day.status === 'relapsed') tooltipText += `Срывов: ${day.relapse_count} ⚠️`;
        else tooltipText += 'Нет отметки 💤';
        
        dayEl.title = tooltipText;
        grid.appendChild(dayEl);
    });
}

// Рендеринг графика триггеров
let triggersChart = null;
function renderChart(triggers) {
    const canvas = document.getElementById('triggers-chart');
    const noDataMsg = document.getElementById('no-chart-data');
    const chartWrap = canvas?.closest('.chart-container');
    
    const labels = Object.keys(triggers || {});
    const values = Object.values(triggers || {});
    const totalTriggers = values.reduce((sum, val) => sum + val, 0);
    
    if (totalTriggers === 0) {
        canvas.classList.add('hidden');
        noDataMsg.classList.remove('hidden');
        chartWrap?.classList.remove('has-chart');
        return;
    }
    
    canvas.classList.remove('hidden');
    noDataMsg.classList.add('hidden');
    chartWrap?.classList.add('has-chart');
    
    if (triggersChart) {
        triggersChart.destroy();
    }
    
    if (typeof Chart === 'undefined') {
        console.warn('Chart.js is not loaded');
        return;
    }
    const ctx = canvas.getContext('2d');
    triggersChart = new Chart(ctx, {
        type: 'doughnut',
        data: {
            labels: labels,
            datasets: [{
                data: values,
                backgroundColor: ['#ff3b30', '#ff9500', '#af52de', '#5856d6', '#007aff', '#34c759'],
                borderWidth: 2,
                borderColor: '#12141c',
                hoverOffset: 4
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: {
                    position: 'bottom',
                    labels: {
                        color: '#9296ad',
                        font: { family: 'Outfit', size: 11 },
                        usePointStyle: true,
                        pointStyle: 'circle',
                        boxWidth: 8,
                        padding: 14
                    }
                }
            },
            cutout: '72%'
        }
    });
}

// Отображение истории дневника
function renderJournalHistory(history) {
    const container = document.getElementById('journal-history');
    container.innerHTML = '';
    
    if (!history || history.length === 0) {
        container.innerHTML = '<p style="text-align: center; color: var(--text-secondary); font-size: 13px;">Записей пока нет. Самое время начать!</p>';
        return;
    }
    
    history.forEach(item => {
        const card = document.createElement('div');
        card.className = 'journal-card';
        
        const dateObj = new Date(item.date);
        const formattedDate = dateObj.toLocaleDateString('ru-RU', { day: 'numeric', month: 'long', year: 'numeric' });
        
        const dateEl = document.createElement('div');
        dateEl.className = 'journal-date';
        dateEl.textContent = `📅 ${formattedDate}`;

        const contentEl = document.createElement('div');
        contentEl.className = 'journal-content';
        contentEl.textContent = item.content || '';

        card.appendChild(dateEl);
        card.appendChild(contentEl);
        container.appendChild(card);
    });
}

// --- СОХРАНЕНИЕ ДНЕВНИКА ---
document.getElementById('btn-save-journal').addEventListener('click', async () => {
    const btn = document.getElementById('btn-save-journal');
    const input = document.getElementById('journal-input');
    const text = input.value.trim();
    
    if (text.length < 5) {
        hapticNotification('error');
        showToast('Заметка слишком короткая (минимум 5 символов)', 'error');
        return;
    }
    
    btn.disabled = true;
    btn.querySelector('.spinner').classList.remove('hidden');
    btn.querySelector('.btn-text').textContent = 'Сохранение...';
    
    try {
        const response = await apiFetch('/api/journal', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ content: text })
        });
        
        const resData = await response.json();
        if (response.ok && resData.success) {
            hapticNotification('success');
            showToast(resData.message);
            input.value = ''; // очищаем поле ввода
            await loadAllData(); // перезагружаем историю
        } else {
            hapticNotification('error');
            showToast(resData.error || 'Ошибка сохранения заметки', 'error');
        }
    } catch (err) {
        console.error(err);
        hapticNotification('error');
        showToast('Ошибка сети при сохранении', 'error');
    } finally {
        btn.disabled = false;
        btn.querySelector('.spinner').classList.add('hidden');
        btn.querySelector('.btn-text').textContent = 'Сохранить запись';
    }
});

// --- SOS И СРЫВ ЛОГИКА ---

document.getElementById('btn-start-sos').addEventListener('click', () => {
    startSosProcess();
});

// Отметка активности при открытии раздела SOS
async function notifySosOpened() {
    try {
        await apiFetch('/api/panic', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'initiate' })
        });
    } catch (e) {
        console.error('Ошибка отметки открытия SOS:', e);
    }
}

const OFFLINE_SOS_STEPS = [
    {
        title: '1. Убери источник',
        description: 'Положи телефон в другую комнату экраном вниз или выйди сам. Пока источник под рукой, тяга держится дольше.',
        source: 'Офлайн-протокол PurePath'
    },
    {
        title: '2. Пережди волну',
        description: 'Тяга нарастает, доходит до пика и спадает, как волна. Не спорь с ней: несколько минут медленно дыши и замечай ощущения.',
        source: 'Офлайн-протокол PurePath'
    },
    {
        title: '3. Досмотри до конца',
        description: 'Представь не первые минуты, а то, что будет через час: пустота, чувство вины, обнулённый счётчик. Стоит ли оно того?',
        source: 'Офлайн-протокол PurePath'
    }
];

function renderOfflineSosSteps(listContainer) {
    if (!listContainer) return;
    listContainer.innerHTML = '';
    OFFLINE_SOS_STEPS.forEach((step, idx) => {
        const card = document.createElement('div');
        card.className = 'guideline-card glass';

        const numEl = document.createElement('span');
        numEl.className = 'num';
        numEl.textContent = String(idx + 1);

        const textEl = document.createElement('div');
        textEl.className = 'text';

        const h3El = document.createElement('h3');
        h3El.textContent = step.title;

        const pEl = document.createElement('p');
        pEl.textContent = step.description;

        const sourceEl = document.createElement('small');
        sourceEl.className = 'guideline-source';
        sourceEl.textContent = step.source;

        textEl.append(h3El, pEl, sourceEl);
        card.append(numEl, textEl);
        listContainer.appendChild(card);
    });

    const hasPlans = (cachedPlans?.if_then?.length || 0) > 0 || (cachedPlans?.reason?.length || 0) > 0;
    if (hasPlans) {
        const card = document.createElement('div');
        card.className = 'guideline-card glass';

        const numEl = document.createElement('span');
        numEl.className = 'num';
        numEl.textContent = '★';

        const textEl = document.createElement('div');
        textEl.className = 'text';

        const h3El = document.createElement('h3');
        h3El.textContent = 'Твои сохранённые планы и причины';
        textEl.appendChild(h3El);

        if (cachedPlans.if_then?.[0]?.text) {
            const p1 = document.createElement('p');
            p1.textContent = `План: ${cachedPlans.if_then[0].text}`;
            textEl.appendChild(p1);
        }
        if (cachedPlans.reason?.[0]?.text) {
            const p2 = document.createElement('p');
            p2.textContent = `Ради чего: ${cachedPlans.reason[0].text}`;
            textEl.appendChild(p2);
        }

        card.append(numEl, textEl);
        listContainer.appendChild(card);
    }
}

// Запуск SOS: три шага, которые помогают пережить тягу
async function startSosProcess() {
    const btn = document.getElementById('btn-start-sos');
    const startScreen = document.getElementById('sos-start-screen');
    const dynamicContent = document.getElementById('sos-dynamic-content');
    const listContainer = document.getElementById('sos-guidelines-list');
    
    btn.disabled = true;
    btn.querySelector('.spinner').classList.remove('hidden');
    btn.querySelector('.btn-text').textContent = 'Готовим шаги...';
    
    try {
        const response = await apiFetch('/api/panic', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'start' })
        });
        const resData = await response.json();
        
        if (response.ok && resData.success && resData.guidelines) {
            // Отрисовываем шаги
            listContainer.innerHTML = '';
            resData.guidelines.forEach((step, idx) => {
                const card = document.createElement('div');
                card.className = 'guideline-card glass';

                const numEl = document.createElement('span');
                numEl.className = 'num';
                numEl.textContent = String(idx + 1);

                const textEl = document.createElement('div');
                textEl.className = 'text';

                const h3El = document.createElement('h3');
                h3El.textContent = step.title || '';

                const pEl = document.createElement('p');
                pEl.textContent = step.description || '';

                textEl.appendChild(h3El);
                textEl.appendChild(pEl);
                if (step.source) {
                    const sourceEl = document.createElement('small');
                    sourceEl.className = 'guideline-source';
                    sourceEl.textContent = `Источник: ${step.source}`;
                    textEl.appendChild(sourceEl);
                }
                card.appendChild(numEl);
                card.appendChild(textEl);
                listContainer.appendChild(card);
            });
            
            // Переключаем экраны
            startScreen.classList.add('hidden');
            dynamicContent.classList.remove('hidden');
            updateBackButton();
        } else {
            showToast(resData.error || 'Ошибка при загрузке SOS-шагов', 'error');
        }
    } catch (err) {
        console.error(err);
        renderOfflineSosSteps(listContainer);
        startScreen.classList.add('hidden');
        dynamicContent.classList.remove('hidden');
        updateBackButton();
        showToast('Офлайн-режим: открыты встроенные 3 шага SOS', 'info');
    } finally {
        btn.disabled = false;
        btn.querySelector('.spinner').classList.add('hidden');
        btn.querySelector('.btn-text').textContent = '🆘 Мне тяжело / Нужна помощь';
    }
}

// 1. SOS - Справился (Helped)
document.getElementById('btn-panic-helped').addEventListener('click', async () => {
    const btn = document.getElementById('btn-panic-helped');
    btn.disabled = true;
    
    try {
        const response = await apiFetch('/api/panic', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'helped' })
        });
        const resData = await response.json();
        if (response.ok && resData.success) {
            hapticNotification('success');
            showToast(resData.message || 'Отлично! Уведомление отправлено в чат.');
            // Сбрасываем экран SOS
            document.getElementById('sos-dynamic-content').classList.add('hidden');
            document.getElementById('sos-start-screen').classList.remove('hidden');
            switchTab('dashboard');
        } else {
            showToast(resData.error || 'Ошибка при сохранении статуса', 'error');
        }
    } catch (err) {
        console.error(err);
        showToast('Ошибка соединения', 'error');
    } finally {
        btn.disabled = false;
    }
});

// Переход от базовых SOS-шагов к духовному подкреплению (jw.org)
document.getElementById('btn-panic-failed')?.addEventListener('click', async () => {
    try {
        await apiFetch('/api/panic', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'failed' })
        });
    } catch (e) {
        console.error(e);
    }
    
    document.getElementById('sos-dynamic-content')?.classList.add('hidden');
    document.getElementById('sos-spiritual-content')?.classList.remove('hidden');
    document.getElementById('spiritual-step-select')?.classList.remove('hidden');
    document.getElementById('spiritual-step-study')?.classList.add('hidden');
    document.getElementById('spiritual-step-round2')?.classList.add('hidden');
    document.getElementById('spiritual-step-partner')?.classList.add('hidden');
    updateBackButton();
    showToast('Переходим к духовному подкреплению (jw.org)...', 'info');
});

// 2. Индивидуальная духовная помощь (wol.jw.org / jw.org)
let selectedTemptationTypes = [];
let currentSpiritualNotes = '';
let cachedPartnerUsername = null;
let currentPrimaryArticleTitle = 'Духовная публикация';
let currentRound2ArticleTitle = 'Углубленный материал';
let round1ReflectionSaved = false;
let round2ReflectionSaved = false;
let round1PromptedReflection = false;
let round2PromptedReflection = false;

async function submitArticleReflection(roundNum) {
    const isRound2 = roundNum === 2;
    const input = document.getElementById(isRound2 ? 'round2-reflection-input' : 'spiritual-reflection-input');
    const feedbackEl = document.getElementById(isRound2 ? 'round2-reflection-feedback' : 'spiritual-reflection-feedback');
    const btn = document.getElementById(isRound2 ? 'btn-save-round2-reflection' : 'btn-save-spiritual-reflection');
    if (!input || !btn) return true;

    const text = input.value.trim();
    const articleTitle = isRound2 ? currentRound2ArticleTitle : currentPrimaryArticleTitle;

    if (text.length < 15) {
        hapticNotification('error');
        if (feedbackEl) {
            feedbackEl.textContent = 'Напиши чуть подробнее: что именно из статьи запомнилось, какие примерно стихи задели и какой вывод ты берёшь для себя.';
            feedbackEl.className = 'reflection-feedback is-warning';
        }
        input.focus();
        return false;
    }

    btn.disabled = true;
    btn.querySelector('.spinner')?.classList.remove('hidden');
    const btnTextEl = btn.querySelector('.btn-text');
    if (btnTextEl) btnTextEl.textContent = 'Сохранение разбора...';

    try {
        const resp = await apiFetch('/api/spiritual_reflection', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                article_title: articleTitle,
                reflection_text: text,
                round: roundNum
            })
        });
        const resData = await resp.json();

        if (!resp.ok) {
            hapticNotification('error');
            showToast(resData.error || 'Ошибка сохранения разбора статьи', 'error');
            return false;
        }

        if (!resData.accepted) {
            hapticNotification('error');
            if (feedbackEl) {
                feedbackEl.textContent = resData.feedback || 'Распиши мысль немного подробнее и искреннее.';
                feedbackEl.className = 'reflection-feedback is-warning';
            }
            input.focus();
            return false;
        }

        hapticNotification('success');
        if (feedbackEl) {
            feedbackEl.textContent = resData.feedback || 'Вывод сохранён в дневник.';
            feedbackEl.className = 'reflection-feedback is-success';
        }
        if (isRound2) {
            round2ReflectionSaved = true;
        } else {
            round1ReflectionSaved = true;
        }
        showToast('Разбор статьи сохранён в дневник', 'success');
        await loadAllData();
        return true;
    } catch (e) {
        console.error('Reflection submit error:', e);
        hapticNotification('error');
        showToast('Ошибка сети при сохранении вывода', 'error');
        return false;
    } finally {
        btn.disabled = false;
        btn.querySelector('.spinner')?.classList.add('hidden');
        if (btnTextEl) btnTextEl.textContent = '💾 Сохранить вывод и стихи';
    }
}

document.getElementById('btn-save-spiritual-reflection')?.addEventListener('click', () => {
    submitArticleReflection(1);
});

document.getElementById('btn-save-round2-reflection')?.addEventListener('click', () => {
    submitArticleReflection(2);
});

// Обработка чипов искушений (мультивыбор)
document.querySelectorAll('#temptation-chips-container .chip-btn').forEach(btn => {
    btn.addEventListener('click', () => {
        hapticSelection();
        const currentType = btn.getAttribute('data-type');
        if (btn.classList.contains('active')) {
            btn.classList.remove('active');
            selectedTemptationTypes = selectedTemptationTypes.filter(t => t !== currentType);
        } else {
            btn.classList.add('active');
            if (!selectedTemptationTypes.includes(currentType)) {
                selectedTemptationTypes.push(currentType);
            }
        }
    });
});

// Кнопка подбора духовного решения
document.getElementById('btn-find-spiritual-solution')?.addEventListener('click', async () => {
    const btn = document.getElementById('btn-find-spiritual-solution');
    currentSpiritualNotes = document.getElementById('spiritual-user-notes')?.value || '';
    
    btn.disabled = true;
    btn.querySelector('.spinner')?.classList.remove('hidden');
    btn.querySelector('.btn-text').textContent = 'Подбираем материалы...';
    
    await loadSpiritualSolution(selectedTemptationTypes, currentSpiritualNotes);
    
    btn.disabled = false;
    btn.querySelector('.spinner')?.classList.add('hidden');
    btn.querySelector('.btn-text').textContent = '🔍 Получить духовное решение';
});

// Кнопка смены темы / возврата к выбору
document.getElementById('btn-spiritual-change-topic')?.addEventListener('click', () => {
    document.getElementById('spiritual-step-study')?.classList.add('hidden');
    document.getElementById('spiritual-step-round2')?.classList.add('hidden');
    document.getElementById('spiritual-step-partner')?.classList.add('hidden');
    document.getElementById('spiritual-step-select')?.classList.remove('hidden');
    updateBackButton();
});

// Раунд 1: Кнопка «Помогло! Тяга отступила»
document.getElementById('btn-spiritual-helped')?.addEventListener('click', async () => {
    const reflInput = document.getElementById('spiritual-reflection-input');
    const reflText = (reflInput?.value || '').trim();
    if (!round1ReflectionSaved) {
        if (reflText.length > 0) {
            const ok = await submitArticleReflection(1);
            if (!ok) return;
        } else if (!round1PromptedReflection) {
            round1PromptedReflection = true;
            reflInput?.focus();
            showToast('После прочтения запиши, что запомнил и какие стихи (или нажми ещё раз)', 'info');
            return;
        }
    }

    try {
        await apiFetch('/api/panic', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'helped' })
        });
    } catch (e) {
        console.error(e);
    }
    hapticNotification('success');
    showToast('Слава Богу! Вы устояли и защитили свой стрик! 💪', 'success');
    document.getElementById('sos-spiritual-content')?.classList.add('hidden');
    document.getElementById('panic-relapse-section')?.classList.remove('hidden');
    document.getElementById('sos-start-screen')?.classList.remove('hidden');
    switchTab('dashboard');
});

// Раунд 1: Кнопка перехода к Раунду 2
document.getElementById('btn-spiritual-to-round2')?.addEventListener('click', async () => {
    document.getElementById('spiritual-step-study')?.classList.add('hidden');
    document.getElementById('spiritual-step-round2')?.classList.remove('hidden');
    updateBackButton();
    showToast('Загружаем углубленный материал Раунда 2...', 'info');
    await loadRound2Solution(selectedTemptationTypes, currentSpiritualNotes);
});

// Раунд 2: Кнопка «Помогло! Тяга отступила»
document.getElementById('btn-round2-helped')?.addEventListener('click', async () => {
    const reflInput = document.getElementById('round2-reflection-input');
    const reflText = (reflInput?.value || '').trim();
    if (!round2ReflectionSaved) {
        if (reflText.length > 0) {
            const ok = await submitArticleReflection(2);
            if (!ok) return;
        } else if (!round2PromptedReflection) {
            round2PromptedReflection = true;
            reflInput?.focus();
            showToast('Напиши коротко после чтения, что запомнилось и какие стихи (или нажми ещё раз)', 'info');
            return;
        }
    }

    try {
        await apiFetch('/api/panic', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'helped' })
        });
    } catch (e) {
        console.error(e);
    }
    hapticNotification('success');
    showToast('Слава Богу! Раунд 2 помог успокоить сердце, стрик защищен! 💪', 'success');
    document.getElementById('sos-spiritual-content')?.classList.add('hidden');
    document.getElementById('panic-relapse-section')?.classList.remove('hidden');
    document.getElementById('sos-start-screen')?.classList.remove('hidden');
    switchTab('dashboard');
});

// Раунд 2: Кнопка перехода к Раунду 3 («Не помогло — Раунд 3: Написать напарнику лично»)
document.getElementById('btn-round2-to-partner')?.addEventListener('click', () => {
    document.getElementById('spiritual-step-round2')?.classList.add('hidden');
    document.getElementById('spiritual-step-partner')?.classList.remove('hidden');
    updateBackButton();
    showToast('Раунд 3: Напишите напарнику лично прямо сейчас 🤝', 'info');
});

// Кнопка открытия диалога с напарником
document.getElementById('btn-open-partner-chat')?.addEventListener('click', () => {
    if (cachedPartnerUsername) {
        const cleanName = cachedPartnerUsername.replace('@', '').trim();
        const tgUrl = `https://t.me/${cleanName}`;
        if (window.Telegram && Telegram.WebApp && Telegram.WebApp.openTelegramLink) {
            Telegram.WebApp.openTelegramLink(tgUrl);
        } else if (window.Telegram && Telegram.WebApp && Telegram.WebApp.openLink) {
            Telegram.WebApp.openLink(tgUrl);
        } else {
            window.open(tgUrl, '_blank');
        }
    } else {
        showToast('Откройте диалог с напарником в Telegram и напишите ему о вашей ситуации 💬', 'info');
    }
});

// Кнопка подтверждения «Я написал напарнику лично» (Стрик сохранен!)
document.getElementById('btn-confirm-partner-contacted')?.addEventListener('click', async () => {
    const btn = document.getElementById('btn-confirm-partner-contacted');
    btn.disabled = true;
    try {
        await apiFetch('/api/panic', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'partner_contacted' })
        });
    } catch (e) {
        console.error(e);
    }
    
    hapticNotification('success');
    showToast('Ты поступил мудро и зрело! Стрик сохранен. Держись вместе с напарником! 🤝', 'success');
    document.getElementById('sos-spiritual-content')?.classList.add('hidden');
    document.getElementById('panic-relapse-section')?.classList.remove('hidden');
    document.getElementById('sos-start-screen')?.classList.remove('hidden');
    btn.disabled = false;
    switchTab('dashboard');
});

// Ссылка на крайний случай (физический срыв)
document.getElementById('link-show-direct-relapse')?.addEventListener('click', (e) => {
    e.preventDefault();
    relapseSource = 'panic';
    document.getElementById('sos-spiritual-content')?.classList.add('hidden');
    document.getElementById('panic-relapse-section')?.classList.remove('hidden');
    document.getElementById('relapse-form')?.classList.remove('hidden');
    updateBackButton();
    showToast('Укажите триггер срыва для анализа и извлечения уроков', 'info');
});

// Кнопки показа и скрытия формы записи срыва
document.getElementById('btn-show-relapse-form')?.addEventListener('click', () => {
    relapseSource = 'direct';
    document.getElementById('relapse-form')?.classList.remove('hidden');
    updateBackButton();
});

document.getElementById('btn-cancel-relapse')?.addEventListener('click', () => {
    document.getElementById('relapse-form')?.classList.add('hidden');
    updateBackButton();
});

async function loadSpiritualSolution(tType, notes) {
    const thoughtEl = document.getElementById('spiritual-thought-text');
    const actionBox = document.getElementById('spiritual-action-box');
    const actionText = document.getElementById('spiritual-action-text');
    const catBadge = document.getElementById('spiritual-cat-badge');
    const primaryContainer = document.getElementById('spiritual-primary-card-container');
    const stepSelect = document.getElementById('spiritual-step-select');
    const stepStudy = document.getElementById('spiritual-step-study');
    const btnRead = document.getElementById('btn-spiritual-mark-read');
    const btnHelped = document.getElementById('btn-spiritual-helped');
    
    // Скрываем блок фиксации срыва во время изучения
    document.getElementById('panic-relapse-section')?.classList.add('hidden');
    
    try {
        const tTypes = Array.isArray(tType) ? tType : (tType ? [tType] : []);
        const resp = await apiFetch('/api/spiritual_help', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                temptation_types: tTypes,
                temptation_type: tTypes[0] || null,
                user_notes: notes,
                round: 1
            })
        });
        const data = await resp.json();
        
        if (data.success || data.ok) {
            if (data.partner_username) {
                cachedPartnerUsername = data.partner_username;
            }
            if (thoughtEl) {
                thoughtEl.textContent = data.spiritual_thought;
            }
            if (actionBox && actionText) {
                actionText.textContent = data.spiritual_action;
                actionBox.classList.remove('hidden');
            }
            if (catBadge) {
                catBadge.textContent = data.temptation_title || 'Духовное наставление';
            }
            
            const materials = (data.materials && data.materials.length > 0) ? data.materials : (data.primary_material ? [data.primary_material] : []);
            const primary = data.primary_material || materials[0] || {
                title: "Бог хочет, чтобы мы были чистыми",
                type_label: "wol.jw.org Урок",
                icon: "✨",
                description: "Нравственная чистота и близкие отношения с Богом.",
                url: "https://wol.jw.org/ru/wol/d/r2/lp-u/1102021240"
            };
            currentPrimaryArticleTitle = primary.title || 'Духовная публикация';
            round1ReflectionSaved = false;
            round1PromptedReflection = false;
            const refl1Input = document.getElementById('spiritual-reflection-input');
            const refl1Feedback = document.getElementById('spiritual-reflection-feedback');
            if (refl1Input) refl1Input.value = '';
            if (refl1Feedback) {
                refl1Feedback.textContent = '';
                refl1Feedback.className = 'reflection-feedback hidden';
            }
            
            if (primaryContainer) {
                let html = `
                    <div class="spiritual-card" data-url="${primary.url}" style="border-width: 2px; border-color: rgba(162, 155, 254, 0.45); background: rgba(108, 92, 231, 0.08); cursor: pointer;">
                        <div class="spiritual-badge">
                            <span>${primary.icon || '📖'}</span>
                            <span>${primary.type_label || 'wol.jw.org'}</span>
                        </div>
                        <div class="spiritual-title" style="font-size: 15px; margin-top: 2px;">${primary.title}</div>
                        <div class="spiritual-desc" style="margin-top: 4px;">${primary.description || ''}</div>
                        <div class="spiritual-btn" style="margin-top: 10px; background: rgba(108, 92, 231, 0.3); border-color: #a29bfe;">
                            <span>Открыть и изучить материал</span>
                            <span>↗</span>
                        </div>
                    </div>
                `;
                
                if (materials.length > 1) {
                    html += `
                        <div style="margin-top: 14px; margin-bottom: 8px; font-size: 11px; font-weight: 700; color: #a29bfe; text-transform: uppercase; letter-spacing: 0.5px;">
                            📚 Дополнительные материалы по выбранным темам:
                        </div>
                    `;
                    for (let i = 1; i < materials.length; i++) {
                        const m = materials[i];
                        html += `
                            <div class="spiritual-card" data-url="${m.url}" style="margin-top: 8px; border-width: 1px; border-color: rgba(162, 155, 254, 0.3); background: rgba(255, 255, 255, 0.03); cursor: pointer;">
                                <div class="spiritual-badge" style="background: rgba(255, 255, 255, 0.08); color: #dfe6e9;">
                                    <span>${m.icon || '📖'}</span>
                                    <span>${m.type_label || 'wol.jw.org'}</span>
                                </div>
                                <div class="spiritual-title" style="font-size: 14px; margin-top: 2px;">${m.title}</div>
                                <div class="spiritual-desc" style="margin-top: 3px; font-size: 12px;">${m.description || ''}</div>
                                <div class="spiritual-btn" style="margin-top: 8px; font-size: 12px; padding: 6px 10px;">
                                    <span>Открыть статью</span>
                                    <span>↗</span>
                                </div>
                            </div>
                        `;
                    }
                }
                
                primaryContainer.innerHTML = html;
                
                primaryContainer.querySelectorAll('.spiritual-card').forEach(card => {
                    card.addEventListener('click', (e) => {
                        e.preventDefault();
                        const url = card.getAttribute('data-url');
                        if (!url) return;
                        if (window.Telegram && Telegram.WebApp && Telegram.WebApp.openLink) {
                            Telegram.WebApp.openLink(url);
                        } else {
                            window.open(url, '_blank');
                        }
                    });
                });
            }
            // Переключаем шаги
            stepSelect?.classList.add('hidden');
            stepStudy?.classList.remove('hidden');
            updateBackButton();
            return;
        }
        showToast(data.error || 'Ошибка при подборе духовного решения', 'error');
    } catch (e) {
        console.error('Error loading spiritual solution:', e);
        showToast('Ошибка при подборе духовного решения', 'error');
    }
}

async function loadRound2Solution(tType, notes) {
    const thoughtEl = document.getElementById('round2-thought-text');
    const actionBox = document.getElementById('round2-action-box');
    const actionText = document.getElementById('round2-action-text');
    const cardContainer = document.getElementById('round2-card-container');
    
    try {
        const tTypes = Array.isArray(tType) ? tType : (tType ? [tType] : []);
        const resp = await apiFetch('/api/spiritual_help', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                temptation_types: tTypes,
                temptation_type: tTypes[0] || null,
                user_notes: notes,
                round: 2
            })
        });
        const data = await resp.json();
        
        if (data.success || data.ok) {
            if (data.partner_username) {
                cachedPartnerUsername = data.partner_username;
            }
            if (thoughtEl) {
                thoughtEl.textContent = data.spiritual_thought;
            }
            if (actionBox && actionText) {
                actionText.textContent = data.spiritual_action;
                actionBox.classList.remove('hidden');
            }
            
            const materials = (data.materials && data.materials.length > 0) ? data.materials : (data.primary_material ? [data.primary_material] : []);
            const secondary = data.primary_material || materials[0] || {
                title: "Бог хочет, чтобы мы были чистыми",
                type_label: "wol.jw.org Урок",
                icon: "✨",
                description: "Нравственная чистота и близкие отношения с Богом.",
                url: "https://wol.jw.org/ru/wol/d/r2/lp-u/1102021240"
            };
            currentRound2ArticleTitle = secondary.title || 'Углубленный материал';
            round2ReflectionSaved = false;
            round2PromptedReflection = false;
            const refl2Input = document.getElementById('round2-reflection-input');
            const refl2Feedback = document.getElementById('round2-reflection-feedback');
            if (refl2Input) refl2Input.value = '';
            if (refl2Feedback) {
                refl2Feedback.textContent = '';
                refl2Feedback.className = 'reflection-feedback hidden';
            }
            
            if (cardContainer) {
                let html = `
                    <div class="spiritual-card" data-url="${secondary.url}" style="border-width: 2px; border-color: rgba(253, 203, 110, 0.45); background: rgba(253, 203, 110, 0.08); cursor: pointer;">
                        <div class="spiritual-badge" style="background: rgba(253, 203, 110, 0.2); color: #ffeaa7;">
                            <span>${secondary.icon || '🛡️'}</span>
                            <span>${secondary.type_label || 'wol.jw.org'}</span>
                        </div>
                        <div class="spiritual-title" style="font-size: 15px; margin-top: 2px;">${secondary.title}</div>
                        <div class="spiritual-desc" style="margin-top: 4px;">${secondary.description || ''}</div>
                        <div class="spiritual-btn" style="margin-top: 10px; background: rgba(253, 203, 110, 0.25); border-color: #fdcb6e; color: #ffeaa7;">
                            <span>Открыть и изучить материал Раунда 2</span>
                            <span>↗</span>
                        </div>
                    </div>
                `;
                
                if (materials.length > 1) {
                    html += `
                        <div style="margin-top: 14px; margin-bottom: 8px; font-size: 11px; font-weight: 700; color: #fdcb6e; text-transform: uppercase; letter-spacing: 0.5px;">
                            📚 Дополнительные материалы Раунда 2:
                        </div>
                    `;
                    for (let i = 1; i < materials.length; i++) {
                        const m = materials[i];
                        html += `
                            <div class="spiritual-card" data-url="${m.url}" style="margin-top: 8px; border-width: 1px; border-color: rgba(253, 203, 110, 0.3); background: rgba(255, 255, 255, 0.03); cursor: pointer;">
                                <div class="spiritual-badge" style="background: rgba(255, 255, 255, 0.08); color: #dfe6e9;">
                                    <span>${m.icon || '🛡️'}</span>
                                    <span>${m.type_label || 'wol.jw.org'}</span>
                                </div>
                                <div class="spiritual-title" style="font-size: 14px; margin-top: 2px;">${m.title}</div>
                                <div class="spiritual-desc" style="margin-top: 3px; font-size: 12px;">${m.description || ''}</div>
                                <div class="spiritual-btn" style="margin-top: 8px; font-size: 12px; padding: 6px 10px; background: rgba(253, 203, 110, 0.15); border-color: #fdcb6e; color: #ffeaa7;">
                                    <span>Открыть статью</span>
                                    <span>↗</span>
                                </div>
                            </div>
                        `;
                    }
                }
                
                cardContainer.innerHTML = html;
                updateBackButton();
                
                cardContainer.querySelectorAll('.spiritual-card').forEach(card => {
                    card.addEventListener('click', (e) => {
                        e.preventDefault();
                        const url = card.getAttribute('data-url');
                        if (!url) return;
                        if (window.Telegram && Telegram.WebApp && Telegram.WebApp.openLink) {
                            Telegram.WebApp.openLink(url);
                        } else {
                            window.open(url, '_blank');
                        }
                    });
                });
            }
        } else {
            showToast(data.error || 'Ошибка при загрузке 2-го раунда', 'error');
        }
    } catch (e) {
        console.error('Error loading round 2 solution:', e);
        showToast('Ошибка при загрузке 2-го раунда', 'error');
    }
}

// 5. Обработка селекта причин (вывод текстового поля для "Другое")
document.getElementById('relapse-trigger')?.addEventListener('change', (e) => {
    hapticSelection();
    const val = e.target.value;
    const otherGroup = document.getElementById('other-trigger-group');
    if (val === 'Другое') {
        otherGroup?.classList.remove('hidden');
    } else {
        otherGroup?.classList.add('hidden');
    }
});

// 6. Подтверждение и отправка срыва
document.getElementById('btn-submit-relapse')?.addEventListener('click', async () => {
    const btn = document.getElementById('btn-submit-relapse');
    const triggerSelect = document.getElementById('relapse-trigger');
    const otherInput = document.getElementById('other-trigger-input');
    
    let triggerValue = triggerSelect?.value || 'Скука / Безделье';
    if (triggerValue === 'Другое') {
        const text = (otherInput?.value || '').trim();
        if (text.length < 3) {
            hapticNotification('error');
            showToast('Пожалуйста, опишите причину подробнее', 'error');
            return;
        }
        triggerValue = `Другое: ${text}`;
    }
    
    btn.disabled = true;
    btn.textContent = 'Обработка...';
    
    try {
        const endpoint = '/api/relapse';
        const bodyPayload = { trigger_reason: triggerValue, source: relapseSource };
        
        const response = await apiFetch(endpoint, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(bodyPayload)
        });
        
        let resData = null;
        try {
            resData = await response.json();
        } catch (parseErr) {
            console.error('JSON parse error on /api/relapse:', parseErr);
            hapticNotification('error');
            showToast(`Ошибка сервера (${response.status}) при сохранении срыва`, 'error');
            return;
        }

        if (response.ok && resData && resData.success) {
            hapticNotification('success');
            if (resData.confession_pending) {
                showToast(resData.message, 'info');
            } else {
                showToast(resData.message || 'Счетчик сброшен. Пожалуйста, откройте чат бота.');
            }
            
            // Очищаем форму и возвращаем исходное состояние
            relapseSource = 'direct';
            document.getElementById('relapse-form')?.classList.add('hidden');
            document.getElementById('sos-dynamic-content')?.classList.add('hidden');
            document.getElementById('sos-spiritual-content')?.classList.add('hidden');
            document.getElementById('panic-relapse-section')?.classList.remove('hidden');
            document.getElementById('sos-start-screen')?.classList.remove('hidden');
            document.getElementById('sos-guidelines-box')?.classList.remove('hidden');
            if (otherInput) otherInput.value = '';
            if (triggerSelect) triggerSelect.value = 'Скука / Безделье';
            document.getElementById('other-trigger-group')?.classList.add('hidden');
            
            // Перезагружаем данные и выводим дашборд
            await loadAllData();
            switchTab('dashboard');
            
            // По возможности закрываем Mini App, чтобы пользователь сразу зашел в чат
            if (tg) {
                setTimeout(() => tg.close(), 2500);
            }
        } else {
            hapticNotification('error');
            showToast((resData && resData.error) || `Ошибка сохранения срыва (${response.status})`, 'error');
        }
    } catch (err) {
        console.error(err);
        hapticNotification('error');
        showToast('Ошибка сети при отправке срыва', 'error');
    } finally {
        btn.disabled = false;
        btn.textContent = 'Подтвердить срыв';
    }
});

// 7. Функция добавления на главный экран (Shortcut)
function initHomeScreenShortcut() {
    if (tg && typeof tg.checkHomeScreenStatus === 'function') {
        try {
            tg.checkHomeScreenStatus(function(status) {
                console.log("Home screen status:", status);
                const container = document.getElementById('add-to-home-container');
                if (container) {
                    if (status === 'missed') {
                        container.classList.remove('hidden');
                    } else {
                        container.classList.add('hidden');
                    }
                }
            });
        } catch (e) {
            console.error("Ошибка проверки статуса домашнего экрана:", e);
        }
    }
    
    const btn = document.getElementById('btn-add-to-home');
    if (btn) {
        btn.addEventListener('click', () => {
            if (tg && typeof tg.addToHomeScreen === 'function') {
                try {
                    tg.addToHomeScreen();
                } catch (e) {
                    console.error("Ошибка при добавлении на главный экран:", e);
                    showToast("Не удалось добавить на главный экран", "error");
                }
            } else {
                showToast("Эта функция не поддерживается вашим устройством", "info");
            }
        });
    }
}

// Глобальная делегация виброотклика на кнопки и элементы выбора
document.addEventListener('click', (e) => {
    const btn = e.target.closest('.btn, .nav-item, .chip-btn');
    if (btn) {
        if (btn.classList.contains('nav-item') || btn.classList.contains('chip-btn')) {
            hapticSelection();
        } else {
            hapticImpact('light');
        }
    }
});

// --- PUREPATH: ПОДКЛЮЧЕНИЕ И СТОП-ЭКРАН ---
let currentInterceptApp = '';
let cachedDailyVerse = null;

function renderDailyVerseUI(verseInfo) {
    if (verseInfo && typeof verseInfo === 'object') {
        cachedDailyVerse = verseInfo;
    }
    const info = cachedDailyVerse;
    if (!info) return;

    const jwUrl = info.jw_library_url || 'https://www.jw.org/finder?wtlocale=U&alias=daily-text';
    const dashCard = document.getElementById('daily-verse-dashboard-card');
    const dashStatus = document.getElementById('dashboard-verse-status');
    const dashJwBtn = document.getElementById('btn-dashboard-jw-verse');
    const dashDoneBtn = document.getElementById('btn-dashboard-verse-done');
    if (dashCard) {
        dashCard.classList.remove('hidden');
        dashCard.classList.toggle('is-read', Boolean(info.read));
    }
    if (dashStatus) {
        dashStatus.textContent = info.read
            ? `✅ Стих за ${info.verse_date_display} прочитан (новый день с 05:00)`
            : `📖 Стих на день за ${info.verse_date_display} ещё не отмечен`;
    }
    if (dashJwBtn) dashJwBtn.href = jwUrl;
    if (dashDoneBtn) dashDoneBtn.classList.toggle('hidden', Boolean(info.read));

    const gateBox = document.getElementById('intercept-verse-gate');
    const gateTitle = document.getElementById('intercept-verse-gate-title');
    const gateLink = document.getElementById('btn-intercept-open-jwlibrary');
    const doneBadge = document.getElementById('intercept-verse-done-badge');
    const purposeBtn = document.getElementById('btn-intercept-purpose');
    const idleBtn = document.getElementById('btn-intercept-idle');

    if (info.read) {
        gateBox?.classList.add('hidden');
        if (doneBadge) {
            doneBadge.textContent = `✅ Стих за ${info.verse_date_display} прочитан (доступ по делу открыт)`;
            doneBadge.classList.remove('hidden');
        }
        if (purposeBtn) {
            purposeBtn.disabled = false;
            purposeBtn.textContent = '🎯 Захожу по делу';
        }
        if (idleBtn) {
            idleBtn.disabled = false;
            idleBtn.textContent = '⏳ Пустое времяпрепровождение';
        }
        updateWorkPassButtonUI(true);
    } else {
        doneBadge?.classList.add('hidden');
        if (gateTitle) {
            gateTitle.textContent = `📖 Сначала прочитай стих за ${info.verse_date_display}`;
        }
        if (gateLink) gateLink.href = jwUrl;
        gateBox?.classList.remove('hidden');
        if (purposeBtn) {
            purposeBtn.disabled = true;
            purposeBtn.textContent = '🔒 Захожу по делу (сначала стих дня)';
        }
        if (idleBtn) {
            idleBtn.disabled = true;
            idleBtn.textContent = '🔒 Пустое времяпрепровождение (сначала стих дня)';
        }
        updateWorkPassButtonUI(false);
    }
}

async function markDailyVerseRead(triggerBtn) {
    if (triggerBtn) triggerBtn.disabled = true;
    try {
        const resp = await apiFetch('/api/daily_verse/read', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: '{}'
        });
        const payload = await resp.json().catch(() => null);
        if (!resp.ok || !payload?.daily_verse) {
            hapticNotification('error');
            showToast(payload?.error || 'Не удалось отметить стих (проверь подключение токена /app)', 'error');
            return;
        }
        hapticNotification('success');
        renderDailyVerseUI(payload.daily_verse);
        showToast(payload.message || 'Стих на день отмечен как прочитанный!', 'success');
    } catch (e) {
        console.error('Mark daily verse error:', e);
        hapticNotification('error');
        showToast('Ошибка сети при отметке стиха', 'error');
    } finally {
        if (triggerBtn) triggerBtn.disabled = false;
    }
}

function parseInterceptContext() {
    const hash = window.location.hash || '';
    const params = new URLSearchParams(window.location.search);
    if (hash.startsWith('#intercept')) {
        const qIdx = hash.indexOf('?');
        const hp = qIdx >= 0 ? new URLSearchParams(hash.slice(qIdx + 1)) : null;
        return { active: true, app: (hp?.get('app') || params.get('app') || '').trim() };
    }
    if (params.get('mode') === 'intercept') {
        return { active: true, app: (params.get('app') || '').trim() };
    }
    return { active: false, app: '' };
}

function renderInterceptPlans(plans) {
    const box = document.getElementById('intercept-plans-box');
    if (!box) return;
    const ifThen = plans?.if_then || [];
    const reasons = plans?.reason || [];
    box.innerHTML = '';

    if (ifThen.length === 0 && reasons.length === 0) {
        box.classList.add('hidden');
        return;
    }

    if (ifThen.length > 0) {
        const div = document.createElement('div');
        div.className = 'intercept-plan-item';
        const strong = document.createElement('strong');
        strong.textContent = 'Мой план «если…, то…»';
        const span = document.createElement('span');
        span.textContent = ifThen[0].text;
        div.append(strong, span);
        box.appendChild(div);
    }

    if (reasons.length > 0) {
        const div = document.createElement('div');
        div.className = 'intercept-plan-item';
        const strong = document.createElement('strong');
        strong.textContent = 'Ради чего';
        const span = document.createElement('span');
        span.textContent = reasons[0].text;
        div.append(strong, span);
        box.appendChild(div);
    }

    box.classList.remove('hidden');
}

const WORK_PASS_APPS = new Set([
    'telegram',
    'tg',
    'телеграм',
    'telegrammessenger',
    'instagram',
    'инстаграм',
    'threads',
    'тредс',
]);

function isWorkPassApp(sourceApp) {
    const key = String(sourceApp || '')
        .toLowerCase()
        .replace(/[^a-z0-9а-яё]+/g, '');
    return WORK_PASS_APPS.has(key);
}

function updateWorkPassButtonUI(verseRead = cachedDailyVerse ? Boolean(cachedDailyVerse.read) : true) {
    const workBtn = document.getElementById('btn-intercept-work');
    if (!workBtn) return;
    const eligible = isWorkPassApp(currentInterceptApp);
    workBtn.classList.toggle('hidden', !eligible);
    if (!eligible) return;
    if (verseRead) {
        workBtn.disabled = false;
        workBtn.textContent = '💼 По работе (1 час)';
    } else {
        workBtn.disabled = true;
        workBtn.textContent = '🔒 По работе (сначала стих дня)';
    }
}

function openIntercept(sourceApp = '') {
    currentInterceptApp = (sourceApp || '').trim();
    const overlay = document.getElementById('intercept-overlay');
    if (!overlay) return;

    const badge = document.getElementById('intercept-source-badge');
    if (badge) {
        badge.textContent = currentInterceptApp
            ? `🛡️ ПЕРЕХВАТ: ${currentInterceptApp.toUpperCase()}`
            : '🛡️ СТОП-ЭКРАН • PUREPATH';
    }

    document.getElementById('intercept-main-actions')?.classList.remove('hidden');
    document.getElementById('intercept-god-result')?.classList.add('hidden');
    document.getElementById('intercept-satan-confirm')?.classList.add('hidden');
    document.getElementById('intercept-satan-warning')?.classList.add('hidden');
    document.getElementById('intercept-purpose-panel')?.classList.add('hidden');
    document.getElementById('intercept-idle-panel')?.classList.add('hidden');
    document.getElementById('intercept-purpose-granted')?.classList.add('hidden');
    document.getElementById('btn-intercept-idle-finish')?.classList.add('hidden');
    const purposeInput = document.getElementById('intercept-purpose-input');
    if (purposeInput) purposeInput.value = '';
    const purposeErr = document.getElementById('intercept-purpose-error');
    if (purposeErr) {
        purposeErr.textContent = '';
        purposeErr.classList.add('hidden');
    }
    updateWorkPassButtonUI();
    resetIdleWaitState();
    overlay.classList.remove('hidden');
}

function closeIntercept() {
    resetIdleWaitState();
    document.getElementById('intercept-overlay')?.classList.add('hidden');
    if ((window.location.hash || '').startsWith('#intercept')) {
        history.replaceState(null, '', window.location.pathname + window.location.search);
    }
}

const LAZY_PURPOSE_TOKENS = new Set([
    'просто', 'хз', 'незнаю', 'скучно', 'посмотреть', 'зайти',
    'ничего', 'проверить', 'тест', 'test', 'idk', 'bored', 'just'
]);

function validatePurposeReasonClient(raw) {
    const cleaned = String(raw || '').replace(/\s+/g, ' ').trim();
    if (cleaned.length < 12) {
        return { ok: false, error: 'Напиши конкретную причину (минимум 12 символов), а не пару букв.' };
    }
    const words = cleaned.match(/[A-Za-zА-Яа-яЁё0-9]{2,}/g) || [];
    if (words.length < 2) {
        return { ok: false, error: 'Опиши цель хотя бы в двух словах (например: «ответить клиенту по заказу»).' };
    }
    if (new Set(cleaned.replace(/\s+/g, '').toLowerCase()).size < 5) {
        return { ok: false, error: 'Напиши настоящую причину, а не повторяющиеся символы.' };
    }
    if (words.every((w) => LAZY_PURPOSE_TOKENS.has(w.toLowerCase()))) {
        return { ok: false, error: 'Отписка вроде «просто / посмотреть» не подойдёт. Напиши конкретно, зачем заходишь.' };
    }
    return { ok: true, cleaned };
}

async function sendInterceptChoice(choice, extra = {}) {
    const hasAuth = Boolean((tg && tg.initData) || getAppToken());
    if (!hasAuth) {
        if (choice === 'purpose' || choice === 'work' || choice === 'idle') {
            const label = choice === 'work'
                ? 'на 1 час'
                : (choice === 'idle' ? `на ${extra.duration_minutes || 12} мин` : 'на 5 минут');
            return {
                ok: false,
                error: `Сначала вставь токен из команды /app на главном экране PurePath (или в Настройках) — без него пропуск ${label} не сохранится на сервере.`
            };
        }
        return {
            ok: true,
            success: true,
            plans: cachedPlans,
            reason: extra.reason || '',
            message: choice === 'god'
                ? 'Ты выбрал верность Иегове и защитил чистоту сердца. Закрой соцсеть и переключись на полезное дело.'
                : 'Остановись прямо сейчас — одна минута иллюзии не стоит чистой совести.'
        };
    }

    try {
        const resp = await apiFetch('/api/intercept_choice', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ choice, source_app: currentInterceptApp, ...extra })
        });
        let payload = null;
        try {
            payload = await resp.json();
        } catch (_) {}
        if (resp.ok && payload) {
            return { ok: true, ...payload };
        }
        return {
            ok: false,
            error: payload?.error || `Ошибка сервера (${resp.status})`,
            verse_required: Boolean(payload?.verse_required),
            daily_verse: payload?.daily_verse || null,
            idle_blocked: Boolean(payload?.idle_blocked),
            block_reason: payload?.block_reason || null
        };
    } catch (e) {
        console.error('Intercept choice error:', e);
    }
    return { ok: false, error: 'Не удалось связаться с сервером.' };
}

document.getElementById('btn-open-intercept-screen')?.addEventListener('click', () => {
    openIntercept('');
});

document.getElementById('btn-intercept-god')?.addEventListener('click', async () => {
    hapticNotification('success');
    const data = await sendInterceptChoice('god');
    const msgEl = document.getElementById('intercept-god-message');
    if (msgEl) {
        msgEl.textContent = data?.message || 'Ты выбрал верность Иегове и защитил чистоту сердца. Закрой ленту и переключись на полезное дело.';
    }
    renderInterceptPlans(data?.plans || cachedPlans);
    renderDailyVerseUI(data?.daily_verse || cachedDailyVerse);
    document.getElementById('intercept-main-actions')?.classList.add('hidden');
    document.getElementById('intercept-satan-warning')?.classList.add('hidden');
    document.getElementById('intercept-god-result')?.classList.remove('hidden');
    notifyNative({ type: 'interceptChoice', choice: 'god', sourceApp: currentInterceptApp });
});

document.getElementById('btn-intercept-mark-verse-read')?.addEventListener('click', () => {
    markDailyVerseRead(document.getElementById('btn-intercept-mark-verse-read'));
});

document.getElementById('btn-dashboard-verse-done')?.addEventListener('click', () => {
    markDailyVerseRead(document.getElementById('btn-dashboard-verse-done'));
});

function showGrantedPassView(data, fallbackReason = '') {
    const isWork = data?.choice === 'work';
    const isIdle = data?.choice === 'idle';
    const titleEl = document.getElementById('intercept-granted-title');
    if (titleEl) {
        if (isWork) {
            titleEl.textContent = '💼 Пропуск по работе на 1 час открыт';
        } else if (isIdle) {
            titleEl.textContent = `⏳ Пропуск на ${data?.duration_minutes || 12} мин открыт`;
        } else {
            titleEl.textContent = '✅ Пропуск на 5 минут открыт';
        }
    }
    const echoEl = document.getElementById('intercept-purpose-echo');
    if (echoEl) {
        if (isWork) {
            echoEl.textContent = 'Причина: работа (без записи в журнал)';
        } else if (isIdle) {
            echoEl.textContent = 'Режим: пустое времяпрепровождение (учтено в статистике)';
        } else {
            echoEl.textContent = `Твоя цель: «${data?.reason || fallbackReason}»`;
        }
    }
    const hintEl = document.getElementById('intercept-granted-hint');
    if (hintEl) {
        if (isWork) {
            hintEl.textContent = 'Доступ к этому приложению открыт на 1 час.';
        } else if (isIdle) {
            hintEl.textContent = 'Отсчёт пошёл. Если выйдешь раньше, нажми «Закончил раньше» — сохранится только реальное время.';
        } else {
            hintEl.textContent = 'Сделай только то, что написал, и не открывай ленту.';
        }
    }
    const sessionNote = document.getElementById('intercept-session-note');
    if (sessionNote) {
        if (data?.session_alert_minutes) {
            const modeLabel = isWork
                ? 'рабочий пропуск на 1 час'
                : (isIdle
                    ? `пустое время (${data.session_alert_minutes} мин)`
                    : (data.session_alert_minutes >= 60 ? 'выходные' : 'будни'));
            sessionNote.textContent = `⏰ Напоминание остановиться придёт в Telegram через ${data.session_alert_minutes} мин (${modeLabel}).`;
            sessionNote.classList.remove('hidden');
        } else {
            sessionNote.textContent = '';
            sessionNote.classList.add('hidden');
        }
    }
    const idleFinishBtn = document.getElementById('btn-intercept-idle-finish');
    if (idleFinishBtn) {
        if (isIdle && data?.idle_log_id) {
            idleFinishBtn.dataset.idleLogId = String(data.idle_log_id);
            idleFinishBtn.disabled = false;
            idleFinishBtn.classList.remove('hidden');
        } else {
            idleFinishBtn.dataset.idleLogId = '';
            idleFinishBtn.classList.add('hidden');
        }
    }
    const launchBtn = document.getElementById('btn-intercept-launch-app');
    const pickerEl = document.getElementById('intercept-purpose-app-picker');
    if (launchBtn) {
        if (data?.launch_url || data?.native_url) {
            launchBtn.href = data.launch_url || data.native_url;
            launchBtn.dataset.nativeUrl = data.native_url || '';
            launchBtn.dataset.fallbackUrl = data.launch_url || '';
            launchBtn.textContent = currentInterceptApp
                ? `↩️ Назад в ${currentInterceptApp}`
                : '↩️ Назад в приложение';
            launchBtn.classList.remove('hidden');
            pickerEl?.classList.add('hidden');
        } else {
            launchBtn.dataset.nativeUrl = '';
            launchBtn.dataset.fallbackUrl = '';
            launchBtn.classList.add('hidden');
            pickerEl?.classList.remove('hidden');
        }
    }

    document.getElementById('intercept-main-actions')?.classList.add('hidden');
    document.getElementById('intercept-god-result')?.classList.add('hidden');
    document.getElementById('intercept-satan-warning')?.classList.add('hidden');
    document.getElementById('intercept-purpose-panel')?.classList.add('hidden');
    document.getElementById('intercept-idle-panel')?.classList.add('hidden');
    document.getElementById('intercept-purpose-granted')?.classList.remove('hidden');
}

const IDLE_PAUSE_SECONDS = 35;
let idleWaitTimerId = null;
let pendingIdleMinutes = null;

function resetIdleWaitState({ keepError = false } = {}) {
    if (idleWaitTimerId !== null) {
        clearInterval(idleWaitTimerId);
        idleWaitTimerId = null;
    }
    pendingIdleMinutes = null;
    document.getElementById('intercept-idle-wait')?.classList.add('hidden');
    document.getElementById('intercept-idle-durations')?.classList.remove('hidden');
    const confirmBtn = document.getElementById('btn-intercept-idle-confirm');
    if (confirmBtn) {
        confirmBtn.disabled = true;
        confirmBtn.textContent = 'Подожди…';
    }
    if (!keepError) {
        const errEl = document.getElementById('intercept-idle-error');
        if (errEl) {
            errEl.textContent = '';
            errEl.classList.add('hidden');
        }
    }
}

document.getElementById('btn-intercept-idle')?.addEventListener('click', () => {
    if (cachedDailyVerse && !cachedDailyVerse.read) {
        hapticNotification('warning');
        showToast(`Сначала открой JW Library и отметь стих за ${cachedDailyVerse.verse_date_display}`, 'info');
        return;
    }
    hapticImpact('medium');
    resetIdleWaitState();
    document.getElementById('intercept-main-actions')?.classList.add('hidden');
    document.getElementById('intercept-god-result')?.classList.add('hidden');
    document.getElementById('intercept-satan-warning')?.classList.add('hidden');
    document.getElementById('intercept-purpose-panel')?.classList.add('hidden');
    document.getElementById('intercept-purpose-granted')?.classList.add('hidden');
    document.getElementById('intercept-idle-panel')?.classList.remove('hidden');
});

document.getElementById('btn-intercept-idle-cancel')?.addEventListener('click', () => {
    hapticImpact('light');
    resetIdleWaitState();
    document.getElementById('intercept-idle-panel')?.classList.add('hidden');
    document.getElementById('intercept-god-result')?.classList.remove('hidden');
});

document.querySelectorAll('.intercept-idle-duration-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
        if (idleWaitTimerId !== null) {
            clearInterval(idleWaitTimerId);
            idleWaitTimerId = null;
        }
        pendingIdleMinutes = Number(btn.dataset.idleMinutes || 12);
        hapticImpact('light');

        document.getElementById('intercept-idle-durations')?.classList.add('hidden');
        const errEl = document.getElementById('intercept-idle-error');
        if (errEl) {
            errEl.textContent = '';
            errEl.classList.add('hidden');
        }

        const reasonEl = document.getElementById('intercept-idle-wait-reason');
        if (reasonEl) {
            const reasonText = cachedPlans?.reason?.[0]?.text;
            reasonEl.textContent = reasonText
                ? `Ради чего: «${reasonText}»`
                : 'Действительно ли тебе сейчас нужно это время?';
        }

        const statsEl = document.getElementById('intercept-idle-wait-stats');
        if (statsEl) {
            const todayText = cachedIdleStats?.periods?.today?.formatted;
            const weekText = cachedIdleStats?.periods?.week?.formatted;
            if (todayText || weekText) {
                statsEl.textContent = `Уже потрачено: сегодня ${todayText || '0 мин'}, за 7 дней ${weekText || '0 мин'}.`;
                statsEl.classList.remove('hidden');
            } else {
                statsEl.textContent = '';
                statsEl.classList.add('hidden');
            }
        }

        const waitQuoteEl = document.getElementById('intercept-idle-wait-quote');
        if (waitQuoteEl) {
            if (cachedIdleStats?.weekly_opportunity_quote) {
                waitQuoteEl.textContent = `💭 ${cachedIdleStats.weekly_opportunity_quote}`;
                waitQuoteEl.classList.remove('hidden');
            } else {
                waitQuoteEl.textContent = '';
                waitQuoteEl.classList.add('hidden');
            }
        }

        const waitTitle = document.getElementById('intercept-idle-wait-title');
        if (waitTitle) {
            waitTitle.textContent = 'Остановись и подумай';
        }

        let remaining = IDLE_PAUSE_SECONDS;
        const confirmBtn = document.getElementById('btn-intercept-idle-confirm');
        if (confirmBtn) {
            confirmBtn.disabled = true;
            confirmBtn.textContent = `Подожди ${remaining} сек…`;
        }
        document.getElementById('intercept-idle-wait')?.classList.remove('hidden');

        idleWaitTimerId = setInterval(() => {
            remaining -= 1;
            if (!confirmBtn) return;
            if (remaining <= 0) {
                clearInterval(idleWaitTimerId);
                idleWaitTimerId = null;
                confirmBtn.disabled = false;
                confirmBtn.textContent = `⏳ Всё равно войти на ${pendingIdleMinutes} мин`;
                return;
            }
            confirmBtn.textContent = `Подожди ${remaining} сек…`;
        }, 1000);
    });
});

document.getElementById('btn-intercept-idle-confirm')?.addEventListener('click', async () => {
    if (!pendingIdleMinutes) return;
    const minutes = pendingIdleMinutes;
    const confirmBtn = document.getElementById('btn-intercept-idle-confirm');
    const errEl = document.getElementById('intercept-idle-error');
    hapticImpact('medium');
    if (confirmBtn) confirmBtn.disabled = true;

    const data = await sendInterceptChoice('idle', { duration_minutes: minutes });

    if (!data || !data.ok) {
        hapticNotification('error');
        if (data?.verse_required) {
            resetIdleWaitState();
            renderDailyVerseUI(data.daily_verse);
            document.getElementById('intercept-idle-panel')?.classList.add('hidden');
            document.getElementById('intercept-god-result')?.classList.remove('hidden');
            showToast(data.error, 'info');
            return;
        }
        if (errEl) {
            errEl.textContent = data?.error || 'Не удалось открыть пропуск.';
            errEl.classList.remove('hidden');
        }
        showToast(data?.error || 'Не удалось открыть пропуск.', 'error');
        resetIdleWaitState({ keepError: true });
        return;
    }

    resetIdleWaitState();
    hapticNotification('success');
    if (data.idle_time) {
        renderIdleStats(data.idle_time);
    }
    showGrantedPassView(data, 'Пустое времяпрепровождение');
    notifyNative({ type: 'interceptChoice', choice: 'idle', sourceApp: currentInterceptApp });
    loadAllData().catch(() => {});
});

document.getElementById('btn-intercept-idle-finish')?.addEventListener('click', (e) => {
    const btn = e.currentTarget;
    finishActiveIdleSession(btn.dataset.idleLogId || '', btn, { closeModal: true });
});

document.getElementById('btn-intercept-work')?.addEventListener('click', async () => {
    if (!isWorkPassApp(currentInterceptApp)) return;
    if (cachedDailyVerse && !cachedDailyVerse.read) {
        hapticNotification('warning');
        showToast(`Сначала открой JW Library и отметь стих за ${cachedDailyVerse.verse_date_display}`, 'info');
        return;
    }
    const workBtn = document.getElementById('btn-intercept-work');
    hapticImpact('medium');
    if (workBtn) workBtn.disabled = true;
    const data = await sendInterceptChoice('work');
    if (workBtn) workBtn.disabled = false;

    if (!data || !data.ok) {
        hapticNotification('error');
        if (data?.verse_required) {
            renderDailyVerseUI(data.daily_verse);
            showToast(data.error, 'info');
            return;
        }
        showToast(data?.error || 'Не удалось открыть пропуск по работе.', 'error');
        return;
    }

    hapticNotification('success');
    showGrantedPassView(data, 'Работа');
    notifyNative({ type: 'interceptChoice', choice: 'work', sourceApp: currentInterceptApp });
    loadAllData().catch(() => {});
});

document.getElementById('btn-intercept-purpose')?.addEventListener('click', () => {
    if (cachedDailyVerse && !cachedDailyVerse.read) {
        hapticNotification('warning');
        showToast(`Сначала открой JW Library и отметь стих за ${cachedDailyVerse.verse_date_display}`, 'info');
        return;
    }
    hapticImpact('medium');
    document.getElementById('intercept-main-actions')?.classList.add('hidden');
    document.getElementById('intercept-god-result')?.classList.add('hidden');
    document.getElementById('intercept-satan-warning')?.classList.add('hidden');
    document.getElementById('intercept-purpose-granted')?.classList.add('hidden');
    const errEl = document.getElementById('intercept-purpose-error');
    errEl?.classList.add('hidden');
    document.getElementById('intercept-purpose-panel')?.classList.remove('hidden');
    document.getElementById('intercept-purpose-input')?.focus();
});

document.getElementById('btn-intercept-purpose-cancel')?.addEventListener('click', () => {
    hapticImpact('light');
    document.getElementById('intercept-purpose-panel')?.classList.add('hidden');
    document.getElementById('intercept-god-result')?.classList.remove('hidden');
});

document.getElementById('btn-intercept-purpose-submit')?.addEventListener('click', async () => {
    const input = document.getElementById('intercept-purpose-input');
    const errEl = document.getElementById('intercept-purpose-error');
    const submitBtn = document.getElementById('btn-intercept-purpose-submit');
    const check = validatePurposeReasonClient(input?.value || '');
    if (!check.ok) {
        hapticNotification('warning');
        if (errEl) {
            errEl.textContent = check.error;
            errEl.classList.remove('hidden');
        }
        return;
    }
    errEl?.classList.add('hidden');
    if (submitBtn) submitBtn.disabled = true;

    const data = await sendInterceptChoice('purpose', { reason: check.cleaned });
    if (submitBtn) submitBtn.disabled = false;

    if (!data || !data.ok) {
        hapticNotification('error');
        if (data?.verse_required) {
            renderDailyVerseUI(data.daily_verse);
            document.getElementById('intercept-purpose-panel')?.classList.add('hidden');
            document.getElementById('intercept-god-result')?.classList.remove('hidden');
            showToast(data.error, 'info');
            return;
        }
        if (errEl) {
            errEl.textContent = data?.error || 'Не удалось подтвердить причину.';
            errEl.classList.remove('hidden');
        }
        return;
    }

    hapticNotification('success');
    showGrantedPassView(data, check.cleaned);
    notifyNative({ type: 'interceptChoice', choice: 'purpose', sourceApp: currentInterceptApp });
    loadAllData().catch(() => {});
});

function handleAppReturnTap(e, el) {
    const nativeUrl = el?.dataset?.nativeUrl || '';
    const fallbackUrl = el?.dataset?.fallbackUrl || el?.getAttribute('href') || '';
    if (
        Number(window.__PUREPATH_NATIVE_BUILD__ || 0) >= 2 &&
        nativeUrl &&
        window.webkit &&
        window.webkit.messageHandlers &&
        window.webkit.messageHandlers.purepath
    ) {
        e.preventDefault();
        notifyNative({ type: 'openApp', url: nativeUrl, fallbackUrl });
    }
    setTimeout(() => closeIntercept(), 250);
}

document.getElementById('btn-intercept-launch-app')?.addEventListener('click', (e) => {
    handleAppReturnTap(e, e.currentTarget);
});

document.querySelectorAll('.intercept-app-chip').forEach((chip) => {
    chip.addEventListener('click', (e) => {
        handleAppReturnTap(e, e.currentTarget);
    });
});

document.getElementById('btn-intercept-purpose-dashboard')?.addEventListener('click', () => {
    closeIntercept();
    switchTab('dashboard');
});

document.getElementById('btn-intercept-satan')?.addEventListener('click', () => {
    hapticNotification('warning');
    document.getElementById('intercept-main-actions')?.classList.add('hidden');
    document.getElementById('intercept-god-result')?.classList.add('hidden');
    document.getElementById('intercept-purpose-panel')?.classList.add('hidden');
    document.getElementById('intercept-satan-warning')?.classList.add('hidden');
    document.getElementById('intercept-satan-confirm')?.classList.remove('hidden');
});

document.getElementById('btn-intercept-satan-misclick')?.addEventListener('click', () => {
    hapticImpact('light');
    document.getElementById('intercept-satan-confirm')?.classList.add('hidden');
    document.getElementById('intercept-main-actions')?.classList.remove('hidden');
});

document.getElementById('btn-intercept-satan-proceed')?.addEventListener('click', async () => {
    hapticNotification('warning');
    document.getElementById('intercept-satan-confirm')?.classList.add('hidden');
    document.getElementById('intercept-satan-warning')?.classList.remove('hidden');
    await sendInterceptChoice('satan_prompt');
});

document.getElementById('btn-intercept-to-dashboard')?.addEventListener('click', () => {
    closeIntercept();
    switchTab('dashboard');
});

document.getElementById('btn-intercept-to-spiritual')?.addEventListener('click', () => {
    closeIntercept();
    switchTab('sos');
    document.getElementById('sos-start-screen')?.classList.add('hidden');
    document.getElementById('sos-dynamic-content')?.classList.add('hidden');
    document.getElementById('panic-relapse-section')?.classList.add('hidden');
    document.getElementById('sos-spiritual-content')?.classList.remove('hidden');
    document.getElementById('spiritual-step-select')?.classList.remove('hidden');
    document.getElementById('spiritual-step-study')?.classList.add('hidden');
    document.getElementById('spiritual-step-round2')?.classList.add('hidden');
    document.getElementById('spiritual-step-partner')?.classList.add('hidden');
    updateBackButton();
});

document.getElementById('btn-intercept-satan-stop')?.addEventListener('click', async () => {
    hapticNotification('success');
    await sendInterceptChoice('satan_stop');
    closeIntercept();
    switchTab('sos');
    document.getElementById('btn-start-sos')?.click();
});

document.getElementById('btn-intercept-satan-relapse')?.addEventListener('click', () => {
    closeIntercept();
    switchTab('sos');
    relapseSource = 'panic';
    const triggerSelect = document.getElementById('relapse-trigger');
    if (triggerSelect) {
        triggerSelect.value = 'Искушение в интернете';
    }
    document.getElementById('other-trigger-group')?.classList.add('hidden');
    document.getElementById('panic-relapse-section')?.classList.remove('hidden');
    document.getElementById('relapse-form')?.classList.remove('hidden');
    updateBackButton();
});

document.getElementById('btn-save-app-token')?.addEventListener('click', async () => {
    const btn = document.getElementById('btn-save-app-token');
    const input = document.getElementById('app-token-input');
    const errEl = document.getElementById('app-pairing-error');
    const rawToken = (input?.value || '').trim();

    errEl?.classList.add('hidden');
    if (!rawToken) {
        if (errEl) {
            errEl.textContent = 'Вставь токен из команды /app в Telegram-боте.';
            errEl.classList.remove('hidden');
        }
        return;
    }

    btn.disabled = true;
    btn.querySelector('.spinner')?.classList.remove('hidden');
    btn.querySelector('.btn-text').textContent = 'Проверка...';

    try {
        const resp = await fetch('/api/stats', {
            headers: { 'X-App-Token': rawToken }
        });
        if (!resp.ok) {
            if (errEl) {
                errEl.textContent = resp.status === 401
                    ? 'Токен не подошёл. Проверь команду /app в боте.'
                    : `Ошибка сервера (${resp.status}).`;
                errEl.classList.remove('hidden');
            }
            return;
        }
        setAppToken(rawToken);
        if (input) input.value = '';
        showToast('PurePath подключён к боту!', 'success');
        await loadAllData();
    } catch (e) {
        console.error('Pairing check error:', e);
        if (errEl) {
            errEl.textContent = 'Не удалось подключиться к серверу.';
            errEl.classList.remove('hidden');
        }
    } finally {
        btn.disabled = false;
        btn.querySelector('.spinner')?.classList.add('hidden');
        btn.querySelector('.btn-text').textContent = 'Подключить профиль';
    }
});

window.PurePath = {
    openIntercept,
    closeIntercept,
    setToken(token) {
        setAppToken(token);
        loadAllData();
    }
};

window.addEventListener('hashchange', () => {
    const ctx = parseInterceptContext();
    if (ctx.active) {
        openIntercept(ctx.app);
    }
});

function initCollapsibleSetupCard({ setupId, installedId, markBtnId, reopenBtnId, storageKey, toastMessage }) {
    const setupEl = document.getElementById(setupId);
    const installedEl = document.getElementById(installedId);
    const markBtn = document.getElementById(markBtnId);
    const reopenBtn = document.getElementById(reopenBtnId);
    if (!setupEl || !installedEl) return;

    const applyState = (installed) => {
        setupEl.classList.toggle('hidden', installed);
        installedEl.classList.toggle('hidden', !installed);
    };

    let saved = false;
    try {
        saved = localStorage.getItem(storageKey) === '1';
    } catch (_) {}
    applyState(saved);

    markBtn?.addEventListener('click', () => {
        try {
            localStorage.setItem(storageKey, '1');
        } catch (_) {}
        hapticNotification('success');
        applyState(true);
        showToast(toastMessage, 'success');
    });

    reopenBtn?.addEventListener('click', () => {
        try {
            localStorage.removeItem(storageKey);
        } catch (_) {}
        hapticImpact('light');
        applyState(false);
    });
}

function initDnsFilterCard() {
    initCollapsibleSetupCard({
        setupId: 'dns-filter-setup',
        installedId: 'dns-filter-installed',
        markBtnId: 'btn-dns-mark-installed',
        reopenBtnId: 'btn-dns-reopen',
        storageKey: 'purepath_dns_installed',
        toastMessage: 'Отметка сохранена: DNS-фильтр 18+ активен',
    });
}

function initShortcutsSetupCard() {
    initCollapsibleSetupCard({
        setupId: 'shortcuts-setup-card',
        installedId: 'shortcuts-installed-card',
        markBtnId: 'btn-shortcuts-mark-installed',
        reopenBtnId: 'btn-shortcuts-reopen',
        storageKey: 'purepath_shortcuts_installed',
        toastMessage: 'Отметка сохранена: Команды 1 и 2 подключены',
    });
}

function registerServiceWorker() {
    if (!('serviceWorker' in navigator)) return;
    if ((tg && tg.initData) || window.__PUREPATH_NATIVE__) return;
    navigator.serviceWorker.register('/webapp/sw.js', { scope: '/webapp/' }).catch((e) => {
        console.debug('SW registration skipped:', e);
    });
}

function buildOfflineEmergencyNoteText() {
    const lines = [
        '🛡️ PUREPATH — ОФЛАЙН-ПАМЯТКА',
        '',
        '📜 Главное из соглашения о чистоте:',
        '• Случайно попавшееся видео или фото, от которого ты сразу отвернулся, — не срыв.',
        '• Засматривание, намеренный поиск, секстинг, киберсекс и мастурбация — срыв, счётчик обнуляется.',
        '• Прямо сейчас ты ещё чист. Одна минута иллюзии не стоит чистой совести перед Иеговой.',
        '',
        '🆘 Если накрыло прямо сейчас (3 шага):',
        ...OFFLINE_SOS_STEPS.map((s) => `${s.title} — ${s.description}`),
    ];

    if (cachedPlans?.if_then?.length) {
        lines.push('', '🗺 Мои планы «если…, то…»:');
        cachedPlans.if_then.forEach((p) => lines.push(`• ${p.text}`));
    }
    if (cachedPlans?.reason?.length) {
        lines.push('', '❤️ Ради чего мне важна чистота:');
        cachedPlans.reason.forEach((r) => lines.push(`• ${r.text}`));
    }
    return lines.join('\n');
}

async function copyOfflineEmergencyNote() {
    const text = buildOfflineEmergencyNoteText();
    try {
        if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
            await navigator.clipboard.writeText(text);
        } else {
            const ta = document.createElement('textarea');
            ta.value = text;
            ta.style.position = 'fixed';
            ta.style.opacity = '0';
            document.body.appendChild(ta);
            ta.focus();
            ta.select();
            document.execCommand('copy');
            ta.remove();
        }
        hapticNotification('success');
        showToast('Офлайн-памятка скопирована — вставь её в Заметки Apple', 'success');
    } catch (e) {
        console.error('Copy offline note error:', e);
        hapticNotification('error');
        showToast('Не удалось скопировать текст — попробуй ещё раз', 'error');
    }
}

function initWebBackupCard() {
    const collapsedEl = document.getElementById('web-backup-collapsed');
    const panelEl = document.getElementById('web-backup-panel');
    const openBtn = document.getElementById('btn-web-backup-open');
    const closeBtn = document.getElementById('btn-web-backup-close');
    const copyBtn = document.getElementById('btn-copy-offline-note');

    openBtn?.addEventListener('click', () => {
        hapticImpact('light');
        collapsedEl?.classList.add('hidden');
        panelEl?.classList.remove('hidden');
    });

    closeBtn?.addEventListener('click', () => {
        hapticImpact('light');
        panelEl?.classList.add('hidden');
        collapsedEl?.classList.remove('hidden');
    });

    copyBtn?.addEventListener('click', () => {
        copyOfflineEmergencyNote();
    });
}

document.getElementById('btn-offline-retry')?.addEventListener('click', () => {
    hapticImpact('light');
    loadAllData();
});

window.addEventListener('online', () => {
    loadAllData();
});

// Запуск при загрузке страницы
document.addEventListener('DOMContentLoaded', () => {
    consumeUrlToken();
    hydrateOfflineSnapshot(loadOfflineSnapshot());
    checkDefaultTab();
    loadAllData();
    initHomeScreenShortcut();
    initShortcutsSetupCard();
    initDnsFilterCard();
    initWebBackupCard();
    registerServiceWorker();
    updateBackButton();
    const ctx = parseInterceptContext();
    if (ctx.active) {
        openIntercept(ctx.app);
    }
});