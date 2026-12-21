"""
Boletim da manhã (usado nas boas-vindas das palmas 👏👏):
notícias de tecnologia + bolsa de valores, num texto curto pra ser FALADO.

Fontes (grátis, sem API key):
  - Notícias: RSS do Google Notícias, seção Tecnologia (pt-BR).
  - Cotações: Yahoo Finance (Ibovespa, dólar, S&P 500, Nasdaq, Bitcoin).
O Gemini (core/brain.py) escolhe as manchetes que são mesmo de tecnologia
(o feed mistura celebridade/"capinha de celular") e escreve o boletim.
Sem Gemini, monta um texto simples com as duas primeiras manchetes.

Ajuste os ativos em MARKETS abaixo (símbolos do Yahoo Finance, ex: "PETR4.SA").
"""

import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

import requests

_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                     "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"}

TECH_RSS = "https://news.google.com/rss/headlines/section/topic/TECHNOLOGY"

# (símbolo no Yahoo Finance, nome falado, unidade)
MARKETS = [
    ("^BVSP", "Ibovespa", "pontos"),
    ("BRL=X", "Dólar", "reais"),
    ("^GSPC", "S&P 500", "pontos"),
    ("^IXIC", "Nasdaq", "pontos"),
    ("BTC-USD", "Bitcoin", "dólares"),
]

_cache = {"at": 0.0, "data": None}


def fetch_tech_headlines(limit=15):
    r = requests.get(TECH_RSS, params={"hl": "pt-BR", "gl": "BR", "ceid": "BR:pt-419"},
                     headers=_UA, timeout=8)
    r.raise_for_status()
    out = []
    for item in ET.fromstring(r.content).findall(".//item")[:limit]:
        title = (item.findtext("title") or "").strip()
        if title:
            out.append(title)
    return out


def fetch_quote(symbol):
    r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
                     params={"range": "1d", "interval": "1d"}, headers=_UA, timeout=8)
    r.raise_for_status()
    meta = r.json()["chart"]["result"][0]["meta"]
    price = float(meta["regularMarketPrice"])
    prev = meta.get("chartPreviousClose") or meta.get("previousClose")
    change = (price / float(prev) - 1) * 100 if prev else 0.0
    return price, change


def fetch_all():
    """Busca notícias e cotações em paralelo (~1 s). Cache de 10 min."""
    if _cache["data"] and time.time() - _cache["at"] < 600:
        return _cache["data"]
    with ThreadPoolExecutor(max_workers=len(MARKETS) + 1) as ex:
        news_f = ex.submit(fetch_tech_headlines)
        quote_fs = {name: (ex.submit(fetch_quote, sym), unit) for sym, name, unit in MARKETS}
        try:
            news = news_f.result()
        except Exception as e:
            print("Aviso ao buscar notícias:", e)
            news = []
        quotes = []
        for name, (f, unit) in quote_fs.items():
            try:
                price, change = f.result()
                quotes.append({"name": name, "price": price, "change": change, "unit": unit})
            except Exception as e:
                print(f"Aviso ao buscar cotação de {name}:", e)
    data = {"news": news, "quotes": quotes}
    _cache.update(at=time.time(), data=data)
    return data


def _fmt_br(value, decimals):
    s = f"{value:,.{decimals}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def _market_lines(quotes):
    lines = []
    for q in quotes:
        decimals = 2 if q["name"] == "Dólar" else 0
        lines.append(f"{q['name']}: {_fmt_br(q['price'], decimals)} {q['unit']} ({q['change']:+.2f}% no dia)")
    return lines


def _simple_text(data):
    parts = []
    if data["news"]:
        heads = [h.rsplit(" - ", 1)[0] for h in data["news"][:2]]
        parts.append("Nas notícias de tecnologia: " + "; ".join(heads) + ".")
    for q in data["quotes"]:
        if q["name"] in ("Ibovespa", "Dólar"):
            direction = "sobe" if q["change"] >= 0 else "cai"
            decimals = 2 if q["name"] == "Dólar" else 0
            parts.append(f"O {q['name']} {direction} {_fmt_br(abs(q['change']), 2)} por cento, "
                         f"a {_fmt_br(q['price'], decimals)} {q['unit']}.")
    return " ".join(parts)


def build_briefing(brain=None):
    """Texto falado com notícias de tecnologia + bolsa. "" se não conseguir nada."""
    data = fetch_all()
    if not data["news"] and not data["quotes"]:
        return ""
    if brain is not None and brain.is_available():
        try:
            text = brain.write_briefing(data["news"], _market_lines(data["quotes"]))
            if text:
                return text
        except Exception as e:
            print("Aviso ao escrever boletim com Gemini:", e)
    return _simple_text(data)
