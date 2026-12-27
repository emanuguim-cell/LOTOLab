import io, math, random, re, time
from itertools import combinations
from collections import Counter
from datetime import datetime
import requests
import pandas as pd
import streamlit as st

import os
from urllib.parse import quote
ICON = os.path.join(os.path.dirname(__file__), "icon.png")
st.set_page_config(page_title="LotoLab", page_icon=ICON if os.path.exists(ICON) else "🍀", layout="wide")

def modalidade(code, maximo, draw, minimo, max_pick, faixas, lo=1):
    return {"code": code, "max": maximo, "draw": draw, "min": minimo, "max_pick": max_pick, "faixas": faixas, "lo": lo}

CONFIG = {
    "Mega-Sena": modalidade("megasena", 60, 6, 6, 20, [6, 5, 4]),
    "Lotofácil": modalidade("lotofacil", 25, 15, 15, 20, [15, 14, 13, 12, 11]),
    "Quina": modalidade("quina", 80, 5, 5, 15, [5, 4, 3, 2]),
    "Lotomania": modalidade("lotomania", 99, 20, 50, 50, [20, 19, 18, 17, 16, 15, 0], lo=0),
    "Dupla Sena": modalidade("duplasena", 50, 6, 6, 15, [6, 5, 4, 3]),
    "Timemania": modalidade("timemania", 80, 7, 10, 10, [7, 6, 5, 4, 3]),
    "Dia de Sorte": modalidade("diadesorte", 31, 7, 7, 15, [7, 6, 5, 4]),
    "+Milionária": modalidade("maismilionaria", 50, 6, 6, 12, [6, 5, 4, 3, 2]),
}
CAIXA = "https://servicebus2.caixa.gov.br/portaldeloterias/api"
GUIDI = "https://api.guidi.dev.br/loteria"

def request_json(url):
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; LotoLab/1.0)",
        "Accept": "application/json, text/plain, */*",
        "Origin": "https://loterias.caixa.gov.br",
        "Referer": "https://loterias.caixa.gov.br/"
    }
    r = requests.get(url, headers=headers, timeout=18)
    r.raise_for_status()
    return r.json()

def normalize(payload, game):
    cfg = CONFIG[game]
    if isinstance(payload, list):
        # Alguns provedores retornam uma lista diretamente.
        rows = payload
        out = []
        for item in rows:
            parsed = normalize(item, game)
            if parsed: out.append(parsed)
        return out
    if not isinstance(payload, dict):
        return None
    nums = payload.get("listaDezenas") or payload.get("dezenas") or payload.get("numeros") or payload.get("dezenasSorteadas")
    if isinstance(nums, str):
        nums = [x for x in nums.replace(",", " ").split() if x.isdigit()]
    if not nums:
        return None
    try:
        nums = [int(str(x)) for x in nums]
        if game == "Dupla Sena" and len(nums) == 12:
            nums = nums[:6]  # só o 1º sorteio
        nums = sorted(set(nums))
    except Exception:
        return None
    if len(nums) != cfg["draw"] or any(x < cfg["lo"] or x > cfg["max"] for x in nums):
        return None
    number = payload.get("numero") or payload.get("concurso") or payload.get("numeroConcurso")
    date = payload.get("dataApuracao") or payload.get("data") or payload.get("data_sorteio") or ""
    try: number = int(number)
    except Exception: number = None
    return {"concurso": number, "data": str(date), "dezenas": nums,
            "premio": payload.get("valorEstimadoProximoConcurso"),
            "proximo": payload.get("dataProximoConcurso"),
            "acumulou": payload.get("acumulou", payload.get("acumulado"))}

def fetch_one_by_one(game, limit):
    code = CONFIG[game]["code"]
    errors = []
    # Primeiro tenta endpoint atual da Caixa.
    latest = None
    for url in (f"{CAIXA}/{code}", f"{CAIXA}/resultados?modalidade={game.replace(' ', '%20')}"):
        try:
            latest = request_json(url)
            break
        except Exception as e:
            errors.append(str(e))
    latest_row = normalize(latest, game) if latest else None
    if latest_row is None and isinstance(latest, dict):
        # Endpoint resultados pode devolver envelope.
        for key in ("resultado", "resultados", "data", "items"):
            if isinstance(latest.get(key), (dict, list)):
                latest_row = normalize(latest[key], game)
                if latest_row: break
    if latest_row is None:
        try:
            latest = request_json(f"{GUIDI}/{code}/ultimo")
            latest_row = normalize(latest, game)
        except Exception as e:
            errors.append(str(e))
    if latest_row is None or not latest_row.get("concurso"):
        raise RuntimeError("Não foi possível obter o último concurso. " + " | ".join(errors[-2:]))

    rows = [latest_row]
    last = latest_row["concurso"]
    # Busca concursos anteriores individualmente, com fallback de provedor.
    for contest in range(last - 1, max(0, last - limit), -1):
        row = None
        for base in (CAIXA, GUIDI):
            url = f"{base}/{code}/{contest}" if base == CAIXA else f"{base}/{code}/{contest}"
            try:
                payload = request_json(url)
                row = normalize(payload, game)
                if row: break
            except Exception:
                continue
        if row:
            rows.append(row)
        # Pausa curta para não sobrecarregar as fontes.
        time.sleep(0.08)
    return rows, latest_row, errors

BULK = ("https://loteriascaixa-api.herokuapp.com/api", "https://loterias-gutotech.herokuapp.com/api")

@st.cache_data(ttl=600, show_spinner=False)
def fetch_history(game, limit):
    code, errors = CONFIG[game]["code"], []
    for base in BULK:
        try:
            rows = [r for r in normalize(request_json(f"{base}/{code}"), game) if r["concurso"]]
            if not rows:
                raise ValueError("resposta sem concursos")
        except Exception as e:
            errors.append(str(e))
            continue
        by_id = {r["concurso"]: r for r in rows}
        # A Caixa pode estar um concurso à frente da API comunitária.
        try:
            official = normalize(request_json(f"{CAIXA}/{code}"), game)
            if official and official["concurso"]:
                by_id[official["concurso"]] = official
        except Exception:
            pass
        rows = [by_id[c] for c in sorted(by_id, reverse=True)][:limit]
        return rows, rows[0], errors
    # Plano B (lento): Caixa/Guidi, um concurso por vez.
    return fetch_one_by_one(game, min(limit, 100))

COLORS = {"Mega-Sena": "#14784f", "Lotofácil": "#8a1a7c", "Quina": "#27208a", "Lotomania": "#c2590a",
          "Dupla Sena": "#9d1c35", "Timemania": "#2f7d1f", "Dia de Sorte": "#8a6212", "+Milionária": "#1f3a63"}

def balls(nums, color):
    html = "".join(f'<span class="ball">{n:02d}</span>' for n in nums)
    st.markdown(f'<div class="balls" style="--c:{color}">{html}</div>', unsafe_allow_html=True)

def background(color):
    """Fundo com globos numerados e trevos, na cor da loteria."""
    def ball(x, y, r, n):
        return (f'<circle cx="{x}" cy="{y}" r="{r}"/><circle cx="{x}" cy="{y}" r="{r*.55}"/>'
                f'<text x="{x}" y="{y+r*.2}" font-size="{r*.6}" text-anchor="middle" '
                f'font-family="Arial" fill="{color}" stroke="none">{n}</text>')
    def clover(x, y):
        return f'<g fill="{color}" stroke="none">' + "".join(
            f'<circle cx="{x+dx}" cy="{y+dy}" r="9"/>' for dx in (-8, 8) for dy in (-8, 8)) + "</g>"
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="260" height="260" opacity="0.2" '
           f'fill="none" stroke="{color}" stroke-width="3">'
           + ball(50, 55, 34, "07") + ball(185, 130, 42, "23") + ball(70, 205, 26, "13")
           + clover(170, 35) + clover(215, 225) + "</svg>")
    return f'url("data:image/svg+xml,{quote(svg)}")'

def style(color):
    st.markdown(f"""<style>
    .stApp {{background-image:{background(color)},linear-gradient(180deg,{color}40,{color}0d 70%);
      background-size:260px 260px,100% 100%;background-attachment:fixed;}}
    [data-testid="stHeader"] {{background:transparent;}}
    .block-container {{padding-top:3.5rem;}}
    .hero {{background:{color};color:#fff;border-radius:18px;padding:20px 22px;margin-bottom:8px;}}
    .hero b {{font-size:2rem;display:block;}}
    .balls {{display:flex;flex-wrap:wrap;gap:8px;margin:6px 0 12px;}}
    .ball {{width:42px;height:42px;border-radius:50%;display:flex;align-items:center;justify-content:center;
      color:#fff;font-weight:700;background:radial-gradient(circle at 32% 28%,#fff6 0 12%,transparent 45%),var(--c);}}
    .stButton button,.stDownloadButton button {{width:100%;min-height:48px;border-radius:24px;}}
    .stButton button[kind="primary"] {{background:{color};border-color:{color};color:#fff;}}
    </style>""", unsafe_allow_html=True)

def read_games(file, cfg):
    """Lê o CSV baixado em 'Baixar jogos' (colunas D1, D2...)."""
    df = pd.read_csv(file, sep=None, engine="python", encoding="utf-8-sig")
    cols = [c for c in df.columns if re.fullmatch(r"D\d+", str(c))]
    games = []
    for _, row in df[cols].iterrows():
        nums = sorted({int(v) for v in row.dropna()})
        if cfg["min"] <= len(nums) <= cfg["max_pick"] and all(cfg["lo"] <= n <= cfg["max"] for n in nums):
            games.append(nums)
    return games

def check_games(games, drawn, cfg):
    return [(g, sorted(set(g) & set(drawn)), len(set(g) & set(drawn)) in cfg["faixas"]) for g in games]

PRECOS = {"Mega-Sena": 6.0, "Lotofácil": 3.5, "Quina": 3.0, "Lotomania": 3.0,
          "Dupla Sena": 3.0, "Timemania": 3.5, "Dia de Sorte": 2.5, "+Milionária": 6.0}

def compare_strategies(game, rows, n, tests):
    """Gera 1 jogo por concurso usando só os concursos anteriores a ele."""
    cfg = CONFIG[game]
    universe = range(cfg["lo"], cfg["max"] + 1)
    names = ["Equilibrada", "Híbrida", "Histórica", "Atraso", "Aleatória"]
    hits = {k: 0 for k in names}
    for i in range(tests):
        past = [r["dezenas"] for r in rows[i + 1:i + 101]]
        freq = Counter(x for d in past for x in d)
        delay = {x: next((j for j, d in enumerate(past) if x in d), len(past)) for x in universe}
        sums = [sum(d) for d in past]
        odds = [sum(x % 2 for x in d) for d in past]
        for name in names:
            jogo = generate_games(game, n, 1, name, past, freq, delay, sums, odds)[0]
            hits[name] += len(set(jogo) & set(rows[i]["dezenas"]))
    return {k: v / tests for k, v in hits.items()}

ESTRATEGIAS = {
    "Equilibrada": "Prefere jogos com pares e ímpares, baixas e altas e soma bem distribuídos.",
    "Híbrida": "Mistura as dezenas mais sorteadas (65%) com as que estão há mais tempo sem sair (35%).",
    "Histórica": "Dá mais peso às dezenas que mais saíram.",
    "Atraso": "Dá mais peso às dezenas que estão há mais tempo sem sair.",
    "Aleatória": "Sorteia sem pesos, só com o filtro de equilíbrio.",
}

def instructions(game):
    c = CONFIG[game]
    bet = str(c["min"]) if c["min"] == c["max_pick"] else f"de {c['min']} a {c['max_pick']}"
    with st.expander("📖 Como usar"):
        st.markdown(f"""
**Passo a passo**

1. Escolha a loteria no topo da tela.
2. Em **Painel**, toque em **Atualizar resultados da internet**.
3. No menu **>>**, escolha quantidade de jogos, dezenas e estratégia.
4. Em **Jogos**, toque em **Gerar jogos** e baixe o CSV para guardar.
5. Depois do sorteio, atualize os resultados e use **Conferir meus jogos**.

**Outras abas**

- **Chances:** probabilidades, comparação com o histórico e teste das estratégias.
- **Importar:** use se a consulta online falhar (CSV ou XLSX).

**Regras da {game}**

- Números de {c['lo']:02d} a {c['max']:02d}; são sorteados {c['draw']}.
- Este app gera jogos com {bet} dezenas.
- Faixas premiadas: {", ".join(map(str, c['faixas']))} acertos.

**Estratégias**
""")
        for name, text in ESTRATEGIAS.items():
            st.markdown(f"- **{name}:** {text}")
        if game == "Dupla Sena":
            st.caption("O app considera só o 1º sorteio.")
        elif game == "+Milionária":
            st.caption("O app não trata os trevos, que também contam no prêmio.")
        elif game in ("Timemania", "Dia de Sorte"):
            st.caption("O app não trata o time ou o mês da sorte.")
        st.caption("Nenhuma estratégia aumenta a chance de ganhar. Confira resultados e regras na Caixa. Jogue com responsabilidade.")

@st.dialog("Como funciona")
def popup(game, strategy, show_game):
    c = CONFIG[game]
    if show_game:
        st.markdown(f"#### {game}")
        st.write(f"Números de {c['lo']:02d} a {c['max']:02d}, com {c['draw']} sorteados. "
                 f"Faixas premiadas: {', '.join(map(str, c['faixas']))} acertos.")
        st.write("Toque em **Atualizar resultados** e depois em **Gerar jogos**.")
    st.markdown(f"#### Estratégia {strategy}")
    st.write(ESTRATEGIAS[strategy])
    st.caption("Nenhuma estratégia aumenta a chance de ganhar.")
    if st.button("Entendi", type="primary"):
        st.rerun()

def parse_upload(file, game):
    cfg = CONFIG[game]
    if not file.getvalue().startswith(b"PK"):  # .xlsx começa com "PK"
        raw = file.getvalue()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("latin-1")
        lines = [l for l in text.splitlines() if l.strip()]
        sample = "\n".join(lines[:20])
        sep = max((";", "\t", ","), key=sample.count)
        table = [[c.strip(' "') for c in l.split(sep)] for l in lines]
    else:
        table = pd.read_excel(file, header=None, dtype=str).fillna("").values.tolist()

    # Localiza o cabeçalho, se houver.
    head, start = [], 0
    for i, row in enumerate(table[:15]):
        names = [str(c).strip().lower() for c in row]
        if any(re.match(r"(concurso|bola|dezena)", n) for n in names):
            head, start = names, i + 1
            break
    balls_cols = [i for i, n in enumerate(head) if re.fullmatch(r"(bola|dezena|d|n)[\s_]*\d+", n)]
    skip = {i for i, n in enumerate(head) if "concurso" in n or "data" in n}
    id_col = next((i for i, n in enumerate(head) if n.startswith("concurso")), None)

    found = []
    for row in table[start:]:
        cols = balls_cols or [i for i in range(len(row)) if i not in skip]
        vals = []
        for i in cols:
            cell = str(row[i]).strip() if i < len(row) else ""
            if "/" in cell or re.match(r"\d{4}-\d\d-\d\d", cell):
                continue  # data
            for part in re.split(r"[\s;,|-]+", re.sub(r"\.0\b", "", cell)):
                if part.isdigit():
                    vals.append(int(part))
        if not head and len(vals) == cfg["draw"] + 1:
            vals = vals[1:]  # primeira coluna é o número do concurso
        nums = sorted({n for n in vals if cfg["lo"] <= n <= cfg["max"]})
        if len(nums) == cfg["draw"] and len(vals) == cfg["draw"]:
            number = str(row[id_col]).split(".")[0] if id_col is not None and id_col < len(row) else ""
            found.append({"concurso": int(number) if number.isdigit() else None, "data": "", "dezenas": nums})
    if not found:
        raise ValueError(f"Não encontrei linhas com {cfg['draw']} dezenas de 1 a {cfg['max']} para {game}. "
                         f"Confira a loteria escolhida. Primeira linha lida: {table[0] if table else 'arquivo vazio'}")
    if all(r["concurso"] for r in found):
        found.sort(key=lambda r: r["concurso"], reverse=True)
    return found

def stats(rows, game):
    cfg = CONFIG[game]
    draws = [r["dezenas"] for r in rows]
    freq = Counter(n for d in draws for n in d)
    latest = draws[0]
    delay = {}
    for n in range(cfg["lo"], cfg["max"] + 1):
        delay[n] = next((i for i, d in enumerate(draws) if n in d), len(draws))
    pairs = Counter()
    triples = Counter()
    sums, odds, repeats = [], [], []
    for i, d in enumerate(draws):
        pairs.update(combinations(d, 2))
        triples.update(combinations(d, 3))
        sums.append(sum(d))
        odds.append(sum(x % 2 for x in d))
        if i + 1 < len(draws):
            repeats.append(len(set(d) & set(draws[i+1])))
    return freq, delay, pairs, triples, sums, odds, repeats, latest

def choose_weighted(numbers, weights, k):
    pool = list(numbers)
    chosen = []
    for _ in range(k):
        ws = [max(0.01, weights[x]) for x in pool]
        x = random.choices(pool, weights=ws, k=1)[0]
        chosen.append(x); pool.remove(x)
    return sorted(chosen)

def game_score(nums, cfg, freq, delay, avg_sum, avg_odd):
    n = len(nums); half = cfg["max"] / 2
    odd = sum(x % 2 for x in nums)
    low = sum(x <= half for x in nums)
    bucket_count = len({min(4, max(0, x-1)//max(1, cfg["max"]//5)) for x in nums})
    target_odd = avg_odd if avg_odd is not None else n/2
    target_sum = avg_sum if avg_sum is not None else n*(cfg["max"]+1)/2
    return (abs(odd-target_odd)*2.0 + abs(low-n/2)*1.5 +
            abs(sum(nums)-target_sum)/max(1, n*cfg["max"])*4 +
            (5-bucket_count)*1.2 + sum(1 for a,b in zip(nums,nums[1:]) if b-a==1)*0.35)

def generate_games(game, n, qty, strategy, rows, freq, delay, sums, odds):
    cfg = CONFIG[game]
    universe = list(range(cfg["lo"], cfg["max"]+1))
    total_freq = max(1, sum(freq.values()))
    # Suavização: nenhuma dezena recebe peso zero.
    weights_freq = {x: (freq.get(x, 0)+1) / (total_freq+cfg["max"]) for x in universe}
    weights_delay = {x: 1 + min(delay.get(x, 0), 30)/30 for x in universe}
    avg_sum = sum(sums)/len(sums) if sums else None
    avg_odd = sum(odds)/len(odds) if odds else None
    results = []
    for _ in range(qty):
        best, best_score = None, float("inf")
        for _trial in range(900 if n <= 20 else 80):
            if strategy == "Aleatória":
                candidate = sorted(random.sample(universe, n))
            elif strategy == "Histórica":
                candidate = choose_weighted(universe, weights_freq, n)
            elif strategy == "Atraso":
                candidate = choose_weighted(universe, weights_delay, n)
            elif strategy == "Híbrida":
                total_delay = sum(weights_delay.values())
                w = {x: 0.65*weights_freq[x] + 0.35*weights_delay[x]/total_delay for x in universe}
                candidate = choose_weighted(universe, w, n)
            else:
                candidate = sorted(random.sample(universe, n))
            score = game_score(candidate, cfg, freq, delay, avg_sum, avg_odd)
            # Diversifica jogos entre si.
            if results:
                overlap = max(len(set(candidate) & set(old)) for old in results)
                score += max(0, overlap - int(n*0.55))*1.8
            if score < best_score:
                best, best_score = candidate, score
        results.append(best)
    return results

def comb(n, k):
    return math.comb(n, k) if 0 <= k <= n else 0

def tier_probability(total, draw, picks, hits):
    return comb(draw, hits)*comb(total-draw, picks-hits)/comb(total, picks)

game = st.radio("Loteria", list(CONFIG.keys()), horizontal=True, label_visibility="collapsed")
cfg, color = CONFIG[game], COLORS[game]
style(color)
st.markdown(f'<div class="hero"><b>🍀 LotoLab</b>Resultados e jogos da {game}</div>', unsafe_allow_html=True)
instructions(game)

with st.sidebar:
    st.header("Configurações")
    if cfg["min"] < cfg["max_pick"]:
        pick_count = st.slider("Dezenas por jogo", cfg["min"], cfg["max_pick"], cfg["min"], key=f"dez_{game}")
    else:
        pick_count = cfg["min"]
    qty = st.slider("Quantidade de jogos", 1, 30, 5)
    strategy = st.selectbox("Estratégia", ["Equilibrada", "Híbrida", "Histórica", "Atraso", "Aleatória"])
    history_limit = st.selectbox("Histórico para análise", [100, 300, 500, 1000, 2000], index=2)
    st.caption("Quantos concursos recentes entram na análise.")

# Abre o pop-up só quando a loteria ou a estratégia muda.
seen = st.session_state.get("seen")
if seen != (game, strategy):
    st.session_state.seen = (game, strategy)
    popup(game, strategy, seen is None or seen[0] != game)

tab1, tab2, tab3, tab4 = st.tabs(["📊 Painel", "🎲 Jogos", "🧪 Chances", "📥 Importar"])

if "history_by_game" not in st.session_state: st.session_state.history_by_game = {}
if "games_by_game" not in st.session_state: st.session_state.games_by_game = {}

with tab1:
    st.subheader(f"Histórico — {game}")
    col1, col2 = st.columns([1, 2])
    with col1:
        if st.button("🔄 Atualizar resultados da internet", type="primary", use_container_width=True):
            try:
                with st.spinner("Consultando resultados. "):
                    rows, latest, errors = fetch_history(game, history_limit)
                st.session_state.history_by_game[game] = rows
                st.success(f"Carregados {len(rows)} concursos. Último: {latest['concurso']} ({latest['data']}).")
                if errors: st.caption("Algumas fontes apresentaram falhas; foi utilizado fallback quando possível.")
            except Exception as e:
                st.error(f"Falha na consulta: {e}")
    with col2:
        if game in st.session_state.history_by_game:
            st.info(f"Base carregada: {len(st.session_state.history_by_game[game])} concursos.")
        else:
            st.warning("Clique em Atualizar resultados ou importe uma planilha na aba correspondente.")
    rows = st.session_state.history_by_game.get(game, [])
    if rows:
        freq, delay, pairs, triples, sums, odds, repeats, latest = stats(rows, game)
        if rows[0].get("concurso"):
            st.markdown(f"#### Último resultado: concurso {rows[0]['concurso']} · {rows[0]['data']}")
            balls(rows[0]["dezenas"], color)
        premio = rows[0].get("premio")
        if isinstance(premio, (int, float)) and premio > 0:
            valor = f"{premio:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
            st.metric(f"Prêmio estimado · próximo sorteio {rows[0].get('proximo') or ''}", f"R$ {valor}")
            if rows[0].get("acumulou"):
                st.caption("O último concurso acumulou.")
        a,b,c = st.columns(3)
        a.metric("Último concurso", rows[0].get("concurso") or "Importado")
        b.metric("Concursos analisados", len(rows))
        c.metric("Dezenas no sorteio", cfg["draw"])
        st.markdown("#### Frequência por dezena")
        freq_df = pd.DataFrame({"Dezena": range(cfg["lo"],cfg["max"]+1),
                                "Frequência": [freq.get(x,0) for x in range(cfg["lo"],cfg["max"]+1)],
                                "Atraso (concursos)": [delay[x] for x in range(cfg["lo"],cfg["max"]+1)]})
        st.bar_chart(freq_df.set_index("Dezena")["Frequência"], color=color)
        st.dataframe(freq_df.sort_values("Frequência", ascending=False), use_container_width=True, hide_index=True)
        x,y = st.columns(2)
        with x:
            st.markdown("#### Dezenas mais frequentes")
            st.write(", ".join(f"{n:02d} ({freq[n]})" for n,_ in freq.most_common(10)))
            st.markdown("#### Maiores atrasos")
            st.write(", ".join(f"{n:02d} ({delay[n]})" for n in sorted(delay,key=delay.get,reverse=True)[:10]))
        with y:
            st.markdown("#### Pares mais recorrentes")
            st.write(", ".join(f"{a:02d}-{b:02d} ({v})" for (a,b),v in pairs.most_common(10)))
            st.markdown("#### Trincas mais recorrentes")
            st.write(", ".join(f"{a:02d}-{b:02d}-{c:02d} ({v})" for (a,b,c),v in triples.most_common(8)))
        st.markdown("#### Distribuição histórica")
        st.write(f"Soma média: **{sum(sums)/len(sums):.1f}** · Ímpares médios: **{sum(odds)/len(odds):.2f}**")
        if repeats: st.write(f"Dezenas repetidas entre concursos consecutivos — média: **{sum(repeats)/len(repeats):.2f}**")
        st.caption("Frequências e atrasos descrevem o passado. Em sorteios independentes, não tornam uma dezena mais provável no próximo concurso.")

with tab2:
    st.subheader("Gerador de combinações")
    st.info(f"**{strategy}:** {ESTRATEGIAS[strategy]} Para trocar, abra o menu >> no canto superior esquerdo.")
    with st.expander("O que é cada estratégia?"):
        for name, text in ESTRATEGIAS.items():
            st.markdown(f"**{name}:** {text}")
        st.caption("Todas evitam jogos muito parecidos entre si. Nenhuma aumenta a chance de ganhar: cada sorteio é independente.")
    rows = st.session_state.history_by_game.get(game, [])
    if not rows:
        st.info("Sem histórico carregado: o gerador ainda funciona, mas usará somente critérios matemáticos de equilíbrio.")
        freq, delay, sums, odds = Counter(), {x:0 for x in range(cfg["lo"],cfg["max"]+1)}, [], []
    else:
        freq, delay, _, _, sums, odds, _, _ = stats(rows, game)
    if st.button("✨ Gerar jogos", type="primary"):
        actual_strategy = strategy
        st.session_state.games_by_game[game] = generate_games(game,pick_count,qty,actual_strategy,rows,freq,delay,sums,odds)
    games = st.session_state.games_by_game.get(game, [])
    if games:
        output = []
        for i, nums in enumerate(games,1):
            odd = sum(x%2 for x in nums)
            low = sum(x <= cfg["max"]/2 for x in nums)
            st.markdown(f"**Jogo {i}**")
            balls(nums, color)
            st.caption(f"Soma: {sum(nums)} · Ímpares: {odd} · Pares: {len(nums)-odd} · Baixas: {low} · Altas: {len(nums)-low}")
            output.append({"Jogo":i, **{f"D{i+1}":x for i,x in enumerate(nums)}})
        df = pd.DataFrame(output)
        st.download_button("⬇️ Baixar jogos em CSV", df.to_csv(index=False).encode("utf-8-sig"),
                           file_name=f"lotolab_{cfg['code']}_jogos.csv", mime="text/csv")
        st.caption("Os jogos são combinações sugeridas por filtros; nenhuma estratégia supera a chance matemática de uma combinação específica.")

    if games:
        price = st.number_input("Preço da aposta mínima (R$)", 0.0, value=PRECOS[game], step=0.5, key=f"preco_{game}")
        total = cfg["max"] - cfg["lo"] + 1
        cost = sum(price * comb(len(g), cfg["min"]) for g in games)
        chance = sum(tier_probability(total, cfg["draw"], len(g), cfg["draw"]) for g in games)
        st.metric("Custo dos jogos", f"R$ {cost:.2f}".replace(".", ","))
        if chance:
            st.write(f"Chance de algum jogo levar o prêmio principal: cerca de 1 em {1/chance:,.0f}.".replace(",", "."))
        if game == "+Milionária":
            st.caption("Sem contar os trevos: a chance real é bem menor.")
    st.markdown("#### Conferir meus jogos")
    saved = st.file_uploader("Jogos salvos (CSV baixado aqui). Sem arquivo, confere os gerados acima.", key=f"saved_{game}")
    try:
        mine = read_games(saved, cfg) if saved else games
    except Exception:
        mine = []
    if saved and not mine:
        st.error(f"Não achei jogos da {game} nesse arquivo.")
    if not rows or not rows[0].get("concurso"):
        st.info("Atualize os resultados no Painel para conferir.")
    elif mine:
        by_id = {r["concurso"]: r for r in rows if r.get("concurso")}
        number = st.selectbox("Concurso", list(by_id), key=f"conc_{game}")
        drawn = by_id[number]["dezenas"]
        balls(drawn, color)
        for i, (nums, hit, prize) in enumerate(check_games(mine, drawn, cfg), 1):
            text = f"Jogo {i}: {len(hit)} acertos" + (f" ({', '.join(f'{n:02d}' for n in hit)})" if hit else "")
            (st.success if prize else st.write)(text + (" · faixa premiada" if prize else ""))
        st.caption("Escolha o concurso em que você apostou e confirme o resultado na Caixa.")

with tab3:
    st.subheader("Probabilidades matemáticas")
    st.write(f"Com {pick_count} dezenas escolhidas na {game}:")
    total = cfg["max"] - cfg["lo"] + 1
    for hits in cfg["faixas"]:
        p = tier_probability(total, cfg["draw"], pick_count, hits)
        if p:
            st.metric(f"{hits} acertos", f"1 em {1/p:,.0f}".replace(",", "."))
    if game == "+Milionária":
        st.caption("Considera só as dezenas, sem os trevos.")
    st.caption("Probabilidade por aposta individual, calculada pela distribuição hipergeométrica. Não é uma previsão nem uma garantia de retorno.")
    st.markdown("#### Comparação de um jogo com o histórico")
    compare = st.text_input(f"Digite {pick_count} dezenas separadas por espaço ou vírgula")
    if st.button("Conferir jogo"):
        try:
            nums = sorted(set(int(x) for x in compare.replace(","," ").split()))
            if len(nums)!=pick_count or any(x<cfg["lo"] or x>cfg["max"] for x in nums):
                st.error(f"Informe exatamente {pick_count} dezenas distintas entre {cfg['lo']} e {cfg['max']}.")
            else:
                if rows:
                    results = [len(set(nums)&set(r["dezenas"])) for r in rows]
                    st.success(f"Maior quantidade de acertos no histórico consultado: {max(results)}.")
                    st.write(pd.Series(results).value_counts().sort_index(ascending=False).rename_axis("Acertos").to_frame("Concursos"))
                else: st.info("Carregue um histórico para comparar.")
        except Exception:
            st.error("Formato inválido.")

    st.markdown("#### Comparar estratégias no passado")
    if len(rows) < 130:
        st.info("Carregue pelo menos 130 concursos no Painel.")
    elif st.button("Comparar (30 concursos)"):
        with st.spinner("Testando..."):
            result = compare_strategies(game, rows, pick_count, 30)
        st.bar_chart(pd.Series(result, name="Média de acertos"), color=color)
        expected = pick_count * cfg["draw"] / (cfg["max"] - cfg["lo"] + 1)
        st.write(f"Esperado por puro acaso: **{expected:.2f}** acertos por jogo.")
        st.caption("Com só 30 sorteios, pequenas diferenças são sorte, não vantagem. Cada execução varia.")

with tab4:
    st.subheader("Importar histórico próprio")
    st.write("Envie um arquivo Excel (.xlsx) ou CSV. Cada linha deve conter as dezenas sorteadas; colunas extras como concurso e data podem ser ignoradas.")
    uploaded = st.file_uploader("Arquivo de resultados", key=f"upload_{game}")
    if uploaded and st.button("Importar arquivo"):
        try:
            imported = parse_upload(uploaded,game)
            st.session_state.history_by_game[game] = imported
            st.success(f"{len(imported)} concursos importados para {game}.")
        except Exception as e:
            st.error(str(e))

st.divider()
st.caption("LotoLab é um projeto educacional independente. A consulta usa uma API comunitária e endpoints públicos da Caixa, que podem mudar ou limitar requisições. Confirme sempre os resultados no portal oficial. Aposte com responsabilidade.")
st.markdown("[Portal oficial das Loterias CAIXA](https://loterias.caixa.gov.br/)")
