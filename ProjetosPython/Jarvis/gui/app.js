// J.A.R.V.I.S — lógica do HUD
// As funções window.* abaixo são chamadas pelo Jarvis.py via evaluate_js;
// mantenha os nomes e assinaturas.

document.addEventListener('DOMContentLoaded', () => {
    const $ = (id) => document.getElementById(id);
    const api = () => (window.pywebview && window.pywebview.api) || null;

    const chatMessagesEl = $('chat-messages');
    const chatInputEl = $('chat-input');
    const captionEl = $('caption');
    const voiceStatusTextEl = $('voice-status-text');
    const cmdCountEl = $('cmd-count');

    let commandCounter = 0;
    let cameraActive = false;
    const profiles = ['Geral', 'Trabalho', 'Jogos'];
    let currentProfileIdx = 0;
    const transcript = [];

    const pad = (n) => String(n).padStart(2, '0');
    const hhmm = (d = new Date()) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;

    // ---------- Relógio ----------
    function updateClock() {
        const now = new Date();
        $('live-time').textContent = `${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`;
        $('live-date').textContent = now.toLocaleDateString('pt-BR', { weekday: 'short', day: 'numeric', month: 'short' });
        const w = $('welcome-time');
        if (w && w.textContent === '00:00') w.textContent = hhmm(now);
    }
    setInterval(updateClock, 1000);
    updateClock();

    function escapeHTML(str) {
        return String(str).replace(/[&<>'"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[c]));
    }

    // ---------- Legenda sob o olho (efeito de digitação) ----------
    let captionTimer = null, captionFade = null;
    function showCaption(text) {
        clearInterval(captionTimer);
        clearTimeout(captionFade);
        captionEl.classList.remove('fade');
        const full = text.length > 220 ? text.slice(0, 217).trimEnd() + '…' : text;
        let i = 0;
        captionTimer = setInterval(() => {
            i += 2;
            captionEl.innerHTML = escapeHTML(full.slice(0, i)) + '<span class="cursor"></span>';
            if (i >= full.length) {
                clearInterval(captionTimer);
                captionFade = setTimeout(() => captionEl.classList.add('fade'), 7000);
            }
        }, 28);
    }

    // ---------- Transcrição ----------
    window.addMessage = function (sender, text) {
        const isUser = sender === 'user';
        const entry = document.createElement('div');
        entry.className = `entry ${isUser ? 'user' : 'jarvis'}`;
        const time = hhmm();
        entry.innerHTML = `
            <div class="entry-meta"><span class="who">${isUser ? 'você' : 'jarvis'}</span><span>${time}</span></div>
            <p>${escapeHTML(text)}</p>`;
        chatMessagesEl.appendChild(entry);
        chatMessagesEl.scrollTop = chatMessagesEl.scrollHeight;
        transcript.push(`[${time}] ${isUser ? 'Você' : 'Jarvis'}: ${text}`);

        if (isUser) {
            commandCounter++;
            cmdCountEl.textContent = commandCounter;
        } else {
            showCaption(text);
        }
    };

    // ---------- Telemetria + sparkline da CPU ----------
    const cpuHistory = [];
    const sparkLine = $('cpu-spark-line');
    function drawSpark() {
        if (cpuHistory.length < 2) return;
        const step = 100 / (40 - 1);
        const offset = 40 - cpuHistory.length;
        sparkLine.setAttribute('points', cpuHistory
            .map((v, i) => `${((i + offset) * step).toFixed(2)},${(24 - (v / 100) * 22 - 1).toFixed(2)}`)
            .join(' '));
    }

    window.updateSystemStats = function (data) {
        if (!data) return;
        if (data.cpu_percent !== undefined) {
            const cpu = Math.round(data.cpu_percent);
            $('cpu-val').textContent = `${cpu}%`;
            $('cpu-num').textContent = `${cpu}%`;
            $('cpu-bar').style.width = `${data.cpu_percent}%`;
            cpuHistory.push(data.cpu_percent);
            if (cpuHistory.length > 40) cpuHistory.shift();
            drawSpark();
        }
        if (data.ram_used_gb !== undefined) {
            $('ram-val').textContent = `${data.ram_used_gb} GB`;
            $('ram-num').textContent = `${Math.round(data.ram_percent)}%`;
            $('ram-bar').style.width = `${data.ram_percent}%`;
        }
        // temperatura: verde < 70, amarelo < 85, vermelho acima
        const setTemp = (id, t) => {
            const el = $(id);
            if (t === undefined || t === null) { el.textContent = '--°'; el.className = 'temp-chip'; return; }
            el.textContent = `${Math.round(t)}°C`;
            el.className = 'temp-chip ' + (t >= 85 ? 'hot' : t >= 70 ? 'warm' : 'ok');
        };
        setTemp('cpu-temp', data.cpu_temp);
        if (data.gpu_percent !== undefined) {
            $('gpu-metric').classList.remove('hidden');
            $('gpu-num').textContent = `${Math.round(data.gpu_percent)}%`;
            $('gpu-mem').textContent = `${data.gpu_mem_used_gb}/${data.gpu_mem_total_gb} GB`;
            $('gpu-bar').style.width = `${data.gpu_percent}%`;
            setTemp('gpu-temp', data.gpu_temp);
        }
        if (data.net_down_mbs !== undefined) {
            const fmtNet = (mbs) => mbs >= 1 ? `${mbs.toFixed(1)} MB/s` : `${Math.round(mbs * 1000)} KB/s`;
            $('net-down').textContent = fmtNet(data.net_down_mbs);
            $('net-up').textContent = fmtNet(data.net_up_mbs);
        }
        if (data.disk_used_gb !== undefined) {
            $('disk-num').textContent = `${data.disk_used_gb}/${data.disk_total_gb} GB`;
        }
        if (data.uptime) {
            $('uptime-clock').textContent = data.uptime;
            $('uptime-mini').textContent = data.uptime;
        }
    };

    // ---------- Clima ----------
    window.updateWeather = function (data) {
        if (!data) return;
        if (data.temp) { $('weather-temp').textContent = data.temp; $('top-temp').textContent = data.temp; }
        if (data.city) { $('weather-city').textContent = data.city; $('top-city').textContent = data.city; }
        if (data.desc) $('weather-desc').textContent = data.desc;
        if (data.humidity) $('weather-humidity').textContent = data.humidity;
        if (data.wind) $('weather-wind').textContent = data.wind;
        if (data.feels_like) $('weather-feels').textContent = data.feels_like;
    };

    // ---------- Estado da voz -> olho + HUD ----------
    const DEFAULT_LABEL = { listening: 'Escutando comandos...', speaking: 'Falando...', processing: 'Processando...', idle: 'Pronto' };
    window.setVoiceState = function (state, text) {
        if (!DEFAULT_LABEL[state]) state = 'idle';
        if (window.jarvisEye) window.jarvisEye.setState(state);
        voiceStatusTextEl.textContent = text || DEFAULT_LABEL[state];
        document.body.dataset.state = state;
    };

    window.updateGestureStatus = function (gestureText) {
        if (gestureText) $('gesture-badge').textContent = gestureText;
    };

    // ---------- Envio de comandos ----------
    function handleSendMessage(customText) {
        const text = (customText || chatInputEl.value).trim();
        if (!text) return;
        window.addMessage('user', text);
        if (!customText) chatInputEl.value = '';
        if (api()) {
            Promise.resolve(api().process_user_message(text)).then((answer) => {
                if (answer) window.addMessage('jarvis', answer);
            });
        }
    }

    $('btn-send').addEventListener('click', () => handleSendMessage());
    chatInputEl.addEventListener('keydown', (e) => { if (e.key === 'Enter') handleSendMessage(); });
    document.querySelectorAll('.cmd-pill').forEach((pill) =>
        pill.addEventListener('click', () => handleSendMessage(pill.dataset.cmd)));

    // "/" foca a barra de comando, Esc tira o foco / fecha o modal
    document.addEventListener('keydown', (e) => {
        if (e.key === '/' && document.activeElement !== chatInputEl && !e.target.matches('input, select, textarea')) {
            e.preventDefault();
            chatInputEl.focus();
        } else if (e.key === 'Escape') {
            closeModal();
            chatInputEl.blur();
        }
    });
    $('ctrl-keyboard').addEventListener('click', () => chatInputEl.focus());

    $('btn-clear-chat').addEventListener('click', () => {
        chatMessagesEl.innerHTML = '';
        transcript.length = 0;
    });

    $('btn-export-chat').addEventListener('click', () => {
        const blob = new Blob([transcript.join('\n') || '(conversa vazia)'], { type: 'text/plain;charset=utf-8' });
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = `jarvis-conversa-${new Date().toISOString().slice(0, 10)}.txt`;
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    });

    // Microfone: só visual por enquanto (o Python não expõe liga/desliga)
    $('ctrl-mic').addEventListener('click', (e) => e.currentTarget.classList.toggle('active'));

    // ---------- Perfil ----------
    $('profile-pill').addEventListener('click', () => {
        currentProfileIdx = (currentProfileIdx + 1) % profiles.length;
        const p = profiles[currentProfileIdx];
        $('profile-name').textContent = p;
        if (api()) api().set_profile(p);
        window.addMessage('jarvis', `Perfil alterado para ${p}.`);
    });

    // ---------- Configurações ----------
    const modal = $('settings-modal');
    const settingVoiceEl = $('setting-voice');
    function closeModal() { modal.classList.add('hidden'); }
    $('btn-settings').addEventListener('click', () => modal.classList.remove('hidden'));
    $('btn-close-modal').addEventListener('click', closeModal);
    $('btn-cancel-settings').addEventListener('click', closeModal);
    modal.addEventListener('click', (e) => { if (e.target === modal) closeModal(); });

    $('setting-smoothing').addEventListener('input', (e) => {
        $('smoothing-val-label').textContent = `Nível ${e.target.value}`;
    });

    function syncElevenVoiceIdVisibility() {
        $('elevenlabs-voice-id-group').classList.toggle('hidden', settingVoiceEl.value !== 'ElevenLabs');
    }
    settingVoiceEl.addEventListener('change', syncElevenVoiceIdVisibility);
    syncElevenVoiceIdVisibility();

    $('btn-save-settings').addEventListener('click', () => {
        const city = $('setting-city').value.trim() || 'Maringá';
        const profile = $('setting-profile').value;
        $('profile-name').textContent = profile;
        currentProfileIdx = Math.max(0, profiles.indexOf(profile));
        if (api()) {
            api().save_settings({
                city,
                profile,
                voice: settingVoiceEl.value,
                elevenlabs_voice_id: $('setting-elevenlabs-voice-id').value.trim(),
                smoothing: parseInt($('setting-smoothing').value, 10),
            });
        }
        window.addMessage('jarvis', `Configurações salvas. Cidade: ${city}, perfil: ${profile}.`);
        closeModal();
    });

    // ---------- Câmera & gestos ----------
    const gesturesPill = $('pill-gestures');
    let frameTimer = null;

    function pollCameraFrame() {
        if (!api() || !cameraActive) return;
        api().get_camera_frame().then((src) => {
            if (src && cameraActive) $('camera-stream').src = src;
        });
    }

    function toggleCameraGestures() {
        if (!api()) return;
        Promise.resolve(api().toggle_gestures(!cameraActive)).then((running) => {
            syncGestureUI(!!running);
            window.addMessage('jarvis', running ? 'Controle por gestos ativado.' : 'Controle por gestos desativado.');
        });
    }

    // Deixa a GUI igual ao estado real (os gestos também ligam/desligam por voz)
    function syncGestureUI(running) {
        if (gesturesPill) {
            gesturesPill.textContent = running ? 'desativar gestos' : 'ativar gestos';
            gesturesPill.dataset.cmd = running ? 'Desativar gestos' : 'Ativar gestos';
        }
        if (running === cameraActive) return;
        cameraActive = running;
        if (running && !frameTimer) frameTimer = setInterval(pollCameraFrame, 80);
        if (!running && frameTimer) { clearInterval(frameTimer); frameTimer = null; $('camera-stream').src = ''; }
        $('camera-placeholder').classList.toggle('hidden', cameraActive);
        $('camera-stream').classList.toggle('hidden', !cameraActive);
        $('gesture-status-bar').classList.toggle('hidden', !cameraActive);
        $('btn-toggle-cam').style.color = cameraActive ? 'rgb(var(--accent))' : '';
        $('ctrl-cam').classList.toggle('active', cameraActive);
        document.querySelector('.vision').classList.toggle('on', cameraActive);
    }
    $('btn-toggle-cam').addEventListener('click', toggleCameraGestures);
    $('ctrl-cam').addEventListener('click', toggleCameraGestures);

    // ---------- Atualizações periódicas ----------
    function poll() {
        if (!api()) return;
        api().get_system_stats().then(window.updateSystemStats);
    }
    function pollGestures() {
        if (!api()) return;
        api().get_gesture_state().then((s) => {
            if (!s) return;
            syncGestureUI(!!s.running);
            window.updateGestureStatus(s.text);
        });
    }
    setInterval(poll, 1000);
    setInterval(pollGestures, 250);
    $('refresh-stats').addEventListener('click', poll);
    $('refresh-weather').addEventListener('click', () => {
        if (api()) api().get_weather().then(window.updateWeather);
    });

    window.setVoiceState('listening');
});
