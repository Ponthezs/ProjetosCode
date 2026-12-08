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


_DEFAULT_CONFIG = {
    "provider": "elevenlabs",
    "edge_voice": "pt-BR-AntonioNeural",
    "edge_rate": "+5%",
    "edge_pitch": "+0Hz",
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
        self._tmp_dir = tempfile.mkdtemp(prefix="jarvis_tts_")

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
        api_key = os.environ.get(self.config.get("elevenlabs_api_key_env", "ELEVENLABS_API_KEY"))
        if not api_key:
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
        asyncio.run(_gen())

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

    def _synthesize(self, text, base_path):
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
        abs_path = os.path.abspath(path)
        ext = os.path.splitext(path)[1].lower()
        mci_type = "waveaudio" if ext == ".wav" else "mpegvideo"
        winmm = ctypes.windll.winmm
        winmm.mciSendStringW(f"close {alias}", None, 0, 0)
        winmm.mciSendStringW(f'open "{abs_path}" type {mci_type} alias {alias}', None, 0, 0)
        winmm.mciSendStringW(f"play {alias} wait", None, 0, 0)
        winmm.mciSendStringW(f"close {alias}", None, 0, 0)

    # ---------------- API pública ----------------

    def speak(self, text):
        """Fala o texto. Bloqueia a thread chamadora até terminar de
        falar — chame isso em uma thread separada (é o que Jarvis.py faz)."""
        text = (text or "").strip()
        if not text:
            return

        with self._lock:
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
