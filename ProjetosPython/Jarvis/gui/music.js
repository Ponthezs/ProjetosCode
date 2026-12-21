// J.A.R.V.I.S — player de música no painel (bloco "06 Música").
// Usa o player oficial do YouTube embutido (IFrame API). A fila de
// "próximas" é o Mix automático do YouTube daquela música (list=RD<id>).
// Chamado pelo Jarvis.py via evaluate_js:
//   window.playMusic({id, title, author})
//   window.musicControl('pause'|'play'|'toggle'|'next'|'prev'|'stop'|'volup'|'voldown')
// A música abaixa sozinha enquanto o Jarvis fala (ver setVoiceState abaixo).
(function () {
    const $ = (id) => document.getElementById(id);
    const api = () => window.pywebview && window.pywebview.api;

    let player = null;
    let apiReady = false;
    let pending = null;      // música pedida antes da API do YouTube carregar
    let volume = 80;
    const DUCK_LEVEL = 0.45;  // volume da música enquanto o Jarvis fala (fração do normal)
    let ducked = false;
    let progressTimer = null;
    let unduckTimer = null;

    // Carrega a IFrame API do YouTube
    const tag = document.createElement('script');
    tag.src = 'https://www.youtube.com/iframe_api';
    document.head.appendChild(tag);
    window.onYouTubeIframeAPIReady = () => {
        apiReady = true;
        if (pending) { const p = pending; pending = null; window.playMusic(p); }
    };

    function fmt(sec) {
        sec = Math.max(0, Math.floor(sec || 0));
        return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, '0')}`;
    }

    function setMeta(title, author) {
        if (title) $('music-title').textContent = title;
        $('music-author').textContent = author || '';
    }

    function setPlayingIcon(playing) {
        $('music-toggle').innerHTML = playing
            ? '<i class="fa-solid fa-pause"></i>'
            : '<i class="fa-solid fa-play"></i>';
        $('music-block').classList.toggle('playing', playing);
    }

    function applyVolume() {
        if (!player || !player.setVolume) return;
        player.setVolume(ducked ? Math.round(volume * DUCK_LEVEL) : volume);
        $('music-volume').value = volume;
    }

    function tick() {
        if (!player || !player.getDuration) return;
        const d = player.getDuration() || 0, t = player.getCurrentTime() || 0;
        $('music-time').textContent = `${fmt(t)} / ${fmt(d)}`;
        $('music-progress-fill').style.width = d ? `${(t / d) * 100}%` : '0%';
    }

    function reportState(active) {
        if (api() && api().set_music_state) api().set_music_state(active);
    }

    window.playMusic = function (song) {
        if (!song || !song.id) return;
        $('music-block').classList.remove('hidden');
        setMeta(song.title || 'Carregando…', song.author || '');
        $('music-cover').style.backgroundImage = `url(https://i.ytimg.com/vi/${song.id}/hqdefault.jpg)`;
        if (!apiReady) { pending = song; return; }

        if (player && player.destroy) player.destroy();
        $('music-player-host').innerHTML = '<div id="music-player"></div>';
        player = new YT.Player('music-player', {
            width: '100%', height: '100%',
            videoId: song.id,
            playerVars: {
                autoplay: 1, playsinline: 1, rel: 0, modestbranding: 1,
                list: 'RD' + song.id,   // Mix do YouTube = fila de próximas
                origin: window.location.origin,
            },
            events: {
                onReady: (e) => { applyVolume(); e.target.playVideo(); },
                onStateChange: (e) => {
                    const playing = e.data === YT.PlayerState.PLAYING;
                    if (e.data === YT.PlayerState.PLAYING || e.data === YT.PlayerState.PAUSED) setPlayingIcon(playing);
                    if (playing) {
                        const d = player.getVideoData ? player.getVideoData() : null;
                        if (d && d.title) {
                            setMeta(d.title, d.author);
                            if (d.video_id) $('music-cover').style.backgroundImage =
                                `url(https://i.ytimg.com/vi/${d.video_id}/hqdefault.jpg)`;
                        }
                    }
                },
                onError: (e) => {
                    // 101/150 = o dono do vídeo não deixa tocar fora do YouTube
                    console.log('Erro no player do YouTube:', e.data);
                    if (player && player.nextVideo) player.nextVideo();
                },
            },
        });
        if (!progressTimer) progressTimer = setInterval(tick, 500);
        reportState(true);
    };

    // Estado atual pra ilha (gui/island.js): capa, título, tempo...
    window.musicInfo = function () {
        if (!player || !player.getPlayerState) return null;
        const d = player.getVideoData ? player.getVideoData() : {};
        return {
            id: (d && d.video_id) || '',
            title: (d && d.title) || $('music-title').textContent,
            author: (d && d.author) || $('music-author').textContent,
            playing: player.getPlayerState() === YT.PlayerState.PLAYING,
            time: player.getCurrentTime ? player.getCurrentTime() : 0,
            duration: player.getDuration ? player.getDuration() : 0,
        };
    };

    window.musicControl = function (cmd) {
        if (!player || !player.getPlayerState) return false;
        const state = player.getPlayerState();
        switch (cmd) {
            case 'pause': player.pauseVideo(); break;
            case 'play': player.playVideo(); break;
            case 'toggle': state === YT.PlayerState.PLAYING ? player.pauseVideo() : player.playVideo(); break;
            case 'next': player.nextVideo(); break;
            case 'prev': player.previousVideo(); break;
            case 'volup': volume = Math.min(100, volume + 15); applyVolume(); break;
            case 'voldown': volume = Math.max(0, volume - 15); applyVolume(); break;
            case 'stop':
                player.stopVideo(); player.destroy(); player = null;
                $('music-block').classList.add('hidden');
                clearInterval(progressTimer); progressTimer = null;
                reportState(false);
                break;
        }
        return true;
    };

    // Abaixa a música enquanto o Jarvis fala e volta depois
    document.addEventListener('DOMContentLoaded', () => {
        const original = window.setVoiceState;
        window.setVoiceState = function (state, text) {
            if (original) original(state, text);
            // abaixa na hora; só volta 1,5 s depois de parar de falar (entre
            // uma frase e outra do Jarvis a música não fica subindo e descendo)
            clearTimeout(unduckTimer);
            if (state === 'speaking') {
                if (!ducked) { ducked = true; applyVolume(); }
            } else if (ducked) {
                unduckTimer = setTimeout(() => { ducked = false; applyVolume(); }, 1500);
            }
        };

        $('music-toggle').addEventListener('click', () => window.musicControl('toggle'));
        $('music-next').addEventListener('click', () => window.musicControl('next'));
        $('music-prev').addEventListener('click', () => window.musicControl('prev'));
        $('music-close').addEventListener('click', () => window.musicControl('stop'));
        $('music-volume').addEventListener('input', (e) => { volume = +e.target.value; applyVolume(); });
        $('music-progress').addEventListener('click', (e) => {
            if (!player || !player.getDuration) return;
            const r = e.currentTarget.getBoundingClientRect();
            player.seekTo(((e.clientX - r.left) / r.width) * player.getDuration(), true);
        });
        $('music-open').addEventListener('click', () => {
            const d = player && player.getVideoData ? player.getVideoData() : null;
            if (d && d.video_id && api()) api().open_url(`https://music.youtube.com/watch?v=${d.video_id}`);
        });
    });
})();
