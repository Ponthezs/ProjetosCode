"""
Música: busca no YouTube e controle de reprodução.

"toca Matuê 777-666" -> procura a música no YouTube (sem API key: lê a
página de busca) e devolve {id, title, author}. O Jarvis.py toca isso no
player do próprio painel (gui/music.js, player oficial do YouTube embutido,
com o "Mix" automático como fila de próximas). Sem a GUI, abre no YouTube
Music do navegador.

Controles: pausar / continuar / próxima / anterior / parar / volume. Com o
player do painel ativo, vão pra ele; senão viram teclas de mídia do Windows
(funcionam com qualquer player).
"""

import re
import unicodedata
import webbrowser
import urllib.parse

import requests

try:
    import pyautogui
except ImportError:
    pyautogui = None

_UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Accept-Language": "pt-BR,pt;q=0.9",
}

# "toca X", "toque X", "tocar X" -> sempre música
# "coloca/põe/bota (a) música X" -> só com a palavra música/som/canção
_PLAY_RE = re.compile(
    r"\b(?:toca|toque|tocar|play)\s+(?P<q1>.+)"
    r"|\b(?:coloca|coloque|colocar|p[õo]e|ponha|p[ôo]r|bota|bote|botar)\s+"
    r"(?:a\s+|uma\s+|o\s+|um\s+)?(?:m[úu]sica|som|can[çc][ãa]o)\s+(?P<q2>.+)",
    re.IGNORECASE,
)
_TRAILING_RE = re.compile(
    r"\s+(?:no|na|pelo|pela)\s+(?:youtube\s*music|yt\s*music|youtube|spotify|painel)\s*$"
    r"|\s+pra\s+mim\s*$|\s+por\s+favor\s*$",
    re.IGNORECASE,
)
_LEADING_RE = re.compile(r"^(?:a|uma|o|um)?\s*(?:m[úu]sica|can[çc][ãa]o|som)?\s*(?:d[aoe]s?\s+)?", re.IGNORECASE)

# (regex, comando do player, tecla de mídia do Windows, resposta falada)
_CONTROLS = [
    (re.compile(r"\b(fecha|fechar|desliga|desligar|para|parar)\b.*\b(m[úu]sica|player)\b"), "stop", "playpause", "Música encerrada."),
    (re.compile(r"\b(pausa|pause|pausar)\b"), "pause", "playpause", "Pausando, senhor."),
    (re.compile(r"\b(continua|continuar|despausa|retoma|volta a tocar)\b"), "play", "playpause", "Continuando."),
    (re.compile(r"\b(pr[óo]xima|pula|pular|avan[çc]a)\b"), "next", "nexttrack", "Próxima música."),
    (re.compile(r"\b(anterior|volta a m[úu]sica|voltar a m[úu]sica)\b"), "prev", "prevtrack", "Voltando a música."),
    (re.compile(r"\b(aumenta|aumentar|sobe|subir)\b.*\b(volume|som|m[úu]sica)\b"), "volup", "volumeup", "Aumentando o volume."),
    (re.compile(r"\b(abaixa|abaixar|diminui|diminuir|baixa)\b.*\b(volume|som|m[úu]sica)\b"), "voldown", "volumedown", "Abaixando o volume."),
]


def parse_play_request(text):
    """Devolve o nome da música pedida, ou None se não for um pedido de música."""
    m = _PLAY_RE.search(text)
    if not m:
        return None
    query = (m.group("q1") or m.group("q2") or "").strip(" .,!?")
    query = _TRAILING_RE.sub("", query).strip()
    query = _LEADING_RE.sub("", query).strip(" .,!?")
    return query or None


def parse_control(text):
    """Devolve (comando_do_player, tecla_de_mídia, resposta) ou None."""
    t = text.lower()
    about_music = re.search(r"\b(m[úu]sica|faixa|som|volume|player)\b", t) or re.fullmatch(
        r"\s*(jarvis\W*)?(pausa|pause|pausar|continua|continuar|pr[óo]xima|anterior)\W*", t)
    if not about_music:
        return None
    for pattern, cmd, key, reply in _CONTROLS:
        if pattern.search(t):
            return cmd, key, reply
    return None


def press_media_key(key):
    if pyautogui:
        pyautogui.press(key, presses=3 if key.startswith("volume") else 1)


def video_info(video_id):
    """Título e canal de um vídeo (oEmbed do YouTube, sem API key)."""
    info = {"id": video_id, "title": "", "author": ""}
    try:
        r = requests.get("https://www.youtube.com/oembed",
                         params={"url": f"https://www.youtube.com/watch?v={video_id}", "format": "json"},
                         headers=_UA, timeout=6)
        if r.ok:
            data = r.json()
            info["title"] = data.get("title", "")
            info["author"] = data.get("author_name", "")
    except Exception as e:
        print("Aviso ao buscar dados do vídeo:", e)
    return info


def find_song(query):
    """Procura a música no YouTube. Devolve {id, title, author} ou None."""
    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query)
    try:
        r = requests.get(url, headers=_UA, timeout=8)
        r.raise_for_status()
    except Exception as e:
        print("Aviso ao procurar música no YouTube:", e)
        return None
    ids = re.findall(r'"videoId":"([\w-]{11})"', r.text)
    if not ids:
        return None
    info = video_info(ids[0])
    if not info["title"]:
        info["title"] = query
    return info


def open_in_browser(song=None, query=None):
    """Fallback sem a GUI: abre no YouTube Music do navegador."""
    if song:
        webbrowser.open(f"https://music.youtube.com/watch?v={song['id']}")
    elif query:
        webbrowser.open("https://music.youtube.com/search?q=" + urllib.parse.quote(query))


def extract_video_id(url_or_id):
    m = re.search(r"(?:v=|youtu\.be/|/embed/)([\w-]{11})", url_or_id or "")
    if m:
        return m.group(1)
    return url_or_id if re.fullmatch(r"[\w-]{11}", url_or_id or "") else None


# ---------------- CANAIS DO YOUTUBE ----------------
# "abre o canal do Felipe Neto", "abrir youtube no canal do Casimiro",
# "abre o canal Manual do Mundo no youtube", "canal do Alanzoka no YouTube"
_CHANNEL_RE = re.compile(
    r"\bcan(?:al|ais)\s+(?:d[oae]s?\s+|de\s+)?(?P<name>.+)",
    re.IGNORECASE,
)
_CHANNEL_TRAILING_RE = re.compile(
    r"\s+(?:no|na|do|pelo)\s+(?:youtube|yt|you\s*tube)\b.*$|\s+pra\s+mim\s*$|\s+por\s+favor\s*$",
    re.IGNORECASE,
)


def parse_channel_request(text):
    """Nome do canal pedido, ou None. Exige 'canal' + verbo de abrir/ver ou 'youtube'."""
    t = text.lower()
    if "canal" not in t and "canais" not in t:
        return None
    if not re.search(r"\b(abr\w*|abra|abre|entra\w*|entre|mostra\w*|vai|ir|ver|acessa\w*|youtube|you tube)\b", t):
        return None
    m = _CHANNEL_RE.search(text)
    if not m:
        return None
    name = _CHANNEL_TRAILING_RE.sub("", m.group("name")).strip(" .,!?")
    name = re.sub(r"^(?:o|a|do|da|de)\s+", "", name, flags=re.IGNORECASE).strip()
    if name.lower() in ("", "youtube", "yt"):
        return None
    return name


def find_channel(name):
    """Procura o canal no YouTube (sem API key). Devolve {url, title} ou None."""
    # sp=EgIQAg%3D%3D = filtro "Canais" na busca do YouTube
    url = ("https://www.youtube.com/results?search_query=" + urllib.parse.quote(name)
           + "&sp=EgIQAg%253D%253D")
    try:
        r = requests.get(url, headers=_UA, timeout=8)
        r.raise_for_status()
    except Exception as e:
        print("Aviso ao procurar canal no YouTube:", e)
        return None
    channels = []
    for chunk in r.text.split('"channelRenderer"')[1:12]:
        chunk = chunk[:8000]
        title = re.search(r'"title":\{"simpleText":"([^"]+)"', chunk)
        handle = re.search(r'"canonicalBaseUrl":"(/@[^"]+)"', chunk)
        cid = re.search(r'"channelId":"(UC[\w-]{22})"', chunk)
        if not title or not (handle or cid):
            continue
        link = ("https://www.youtube.com" + handle.group(1)) if handle \
            else "https://www.youtube.com/channel/" + cid.group(1)
        channels.append({"url": link, "title": title.group(1)})
    if not channels:
        return None

    def norm(x):
        x = unicodedata.normalize("NFKD", x.lower())
        return re.sub(r"[^a-z0-9]", "", "".join(c for c in x if not unicodedata.combining(c)))

    want = norm(name)
    side = re.compile(r"\b(cortes?|clips?|vlog|fan|f[aã]s|react|podcast|oficial\s*cortes)\b", re.IGNORECASE)
    side_ok = bool(side.search(name))
    # 1) nome exato  2) contém o nome e não é canal de cortes  3) primeiro que não é de cortes  4) primeiro
    for ch in channels:
        if norm(ch["title"]) == want:
            return ch
    for ch in channels:
        if want in norm(ch["title"]) and (side_ok or not side.search(ch["title"])):
            return ch
    for ch in channels:
        if side_ok or not side.search(ch["title"]):
            return ch
    return channels[0]
