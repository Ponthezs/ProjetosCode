import os
import re
import urllib.parse
import json
import time
import queue
import threading
import datetime
import webbrowser

import numpy as np

# SpeechRecognition (Reconhecedor de Alta Precisão). A captura de áudio usa
# sounddevice (abaixo) em vez do sr.Microphone()/PyAudio: o PyAudio não tem
# wheel pré-compilada pro Windows em versões novas do Python e exige o
# Microsoft C++ Build Tools pra compilar do zero. Como o sounddevice já é
# necessário para o fallback Vosk, usamos ele também para o reconhecimento
# online do Google, e assim o app não depende de PyAudio em nenhum caminho.
try:
    import speech_recognition as sr
except ImportError:
    sr = None

try:
    import sounddevice as sd
except ImportError:
    sd = None

try:
    from vosk import Model, KaldiRecognizer
except ImportError:
    Model, KaldiRecognizer = None, None

from core import SystemInfo, ConversationalBrain, AppLauncher, GestureController
from core.system import SystemStats
from core.weather import WeatherService
from core.tts import TTSEngine
from core import media, websearch, briefing, pc_agent
from core.clap import ClapDetector
from core.winmode import WindowModes
from core.wakeword import WakeWordListener
from nlu.classifier import classify

# ==============================================================================
# INICIALIZAÇÃO DE SUBSISTEMAS E BRAIN CONVERSACIONAL
# ==============================================================================
brain = ConversationalBrain()
sys_stats = SystemStats()
weather_svc = WeatherService(default_city="Maringá")
app_launcher = AppLauncher()

# Jarvis com acesso ao PC: o Gemini usa as ferramentas de core/pc_agent.py
pc_agent.sys_stats = sys_stats
pc_agent.app_launcher = app_launcher
brain.pc_tools = pc_agent.TOOLS
brain.pc_prompt = pc_agent.AGENT_PROMPT
gesture_controller = GestureController()

window = None # Instância da janela GUI (PyWebView)
is_listening_active = False

def _on_voice_state_change(state, label):
    """Repassa o estado da fala (falando/escutando) para a GUI."""
    if window:
        try:
            window.evaluate_js(f"window.setVoiceState('{state}', '{label}');")
        except Exception:
            pass

# Motor de TTS: sintetiza por sentença em pipeline (a próxima sentença é
# gerada enquanto a atual está tocando, o que deixa a fala bem mais fluida
# em respostas longas) e suporta trocar de voz/provedor em tempo real via
# voice_config.json ou pelo modal de configurações da GUI. Detalhes de
# configuração e onde ouvir vozes antes de escolher: ver core/tts.py.
tts_engine = TTSEngine(on_state_change=_on_voice_state_change)

# Wake word ("Jarvis, ..."): opcional, via Porcupine. Se não estiver
# configurado (sem pvporcupine/AccessKey), o Jarvis volta sozinho ao modo
# antigo de sempre escutar. Ver core/wakeword.py para como configurar.
wake_word_listener = WakeWordListener()

def speak(text):
    """Fala o texto em uma thread separada, sem bloquear quem chamou."""
    threading.Thread(target=tts_engine.speak, args=(text,), daemon=True).start()

# Helper para extração de nome de cidade
def extract_city_name(text):
    match = re.search(r'(?:em|de|para|na cidade de)\s+([a-zA-ZÀ-ÿ\s]+)', text, re.IGNORECASE)
    if match:
        city = match.group(1).strip()
        city = re.sub(r'\b(hoje|agora|nesta|semana|mês)\b', '', city, flags=re.IGNORECASE).strip()
        return city
    return None

# ==============================================================================
# LÓGICA DE PROCESSAMENTO DE INTENÇÕES
# ==============================================================================
_welcome_music_at = 0.0
_welcome_running = False
music_panel_active = False

def play_song(song):
    """Toca no player do painel (gui/music.js); sem GUI, abre no navegador."""
    global music_panel_active
    if window:
        try:
            window.evaluate_js(f"window.playMusic({json.dumps(song)});")
            music_panel_active = True
            return
        except Exception as e:
            print("Aviso ao tocar no painel, abrindo no navegador:", e)
    media.open_in_browser(song=song)

def music_control(cmd):
    """Manda o comando pro player do painel. False se ele não estiver tocando."""
    if not (window and music_panel_active):
        return False
    try:
        return bool(window.evaluate_js(f"window.musicControl({json.dumps(cmd)});"))
    except Exception as e:
        print("Aviso no controle do player:", e)
        return False


def _show_jarvis_message(text):
    if window and text:
        try:
            window.evaluate_js(f"window.addMessage('jarvis', {json.dumps(text)});")
        except Exception:
            pass

def welcome_sequence():
    """Palma dupla 👏👏, nesta ordem:
    Back in Black de fundo -> boas-vindas + temperatura -> notícias de
    tecnologia + bolsa -> "O que teremos para hoje?"."""
    global _welcome_music_at, _welcome_running
    if _welcome_running:
        return
    _welcome_running = True
    try:
        _welcome_sequence_inner()
    finally:
        _welcome_running = False

def _welcome_sequence_inner():
    set_window_mode("full")
    cfg = clap_detector.config
    city = cfg.get("city", "Maringá")
    global _welcome_music_at
    # não recomeça a música se ela foi aberta há pouco
    if time.time() - _welcome_music_at > 300:
        vid = media.extract_video_id(cfg.get("music_url", "pAgnJDJN4VA")) or "pAgnJDJN4VA"
        song = media.video_info(vid)
        song["title"] = song["title"] or "Back in Black"
        play_song(song)
        _welcome_music_at = time.time()

    # boletim (notícias + bolsa) já vai sendo preparado em paralelo
    briefing_result = {}
    def _prepare_briefing():
        try:
            briefing_result["text"] = briefing.build_briefing(brain) if cfg.get("briefing", True) else ""
        except Exception as e:
            print("Aviso ao montar o boletim:", e)
            briefing_result["text"] = ""
    briefing_thread = threading.Thread(target=_prepare_briefing, daemon=True)
    briefing_thread.start()

    w_data = weather_svc.get_weather(city=city)
    if window:
        try:
            window.evaluate_js(f"window.updateWeather({json.dumps(w_data)});")
        except Exception:
            pass

    time.sleep(2.5)  # deixa a música começar antes de falar
    temp = str(w_data.get("temp", "")).replace("°C", "").replace("°", "").strip()
    desc = str(w_data.get("desc", "")).strip().lower()
    greeting = f"Bem-vindo, senhor. Lá fora, em {w_data.get('city', city)}, faz {temp} graus"
    greeting += f", com {desc}." if desc else "."
    _show_jarvis_message(greeting)
    tts_engine.speak(greeting)  # direto (bloqueante) pra garantir a ordem das falas

    briefing_thread.join(timeout=15)
    closing = (briefing_result.get("text") or "").strip()
    closing = (closing + " " if closing else "") + "O que teremos para hoje?"
    _show_jarvis_message(closing)
    tts_engine.speak(closing)

clap_detector = ClapDetector(on_double_clap=welcome_sequence, is_muted=lambda: tts_engine.is_busy() or _welcome_running)

def _search_and_reply(query):
    """Roda a pesquisa web em segundo plano e fala/mostra o resultado."""
    reply, links = websearch.answer(query, brain=brain)
    if links:
        print("[Pesquisa] Fontes:", ", ".join(links[:3]))
    speak(reply)
    if window:
        try:
            window.evaluate_js(f"window.addMessage('jarvis', {json.dumps(reply)});")
        except Exception as e:
            print("Erro ao enviar resposta para UI:", e)

_PC_WORDS = r'\b(pc|computador|m[áa]quina|notebook|cpu|processador|gpu|placa de v[íi]deo|ram|mem[óo]ria|sistema|hardware|bateria)\b'
_PC_ASK = r'\b(temperatura|quente|esquent\w*|graus|uso|usando|utiliza\w*|consum\w*|status|desempenho|como (est[áa]|t[áa])|carga|bateria)\b'

def _is_pc_status_question(t):
    return bool(re.search(_PC_WORDS, t) and re.search(_PC_ASK, t))

def _pc_status_reply(t):
    s = sys_stats.get_stats()
    parts = []
    want_temp = re.search(r'temperatura|quente|esquent|graus', t)
    want_gpu = re.search(r'gpu|placa de v', t)
    cpu_t, gpu_t = s.get("cpu_temp"), s.get("gpu_temp")
    want_cpu = re.search(r'cpu|processador', t)
    if want_temp:
        if cpu_t and (want_cpu or not want_gpu): parts.append(f"o processador está a {round(cpu_t)} graus")
        if gpu_t and (want_gpu or not want_cpu): parts.append(f"a placa de vídeo está a {round(gpu_t)} graus")
    else:
        cpu = f"o processador está em {round(s['cpu_percent'])} por cento de uso"
        if cpu_t: cpu += f", a {round(cpu_t)} graus"
        if not want_gpu or re.search(r'pc|computador|m[áa]quina|notebook|cpu|processador', t):
            parts.append(cpu)
        if s.get("gpu_percent") is not None:
            parts.append(f"a placa de vídeo em {round(s['gpu_percent'])} por cento" + (f", a {round(gpu_t)} graus" if gpu_t else ""))
        if not want_gpu:
            parts.append(f"a memória em {round(s['ram_percent'])} por cento")
    if not parts:
        return "Não consegui ler os sensores agora, senhor."
    hot = (cpu_t or 0) >= 85 or (gpu_t or 0) >= 85
    tail = " Está bem quente, senhor, vale ver o que está pesando." if hot else ""
    return "Senhor, " + ", ".join(parts[:-1]) + (" e " if len(parts) > 1 else "") + parts[-1] + "." + tail

def process_intent(text):
    text_clean = text.strip()
    if not text_clean:
        return "Não entendi o que você disse."

    entity = classify(text_clean)
    print(f"[NLU] Texto: '{text_clean}' -> Intenção: '{entity}'")

    response = ""
    t_lower = text_clean.lower()

    # 0. CONFIRMAÇÃO de ação perigosa pedida antes ("confirma" / qualquer outra coisa cancela)
    if pc_agent.has_pending():
        response = pc_agent.resolve_pending(text_clean)

    # 0b. STATUS DO PC ("temperatura da máquina", "como tá o uso do pc")
    elif _is_pc_status_question(t_lower):
        response = _pc_status_reply(t_lower)

    # 1. CONTROLE POR GESTOS DA WEBCAM
    # (o "desativar" vem primeiro: "desativar gestos" contém "ativar gestos")
    elif re.search(r'\b(desativ\w*|deslig\w*|par[ae]r?|encerr\w*|fech\w*|tir\w*|sem)\b.{0,15}\bgestos?\b', t_lower):
        gesture_controller.stop()
        response = "Controle por gestos desativado, senhor."
    elif re.search(r'\b(ativ\w*|lig\w*|inici\w*|abr\w*)\b.{0,15}\bgestos?\b', t_lower) or 'controle por gestos' in t_lower:
        gesture_controller.start()
        response = "Controle por gestos da webcam ativado com sucesso, senhor!"

    # 1a. CANAL DO YOUTUBE ("abre o canal do Felipe Neto")
    elif (channel_name := media.parse_channel_request(text_clean)):
        channel = media.find_channel(channel_name)
        if channel:
            webbrowser.open(channel["url"])
            response = f"Abrindo o canal {channel['title']} no YouTube, senhor."
        else:
            webbrowser.open("https://www.youtube.com/results?search_query=" + urllib.parse.quote(channel_name))
            response = f"Não encontrei o canal {channel_name}, abri a busca no YouTube."

    # 1b. CONTROLE DE MÚSICA (pausar/próxima/anterior) e TOCAR MÚSICA
    elif (control := media.parse_control(t_lower)):
        cmd, key, response = control
        if not music_control(cmd):
            media.press_media_key(key)
    elif (song_query := media.parse_play_request(text_clean)):
        song = media.find_song(song_query)
        if song:
            play_song(song)
            response = f"Tocando {song['title']}, senhor."
        else:
            media.open_in_browser(query=song_query)
            response = f"Não achei exatamente {song_query}, abri a busca no YouTube Music."

    # 1c. PESQUISA NA INTERNET (responde em segundo plano, falando o resultado)
    elif (query := websearch.parse_search_request(text_clean)):
        threading.Thread(target=_search_and_reply, args=(query,), daemon=True).start()
        response = f"Pesquisando sobre {query}, senhor."

    # 1d. PAINEL x ILHA
    elif re.search(r'\b(abr\w*|mostr\w*|exib\w*|expand\w*)\b.{0,12}\b(painel|hud|interface|tela cheia)\b', t_lower):
        set_window_mode("full")
        response = "Painel aberto, senhor."
    elif re.search(r'\bmodo ilha\b|\b(fech\w*|minimiz\w*|recolh\w*|escond\w*)\b.{0,12}\b(painel|hud|interface)\b', t_lower):
        set_window_mode(compact_mode())
        response = "Às ordens, senhor."

    # 2. FECHAR APLICATIVOS OU JOGOS
    elif any(k in t_lower for k in ['fechar', 'fecha', 'feche', 'encerrar', 'encerre', 'desligar']) \
            and not re.search(r'\b(pc|computador|m[áa]quina|notebook|windows)\b', t_lower):
        close_res = app_launcher.close(text_clean)
        if close_res:
            response = close_res
        else:
            response = f"Tentando fechar {text_clean}."

    # 3. ABRIR APLICATIVOS OU JOGOS DIRETO
    elif re.search(r'\b(abrir|abra|abre|iniciar|inicia|executar|jogar)\b', t_lower):
        app_response = app_launcher.launch(text_clean)
        if app_response:
            response = app_response
        else:
            response = f"Tentando abrir {text_clean}."

    # 4. Checagem de Clima Dinâmico
    elif any(k in t_lower for k in ['clima', 'tempo', 'graus', 'temperatura', 'previsão']):
        extracted_city = extract_city_name(text_clean)
        w_data = weather_svc.get_weather(city=extracted_city if extracted_city else "Maringá")
        
        if window:
            try:
                window.evaluate_js(f"window.updateWeather({json.dumps(w_data)});")
            except Exception:
                pass

        response = f"Neste momento em {w_data['city']}, está fazendo {w_data['temp']} com clima {w_data['desc']}."

    # 5. Checagem de Horas e Data
    elif entity == 'time|getTime' or 'hora' in t_lower:
        response = SystemInfo.get_time()
    elif entity == 'time|getDate' or 'data' in t_lower or ('hoje' in t_lower and 'clima' not in t_lower):
        response = SystemInfo.get_date()

    # 6. Modo Conversacional Inteligente Humano
    else:
        response = brain.get_response(text_clean, intent=entity)

    speak(response)
    return response

# ==============================================================================
# CAPTURA DE ÁUDIO VIA SOUNDDEVICE (sem depender de PyAudio)
# ==============================================================================
def _rms16(data_bytes):
    """Energia RMS de um buffer PCM int16, para detectar fala vs. silêncio
    (substitui o que o audioop/PyAudio faziam por baixo dos panos)."""
    if not data_bytes:
        return 0.0
    arr = np.frombuffer(data_bytes, dtype=np.int16)
    if arr.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(arr.astype(np.float64) ** 2)))

def _listen_loop_google(r, samplerate=16000, chunk_ms=30):
    """Captura contínua pelo sounddevice, detecta início/fim de fala por
    energia (imitando r.listen()) e manda cada frase pro Google STT."""
    chunk_samples = int(samplerate * chunk_ms / 1000)
    silence_chunks_needed = max(1, int(r.pause_threshold * 1000 / chunk_ms))
    min_speaking_chunks = max(1, int(r.phrase_threshold * 1000 / chunk_ms))

    audio_q = queue.Queue()

    def callback(indata, frames, time_info, status):
        # ignora o microfone enquanto o Jarvis fala (senão ele ouve a si mesmo)
        if tts_engine.is_busy():
            return
        audio_q.put(bytes(indata))

    print("[STT Automatico] Microfone (sounddevice) ativado e escutando instantaneamente!")
    with sd.RawInputStream(samplerate=samplerate, blocksize=chunk_samples, dtype='int16', channels=1, callback=callback):
        frames = []
        speaking = False
        silence_run = 0
        speaking_run = 0

        while True:
            data = audio_q.get()
            energy = _rms16(data)

            if energy > r.energy_threshold:
                if not speaking:
                    frames = []
                    speaking_run = 0
                speaking = True
                silence_run = 0
                speaking_run += 1
                frames.append(data)
            elif speaking:
                silence_run += 1
                frames.append(data)
                if silence_run >= silence_chunks_needed:
                    if speaking_run >= min_speaking_chunks:
                        raw = b"".join(frames)
                        audio = sr.AudioData(raw, samplerate, 2)
                        try:
                            recognized_text = r.recognize_google(audio, language="pt-BR").strip()
                            if recognized_text:
                                handle_recognized_voice(recognized_text)
                        except sr.UnknownValueError:
                            pass
                        except sr.RequestError as e:
                            print("Aviso no serviço de voz online:", e)
                            raise
                    speaking = False
                    frames = []
                    speaking_run = 0
                    silence_run = 0

def _capture_single_command(r, samplerate=16000, chunk_ms=30, start_timeout_s=6):
    """Grava UMA frase (usado depois de ouvir a wake word) e reconhece via
    Google. Retorna o texto, ou None se não falou nada a tempo ou não deu
    pra entender."""
    chunk_samples = int(samplerate * chunk_ms / 1000)
    silence_chunks_needed = max(1, int(r.pause_threshold * 1000 / chunk_ms))
    min_speaking_chunks = max(1, int(r.phrase_threshold * 1000 / chunk_ms))
    max_wait_chunks = max(1, int(start_timeout_s * 1000 / chunk_ms))

    audio_q = queue.Queue()

    def callback(indata, frames, time_info, status):
        # ignora o microfone enquanto o Jarvis fala (senão ele ouve a si mesmo)
        if tts_engine.is_busy():
            return
        audio_q.put(bytes(indata))

    frames = []
    speaking = False
    silence_run = 0
    speaking_run = 0
    waited_chunks = 0

    with sd.RawInputStream(samplerate=samplerate, blocksize=chunk_samples, dtype='int16', channels=1, callback=callback):
        while True:
            data = audio_q.get()
            energy = _rms16(data)

            if energy > r.energy_threshold:
                if not speaking:
                    frames = []
                    speaking_run = 0
                speaking = True
                silence_run = 0
                speaking_run += 1
                frames.append(data)
            elif speaking:
                silence_run += 1
                frames.append(data)
                if silence_run >= silence_chunks_needed:
                    break
            else:
                waited_chunks += 1
                if waited_chunks >= max_wait_chunks:
                    return None

    if not speaking or speaking_run < min_speaking_chunks:
        return None

    raw = b"".join(frames)
    audio = sr.AudioData(raw, samplerate, 2)
    try:
        return r.recognize_google(audio, language="pt-BR").strip()
    except sr.UnknownValueError:
        return None
    except sr.RequestError as e:
        print("Aviso no serviço de voz online:", e)
        return None

def _wake_word_gated_loop(r):
    """Só grava e reconhece um comando depois de ouvir a palavra de
    ativação. Entre comandos, fica em espera de baixo custo (só a wake
    word, não manda nada pro reconhecimento de voz)."""
    def _on_waiting():
        if window:
            try:
                window.evaluate_js("window.setVoiceState('listening', 'Diga \\'Jarvis\\'...');")
            except Exception:
                pass

    while True:
        detected = wake_word_listener.wait_for_wake_word(on_waiting=_on_waiting)
        if not detected:
            print("[Wake Word] Indisponível, voltando ao modo sempre-escutando.")
            _listen_loop_google(r)
            return

        if window:
            try:
                window.evaluate_js("window.setVoiceState('processing', 'Pode falar...');")
            except Exception:
                pass

        text = _capture_single_command(r)
        if text:
            handle_recognized_voice(text)

# ==============================================================================
# RECONHECEDOR DE VOZ AUTOMÁTICO NA INICIALIZAÇÃO
# ==============================================================================
def start_voice_listener():
    global is_listening_active
    if is_listening_active:
        return
    is_listening_active = True

    time.sleep(0.5)

    if window:
        try:
            window.evaluate_js("window.setVoiceState('listening', 'Escutando...');")
        except Exception:
            pass

    use_wake_word = wake_word_listener.is_available()
    if use_wake_word:
        print("[Wake Word] Ativado — diga a palavra de ativação antes de cada comando.")

    if sr and sd:
        r = sr.Recognizer()
        r.energy_threshold = 100
        r.pause_threshold = 0.5
        r.phrase_threshold = 0.1

        try:
            if use_wake_word:
                _wake_word_gated_loop(r)
            else:
                _listen_loop_google(r)
        except sr.RequestError:
            print("Sem internet para o reconhecimento online. Tentando Vosk...")
        except Exception as e:
            print(f"Erro no microfone (sounddevice): {e}. Tentando Vosk...")

    # Fallback local Vosk
    model_dir = "model"
    if not os.path.exists(model_dir) or not Model or not sd:
        print("Escuta em standby.")
        return

    try:
        model = Model(model_dir)
        rec = KaldiRecognizer(model, 16000)
        audio_queue = queue.Queue()

        def callback(indata, frames, time_info, status):
            audio_queue.put(bytes(indata))

        print("[STT Vosk] Reconhecedor local ativado!")
        with sd.RawInputStream(samplerate=16000, blocksize=8000, dtype='int16', channels=1, callback=callback):
            while True:
                data = audio_queue.get()
                if rec.AcceptWaveform(data):
                    res = json.loads(rec.Result())
                    recognized_text = res.get('text', '').strip()
                    if recognized_text:
                        handle_recognized_voice(recognized_text)
    except Exception as e:
        print(f"Aviso no loop Vosk: {e}")

# ==============================================================================
# PALAVRA DE ATIVAÇÃO ("Jarvis, ...") + MODO ILHA
# ==============================================================================
def _load_assistant_config():
    cfg = {"require_wake_word": True, "wake_words": ["jarvis", "jarbas", "javis"],
           "follow_up_sec": 8, "awake_timeout_sec": 8, "start_mode": "island"}
    try:
        with open("assistant_config.json", "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    except Exception:
        pass
    return cfg

assistant_cfg = _load_assistant_config()
_WAKE_RE = re.compile(r"\b(?:" + "|".join(map(re.escape, assistant_cfg["wake_words"])) + r")\b[\s,.!?:]*", re.IGNORECASE)
_awake_until = 0.0
win_modes = WindowModes()

def _js(code):
    if window:
        try:
            return window.evaluate_js(code)
        except Exception as e:
            print("Aviso ao atualizar a GUI:", e)

def set_window_mode(mode):
    """Troca entre ilha / ilha expandida / painel completo."""
    if not window or mode == win_modes.mode:
        return win_modes.mode
    from core.winmode import SIZES
    cur = SIZES.get(win_modes.mode, (9999, 9999))
    new = SIZES.get(mode, (9999, 9999))
    if new[0] * new[1] >= cur[0] * cur[1]:
        win_modes.set_mode(mode)      # crescendo: aumenta a janela antes de trocar o visual
        _js(f"window.setMode({json.dumps(mode)});")
    else:
        _js(f"window.setMode({json.dumps(mode)});")  # encolhendo: troca o visual antes
        win_modes.set_mode(mode)
    return mode

def _minimize_watcher():
    """Minimizou a janela (barra de tarefas, Win+D...)? Volta como ilha no topo."""
    while True:
        time.sleep(0.5)
        try:
            if win_modes.is_minimized():
                target = compact_mode()
                if win_modes.mode == target:
                    win_modes.set_mode(target)   # só restaura no lugar
                else:
                    set_window_mode(target)
        except Exception as e:
            print("Aviso no vigia da ilha:", e)

def compact_mode():
    """Ilha recolhida: com mini player se tiver música no painel."""
    return "music" if music_panel_active else "island"

def _set_awake(on):
    global _awake_until
    _awake_until = time.time() + float(assistant_cfg.get("awake_timeout_sec", 8)) if on else 0.0
    _js(f"window.islandWake && window.islandWake({'true' if on else 'false'});")

def _extract_command(text):
    """Aplica a palavra de ativação. Devolve o comando a executar, "" se só
    chamou o nome (fica ouvindo o próximo), ou None se deve ignorar."""
    m = _WAKE_RE.search(text)
    if m:
        return (text[:m.start()] + " " + text[m.end():]).strip(" ,.!?;:")
    now = time.time()
    if now < _awake_until:
        return text
    # continuação da conversa logo depois de uma resposta do Jarvis
    if now - tts_engine._speech_ended_at < float(assistant_cfg.get("follow_up_sec", 8)):
        return text
    if not assistant_cfg.get("require_wake_word", True):
        return text
    return None

def handle_recognized_voice(recognized_text):
    command = _extract_command(recognized_text)
    if command is None:
        print(f"[Ignorado - sem 'Jarvis']: {recognized_text}")
        return
    if command == "":
        print(f"[Wake word]: {recognized_text}")
        _set_awake(True)
        tts_engine.speak("Sim, senhor?")
        _set_awake(True)  # renova o tempo depois de falar
        return

    print(f"[Voz Reconhecida]: {command}")
    _set_awake(False)
    _js(f"window.addMessage('user', {json.dumps(command)});")
    _js("window.setVoiceState('processing', 'Processando...');")

    answer = process_intent(command)
    if answer:
        _js(f"window.addMessage('jarvis', {json.dumps(answer)});")

# ==============================================================================
# PYWEBVIEW API BRIDGE
# ==============================================================================
class JarvisAPI:
    def process_user_message(self, text):
        answer = process_intent(text)
        return answer

    def get_system_stats(self):
        return sys_stats.get_stats()

    def get_weather(self):
        return weather_svc.get_weather()

    def toggle_gestures(self, enable):
        if enable:
            gesture_controller.start()
        else:
            gesture_controller.stop()
        return gesture_controller.is_running

    def get_gesture_status(self):
        return gesture_controller.active_gesture_text

    def set_mode(self, mode):
        return set_window_mode(mode)

    def window_minimize(self):
        set_window_mode(compact_mode())

    def set_accent(self, r, g, b):
        win_modes.set_border_color(int(r), int(g), int(b))

    def log(self, msg):
        print(f"[GUI] {msg}")

    def window_toggle_maximize(self):
        win_modes.toggle_maximize()

    def window_close(self):
        if window:
            window.destroy()

    def set_music_state(self, active):
        global music_panel_active
        music_panel_active = bool(active)
        return music_panel_active

    def open_url(self, url):
        if isinstance(url, str) and url.startswith("https://"):
            webbrowser.open(url)
        return True

    def get_gesture_state(self):
        """Estado real dos gestos (pra GUI ficar em sincronia mesmo quando
        ligados/desligados por voz)."""
        return {
            "running": gesture_controller.is_running,
            "text": gesture_controller.active_gesture_text,
        }

    def get_camera_frame(self):
        frame = gesture_controller.get_latest_frame_jpeg()
        if not frame:
            return None
        import base64
        return "data:image/jpeg;base64," + base64.b64encode(frame).decode("ascii")

    def set_profile(self, profile_name):
        gesture_controller.active_profile = profile_name
        return profile_name

    def save_settings(self, settings):
        if 'city' in settings:
            w_data = weather_svc.get_weather(city=settings['city'])
            if window:
                try:
                    window.evaluate_js(f"window.updateWeather({json.dumps(w_data)});")
                except Exception:
                    pass
        if 'profile' in settings:
            gesture_controller.active_profile = settings['profile']
        if 'smoothing' in settings:
            gesture_controller.smoothing = int(settings['smoothing'])
        if 'voice' in settings:
            tts_engine.set_voice(settings['voice'], settings.get('elevenlabs_voice_id'))
        return True

# ==============================================================================
# INICIALIZAÇÃO DA GUI DESKTOP
# ==============================================================================
WINDOW_TITLE = 'J.A.R.V.I.S - Assistente Virtual Inteligente & Controle por Gestos'

def _find_hwnd(title, timeout=5.0):
    """HWND da janela do Jarvis (window.native ainda é None quando o
    on_loaded roda no pywebview 6, então procura pelo título)."""
    import ctypes
    deadline = time.time() + timeout
    while time.time() < deadline:
        hwnd = ctypes.windll.user32.FindWindowW(None, title)
        if hwnd:
            return hwnd
        time.sleep(0.1)
    raise RuntimeError("janela do Jarvis não encontrada")

def _serve_gui(gui_dir):
    """Serve a pasta gui/ num servidor local (só acessível deste PC) e
    devolve a URL. Precisa ser http://localhost: o player do YouTube
    (gui/music.js) recusa tocar em páginas file:// e em http://127.0.0.1
    (erro 150), mas toca normalmente em localhost."""
    import functools
    import http.server

    class _QuietHandler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    handler = functools.partial(_QuietHandler, directory=gui_dir)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://localhost:{server.server_address[1]}/index.html"

if __name__ == '__main__':
    gui_index = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'gui', 'index.html')
    # deixa o player de música (gui/music.js) começar a tocar sozinho
    os.environ.setdefault("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "--autoplay-policy=no-user-gesture-required")

    try:
        import webview
        api = JarvisAPI()
        window = webview.create_window(
            title=WINDOW_TITLE,
            url=_serve_gui(os.path.dirname(gui_index)),
            js_api=api,
            width=1280,
            height=800,
            resizable=True,
            frameless=True,          # sem a barra do Windows (o HUD tem controles próprios)
            easy_drag=False,         # arrastar só pelo topo do HUD (.pywebview-drag-region)
            min_size=(200, 40),
            background_color='#07080d'
        )

        def on_loaded():
            try:
                win_modes.attach(_find_hwnd(WINDOW_TITLE))
                start_mode = assistant_cfg.get("start_mode", "island")
                _js("window.setMode('full');")
                if start_mode != "full":
                    set_window_mode("island")
                threading.Thread(target=_minimize_watcher, daemon=True).start()
            except Exception as e:
                print("Aviso ao configurar o modo da janela:", e)
            w_data = weather_svc.get_weather(city="Maringá")
            window.evaluate_js(f"window.updateWeather({json.dumps(w_data)});")
            threading.Thread(target=start_voice_listener, daemon=True).start()
            clap_detector.start()

        webview.start(on_loaded, debug=False)

    except Exception as e:
        print(f"Iniciando via servidor local devido a: {e}")
        import http.server
        import socketserver

        PORT = 8000
        handler = http.server.SimpleHTTPRequestHandler
        os.chdir(os.path.dirname(gui_index))

        print(f"Abra no navegador: http://localhost:{PORT}/index.html")
        webbrowser.open(f"http://localhost:{PORT}/index.html")

        threading.Thread(target=start_voice_listener, daemon=True).start()

        with socketserver.TCPServer(("", PORT), handler) as httpd:
            httpd.serve_forever()