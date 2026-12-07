"""
Bot de Bloons TD 6 — executa um plano de jogo (JSON) lendo a tela.

Uso:
    python bot.py planos/monkey_meadow_easy.json             # joga 1 partida
    python bot.py planos/monkey_meadow_easy.json --vezes 10  # joga 10 seguidas (recomeça sozinho)
    python bot.py planos/monkey_meadow_easy.json --infinito  # joga até você apertar F10
    python bot.py planos/monkey_meadow_easy.json --mostrar   # só passa o mouse nas posições (teste)

Atalhos durante a execução:
    F9  = pausar / continuar
    F10 = parar
    (ou jogue o mouse no canto superior esquerdo da tela)

O bot NUNCA aperta ESC (no BTD6 o ESC abre o menu de pausa).
Para cancelar/fechar ele usa o botão direito do mouse.
"""
import argparse
import json
import os
import sys
import time

import cv2
import keyboard
import pydirectinput as di

from tela import Tela

di.FAILSAFE = True
di.PAUSE = 0.03

PASTA = os.path.dirname(os.path.abspath(__file__))
PASTA_MODELOS = os.path.join(PASTA, "modelos")


class Parar(Exception):
    pass


def carregar_modelo(nome):
    caminho = os.path.join(PASTA_MODELOS, nome)
    if os.path.isfile(caminho):
        return cv2.imread(caminho)
    return None


class Bot:
    def __init__(self, config, plano):
        self.cfg = config
        self.plano = plano
        self.tela = Tela(config)
        self.t = config["tempos"]
        self.teclas = config["teclas"]
        self.ponto_livre = config.get("ponto_livre", [960, 1060])
        self.torres = {}
        self.pausado = False
        self.parar = False

        # modelos de imagem gravados no calibrar.py
        self.modelo_pausa = carregar_modelo("pausa.png")
        self.sequencia = []
        seq_arq = os.path.join(PASTA_MODELOS, "nova_partida.json")
        if os.path.isfile(seq_arq):
            with open(seq_arq, encoding="utf-8") as f:
                for passo in json.load(f):
                    passo["img"] = carregar_modelo(passo["arquivo"])
                    self.sequencia.append(passo)

        keyboard.add_hotkey("f9", self._alternar_pausa)
        keyboard.add_hotkey("f10", self._pedir_parada)

    # ---------- controle ----------
    def _alternar_pausa(self):
        self.pausado = not self.pausado
        print(">> PAUSADO (F9 para continuar)" if self.pausado else ">> continuando")

    def _pedir_parada(self):
        self.parar = True
        print(">> parando...")

    def checar(self):
        if self.parar:
            raise Parar()
        while self.pausado:
            time.sleep(0.2)
            if self.parar:
                raise Parar()

    def dormir(self, s):
        fim = time.time() + s
        while time.time() < fim:
            self.checar()
            time.sleep(0.05)

    def vigiar(self):
        """Se o menu de pausa do jogo estiver aberto, fecha clicando no botão de continuar."""
        if self.modelo_pausa is None:
            return
        pos = self.tela.achar(self.modelo_pausa)
        if pos:
            print("   [!] menu de pausa aberto — fechando")
            di.moveTo(*pos)
            self.dormir(0.1)
            di.click()
            self.dormir(0.6)

    # ---------- ações básicas ----------
    def mover(self, pos):
        x, y = self.tela.para_tela(*pos)
        di.moveTo(x, y)

    def clicar(self, pos):
        self.mover(pos)
        self.dormir(0.08)
        di.click()

    def cancelar(self):
        """Botão direito: solta a torre da mão / fecha o painel. Não abre a pausa."""
        di.rightClick()
        self.dormir(0.1)

    def tirar_mouse(self):
        self.mover(self.ponto_livre)

    def tecla(self, nome):
        di.press(nome)

    def ler_dinheiro(self):
        self.vigiar()
        return self.tela.dinheiro()

    # ---------- colocar torre ----------
    def colocar(self, p):
        tipo, pos, tid = p["torre"], p["pos"], p["id"]
        hot = self.teclas["torres"][tipo]
        custo = p.get("custo", 0)

        for tentativa in range(self.t["max_tentativas"]):
            self.checar()
            antes = self.ler_dinheiro()
            if antes is None or antes < custo:
                if tentativa % 10 == 0:
                    print(f"   esperando dinheiro para {tid} (tenho {antes}, preciso {custo})")
                self.dormir(1.0)
                continue

            self.tirar_mouse()
            self.dormir(0.1)
            area_antes = self.tela.area_em_volta(pos)

            # pega a torre, mexe o mouse até o ponto e clica
            self.mover(pos)
            self.dormir(0.12)
            self.tecla(hot)
            self.dormir(0.15)
            x, y = self.tela.para_tela(*pos)
            di.moveTo(x + 3, y + 3)   # "chacoalha" pra o jogo atualizar a sombra da torre
            self.dormir(0.05)
            di.moveTo(x, y)
            self.dormir(0.1)
            di.click()
            self.dormir(0.2)

            self.tirar_mouse()
            self.dormir(self.t["espera_apos_compra"])
            area_depois = self.tela.area_em_volta(pos)
            depois = self.ler_dinheiro()

            caiu_dinheiro = antes is not None and depois is not None and depois < antes - 5
            mudou_tela = self.tela.diferenca(area_antes, area_depois) > 12

            if caiu_dinheiro or mudou_tela:
                print(f"   ok: {tipo} colocado ({tid})  ${antes} -> ${depois}")
                self.torres[tid] = {"tipo": tipo, "pos": pos}
                return True

            # não colocou: solta a torre da mão (botão direito) e tenta de novo
            self.cancelar()
            if tentativa % 5 == 0:
                print(f"   não consegui colocar {tid} ainda (dinheiro ${antes}); tentando de novo...")
            self.dormir(1.0)

        print(f"   [falhou] desisti de colocar {tid}. A posição {pos} está livre e perto da pista?")
        return False

    # ---------- upgrade ----------
    def upgrade(self, p):
        torre = self.torres.get(p["id"])
        if not torre:
            print(f"   [pulando] torre '{p['id']}' não foi colocada")
            return
        caminho = p["caminho"]
        tecla_up = self.teclas["upgrade"][caminho - 1]
        custo = p.get("custo", 0)

        for n in range(p.get("vezes", 1)):
            feito = False
            for tentativa in range(self.t["max_tentativas"]):
                self.checar()
                antes = self.ler_dinheiro()
                if antes is None or antes < custo:
                    self.dormir(1.0)
                    continue
                self.clicar(torre["pos"])        # abre o painel da torre
                self.dormir(0.2)
                self.tecla(tecla_up)
                self.dormir(0.2)
                self.cancelar()                  # fecha o painel (botão direito)
                self.tirar_mouse()
                self.dormir(self.t["espera_apos_compra"])
                depois = self.ler_dinheiro()
                if antes is not None and depois is not None and depois < antes - 5:
                    print(f"   ok: upgrade {p['id']} caminho {caminho} #{n + 1}  ${antes} -> ${depois}")
                    feito = True
                    break
                if tentativa % 10 == 0:
                    print(f"   esperando dinheiro p/ upgrade {p['id']} caminho {caminho} (tenho ${antes})")
                self.dormir(1.5)
            if not feito:
                print(f"   [falhou] upgrade {p['id']} caminho {caminho}")
                return

    def vender(self, p):
        torre = self.torres.pop(p["id"], None)
        if not torre:
            return
        self.clicar(torre["pos"])
        self.dormir(0.2)
        self.tecla(self.teclas["vender"])
        self.tirar_mouse()
        print(f"   vendida: {p['id']}")

    # ---------- rodadas ----------
    def iniciar(self, p):
        self.tirar_mouse()
        self.tecla(self.teclas["play"])
        if p.get("acelerar", True):
            self.dormir(0.5)
            self.tecla(self.teclas["play"])
        print("   rodada iniciada")

    def esperar_rodada(self, p):
        alvo = p["rodada"]
        print(f"   esperando a rodada {alvo}...")
        while True:
            self.checar()
            self.vigiar()
            atual, _ = self.tela.rodada()
            if atual is not None and atual >= alvo:
                return
            self.dormir(1.0)

    def esperar(self, p):
        self.dormir(p["segundos"])

    def esperar_fim(self):
        """Espera a partida acabar. Se a sequência de nova partida foi gravada,
        usa o 1º botão dela (ex.: botão da tela de vitória) pra saber que acabou."""
        final = self.plano.get("rodada_final")
        print(f"   plano concluído; esperando o fim da partida (rodada {final})...")
        primeiro = self.sequencia[0]["img"] if self.sequencia else None
        while True:
            self.checar()
            self.vigiar()
            if primeiro is not None and self.tela.achar(primeiro):
                print(">> partida terminou")
                return
            atual, total = self.tela.rodada()
            final = final or total
            if primeiro is None and atual and final and atual >= final:
                self.dormir(30)
                print(">> partida terminou (pela rodada)")
                return
            self.dormir(2.0)

    def nova_partida(self):
        if not self.sequencia:
            print("Sem sequência de nova partida gravada (rode 'python calibrar.py' e use F6).")
            print("Abra o mapa manualmente. Próxima partida em 30 s (F9 pausa).")
            self.dormir(30)
            return
        print(">> iniciando nova partida...")
        for i, passo in enumerate(self.sequencia, 1):
            achou = None
            for _ in range(60):            # até ~60 s esperando o botão aparecer
                self.checar()
                achou = self.tela.achar(passo["img"])
                if achou:
                    break
                self.dormir(1.0)
            if achou:
                di.moveTo(*achou)
            else:
                print(f"   botão {i} não apareceu; clicando na posição gravada")
                self.mover(passo["pos"])
            self.dormir(0.15)
            di.click()
            self.dormir(passo.get("espera", 1.5))
        self.dormir(3.0)  # tempo do mapa carregar

    # ---------- execução ----------
    ACOES = {
        "colocar": colocar,
        "upgrade": upgrade,
        "vender": vender,
        "iniciar": iniciar,
        "esperar_rodada": esperar_rodada,
        "esperar": esperar,
    }

    def jogar(self):
        self.torres.clear()
        total = len(self.plano["passos"])
        for i, p in enumerate(self.plano["passos"], 1):
            self.checar()
            print(f"[{i}/{total}] {p['acao']} {p.get('id', '')}")
            self.ACOES[p["acao"]](self, p)
            self.dormir(self.t["entre_acoes"])
        self.esperar_fim()

    def mostrar(self):
        print("Modo teste: o mouse vai passar em cada posição (nada é clicado).")
        for p in self.plano["passos"]:
            if "pos" in p:
                print(f"  {p['id']} ({p['torre']}) em {p['pos']}")
                self.mover(p["pos"])
                self.dormir(1.2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("plano")
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--mostrar", action="store_true")
    ap.add_argument("--vezes", type=int, default=1)
    ap.add_argument("--infinito", action="store_true")
    a = ap.parse_args()

    with open(a.config, encoding="utf-8") as f:
        config = json.load(f)
    with open(a.plano, encoding="utf-8") as f:
        plano = json.load(f)

    bot = Bot(config, plano)
    print(f"Plano: {plano['nome']}")
    print(f"Pausa automática: {'ON' if bot.modelo_pausa is not None else 'OFF (grave com F5 no calibrar)'}")
    print(f"Nova partida automática: {'ON' if bot.sequencia else 'OFF (grave com F6 no calibrar)'}")
    print("Deixe o BTD6 aberto NO MAPA, antes da rodada 1. Começando em 5 segundos...")
    print("F9 = pausar | F10 = parar")
    try:
        time.sleep(5)
        if a.mostrar:
            bot.mostrar()
            return
        n = 0
        while a.infinito or n < a.vezes:
            n += 1
            print(f"\n=== Partida {n}{'' if a.infinito else '/' + str(a.vezes)} ===")
            bot.jogar()
            if a.infinito or n < a.vezes:
                bot.nova_partida()
    except Parar:
        print("Bot parado.")
    except di.FailSafeException:
        print("Bot parado (mouse no canto da tela).")


if __name__ == "__main__":
    sys.exit(main())
