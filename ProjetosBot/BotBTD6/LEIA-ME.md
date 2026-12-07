# Bot de Bloons TD 6

Ele joga sozinho seguindo um **plano** (arquivo JSON em `planos/`). Lê o dinheiro e a rodada da tela com OCR, coloca torres, faz upgrades e confirma cada compra pela queda do dinheiro. Se faltar grana, espera e tenta de novo.

> ⚠️ Automação vai contra os Termos da Ninja Kiwi. Use **só em partidas solo comuns**, nunca em corridas, bosses, odysseys, desafios com ranking ou co-op.

## 1. Instalar (Windows)

1. **Python 3.10+**: [python.org](https://www.python.org/downloads/). Na instalação, marque *"Add Python to PATH"*.
2. **Tesseract OCR**: instalador do UB Mannheim ([github.com/UB-Mannheim/tesseract/wiki](https://github.com/UB-Mannheim/tesseract/wiki)). Deixe o caminho padrão `C:\Program Files\Tesseract-OCR\`. Se instalar em outro lugar, mude `"tesseract"` no `config.json`.
3. Na pasta do bot, abra o terminal e rode:
   ```
   pip install -r requirements.txt
   ```
4. Se os atalhos F9/F10 não responderem, abra o terminal **como administrador**.

## 2. Configurar o jogo

- Tela cheia ou janela sem borda, em resolução **16:9** (1920x1080, 2560x1440, 1366x768...).
- Em *Configurações → Atalhos*, confira se as teclas das torres batem com `config.json` (`teclas.torres`). Upgrades ficam em `,` `.` `/`.
- Recomendado: ligue o **início automático de rodadas** (*Auto Start*).

## 3. Calibrar (só na primeira vez)

Abra o Monkey Meadow e deixe ele parado antes da rodada 1. Depois rode:

```
python calibrar.py
```

| tecla | o que faz |
|---|---|
| **F7** | testa a leitura do dinheiro e da rodada. Se vier `None` ou um número errado, ajuste `regioes_ocr` no `config.json` (as imagens `debug_*.png` mostram o que foi lido) |
| **F8** | grava a posição do mouse em `pontos.txt`. Use pra pegar os `"pos"` das torres e colar no plano |
| **F5** | com o **menu de pausa aberto**, ponha o mouse no botão de continuar e aperte F5. Assim o bot fecha a pausa sozinho se ela abrir |
| **F6** | grava a **sequência de nova partida**. Em cada tela (vitória → Jogar → mapa → Easy → Standard → OK...), ponha o mouse no botão, aperte **F6** e **depois** clique nele |
| **F4** | apaga a sequência pra gravar de novo |
| **F10** | sai |

Pra conferir as posições sem gastar nada:

```
python bot.py planos/monkey_meadow_easy.json --mostrar
```

## 4. Jogar

Com o mapa aberto antes da rodada 1:

```
python bot.py planos/monkey_meadow_easy.json              # 1 partida
python bot.py planos/monkey_meadow_easy.json --vezes 10   # 10 partidas seguidas
python bot.py planos/monkey_meadow_easy.json --infinito   # até apertar F10
```

Você tem 5 segundos pra clicar na janela do jogo.

- **F9**: pausa e continua
- **F10**: para
- Mouse no canto superior esquerdo: parada de emergência

Como o bot funciona:
- Ele **nunca aperta ESC**, porque no BTD6 isso abre a pausa. Pra cancelar ou fechar painéis ele usa o botão direito do mouse.
- Ele confirma que a torre foi colocada de dois jeitos: pela queda do dinheiro ou pela mudança na tela naquele ponto. Se não deu certo, solta a torre e tenta de novo.
- No fim da partida ele espera o 1º botão da sequência (a tela de vitória) aparecer e clica a sequência inteira sozinho.

## 5. Criar planos novos

Cada passo do plano é uma destas ações:

| ação | campos | o que faz |
|---|---|---|
| `colocar` | `torre`, `id`, `pos`, `custo` (opcional) | coloca a torre (`torre` = nome em `teclas.torres`) |
| `upgrade` | `id`, `caminho` (1, 2 ou 3), `vezes` | faz upgrade no caminho de cima, do meio ou de baixo |
| `vender` | `id` | vende a torre |
| `iniciar` | `acelerar` (true/false) | inicia a rodada 1 e liga o acelerado |
| `esperar_rodada` | `rodada` | espera chegar na rodada X |
| `esperar` | `segundos` | espera um tempo |

O `custo` é opcional. Com ele, o bot espera ter esse dinheiro antes de tentar. Sem ele, o bot tenta e confere pela queda do dinheiro.
