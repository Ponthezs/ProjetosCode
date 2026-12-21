"""
Motor de TTS (Text-to-Speech) do Jarvis.

Objetivo: fala mais fluida, com dois ganhos principais em relação à
implementação anterior (que vivia dentro de Jarvis.py):

1. Pipeline por sentença: a próxima sentença é sintetizada enquanto a
   sentença atual ainda está tocando, em vez de gerar a resposta inteira
   antes de começar a falar. Isso elimina a pausa longa e "robótica"
   antes do Jarvis começar a responder, principalmente em frases maiores.
2. Múltiplos provedores de voz, escolhidos em tempo de execução (pela GUI
   ou editando voice_config.json):
     - "edge"       -> Microsoft Edge TTS (grátis, o mesmo que já era usado)
     - "elevenlabs" -> ElevenLabs (voz mais natural, precisa de API key e
                       tem custo depois da cota grátis mensal)
     - "piper"      -> Piper TTS (100% offline e grátis, sem internet e sem
                       API key - qualidade varia por voz, pois são treinadas
                       pela comunidade)
     - "sapi5"      -> Windows SAPI5 offline (fallback local, sem internet)

Configuração (voice_config.json na raiz do projeto):
{
  "provider": "elevenlabs",
  "edge_voice": "pt-BR-AntonioNeural",
  "edge_rate": "+5%",
  "edge_pitch": "+0Hz",
  "elevenlabs_voice_id": "",
  "elevenlabs_model": "eleven_multilingual_v2",
  "elevenlabs_api_key_env": "ELEVENLABS_API_KEY",
  "piper_model_path": ""
}

O provedor padrão agora é o ElevenLabs (voz muito mais natural e fluida,
sem sotaque sintético de TTS "robótico"). Mas até você configurar a API
key e o Voice ID dele (passos abaixo), o Jarvis detecta que o ElevenLabs
não está pronto e cai automaticamente pro Edge TTS sem travar nada.

Para trocar de voz do Edge TTS, ouça as opções em:
  https://www.oceanz.site/en/explore/edge-tts
  https://tts.travisvn.com/
e coloque o nome exato (ex: "pt-BR-FranciscaNeural") em "edge_voice".

Para usar ElevenLabs (recomendado para a voz mais fluente/natural):
  1. pip install elevenlabs   (já incluso no requirements.txt)
  2. crie uma conta grátis em https://elevenlabs.io/ (tem cota mensal
     limitada de minutos no plano grátis; depois disso é pago)
  3. copie sua API key em https://elevenlabs.io/app/settings/api-keys e
     defina a variável de ambiente ELEVENLABS_API_KEY com ela
  4. escolha uma voz em https://elevenlabs.io/pt/text-to-speech/portuguese
     (procure vozes marcadas como Portuguese/Brazilian pra ficar natural
     em pt-BR) e copie o Voice ID para "elevenlabs_voice_id" (ou pelo
     campo da GUI, no modal de configurações)
  5. mude "provider" para "elevenlabs" (ou selecione "ElevenLabs" na GUI)
  Modelo padrão: "eleven_multilingual_v2" (o mais natural/expressivo pra
  conversa). Se quiser priorizar latência em vez de naturalidade, troque
  para "eleven_flash_v2_5" (mais rápido, levemente menos expressivo) —
  o pipeline por sentença (ponto 1 acima) já reduz bastante a diferença
  percebida de latência entre os dois.

Para usar o Piper (100% offline):
  1. pip install piper-tts
  2. baixe uma voz em português, ex: python -m piper.download_voices pt_BR-faber-medium
     (confira o nome exato do comando com `python -m piper.download_voices --help`,
     pois a CLI do pacote pode mudar entre versões)
  3. aponte "piper_model_path" pro arquivo .onnx baixado (o .onnx.json
     correspondente precisa estar na mesma pasta - é assim que as vozes do
     Piper são distribuídas)
  4. mude "provider" para "piper" (ou escolha "Piper (Offline)" na GUI)
  Atenção: o Piper é licenciado GPL-3.0 - sem problema pra uso pessoal, mas
  vale checar antes de redistribuir o Jarvis como produto fechado.
"""

import os
import re
import json
import wave
import queue
import ctypes
import asyncio
import tempfile
import hashlib
import shutil
import time
import threading

try:
    import edge_tts
except ImportError:
    edge_tts = None

try:
    import win32com.client
    _win_speaker = win32com.client.Dispatch("SAPI.SpVoice")
except Exception:
    _win_speaker = None

try:
    from elevenlabs.client import ElevenLabs
except ImportError:
    ElevenLabs = None

try:
    from piper import PiperVoice
except ImportError:
    PiperVoice = None

try:
    from core import voice_fx
except Exception:
    try:
        import voice_fx
    except Exception:
        voice_fx = None


_DEFAULT_CONFIG = {
    "provider": "edge",
    "edge_voice": "en-US-AndrewMultilingualNeural",
    "edge_rate": "-2%",
    "edge_pitch": "-4Hz",
    # Efeito "Jarvis" (core/voice_fx.py): EQ + timbre metálico + ambiência
    "jarvis_fx": True,
    "jarvis_fx_metal": 0.22,
    "jarvis_fx_reverb": 0.14,
    "elevenlabs_voice_id": "",
    "elevenlabs_model": "eleven_multilingual_v2",
    "elevenlabs_api_key_env": "ELEVENLABS_API_KEY",
    "piper_model_path": "",
}

# Quebra o texto em sentenças mantendo a pontuação, para poder tocar a
# primeira parte enquanto o resto ainda está sendo sintetizado.
_SENTENCE_SPLIT_RE = re.compile(r'(?<=[\.\!\?\;\:])\s+')


def _split_sentences(text):
    parts = [p.strip() for p in _SENTENCE_SPLIT_RE.split(text) if p.strip()]
    return parts if parts else [text.strip()]


class TTSEngine:
    """Sintetiza e toca fala em pipeline por sentença, com múltiplos
    provedores e fallback automático para SAPI5 offline."""

    def __init__(self, config_path="voice_config.json", on_state_change=None):
        self.config_path = config_path
        self.on_state_change = on_state_change
        self.config = dict(_DEFAULT_CONFIG)
        self._load_config()

        self._lock = threading.Lock()
        self.is_speaking = False
        self._speech_ended_at = 0.0
        self._tmp_dir = tempfile.mkdtemp(prefix="jarvis_tts_")
        # cache de frases já faladas (apagar a pasta é seguro)
        self._cache_dir = os.path.join(os.path.dirname(os.path.abspath(self.config_path)), ".tts_cache")

        self._eleven_client = None
        self._init_elevenlabs_client()

        self._piper_voice = None
        self._init_piper_voice()

    # ---------------- Configuração ----------------

    def _load_config(self):
        if os.path.exists(self.config_path):
            try:
                with open(self.config_path, 'r', encoding='utf-8') as f:
                    user_cfg = json.load(f)
                self.config.update(user_cfg)
            except Exception as e:
                print("Aviso ao carregar voice_config.json:", e)

    def _save_config(self):
        try:
            with open(self.config_path, 'w', encoding='utf-8') as f:
                json.dump(self.config, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print("Aviso ao salvar voice_config.json:", e)

    def reload_config(self):
        self._load_config()
        self._init_elevenlabs_client()
        self._init_piper_voice()

    def _init_elevenlabs_client(self):
        self._eleven_client = None
        if not ElevenLabs:
            return
        env_name = self.config.get("elevenlabs_api_key_env", "ELEVENLABS_API_KEY")
        api_key = os.environ.get(env_name)
        if not api_key and os.name == "nt":
            # chave salva com `setx` só aparece em processos novos; lê direto
            # do registro pra funcionar sem reiniciar o terminal/PC
            try:
                import winreg
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                    api_key = winreg.QueryValueEx(k, env_name)[0]
            except OSError:
                api_key = None
        if not api_key:
            print("[Voz] ElevenLabs sem API key - usando Edge TTS.")
            return
        try:
            self._eleven_client = ElevenLabs(api_key=api_key)
        except Exception as e:
            print("Aviso ao iniciar cliente ElevenLabs:", e)

    def _init_piper_voice(self):
        self._piper_voice = None
        if not PiperVoice:
            return
        model_path = (self.config.get("piper_model_path") or "").strip()
        if not model_path or not os.path.exists(model_path):
            return
        try:
            self._piper_voice = PiperVoice.load(model_path)
        except Exception as e:
            print("Aviso ao carregar voz do Piper:", e)

    def set_voice(self, voice_value, elevenlabs_voice_id=None):
        """Aplica a escolha de voz feita na GUI (modal de configurações)."""
        if voice_value == 'SAPI5':
            self.config['provider'] = 'sapi5'
        elif voice_value == 'ElevenLabs':
            self.config['provider'] = 'elevenlabs'
            if elevenlabs_voice_id:
                self.config['elevenlabs_voice_id'] = elevenlabs_voice_id.strip()
            self._init_elevenlabs_client()
        elif voice_value == 'Piper':
            self.config['provider'] = 'piper'
            self._init_piper_voice()
        elif voice_value:
            # Nome de uma voz neural do Edge TTS (ex: pt-BR-AntonioNeural)
            self.config['provider'] = 'edge'
            self.config['edge_voice'] = voice_value
        self._save_config()

    def _set_state(self, state, label):
        if self.on_state_change:
            try:
                self.on_state_change(state, label)
            except Exception:
                pass

    # ---------------- Síntese por provedor ----------------

    def _synthesize_edge(self, text, out_path):
        async def _gen():
            communicate = edge_tts.Communicate(
                text,
                self.config.get("edge_voice", "pt-BR-AntonioNeural"),
                rate=self.config.get("edge_rate", "+0%"),
                pitch=self.config.get("edge_pitch", "+0Hz"),
            )
            await communicate.save(out_path)
        # O serviço do Edge às vezes fecha a conexão sem mandar áudio (falha
        # temporária); tentar de novo quase sempre resolve.
        for attempt in range(3):
            try:
                asyncio.run(_gen())
                return
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(0.6 * (attempt + 1))

    def _synthesize_elevenlabs(self, text, out_path):
        audio = self._eleven_client.text_to_speech.convert(
            voice_id=self.config["elevenlabs_voice_id"],
            model_id=self.config.get("elevenlabs_model", "eleven_flash_v2_5"),
            text=text,
            output_format="mp3_44100_128",
        )
        with open(out_path, "wb") as f:
            for chunk in audio:
                if chunk:
                    f.write(chunk)

    def _synthesize_piper(self, text, out_path):
        if self._piper_voice is None:
            raise RuntimeError("Piper não está configurado (ver piper_model_path em voice_config.json).")
        with wave.open(out_path, "wb") as wav_file:
            self._piper_voice.synthesize_wav(text, wav_file)

    def _apply_fx(self, path, base_path):
        """Aplica o efeito de voz Jarvis, se ligado. Em caso de erro devolve
        o áudio original, pra nunca deixar o Jarvis mudo por causa do efeito."""
        if not path or not self.config.get("jarvis_fx", True):
            return path
        if not voice_fx or not voice_fx.available():
            return path
        out_path = base_path + "_fx.wav"
        try:
            voice_fx.process(
                path, out_path,
                metal=float(self.config.get("jarvis_fx_metal", 0.22)),
                reverb=float(self.config.get("jarvis_fx_reverb", 0.14)),
            )
        except Exception as e:
            print("Aviso no efeito de voz Jarvis:", e)
            return path
        try:
            os.remove(path)
        except Exception:
            pass
        return out_path

    def _cache_key(self, text):
        c = self.config
        provider = c.get("provider", "edge")
        if provider == "elevenlabs" and not (self._eleven_client and c.get("elevenlabs_voice_id")):
            provider = "edge"  # mesmo fallback de _synthesize_raw
        parts = [provider, text,
                 str(c.get("jarvis_fx")), str(c.get("jarvis_fx_metal")), str(c.get("jarvis_fx_reverb"))]
        if provider == "elevenlabs":
            parts += [c.get("elevenlabs_voice_id", ""), c.get("elevenlabs_model", "")]
        elif provider == "piper":
            parts += [c.get("piper_model_path", "")]
        else:
            parts += [c.get("edge_voice", ""), c.get("edge_rate", ""), c.get("edge_pitch", "")]
        return hashlib.sha1("|".join(map(str, parts)).encode("utf-8")).hexdigest()

    def _synthesize(self, text, base_path):
        """Sintetiza com cache em disco: frases repetidas ("Controle por
        gestos ativado...", saudações etc.) tocam na hora, sem ir na internet."""
        cache_dir = self._cache_dir
        key = self._cache_key(text)
        for ext in (".wav", ".mp3"):
            cached = os.path.join(cache_dir, key + ext)
            if os.path.exists(cached):
                out = base_path + "_cached" + ext
                shutil.copyfile(cached, out)
                return out

        path = self._apply_fx(self._synthesize_raw(text, base_path), base_path)
        if path and os.path.exists(path):
            try:
                os.makedirs(cache_dir, exist_ok=True)
                shutil.copyfile(path, os.path.join(cache_dir, key + os.path.splitext(path)[1]))
            except Exception as e:
                print("Aviso ao salvar cache de voz:", e)
        return path

    def _synthesize_raw(self, text, base_path):
        """Tenta sintetizar `text` com o provedor configurado, caindo em
        cascata pros próximos se falhar. Retorna o caminho do arquivo
        gerado (com a extensão certa pro formato de cada provedor) ou
        None se todos falharem."""
        provider = self.config.get("provider", "edge")

        if provider == "elevenlabs" and self._eleven_client and self.config.get("elevenlabs_voice_id"):
            out_path = base_path + ".mp3"
            try:
                self._synthesize_elevenlabs(text, out_path)
                return out_path
            except Exception as e:
                print("Aviso no ElevenLabs, tentando próximo provedor:", e)

        if provider == "piper" and self._piper_voice:
            out_path = base_path + ".wav"
            try:
                self._synthesize_piper(text, out_path)
                return out_path
            except Exception as e:
                print("Aviso no Piper, tentando próximo provedor:", e)

        if edge_tts:
            out_path = base_path + ".mp3"
            try:
                self._synthesize_edge(text, out_path)
                return out_path
            except Exception as e:
                print("Aviso no Edge-TTS:", e)

        return None

    # ---------------- Playback (Windows / winmm) ----------------

    def _play_file(self, path, alias="jarvis_voice"):
        # Preferência: soundfile + sounddevice (o MCI do Windows às vezes não
        # toca nada quando chamado de dentro do app, sem dar erro nenhum).
        try:
            import soundfile as sf
            import sounddevice as sd
            data, sr = sf.read(os.path.abspath(path), dtype="float32")
            sd.play(data, sr)
            sd.wait()
            return
        except Exception as e:
            print("Aviso ao tocar com sounddevice, tentando MCI:", e)
        self._play_file_mci(path, alias)

    def _play_file_mci(self, path, alias="jarvis_voice"):
        abs_path = os.path.abspath(path)
        ext = os.path.splitext(path)[1].lower()
        mci_type = "waveaudio" if ext == ".wav" else "mpegvideo"
        winmm = ctypes.windll.winmm
        winmm.mciSendStringW(f"close {alias}", None, 0, 0)
        for cmd in (f'open "{abs_path}" type {mci_type} alias {alias}', f"play {alias} wait"):
            err = winmm.mciSendStringW(cmd, None, 0, 0)
            if err:
                buf = ctypes.create_unicode_buffer(256)
                winmm.mciGetErrorStringW(err, buf, 256)
                print(f"Erro MCI ({cmd.split()[0]}): {buf.value}")
                break
        winmm.mciSendStringW(f"close {alias}", None, 0, 0)

    # ---------------- API pública ----------------

    def is_busy(self, tail_sec=0.5):
        """True enquanto fala (e um pouquinho depois, pro eco da sala)."""
        return self.is_speaking or (time.time() - self._speech_ended_at) < tail_sec

    def speak(self, text):
        """Fala o texto. Bloqueia a thread chamadora até terminar de
        falar — chame isso em uma thread separada (é o que Jarvis.py faz)."""
        text = (text or "").strip()
        if not text:
            return

        with self._lock:
            self.is_speaking = True
            try:
                self._speak_locked(text)
            finally:
                self.is_speaking = False
                self._speech_ended_at = time.time()

    def _speak_locked(self, text):
        if True:
            print(f"[Jarvis Voz]: {text}")
            self._set_state('speaking', 'Falando...')

            # SAPI5 é síncrono e local: não precisa de pipeline por arquivo.
            if self.config.get("provider") == "sapi5":
                if _win_speaker:
                    try:
                        _win_speaker.Speak(text)
                    except Exception as e:
                        print("Erro no SAPI5:", e)
                self._set_state('listening', 'Escutando...')
                return

            sentences = _split_sentences(text)
            synth_queue = queue.Queue(maxsize=2)

            def producer():
                try:
                    for i, sentence in enumerate(sentences):
                        base_path = os.path.join(self._tmp_dir, f"chunk_{i}")
                        try:
                            out_path = self._synthesize(sentence, base_path)
                        except Exception as e:
                            print("Erro ao sintetizar sentença:", e)
                            out_path = None
                        synth_queue.put(out_path)
                finally:
                    synth_queue.put("__END__")

            threading.Thread(target=producer, daemon=True).start()

            any_success = False
            while True:
                item = synth_queue.get()
                if item == "__END__":
                    break
                if item:
                    any_success = True
                    try:
                        self._play_file(item)
                    except Exception as e:
                        print("Erro ao tocar áudio:", e)
                    finally:
                        try:
                            os.remove(item)
                        except Exception:
                            pass

            # Se nenhuma sentença online funcionou (offline, sem API key
            # válida, etc.), cai para o SAPI5 como último recurso.
            if not any_success and _win_speaker:
                try:
                    _win_speaker.Speak(text)
                except Exception as e:
                    print("Erro no SAPI5:", e)

            self._set_state('listening', 'Escutando...')
