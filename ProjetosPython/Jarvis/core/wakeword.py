"""
Detecção de palavra de ativação ("Jarvis, ...") via Porcupine (Picovoice).

Por quê: sem isso, o Jarvis fica sempre gravando e mandando tudo que ouve
pro reconhecimento de voz (Google/Vosk). Com a wake word, ele só começa a
gravar um comando de verdade depois de ouvir "Jarvis" — mais privado e evita
gastar reconhecimento de voz à toa.

Como configurar:
  1. pip install pvporcupine
  2. Crie uma conta grátis em https://console.picovoice.ai/ e copie seu
     AccessKey (veja o plano gratuito deles pros limites de uso).
  3. Defina a variável de ambiente PICOVOICE_ACCESS_KEY com esse valor.
  4. "jarvis" já é uma das palavras de ativação prontas do Porcupine (não
     precisa treinar nada). Se por algum motivo ela não existir na versão
     que você instalou, troque "keyword" em wakeword_config.json por outra
     da lista embutida (ex: "computer", "picovoice") — rode
     `python -c "import pvporcupine; print(pvporcupine.KEYWORDS)"` pra ver
     quais estão disponíveis na sua instalação.
  5. Opcionalmente, treine uma wake word customizada no Picovoice Console,
     baixe o arquivo .ppn e aponte "keyword_path" pra ele (tem prioridade
     sobre "keyword" quando preenchido).
  6. Deixe "enabled": true em wakeword_config.json (é o padrão).

Se não estiver configurado (biblioteca não instalada, sem AccessKey, ou
enabled=false), o Jarvis volta sozinho ao modo antigo: sempre escutando,
sem precisar da palavra de ativação.
"""

import os
import json
import queue

import numpy as np

try:
    import pvporcupine
except ImportError:
    pvporcupine = None

try:
    import sounddevice as sd
except ImportError:
    sd = None


_DEFAULT_CONFIG = {
    "enabled": True,
    "keyword": "jarvis",
    "keyword_path": "",
    "access_key_env": "PICOVOICE_ACCESS_KEY",
    "sensitivity": 0.5,
}


class WakeWordListener:
    """Fica em espera de baixo custo até ouvir a palavra de ativação."""

    def __init__(self, config_path="wakeword_config.json"):
        self.config_path = config_path
        self.config = dict(_DEFAULT_CONFIG)
        self._load_config()

    def _load_config(self):
        if os.path.exists(self.config_path):
            try:
                with open(self.config_path, 'r', encoding='utf-8') as f:
                    self.config.update(json.load(f))
            except Exception as e:
                print("Aviso ao carregar wakeword_config.json:", e)

    def is_available(self):
        """True se dá pra usar wake word de verdade agora (lib instalada,
        sounddevice presente, habilitado na config e AccessKey definido)."""
        if not self.config.get("enabled", True):
            return False
        if not pvporcupine or not sd:
            return False
        access_key = os.environ.get(self.config.get("access_key_env", "PICOVOICE_ACCESS_KEY"))
        return bool(access_key)

    def _create_porcupine(self):
        access_key = os.environ.get(self.config.get("access_key_env", "PICOVOICE_ACCESS_KEY"))
        keyword_path = (self.config.get("keyword_path") or "").strip()
        sensitivity = float(self.config.get("sensitivity", 0.5))

        if keyword_path:
            return pvporcupine.create(
                access_key=access_key,
                keyword_paths=[keyword_path],
                sensitivities=[sensitivity],
            )

        keyword = self.config.get("keyword", "jarvis")
        return pvporcupine.create(
            access_key=access_key,
            keywords=[keyword],
            sensitivities=[sensitivity],
        )

    def wait_for_wake_word(self, on_waiting=None):
        """Bloqueia até ouvir a palavra de ativação uma vez.

        Retorna True se detectou. Retorna False se o Porcupine não está
        disponível ou falhou — nesse caso quem chamou deve cair pro modo
        'sempre escutando' (sem wake word)."""
        if not self.is_available():
            return False

        try:
            porcupine = self._create_porcupine()
        except Exception as e:
            print("Erro ao iniciar o Porcupine (wake word):", e)
            return False

        audio_q = queue.Queue()

        def callback(indata, frames, time_info, status):
            audio_q.put(bytes(indata))

        if on_waiting:
            try:
                on_waiting()
            except Exception:
                pass

        print(f"[Wake Word] Aguardando a palavra de ativação ({self.config.get('keyword', 'jarvis')!r})...")
        try:
            with sd.RawInputStream(
                samplerate=porcupine.sample_rate,
                blocksize=porcupine.frame_length,
                dtype='int16',
                channels=1,
                callback=callback,
            ):
                while True:
                    data = audio_q.get()
                    pcm = np.frombuffer(data, dtype=np.int16)
                    if len(pcm) != porcupine.frame_length:
                        continue
                    if porcupine.process(pcm) >= 0:
                        print("[Wake Word] Detectada!")
                        return True
        except Exception as e:
            print("Erro no loop de wake word:", e)
            return False
        finally:
            porcupine.delete()
