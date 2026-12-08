"""
PipeLovers — montagem das abas do Cockpit (faróis, alertas e insights)
======================================================================
Chamado pelo gerar_dashboard.py depois que todos os dados já foram
calculados. Recebe o dicionário `master` (o mesmo que antes ia inteiro
para o HTML) e alguns DataFrames, e devolve os pedaços de HTML/JSON
que são injetados no template.html.

Regras de status (mesma linguagem em todas as abas):
  ▲ Bom (verde) · ● Atenção (amarelo) · ▼ Crítico (vermelho) · ◆ Monitorar (cinza)
"""
import html
import json
import re

import numpy as np
import pandas as pd

MESES = ['Jan', 'Fev', 'Mar', 'Abr', 'Mai', 'Jun', 'Jul', 'Ago', 'Set', 'Out', 'Nov', 'Dez']
ST = {"ok": ("▲", "Bom"), "warn": ("●", "Atenção"), "bad": ("▼", "Crítico"), "info": ("◆", "Monitorar")}
GRUPOS_CONTEUDO = ["Pré-Vendas", "Executivos", "Gestão", "Canais e Parcerias", "Class", "Programas Especiais"]


# ----------------------------------------------------------------- helpers
def br(x, n=1):
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return "—"
    return f"{x:,.{n}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def ni(x):
    return "—" if x is None else f"{int(round(x)):,}".replace(",", ".")


def ml(m):
    return f"{MESES[int(m[5:]) - 1]}/{m[2:4]}"


def esc(s):
    return html.escape(str(s if s is not None else ""))


def sinal(v, n=1, suf=""):
    if v is None:
        return "—"
    return ("+" if v >= 0 else "−") + br(abs(v), n) + suf


def spark(vals, w=120, h=32, col="var(--blue)"):
    v = [x for x in vals if x is not None]
    if len(v) < 2:
        return ""
    lo, hi = min(v), max(v)
    rng = (hi - lo) or 1
    pts = [(i * (w - 6) / (len(vals) - 1) + 3, h - 4 - ((x if x is not None else lo) - lo) / rng * (h - 8)) for i, x in enumerate(vals)]
    p = " ".join(f"{a:.1f},{b:.1f}" for a, b in pts)
    lx, ly = pts[-1]
    return (f'<svg class="spark" viewBox="0 0 {w} {h}" aria-hidden="true"><polyline points="{p}" fill="none" '
            f'stroke="{col}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>'
            f'<circle cx="{lx:.1f}" cy="{ly:.1f}" r="3" fill="{col}"/></svg>')


def chip(st, txt=None):
    return f'<span class="chip {st}">{ST[st][0]} {txt or ST[st][1]}</span>'


def farol(st, label, valor, sub, trend="", spk="", acao=""):
    return (f'<div class="farol {st}"><div class="f-top"><span class="f-label">{label}</span>{chip(st)}</div>'
            f'<div class="f-val">{valor}</div><div class="f-trend">{trend}</div>{spk}<div class="f-sub">{sub}</div>'
            + (f'<div class="f-acao">→ {acao}</div>' if acao else '') + '</div>')


def item(st, txt):
    return f'<li class="{st}"><span class="dot">{ST[st][0]}</span><span>{txt}</span></li>'


def seta(v, n=1, suf=" p.p."):
    if v is None:
        return '<span class="flat">—</span>'
    if abs(v) < 0.05:
        return f'<span class="flat">● {sinal(v, n)}{suf}</span>'
    return f'<span class="{"up" if v > 0 else "down"}">{"▲" if v > 0 else "▼"} {sinal(v, n)}{suf}</span>'


def pior(sts):
    for s in ("bad", "warn", "ok", "info"):
        if s in sts:
            return s
    return "info"


def linechart(meses, series, lo=None, hi=None, fmt=lambda v: br(v, 1) + "%", parcial=None, w=900, h=260):
    """series: lista de (nome, cor_css, [valores]). Desenha SVG simples, um eixo só."""
    L, R, T, B = 48, 140, 16, 30
    vals = [v for _, _, s in series for v in s if v is not None]
    if not vals:
        return '<div class="empty">Sem dados.</div>'
    lo = min(vals) if lo is None else lo
    hi = max(vals) if hi is None else hi
    pad = (hi - lo) * 0.1 or 1
    lo, hi = max(0, lo - pad), hi + pad
    y = lambda v: T + (hi - v) / (hi - lo) * (h - T - B)
    x = lambda i: L + i * (w - L - R) / max(len(meses) - 1, 1)
    s = f'<svg viewBox="0 0 {w} {h}" class="linechart" role="img">'
    for k in range(5):
        v = lo + (hi - lo) * k / 4
        s += f'<line x1="{L}" x2="{w - R}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="var(--line)"/><text class="ax" x="{L - 8}" y="{y(v) + 4:.1f}" text-anchor="end">{fmt(v)}</text>'
    for i, m in enumerate(meses):
        s += f'<text class="ax" x="{x(i):.1f}" y="{h - 8}" text-anchor="middle">{MESES[int(m[5:]) - 1]}{"*" if m == parcial else ""}</text>'
    for k, (nome, cor, vs) in enumerate(series):
        pts = [(x(i), y(v), v, meses[i]) for i, v in enumerate(vs) if v is not None]
        if not pts:
            continue
        seg = " ".join(f"{a:.1f},{b:.1f}" for a, b, _, _ in pts)
        s += f'<polyline points="{seg}" fill="none" stroke="{cor}" stroke-width="2.5" stroke-linejoin="round"/>'
        for a, b, v, m in pts:
            s += f'<circle cx="{a:.1f}" cy="{b:.1f}" r="{5 if m == parcial else 4}" fill="{"var(--panel)" if m == parcial else cor}" stroke="{cor}" stroke-width="2"><title>{esc(nome)} {ml(m)}: {fmt(v)}</title></circle>'
        a, b, v, _ = pts[-1]
        s += f'<text class="lbl" x="{a + 8:.1f}" y="{b + (4 if k == 0 else -6):.1f}">{esc(nome)} {fmt(v)}</text>'
    return s + '</svg>'


# ------------------------------------------------------------ cálculos extras
def calcular_extras(cp, usuarios, contas, hoje, mes_atual, ult_fechado, contratos=None, base_fn=None):
    """Métricas novas que dependem do consumo aula a aula."""
    ex = {}
    c = cp.dropna(subset=["Email"]).copy()
    c["dia"] = c["data"].dt.normalize()
    meses_f = sorted(m for m in c["mes"].unique() if m < mes_atual)
    ult = ult_fechado
    ant = meses_f[-2] if len(meses_f) >= 2 else None
    seis = meses_f[-6:]

    # --- frequência: dias distintos com aula por usuário que consumiu no mês
    freq = c.groupby(["mes", "Email"])["dia"].nunique().groupby("mes").mean()
    ex["frequencia"] = {m: round(float(freq.get(m, np.nan)), 2) for m in seis}

    # --- conteúdo novo: % das conclusões do mês vindas de aulas que apareceram
    #     pela 1ª vez no consumo nos últimos 90 dias (proxy da data de lançamento)
    c["tit"] = c["Conteúdo"].astype(str).str.strip().str.lower()
    primeira = c.groupby("tit")["data"].min()
    c["estreia"] = c["tit"].map(primeira)
    novo = {}
    for m in seis:
        ini = pd.Timestamp(m + "-01")
        cm = c[c["mes"] == m]
        if len(cm):
            novo[m] = round(float((cm["estreia"] >= ini - pd.Timedelta(days=90)).mean() * 100), 1)
    ex["conteudo_novo"] = novo

    # --- top aulas por grupo no último mês fechado (com variação vs. mês anterior)
    top = {}
    for g in GRUPOS_CONTEUDO:
        a = c[(c["grupo"] == g) & (c["mes"] == ult)].groupby("Conteúdo")["Email"].nunique()
        b = c[(c["grupo"] == g) & (c["mes"] == ant)].groupby("Conteúdo")["Email"].nunique() if ant else pd.Series(dtype=float)
        top[g] = [dict(aula=t, usuarios=int(v), ant=int(b.get(t, 0))) for t, v in a.sort_values(ascending=False).head(5).items()]
    ex["top_aulas"] = top
    a = c[c["mes"] == ult].groupby(["Conteúdo", "grupo"])["Email"].nunique()
    b = c[c["mes"] == ant].groupby(["Conteúdo", "grupo"])["Email"].nunique() if ant else pd.Series(dtype=float)
    dif = pd.concat([a.rename("a"), b.rename("b")], axis=1).fillna(0)
    dif["d"] = dif["a"] - dif["b"]
    dif = dif[(dif["a"] + dif["b"]) >= 15]
    ex["alta"] = [dict(aula=i[0], grupo=i[1], a=int(r.a), b=int(r.b)) for i, r in dif.sort_values("d", ascending=False).head(6).iterrows() if r.d > 0]
    ex["queda"] = [dict(aula=i[0], grupo=i[1], a=int(r.a), b=int(r.b)) for i, r in dif.sort_values("d").head(6).iterrows() if r.d < 0]

    # --- ativação em 30 dias: usuários criados no mês que concluíram a 1ª aula em até 30 dias
    u = usuarios.drop_duplicates("email").copy()
    prim = c.groupby("Email")["data"].min()
    u["prim"] = u["email"].map(prim)
    u["dc"] = pd.to_datetime(u["data_criacao"], errors="coerce")
    u["mes_c"] = u["dc"].dt.strftime("%Y-%m")
    at = {}
    for m in meses_f[-7:]:
        fim = pd.Timestamp(m + "-01") + pd.offsets.MonthEnd(0)
        if fim + pd.Timedelta(days=30) > hoje:
            continue
        coorte = u[u["mes_c"] == m]
        if len(coorte) < 10:
            continue
        ok = ((coorte["prim"] - coorte["dc"]).dt.days.between(-1, 30)).sum()
        at[m] = dict(n=int(len(coorte)), pct=round(float(ok / len(coorte) * 100), 1))
    ex["ativacao"] = at

    # --- MAU por conta (dois critérios) e saúde da conta
    ativas = set(contas.loc[contas["status_conta"] == "Ativa", "id"].astype(str))
    nome = contas.assign(id=contas["id"].astype(str)).set_index("id")["nome"].to_dict()
    uu = usuarios.copy()
    uu["conta"] = uu["id_conta"].astype(str).str.replace(r"\.0$", "", regex=True)
    uu = uu[uu["conta"].isin(ativas)]
    csm = uu.drop_duplicates("conta").set_index("conta")["csm"].to_dict()
    # evolução de "contas com MAU < 25%" (Visão geral): só meses com base mensal confiável (histórico de inativação desde 2026-03)
    meses_ev = [m for m in meses_f[-7:] if m >= "2026-03"]
    por_mes = {m: set(c.loc[c["mes"] == m, "Email"]) for m in sorted(set(meses_ev) | set(meses_f[-4:]))}
    ultimo_cons = c.groupby("Email")["data"].max()
    ja_cons = set(c["Email"])
    rows = []
    _un = usuarios.sort_values("usuario_ativo", ascending=False).drop_duplicates(subset="email")
    base_mes_g = {m: base_fn(_un, m) for m in sorted(set(meses_ev) | set(meses_f[-4:]))} if base_fn else {}
    ev = {m: [] for m in meses_ev}
    for conta, g in uu.groupby("conta"):
        at_em = set(g.loc[g["usuario_ativo"], "email"])
        in_em = set(g.loc[~g["usuario_ativo"], "email"])
        n_at = len(at_em)
        viu = por_mes.get(ult, set())
        a_viu = len(at_em & viu)
        i_viu = len(in_em & viu)
        # base da conta em cada mes (quem estava la naquele mes), em vez da base de hoje
        todos_em = at_em | in_em
        bm = (lambda m: todos_em & base_mes_g[m]) if base_fn else (lambda m: at_em)
        b_ult = bm(ult)
        mau_at = len(b_ult & viu) / len(b_ult) * 100 if b_ult else None
        if n_at:  # mesma base do farol (contas ativas hoje com usuário ativo), com a base de cada mês
            for m in meses_ev:
                bmm = bm(m)
                if bmm and m in por_mes:
                    ev[m].append(len(bmm & por_mes[m]) / len(bmm) * 100)
        mau_todos = (a_viu + i_viu) / (n_at + i_viu) * 100 if (n_at + i_viu) else None
        hist = [len(bm(m) & por_mes[m]) / len(bm(m)) * 100 if bm(m) and m in por_mes else None for m in meses_f[-4:-1]]
        hist = [h for h in hist if h is not None]
        base3 = float(np.mean(hist)) if hist else None
        ult_c = max([ultimo_cons.get(e) for e in at_em | in_em if e in ultimo_cons.index] or [pd.NaT])
        dias = (hoje - ult_c).days if pd.notna(ult_c) else None
        ativ = len(at_em & ja_cons) / n_at * 100 if n_at else None
        score = None
        if n_at >= 3:
            s1 = min((mau_at or 0) / 50, 1) * 40
            s2 = 20 if base3 in (None, 0) else float(np.clip(((mau_at or 0) / base3 - 0.5) / 0.5, 0, 1) * 20)
            s3 = 0 if dias is None else float(np.clip((60 - dias) / 53, 0, 1) * 20)
            s4 = (ativ or 0) / 100 * 20
            score = round(s1 + s2 + s3 + s4)
        rows.append(dict(conta=conta, nome=nome.get(conta, conta), csm=csm.get(conta) or "Sem CSM", ativos=n_at,
                         inativos_viram=i_viu, viram_ativos=a_viu, mau_ativos=mau_at, mau_todos=mau_todos,
                         mau_3m=base3, dias=dias, ativacao=ativ, score=score))
    sem_user = [nome.get(cid, cid) for cid in ativas if cid not in set(uu["conta"])]
    ex["churn_usuarios"] = churn_usuarios(c, hoje, mes_atual, contratos=contratos, usuarios=usuarios)
    ex["contas"] = rows
    ex["mau25_serie"] = [dict(mes=m, contas=len(v), baixo=sum(1 for x in v if x < 25), pct=round(sum(1 for x in v if x < 25) / len(v) * 100, 1)) for m, v in ev.items() if v]
    ex["contas_sem_usuario"] = sorted(sem_user)
    ex["ult"], ex["ant"] = ult, ant
    return ex


# Mês a partir do qual a data de saída de cada pessoa é registrada (sync com a Waid desde 15/10/2026).
# Antes disso só sabemos se a pessoa está inativa HOJE, o que não diz se ela já tinha saído naquele mês.
MES_INICIO_DATA_SAIDA = "2026-10"


def _fim_mes(m):
    """Último instante do mês 'AAAA-MM' (UTC-naive), para comparar com datas de contrato/saída."""
    return pd.Timestamp(_add_mes(m, 1) + "-01") - pd.Timedelta(seconds=1)


def churn_usuarios(c, hoje, mes_atual, n_meses=12, contratos=None, usuarios=None):
    """Churn de usuários mês a mês: dos que concluíram ao menos 1 aula no mês
    anterior (base), quantos concluíram ao menos 1 aula no mês (voltaram) e
    quantos não (perdidos). Últimos `n_meses` fechados + o mês em andamento.

    Só entra na base quem ainda PODIA voltar no mês:
      - sai quem é de empresa sem contrato vigente no fim do mês (cancelou) — isso já
        aparece no churn de contas e não é perda de engajamento;
      - sai quem teve o acesso removido até o fim do mês (data de saída da Waid,
        registrada desde out/26; no mês em andamento também quem está inativo hoje);
      - quem voltou a assistir no mês continua na base como "voltou", mesmo que o acesso
        tenha acabado depois (só sai quem perdeu o acesso e não voltou).

    O mês em andamento sempre parece pior (ainda tem dias pela frente), então
    para ele também calculamos o mesmo recorte do mês anterior até o mesmo dia
    ("no mesmo ponto do mês passado"), que é a comparação justa."""
    por_mes = c.groupby("mes")["Email"].apply(set)
    meses = sorted(por_mes.index)
    hoje_ts = pd.Timestamp(hoje).tz_localize(None) if getattr(pd.Timestamp(hoje), "tzinfo", None) else pd.Timestamp(hoje)

    # empresa de cada pessoa (a do cadastro) e contratos de cada empresa: [(início, fim ou None)]
    conta_de = {}
    if "id_conta" in c.columns:
        conta_de = c.dropna(subset=["id_conta"]).drop_duplicates("Email").set_index("Email")["id_conta"].to_dict()
    vig = {}
    if contratos is not None and len(contratos):
        for cid, ini, fim in zip(contratos["conta_id"], contratos["data_assinatura"], contratos["data_churn"]):
            ini = pd.to_datetime(ini, errors="coerce", utc=True)
            fim = pd.to_datetime(fim, errors="coerce", utc=True)
            vig.setdefault(str(cid).replace(".0", ""), []).append(
                (None if pd.isna(ini) else ini.tz_localize(None), None if pd.isna(fim) else fim.tz_localize(None)))

    def conta_ativa(email, quando):
        cid = conta_de.get(email)
        if cid is None or pd.isna(cid):
            return True  # sem empresa conhecida: não dá para afirmar que saiu
        cs = vig.get(str(cid).replace(".0", ""))
        if not cs:
            return True
        return any((i is None or i <= quando) and (f is None or f >= quando) for i, f in cs)

    # saída de cada pessoa: data registrada; e quem está inativo hoje
    saida, inativo = {}, set()
    if usuarios is not None and len(usuarios):
        u = usuarios.copy()
        u["email"] = u["email"].astype(str).str.strip().str.lower()
        ativo = u.groupby("email")["usuario_ativo"].max() if "usuario_ativo" in u.columns else pd.Series(dtype=bool)
        inativo = set(ativo[~ativo.astype(bool)].index)
        if "data_saida" in u.columns:
            ds = pd.to_datetime(u["data_saida"], errors="coerce")
            u = u.assign(_ds=ds).dropna(subset=["_ds"])
            # vale a saída só de quem está inativo hoje (quem voltou a ter acesso não saiu)
            saida = {e: d for e, d in u.groupby("email")["_ds"].max().items() if e in inativo}

    def podia_voltar(email, m):
        quando = min(_fim_mes(m), hoje_ts)
        if not conta_ativa(email, quando):
            return False
        d = saida.get(email)
        if d is not None and d <= quando:
            return False
        if m >= MES_INICIO_DATA_SAIDA and m == mes_atual and email in inativo and d is None:
            return False  # inativo hoje, saiu antes de a data ser registrada
        return True

    linhas = []
    for i in range(1, len(meses)):
        m, ant = meses[i], meses[i - 1]
        if _add_mes(ant, 1) != m:  # buraco na série: sem mês anterior de verdade
            continue
        bruta = por_mes[ant]
        # quem voltou conta como voltou; sai da base só quem perdeu o acesso e não voltou
        base = {e for e in bruta if e in por_mes[m] or podia_voltar(e, m)}
        if not base:
            continue
        volt = len(base & por_mes[m])
        linhas.append(dict(mes=m, base=len(base), voltaram=volt, perdidos=len(base) - volt,
                           pct=round((len(base) - volt) / len(base) * 100, 1), parcial=(m == mes_atual),
                           sem_acesso=len(bruta) - len(base)))
    fechados = [r for r in linhas if not r["parcial"]][-n_meses:]
    parcial = next((r for r in linhas if r["parcial"]), None)
    if parcial and len(fechados) >= 2:
        # mesmo ponto do mês passado: base de 2 meses atrás x quem voltou até o mesmo dia
        dia = hoje.day
        m_ant = fechados[-1]["mes"]
        ate_dia = set(c.loc[(c["mes"] == m_ant) & (c["data"].dt.day <= dia), "Email"])
        base_ant = {e for e in por_mes.get(_add_mes(m_ant, -1), set()) if e in ate_dia or podia_voltar(e, m_ant)}
        if base_ant:
            parcial["mesmo_ponto_pct"] = round((len(base_ant) - len(base_ant & ate_dia)) / len(base_ant) * 100, 1)
            parcial["mesmo_ponto_mes"] = m_ant
            parcial["dia"] = dia
    return fechados + ([parcial] if parcial else [])


def reviews_com_acesso(reviews_g, reviews_v, usuarios, grupos_acesso_do_usuario):
    """Linhas compactas para o filtro de Notas no navegador:
    [mês, tipo(0 vivo/1 gravado), grupo do conteúdo, nota, aula, comentário, grupos de acesso de quem avaliou]."""
    mapa = {}
    for e, g in zip(usuarios["email"], usuarios["grupo_acesso"]):
        mapa.setdefault(e, set()).update(grupos_acesso_do_usuario(g))

    def am(s):
        s = str(s)
        m = re.match(r'(\d{4})-(\d{2})', s)
        if m:
            return m[1] + '-' + m[2]
        m = re.match(r'(\d{2})/(\d{2})/(\d{4})', s)
        return m[3] + '-' + m[2] if m else None

    out = []
    for df, t in ((reviews_v, 0), (reviews_g, 1)):
        for r in df.itertuples(index=False):
            a = am(r.data)
            if not a or pd.isna(r.nota):
                continue
            e = str(getattr(r, "email", "") or "").strip().lower()
            ga = "|".join(sorted(mapa.get(e, {"Não identificado"})))
            com = re.sub(r"\s+", " ", str(r.comentario or "")).strip()[:420]
            out.append([a, t, r.grupo, int(r.nota), str(r.curso or "").strip()[:140], com, ga])
    return out


# ---------------------------------------------------------------- montagem
def montar(d, ex, rev_rows):
    P = d["mau_pace"]
    ph = {}
    status_aba = {}
    ult, ant = ex["ult"], ex["ant"]

    # ============== números-base ==============
    mm = [r for r in d["mau_mes"] if r["mes"] < d["meta"]["mes_parcial"]][-12:]
    ativos = d["usuarios"]["ativos"]
    for r in d["mau_mes"]:
        r["pct_ativos"] = (r["mau_na_base"] / r["base_mes"] * 100 if r.get("base_mes") else None) if "mau_na_base" in r else (r["mau_ativos"] / ativos * 100 if ativos else None)
        den = ativos + max(r["mau"] - r["mau_ativos"], 0)
        r["pct_todos"] = r["mau"] / den * 100 if den else None
    mpct = [r["pct_ativos"] for r in mm]
    D = d["dormentes"]
    nunca_pct = D["nunca_consumiram"] / D["total_usuarios_ativos"] * 100 if D["total_usuarios_ativos"] else 0
    C = pd.DataFrame(ex["contas"])
    Cv = C[C["ativos"] > 0]
    baixo = int((Cv["mau_ativos"] < 25).sum())
    alto = int((Cv["mau_ativos"] >= 50).sum())
    meio = len(Cv) - baixo - alto
    tot_c = len(Cv)

    # notas 3m vs 3m anteriores
    rv = pd.DataFrame(rev_rows, columns=["am", "t", "g", "n", "c", "com", "ga"])
    mes_rv = sorted(rv["am"].unique())
    mes_rv = [m for m in mes_rv if m < d["meta"]["mes_parcial"]]
    rec, prv = mes_rv[-3:], mes_rv[-6:-3]

    def nstat(t):
        x = rv[rv.t == t]
        a, b = x[x.am.isin(rec)].n, x[x.am.isin(prv)].n
        mens = [x[x.am == m].n.mean() if (x.am == m).sum() >= 10 else None for m in mes_rv[-9:]]
        return dict(rec=a.mean() if len(a) else None, ant=b.mean() if len(b) else None, nrec=len(a),
                    baixa=(a <= 3).mean() * 100 if len(a) else None, baixa_ant=(b <= 3).mean() * 100 if len(b) else None, mens=mens)
    AV, GV = nstat(0), nstat(1)

    # ============== PACE ==============
    di = P["dia_ref"]
    base = P["grupos"][0]
    meta = base["metas"].get(P["mes"])
    cur = P["curva"][di - 1] if di else None
    proj = base["diario"][di - 1] / cur if (di and cur) else None
    gr = [(b["grupo"], b["base_ativa"], b["metas"].get(P["mes"]), (b["diario"][di - 1] / cur) if (di and cur) else None)
          for b in P["grupos"][1:]]
    abaixo = [g for g in gr if g[2] and g[3] is not None and g[3] < g[2] and g[1] >= 30]
    st_pace = "info" if (proj is None or meta is None or di < 3) else ("ok" if proj >= meta else ("warn" if proj >= meta * 0.9 else "bad"))
    status_aba["pace"] = st_pace

    # ============== retenção M+1 (só coortes com o mês seguinte fechado) ==============
    coh = [r for r in d["cohort_retencao"] if r.get("m1") is not None and r["cohort"] < ult]
    m1 = [r["m1"] for r in coh]
    m1_last = coh[-1] if coh else None
    m1_avg = float(np.mean(m1[-4:-1])) if len(m1) >= 4 else None

    at = ex["ativacao"]
    at_m = list(at)
    at_last = at[at_m[-1]] if at_m else None
    at_prev = float(np.mean([at[m]["pct"] for m in at_m[-4:-1]])) if len(at_m) >= 2 else None

    # ============== FARÓIS DA VISÃO GERAL ==============
    F = []
    F.append(("pace", farol(st_pace, f"PACE de MAU · {ml(P['mes'])}", f"{br(proj)}%" if proj else "—",
                            f"Projeção de fechamento vs. meta de {br(meta)}%." + (f" Com só {di} dias de dado, ainda oscila." if di and di < 10 else ""),
                            seta(proj - meta if (proj and meta) else None) + " vs. meta" if proj and meta else "", "",
                            f"{len(abaixo)} de {len(gr)} grupos de acesso abaixo da meta — ver aba PACE" if abaixo else "")))
    dm = mpct[-1] - mpct[-2] if len(mpct) >= 2 else None
    st_mau = "ok" if (dm is not None and dm >= 0) else ("warn" if dm is not None and dm > -3 else "bad")
    F.append(("mau", farol(st_mau, "MAU · último mês fechado", f"{br(mpct[-1])}%",
                           f"{ni(mm[-1].get('mau_na_base', mm[-1]['mau_ativos']))} dos {ni(mm[-1].get('base_mes', ativos))} usuários da base de {ml(mm[-1]['mes'])} assistiram no mês.",
                           seta(dm) + f" vs. {ml(mm[-2]['mes'])}" if dm is not None else "", spark(mpct))))
    st_ct = "bad" if tot_c and baixo / tot_c >= 0.5 else ("warn" if tot_c and baixo / tot_c >= 0.3 else "ok")
    F.append(("contas", farol(st_ct, "Contas com MAU < 25%", f"{baixo} <small>de {tot_c}</small>",
                              f"{br(baixo / tot_c * 100 if tot_c else 0)}% das contas ativas (usuários ativos). Só {alto} contas têm MAU ≥ 50%.",
                              "", "", "Priorizar CS nas maiores contas desta faixa — ver aba Contas")))
    st_dm = "bad" if nunca_pct >= 20 else ("warn" if nunca_pct >= 10 else "ok")
    F.append(("dorm", farol(st_dm, "Usuários que nunca consumiram", ni(D["nunca_consumiram"]),
                            f"{br(nunca_pct)}% dos {ni(D['total_usuarios_ativos'])} usuários ativos. Outros {ni(D['sem_consumo_3m'])} estão sem consumo há +3 meses.",
                            "", "", "Lista acionável na aba Dormentes")))
    if at_last:
        dv = at_last["pct"] - at_prev if at_prev is not None else None
        st_at = "ok" if at_last["pct"] >= 50 else ("warn" if at_last["pct"] >= 35 else "bad")
        F.append(("mau", farol(st_at, "Ativação em 30 dias", f"{br(at_last['pct'])}%",
                               f"Dos {ni(at_last['n'])} usuários criados em {ml(at_m[-1])}, quantos concluíram a 1ª aula em até 30 dias. TTFV mediano: {br(d['ttfv']['mediana_dias'], 0)} dias.",
                               (seta(dv) + " vs. média anterior") if dv is not None else "", spark([at[m]["pct"] for m in at_m]))))
    if m1_last:
        dv = m1_last["m1"] - m1_avg if m1_avg is not None else None
        st_m1 = "ok" if (dv is None or dv >= 0) else ("warn" if dv > -8 else "bad")
        F.append(("mau", farol(st_m1, "Retenção M+1 (coorte)", f"{br(m1_last['m1'])}%",
                               f"Coorte {ml(m1_last['cohort'])}: % que voltou a consumir no mês seguinte." + (f" Média das 3 anteriores: {br(m1_avg)}%." if m1_avg else ""),
                               (seta(dv) + " vs. média") if dv is not None else "", spark(m1))))
    CH = ex.get("churn_usuarios") or []
    ch_f = [r for r in CH if not r["parcial"]]
    ch_p = next((r for r in CH if r["parcial"]), None)
    ch_last = ch_f[-1] if ch_f else None
    ch_avg = float(np.mean([r["pct"] for r in ch_f[-4:-1]])) if len(ch_f) >= 4 else None
    st_ch = "info"
    if ch_last:
        dv = ch_last["pct"] - ch_avg if ch_avg is not None else None
        # aqui subir é ruim: a seta fica vermelha quando o churn aumenta
        st_ch = "info" if dv is None else ("ok" if dv <= 0 else ("warn" if dv <= 5 else "bad"))
        trend = "" if dv is None else (
            f'<span class="{"down" if dv > 0.05 else ("up" if dv < -0.05 else "flat")}">'
            f'{"▲" if dv > 0.05 else ("▼" if dv < -0.05 else "●")} {sinal(dv)} p.p.</span> vs. média dos 3 meses anteriores')
        F.append(("mau", farol(st_ch, f"Churn de usuários · {ml(ch_last['mes'])}", f"{br(ch_last['pct'])}%",
                               f"{ni(ch_last['perdidos'])} dos {ni(ch_last['base'])} que assistiram em {ml(_add_mes(ch_last['mes'], -1))} "
                               f"não assistiram nenhuma aula em {ml(ch_last['mes'])}." + (f" Média dos 3 anteriores: {br(ch_avg)}%." if ch_avg is not None else ""),
                               trend, spark([r["pct"] for r in ch_f], col="var(--bad)"),
                               "Gráfico de churn logo abaixo dos faróis")))
    for nome, S, chave in (("Ao Vivo", AV, "notas"), ("Gravado", GV, "notas")):
        if S["rec"] is None:
            continue
        dv = S["rec"] - S["ant"] if S["ant"] else None
        st_n = "bad" if (dv is not None and dv <= -0.15) or (S["baixa"] or 0) >= 10 else (
            "warn" if (dv is not None and dv <= -0.05) or (S["baixa"] or 0) >= 5 else "ok")
        F.append((chave, farol(st_n, f"Nota {nome} · últimos 3 meses", f"{br(S['rec'], 2)} ★",
                               f"{ml(rec[0])}–{ml(rec[-1])} vs. 3 meses anteriores ({br(S['ant'], 2)}). Notas ≤ 3: {br(S['baixa_ant'])}% → {br(S['baixa'])}%.",
                               (seta(dv, 2, "") + f" · {ni(S['nrec'])} avaliações") if dv is not None else "", spark(S["mens"]))))
    farois = "".join(h for _, h in F)
    st_f = {}
    for aba, h in F:
        st_f.setdefault(aba, []).append(h.split('class="farol ')[1].split('"')[0])
    n_bad, n_warn, n_ok = farois.count("farol bad"), farois.count("farol warn"), farois.count("farol ok")

    # ============== ATENÇÃO / BEM ==============
    cg = {g: (int(_mau(d, ult, g)), int(_mau(d, ant, g))) for g in GRUPOS_CONTEUDO}
    aten, bem = [], []
    if tot_c and baixo / tot_c >= 0.3:
        aten.append(item("bad", f"<b>{baixo} contas ativas ({br(baixo / tot_c * 100)}%) com MAU abaixo de 25%</b> em {ml(ult)}. A conta para de consumir, em mediana, <b>{br(d['lead_time_churn']['mediana_dias'], 0)} dias antes</b> do churn."))
    if nunca_pct >= 10:
        aten.append(item("bad" if nunca_pct >= 20 else "warn", f"<b>{ni(D['nunca_consumiram'])} usuários ativos ({br(nunca_pct)}%) nunca assistiram nenhuma aula.</b>"))
    if abaixo and proj:
        txt = ", ".join(f"{g[0]} ({br(g[3])}% vs. meta {br(g[2])}%)" for g in sorted(abaixo, key=lambda g: g[3] / g[2]))
        aten.append(item("warn", f"<b>PACE por grupo de acesso:</b> {txt} estão abaixo da meta."))
    if AV["ant"] and AV["rec"] and AV["rec"] - AV["ant"] <= -0.05:
        aten.append(item("warn", f"<b>Nota das aulas ao vivo caindo:</b> {br(AV['ant'], 2)} → {br(AV['rec'], 2)} (3 meses vs. 3 anteriores); notas ≤ 3 em {br(AV['baixa'])}%."))
    for g, (a, b) in sorted(cg.items(), key=lambda kv: (kv[1][0] / kv[1][1]) if kv[1][1] else 1):
        if b and a / b - 1 <= -0.15:
            aten.append(item("warn", f"<b>{g} perdeu {br((1 - a / b) * 100, 0)}% dos usuários</b> em {ml(ult)} ({ni(b)} → {ni(a)})."))
        elif b and a / b - 1 >= 0.08:
            bem.append(item("ok", f"<b>{g} cresceu {br((a / b - 1) * 100, 0)}%</b> em usuários em {ml(ult)} ({ni(b)} → {ni(a)})."))
    if ch_last and ch_avg is not None and ch_last["pct"] - ch_avg > 5:
        aten.append(item("bad" if ch_last["pct"] - ch_avg > 10 else "warn",
                         f"<b>Churn de usuários subiu para {br(ch_last['pct'])}%</b> em {ml(ch_last['mes'])} "
                         f"(média dos 3 meses anteriores: {br(ch_avg)}%). {ni(ch_last['perdidos'])} pessoas que assistiram em "
                         f"{ml(_add_mes(ch_last['mes'], -1))} não voltaram."))
    elif ch_last and ch_avg is not None and ch_last["pct"] - ch_avg < -5:
        bem.append(item("ok", f"<b>Churn de usuários caiu para {br(ch_last['pct'])}%</b> em {ml(ch_last['mes'])} "
                              f"(média dos 3 meses anteriores: {br(ch_avg)}%)."))
    if len(mpct) >= 3 and mpct[-1] < mpct[-2] < mpct[-3]:
        aten.append(item("warn", f"<b>MAU caiu 2 meses seguidos:</b> {br(mpct[-3])}% → {br(mpct[-2])}% → {br(mpct[-1])}%."))
    if proj and meta and proj >= meta:
        top_g = max([g for g in gr if g[1] >= 30] or gr, key=lambda g: g[3] or 0)
        bem.insert(0, item("ok", f"<b>{ml(P['mes'])} projeta {br(proj)}% de MAU</b>, acima da meta de {br(meta)}%. Melhor grupo: {top_g[0]} ({br(top_g[3])}%)."))
    if d["ttfv"]["mediana_dias"] is not None and d["ttfv"]["mediana_dias"] <= 14:
        bem.append(item("ok", f"<b>Ativação rápida:</b> mediana de {br(d['ttfv']['mediana_dias'], 0)} dias até a 1ª aula."))
    if GV["ant"] and GV["rec"] and GV["rec"] - GV["ant"] > -0.05:
        bem.append(item("ok", f"<b>Gravado estável em {br(GV['rec'], 2)} ★</b> nos últimos 3 meses."))
    ph["ATENCAO"] = "".join(aten) or item("ok", "Nenhum ponto crítico pelas regras atuais.")
    ph["BEM"] = "".join(bem) or item("info", "Nada se destacou positivamente neste mês.")
    ph["FAROIS"] = farois
    ph["CHURN"] = _churn_html(CH, ch_avg)
    ph["EVOL25"] = _evol25(ex.get("mau25_serie", []))
    ph["PDIPED"] = _pdi_pedidos(ex.get("pdi_pedidos", [])) + _pdi_base(ex.get("pdi_base", []), ex.get("pdi_pedidos", []))
    ct, us = d["contas"], d["usuarios"]
    card = lambda lab, val, sub, cls="": f'<div class="card"><div class="kpi-label">{lab}</div><div class="kpi-value {cls}">{val}</div><div class="kpi-sub">{sub}</div></div>'
    ph["BASE"] = (card("Contas ativas hoje", ni(ct["ativas"]), f"{br(ct['ativas'] / ct['total'] * 100)}% de {ni(ct['total'])} contas", "green")
                  + card("Contas inativas", ni(ct["inativas"]), "sem contrato vigente", "red")
                  + card("Usuários ativos hoje", ni(us["ativos"]), f"{br(us['ativos'] / us['total'] * 100)}% de {ni(us['total'])} usuários · ativos na Waid", "green")
                  + card("Usuários inativos", ni(us["inativos"]), "inativos na Waid", "red"))
    ph["NBAD"], ph["NWARN"], ph["NOK"] = str(n_bad), str(n_warn), str(n_ok)
    resumo = []
    if proj and meta:
        resumo.append(f"{ml(P['mes'])} {'está no ritmo da' if proj >= meta else 'está abaixo da'} meta de MAU (projeção {br(proj)}% vs. {br(meta)}%)")
    if tot_c:
        resumo.append(f"{br(baixo / tot_c * 100, 0)}% das contas ativas usam pouco (MAU &lt; 25%)")
    resumo.append(f"{br(nunca_pct, 0)}% dos usuários ativos nunca assistiram uma aula")
    ph["RESUMO"] = "; ".join(resumo) + "."

    # ============== ABA MAU & RETENÇÃO ==============
    serie = [r for r in d["mau_mes"] if r["mes"] <= d["meta"]["mes_parcial"]][-13:]
    ms = [r["mes"] for r in serie]
    dados_mau = dict(labels=[ml(m) + ("*" if m == d["meta"]["mes_parcial"] else "") for m in ms],
                     ativos=[round(r["pct_ativos"], 2) for r in serie], todos=[round(r["pct_todos"], 2) for r in serie],
                     n_ativos=[r["mau_ativos"] for r in serie], base_ativos=[ativos for _ in serie],
                     n_todos=[r["mau"] for r in serie], base_todos=[ativos + max(r["mau"] - r["mau_ativos"], 0) for r in serie],
                     parcial=ms[-1] == d["meta"]["mes_parcial"])
    graf = ('<div class="chart-wrap tall"><canvas id="mauCanvas"></canvas></div>'
            f'<script type="application/json" id="mauDados">{json.dumps(dados_mau)}</script>')
    coh_rows = ""
    offs = range(0, 7)
    for r in d["cohort_retencao"]:
        cells = ""
        for o in offs:
            v = r.get(f"m{o}")
            mes_alvo = _add_mes(r["cohort"], o)
            if v is None:
                cells += '<td class="n muted">—</td>'
            elif mes_alvo >= d["meta"]["mes_parcial"]:
                cells += f'<td class="n parcial" title="mês ainda em andamento">{br(v, 0)}%*</td>'
            else:
                alpha = min(v / 70, 1) * 0.35
                cells += f'<td class="n" style="background:rgba(30,94,255,{alpha:.2f})">{br(v, 0)}%</td>'
        coh_rows += f'<tr><td>{ml(r["cohort"])}</td><td class="n">{ni(r["tamanho"])}</td>{cells}</tr>'
    volm = pd.DataFrame(d["consumo_mes"]).groupby("mes")["aulas_assistidas"].sum()
    vol_u, vol_a = float(volm.get(ult, 0)), float(volm.get(ant, 0))
    var_vol = (vol_u / vol_a - 1) * 100 if vol_a else None
    st_vol = "info" if var_vol is None else ("ok" if var_vol >= 0 else ("warn" if var_vol > -15 else "bad"))
    vol_s = [float(volm.get(m, 0)) for m in [r["mes"] for r in mm]]
    fr = ex["frequencia"]
    fr_m = list(fr)
    cn = ex["conteudo_novo"]
    cn_m = list(cn)
    k_mau = "".join([
        farol(st_mau, f"MAU (só ativos hoje) · {ml(mm[-1]['mes'])}", f"{br(mpct[-1])}%", f"{ml(mm[-1]['mes'])}. Média 12 meses: {br(np.mean(mpct))}%.", seta(dm) + " vs. mês anterior" if dm is not None else "", spark(mpct)),
        farol("info", f"MAU (com quem saiu depois) · {ml(mm[-1]['mes'])}", f"{br(mm[-1]['pct_todos'])}%", "Inclui quem assistiu no mês e depois foi inativado na Waid. Não perde o histórico.", seta(mm[-1]['pct_todos'] - mm[-2]['pct_todos']) + " vs. mês anterior" if len(mm) >= 2 else "", spark([r["pct_todos"] for r in mm], col="var(--teal)")),
        farol("info", "Tempo até a 1ª aula (TTFV)", f"{br(d['ttfv']['mediana_dias'], 0)} dias", f"Mediana entre cadastro e 1ª aula (n={ni(d['ttfv']['amostra'])}). Média: {br(d['ttfv']['media_dias'])} dias."),
        farol(st_vol, f"Aulas concluídas · {ml(ult)}", ni(vol_u), f"Média dos últimos 12 meses fechados: {ni(d['volume_medio']['media_aulas_por_mes'])} aulas/mês.",
              seta(var_vol, 0, "%") + f" vs. {ml(ant)} ({ni(vol_a)})", spark(vol_s))])
    at_rows = "".join(f'<tr><td>{ml(m)}</td><td class="n">{ni(v["n"])}</td><td class="n"><b>{br(v["pct"])}%</b></td></tr>' for m, v in at.items())
    ph["MAU"] = (f'<div class="farois">{k_mau}</div>'
                 f'<div class="sec"><h2>MAU % mês a mês — duas leituras</h2><span class="n">azul: só quem está ativo na Waid hoje (mesma base do PACE) · verde: inclui quem assistiu e depois saiu · * mês em andamento</span></div>'
                 f'<div class="box">{graf}<p class="note">Passe o mouse sobre o mês para ver quantas pessoas assistiram. Linha tracejada = mês em andamento.</p></div>'
                 f'<div class="cols" style="margin-top:12px"><div class="box tbl"><h3>Retenção por coorte de ativação</h3><table><tr><th>Coorte</th><th class="n">Tamanho</th>{"".join(f"<th class=n>M+{o}</th>" for o in offs)}</tr>{coh_rows}</table>'
                 f'<p class="note">Coorte = mês da 1ª aula concluída. Células com * usam o mês corrente, que ainda não fechou — não compare com as outras.</p></div>'
                 f'<div class="box tbl"><h3>Ativação em 30 dias por mês de cadastro</h3><table><tr><th>Cadastro</th><th class="n">Usuários</th><th class="n">1ª aula em até 30 dias</th></tr>{at_rows}</table>'
                 f'<p class="note">Só entram meses em que todos os usuários já tiveram 30 dias completos.</p></div></div>')
    status_aba["mau"] = pior(st_f.get("mau", []) + [st_mau])

    # ============== NOTAS (dados p/ JS) ==============
    ph["REV"] = json.dumps(rev_rows, ensure_ascii=False, separators=(",", ":"))
    status_aba["notas"] = pior(st_f.get("notas", ["info"]))

    # ============== CONSUMO POR GRUPO ==============
    ph["CONSUMO"], status_aba["consumo"] = _consumo(d, ex, ult, ant)

    # ============== CONTAS ==============
    ph["CONTAS"], status_aba["contas"] = _contas(d, ex, C, ult)

    # ============== DORMENTES ==============
    ph["DORM"], ph["DLIST"], status_aba["dorm"] = _dormentes(d)

    # ============== QUALIDADE ==============
    ph["QUAL"] = _qualidade(d, ex, rev_rows)

    status_aba["geral"] = "bad" if n_bad else ("warn" if n_warn else "ok")
    for k in ("geral", "pace", "mau", "notas", "consumo", "contas", "dorm"):
        ph["SD_" + k.upper()] = status_aba.get(k, "info")
    return ph


def _seta_inv(v):
    """seta() com as cores invertidas: aqui cair é bom."""
    return seta(v).replace('class="up"', 'class="tmp"').replace('class="down"', 'class="up"').replace('class="tmp"', 'class="down"')


def _evol25(S):
    """Evolução do % de contas ativas com MAU abaixo de 25% (Visão geral, pedido do Gui 19/11)."""
    if len(S) < 2:
        return ""
    meses = [r["mes"] for r in S]
    graf = linechart(meses, [("Contas < 25%", "var(--bad)", [r["pct"] for r in S])], lo=0, w=560, h=330)
    u, a = S[-1], S[-2]
    d = u["pct"] - a["pct"]
    txt = ("melhorou" if d < 0 else "piorou" if d > 0 else "ficou igual")
    linhas = "".join(f'<tr><td>{ml(r["mes"])}</td><td class="n">{ni(r["contas"])}</td><td class="n">{ni(r["baixo"])}</td><td class="n"><b>{br(r["pct"])}%</b></td>'
                     f'<td class="n">{"—" if i == 0 else _seta_inv(r["pct"] - S[i - 1]["pct"])}</td></tr>' for i, r in enumerate(S))
    return (f'<div class="sec"><h2>Contas com MAU abaixo de 25% — evolução</h2><span class="n">contas ativas hoje com usuário ativo, com a base de cada mês · quanto menor, melhor · '
            f'{ml(u["mes"])} {txt} {br(abs(d))} p.p. vs. {ml(a["mes"])}</span></div>'
            f'<div class="cols"><div class="box">{graf}</div><div class="box tbl"><table><tr><th>Mês</th><th class="n">Contas</th><th class="n">MAU &lt; 25%</th><th class="n">% das contas</th><th class="n">vs. mês anterior</th></tr>{linhas}</table>'
            f'<p class="note">Só meses fechados. Contas que deram churn no caminho não entram, por isso os meses antigos têm menos contas.</p></div></div>')


PDIV_CSS = """<style>
.pdiv .kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-bottom:12px}
.pdiv .k{background:var(--panel);border-radius:var(--radius);box-shadow:0 1px 2px rgba(11,30,61,.05),0 2px 8px rgba(11,30,61,.05);padding:16px 18px}
.pdiv .k .l{font-size:12.5px;color:var(--ink-2);font-weight:500}.pdiv .k .v{font-size:30px;font-weight:700;letter-spacing:-.02em;margin:4px 0 2px;font-variant-numeric:tabular-nums}
.pdiv .k .v small{font-size:14px;color:var(--muted);font-weight:500}.pdiv .k .d{font-size:12.5px;color:var(--muted)}.pdiv .k.bad .v{color:var(--bad)}
.pdiv .grid2{display:grid;grid-template-columns:minmax(0,1.9fr) minmax(0,1fr);gap:12px;margin-bottom:12px}
.pdiv .bx{background:var(--panel);border-radius:var(--radius);box-shadow:0 1px 2px rgba(11,30,61,.05),0 2px 8px rgba(11,30,61,.05);padding:18px 20px;min-width:0}
.pdiv .bh{display:flex;justify-content:space-between;align-items:baseline;gap:8px;margin-bottom:12px;flex-wrap:wrap}.pdiv h3{font-size:15px;margin:0}
.pdiv .sb{color:var(--muted);font-size:13px;font-weight:400}
.pdiv table{width:100%;border-collapse:collapse}.pdiv th{font-size:11.5px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);font-weight:600;text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);white-space:nowrap}
.pdiv td{padding:10px;border-bottom:1px solid var(--line);vertical-align:middle}.pdiv tr:last-child td{border-bottom:0}
.pdiv .n{text-align:right;font-variant-numeric:tabular-nums}
.pdiv .csm tr.r{cursor:pointer}.pdiv .csm tr.r:hover td{background:var(--panel-2)}.pdiv .csm tr.sel td{background:var(--blue-soft)}
.pdiv .bar{display:flex;height:10px;border-radius:999px;overflow:hidden;background:var(--panel-2);min-width:60px;flex:1}
.pdiv .bar i{display:block;height:100%}.pdiv .bar i+i{border-left:2px solid #fff}
.pdiv .fila{display:flex;align-items:center;gap:10px}.pdiv .fila b{min-width:22px;text-align:right;font-variant-numeric:tabular-nums}
.pdiv .c-bad{background:var(--bad)}.pdiv .c-ok{background:var(--blue)}.pdiv .c-warn{background:#E0A43A}
.pdiv .pill{display:inline-flex;align-items:center;padding:2px 9px;border-radius:999px;font-size:12px;font-weight:600;white-space:nowrap}
.pdiv .p-bad{background:var(--bad-bg);color:var(--bad)}.pdiv .p-ok{background:var(--ok-bg);color:var(--ok)}.pdiv .p-warn{background:var(--warn-bg);color:var(--warn)}.pdiv .p-mut{background:var(--panel-2);color:var(--ink-2)}.pdiv .p-blue{background:var(--blue-soft);color:var(--blue)}
.pdiv .leg{display:flex;gap:14px;font-size:12px;color:var(--ink-2);flex-wrap:wrap}.pdiv .leg span{display:inline-flex;align-items:center;gap:6px}.pdiv .leg i{width:10px;height:10px;border-radius:3px;display:inline-block}
.pdiv .tabs{display:flex;gap:6px;flex-wrap:wrap}.pdiv .tabs button{font:inherit;font-size:13px;border:0;background:var(--panel-2);color:var(--ink-2);padding:6px 12px;border-radius:999px;cursor:pointer;font-weight:500}
.pdiv .tabs button.on{background:var(--ink);color:#fff}.pdiv .tabs button b{font-weight:700;margin-left:4px}
.pdiv .idade{display:flex;align-items:center;gap:8px;justify-content:flex-end}.pdiv .idade .t{position:relative;width:90px;height:6px;background:var(--panel-2);border-radius:999px}
.pdiv .idade .t i{position:absolute;left:0;top:0;height:100%;border-radius:999px}.pdiv .idade .t s{position:absolute;top:-3px;width:2px;height:12px;background:var(--ink-2);opacity:.5}
.pdiv .nm small,.pdiv .small{display:block;color:var(--muted);font-size:12px}
.pdiv .tblw{overflow-x:auto}.pdiv .lst{max-height:560px;overflow:auto}
.pdiv .filtro{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:10px}
.pdiv .limpar{font:inherit;font-size:12.5px;border:0;background:none;color:var(--blue);cursor:pointer;padding:0}
@media(max-width:900px){.pdiv .kpis{grid-template-columns:repeat(2,minmax(0,1fr))}.pdiv .grid2{grid-template-columns:minmax(0,1fr)}}
</style>"""

PDIV_JS = r"""<script>
(function(){
const D=__PDIV__.map(r=>({dia:r[0],emp:r[1]||'—',quem:r[2]||'—',tipo:r[3]||'',csm:r[4]||'Sem CSM',aluno:r[5],apr:r[6],d:r[7]==null?0:r[7],st:r[8]||''}));
const SLA=2,$=id=>document.getElementById(id);
const atr=r=>r.st.startsWith('Atrasado'),feito=r=>r.st.startsWith('Feito'),canc=r=>r.st==='Cancelado',agu=r=>r.st==='Aguardando cliente';
const aberto=r=>!feito(r)&&!canc(r),noprazo=r=>aberto(r)&&!atr(r)&&!agu(r);
const br=(v,c=1)=>Number(v).toLocaleString('pt-BR',{minimumFractionDigits:c,maximumFractionDigits:c});
const dm=s=>s.slice(8,10)+'/'+s.slice(5,7);
const med=a=>{if(!a.length)return null;const s=a.slice().sort((x,y)=>x-y),m=s.length>>1;return s.length%2?s[m]:(s[m-1]+s[m])/2;};
const S={tab:'atr',csm:''};
function kpis(){const A=D.filter(aberto),at=A.filter(atr),F=D.filter(feito),fp=F.filter(r=>r.st==='Feito no prazo'),old=at.length?Math.max(...at.map(r=>r.d)):0,m=med(F.map(r=>r.d));
 const k=(l,v,d,c='')=>'<div class="k '+c+'"><div class="l">'+l+'</div><div class="v">'+v+'</div><div class="d">'+d+'</div></div>';
 $('pdvK').innerHTML=k('Na fila agora',A.length,at.length+' atrasados · '+A.filter(noprazo).length+' no prazo · '+A.filter(agu).length+' aguardando cliente')+
  k('Atrasados',at.length+' <small>de '+A.length+'</small>',at.length?'o mais antigo está há '+br(old)+' dias sem PDI aprovado':'nenhum pedido fora do prazo',at.length?'bad':'')+
  k('Aprovados no prazo',F.length?Math.round(fp.length/F.length*100)+'%':'—',fp.length+' de '+F.length+' PDIs aprovados saíram em até 2 dias')+
  k('Tempo até a aprovação',(m==null?'—':br(m))+' <small>dias</small>','mediana dos PDIs aprovados');}
function csm(){const C=[...new Set(D.filter(r=>!canc(r)).map(r=>r.csm))];
 const R=C.map(c=>{const L=D.filter(r=>r.csm===c),A=L.filter(aberto),at=A.filter(atr),F=L.filter(feito),fp=F.filter(r=>r.st==='Feito no prazo');
  return {c,A,at,np:A.filter(noprazo),ag:A.filter(agu),F,fp,old:at.length?Math.max(...at.map(r=>r.d)):0,med:med(F.map(r=>r.d))};}).sort((a,b)=>b.at.length-a.at.length||b.old-a.old||b.A.length-a.A.length);
 const mx=Math.max(...R.map(r=>r.A.length),1),sb=t=>'<span class="sb">'+t+'</span>';
 const sit=r=>r.at.length>=3||r.old>5?'<span class="pill p-bad">Gargalo</span>':r.at.length?'<span class="pill p-warn">Atenção</span>':'<span class="pill p-ok">Em dia</span>';
 $('pdvC').innerHTML='<tr><th>CSM</th><th>Fila em aberto</th><th class="n">Atrasados</th><th class="n">Mais antigo</th><th class="n">Aprovados no prazo</th><th class="n">Mediana</th><th>Situação</th></tr>'+
  R.map(r=>'<tr class="r'+(S.csm===r.c?' sel':'')+'" data-c="'+r.c.replace(/"/g,'')+'"><td><b>'+r.c+'</b></td>'+
   '<td><div class="fila"><b>'+r.A.length+'</b><div class="bar"><i class="c-bad" style="width:'+(r.at.length/mx*100)+'%"></i><i class="c-ok" style="width:'+(r.np.length/mx*100)+'%"></i><i class="c-warn" style="width:'+(r.ag.length/mx*100)+'%"></i></div></div></td>'+
   '<td class="n">'+(r.at.length?'<b style="color:var(--bad)">'+r.at.length+'</b>':sb('0'))+'</td><td class="n">'+(r.old?br(r.old)+' d':sb('—'))+'</td>'+
   '<td class="n">'+(r.F.length?r.fp.length+' de '+r.F.length+'<span class="small">'+Math.round(r.fp.length/r.F.length*100)+'%</span>':sb('—'))+'</td>'+
   '<td class="n">'+(r.med==null?sb('—'):br(r.med)+' d')+'</td><td>'+sit(r)+'</td></tr>').join('');
 document.querySelectorAll('#pdvC tr.r').forEach(tr=>tr.onclick=()=>{S.csm=S.csm===tr.dataset.c?'':tr.dataset.c;render();});}
function semanas(){const seg=s=>{const d=new Date(s+'T12:00:00');d.setDate(d.getDate()-((d.getDay()+6)%7));return d.toISOString().slice(0,10);};
 const W={},g=k=>W[k]=W[k]||{e:0,a:0};D.filter(r=>!canc(r)).forEach(r=>{g(seg(r.dia)).e++;if(r.apr)g(seg(r.apr)).a++;});
 const K=Object.keys(W).sort().slice(-6);if(!K.length){$('pdvS').innerHTML='';return;}
 const mx=Math.max(...K.map(k=>Math.max(W[k].e,W[k].a)),1),wd=340,h=170,bw=(wd-20)/K.length,b=bw*.32;
 let s='<svg viewBox="0 0 '+wd+' '+(h+24)+'" width="100%" role="img" aria-label="Pedidos e aprovações por semana">';
 K.forEach((k,i)=>{const x=10+i*bw+bw*.16,e=W[k].e/mx*(h-20),a=W[k].a/mx*(h-20);
  s+='<rect x="'+x+'" y="'+(h-e)+'" width="'+b+'" height="'+e+'" rx="3" fill="#B9C6DB"><title>'+W[k].e+' pedidos</title></rect><rect x="'+(x+b+2)+'" y="'+(h-a)+'" width="'+b+'" height="'+a+'" rx="3" fill="#1E5EFF"><title>'+W[k].a+' aprovados</title></rect>'+
   '<text x="'+(x+b/2)+'" y="'+(h-e-4)+'" font-size="10.5" text-anchor="middle" fill="#3D5373">'+W[k].e+'</text><text x="'+(x+b*1.5+2)+'" y="'+(h-a-4)+'" font-size="10.5" text-anchor="middle" fill="#3D5373">'+W[k].a+'</text>'+
   '<text x="'+(10+i*bw+bw/2)+'" y="'+(h+16)+'" font-size="10.5" text-anchor="middle" fill="#6B7F9E">'+dm(k)+'</text>';});
 $('pdvS').innerHTML=s+'<line x1="0" x2="'+wd+'" y1="'+h+'" y2="'+h+'" stroke="rgba(11,30,61,.15)"/></svg>';
 const u=K.slice(-2).reduce((t,k)=>({e:t.e+W[k].e,a:t.a+W[k].a}),{e:0,a:0});
 $('pdvSN').textContent='Últimas 2 semanas: entraram '+u.e+' pedidos e saíram '+u.a+' PDIs aprovados. Semana começa na segunda.';}
function lista(){const base=D.filter(r=>!S.csm||r.csm===S.csm);
 const T=[['atr','Atrasados',atr],['np','No prazo',noprazo],['agu','Aguardando cliente',agu],['feito','Aprovados',feito],['canc','Cancelados',canc]];
 $('pdvT').innerHTML=T.map(t=>'<button type="button" data-t="'+t[0]+'" class="'+(S.tab===t[0]?'on':'')+'">'+t[1]+'<b>'+base.filter(t[2]).length+'</b></button>').join('');
 document.querySelectorAll('#pdvT button').forEach(b=>b.onclick=()=>{S.tab=b.dataset.t;render();});
 $('pdvQ').innerHTML=S.csm?'Mostrando só <b style="color:var(--ink)">'+S.csm+'</b> · <button class="limpar" type="button" id="pdvLp">ver todos os CSMs</button>':'Todos os CSMs';
 if($('pdvLp'))$('pdvLp').onclick=()=>{S.csm='';render();};
 const L=base.filter(T.find(t=>t[0]===S.tab)[2]).sort((a,b)=>S.tab==='feito'?String(b.apr).localeCompare(String(a.apr)):b.d-a.d);
 const cor=r=>atr(r)||r.st==='Feito com atraso'?'var(--bad)':agu(r)?'#E0A43A':'var(--blue)';
 const pill=r=>atr(r)||r.st==='Feito com atraso'?'p-bad':agu(r)?'p-warn':r.st==='Feito no prazo'?'p-ok':canc(r)?'p-mut':'p-blue';
 const mxd=Math.max(6,...L.map(r=>r.d));
 $('pdvL').innerHTML='<tr><th>Empresa</th><th>Quem pediu</th><th>CSM</th><th class="n">Pedido</th><th class="n">'+(S.tab==='feito'?'Até aprovar':'Esperando há')+'</th><th>Status</th></tr>'+
  (L.length?L.map(r=>'<tr><td class="nm"><b>'+r.emp+'</b><small>'+(r.aluno?'botão "Quero um PDI" na Waid':'Cockpit / painel do PF')+'</small></td><td>'+r.quem+'<span class="small">'+r.tipo+'</span></td><td>'+r.csm+'</td><td class="n">'+dm(r.dia)+'</td>'+
   '<td class="n"><div class="idade"><span>'+br(r.d)+' d'+(r.apr?'<span class="small">em '+dm(r.apr)+'</span>':'')+'</span><div class="t"><i style="width:'+Math.min(100,r.d/mxd*100)+'%;background:'+cor(r)+'"></i><s style="left:'+(SLA/mxd*100)+'%"></s></div></div></td>'+
   '<td><span class="pill '+pill(r)+'">'+r.st+'</span></td></tr>').join(''):'<tr><td colspan="6" class="sb">Nenhum pedido aqui.</td></tr>');}
function render(){kpis();csm();semanas();lista();}
render();
})();
</script>"""


def _pdi_pedidos(P):
    """Pedidos de PDI por CSM (fila, atrasados, prazo), entrada x aprovacao por semana e lista em abas. SLA de 2 dias corridos.
    Pedido do Gui 30/11; visao por CSM 03/12. So empresa, CSM e tipo de quem pediu: este repositorio e publico."""
    if not P:
        return ""
    def dia(v):
        if v is None or (isinstance(v, float) and np.isnan(v)) or v == "":
            return None
        t = pd.to_datetime(v, utc=True, errors="coerce", format="ISO8601")
        return None if pd.isna(t) else t.tz_convert("America/Sao_Paulo").strftime("%Y-%m-%d")
    def num(v):
        try:
            f = float(v)
            return None if np.isnan(f) else round(f, 1)
        except (TypeError, ValueError):
            return None
    dados = []
    for r in P:
        d0 = dia(r.get("pedido_em"))
        if not d0:
            continue
        quem = str(r.get("quem_pediu") or "—").replace("Admin_pipelovers", "Time PipeLovers")
        apr = dia(r.get("aprovado_em"))
        dados.append([d0, r.get("empresa") or "—", quem, r.get("tipo") or "", (r.get("csm") or "").split(" ")[0],
                      str(r.get("canal") or "").startswith("Aluno"), apr,
                      num(r.get("dias_ate_aprovacao") if apr else r.get("dias_corridos")), r.get("status") or ""])
    dados.sort(key=lambda x: x[0])
    js = PDIV_JS.replace("__PDIV__", json.dumps(dados, ensure_ascii=False).replace("</", "<\\/"))
    return (PDIV_CSS +
            '<div class="sec"><h2>Pedidos de PDI</h2><span class="n">prazo combinado: PDI aprovado em até 2 dias (corridos) do pedido · pedidos pelo Cockpit, painel do PF e botão "Quero um PDI" da Waid</span></div>'
            '<div class="pdiv"><div class="kpis" id="pdvK"></div><div class="grid2">'
            '<div class="bx"><div class="bh"><h3>Por CSM <span class="sb">· clique para ver a lista da pessoa</span></h3>'
            '<div class="leg"><span><i class="c-bad"></i>Atrasado</span><span><i class="c-ok"></i>No prazo</span><span><i class="c-warn"></i>Aguardando cliente</span></div></div>'
            '<div class="tblw"><table class="csm" id="pdvC"></table></div>'
            '<p class="note">Fila = pedidos sem PDI aprovado. Aprovados no prazo = PDI aprovado em até 2 dias. Gargalo = 3 ou mais atrasados, ou algum esperando há mais de 5 dias. Cancelados ficam fora.</p></div>'
            '<div class="bx"><div class="bh"><h3>Entrada x aprovação</h3><span class="sb">por semana</span></div><div id="pdvS"></div>'
            '<div class="leg" style="margin-top:8px"><span><i style="background:#B9C6DB"></i>Pedidos que entraram</span><span><i class="c-ok"></i>PDIs aprovados</span></div><p class="note" id="pdvSN"></p></div></div>'
            '<div class="bx"><div class="filtro"><div class="tabs" id="pdvT"></div><div id="pdvQ" class="sb"></div></div><div class="tblw lst"><table id="pdvL"></table></div>'
            '<p class="note">Pedido de time conta a 1ª aprovação na empresa depois do pedido, ou o "feito" marcado pelo CS. Nomes e e-mails ficam fora daqui; o detalhe por pessoa está na aba Pedidos de PDI do Cockpit de CS.</p></div></div>'
            + js)


def _pdi_base(B, P, semanas=6):
    """Linha de base da automacao do PDI (Gui, 08/12): pedidos do botao da Waid que viram rascunho em ate 1 dia,
    PDI individual aprovado sem mudar o conteudo, descartes e tempo ate aprovar, por semana.
    A linha de status da propria aprovacao nao conta como mudanca. So agregados: este repositorio e publico."""
    if not B and not P:
        return ""
    tz = "America/Sao_Paulo"
    def ts(v):
        if v is None or (isinstance(v, float) and np.isnan(v)) or v == "":
            return None
        t = pd.to_datetime(v, utc=True, errors="coerce", format="ISO8601")
        return None if pd.isna(t) else t.tz_convert(tz)
    def seg(t):
        d = t.normalize() - pd.Timedelta(days=t.weekday())
        return d.strftime("%Y-%m-%d")
    hoje = pd.Timestamp.now(tz=tz)
    ini = (hoje.normalize() - pd.Timedelta(days=hoje.weekday() + 7 * (semanas - 1)))
    W = {(ini + pd.Timedelta(days=7 * i)).strftime("%Y-%m-%d"): dict(ped=0, r1=0, rasc=0, ind=0, apr=0, semmud=0, desc=0, horas=[]) for i in range(semanas)}
    for r in P or []:
        if not str(r.get("canal") or "").startswith("Aluno") or r.get("status") == "Cancelado":
            continue
        t0 = ts(r.get("pedido_em"))
        if t0 is None or seg(t0) not in W:
            continue
        w = W[seg(t0)]; w["ped"] += 1
        te = ts(r.get("entregue_em"))
        if te is not None:
            w["rasc"] += 1
            if te - t0 <= pd.Timedelta(days=1):
                w["r1"] += 1
    for r in B or []:
        if r.get("tipo") != "individual":
            continue
        t0 = ts(r.get("criado_em"))
        if t0 is None or seg(t0) not in W:
            continue
        w = W[seg(t0)]; w["ind"] += 1
        if r.get("status") == "approved":
            w["apr"] += 1
            if r.get("aprovado_sem_mudar_conteudo") is True:
                w["semmud"] += 1
            h = r.get("horas_ate_aprovar")
            if h is not None and not (isinstance(h, float) and np.isnan(h)):
                w["horas"].append(float(h))
        elif r.get("status") == "discarded":
            w["desc"] += 1
    tot = {k: sum(w[k] for w in W.values()) for k in ("ped", "r1", "rasc", "ind", "apr", "semmud", "desc")}
    horas = [h for w in W.values() for h in w["horas"]]
    pc = lambda a, b: None if not b else round(100 * a / b)
    fmt = lambda v: "—" if v is None else f"{v}%"
    def med(L):
        if not L:
            return "—"
        m = float(np.median(L))
        return f"{br(m, 1)} h" if m < 48 else f"{br(m / 24, 1)} dias"
    def farol(v, meta, inv=False):
        if v is None:
            return ""
        ok = v <= meta if inv else v >= meta
        return " ok" if ok else " bad"
    p_r1, p_sm, p_ds = pc(tot["r1"], tot["ped"]), pc(tot["semmud"], tot["apr"]), pc(tot["desc"], tot["ind"])
    k = lambda cls, lab, val, sub: f'<div class="k{cls}"><div class="l">{lab}</div><div class="v">{val}</div><div class="d">{sub}</div></div>'
    kp = (k(farol(p_r1, 90), "Pedido do botão com rascunho em até 1 dia", fmt(p_r1), f'{tot["r1"]} de {tot["ped"]} pedidos · meta 90%')
          + k(farol(p_sm, 80), "PDI individual aprovado sem mudar o conteúdo", fmt(p_sm), f'{tot["semmud"]} de {tot["apr"]} aprovados · meta 80%')
          + k(farol(p_ds, 10, inv=True), "PDI individual descartado", fmt(p_ds), f'{tot["desc"]} de {tot["ind"]} gerados · meta abaixo de 10%')
          + k("", "Mediana até aprovar (individual)", med(horas), "da geração à aprovação"))
    lin = "".join(
        f'<tr><td>{pd.Timestamp(s).strftime("%d/%m")}</td><td class="n">{w["ped"]}</td><td class="n">{w["r1"]}</td><td class="n">{w["ind"]}</td>'
        f'<td class="n">{w["apr"]}</td><td class="n">{fmt(pc(w["semmud"], w["apr"]))}</td><td class="n">{w["desc"]}</td><td class="n">{med(w["horas"])}</td></tr>'
        for s, w in W.items())
    return ('<style>.pdiv .k.ok .v{color:var(--ok)}</style>'
            '<div class="sec"><h2>Base da automação do PDI</h2><span class="n">últimas ' + str(semanas) + ' semanas · linha de base antes do rascunho automático · metas do piloto</span></div>'
            '<div class="pdiv"><div class="kpis">' + kp + '</div>'
            '<div class="bx"><div class="tblw"><table><thead><tr><th>Semana de</th><th class="n">Pedidos do botão</th><th class="n">Rascunho em 1 dia</th>'
            '<th class="n">PDIs individuais gerados</th><th class="n">Aprovados</th><th class="n">Sem mudar conteúdo</th><th class="n">Descartados</th><th class="n">Mediana até aprovar</th></tr></thead>'
            '<tbody>' + lin + '</tbody></table></div>'
            '<p class="note">Pedido do botão = "Quero um PDI" da Waid, sem cancelados; rascunho = 1º PDI criado depois do pedido. '
            '"Sem mudar conteúdo" = aprovado sem troca, inclusão ou remoção de aula, edição de texto ou ajuste pela IA antes da aprovação '
            '(o registro da própria aprovação e a correção de nome ou cargo não contam). Semana pela data do pedido ou da geração do PDI. Fonte: vw_pdi_base_automacao.</p></div></div>')


def _churn_html(CH, ch_avg):
    """Bloco da Visão Geral: gráfico de colunas (voltaram x perdidos) + leitura do mês."""
    if not CH:
        return '<div class="box"><div class="empty">Ainda não há meses suficientes para calcular o churn de usuários.</div></div>'
    fech = [r for r in CH if not r["parcial"]]
    p = next((r for r in CH if r["parcial"]), None)
    dados = dict(labels=[ml(r["mes"]) + ("*" if r["parcial"] else "") for r in CH],
                 base=[r["base"] for r in CH], voltaram=[r["voltaram"] for r in CH],
                 perdidos=[r["perdidos"] for r in CH], pct=[r["pct"] for r in CH],
                 anterior=[ml(_add_mes(r["mes"], -1)) for r in CH], parcial=bool(p))
    leitura = ""
    if fech:
        u = fech[-1]
        leitura = (f'<b>{ml(u["mes"])}:</b> de {ni(u["base"])} pessoas que assistiram em {ml(_add_mes(u["mes"], -1))} e continuavam com acesso, '
                   f'{ni(u["voltaram"])} voltaram e <b>{ni(u["perdidos"])} não voltaram ({br(u["pct"])}%)</b>.'
                   + (f' Ficaram fora da base {ni(u["sem_acesso"])} pessoas que perderam o acesso (empresa cancelou ou acesso removido).'
                      if u.get("sem_acesso") else '')
                   + (f' Média dos 3 meses anteriores: {br(ch_avg)}%.' if ch_avg is not None else ''))
    if p:
        comp = (f' No mesmo ponto de {ml(p["mesmo_ponto_mes"])} (até o dia {p["dia"]}), a perda parcial era {br(p["mesmo_ponto_pct"])}%.'
                if p.get("mesmo_ponto_pct") is not None else '')
        leitura += (f'<br><b>{ml(p["mes"])} (em andamento):</b> até agora {ni(p["voltaram"])} de {ni(p["base"])} voltaram, '
                    f'perda parcial de {br(p["pct"])}%.{comp}')
    return ('<div class="box">'
            f'<p class="churn-lead">{leitura}</p>'
            '<div class="chart-wrap tall"><canvas id="churnCanvas"></canvas></div>'
            f'<script type="application/json" id="churnDados">{json.dumps(dados, ensure_ascii=False)}</script>'
            '<p class="note">Cada coluna é a base de quem concluiu ao menos 1 aula no mês anterior e ainda tinha acesso no mês '
            '(saem da base as pessoas de empresas que cancelaram, que já entram no churn de contas, e quem teve o acesso '
            'removido; a data de remoção é registrada desde out/26). Azul = voltou e assistiu '
            'algo no mês, vermelho = não voltou. O número em cima é o % perdido. * mês em andamento: a perda ainda cai até o '
            'fim do mês, então compare com “no mesmo ponto do mês passado”, não com os meses fechados.</p></div>')


def _add_mes(m, n):
    y, mo = int(m[:4]), int(m[5:]) - 1 + n
    y += mo // 12
    return f"{y}-{mo % 12 + 1:02d}"


def _mau(d, mes, g):
    for r in d["mau_grupo_mes"]:
        if r["mes"] == mes and r["grupo"] == g:
            return r["mau"]
    return 0


def _consumo(d, ex, ult, ant):
    meses_f = [r["mes"] for r in d["mau_mes"] if r["mes"] < d["meta"]["mes_parcial"]]
    tres = meses_f[-4:-1]
    doze = meses_f[-12:]
    cm = pd.DataFrame(d["consumo_mes"])
    vol_html = _volume_aulas(cm, d["meta"]["mes_parcial"], ult, ant)
    au = cm.groupby(["mes", "grupo"])["aulas_assistidas"].sum()
    av = cm[cm["tipo"] == "Ao Vivo"].groupby(["mes", "grupo"])["aulas_assistidas"].sum()
    G = []
    for g in GRUPOS_CONTEUDO:
        u = lambda m: float(_mau(d, m, g))
        a = lambda m: float(au.get((m, g), 0))
        v = lambda m: float(av.get((m, g), 0))
        u3 = np.mean([u(m) for m in tres]) if tres else 0
        a3, uu3 = sum(a(m) for m in tres), sum(u(m) for m in tres)
        G.append(dict(grupo=g, usuarios=u(ult), ant=u(ant), u3=u3, aulas=a(ult), aulas_ant=a(ant), aulas12=sum(a(m) for m in doze),
                      var_mes=(u(ult) / u(ant) - 1) * 100 if u(ant) else None, var_3m=(u(ult) / u3 - 1) * 100 if u3 else None,
                      apu=a(ult) / u(ult) if u(ult) else None, apu3=a3 / uu3 if uu3 else None,
                      vivo=v(ult) / a(ult) * 100 if a(ult) else None, vivo3=sum(v(m) for m in tres) / a3 * 100 if a3 else None,
                      serie=[u(m) for m in doze], parcial=u(d["meta"]["mes_parcial"])))
    sts = []
    cards = []
    for g in sorted(G, key=lambda g: g["var_3m"] if g["var_3m"] is not None else 0):
        st = "info" if g["var_3m"] is None else ("bad" if g["var_3m"] <= -15 else ("warn" if g["var_3m"] <= -5 else "ok"))
        sts.append(st)
        tops = ex["top_aulas"].get(g["grupo"], [])
        tl = "".join(f'<li><span class="tt">{esc(t["aula"][:70])}</span><b>{ni(t["usuarios"])}</b>{seta(t["usuarios"] - t["ant"], 0, "") if t["ant"] else "<span class=tag>nova</span>"}</li>' for t in tops)
        cards.append(
            f'<div class="farol {st}"><div class="f-top"><span class="f-label">{g["grupo"]}</span>{chip(st)}</div>'
            f'<div class="f-val">{ni(g["usuarios"])} <small>usuários em {ml(ult)}</small></div>'
            f'<div class="f-trend">{seta(g["var_mes"], 0, "%")} vs. {ml(ant)} · {seta(g["var_3m"], 0, "%")} vs. média 3m</div>'
            f'{spark(g["serie"])}'
            f'<div class="mini-kv"><span>Aulas concluídas em {ml(ult)}</span><b>{ni(g["aulas"])}</b><span class="muted">{seta((g["aulas"] / g["aulas_ant"] - 1) * 100 if g["aulas_ant"] else None, 0, "%")} · 12m {ni(g["aulas12"])}</span></div>'
            f'<div class="mini-kv"><span>Aulas por usuário</span><b>{br(g["apu"])}</b><span class="muted">média 3m {br(g["apu3"])}</span></div>'
            f'<div class="mini-kv"><span>% das aulas ao vivo</span><b>{br(g["vivo"], 0)}%</b><span class="muted">média 3m {br(g["vivo3"], 0)}%</span></div>'
            f'<div class="mini-kv"><span>Top aulas do mês (usuários)</span><b></b></div><ul class="toplist">{tl or "<li class=muted>—</li>"}</ul>'
            f'<div class="f-sub">{ml(d["meta"]["mes_parcial"])} até agora: {ni(g["parcial"])} usuários</div></div>')
    ins = []
    for g in sorted([g for g in G if (g["var_3m"] or 0) <= -10], key=lambda g: g["var_3m"]):
        ins.append(item("bad", f'<b>{g["grupo"]}</b> está {br(abs(g["var_3m"]), 0)}% abaixo da média dos últimos 3 meses ({ni(g["usuarios"])} vs. {ni(g["u3"])} usuários).'))
    for g in G:
        if g["apu"] and g["apu3"] and g["apu"] / g["apu3"] - 1 <= -0.1:
            ins.append(item("warn", f'<b>{g["grupo"]}</b>: cada usuário assistiu menos aulas ({br(g["apu"])} vs. {br(g["apu3"])}). Mais gente experimentando, menos profundidade.'))
    mix = sorted([g for g in G if g["vivo"] is not None and g["vivo3"] is not None and g["vivo"] - g["vivo3"] >= 10], key=lambda g: -(g["vivo"] - g["vivo3"]))[:2]
    for g in mix:
        ins.append(item("info", f'<b>{g["grupo"]}</b> (maior mudança de formato): o ao vivo passou a pesar {br(g["vivo"], 0)}% das aulas (era {br(g["vivo3"], 0)}%).'))
    for g in sorted([g for g in G if (g["var_mes"] or 0) >= 5], key=lambda g: -g["var_mes"]):
        ins.append(item("ok", f'<b>{g["grupo"]}</b> cresceu {br(g["var_mes"], 0)}% vs. {ml(ant)} ({ni(g["ant"])} → {ni(g["usuarios"])}).'))
    linha = lambda r: f'<tr><td>{esc(r["aula"][:90])}</td><td>{esc(r["grupo"])}</td><td class="n">{ni(r["b"])}</td><td class="n"><b>{ni(r["a"])}</b></td><td class="n">{seta(r["a"] - r["b"], 0, "")}</td></tr>'
    cab = f'<tr><th>Aula</th><th>Grupo</th><th class="n">{ml(ant)}</th><th class="n">{ml(ult)}</th><th class="n">Var.</th></tr>'
    cn = ex["conteudo_novo"]
    html_ = (vol_html +
             f'<div class="sec"><h2>Leitura do mês ({ml(ult)}, último fechado)</h2><span class="n">gerada pelas regras · compara com o mês anterior e com a média dos 3 meses antes</span></div>'
             f'<div class="box"><ul class="alerts">{"".join(ins) or item("ok", "Nenhuma mudança relevante.")}</ul></div>'
             f'<div class="sec"><h2>Por grupo de conteúdo</h2><span class="n">ordenado do mais em queda para o mais em alta · linha = usuários únicos nos últimos 12 meses</span></div>'
             f'<div class="farois">{"".join(cards)}</div>'
             f'<p class="note">Status: ▼ crítico se os usuários do mês estão 15%+ abaixo da média de 3 meses; ● atenção se 5–15% abaixo. “Aulas por usuário” mede profundidade.</p>'
             f'<div class="cols" style="margin-top:12px"><div class="box tbl"><h3>{chip("ok", "Em alta")} Aulas que mais ganharam usuários</h3><table>{cab}{"".join(linha(r) for r in ex["alta"]) or "<tr><td class=muted>—</td></tr>"}</table></div>'
             f'<div class="box tbl"><h3>{chip("bad", "Em queda")} Aulas que mais perderam usuários</h3><table>{cab}{"".join(linha(r) for r in ex["queda"]) or "<tr><td class=muted>—</td></tr>"}</table></div></div>'
             '')
    return html_, pior(sts)


CORES_GRUPO = {"Pré-Vendas": "#1E5EFF", "Executivos": "#0E9384", "Gestão": "#F79009", "Canais e Parcerias": "#7A5AF8",
               "Class": "#EE46BC", "Programas Especiais": "#2E90FA", "Sem Grupo Identificado": "#98A2B3"}


def _volume_aulas(cm, parcial, ult, ant):
    """Aulas concluídas: total do mês, mês em andamento, acumulado no ano e desde o início,
    gráfico mês a mês por grupo de conteúdo e a tabela que dá para baixar."""
    if not len(cm):
        return ""
    grupos = [g for g in list(CORES_GRUPO) if g in set(cm["grupo"])] + sorted(set(cm["grupo"]) - set(CORES_GRUPO))
    tot = cm.groupby("mes")["aulas_assistidas"].sum()
    por = cm.groupby(["mes", "grupo"])["aulas_assistidas"].sum()
    vivo = cm[cm["tipo"] == "Ao Vivo"].groupby("mes")["aulas_assistidas"].sum()
    meses = sorted(m for m in tot.index if m <= parcial)
    fechados = [m for m in meses if m < parcial]
    ult12 = fechados[-12:]
    v = lambda m: float(tot.get(m, 0))
    var_u = (v(ult) / v(ant) - 1) * 100 if ant and v(ant) else None
    st_u = "info" if var_u is None else ("ok" if var_u >= 0 else ("warn" if var_u > -15 else "bad"))
    ano = parcial[:4]
    acum_ano = sum(v(m) for m in meses if m.startswith(ano))
    acum_ano_ant = sum(v(m) for m in meses if m.startswith(str(int(ano) - 1)) and m[5:] <= parcial[5:])
    var_ano = (acum_ano / acum_ano_ant - 1) * 100 if acum_ano_ant else None
    total = float(tot.sum())
    media12 = np.mean([v(m) for m in ult12]) if ult12 else None
    k = "".join([
        farol(st_u, f"Aulas concluídas · {ml(ult)}", ni(v(ult)), f"Média dos últimos 12 meses fechados: {ni(media12)} aulas/mês.",
              seta(var_u, 0, "%") + f" vs. {ml(ant)} ({ni(v(ant))})" if ant else "", spark([v(m) for m in ult12])),
        farol("info", f"{ml(parcial)} até agora", ni(v(parcial)), "Mês em andamento: não compare com meses fechados."),
        farol("info", f"Acumulado em {ano}", ni(acum_ano), f"Mesmo período de {int(ano) - 1}: {ni(acum_ano_ant)} aulas.",
              seta(var_ano, 0, "%") + f" vs. {int(ano) - 1}" if var_ano is not None else ""),
        farol("info", "Total desde o início", ni(total), f"Desde {ml(meses[0])}, somando gravadas e ao vivo."),
    ])
    serie = meses[-13:]
    dados = dict(labels=[ml(m) + ("*" if m == parcial else "") for m in serie], parcial=serie[-1] == parcial,
                 total=[v(m) for m in serie],
                 grupos=[dict(nome=g, cor=CORES_GRUPO.get(g, "#667085"), dados=[float(por.get((m, g), 0)) for m in serie]) for g in grupos])
    graf = ('<div class="chart-wrap tall"><canvas id="aulasCanvas"></canvas></div>'
            f'<script type="application/json" id="aulasDados">{json.dumps(dados, ensure_ascii=False)}</script>')
    cab = "".join(f'<th class="n">{esc(g)}</th>' for g in grupos)
    linhas = ""
    for m in reversed(meses[-24:]):
        cel = "".join(f'<td class="n">{ni(por.get((m, g), 0))}</td>' for g in grupos)
        pv = float(vivo.get(m, 0)) / v(m) * 100 if v(m) else None
        linhas += (f'<tr><td>{ml(m)}{"*" if m == parcial else ""}</td>{cel}<td class="n"><b>{ni(v(m))}</b></td>'
                   f'<td class="n">{br(pv, 0)}%</td></tr>')
    tabela = (f'<div class="box tbl" style="margin-top:12px"><h3>Aulas concluídas por mês e grupo (últimos 24 meses)'
              f'<button class="download-btn" data-table="tabAulasMes" data-filename="aulas_por_mes.csv" style="margin-left:auto">Baixar CSV</button></h3>'
              f'<div style="overflow-x:auto"><table id="tabAulasMes"><tr><th>Mês</th>{cab}<th class="n">Total</th><th class="n">% ao vivo</th></tr>{linhas}</table></div>'
              f'<p class="note">Cada linha de consumo é uma aula concluída (gravada na Waid ou presença ao vivo). Em cursos com várias aulas, cada aula conta separada. * mês em andamento.</p></div>')
    return (f'<div class="sec"><h2>Volume de aulas concluídas</h2><span class="n">quantas aulas foram assistidas, no total e por grupo de conteúdo</span></div>'
            f'<div class="farois">{k}</div>'
            f'<div class="box" style="margin-top:12px"><h3>Aulas concluídas mês a mês, por grupo de conteúdo</h3>{graf}'
            f'<p class="note">Barras empilhadas somam o total do mês (número em cima). Passe o mouse para ver cada grupo. * mês em andamento.</p></div>'
            + tabela)


def _contas(d, ex, C, ult):
    Cv = C[C["ativos"] > 0].copy()
    tot = len(Cv)
    f50 = int((Cv["mau_ativos"] >= 50).sum())
    f25 = int((Cv["mau_ativos"] < 25).sum())
    fm = tot - f50 - f25
    zero = int((Cv["viram_ativos"] == 0).sum())
    em_risco = int(Cv.loc[Cv["mau_ativos"] < 25, "ativos"].sum())
    tot_u = int(Cv["ativos"].sum())
    csm = []
    for c, s in Cv.groupby("csm"):
        a = s["ativos"].sum()
        csm.append(dict(csm=c, contas=len(s), ativos=int(a), mau_at=s["viram_ativos"].sum() / a * 100 if a else 0,
                        mau_todos=(s["viram_ativos"].sum() + s["inativos_viram"].sum()) / (a + s["inativos_viram"].sum()) * 100 if a else 0,
                        baixo=int((s["mau_ativos"] < 25).sum()), pct_baixo=(s["mau_ativos"] < 25).mean() * 100,
                        risco=int(s.loc[s["mau_ativos"] < 25, "ativos"].sum()),
                        score=s["score"].dropna().mean() if s["score"].notna().any() else None))
    csm.sort(key=lambda x: -x["risco"])
    rows = "".join(
        f'<tr><td>{esc(c["csm"])}</td><td class="n">{c["contas"]}</td><td class="n">{ni(c["ativos"])}</td><td class="n"><b>{br(c["mau_at"])}%</b></td>'
        f'<td class="n">{br(c["mau_todos"])}%</td><td class="n">{c["baixo"]} <span class="muted">({br(c["pct_baixo"], 0)}%)</span></td><td class="n">{ni(c["risco"])}</td>'
        f'<td class="n">{br(c["score"], 0)}</td><td>{chip("bad" if c["pct_baixo"] >= 60 else ("warn" if c["pct_baixo"] >= 45 else "ok"))}</td></tr>' for c in csm)
    sc = Cv.dropna(subset=["score"])
    saud = int((sc["score"] >= 70).sum())
    aten = int(((sc["score"] >= 40) & (sc["score"] < 70)).sum())
    risc = int((sc["score"] < 40).sum())
    piores = sc.sort_values(["score", "ativos"], ascending=[True, False])
    pr = "".join(
        f'<tr><td>{esc(r.nome)}</td><td>{esc(r.csm)}</td><td class="n">{ni(r.ativos)}</td><td class="n">{br(r.mau_ativos)}%</td>'
        f'<td class="n">{br(r.mau_3m)}%</td><td class="n">{"—" if r.dias is None or pd.isna(r.dias) else ni(r.dias)}</td><td class="n">{br(r.ativacao, 0)}%</td>'
        f'<td class="n"><b class="{"down" if r.score < 40 else ("up" if r.score >= 70 else "")}">{ni(r.score)}</b></td></tr>' for r in piores.itertuples())
    caiu = sc[(sc["mau_3m"].notna()) & (sc["ativos"] >= 5)].assign(d=lambda t: t["mau_ativos"] - t["mau_3m"]).sort_values("d").head(10)
    cr = "".join(f'<tr><td>{esc(r.nome)}</td><td>{esc(r.csm)}</td><td class="n">{ni(r.ativos)}</td><td class="n">{br(r.mau_3m)}%</td><td class="n"><b>{br(r.mau_ativos)}%</b></td><td class="n">{seta(r.d, 0)}</td></tr>' for r in caiu.itertuples() if r.d < 0)
    ref = Cv[Cv["ativos"] >= 10].sort_values("mau_ativos", ascending=False).head(8)
    rf = "".join(f'<tr><td>{esc(r.nome)}</td><td>{esc(r.csm)}</td><td class="n">{ni(r.ativos)}</td><td class="n"><b class="up">{br(r.mau_ativos)}%</b></td></tr>' for r in ref.itertuples())
    bar = lambda n, col: f'<div style="flex:{max(n, 0.001)};background:{col}" title="{n}"></div>'
    pior_c = csm[0] if csm else None
    st = "bad" if tot and f25 / tot >= 0.5 else ("warn" if tot and f25 / tot >= 0.3 else "ok")
    html_ = (
        '<div class="farois">'
        + farol(st, "Contas com MAU < 25%", f"{f25} <small>de {tot}</small>", f"{br(f25 / tot * 100 if tot else 0)}% das contas ativas em {ml(ult)} (usuários ativos).")
        + farol("bad" if tot_u and em_risco / tot_u >= 0.4 else "warn", "Usuários em contas de baixo uso", ni(em_risco),
                f"{br(em_risco / tot_u * 100 if tot_u else 0, 0)}% dos {ni(tot_u)} usuários ativos das contas ativas.", "", "",
                f"Maior carteira em risco: {esc(pior_c['csm'])} ({ni(pior_c['risco'])} usuários)" if pior_c else "")
        + farol("warn" if zero else "ok", "Contas sem ninguém assistindo", str(zero), f"Contas ativas com usuários ativos e zero consumo em {ml(ult)}.")
        + farol("bad" if risc > saud else "warn", "Saúde da conta", f"{risc} <small>em risco</small>",
                f"Nota de 0 a 100 (contas com 3+ ativos): {saud} saudáveis (≥ 70), {aten} em atenção, {risc} em risco (&lt; 40).")
        + '</div>'
        f'<div class="box" style="margin-top:12px"><div class="stack">{bar(f50, "var(--ok)")}{bar(fm, "var(--warn)")}{bar(f25, "var(--bad)")}</div>'
        f'<div class="legend"><span><i style="background:var(--ok)"></i>MAU ≥ 50%: {f50}</span><span><i style="background:var(--warn)"></i>25–49%: {fm}</span><span><i style="background:var(--bad)"></i>&lt; 25%: {f25}</span></div></div>'
        '<div class="sec"><h2>Saúde da carteira por CSM</h2><span class="n">ordenado pelos usuários em risco</span></div>'
        '<div class="box tbl"><table><tr><th>CSM</th><th class="n">Contas</th><th class="n">Usuários ativos</th><th class="n">MAU (ativos)</th><th class="n">MAU (com quem saiu)</th>'
        f'<th class="n">Contas &lt; 25%</th><th class="n">Usuários em risco</th><th class="n">Saúde média</th><th>Status</th></tr>{rows}</table>'
        f'<p class="note"><b>MAU (ativos)</b> = usuários ativos na Waid hoje que concluíram 1+ aula em {ml(ult)} ÷ usuários ativos hoje — mesma base do PACE. '
        '<b>MAU (com quem saiu)</b> soma no numerador e no denominador quem assistiu no mês e depois foi inativado, para o histórico não cair só porque a base foi limpa.</p></div>'
        '<div class="sec"><h2>Saúde da conta — todas as contas</h2><span class="n">MAU 40 pts · tendência vs. 3 meses 20 pts · dias desde o último consumo 20 pts · % de ativos que já assistiram 20 pts</span></div>'
        f'<div class="filters"><label for="sBusca">Buscar<input id="sBusca" type="search" placeholder="Conta ou CSM"></label><span class="hint">{len(sc)} contas com 3+ usuários ativos · da pior para a melhor nota</span></div>'
        '<div class="box tbl list-scroll"><table id="sTab"><tr><th>Conta</th><th>CSM</th><th class="n">Ativos</th><th class="n">MAU</th><th class="n">MAU 3m</th><th class="n">Dias sem consumo</th><th class="n">Já assistiram</th><th class="n">Nota</th></tr>'
        f'{pr}</table><p class="note">Hoje uma conta para de consumir, em mediana, {br(d["lead_time_churn"]["mediana_dias"], 0)} dias antes do churn — a nota antecipa esse sinal.</p></div>'
        f'<div class="cols" style="margin-top:12px"><div class="box tbl"><h3>{chip("bad", "Piorou")} Maiores quedas vs. média de 3 meses</h3><table><tr><th>Conta</th><th>CSM</th><th class="n">Ativos</th><th class="n">MAU 3m</th><th class="n">MAU</th><th class="n">Var.</th></tr>{cr or "<tr><td class=muted>—</td></tr>"}</table></div>'
        f'<div class="box tbl"><h3>{chip("ok", "Referência")} Contas com 10+ ativos e maior MAU</h3><table><tr><th>Conta</th><th>CSM</th><th class="n">Ativos</th><th class="n">MAU</th></tr>{rf}</table></div></div>')
    return html_, st


def _dormentes(d):
    L = d["dormentes_listas"]
    lst = []
    for r in L["nunca"]:
        lst.append([r["nome_usuario"] or "—", r["email"], r["nome_conta"] or "—", r["csm"] or "—", None, "Nunca assistiu"])
    for r in L["tres_meses"]:
        dd = r["dias_desde_ultimo"]
        f = "3–6 meses" if dd <= 182 else ("6–12 meses" if dd <= 365 else "+12 meses")
        lst.append([r["nome_usuario"] or "—", r["email"], r["nome_conta"] or "—", r["csm"] or "—", dd, f])
    df = pd.DataFrame(lst, columns=["nome", "email", "conta", "csm", "dias", "sit"])
    fx = df["sit"].value_counts()
    ativos = d["dormentes"]["total_usuarios_ativos"]
    nunca = int(fx.get("Nunca assistiu", 0))
    porc = df.pivot_table(index="csm", columns="sit", values="email", aggfunc="count", fill_value=0)
    for col in ["Nunca assistiu", "3–6 meses", "6–12 meses", "+12 meses"]:
        if col not in porc:
            porc[col] = 0
    porc["total"] = porc[["Nunca assistiu", "3–6 meses", "6–12 meses", "+12 meses"]].sum(axis=1)
    porc = porc.sort_values("total", ascending=False)
    drow = "".join(f'<tr><td>{esc(i)}</td><td class="n">{ni(r["Nunca assistiu"])}</td><td class="n">{ni(r["3–6 meses"])}</td><td class="n">{ni(r["6–12 meses"] + r["+12 meses"])}</td><td class="n"><b>{ni(r.total)}</b></td></tr>' for i, r in porc.iterrows())
    tot_conta = {r["nome_conta"]: r["total_usuarios"] for r in d["empresas_ativas"]}
    pc = df.groupby("conta")["sit"].agg(total="count", nunca=lambda s: (s == "Nunca assistiu").sum()).sort_values("total", ascending=False).head(12)
    crow = "".join(f'<tr><td>{esc(i)}</td><td class="n">{ni(r.nunca)}</td><td class="n">{ni(r.total - r.nunca)}</td><td class="n"><b>{ni(r.total)}</b></td><td class="n">{(br(r.total / tot_conta[i] * 100, 0) + "%") if tot_conta.get(i) else "—"}</td></tr>' for i, r in pc.iterrows())
    st = "bad" if ativos and nunca / ativos >= 0.2 else "warn"
    html_ = (
        '<div class="farois">'
        + farol(st, "Nunca assistiram", ni(nunca), f"{br(nunca / ativos * 100 if ativos else 0)}% dos usuários ativos. Foco: ativação (1ª aula).", "", "", "Régua de boas-vindas com aula curta recomendada pelo grupo de acesso")
        + farol("warn", "Pararam há 3–6 meses", ni(fx.get("3–6 meses", 0)), "Ainda recuperáveis: já viram valor e pararam há pouco.", "", "", "Reengajar com a aula mais bem avaliada do grupo deles")
        + farol("info", "Pararam há 6–12 meses", ni(fx.get("6–12 meses", 0)), "Recuperação mais difícil; cruzar com a renovação da conta.")
        + farol("info", "Parados há mais de 12 meses", ni(fx.get("+12 meses", 0)), "Candidatos a inativar na Waid (limpa a base e o MAU).")
        + '</div><div class="cols" style="margin-top:12px">'
        f'<div class="box tbl"><h3>Por CSM</h3><table><tr><th>CSM</th><th class="n">Nunca</th><th class="n">3–6m</th><th class="n">+6m</th><th class="n">Total</th></tr>{drow}</table></div>'
        f'<div class="box tbl"><h3>Contas com mais dormentes</h3><table><tr><th>Conta</th><th class="n">Nunca</th><th class="n">Parados</th><th class="n">Total</th><th class="n">% da conta</th></tr>{crow}</table>'
        '<p class="note">“—” = conta sem contrato ativo hoje (ex.: B2C, parcerias), sem base na aba Contas.</p></div></div>'
        '<div class="sec"><h2>Lista para o plano de ação</h2><span class="n">usuários ativos na Waid sem consumo · filtre e baixe o CSV para o CS</span></div>'
        '<div class="filters"><label for="dBusca">Buscar<input id="dBusca" type="search" placeholder="Nome, e-mail ou conta"></label>'
        '<label for="dSit">Situação<select id="dSit"><option value="">Todas</option><option>Nunca assistiu</option><option>3–6 meses</option><option>6–12 meses</option><option>+12 meses</option></select></label>'
        '<label for="dCsm">CSM<select id="dCsm"><option value="">Todos</option></select></label>'
        '<label for="dConta">Conta<select id="dConta"><option value="">Todas</option></select></label>'
        '<button class="btn ghost" id="dCsv" type="button">⬇ Baixar CSV</button><span class="hint" id="dCount"></span></div>'
        '<div class="box tbl list-scroll"><table id="dTab"></table></div>'
        '<p class="note">Mostra até 300 linhas na tela; o CSV leva todas as linhas do filtro.</p>')
    return html_, json.dumps(lst, ensure_ascii=False, separators=(",", ":")), st


def _qualidade(d, ex, rev_rows):
    SG = d["sem_grupo_tabela"]
    revsg = {}
    for r in rev_rows:
        if r[2] == "Sem Grupo Identificado":
            revsg[r[4]] = revsg.get(r[4], 0) + 1
    revsg = sorted(revsg.items(), key=lambda x: -x[1])
    nd = dict(revsg).get("N/D", 0)
    sem_ident = sum(1 for r in rev_rows if r[6] == "Não identificado")
    sg_rows = "".join(f'<tr><td>{esc(r["Conteúdo"])}</td><td class="n">{ni(r["ocorrencias"])}</td></tr>' for r in SG)
    av_rows = "".join(f'<tr><td>{esc(r["cat"])}</td><td class="n">{ni(r["titulos"])}</td><td class="n">{ni(r["conclusoes"])}</td></tr>' for r in d.get("consumo_avulso", []))
    return (
        '<div class="headline"><div class="big"><b>Para que serve:</b> tudo o que o painel não conseguiu encaixar. Cada item corrigido na origem (Biblioteca PAI, Supabase, Waid ou Zoom) melhora os números das outras abas na próxima atualização.</div></div>'
        '<div class="farois">'
        + farol("warn" if SG else "ok", "Aulas sem grupo de conteúdo", str(len(SG)),
                f'{ni(sum(r["ocorrencias"] for r in SG))} conclusões caem em “Sem Grupo Identificado”.', "", "", "Deixar o título na Biblioteca PAI idêntico ao da Waid")
        + farol("info", "Consumo avulso (sem grupo por design)", ni(sum(r["conclusoes"] for r in d.get("consumo_avulso", []))),
                " · ".join(f'{esc(r["cat"])}: {ni(r["conclusoes"])}' for r in d.get("consumo_avulso", [])) or "Nenhum.",
                "", "", "Conta no MAU; não é erro. Só vira alerta se o título não se encaixar em nenhuma categoria.")
        + farol("warn" if sem_ident else "ok", "Avaliações sem grupo de acesso", ni(sem_ident),
                "O e-mail de quem avaliou não está na tabela usuarios — não entram no filtro por grupo de acesso.", "", "", "Conferir se são convidados, e-mails pessoais ou usuários faltando no Supabase")
        + '</div><div class="cols" style="margin-top:12px">'
        '<div class="box tbl"><h3>Aulas sem grupo (consumo)</h3><div class="filters" style="border:0;padding:0;margin-bottom:8px"><label for="qBusca">Buscar<input id="qBusca" type="search" placeholder="Título da aula"></label></div>'
        f'<div class="list-scroll"><table id="qTab"><tr><th>Título como veio da Waid</th><th class="n">Conclusões</th></tr>{sg_rows}</table></div></div>'
        f'<div class="box tbl"><h3>Consumo avulso por design</h3><table><tr><th>Categoria</th><th class="n">Títulos</th><th class="n">Conclusões</th></tr>{av_rows}</table>'
        '<p class="note">Conta no MAU e não é erro: masterclass e webinars, trilhas de clientes (TotalPass), acessos de parceiros, podcast e testes.</p></div></div>')
