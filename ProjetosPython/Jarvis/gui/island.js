// J.A.R.V.I.S — ilha dinâmica + controles da janela sem moldura.
//
// Modos (o Jarvis.py redimensiona a janela, com animação, e chama window.setMode):
//   'island'   -> pílula pequena no topo da tela, sempre visível
//   'music'    -> pílula com mini player (capa, título, ⏮ ⏯ ⏭, progresso)
//   'expanded' -> ilha maior, mostrando o que você disse e a resposta
//   'full'     -> HUD completo
// Ao ouvir "Jarvis" o Python chama window.islandWake(true) e expande a ilha;
// depois que ele responde e fica quieto alguns segundos, ela volta ao modo
// compacto (com o mini player, se tiver música).
(function () {
    const $ = (id) => document.getElementById(id);
    const api = () => window.pywebview && window.pywebview.api;
    const COLLAPSE_AFTER_MS = 7000;

    let mode = 'full';
    let awake = false;
    let collapseTimer = null;
    let musicActive = false;
    let lastCoverId = '';
    let lastTitle = '';

    const isCompact = () => mode === 'island' || mode === 'music';
    const isIsland = () => isCompact() || mode === 'expanded';
    const compactMode = () => (musicActive ? 'music' : 'island');

    window.setMode = function (m) {
        mode = m;
        document.body.classList.remove('mode-island', 'mode-music', 'mode-expanded', 'mode-full');
        document.body.classList.add('mode-' + m);
        if (isCompact()) { $('island-user').textContent = ''; $('island-reply').textContent = ''; }
        updateStatus();
        if (m === 'music') lastTitle = '';  // recalcula o letreiro com a largura nova
    };

    function requestMode(m) {
        if (m === mode) return;
        if (api() && api().set_mode) api().set_mode(m);
    }

    function scheduleCollapse() {
        clearTimeout(collapseTimer);
        if (mode !== 'expanded') return;
        collapseTimer = setTimeout(() => {
            if (mode === 'expanded' && !awake && document.body.dataset.state !== 'speaking') requestMode(compactMode());
            else scheduleCollapse();
        }, COLLAPSE_AFTER_MS);
    }

    function updateStatus() {
        const state = document.body.dataset.state;
        let text = 'diga “Jarvis”';
        if (state === 'speaking') text = 'falando…';
        else if (state === 'processing') text = 'pensando…';
        else if (awake) text = 'ouvindo, senhor…';
        $('island-status').textContent = text;
        document.body.classList.toggle('awake', awake);
    }

    // chamado pelo Python ao ouvir o nome (true) e depois de responder (false)
    window.islandWake = function (on) {
        awake = !!on;
        if (awake) {
            $('island-user').textContent = '';
            $('island-reply').textContent = '';
            if (isIsland()) requestMode('expanded');
        }
        updateStatus();
        scheduleCollapse();
    };

    // "Artista - Topic" / "ArtistaVEVO" -> "Artista"
    function cleanAuthor(a) {
        return (a || '').replace(/\s*-\s*topic$/i, '').replace(/\s*vevo$/i, '').trim();
    }

    function fmt(sec) {
        sec = Math.max(0, Math.floor(sec || 0));
        return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, '0')}`;
    }

    // Título comprido rola devagar (letreiro)
    function setTitle(title) {
        if (title === lastTitle) return;
        lastTitle = title;
        const el = $('ip-title');
        el.textContent = title || '—';
        el.classList.remove('marquee');
        requestAnimationFrame(() => {
            const overflow = el.scrollWidth - el.parentElement.clientWidth;
            if (overflow > 4) {
                el.style.setProperty('--marquee-dist', `-${overflow + 40}px`);
                el.style.setProperty('--marquee-dur', `${Math.max(6, (overflow + 40) / 22)}s`);
                el.classList.add('marquee');
            }
        });
    }

    // Sincroniza o mini player com o player do painel (gui/music.js)
    function syncMusic() {
        const block = $('music-block');
        const active = !!(block && !block.classList.contains('hidden'));
        const info = active && window.musicInfo ? window.musicInfo() : null;

        // expandida: só o título pequeno na linha de status
        $('island-music').classList.toggle('hidden', !active);
        if (active) $('island-music-title').textContent = (info && info.title) || $('music-title').textContent;
        document.body.classList.toggle('music-playing', !!(info && info.playing));

        if (info) {
            setTitle(info.title);
            $('ip-author').textContent = cleanAuthor(info.author);
            if (info.id && info.id !== lastCoverId) {
                lastCoverId = info.id;
                $('ip-cover').style.backgroundImage = `url(https://i.ytimg.com/vi/${info.id}/hqdefault.jpg)`;
            }
            $('ip-toggle').innerHTML = info.playing
                ? '<i class="fa-solid fa-pause"></i>' : '<i class="fa-solid fa-play"></i>';
            $('ip-progress-fill').style.width = info.duration ? `${(info.time / info.duration) * 100}%` : '0%';
            $('ip-time').textContent = `${fmt(info.time)} / ${fmt(info.duration)}`;
        }

        // começou/parou a música com a ilha recolhida -> troca o formato
        if (active !== musicActive) {
            musicActive = active;
            if (isCompact()) requestMode(compactMode());
        }
    }

    document.addEventListener('DOMContentLoaded', () => {
        // Espelha estado e mensagens do HUD na ilha
        const origState = window.setVoiceState;
        window.setVoiceState = function (state, text) {
            if (origState) origState(state, text);
            updateStatus();
            if (state === 'speaking' && isCompact()) requestMode('expanded');
            scheduleCollapse();
        };
        const origMsg = window.addMessage;
        window.addMessage = function (sender, text) {
            if (origMsg) origMsg(sender, text);
            if (sender === 'user') $('island-user').textContent = text;
            else $('island-reply').textContent = text;
            if (isCompact()) requestMode('expanded');
            scheduleCollapse();
        };

        setInterval(syncMusic, 500);

        // A borda da ilha é desenhada pelo Windows: manda a cor de destaque atual
        let lastAccent = '';
        setInterval(() => {
            const acc = getComputedStyle(document.documentElement).getPropertyValue('--accent').trim();
            if (acc && acc !== lastAccent && api() && api().set_accent) {
                lastAccent = acc;
                const [r, g, b] = acc.split(',').map((v) => parseInt(v, 10) || 0);
                api().set_accent(r, g, b);
            }
        }, 700);

        // Controles do mini player (não abrem o painel)
        const ctl = (id, cmd) => $(id).addEventListener('click', (e) => {
            e.stopPropagation();
            const ok = window.musicControl ? window.musicControl(cmd) : false;
            if (api() && api().log) api().log(`ilha: botão ${cmd} -> ${ok}`);
            setTimeout(syncMusic, 150);
        });
        ctl('ip-prev', 'prev');
        ctl('ip-toggle', 'toggle');
        ctl('ip-next', 'next');

        // Clique na ilha abre o painel
        $('island').addEventListener('click', () => requestMode('full'));

        // Controles da janela
        $('win-min').addEventListener('click', () => requestMode(compactMode()));
        $('win-max').addEventListener('click', () => api() && api().window_toggle_maximize());
        $('win-close').addEventListener('click', () => api() && api().window_close());
        document.querySelector('.topbar').addEventListener('dblclick', (e) => {
            if (!e.target.closest('button') && api()) api().window_toggle_maximize();
        });
    });
})();
