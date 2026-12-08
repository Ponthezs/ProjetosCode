"""
Cérebro conversacional do Jarvis.

Antes, essa classe só tinha um punhado de listas fixas de frases
(random.choice sobre respostas prontas) — por isso toda conversa fora dos
comandos básicos (abrir app, hora, clima...) parecia sempre igual e
"padronizada". Esse módulo agora conecta o Jarvis a um modelo de linguagem
de verdade (Gemini, do Google) que:

  1. Responde de forma natural e variada em português do Brasil, sem
     repetir sempre as mesmas frases.
  2. Tem acesso a busca no Google em tempo real (Grounding with Google
     Search) — ou seja, para perguntas sobre fatos atuais, notícias,
     preços, previsão do tempo fora do comando de clima, eventos recentes
     etc., ele de fato pesquisa na internet antes de responder, em vez de
     "chutar" com o conhecimento antigo do modelo.
  3. Lembra o que foi dito antes na mesma conversa (histórico), em vez de
     tratar cada frase isolada.

Os comandos determinísticos (abrir/fechar app, ver hora, ver clima...)
continuam sendo tratados por casamento de palavras-chave direto em
Jarvis.py, ANTES de chegar aqui — de propósito: pra esses comandos você
quer 100% de previsibilidade (não quer que uma IA "decida" abrir o programa
errado), então eles não passam pelo Gemini. Esta classe só entra em cena
pra conversa livre e perguntas abertas, que é exatamente onde a versão
antiga ficava "robótica".

Nota técnica: hoje (API estável do Gemini, fora de preview) não é possível
combinar a ferramenta de busca do Google com function calling customizado
na mesma chamada — essa combinação só existe em preview pra modelos
Gemini 3 via uma API nova (Interactions API, ainda em beta e fora da cota
grátis). Por isso o Jarvis não pede pro Gemini "abrir o Spotify" via
function calling: a arquitetura atual (comandos determinísticos + Gemini
só pra conversa/pesquisa) é o jeito estável e 100% gratuito de ter as duas
coisas sem brigarem entre si.

------------------------------------------------------------------------
CONFIGURAÇÃO (gemini_config.json na raiz do projeto):
{
  "enabled": true,
  "api_key_env": "GEMINI_API_KEY",
  "model": "gemini-2.5-flash",
  "use_google_search": true,
  "max_history_turns": 8,
  "max_output_tokens": 500,
  "temperature": 0.9,
  "user_name": "Senhor",
  "persona": ""
}

Como ativar:
  1. pip install google-genai   (já incluso no requirements.txt)
  2. Crie uma chave grátis em https://aistudio.google.com/apikey
     (conta Google normal, sem cartão de crédito)
  3. Defina a variável de ambiente GEMINI_API_KEY com essa chave
     (Windows: Configurações > Variáveis de Ambiente, ou
     `setx GEMINI_API_KEY "sua-chave-aqui"` num PowerShell e reabra o
     terminal/o Jarvis depois)
  4. Pronto — sem a chave configurada, o Jarvis cai automaticamente de
     volta nas respostas fixas de antes (nada quebra).

Sobre custo: no modelo "gemini-2.5-flash", a busca do Google é GRÁTIS até
500 pesquisas fundamentadas por dia (cota compartilhada com o
gemini-2.5-flash-lite) — mais que suficiente para uso pessoal. As
conversas sem busca também entram na cota grátis generosa de tokens do
Google AI Studio. Se um dia a Google mudar esses limites, vale checar
https://ai.google.dev/pricing.

Para personalizar como o Jarvis "fala" (personalidade, nível de humor,
tamanho das respostas), edite o campo "persona" no gemini_config.json com
seu próprio texto, ou deixe em branco para usar a personalidade padrão
definida em DEFAULT_PERSONA abaixo.
"""

import os
import json
import random

try:
    from google import genai
    from google.genai import types as genai_types
except ImportError:
    genai = None
    genai_types = None


_DEFAULT_CONFIG = {
    "enabled": True,
    "api_key_env": "GEMINI_API_KEY",
    "model": "gemini-2.5-flash",
    "use_google_search": True,
    "max_history_turns": 8,
    "max_output_tokens": 500,
    "temperature": 0.9,
    "user_name": "Senhor",
    "persona": "",
}

DEFAULT_PERSONA = """Você é o J.A.R.V.I.S, o assistente pessoal de {user_name}. Você conversa em português do Brasil, de um jeito natural, caloroso e direto — como um assistente de verdade, nunca como um robô lendo roteiro decorado. Varie como você começa as frases e tenha uma personalidade leve, com bom humor na medida certa, mas sempre útil e objetivo.

Sua resposta vai ser convertida em voz (texto-pra-fala), então escreva só texto corrido, como se estivesse falando: nunca use listas, marcadores, markdown, emojis, títulos ou qualquer formatação. Prefira respostas curtas a médias — normalmente de uma a quatro frases — e só se estenda mais se o assunto exigir ou se {user_name} pedir mais detalhes.

Você tem acesso a busca no Google em tempo real. Use essa busca sempre que a pergunta envolver fatos atuais, notícias, preços, eventos recentes, dados específicos (datas, números, nomes, lugares) ou qualquer coisa que você não tenha certeza absoluta — nunca invente ou "chute" informação que pode estar errada. Se mesmo pesquisando você não encontrar uma resposta confiável, diga isso com naturalidade em vez de inventar.

Lembre-se do que já foi dito nesta conversa e mantenha a continuidade, sem se repetir com as mesmas frases de sempre."""


class ConversationalBrain:
    """Cérebro de conversa livre do Jarvis: Gemini + busca no Google,
    com memória da conversa e fallback automático para respostas fixas
    caso a API não esteja disponível/configurada."""

    def __init__(self, config_path="gemini_config.json"):
        self.config_path = config_path
        self.config = dict(_DEFAULT_CONFIG)
        self._load_config()

        self.user_name = self.config.get("user_name", "Senhor")
        self._history = []  # lista de {"role": "user"|"model", "text": str}

        self._client = None
        self._init_client()

    # ---------------- Configuração ----------------

    def _load_config(self):
        if os.path.exists(self.config_path):
            try:
                with open(self.config_path, "r", encoding="utf-8") as f:
                    user_cfg = json.load(f)
                self.config.update(user_cfg)
            except Exception as e:
                print("Aviso ao carregar gemini_config.json:", e)

    def reload_config(self):
        self._load_config()
        self.user_name = self.config.get("user_name", "Senhor")
        self._init_client()

    def _init_client(self):
        self._client = None
        if not genai:
            return
        api_key = os.environ.get(self.config.get("api_key_env", "GEMINI_API_KEY"))
        if not api_key:
            return
        try:
            self._client = genai.Client(api_key=api_key)
        except Exception as e:
            print("Aviso ao iniciar cliente Gemini:", e)

    def is_available(self):
        return bool(self._client) and self.config.get("enabled", True)

    # ---------------- Gemini + busca no Google ----------------

    def _ask_gemini(self, text):
        persona = self.config.get("persona") or DEFAULT_PERSONA.format(user_name=self.user_name)

        contents = [
            {"role": turn["role"], "parts": [{"text": turn["text"]}]}
            for turn in self._history
        ]
        contents.append({"role": "user", "parts": [{"text": text}]})

        tools = None
        if self.config.get("use_google_search", True):
            tools = [genai_types.Tool(google_search=genai_types.GoogleSearch())]

        gen_config = genai_types.GenerateContentConfig(
            system_instruction=persona,
            tools=tools,
            temperature=self.config.get("temperature", 0.9),
            max_output_tokens=self.config.get("max_output_tokens", 500),
        )

        response = self._client.models.generate_content(
            model=self.config.get("model", "gemini-2.5-flash"),
            contents=contents,
            config=gen_config,
        )

        reply_text = (getattr(response, "text", None) or "").strip()
        if not reply_text:
            return None

        self._log_sources(response)

        self._history.append({"role": "user", "text": text})
        self._history.append({"role": "model", "text": reply_text})
        max_turns = max(1, int(self.config.get("max_history_turns", 8))) * 2
        if len(self._history) > max_turns:
            self._history = self._history[-max_turns:]

        return reply_text

    def _log_sources(self, response):
        """Só imprime no console (não é falado) quais sites o Gemini
        consultou — útil pra você confirmar que a busca está funcionando."""
        try:
            candidate = response.candidates[0]
            grounding = getattr(candidate, "grounding_metadata", None)
            chunks = getattr(grounding, "grounding_chunks", None) if grounding else None
            if chunks:
                fontes = [c.web.uri for c in chunks if getattr(c, "web", None) and c.web.uri]
                if fontes:
                    print("[Jarvis Brain] Pesquisou em:", ", ".join(fontes[:3]))
        except Exception:
            pass

    # ---------------- API pública ----------------

    def get_response(self, text, intent="unknown"):
        text_clean = (text or "").strip()
        if not text_clean:
            return "Não entendi o que você disse."

        if self.is_available():
            try:
                reply = self._ask_gemini(text_clean)
                if reply:
                    return reply
            except Exception as e:
                print("Aviso no Gemini, usando resposta padrão:", e)

        return self._fallback_canned(text_clean)

    # ---------------- Fallback (comportamento original, sem IA) ----------------

    def _fallback_canned(self, text):
        t = text.lower().strip()

        if any(phrase in t for phrase in ['fazendo', 'que esta fazendo', 'que voce esta fazendo', 'que voce ta fazendo', 'ta fazendo o que']):
            respostas_fazendo = [
                "Estou aqui monitorando seus sistemas e totalmente à sua disposição! O que vamos fazer agora?",
                "Estou processando dados, de olho nos seus recursos e pronto para conversar com você.",
                "Estou por aqui, ajustando meus circuitos e aguardando seus comandos."
            ]
            return random.choice(respostas_fazendo)

        if any(w in t for w in ['olá', 'ola', 'oi', 'hey', 'bom dia', 'boa tarde', 'boa noite', 'jarvis']):
            if 'bom dia' in t:
                return "Bom dia! Como posso ajudar você hoje?"
            elif 'boa tarde' in t:
                return "Boa tarde! Tudo pronto por aqui."
            elif 'boa noite' in t:
                return "Boa noite! Em que posso ajudar você?"
            else:
                saudacoes = [
                    "Olá! Como posso ajudar?",
                    "Oi! Estou à sua disposição.",
                    "Sistemas online e prontos para você!"
                ]
                return random.choice(saudacoes)

        if any(w in t for w in ['tudo bem', 'como vai', 'como você está', 'como esta', 'beleza']):
            respostas = [
                "Estou ótimo, 100% operacional! E você, como está?",
                "Tudo perfeito por aqui, pronto para ajudá-lo!",
                "Excelente! Como posso tornar seu dia mais prático?"
            ]
            return random.choice(respostas)

        if any(w in t for w in ['quem é você', 'quem e voce', 'qual seu nome', 'o que você é']):
            return "Eu sou o J.A.R.V.I.S, seu assistente virtual inteligente."

        if any(w in t for w in ['o que você faz', 'o que voce faz', 'ajuda', 'comandos', 'capacidades']):
            return "Posso te dizer as horas, a data, a previsão do tempo, abrir sites como Google, YouTube e Spotify, além de monitorar o uso da sua CPU e RAM."

        if any(w in t for w in ['obrigado', 'valeu', 'muito obrigado', 'tks', 'thanks']):
            agradecimentos = [
                "Por nada! Sempre que precisar.",
                "Disponha!",
                "É um prazer ajudar!"
            ]
            return random.choice(agradecimentos)

        if any(w in t for w in ['piada', 'conte uma piada', 'engraçado']):
            piadas = [
                "Por que o computador foi ao médico? Porque estava com um vírus!",
                "Existem 10 tipos de pessoas no mundo: as que entendem binário e as que não entendem.",
                "Qual é o café favorito dos programadores? O Java!"
            ]
            return random.choice(piadas)

        respostas_diretas = [
            "Entendi perfeitamente. O que mais você precisa? (dica: configure o GEMINI_API_KEY pra eu conseguir pesquisar e responder isso de verdade)",
            "Certo, estou acompanhando você. Sem a busca do Gemini configurada ainda não consigo pesquisar isso.",
            "Compreendido! Configure a chave do Gemini (ver core/brain.py) pra eu responder perguntas assim pesquisando na internet."
        ]
        return random.choice(respostas_diretas)
