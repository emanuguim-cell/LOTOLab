import io, math, random, time
from itertools import combinations
from collections import Counter
from datetime import datetime
import requests
import pandas as pd
import streamlit as st

st.set_page_config(page_title="LotoLab", page_icon="🎯", layout="wide")

CONFIG = {
    "Mega-Sena": {"code": "megasena", "max": 60, "draw": 6, "min": 6, "max_pick": 20},
    "Lotofácil": {"code": "lotofacil", "max": 25, "draw": 15, "min": 15, "max_pick": 20},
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
        nums = sorted(set(int(str(x)) for x in nums))
    except Exception:
        return None
    if len(nums) != cfg["draw"] or any(x < 1 or x > cfg["max"] for x in nums):
        return None
    number = payload.get("numero") or payload.get("concurso") or payload.get("numeroConcurso")
    date = payload.get("dataApuracao") or payload.get("data") or payload.get("data_sorteio") or ""
    try: number = int(number)
    except Exception: number = None
    return {"concurso": number, "data": str(date), "dezenas": nums}

@st.cache_data(ttl=3600, show_spinner=False)
def fetch_history(game, limit):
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

def parse_upload(file, game):
    df = pd.read_csv(file) if file.name.lower().endswith(".csv") else pd.read_excel(file)
    cfg = CONFIG[game]
    normalized = []
    for _, row in df.iterrows():
        vals = []
        for value in row.tolist():
            try:
                n = int(value)
                if 1 <= n <= cfg["max"]: vals.append(n)
            except Exception:
                pass
        vals = sorted(set(vals))
        if len(vals) == cfg["draw"]:
            normalized.append({"concurso": None, "data": "", "dezenas": vals})
    if not normalized:
        raise ValueError(f"Não encontrei linhas com exatamente {cfg['draw']} dezenas válidas (1 a {cfg['max']}).")
    return normalized

def stats(rows, game):
    cfg = CONFIG[game]
    draws = [r["dezenas"] for r in rows]
    freq = Counter(n for d in draws for n in d)
    latest = draws[0]
    delay = {}
    for n in range(1, cfg["max"] + 1):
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
    bucket_count = len({min(4, (x-1)//max(1, cfg["max"]//5)) for x in nums})
    target_odd = avg_odd if avg_odd is not None else n/2
    target_sum = avg_sum if avg_sum is not None else n*(cfg["max"]+1)/2
    return (abs(odd-target_odd)*2.0 + abs(low-n/2)*1.5 +
            abs(sum(nums)-target_sum)/max(1, n*cfg["max"])*4 +
            (5-bucket_count)*1.2 + sum(1 for a,b in zip(nums,nums[1:]) if b-a==1)*0.35)

def generate_games(game, n, qty, strategy, rows, freq, delay, sums, odds):
    cfg = CONFIG[game]
    universe = list(range(1, cfg["max"]+1))
    total_freq = max(1, sum(freq.values()))
    # Suavização: nenhuma dezena recebe peso zero.
    weights_freq = {x: (freq.get(x, 0)+1) / (total_freq+cfg["max"]) for x in universe}
    weights_delay = {x: 1 + min(delay.get(x, 0), 30)/30 for x in universe}
    avg_sum = sum(sums)/len(sums) if sums else None
    avg_odd = sum(odds)/len(odds) if odds else None
    results = []
    for _ in range(qty):
        best, best_score = None, float("inf")
        for _trial in range(900):
            if strategy == "Aleatória":
                candidate = sorted(random.sample(universe, n))
            elif strategy == "Histórica":
                candidate = choose_weighted(universe, weights_freq, n)
            elif strategy == "Atraso":
                candidate = choose_weighted(universe, weights_delay, n)
            elif strategy == "Híbrida":
                w = {x: 0.65*weights_freq[x] + 0.35*weights_delay[x] for x in universe}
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

st.title("🎯 LotoLab")
st.caption("Análise histórica, geração de combinações e simulação — ferramenta estatística, não previsão de sorteios.")

with st.sidebar:
    st.header("Configurações")
    game = st.selectbox("Modalidade", list(CONFIG.keys()))
    cfg = CONFIG[game]
    pick_count = st.slider("Dezenas por jogo", cfg["min"], cfg["max_pick"], cfg["min"])
    qty = st.slider("Quantidade de jogos", 1, 30, 5)
    strategy = st.selectbox("Estratégia", ["Equilibrada", "Híbrida", "Histórica", "Atraso", "Aleatória"])
    history_limit = st.selectbox("Histórico para análise", [100, 300, 500, 1000, 2000], index=2)
    st.caption("A busca concurso a concurso pode demorar. O limite controla o volume consultado.")

tab1, tab2, tab3, tab4 = st.tabs(["📊 Painel", "🎲 Gerar jogos", "🧪 Simulador", "📥 Importar histórico"])

if "history_by_game" not in st.session_state: st.session_state.history_by_game = {}
if "games_by_game" not in st.session_state: st.session_state.games_by_game = {}

with tab1:
    st.subheader(f"Histórico — {game}")
    col1, col2 = st.columns([1, 2])
    with col1:
        if st.button("🔄 Atualizar resultados da internet", type="primary", use_container_width=True):
            try:
                with st.spinner("Consultando resultados. A primeira carga pode levar alguns minutos..."):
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
        a,b,c = st.columns(3)
        a.metric("Último concurso", rows[0].get("concurso") or "Importado")
        b.metric("Concursos analisados", len(rows))
        c.metric("Dezenas no sorteio", cfg["draw"])
        st.markdown("#### Frequência por dezena")
        freq_df = pd.DataFrame({"Dezena": range(1,cfg["max"]+1),
                                "Frequência": [freq.get(x,0) for x in range(1,cfg["max"]+1)],
                                "Atraso (concursos)": [delay[x] for x in range(1,cfg["max"]+1)]})
        st.bar_chart(freq_df.set_index("Dezena")["Frequência"])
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
    rows = st.session_state.history_by_game.get(game, [])
    if not rows:
        st.info("Sem histórico carregado: o gerador ainda funciona, mas usará somente critérios matemáticos de equilíbrio.")
        freq, delay, sums, odds = Counter(), {x:0 for x in range(1,cfg["max"]+1)}, [], []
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
            st.write("　".join(f"`{x:02d}`" for x in nums))
            st.caption(f"Soma: {sum(nums)} · Ímpares: {odd} · Pares: {len(nums)-odd} · Baixas: {low} · Altas: {len(nums)-low}")
            output.append({"Jogo":i, **{f"D{i+1}":x for i,x in enumerate(nums)}})
        df = pd.DataFrame(output)
        st.download_button("⬇️ Baixar jogos em CSV", df.to_csv(index=False).encode("utf-8-sig"),
                           file_name=f"lotolab_{cfg['code']}_jogos.csv", mime="text/csv")
        st.caption("Os jogos são combinações sugeridas por filtros; nenhuma estratégia supera a chance matemática de uma combinação específica.")

with tab3:
    st.subheader("Probabilidades matemáticas")
    st.write(f"Com {pick_count} dezenas escolhidas na {game}:")
    denom = comb(cfg["max"], cfg["draw"])
    tiers = [cfg["draw"], cfg["draw"]-1, cfg["draw"]-2]
    labels = ["Faixa principal", "Faixa intermediária 1", "Faixa intermediária 2"]
    for label, hits in zip(labels, tiers):
        p = tier_probability(cfg["max"],cfg["draw"],pick_count,hits)
        if p:
            st.metric(label, f"1 em {denom/p:,.0f}".replace(",", "."))
    st.caption("Probabilidade por aposta individual, calculada pela distribuição hipergeométrica. Não é uma previsão nem uma garantia de retorno.")
    st.markdown("#### Comparação de um jogo com o histórico")
    if rows if 'rows' in locals() else False:
        pass
    compare = st.text_input(f"Digite {cfg['draw']} dezenas separadas por espaço ou vírgula")
    if st.button("Conferir jogo"):
        try:
            nums = sorted(set(int(x) for x in compare.replace(","," ").split()))
            if len(nums)!=pick_count or any(x<1 or x>cfg["max"] for x in nums):
                st.error(f"Informe exatamente {pick_count} dezenas distintas entre 1 e {cfg['max']}.")
            else:
                if rows:
                    results = [len(set(nums)&set(r["dezenas"])) for r in rows]
                    st.success(f"Maior quantidade de acertos no histórico consultado: {max(results)}.")
                    st.write(pd.Series(results).value_counts().sort_index(ascending=False).rename_axis("Acertos").to_frame("Concursos"))
                else: st.info("Carregue um histórico para comparar.")
        except Exception:
            st.error("Formato inválido.")

with tab4:
    st.subheader("Importar histórico próprio")
    st.write("Envie um arquivo Excel (.xlsx) ou CSV. Cada linha deve conter as dezenas sorteadas; colunas extras como concurso e data podem ser ignoradas.")
    uploaded = st.file_uploader("Arquivo de resultados", type=["xlsx","csv"], key=f"upload_{game}")
    if uploaded and st.button("Importar arquivo"):
        try:
            imported = parse_upload(uploaded,game)
            st.session_state.history_by_game[game] = imported
            st.success(f"{len(imported)} concursos importados para {game}.")
        except Exception as e:
            st.error(str(e))

st.divider()
st.caption("LotoLab é um projeto educacional independente. A consulta usa endpoints públicos da Caixa, que podem mudar ou limitar requisições. Confirme sempre os resultados no portal oficial. Aposte com responsabilidade.")
st.markdown("[Portal oficial das Loterias CAIXA](https://loterias.caixa.gov.br/)")
