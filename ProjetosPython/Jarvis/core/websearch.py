"""
Pesquisa na internet pelo próprio PC e resposta falada.

"pesquisa quem descobriu o Brasil" -> busca no DuckDuckGo (pacote ddgs, sem
API key), entrega os trechos dos resultados pro Gemini resumir em 1-3 frases
faladas. Sem Gemini configurado, lê o trecho do primeiro resultado.

Existe porque a busca do Google *dentro* do Gemini não tem cota no plano
grátis (ver core/brain.py).
"""

import re

try:
    from ddgs import DDGS
except ImportError:
    DDGS = None

_SEARCH_RE = re.compile(
    r"\b(?:pesquis\w*|procur\w*|busc\w*|googl\w*)\s+"
    r"(?:(?:sobre|por|pra mim|para mim|na internet|no google|na web|a[ií])\s+)*(?P<q>.+)",
    re.IGNORECASE,
)


def parse_search_request(text):
    """Devolve o que pesquisar, ou None se o texto não for um pedido de pesquisa."""
    m = _SEARCH_RE.search(text)
    if not m:
        return None
    q = re.sub(r"\s+(?:na internet|no google|na web|pra mim|para mim)\s*$", "", m.group("q"), flags=re.I)
    q = q.strip(" .,!?")
    return q or None


def search(query, max_results=5):
    if DDGS is None:
        raise RuntimeError("pacote ddgs não instalado (pip install ddgs)")
    for region in ("br-pt", "wt-wt"):
        try:
            results = DDGS().text(query, region=region, max_results=max_results)
            if results:
                return results
        except Exception as e:
            last = e
    return []


def answer(query, brain=None):
    """Pesquisa e devolve (texto pra falar, lista de links)."""
    try:
        results = search(query)
    except Exception as e:
        print("Aviso na pesquisa web:", e)
        results = []
    if not results:
        return f"Não encontrei nada sobre {query}, senhor.", []

    links = [r.get("href") for r in results if r.get("href")]
    if brain is not None and brain.is_available():
        try:
            reply = brain.summarize_search(query, results)
            if reply:
                return reply, links
        except Exception as e:
            print("Aviso ao resumir pesquisa com Gemini:", e)

    first = results[0]
    return f"Segundo {first.get('title', 'a internet')}: {first.get('body', '')}", links
