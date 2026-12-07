"""
Ferramenta de calibração. Deixe o BTD6 aberto e use:

    F8  = grava a posição do mouse (coordenada base 1920x1080) em pontos.txt
    F7  = testa o OCR: mostra dinheiro e rodada lidos e salva imagens debug_*.png
    F6  = grava um BOTÃO da sequência de "nova partida" (na ordem em que você clicaria)
    F5  = grava o botão de CONTINUAR do menu de pausa (pro bot fechar a pausa sozinho)
    F4  = apaga a sequência de nova partida (pra gravar de novo)
    F10 = sair

Sequência de nova partida (F6): termine uma partida (ou pare na tela de vitória) e,
em cada tela, ponha o mouse em cima do botão e aperte F6 ANTES de clicar nele.
Exemplo: botão da vitória -> Play/Jogar -> mapa Monkey Meadow -> Easy -> Standard -> (OK, se aparecer).
"""
import json
import os
import time

import keyboard
import pyautogui

from tela import Tela

PASTA = os.path.dirname(os.path.abspath(__file__))
PASTA_MODELOS = os.path.join(PASTA, "modelos")
SEQ_ARQ = os.path.join(PASTA_MODELOS, "nova_partida.json")
os.makedirs(PASTA_MODELOS, exist_ok=True)

with open(os.path.join(PASTA, "config.json"), encoding="utf-8") as f:
    cfg = json.load(f)
tela = Tela(cfg)


def ler_seq():
    if os.path.isfile(SEQ_ARQ):
        with open(SEQ_ARQ, encoding="utf-8") as f:
            return json.load(f)
    return []


def salvar_seq(seq):
    with open(SEQ_ARQ, "w", encoding="utf-8") as f:
        json.dump(seq, f, indent=2, ensure_ascii=False)


contador = [0]


def gravar_ponto():
    x, y = pyautogui.position()
    bx, by = tela.para_base(x, y)
    contador[0] += 1
    linha = f'ponto {contador[0]}: "pos": [{bx}, {by}]'
    print(linha)
    with open(os.path.join(PASTA, "pontos.txt"), "a", encoding="utf-8") as f:
        f.write(linha + "\n")


def testar_ocr():
    d = tela.dinheiro()
    r = tela.rodada()
    tela.salvar_debug()
    print(f"Dinheiro lido: {d} | Rodada lida: {r[0]}/{r[1]}")
    print("  (imagens debug_*.png salvas — se estiverem cortadas, ajuste 'regioes_ocr' no config.json)")


def gravar_botao():
    x, y = pyautogui.position()
    seq = ler_seq()
    n = len(seq) + 1
    arquivo = f"nova_partida_{n}.png"
    tela.salvar_modelo(os.path.join(PASTA_MODELOS, arquivo), x, y)
    seq.append({"arquivo": arquivo, "pos": list(tela.para_base(x, y)), "espera": 1.5})
    salvar_seq(seq)
    print(f"Botão {n} da nova partida gravado ({arquivo}). Agora clique nele e vá pro próximo.")


def gravar_pausa():
    x, y = pyautogui.position()
    tela.salvar_modelo(os.path.join(PASTA_MODELOS, "pausa.png"), x, y)
    print("Botão de continuar do menu de pausa gravado (modelos/pausa.png).")


def apagar_seq():
    for p in ler_seq():
        try:
            os.remove(os.path.join(PASTA_MODELOS, p["arquivo"]))
        except OSError:
            pass
    salvar_seq([])
    print("Sequência de nova partida apagada.")


print(f"Monitor: {tela.mon['width']}x{tela.mon['height']}")
print(f"Sequência de nova partida atual: {len(ler_seq())} botão(ões)")
print("F8 = ponto | F7 = testar OCR | F6 = botão nova partida | F5 = botão da pausa | F4 = apagar sequência | F10 = sair")

keyboard.add_hotkey("f8", gravar_ponto)
keyboard.add_hotkey("f7", testar_ocr)
keyboard.add_hotkey("f6", gravar_botao)
keyboard.add_hotkey("f5", gravar_pausa)
keyboard.add_hotkey("f4", apagar_seq)
keyboard.wait("f10")
print("Saindo.")
time.sleep(0.2)
