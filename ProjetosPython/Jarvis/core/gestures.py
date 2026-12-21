"""
Controle por gestos via webcam.

Gestos (nomes usados nos perfis de gestures_config.json):
  POINT        indicador levantado       -> move o cursor
  PINCH_INDEX  polegar + indicador       -> (padrão) clique esquerdo
  PINCH_MIDDLE polegar + médio           -> (padrão) clique direito
  TWO_FINGERS  indicador + médio (✌️)     -> rolagem tipo joystick: suba/desça
                                             a mão a partir de onde começou
  FIST         punho fechado             -> ação do perfil
  THUMBS_UP    joinha                    -> ação do perfil
  ROCK_SIGN    🤟 / sinal de rock         -> ação do perfil
  OPEN_PALM    mão aberta                -> standby (não faz nada)

Por que antes ficava "bugado" e o que mudou:
  - Cada ação disparava a partir de UM único frame, então qualquer pose de
    passagem (ex: mão fechando) disparava punho/Win+D. Agora o gesto precisa
    ficar estável por alguns frames, e as ações "discretas" (punho, joinha,
    rock) exigem segurar ~0,5 s e disparam UMA vez - pra repetir, desfaça o
    gesto e faça de novo.
  - A pinça clicava a cada 0,4 s enquanto segurada. Agora o clique acontece
    só ao fechar a pinça, com histerese (fecha/abre em limiares diferentes)
    e distância normalizada pelo tamanho da mão (funciona perto ou longe
    da câmera).
  - pyautogui esperava 0,1 s após cada chamada (PAUSE padrão): cursor lento.
  - Rolagem sempre ia pra cima; agora é por deslocamento vertical da mão.
  - Os perfis do gestures_config.json agora são realmente usados.

Modelo: usa o MediaPipe Gesture Recognizer (gesture_recognizer.task na raiz
do projeto) se existir; senão cai pro HandLandmarker (hand_landmarker.task)
com heurísticas próprias. Download do modelo recomendado (~8 MB):
  https://storage.googleapis.com/mediapipe-models/gesture_recognizer/gesture_recognizer/float16/latest/gesture_recognizer.task
"""

import os
import cv2
import time
import json
import math
import subprocess
import threading
import webbrowser
import numpy as np

try:
    import pyautogui
    pyautogui.FAILSAFE = False
    pyautogui.PAUSE = 0  # sem isso cada moveTo/click trava o loop por 0,1 s
except ImportError:
    pyautogui = None

try:
    import mediapipe as mp
    from mediapipe.tasks import python as mp_python
    from mediapipe.tasks.python import vision as mp_vision
except ImportError:
    mp = None
    mp_python = None
    mp_vision = None

HAND_CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (17, 18), (18, 19), (19, 20),
    (0, 17)
]

# Gesto pronto do MediaPipe -> nome interno
_CANNED_MAP = {
    "Closed_Fist": "FIST",
    "Thumb_Up": "THUMBS_UP",
    "ILoveYou": "ROCK_SIGN",
    "Victory": "TWO_FINGERS",
    "Pointing_Up": "POINT",
    "Open_Palm": "OPEN_PALM",
}

_DEFAULT_PROFILE = {
    "PINCH_INDEX": "left_click",
    "PINCH_MIDDLE": "right_click",
    "TWO_FINGERS": "scroll",
    "FIST": "minimize_all",
    "THUMBS_UP": "open_spotify",
    "ROCK_SIGN": "screenshot",
}

_ACTION_LABELS = {
    "left_click": "Clique Esquerdo",
    "right_click": "Clique Direito",
    "scroll": "Rolagem",
    "minimize_all": "Minimizar Janelas",
    "open_spotify": "Abrir Spotify",
    "open_vscode": "Abrir VS Code",
    "screenshot": "Screenshot",
    "alt_tab": "Alt+Tab",
    "volume_mute": "Mudo",
    "volume_up": "Volume +",
    "volume_down": "Volume -",
}

_GESTURE_ICONS = {
    "POINT": "👆", "PINCH_INDEX": "🤏", "PINCH_MIDDLE": "🤏", "TWO_FINGERS": "✌️",
    "FIST": "👊", "THUMBS_UP": "👍", "ROCK_SIGN": "🤟", "OPEN_PALM": "✋",
}

# Ajustes finos (frames a ~25-30 fps)
STABLE_FRAMES = 3          # gesto precisa se repetir N frames pra valer
STABLE_FRAMES_FAST = 2     # ...menos pros gestos contínuos (cursor, pinça, rolagem)
_FAST_GESTURES = ("POINT", "PINCH_INDEX", "PINCH_MIDDLE", "TWO_FINGERS")
DISCRETE_HOLD_SEC = 0.5    # segurar punho/joinha/rock por esse tempo
DISCRETE_COOLDOWN_SEC = 1.5
PINCH_CLOSE = 0.33         # distância/tamanho da mão pra considerar pinça fechada
PINCH_OPEN = 0.50          # ...e pra considerar aberta de novo (histerese)
SCROLL_DEADZONE = 0.04
SCROLL_SPEED = 900


class GestureController:
    def __init__(self, config_path="gestures_config.json",
                 gesture_model_path="gesture_recognizer.task",
                 landmarker_model_path="hand_landmarker.task"):
        self.config_path = config_path
        self.gesture_model_path = gesture_model_path
        self.landmarker_model_path = landmarker_model_path
        self.is_running = False
        self.camera_active = False
        self.cap = None
        self.click_cooldown = 0.4
        self.active_gesture_text = "Nenhum"
        self.smoothing = 4
        self.config = {}
        self.active_profile = "Geral"

        if pyautogui:
            self.screen_w, self.screen_h = pyautogui.size()
        else:
            self.screen_w, self.screen_h = 1920, 1080

        self.load_config()
        self._reset_tracking_state()

        self._run_id = 0  # evita dois loops de câmera ao ligar/desligar rápido
        self.recognizer = None
        self.detector = None

        if mp_vision and os.path.exists(self.gesture_model_path):
            try:
                options = mp_vision.GestureRecognizerOptions(
                    base_options=mp_python.BaseOptions(model_asset_path=self.gesture_model_path),
                    num_hands=1,
                    min_hand_detection_confidence=0.6,
                    min_hand_presence_confidence=0.6,
                    min_tracking_confidence=0.5,
                )
                self.recognizer = mp_vision.GestureRecognizer.create_from_options(options)
                print("[Jarvis Vision] MediaPipe Gesture Recognizer pronto!")
            except Exception as e:
                print("Aviso ao carregar MediaPipe Gesture Recognizer:", e)

        if not self.recognizer and mp_vision and os.path.exists(self.landmarker_model_path):
            try:
                options = mp_vision.HandLandmarkerOptions(
                    base_options=mp_python.BaseOptions(model_asset_path=self.landmarker_model_path),
                    num_hands=1,
                    min_hand_detection_confidence=0.6,
                    min_hand_presence_confidence=0.6,
                    min_tracking_confidence=0.5,
                )
                self.detector = mp_vision.HandLandmarker.create_from_options(options)
                print("[Jarvis Vision] gesture_recognizer.task não encontrado - usando HandLandmarker "
                      "clássico (veja core/gestures.py pra baixar o modelo novo).")
            except Exception as e:
                print("Aviso ao carregar MediaPipe HandLandmarker:", e)

        self.latest_frame_jpeg = None
        self.lock = threading.Lock()

    # ---------------- Configuração ----------------

    def load_config(self):
        if os.path.exists(self.config_path):
            try:
                with open(self.config_path, 'r', encoding='utf-8') as f:
                    self.config = json.load(f)
                self.active_profile = self.config.get("active_profile", "Geral")
                self.smoothing = self.config.get("smoothing_factor", 4)
                self.click_cooldown = self.config.get("click_cooldown_sec", 0.4)
            except Exception as e:
                print("Aviso ao carregar gestures_config.json:", e)

    def _profile(self):
        profiles = self.config.get("profiles", {})
        return profiles.get(self.active_profile) or profiles.get("Geral") or _DEFAULT_PROFILE

    def _reset_tracking_state(self):
        self.prev_x, self.prev_y = None, None
        self.pinch_index_closed = False
        self.pinch_middle_closed = False
        self.pinch_index_ratio = 1.0
        self.last_click_time = 0
        self.candidate = None          # gesto sendo confirmado
        self.candidate_count = 0
        self.stable = "NONE"           # gesto confirmado atual
        self.stable_since = 0
        self.discrete_fired = False    # ação discreta já disparou nesse "segurar"
        self.last_discrete_time = 0
        self.scroll_anchor_y = None
        self.scroll_accum = 0.0

    # ---------------- Ciclo de vida ----------------

    def start(self):
        if self.is_running:
            return
        self.is_running = True
        self.camera_active = True
        self._run_id += 1
        self._reset_tracking_state()
        threading.Thread(target=self._camera_loop, args=(self._run_id,), daemon=True).start()

    def stop(self):
        self.is_running = False
        self.camera_active = False
        self.active_gesture_text = "Nenhum"
        with self.lock:
            self.latest_frame_jpeg = None

    def _open_camera(self):
        # No Windows o backend DirectShow abre bem mais rápido que o MSMF padrão
        backends = [cv2.CAP_DSHOW, cv2.CAP_ANY] if os.name == "nt" else [cv2.CAP_ANY]
        for backend in backends:
            cap = cv2.VideoCapture(0, backend)
            if cap.isOpened():
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                return cap
            cap.release()
        return None

    def _camera_loop(self, run_id):
        self.cap = self._open_camera()
        if self.cap is None:
            print("Erro: Não foi possível abrir a webcam.")
            self.active_gesture_text = "Webcam indisponível"
            self.is_running = False
            return

        print("[Jarvis Vision] Loop de rastreamento por webcam ativado!")
        try:
            while self.is_running and run_id == self._run_id:
                ret, frame = self.cap.read()
                if not ret:
                    time.sleep(0.03)
                    continue

                frame = cv2.flip(frame, 1)
                h, w = frame.shape[:2]
                lm, canned = self._detect(frame)

                if lm is not None:
                    coords = [(int(pt.x * w), int(pt.y * h)) for pt in lm]
                    for a, b in HAND_CONNECTIONS:
                        cv2.line(frame, coords[a], coords[b], (255, 240, 0), 2)
                    for cx, cy in coords:
                        cv2.circle(frame, (cx, cy), 4, (0, 240, 255), -1)
                    self._process(lm, canned)
                else:
                    self._on_hand_lost()

                cv2.putText(frame, f"JARVIS GESTOS: {self._ascii(self.active_gesture_text)}", (10, 30),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 240, 0), 2)

                ok, jpeg = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
                if ok:
                    with self.lock:
                        self.latest_frame_jpeg = jpeg.tobytes()
        finally:
            self.cap.release()
            self.cap = None

    @staticmethod
    def _ascii(text):
        # cv2.putText não desenha emoji/acentos
        return text.encode("ascii", "ignore").decode().strip()

    def _detect(self, frame):
        """Retorna (landmarks da mão, gesto pronto do MediaPipe ou None)."""
        if not (self.recognizer or self.detector):
            return None, None
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
        try:
            if self.recognizer:
                res = self.recognizer.recognize(image)
                if res and res.hand_landmarks:
                    canned = "None"
                    if res.gestures and res.gestures[0]:
                        top = res.gestures[0][0]
                        if top.score >= 0.55:
                            canned = top.category_name
                    return res.hand_landmarks[0], canned
            else:
                res = self.detector.detect(image)
                if res and res.hand_landmarks:
                    return res.hand_landmarks[0], None
        except Exception as e:
            print("Aviso na detecção de mão:", e)
        return None, None

    # ---------------- Classificação ----------------

    @staticmethod
    def _d(a, b):
        return math.hypot(a.x - b.x, a.y - b.y)

    def _finger_extended(self, lm, tip, pip):
        # Estendido = ponta mais longe do pulso que a articulação do meio.
        # Funciona com a mão inclinada (o teste antigo só olhava o eixo y).
        return self._d(lm[tip], lm[0]) > self._d(lm[pip], lm[0]) * 1.1

    def _classify(self, lm, canned):
        hand = self._d(lm[0], lm[9]) or 1e-6  # tamanho da mão (pulso -> base do médio)
        index_up = self._finger_extended(lm, 8, 6)
        middle_up = self._finger_extended(lm, 12, 10)
        ring_up = self._finger_extended(lm, 16, 14)
        pinky_up = self._finger_extended(lm, 20, 18)

        # Pinça com histerese, normalizada pelo tamanho da mão
        pi = self._d(lm[4], lm[8]) / hand
        pm = self._d(lm[4], lm[12]) / hand
        self.pinch_index_closed = pi < (PINCH_OPEN if self.pinch_index_closed else PINCH_CLOSE)
        self.pinch_middle_closed = pm < (PINCH_OPEN if self.pinch_middle_closed else PINCH_CLOSE)

        self.pinch_index_ratio = pi

        # Ponta do dedo "pra fora" da palma (numa pinça de verdade a ponta vai
        # até o polegar; num dedo dobrado ela fica encostada na palma - era
        # isso que gerava clique direito fantasma ao apontar com o indicador,
        # porque o polegar descansa em cima do médio dobrado).
        middle_reach = self._d(lm[12], lm[0]) / hand
        index_reach = self._d(lm[8], lm[0]) / hand

        if canned not in ("Closed_Fist", "Thumb_Up"):
            # Pinça do indicador só vale com algum outro dedo esticado (senão
            # um punho fechado, onde o polegar encosta no indicador, vira clique).
            if self.pinch_index_closed and index_reach > 1.15 and (middle_up or ring_up or pinky_up):
                return "PINCH_INDEX"
            if (self.pinch_middle_closed and not self.pinch_index_closed and index_up
                    and middle_reach > 1.25 and canned != "Pointing_Up"):
                return "PINCH_MIDDLE"

        # Contagem de dedos decide apontar/dois dedos/mão aberta (mais
        # responsivo que o classificador, que exige a pose "perfeita" - ex:
        # apontar com o polegar pra fora vinha como "None" e travava o cursor).
        if index_up and not middle_up and not ring_up and not pinky_up and canned not in ("Thumb_Up", "Closed_Fist"):
            return "POINT"
        if index_up and middle_up and not ring_up and not pinky_up:
            return "TWO_FINGERS"
        if index_up and middle_up and ring_up and pinky_up and canned in (None, "None", "Open_Palm"):
            return "OPEN_PALM"

        if canned is not None:
            return _CANNED_MAP.get(canned, "NONE")

        # Heurística (sem o Gesture Recognizer)
        thumb_out = self._d(lm[4], lm[5]) / hand > 0.55
        thumb_above = lm[4].y < lm[3].y < lm[2].y
        if not (index_up or middle_up or ring_up or pinky_up):
            return "THUMBS_UP" if (thumb_out and thumb_above) else "FIST"
        if index_up and pinky_up and not middle_up and not ring_up:
            return "ROCK_SIGN"
        if index_up and middle_up and not ring_up and not pinky_up:
            return "TWO_FINGERS"
        if index_up and not middle_up and not ring_up and not pinky_up:
            return "POINT"
        if index_up and middle_up and ring_up and pinky_up:
            return "OPEN_PALM"
        return "NONE"

    # ---------------- Máquina de estados ----------------

    def _on_hand_lost(self):
        self.active_gesture_text = "Nenhum"
        self.candidate, self.candidate_count = None, 0
        self.stable = "NONE"
        self.discrete_fired = False
        self.scroll_anchor_y = None
        self.prev_x = self.prev_y = None
        self.pinch_index_closed = self.pinch_middle_closed = False

    def _process(self, lm, canned):
        raw = self._classify(lm, canned)

        # Debounce: troca de gesto só depois de STABLE_FRAMES frames iguais
        if raw == self.candidate:
            self.candidate_count += 1
        else:
            self.candidate, self.candidate_count = raw, 1

        now = time.time()
        needed = STABLE_FRAMES_FAST if self.candidate in _FAST_GESTURES else STABLE_FRAMES
        if self.candidate != self.stable and self.candidate_count >= needed:
            self._on_gesture_enter(self.candidate, lm, now)

        self._on_gesture_frame(self.stable, lm, now)

    def _on_gesture_enter(self, gesture, lm, now):
        self.stable = gesture
        self.stable_since = now
        self.discrete_fired = False
        self.scroll_anchor_y = None
        if gesture != "POINT":
            # recomeça a suavização na próxima vez que apontar
            self.prev_x = self.prev_y = None

        action = self._profile().get(gesture)
        if gesture in ("PINCH_INDEX", "PINCH_MIDDLE") and action:
            # clique dispara uma vez, ao fechar a pinça
            if now - self.last_click_time >= self.click_cooldown:
                self._run_action(action)
                self.last_click_time = now

    def _on_gesture_frame(self, gesture, lm, now):
        icon = _GESTURE_ICONS.get(gesture, "")
        action = self._profile().get(gesture)

        if gesture == "NONE":
            self.active_gesture_text = "Rastreando..."
        elif gesture == "OPEN_PALM":
            self.active_gesture_text = "✋ Mão Aberta (Standby)"
        elif gesture == "POINT":
            self.active_gesture_text = "👆 Movendo Cursor"
            self._move_cursor(lm[8])
        elif gesture in ("PINCH_INDEX", "PINCH_MIDDLE"):
            self.active_gesture_text = f"{icon} {_ACTION_LABELS.get(action, action or 'sem ação')}"
        elif action == "scroll":
            self.active_gesture_text = f"{icon} Rolagem"
            self._scroll(lm)
        elif action:
            label = _ACTION_LABELS.get(action, action)
            held = now - self.stable_since
            if self.discrete_fired:
                self.active_gesture_text = f"{icon} {label} ✓"
            elif held >= DISCRETE_HOLD_SEC and now - self.last_discrete_time >= DISCRETE_COOLDOWN_SEC:
                self.discrete_fired = True
                self.last_discrete_time = now
                self.active_gesture_text = f"{icon} {label} ✓"
                self._run_action(action)
            else:
                self.active_gesture_text = f"{icon} {label} (segure...)"
        else:
            self.active_gesture_text = f"{icon} (sem ação no perfil)"

    # ---------------- Movimento / rolagem ----------------

    def _move_cursor(self, tip):
        if not pyautogui:
            return
        # Área útil do quadro (as bordas da câmera são difíceis de alcançar)
        tx = np.interp(tip.x, [0.15, 0.85], [0, self.screen_w - 1])
        ty = np.interp(tip.y, [0.12, 0.75], [0, self.screen_h - 1])
        if self.prev_x is None:
            self.prev_x, self.prev_y = pyautogui.position()
        # Começando a fazer a pinça: congela o cursor, senão o indicador se
        # mexe ao encostar no polegar e o clique sai no lugar errado.
        if getattr(self, "pinch_index_ratio", 1.0) < 0.55:
            return
        # Suavização adaptativa: movimento rápido = resposta quase imediata;
        # mão parada/lenta = filtra bastante (cursor não treme).
        dist = math.hypot(tx - self.prev_x, ty - self.prev_y)
        min_alpha = 0.8 / max(1.0, float(self.smoothing))  # smoothing 4 -> 0.2
        alpha = min(0.9, min_alpha + dist / 350.0)
        cx = self.prev_x + (tx - self.prev_x) * alpha
        cy = self.prev_y + (ty - self.prev_y) * alpha
        if abs(cx - self.prev_x) >= 1 or abs(cy - self.prev_y) >= 1:
            pyautogui.moveTo(int(cx), int(cy))
        self.prev_x, self.prev_y = cx, cy

    def _scroll(self, lm):
        if not pyautogui:
            return
        y = (lm[8].y + lm[12].y) / 2
        if self.scroll_anchor_y is None:
            self.scroll_anchor_y = y
            self.scroll_accum = 0.0
            return
        dy = self.scroll_anchor_y - y  # mão acima do ponto inicial = rola pra cima
        if abs(dy) < SCROLL_DEADZONE:
            return
        speed = (abs(dy) - SCROLL_DEADZONE) * SCROLL_SPEED
        self.scroll_accum += speed if dy > 0 else -speed
        step = int(self.scroll_accum / 10)
        if step:
            pyautogui.scroll(step * 10)
            self.scroll_accum -= step * 10

    # ---------------- Ações ----------------

    def _run_action(self, action):
        print(f"[Jarvis Vision] Ação: {action}")
        try:
            if action == "left_click" and pyautogui:
                pyautogui.click()
            elif action == "right_click" and pyautogui:
                pyautogui.rightClick()
            elif action == "minimize_all" and pyautogui:
                pyautogui.hotkey('win', 'd')
            elif action == "open_spotify":
                webbrowser.open("https://open.spotify.com")
            elif action == "open_vscode":
                subprocess.Popen("code", shell=True)
            elif action == "screenshot" and pyautogui:
                shot_path = os.path.abspath(f"screenshot_{int(time.time())}.png")
                pyautogui.screenshot(shot_path)
                print(f"[Jarvis Vision] Screenshot salva em: {shot_path}")
            elif action == "alt_tab" and pyautogui:
                pyautogui.hotkey('alt', 'tab')
            elif action == "volume_mute" and pyautogui:
                pyautogui.press('volumemute')
            elif action == "volume_up" and pyautogui:
                pyautogui.press('volumeup', presses=3)
            elif action == "volume_down" and pyautogui:
                pyautogui.press('volumedown', presses=3)
        except Exception as e:
            print(f"Aviso ao executar ação de gesto '{action}':", e)

    def get_latest_frame_jpeg(self):
        with self.lock:
            return self.latest_frame_jpeg
