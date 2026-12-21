"""
Detecção de palmas duplas (👏👏) pelo microfone.

Por que usa um microfone "cru" separado: o microfone normal do Windows
(Realtek com supressão de ruído) APAGA sons de impacto como palmas - na
calibração, a fala aparecia mas nenhuma palma chegava. As entradas
"Grupo de microfones" (WDM-KS) entregam o áudio sem esse filtro, e abrem
junto com o microfone de voz sem conflito.

Como reconhece uma palma (blocos de 30 ms):
  - subida brusca: pico do bloco bem acima do ruído de fundo e do bloco
    anterior;
  - curta: o som cai pra quase nada em até ~240 ms (fala e música
    sustentam o som por bem mais tempo).
Palma dupla = duas palmas com 0,2 a 0,9 s de intervalo.

Ajustes em clap_config.json (opcional), ex.:
  {"device": "Grupo de microfones 3", "min_peak": 8000}
"""

import os
import json
import time
import threading
from collections import deque

import numpy as np

try:
    import sounddevice as sd
except ImportError:
    sd = None

_DEFAULTS = {
    "enabled": True,
    "device": "",            # parte do nome do microfone; vazio = escolhe sozinho
    "samplerate": 16000,
    "min_peak": 8000,        # pico mínimo de uma palma (int16, máx 32767)
    "max_peak_threshold": 24000,
    "floor_multiplier": 25,  # palma precisa ser N vezes o ruído de fundo
    "min_gap_sec": 0.2,      # intervalo entre as duas palmas
    "max_gap_sec": 0.9,
    "cooldown_sec": 8.0,     # depois de disparar, ignora palmas por esse tempo
}


def _pick_device(name_hint):
    """Escolhe o microfone cru: o informado em clap_config.json, senão um
    "Grupo de microfones" de 16 kHz (WDM-KS), senão o microfone padrão."""
    devices = sd.query_devices()
    inputs = [(i, d) for i, d in enumerate(devices) if d["max_input_channels"] > 0]
    if name_hint:
        for i, d in inputs:
            if name_hint.lower() in d["name"].lower():
                return i, d
    raw = [(i, d) for i, d in inputs if "grupo de microfones" in d["name"].lower()
           or "microphone array" in d["name"].lower()]
    raw.sort(key=lambda x: (int(x[1]["default_samplerate"]) != 16000, x[0]))
    if raw:
        return raw[0]
    default_in = sd.default.device[0]
    return default_in, sd.query_devices(default_in)


class ClapDetector:
    def __init__(self, on_double_clap, is_muted=None, config_path="clap_config.json"):
        self.on_double_clap = on_double_clap
        self.is_muted = is_muted or (lambda: False)
        self.config = dict(_DEFAULTS)
        if os.path.exists(config_path):
            try:
                with open(config_path, "r", encoding="utf-8") as f:
                    self.config.update(json.load(f))
            except Exception as e:
                print("Aviso ao ler clap_config.json:", e)

        self._peaks = deque(maxlen=70)  # ~2 s de histórico pro ruído de fundo
        self._prev_peak = 0.0
        self._pending = None            # (pico, tempo, blocos desde a subida)
        self._last_clap = 0.0
        self._last_trigger = 0.0
        self._stream = None

    def start(self):
        if not sd or not self.config.get("enabled", True):
            return False
        try:
            idx, dev = _pick_device(self.config.get("device", ""))
            sr = int(self.config.get("samplerate", 16000))
            try:
                sd.check_input_settings(device=idx, samplerate=sr, channels=min(2, dev["max_input_channels"]))
            except Exception:
                sr = int(dev["default_samplerate"])
            channels = min(2, dev["max_input_channels"])
            self._block = int(sr * 0.03)
            self._stream = sd.InputStream(device=idx, samplerate=sr, channels=channels, dtype="int16",
                                          blocksize=self._block, callback=self._callback)
            self._stream.start()
            print(f"[Palmas] Detector ativo no microfone: {dev['name']} ({sr} Hz)")
            return True
        except Exception as e:
            print("Aviso: detector de palmas não pôde iniciar:", e)
            return False

    def stop(self):
        if self._stream:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    # Roda na thread de áudio: só conta, nada pesado aqui.
    def _callback(self, indata, frames, time_info, status):
        peak = float(np.abs(indata).max())
        self._feed(peak, time.time())

    def _feed(self, peak, now):
        floor = float(np.median(self._peaks)) if len(self._peaks) >= 10 else 50.0
        self._peaks.append(peak)
        threshold = min(max(self.config["min_peak"], floor * self.config["floor_multiplier"]),
                        self.config["max_peak_threshold"])

        if self._pending is not None:
            onset_peak, onset_time, blocks = self._pending
            blocks += 1
            if peak < onset_peak * 0.15:
                self._pending = None
                self._on_clap(onset_time)
            elif blocks >= 8 or peak > onset_peak * 1.1:
                self._pending = None  # som longo demais (fala/música), não é palma
            else:
                self._pending = (onset_peak, onset_time, blocks)
        elif peak >= threshold and self._prev_peak < peak * 0.35 and now - self._last_clap > 0.12:
            self._pending = (peak, now, 0)

        self._prev_peak = peak

    def _on_clap(self, t):
        if self.is_muted() or t - self._last_trigger < self.config["cooldown_sec"]:
            self._last_clap = t
            return
        gap = t - self._last_clap
        if self.config["min_gap_sec"] <= gap <= self.config["max_gap_sec"]:
            self._last_trigger = t
            self._last_clap = 0.0
            print("[Palmas] 👏👏 Palma dupla detectada!")
            threading.Thread(target=self.on_double_clap, daemon=True).start()
        else:
            self._last_clap = t
