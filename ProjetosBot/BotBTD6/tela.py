"""Captura de tela, conversão de coordenadas e leitura (OCR) de dinheiro e rodada."""
import ctypes
import re
import sys

import cv2
import mss
import numpy as np
import pytesseract

# Evita que o zoom do Windows (125%, 150%...) bagunce as coordenadas
if sys.platform == "win32":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


class Tela:
    def __init__(self, config):
        self.cfg = config
        pytesseract.pytesseract.tesseract_cmd = self._achar_tesseract(config["tesseract"])
        self.base_w, self.base_h = config["resolucao_base"]
        self.sct = mss.mss()
        self.mon = self.sct.monitors[config.get("monitor", 1)]
        self.esc_x = self.mon["width"] / self.base_w
        self.esc_y = self.mon["height"] / self.base_h

        prop = self.mon["width"] / self.mon["height"]
        if abs(prop - 16 / 9) > 0.02:
            print(f"[aviso] Sua tela é {self.mon['width']}x{self.mon['height']}, que não é 16:9. "
                  "As posições podem sair deslocadas; recalibre os pontos.")

    @staticmethod
    def _achar_tesseract(configurado):
        import os
        import shutil
        candidatos = [
            configurado,
            r"C:\Program Files\Tesseract-OCR\tesseract.exe",
            r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
            shutil.which("tesseract") or "",
        ]
        for c in candidatos:
            if c and os.path.isfile(c):
                return c
        sys.exit(
            "\n[ERRO] Tesseract OCR não encontrado.\n"
            "Instale com:  winget install UB-Mannheim.TesseractOCR\n"
            "ou baixe em:  https://github.com/UB-Mannheim/tesseract/wiki\n"
            "Se instalou em outra pasta, coloque o caminho do tesseract.exe em \"tesseract\" no config.json.\n"
        )

    # ---------- coordenadas ----------
    def para_tela(self, x, y):
        """Converte coordenada base (1920x1080) para pixel real da tela."""
        return (int(self.mon["left"] + x * self.esc_x),
                int(self.mon["top"] + y * self.esc_y))

    def para_base(self, x, y):
        """Converte pixel real da tela para coordenada base."""
        return (round((x - self.mon["left"]) / self.esc_x),
                round((y - self.mon["top"]) / self.esc_y))

    # ---------- captura ----------
    def recorte(self, regiao):
        x, y, w, h = regiao
        sx, sy = self.para_tela(x, y)
        area = {"left": sx, "top": sy,
                "width": max(1, int(w * self.esc_x)),
                "height": max(1, int(h * self.esc_y))}
        img = np.array(self.sct.grab(area))
        return cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)

    def tela_inteira(self):
        img = np.array(self.sct.grab(self.mon))
        return cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)

    def area_em_volta(self, pos, raio=35):
        """Recorte quadrado em volta de um ponto (coordenada base)."""
        x, y = pos
        return self.recorte([x - raio, y - raio, raio * 2, raio * 2])

    @staticmethod
    def diferenca(a, b):
        if a is None or b is None or a.shape != b.shape:
            return 0.0
        return float(np.mean(cv2.absdiff(a, b)))

    def salvar_modelo(self, caminho, x_tela, y_tela, larg=110, alt=60):
        """Salva um pedaço da tela em volta do mouse (pra reconhecer botões depois)."""
        area = {"left": int(x_tela - larg // 2), "top": int(y_tela - alt // 2),
                "width": larg, "height": alt}
        img = cv2.cvtColor(np.array(self.sct.grab(area)), cv2.COLOR_BGRA2BGR)
        cv2.imwrite(caminho, img)

    def achar(self, modelo, limiar=0.82):
        """Procura a imagem 'modelo' na tela. Retorna (x, y) do centro em pixels da tela, ou None."""
        if modelo is None:
            return None
        tela = self.tela_inteira()
        res = cv2.matchTemplate(tela, modelo, cv2.TM_CCOEFF_NORMED)
        _, maximo, _, local = cv2.minMaxLoc(res)
        if maximo < limiar:
            return None
        h, w = modelo.shape[:2]
        return (self.mon["left"] + local[0] + w // 2,
                self.mon["top"] + local[1] + h // 2)

    @staticmethod
    def preparar(img):
        """O texto do BTD6 é branco com contorno preto: isola o branco e
        deixa preto sobre fundo branco, que é o que o Tesseract lê melhor."""
        img = cv2.resize(img, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
        cinza = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        _, bin_ = cv2.threshold(cinza, 200, 255, cv2.THRESH_BINARY)
        return cv2.bitwise_not(bin_)

    def _ler_texto(self, nome, whitelist):
        img = self.preparar(self.recorte(self.cfg["regioes_ocr"][nome]))
        cfg = f"--psm 7 -c tessedit_char_whitelist={whitelist}"
        return pytesseract.image_to_string(img, config=cfg).strip()

    def salvar_debug(self):
        for nome in ("dinheiro", "rodada"):
            bruto = self.recorte(self.cfg["regioes_ocr"][nome])
            cv2.imwrite(f"debug_{nome}_original.png", bruto)
            cv2.imwrite(f"debug_{nome}_ocr.png", self.preparar(bruto))

    # ---------- leituras ----------
    def _dinheiro_uma_vez(self):
        txt = self._ler_texto("dinheiro", "$0123456789,.")
        digitos = re.sub(r"\D", "", txt)
        return int(digitos) if digitos else None

    def dinheiro(self):
        """Lê duas vezes e só aceita se bater (reduz erro de OCR)."""
        for _ in range(4):
            a = self._dinheiro_uma_vez()
            b = self._dinheiro_uma_vez()
            if a is not None and a == b:
                return a
        return None

    def rodada(self):
        """Retorna (rodada_atual, rodada_final) ou (None, None)."""
        for _ in range(3):
            txt = self._ler_texto("rodada", "0123456789/")
            m = re.search(r"(\d+)\s*/\s*(\d+)", txt)
            if m:
                return int(m.group(1)), int(m.group(2))
        return None, None
