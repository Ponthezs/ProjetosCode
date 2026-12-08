import os
import re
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
from core.wakeword import WakeWordListener
from nlu.classifier import classify

# ==============================================================================
# INICIALIZAÇÃO DE SUBSISTEMAS E BRAIN CONVERSACIONAL
# ==============================================================================
brain = ConversationalBrain()
sys_stats = SystemStats()
weather_svc = WeatherService(default_city="Maringá")
app_launcher = AppLauncher()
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
def process_intent(text):
    text_clean = text.strip()
    if not text_clean:
        return "Não entendi o que você disse."

    entity = classify(text_clean)
    print(f"[NLU] Texto: '{text_clean}' -> Intenção: '{entity}'")

    response = ""
    t_lower = text_clean.lower()

    # 1. CONTROLE POR GESTOS DA WEBCAM
    if any(k in t_lower for k in ['ativar gestos', 'ligar gestos', 'iniciar gestos', 'controle por gestos']):
        gesture_controller.start()
        response = "Controle por gestos da webcam ativado com sucesso, senhor!"
    elif any(k in t_lower for k in ['desativar gestos', 'desligar gestos', 'parar gestos']):
        gesture_controller.stop()
        response = "Controle por gestos desativado."

    # 2. FECHAR APLICATIVOS OU JOGOS
    elif any(k in t_lower for k in ['fechar', 'fecha', 'feche', 'encerrar', 'encerre', 'desligar']):
        close_res = app_launcher.close(text_clean)
        if close_res:
            response = close_res
        else:
            response = f"Tentando fechar {text_clean}."

    # 3. ABRIR APLICATIVOS OU JOGOS DIRETO
    elif any(k in t_lower for k in ['abrir', 'abra', 'iniciar', 'executar', 'inicia', 'abre', 'jogar']) or app_launcher.launch(text_clean):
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
        r.pause_threshold = 0.6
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

def handle_recognized_voice(recognized_text):
    print(f"[Voz Reconhecida]: {recognized_text}")
    if window:
        try:
            safe_text = recognized_text.replace("'", "\\'").replace('"', '\\"')
            window.evaluate_js(f"window.addMessage('user', '{safe_text}');")
            window.evaluate_js("window.setVoiceState('processing', 'Processando...');")
        except Exception as e:
            print("Erro ao atualizar JS:", e)

    answer = process_intent(recognized_text)
    if window and answer:
        try:
            safe_ans = answer.replace("'", "\\'").replace('"', '\\"')
            window.evaluate_js(f"window.addMessage('jarvis', '{safe_ans}');")
        except Exception as e:
            print("Erro ao enviar resposta para UI:", e)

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
if __name__ == '__main__':
    gui_index = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'gui', 'index.html')

    try:
        import webview
        api = JarvisAPI()
        window = webview.create_window(
            title='J.A.R.V.I.S - Assistente Virtual Inteligente & Controle por Gestos',
            url=gui_index,
            js_api=api,
            width=1280,
            height=800,
            resizable=True,
            background_color='#060b11'
        )

        def on_loaded():
            w_data = weather_svc.get_weather(city="Maringá")
            window.evaluate_js(f"window.updateWeather({json.dumps(w_data)});")
            threading.Thread(target=start_voice_listener, daemon=True).start()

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