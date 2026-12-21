"""
Efeito de voz "Jarvis" (pós-processamento do áudio gerado pelo TTS).

Transforma a voz neural "seca" numa voz com cara de IA de filme:
  - EQ: corta graves embolados, encorpa o peito (~150 Hz) e dá brilho/
    presença (~3-6 kHz) — soa como um sistema falando por alto-falantes bons.
  - Camada metálica sutil: duas cópias com atrasos curtíssimos (efeito
    "flanger" estático) que dão o leve timbre sintético/robótico.
  - Ambiência: reverb curto e discreto, como se a voz preenchesse a sala.

Só depende de numpy + soundfile (pip install soundfile). Se soundfile não
estiver instalado, o TTS simplesmente toca o áudio original sem efeito.

Ajuste a intensidade em voice_config.json:
  "jarvis_fx": true,          liga/desliga
  "jarvis_fx_metal": 0.22,    0 = sem timbre metálico, 0.4 = bem robótico
  "jarvis_fx_reverb": 0.14    0 = seco, 0.3 = bastante eco de sala
"""

import numpy as np

try:
    import soundfile as sf
except Exception:
    sf = None


def available():
    return sf is not None


def _eq(x, sr):
    n = len(x)
    nfft = 1 << (n - 1).bit_length()
    X = np.fft.rfft(x, nfft)
    f = np.fft.rfftfreq(nfft, 1 / sr)

    gain_db = np.zeros_like(f)
    # passa-altas suave em ~90 Hz
    gain_db += np.where(f < 90, -18 * (1 - f / 90), 0)
    # corpo/peito ~150 Hz
    gain_db += 3.0 * np.exp(-((f - 150) / 70) ** 2)
    # tira "caixa"/abafado ~400 Hz
    gain_db += -2.5 * np.exp(-((f - 420) / 180) ** 2)
    # presença/brilho
    gain_db += 3.5 * np.exp(-((f - 3800) / 1600) ** 2)
    gain_db += 2.0 * np.exp(-((f - 7500) / 2500) ** 2)

    X *= 10 ** (gain_db / 20)
    return np.fft.irfft(X, nfft)[:n]


def _delay(x, samples):
    out = np.zeros_like(x)
    out[samples:] = x[:-samples]
    return out


def _reverb(x, sr, seconds=0.45, seed=7):
    rng = np.random.default_rng(seed)
    n = int(sr * seconds)
    t = np.arange(n) / sr
    ir = rng.standard_normal(n) * np.exp(-t / (seconds / 5))
    ir[: int(sr * 0.012)] = 0  # pré-delay de 12 ms
    ir /= np.sqrt(np.sum(ir ** 2))
    size = len(x) + n - 1
    nfft = 1 << (size - 1).bit_length()
    y = np.fft.irfft(np.fft.rfft(x, nfft) * np.fft.rfft(ir, nfft), nfft)[: len(x) + n]
    return y


def process(in_path, out_path, metal=0.22, reverb=0.14):
    """Lê in_path (mp3/wav), aplica o efeito e grava out_path (.wav)."""
    data, sr = sf.read(in_path, dtype="float32", always_2d=True)
    x = data.mean(axis=1).astype(np.float64)

    x = _eq(x, sr)

    if metal > 0:
        ms = sr / 1000
        x = x + metal * _delay(x, int(6.5 * ms)) - metal * 0.6 * _delay(x, int(11 * ms))

    if reverb > 0:
        wet = _reverb(x, sr)
        dry = np.concatenate([x, np.zeros(len(wet) - len(x))])
        x = dry + reverb * wet
        # corta o rabo do reverb, mantendo ~150 ms depois da fala
        x = x[: len(data) + int(sr * 0.15)]

    peak = np.max(np.abs(x)) or 1.0
    x = x / peak * 0.89
    sf.write(out_path, x.astype(np.float32), sr, subtype="PCM_16")
    return out_path
