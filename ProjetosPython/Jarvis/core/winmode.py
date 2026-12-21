"""
Modos da janela do Jarvis (Windows): ilha no topo da tela ou painel completo.

A janela é sem moldura (sem a barra do Windows). O tamanho/posição é
controlado direto pela API do Windows (SetWindowPos) porque o pywebview,
em janela sem moldura, desconta alguns pixels do tamanho pedido. O formato
de pílula da ilha é um recorte da própria janela (SetWindowRgn) - a
transparência do WebView2 não funciona no pywebview aqui.

  island   -> pílula 360x48 no topo central, sempre por cima, sem roubar foco
  music    -> pílula 560x56 com mini player (capa, título, ⏮ ⏯ ⏭)
  expanded -> ilha 640x170 (mostra comando + resposta), sempre por cima
  full     -> HUD 1280x800 (ou maximizado), janela normal
"""

import time
import ctypes
import ctypes.wintypes as wt

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x0010, 0x0040
SW_MINIMIZE, SW_RESTORE, SW_SHOWNOACTIVATE = 6, 9, 4
SPI_GETWORKAREA = 0x0030

SIZES = {
    "island": (360, 48),
    "music": (560, 56),
    "expanded": (640, 170),
}
FULL_SIZE = (1280, 800)

user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
user32.SetWindowRgn.argtypes = [wt.HWND, wt.HANDLE, wt.BOOL]
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.IsIconic.argtypes = [wt.HWND]
gdi32.CreateRoundRectRgn.restype = wt.HANDLE


def _work_area():
    r = wt.RECT()
    user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(r), 0)
    return r.left, r.top, r.right, r.bottom


def _dwm_set(hwnd, attr, value):
    try:
        v = ctypes.c_uint(value)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(wt.HWND(hwnd), attr, ctypes.byref(v), ctypes.sizeof(v))
    except Exception:
        pass


def _window_chrome(hwnd, border_rgb=None):
    """Cantos arredondados + sombra do Windows 11 em todos os modos.

    O WebView2 ignora SetWindowRgn/transparência/colorkey (desenha por
    cima), então a única coisa que recorta a janela de verdade é o
    arredondamento do próprio DWM. Por isso a ilha usa esse formato e a
    borda colorida é desenhada pelo DWM, colada no contorno real - sem
    sobra escura nos cantos. border_rgb=None -> borda padrão (painel)."""
    _dwm_set(hwnd, 2, 0)    # NCRENDERING padrão (sombra)
    _dwm_set(hwnd, 33, 2)   # DWMWCP_ROUND
    if border_rgb:
        r, g, b = border_rgb
        _dwm_set(hwnd, 34, (b << 16) | (g << 8) | r)   # COLORREF 0x00BBGGRR
    else:
        _dwm_set(hwnd, 34, 0xFFFFFFFF)                  # DWMWA_COLOR_DEFAULT


class WindowModes:
    def __init__(self):
        self.hwnd = None
        self.mode = "full"
        self.full_rect = None      # última posição/tamanho do painel
        self.maximized = False
        self.border_rgb = (30, 110, 160)   # cor da borda da ilha (segue o --accent do HUD)

    def set_border_color(self, r, g, b):
        """Borda da ilha na cor de destaque do Jarvis (escurecida pra ficar sutil)."""
        k = 0.55
        self.border_rgb = (int(r * k), int(g * k), int(b * k))
        if self.hwnd and self.mode in SIZES:
            _window_chrome(self.hwnd, self.border_rgb)

    def attach(self, hwnd):
        self.hwnd = hwnd
        _window_chrome(hwnd)

    def _rect(self):
        r = wt.RECT()
        user32.GetWindowRect(self.hwnd, ctypes.byref(r))
        return r.left, r.top, r.right - r.left, r.bottom - r.top

    def set_mode(self, mode):
        if not self.hwnd or mode not in ("island", "music", "expanded", "full"):
            return self.mode
        if self.mode == "full" and mode != "full" and not self.maximized and not user32.IsIconic(self.hwnd):
            self.full_rect = self._rect()

        was_minimized = bool(user32.IsIconic(self.hwnd))
        if was_minimized:
            user32.ShowWindow(self.hwnd, SW_RESTORE if mode == "full" else SW_SHOWNOACTIVATE)

        if mode in SIZES:
            user32.SetWindowRgn(self.hwnd, None, True)
            _window_chrome(self.hwnd, self.border_rgb)
            w, h = SIZES[mode]
            left, top, right, _ = _work_area()
            x = left + (right - left - w) // 2
            y = top + 8
            if self.mode in SIZES and not was_minimized:
                self._animate_to(x, y, w, h)   # ilha "respira" entre os tamanhos
            else:
                self._place_island(x, y, w, h)
        else:
            user32.SetWindowRgn(self.hwnd, None, True)
            _window_chrome(self.hwnd)
            if self.maximized:
                left, top, right, bottom = _work_area()
                x, y, w, h = left, top, right - left, bottom - top
            elif self.full_rect:
                x, y, w, h = self.full_rect
            else:
                left, top, right, bottom = _work_area()
                w, h = FULL_SIZE
                x, y = left + (right - left - w) // 2, top + (bottom - top - h) // 2
            user32.SetWindowPos(self.hwnd, HWND_NOTOPMOST, x, y, w, h, SWP_SHOWWINDOW)
            user32.SetForegroundWindow(self.hwnd)

        self.mode = mode
        return mode

    def _place_island(self, x, y, w, h):
        user32.SetWindowPos(self.hwnd, HWND_TOPMOST, x, y, w, h, SWP_NOACTIVATE | SWP_SHOWWINDOW)

    def _animate_to(self, x1, y1, w1, h1, duration=0.18, steps=9):
        """Anima posição/tamanho (ease-out), centralizado no topo, como a
        Dynamic Island do iPhone."""
        x0, y0, w0, h0 = self._rect()
        for i in range(1, steps + 1):
            t = i / steps
            e = 1 - (1 - t) ** 3
            w = round(w0 + (w1 - w0) * e)
            h = round(h0 + (h1 - h0) * e)
            x = round(x0 + (x1 - x0) * e)
            y = round(y0 + (y1 - y0) * e)
            self._place_island(x, y, w, h)
            if i < steps:
                time.sleep(duration / steps)

    def toggle_maximize(self):
        if self.mode != "full":
            return
        if not self.maximized:
            self.full_rect = self._rect()
        self.maximized = not self.maximized
        self.set_mode("full")

    def is_minimized(self):
        return bool(self.hwnd and user32.IsIconic(self.hwnd))

    def minimize(self):
        if self.hwnd:
            user32.ShowWindow(self.hwnd, SW_MINIMIZE)
