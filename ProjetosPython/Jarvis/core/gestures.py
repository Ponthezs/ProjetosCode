"""
Controle por gestos via webcam.

Usa o MediaPipe Gesture Recognizer (tarefa pronta do Google, mais robusta
que calcular distância/ângulo manualmente) pros gestos discretos: punho
fechado, mão aberta, joinha, joinha invertida, vitória e "eu te amo" (sinal
usado aqui pra tirar print). A pinça (polegar + indicador/médio = clique)
não tem gesto pronto equivalente no MediaPipe, então continua calculada
manualmente a partir dos pontos da mão - o Gesture Recognizer também
devolve esses pontos, então os dois convivem no mesmo frame sem problema.

Como baixar o modelo (gesture_recognizer.task):
  1. Baixe este arquivo (~8 MB):
     https://storage.googleapis.com/mediapipe-models/gesture_recognizer/gesture_recognizer/float16/latest/gesture_recognizer.task
  2. Salve como "gesture_recognizer.task" na raiz do projeto (do lado do
     hand_landmarker.task antigo).

Se esse arquivo não existir, o Jarvis cai automaticamente pro HandLandmarker
clássico com as heurísticas manuais antigas (nenhum recurso é perdido, só
fica menos robusto nos gestos discretos - a pinça/clique funciona igual nos
dois modos).
"""

import os
import cv2
import time
import json
import math
import threading
import numpy as np

try:
    import pyautogui
    pyautogui.FAILSAFE = False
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

# Conexões do esqueleto da mão para desenho Sci-Fi Neon
HAND_CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (17, 18), (18, 19), (19, 20),
    (0, 17)
]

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
        self.last_action_time = 0
        self.click_cooldown = 0.4
        self.active_gesture_text = "Nenhum"

        # Posições anteriores para filtro de suavização exponencial (EMA)
        self.prev_x, self.prev_y = 0, 0
        self.smoothing = 4

        if pyautogui:
            self.screen_w, self.screen_h = pyautogui.size()
        else:
            self.screen_w, self.screen_h = 1920, 1080

        self.load_config()

        # Dois detectores possíveis: o recognizer novo (preferido, já
        # classifica gestos prontos) ou o HandLandmarker clássico (usado só
        # se o modelo do recognizer não foi baixado ainda).
        self.recognizer = None
        self.detector = None

        if mp_vision and os.path.exists(self.gesture_model_path):
            try:
                base_options = mp_python.BaseOptions(model_asset_path=self.gesture_model_path)
                options = mp_vision.GestureRecognizerOptions(
                    base_options=base_options,
                    num_hands=1,
                    min_hand_detection_confidence=0.6,
                    min_hand_presence_confidence=0.6,
                    min_tracking_confidence=0.6
                )
                self.recognizer = mp_vision.GestureRecognizer.create_from_options(options)
                print("[Jarvis Vision] MediaPipe Gesture Recognizer pronto!")
            except Exception as e:
                print("Aviso ao carregar MediaPipe Gesture Recognizer:", e)

        if not self.recognizer and mp_vision and os.path.exists(self.landmarker_model_path):
            try:
                base_options = mp_python.BaseOptions(model_asset_path=self.landmarker_model_path)
                options = mp_vision.HandLandmarkerOptions(
                    base_options=base_options,
                    num_hands=1,
                    min_hand_detection_confidence=0.6,
                    min_hand_presence_confidence=0.6,
                    min_tracking_confidence=0.6
                )
                self.detector = mp_vision.HandLandmarker.create_from_options(options)
                print("[Jarvis Vision] gesture_recognizer.task não encontrado - usando HandLandmarker "
                      "clássico (veja core/gestures.py pra baixar o modelo novo).")
            except Exception as e:
                print("Aviso ao carregar MediaPipe HandLandmarker:", e)

        self.latest_frame_jpeg = None
        self.lock = threading.Lock()

    def load_config(self):
        if os.path.exists(self.config_path):
            try:
                with open(self.config_path, 'r', encoding='utf-8') as f:
                    self.config = json.load(f)
                    self.active_profile = self.config.get("active_profile", "Geral")
                    self.smoothing = self.config.get("smoothing_factor", 4)
                    self.click_cooldown = self.config.get("click_cooldown_sec", 0.4)
            except Exception:
                self.config = {}
                self.active_profile = "Geral"
        else:
            self.active_profile = "Geral"

    def dist(self, p1, p2):
        return math.hypot(p1.x - p2.x, p1.y - p2.y)

    def start(self):
        if self.is_running:
            return
        self.is_running = True
        self.camera_active = True
        threading.Thread(target=self._camera_loop, daemon=True).start()

    def stop(self):
        self.is_running = False
        self.camera_active = False

    def _camera_loop(self):
        self.cap = cv2.VideoCapture(0)
        if not self.cap.isOpened():
            print("Erro: Não foi possível abrir a webcam.")
            self.is_running = False
            return

        print("[Jarvis Vision] Loop de rastreamento por webcam ativado!")

        while self.is_running:
            ret, frame = self.cap.read()
            if not ret:
                time.sleep(0.03)
                continue

            frame = cv2.flip(frame, 1)
            h, w, c = frame.shape

            hand_landmarks_list = []
            # Um item por mão detectada: nome do gesto canned (string) se
            # veio do Gesture Recognizer, ou None se estamos no modo de
            # compatibilidade (HandLandmarker puro, sem classificação).
            gesture_categories = []

            if self.recognizer:
                rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb_frame)
                try:
                    result = self.recognizer.recognize(mp_image)
                except Exception as e:
                    result = None
                    print("Aviso no Gesture Recognizer:", e)

                if result and result.hand_landmarks:
                    hand_landmarks_list = result.hand_landmarks
                    for i in range(len(hand_landmarks_list)):
                        if result.gestures and len(result.gestures) > i and result.gestures[i]:
                            gesture_categories.append(result.gestures[i][0].category_name)
                        else:
                            gesture_categories.append("None")

            elif self.detector:
                rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb_frame)
                result = self.detector.detect(mp_image)
                if result and result.hand_landmarks:
                    hand_landmarks_list = result.hand_landmarks
                    gesture_categories = [None] * len(hand_landmarks_list)

            if hand_landmarks_list:
                for idx, hand_landmarks in enumerate(hand_landmarks_list):
                    # Desenha esqueleto da mão Sci-Fi Neon (Linhas ciano e pontos amarelo neon)
                    coords = [(int(pt.x * w), int(pt.y * h)) for pt in hand_landmarks]

                    for p1_idx, p2_idx in HAND_CONNECTIONS:
                        cv2.line(frame, coords[p1_idx], coords[p2_idx], (255, 240, 0), 2)

                    for cx, cy in coords:
                        cv2.circle(frame, (cx, cy), 4, (0, 240, 255), -1)

                    # Processa e reconhece gestos
                    self._process_gesture_frame(hand_landmarks, gesture_categories[idx], w, h)
            else:
                self.active_gesture_text = "Nenhum"

            # Status HUD no topo do vídeo
            cv2.putText(frame, f"JARVIS GESTOS: {self.active_gesture_text}", (10, 30),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 240, 0), 2)

            # Codifica o frame para stream no dashboard
            ret_jpg, jpeg_bytes = cv2.imencode('.jpg', frame)
            if ret_jpg:
                with self.lock:
                    self.latest_frame_jpeg = jpeg_bytes.tobytes()

            time.sleep(0.01)

        if self.cap:
            self.cap.release()

    def _process_gesture_frame(self, lm, canned_gesture, frame_w, frame_h):
        """canned_gesture: nome do gesto já classificado pelo MediaPipe
        Gesture Recognizer (ex: "Closed_Fist", "Open_Palm", "None", ...),
        ou None se estamos no modo de compatibilidade (só HandLandmarker,
        sem classificação pronta - cai pras heurísticas manuais antigas)."""
        thumb_tip = lm[4]
        index_tip = lm[8]
        middle_tip = lm[12]
        middle_pip = lm[10]

        now = time.time()
        cooldown_ok = (now - self.last_action_time) > self.click_cooldown

        # PINÇA (clique esquerdo/direito): sem gesto pronto equivalente no
        # MediaPipe, continua calculada manualmente nos dois modos.
        if self.dist(thumb_tip, index_tip) < 0.06:
            self.active_gesture_text = "🤏 Clique Esquerdo"
            if cooldown_ok and pyautogui:
                pyautogui.click()
                self.last_action_time = now
            return

        if self.dist(thumb_tip, middle_tip) < 0.06:
            self.active_gesture_text = "🤏 Clique Direito"
            if cooldown_ok and pyautogui:
                pyautogui.rightClick()
                self.last_action_time = now
            return

        if canned_gesture is not None:
            self._handle_canned_gesture(canned_gesture, index_tip, middle_tip, middle_pip, now, cooldown_ok)
        else:
            self._handle_legacy_gesture(lm, now, cooldown_ok)

    def _handle_canned_gesture(self, gesture, index_tip, middle_tip, middle_pip, now, cooldown_ok):
        """Gestos classificados pelo MediaPipe Gesture Recognizer."""
        if gesture == "Closed_Fist":
            self.active_gesture_text = "👊 Minimizar Janelas"
            if cooldown_ok and pyautogui:
                pyautogui.hotkey('win', 'd')
                self.last_action_time = now
            return

        if gesture == "Thumb_Up":
            self.active_gesture_text = "👍 Abrir Spotify"
            if cooldown_ok:
                import webbrowser
                webbrowser.open("https://open.spotify.com")
                self.last_action_time = now
            return

        if gesture == "Thumb_Down":
            self.active_gesture_text = "👎 (sem ação definida)"
            return

        if gesture == "ILoveYou":
            # Gesto mais próximo do antigo "sinal de rock" (index+mindinho)
            self.active_gesture_text = "🤟 Screenshot"
            if cooldown_ok and pyautogui:
                shot_path = os.path.abspath(f"screenshot_{int(now)}.png")
                pyautogui.screenshot(shot_path)
                print(f"[Jarvis Vision] Screenshot salva em: {shot_path}")
                self.last_action_time = now
            return

        if gesture == "Victory":
            self.active_gesture_text = "✌️ Rolagem (Scroll)"
            if pyautogui:
                scroll_amount = int((middle_pip.y - middle_tip.y) * 80)
                pyautogui.scroll(scroll_amount)
            return

        if gesture == "Pointing_Up":
            self.active_gesture_text = "👆 Movendo Cursor"
            if pyautogui:
                target_x = np.interp(index_tip.x, [0.1, 0.9], [0, self.screen_w])
                target_y = np.interp(index_tip.y, [0.1, 0.9], [0, self.screen_h])
                curr_x = self.prev_x + (target_x - self.prev_x) / self.smoothing
                curr_y = self.prev_y + (target_y - self.prev_y) / self.smoothing
                pyautogui.moveTo(curr_x, curr_y)
                self.prev_x, self.prev_y = curr_x, curr_y
            return

        if gesture == "Open_Palm":
            self.active_gesture_text = "✋ Mão Aberta (Standby)"
            return

        self.active_gesture_text = "Rastreando..." if gesture == "None" else f"Gesto: {gesture}"

    def _handle_legacy_gesture(self, lm, now, cooldown_ok):
        """Modo de compatibilidade: heurísticas manuais antigas, usadas só
        quando gesture_recognizer.task não está disponível (ver docstring
        do módulo pra baixar o modelo novo)."""
        wrist = lm[0]
        thumb_tip = lm[4]
        index_tip = lm[8]
        index_pip = lm[6]
        middle_tip = lm[12]
        middle_pip = lm[10]
        ring_tip = lm[16]
        ring_pip = lm[14]
        pinky_tip = lm[20]
        pinky_pip = lm[18]

        index_up = index_tip.y < index_pip.y
        middle_up = middle_tip.y < middle_pip.y
        ring_up = ring_tip.y < ring_pip.y
        pinky_up = pinky_tip.y < pinky_pip.y
        thumb_up = thumb_tip.y < index_pip.y and thumb_tip.y < wrist.y

        # PUNHO FECHADO (Minimizar Janelas)
        if not index_up and not middle_up and not ring_up and not pinky_up:
            self.active_gesture_text = "👊 Minimizar Janelas"
            if cooldown_ok and pyautogui:
                pyautogui.hotkey('win', 'd')
                self.last_action_time = now
            return

        # JOINHA (Abrir Spotify)
        if thumb_up and not index_up and not middle_up and not ring_up and not pinky_up:
            self.active_gesture_text = "👍 Abrir Spotify"
            if cooldown_ok:
                import webbrowser
                webbrowser.open("https://open.spotify.com")
                self.last_action_time = now
            return

        # GESTO ROCK (Screenshot)
        if index_up and pinky_up and not middle_up and not ring_up:
            self.active_gesture_text = "🤟 Screenshot"
            if cooldown_ok and pyautogui:
                shot_path = os.path.abspath(f"screenshot_{int(now)}.png")
                pyautogui.screenshot(shot_path)
                print(f"[Jarvis Vision] Screenshot salva em: {shot_path}")
                self.last_action_time = now
            return

        # DOIS DEDOS UP (Scroll)
        if index_up and middle_up and not ring_up and not pinky_up:
            self.active_gesture_text = "✌️ Rolagem (Scroll)"
            if pyautogui:
                scroll_amount = int((middle_pip.y - middle_tip.y) * 80)
                pyautogui.scroll(scroll_amount)
            return

        # INDICADOR UP (Mover Cursor)
        if index_up and not middle_up and not ring_up and not pinky_up:
            self.active_gesture_text = "👆 Movendo Cursor"
            if pyautogui:
                target_x = np.interp(index_tip.x, [0.1, 0.9], [0, self.screen_w])
                target_y = np.interp(index_tip.y, [0.1, 0.9], [0, self.screen_h])
                curr_x = self.prev_x + (target_x - self.prev_x) / self.smoothing
                curr_y = self.prev_y + (target_y - self.prev_y) / self.smoothing
                pyautogui.moveTo(curr_x, curr_y)
                self.prev_x, self.prev_y = curr_x, curr_y
            return

        # MÃO ABERTA (Standby)
        if index_up and middle_up and ring_up and pinky_up:
            self.active_gesture_text = "✋ Mão Aberta (Standby)"
            return

        self.active_gesture_text = "Rastreando..."

    def get_latest_frame_jpeg(self):
        with self.lock:
            return self.latest_frame_jpeg
