"""
Ferramentas do PC pro Jarvis (o Gemini chama essas funções sozinho).

Quando um pedido não cai em nenhum comando pronto do Jarvis.py, ele vai pro
Gemini junto com estas ferramentas. O modelo decide qual usar ("quanto de
bateria tem?", "procura meu currículo", "o que tá pesando no PC?", "cria
uma pasta Projetos na área de trabalho", "roda ipconfig"...).

Segurança: o reconhecimento de voz erra às vezes, então ações que podem
estragar algo (fechar programa, desligar/reiniciar, mandar pra lixeira,
rodar comando no PowerShell) NÃO executam direto: ficam pendentes e o
Jarvis pede confirmação. Você responde "confirma" (ou "sim, pode") em até
40 segundos; qualquer outra coisa cancela.
"""

import os
import re
import time
import glob
import ctypes
import fnmatch
import subprocess
import webbrowser

try:
    import psutil
except ImportError:
    psutil = None
try:
    import pyautogui
except ImportError:
    pyautogui = None

HOME = os.path.expanduser("~")
CONFIRM_WINDOW_SEC = 40
_NO_WINDOW = 0x08000000

# referências preenchidas pelo Jarvis.py (evita import circular)
sys_stats = None
app_launcher = None

_pending = None   # {"desc": str, "run": callable, "at": float}


# ---------------- confirmação ----------------
def _ask_confirmation(desc, run):
    global _pending
    _pending = {"desc": desc, "run": run, "at": time.time()}
    return (f"AGUARDANDO CONFIRMAÇÃO - nada foi executado ainda. Diga ao usuário exatamente o que "
            f"vai acontecer ({desc}) e peça pra ele responder 'confirma' para executar.")


def has_pending():
    return bool(_pending and time.time() - _pending["at"] < CONFIRM_WINDOW_SEC)


def resolve_pending(text):
    """Chamado pelo Jarvis.py com a próxima fala. Devolve a resposta falada,
    ou None se não havia nada pendente."""
    global _pending
    if not has_pending():
        _pending = None
        return None
    action, _pending = _pending, None
    t = (text or "").lower()
    if re.search(r"\b(confirm\w*|sim|pode|manda|executa|faz|isso|ok|positivo)\b", t) and \
            not re.search(r"\b(n[ãa]o|cancel\w*|para|espera)\b", t):
        try:
            result = action["run"]()
            return result or f"Feito, senhor: {action['desc']}."
        except Exception as e:
            return f"Não consegui, senhor. Erro: {e}"
    return "Cancelado, senhor. Não fiz nada."


# ---------------- leitura (executam direto) ----------------
def status_do_pc() -> dict:
    """Status atual do computador: uso e temperatura da CPU, GPU (uso,
    temperatura, memória de vídeo), memória RAM, disco, rede e bateria."""
    data = dict(sys_stats.get_stats()) if sys_stats else {}
    if psutil:
        b = psutil.sensors_battery()
        if b:
            data["bateria_percent"] = b.percent
            data["carregando"] = bool(b.power_plugged)
    for k in ("uptime", "uptime_seconds"):
        data.pop(k, None)
    return data


def processos_que_mais_consomem(quantidade: int = 5) -> list:
    """Lista os programas que mais estão usando memória RAM e CPU agora."""
    if not psutil:
        return []
    procs = {}
    for p in psutil.process_iter(["name", "memory_info"]):
        try:
            name = p.info["name"] or "?"
            mem = p.info["memory_info"].rss if p.info["memory_info"] else 0
            procs.setdefault(name, 0)
            procs[name] += mem
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    top = sorted(procs.items(), key=lambda x: -x[1])[:max(1, min(int(quantidade), 15))]
    return [{"programa": n, "memoria_mb": round(m / 2**20)} for n, m in top]


def procurar_arquivos(nome: str, pasta: str = "") -> list:
    """Procura arquivos ou pastas pelo nome (aceita parte do nome) nas pastas
    do usuário: Área de Trabalho, Documentos, Downloads, Imagens, Vídeos,
    Músicas e OneDrive. 'pasta' opcional restringe a busca a um caminho."""
    roots = [pasta] if pasta and os.path.isdir(pasta) else [
        os.path.join(HOME, d) for d in ("Desktop", "Documents", "Downloads", "Pictures",
                                        "Videos", "Music", "OneDrive")
    ]
    pattern = f"*{nome.lower()}*"
    found, deadline = [], time.time() + 5
    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in
                           ("node_modules", "__pycache__", ".git", "venv", ".venv")]
            for n in dirnames + filenames:
                if fnmatch.fnmatch(n.lower(), pattern):
                    found.append(os.path.join(dirpath, n))
                    if len(found) >= 15:
                        return found
            if time.time() > deadline:
                return found
    return found


def listar_pasta(caminho: str) -> list:
    """Lista o conteúdo de uma pasta (até 40 itens)."""
    caminho = os.path.expandvars(os.path.expanduser(caminho))
    return sorted(os.listdir(caminho))[:40]


def informacoes_do_sistema() -> dict:
    """Versão do Windows, nome do PC, usuário, tempo ligado e IP local."""
    import platform, socket
    info = {"windows": platform.platform(), "computador": platform.node(), "usuario": os.getlogin()}
    if psutil:
        info["ligado_ha_horas"] = round((time.time() - psutil.boot_time()) / 3600, 1)
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        info["ip_local"] = s.getsockname()[0]
        s.close()
    except Exception:
        pass
    return info


# ---------------- ações seguras (executam direto) ----------------
def abrir(alvo: str) -> str:
    """Abre um programa, jogo, site, pasta ou arquivo. Aceita nome de app
    (ex: 'discord', 'steam'), URL, ou caminho completo de arquivo/pasta."""
    alvo = alvo.strip()
    path = os.path.expandvars(os.path.expanduser(alvo))
    if os.path.exists(path):
        os.startfile(path)
        return f"Abri {path}"
    if re.match(r"^(https?://|www\.)", alvo) or re.search(r"\.(com|br|net|org|io)(/|$)", alvo):
        webbrowser.open(alvo if alvo.startswith("http") else "https://" + alvo)
        return f"Abri o site {alvo}"
    if app_launcher:
        res = app_launcher.launch("abrir " + alvo)
        if res:
            return res
    return f"Não encontrei '{alvo}'. Tente procurar_arquivos ou passe o caminho completo."


def ajustar_volume(nivel: int) -> str:
    """Ajusta o volume do Windows para um nível de 0 a 100."""
    if not pyautogui:
        return "Sem controle de volume disponível."
    nivel = max(0, min(100, int(nivel)))
    pyautogui.press("volumedown", presses=50)          # zera (cada tecla = 2%)
    pyautogui.press("volumeup", presses=round(nivel / 2))
    return f"Volume em {nivel}%"


def mudo() -> str:
    """Liga/desliga o mudo do Windows."""
    if pyautogui:
        pyautogui.press("volumemute")
    return "Mudo alternado"


def bloquear_tela() -> str:
    """Bloqueia o Windows (tela de login)."""
    ctypes.windll.user32.LockWorkStation()
    return "Tela bloqueada"


def criar_pasta(caminho: str) -> str:
    """Cria uma pasta. Use caminho completo; '~' é a pasta do usuário e
    '~/Desktop' é a Área de Trabalho."""
    caminho = os.path.expandvars(os.path.expanduser(caminho))
    os.makedirs(caminho, exist_ok=True)
    return f"Pasta criada: {caminho}"


def criar_arquivo_de_texto(caminho: str, conteudo: str) -> str:
    """Cria um arquivo de texto novo com o conteúdo dado. Não sobrescreve
    arquivo existente."""
    caminho = os.path.expandvars(os.path.expanduser(caminho))
    if os.path.exists(caminho):
        return f"Já existe um arquivo em {caminho}; escolha outro nome."
    os.makedirs(os.path.dirname(caminho) or ".", exist_ok=True)
    with open(caminho, "w", encoding="utf-8") as f:
        f.write(conteudo)
    return f"Arquivo criado: {caminho}"


# ---------------- ações perigosas (pedem confirmação) ----------------
def fechar_programa(nome: str) -> str:
    """Fecha (encerra) um programa pelo nome, ex: 'chrome', 'discord'. Pede confirmação."""
    nome_l = nome.lower().replace(".exe", "").strip()
    alvos = []
    if psutil:
        for p in psutil.process_iter(["name"]):
            n = (p.info["name"] or "").lower()
            if nome_l and nome_l in n.replace(".exe", ""):
                alvos.append(p)
    if not alvos:
        return f"Nenhum programa aberto com o nome '{nome}'."
    nomes = sorted({p.info["name"] for p in alvos})

    def run():
        for p in alvos:
            try:
                p.terminate()
            except Exception:
                pass
        return f"Fechei {', '.join(nomes)}, senhor."
    return _ask_confirmation(f"fechar {', '.join(nomes)}", run)


def energia(acao: str) -> str:
    """Desliga, reinicia, suspende ou hiberna o PC. acao: 'desligar',
    'reiniciar', 'suspender' ou 'hibernar'. Pede confirmação."""
    a = acao.lower()
    cmds = {
        "desligar": ["shutdown", "/s", "/t", "5"],
        "reiniciar": ["shutdown", "/r", "/t", "5"],
        "hibernar": ["shutdown", "/h"],
        "suspender": ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
    }
    key = next((k for k in cmds if k[:5] in a), None)
    if not key:
        return "Ação inválida. Use desligar, reiniciar, suspender ou hibernar."
    return _ask_confirmation(f"{key} o computador",
                             lambda: (subprocess.Popen(cmds[key], creationflags=_NO_WINDOW),
                                      f"Ok, vou {key} o computador.")[1])


def mover_para_lixeira(caminho: str) -> str:
    """Manda um arquivo ou pasta pra Lixeira (dá pra recuperar). Pede confirmação."""
    caminho = os.path.expandvars(os.path.expanduser(caminho))
    if not os.path.exists(caminho):
        return f"Não existe: {caminho}"

    def run():
        ps = f"Add-Type -AssemblyName Microsoft.VisualBasic; " \
             f"[Microsoft.VisualBasic.FileIO.FileSystem]::{'DeleteDirectory' if os.path.isdir(caminho) else 'DeleteFile'}(" \
             f"'{caminho.replace(chr(39), chr(39) * 2)}', 'OnlyErrorDialogs', 'SendToRecycleBin')"
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], creationflags=_NO_WINDOW, timeout=30)
        return f"Mandei {os.path.basename(caminho)} pra Lixeira."
    return _ask_confirmation(f"mandar {caminho} para a Lixeira", run)


def executar_powershell(comando: str) -> str:
    """Executa um comando do PowerShell no PC e devolve a saída. Use só
    quando nenhuma outra ferramenta resolver. Pede confirmação."""
    def run():
        r = subprocess.run(["powershell", "-NoProfile", "-Command", comando],
                           capture_output=True, text=True, timeout=60, creationflags=_NO_WINDOW)
        out = (r.stdout or r.stderr or "").strip()
        print(f"[PC] PowerShell> {comando}\n{out[:2000]}")
        if not out:
            return "Comando executado, senhor."
        return "Comando executado. Saída: " + out[:300]
    return _ask_confirmation(f"rodar no PowerShell: {comando}", run)


TOOLS = [
    status_do_pc, processos_que_mais_consomem, procurar_arquivos, listar_pasta,
    informacoes_do_sistema, abrir, ajustar_volume, mudo, bloquear_tela,
    criar_pasta, criar_arquivo_de_texto,
    fechar_programa, energia, mover_para_lixeira, executar_powershell,
]

AGENT_PROMPT = f"""

Você TEM acesso ao computador do usuário (Windows) através das ferramentas
disponíveis. Quando ele pedir algo sobre o PC (status, temperatura, arquivos,
programas, volume, energia, comandos), USE as ferramentas em vez de dizer que
não consegue. A pasta do usuário é {HOME} (Área de Trabalho: {os.path.join(HOME, 'Desktop')},
Documentos: {os.path.join(HOME, 'Documents')}, Downloads: {os.path.join(HOME, 'Downloads')}).
Se uma ferramenta responder "AGUARDANDO CONFIRMAÇÃO", NÃO diga que fez: explique
em uma frase o que vai acontecer e peça pra ele dizer "confirma".
NUNCA diga que fez ou que vai fazer algo no PC sem ANTES chamar a ferramenta
correspondente nesta mesma resposta; relate só o que a ferramenta devolveu
(se ela disser que não achou o programa/arquivo, diga isso).
Ao relatar números (temperaturas, porcentagens), arredonde e fale natural."""
