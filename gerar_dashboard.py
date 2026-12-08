"""
PipeLovers — Gerador do Painel de Engajamento & Saúde da Base
================================================================
Cruza contas, contratos, usuarios, consumo, avaliacoes, downloads,
biblioteca de conteudos e sessoes Zoom, e gera um index.html
autocontido (dados embutidos) na raiz do repositorio.

Fonte dos dados (automatico vs manual):
  Contas, contratos, usuarios e consumo de aulas vem DIRETO do
  Supabase via API, desde que as variaveis de ambiente SUPABASE_URL
  e SUPABASE_SERVICE_ROLE_KEY estejam configuradas (no GitHub, isso
  fica em Settings -> Secrets and variables -> Actions). Com isso,
  o GitHub Action que roda todo dia as 09h ja pega o dado mais
  recente sozinho, sem precisar subir planilha nenhuma pra essas 4
  fontes -- o consumo, inclusive, ja chega em tempo real via
  webhook da Waid direto no Supabase.

  Biblioteca de conteudos, sessoes Zoom, avaliacoes (CSAT gravado
  e ao vivo) e downloads AINDA sao manuais -- continuam vindo dos
  arquivos em /data, ate que a gente crie uma fonte automatica pra
  eles tambem.

  Se as variaveis do Supabase nao estiverem configuradas (rodando
  local, por exemplo), o script cai automaticamente pros arquivos
  csv/xlsx locais em /data no lugar de contas/contratos/usuarios/
  consumo -- util pra testar sem precisar de credencial nenhuma.

Como atualizar os dados que ainda sao manuais:
  1. Exporte as planilhas mais recentes (biblioteca, zoom, reviews,
     downloads, csat).
  2. Sobrescreva os arquivos em /data mantendo EXATAMENTE os mesmos
     nomes de arquivo (veja a lista em ARQUIVOS abaixo).
  3. Rode `python gerar_dashboard.py` (ou deixe o GitHub Action
     rodar sozinho todo dia / a cada push em /data).

Arquivos esperados em /data (so usados quando USE_SUPABASE = False,
ou pras 4 fontes que ainda sao manuais mesmo com Supabase ligado):
  contasb2b.csv        -> nome, created_at, id
  contratos.csv         -> id, created_at, tipo_contrato, csm,
                            data_assinatura, data_churn, conta_id
  usuarios.csv           -> id, created_at, nome, email, whatsapp,
                            status, id_conta, cargo, data_criacao,
                            grupo_acesso
  classes_progress.xlsx  -> export "Relatorio" do Waid com o consumo
                            (Nome, Email, CPF, Conteudo, Modulo,
                            Nome da aula, Data de conclusao)
  reviews_contents.xlsx  -> export de avaliacoes (Codigo, Curso,
                            Aluno, CPF, Email, Data da Avaliacao,
                            Avaliacao, Mensagem)
  downloads.xlsx         -> export de downloads offline (Codigo,
                            Aluno, E-mail, Aula, Conteudo, Status,
                            Baixado em, Expira em)
  csat_ao_vivo.csv       -> export do Zoom da pesquisa de satisfacao
                            pos-aula ao vivo (survey report). Vem com
                            secoes extras antes da tabela de respostas;
                            o script acha o cabecalho de verdade sozinho.
  biblioteca_pai.xlsx    -> planilha PAI de biblioteca de conteudos
                            (muda pouco, so re-exporte se o
                            catalogo de aulas mudar)
  consumos_zoom.xlsx     -> export de sessoes ao vivo do Zoom (para
                            identificar quais aulas sao "Ao Vivo")
"""
import json
import math
import os
import re
from pathlib import Path

import numpy as np
import pandas as pd
import requests

ROOT = Path(__file__).parent
DATA = ROOT  # os arquivos manuais (biblioteca, zoom, reviews, downloads, csat) ficam na raiz do repo

# ---------------------------------------------------------------
# GOOGLE SHEETS: baixa a versao mais recente da Biblioteca PAI e do
# Consumos Zoom direto do Google Sheets (sem precisar reexportar e
# subir manualmente), desde que a planilha esteja compartilhada como
# "qualquer pessoa com o link pode visualizar" e o ID dela esteja
# configurado nas variaveis de ambiente abaixo.
# ---------------------------------------------------------------
GOOGLE_SHEETS = {
    "BIBLIOTECA_PAI_SHEET_ID": "biblioteca_pai.xlsx",
    "CONSUMOS_ZOOM_SHEET_ID": "consumos_zoom.xlsx",
}


def _refresh_google_sheets():
    for env_var, filename in GOOGLE_SHEETS.items():
        sheet_id = os.environ.get(env_var)
        if not sheet_id:
            continue
        url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=xlsx"
        try:
            resp = requests.get(url, timeout=60)
            resp.raise_for_status()
            if b"<html" in resp.content[:200].lower():
                # Google devolve uma pagina de login/erro em HTML quando a
                # planilha nao esta publica -- detectamos isso aqui em vez
                # de deixar o pandas falhar com um erro confuso depois.
                print(f"  AVISO: {env_var} nao esta publica (Google devolveu HTML, nao um xlsx). Usando copia local de {filename}.")
                continue
            (DATA / filename).write_bytes(resp.content)
            print(f"  (via Google Sheets: {filename} atualizado)")
        except Exception as e:
            print(f"  AVISO: falha ao baixar {filename} do Google Sheets ({e}). Usando copia local existente.")


TEMPLATE = ROOT / "template.html"
OUTPUT = ROOT / "index.html"

# Referencia de "hoje" e do ultimo mes fechado usadas nos calculos de
# dormencia / tendencia. Ajuste se quiser travar uma data especifica;
# por padrao usamos a data corrente do sistema que roda o script.
# ---------------------------------------------------------------
# CONEXAO COM O SUPABASE (fonte automatica: contas, contratos,
# usuarios e consumo de aulas vem de la quando as credenciais
# estiverem configuradas; senao, cai pros arquivos manuais em /data)
# ---------------------------------------------------------------
SUPABASE_URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
SUPABASE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
USE_SUPABASE = bool(SUPABASE_URL and SUPABASE_KEY)


def _supabase_fetch(table, select="*", page_size=1000, order=None):
    """Busca todas as linhas de uma tabela/view do Supabase via API REST
    (PostgREST), paginando automaticamente (o Supabase limita a resposta
    por chamada, entao precisamos ir avancando ate acabar)."""
    headers = {"apikey": SUPABASE_KEY, "Authorization": f"Bearer {SUPABASE_KEY}"}
    rows = []
    offset = 0
    while True:
        params = {"select": select, "limit": page_size, "offset": offset}
        if order:  # 02/12/2026: sem ordem fixa, a paginacao por offset pode pular ou repetir linhas
            params["order"] = order
        resp = requests.get(f"{SUPABASE_URL}/rest/v1/{table}", headers=headers, params=params, timeout=60)
        resp.raise_for_status()
        batch = resp.json()
        rows.extend(batch)
        if len(batch) < page_size:
            break
        offset += page_size
    return pd.DataFrame(rows)


# ---------------------------------------------------------------
# CONTAS FORA DA ANALISE (ex.: Rapport, parceria B2C)
# Lista mantida no Supabase (tabela contas_fora_analise) -- a mesma que os
# outros paineis usam. Tudo dessas contas sai do Cockpit: a conta, os
# usuarios, o consumo e as avaliacoes. Para incluir/excluir uma conta,
# basta mexer na tabela; nao precisa alterar este script.
# Sem Supabase (rodando local), vale a lista fixa abaixo.
# ---------------------------------------------------------------
CONTAS_FORA_PADRAO = {20654}  # Rapport
CONTAS_FORA_ANALISE = set()
EMAILS_FORA_ANALISE = set()


def _carregar_contas_fora():
    ids = set(CONTAS_FORA_PADRAO)
    if USE_SUPABASE:
        try:
            t = _supabase_fetch("contas_fora_analise", "conta_id")
            if len(t):
                ids = set(pd.to_numeric(t["conta_id"], errors="coerce").dropna().astype(int))
        except Exception as e:
            print(f"  AVISO: nao li contas_fora_analise ({e}); usando a lista padrao {sorted(ids)}")
    CONTAS_FORA_ANALISE.clear()
    CONTAS_FORA_ANALISE.update(ids)
    print(f"  contas fora da analise: {sorted(CONTAS_FORA_ANALISE)}")


def _carregar_pdi_pedidos():
    """Pedidos de PDI com entrega, aprovacao e SLA de 2 dias (view vw_pdi_pedidos_gerencial).
    A view nao traz nome nem e-mail: este repositorio e publico."""
    if not USE_SUPABASE:
        return []
    try:
        df = _supabase_fetch("vw_pdi_pedidos_gerencial", select="canal,pedido_em,empresa,quem_pediu,tipo,csm,entregue_em,aprovado_em,dias_ate_aprovacao,dias_corridos,status")
        return df.astype(object).where(df.notna(), None).sort_values("pedido_em", ascending=False).to_dict("records") if len(df) else []
    except Exception as e:
        print("  aviso: pedidos de PDI indisponiveis:", e)
        return []


def _carregar_pdi_base():
    """Um PDI por linha (vw_pdi_base_automacao), sem nome nem e-mail: base para medir a automacao do PDI (08/12)."""
    if not USE_SUPABASE:
        return []
    try:
        df = _supabase_fetch("vw_pdi_base_automacao", select="tipo,origem,status,criado_em,aprovado_em,horas_ate_aprovar,aprovado_sem_mudar_conteudo,aprovado_sem_mudanca")
        return df.astype(object).where(df.notna(), None).to_dict("records") if len(df) else []
    except Exception as e:
        print("  aviso: base da automacao do PDI indisponivel:", e)
        return []


def _carregar_exclusoes_mau():
    """E-mails que nao contam como ativos (vw_mau_exclusoes, alimentada todo dia pela auditoria
    da base no Supabase): pessoas de contas com churn que seguem ativas na Waid, e-mails invalidos
    e cadastros duplicados errados. Devolve e-mail -> data a partir da qual sai da base
    (vazia = sempre). Sem Supabase, nao exclui ninguem."""
    if not USE_SUPABASE:
        return pd.Series(dtype=object)
    try:
        t = _supabase_fetch("vw_mau_exclusoes", "email,motivo,desde")
    except Exception as e:
        print(f"  AVISO: nao li vw_mau_exclusoes ({e}); base do MAU sem exclusoes")
        return pd.Series(dtype=object)
    if not len(t):
        return pd.Series(dtype=object)
    t["email"] = t["email"].astype(str).str.strip().str.lower()
    print(f"  exclusoes do MAU (auditoria): {len(t)} | " + ", ".join(f"{k}: {v}" for k, v in t["motivo"].value_counts().items()))
    return t.drop_duplicates("email").set_index("email")["desde"]


def _fora(serie_ids):
    """True para as linhas cujo id de conta esta na lista de exclusao."""
    return pd.to_numeric(serie_ids, errors="coerce").isin(CONTAS_FORA_ANALISE)


def _sem_emails_fora(df, col):
    """Remove linhas de pessoas das contas fora da analise (consumo, avaliacoes)."""
    if not len(df) or col not in df.columns or not EMAILS_FORA_ANALISE:
        return df
    return df[~df[col].astype(str).str.strip().str.lower().isin(EMAILS_FORA_ANALISE)]


# DASHBOARD_HOJE=AAAA-MM-DD permite simular outra data de referencia (teste local).
# "Hoje" no fuso de Brasilia (o GitHub Actions roda em UTC; sem isso, uma
# execucao depois das 21h viraria o dia antes da hora).
TODAY = (pd.Timestamp(os.environ["DASHBOARD_HOJE"]) if os.environ.get("DASHBOARD_HOJE")
         else pd.Timestamp.now(tz="America/Sao_Paulo").tz_localize(None)).normalize()
MES_ATUAL = TODAY.strftime("%Y-%m")
# ultimo mes fechado = mes anterior ao mes corrente
ULTIMO_MES_FECHADO = (TODAY.replace(day=1) - pd.Timedelta(days=1)).strftime("%Y-%m")

GRUPOS = [
    "Pré-Vendas", "Executivos", "Gestão", "Canais e Parcerias",
    "Class", "Programas Especiais", "Sem Grupo Identificado",
]

SHEETS_MAP = {
    "SESSÕES | PRÉ VENDAS": "Pré-Vendas",
    "SESSÕES | GESTÃO": "Gestão",
    "SESSÕES | EXECUTIVOS": "Executivos",
    " SESSÕES | CANAIS": "Canais e Parcerias",
    "SESSÕES | CLASS": "Class",
    "CERTIFICAÇÃO EM IA": "Programas Especiais",
    "PROGRAMA DE GESTÃO": "Gestão",
    "CERTIFICAÇÃO DE VENDEDORES B2B": "Programas Especiais",
    "ESPECIALIZAÇÃO DE VENDEDORES": "Programas Especiais",
    "MÁQUINA DE VENDAS": "Class",
}
def clean_json(obj):
    """Troca NaN/Inf por None recursivamente para gerar JSON valido."""
    if isinstance(obj, dict):
        return {k: clean_json(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [clean_json(v) for v in obj]
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            return None
    return obj


# ---------------------------------------------------------------
# 1. CONTAS / CONTRATOS
# ---------------------------------------------------------------
def load_contas_contratos():
    if USE_SUPABASE:
        contas = _supabase_fetch("contasb2b", order="id")
        contratos = _supabase_fetch("contratos", order="id")
        print(f"  (via Supabase: {len(contas)} contas, {len(contratos)} contratos)")
    else:
        contas = pd.read_csv(DATA / "contasb2b.csv")
        contratos = pd.read_csv(DATA / "contratos.csv")
    n_antes = len(contas)
    contas = contas[~_fora(contas["id"])].copy()
    contratos = contratos[~_fora(contratos["conta_id"])].copy()
    if n_antes != len(contas):
        print(f"  ({n_antes - len(contas)} conta(s) fora da analise removida(s))")
    contratos["data_churn"] = pd.to_datetime(contratos["data_churn"], errors="coerce", utc=True)
    # Churn com data FUTURA conta como ativo ate a data (decisao do Gui, 24/10/2026; mesma regra do banco).
    _hoje_utc = pd.Timestamp(TODAY).tz_localize("UTC") if pd.Timestamp(TODAY).tzinfo is None else pd.Timestamp(TODAY).tz_convert("UTC")
    contratos["ativo"] = contratos["data_churn"].isna() | (contratos["data_churn"] > _hoje_utc)

    active_ids = set(contratos.loc[contratos["ativo"], "conta_id"])
    contas["status_conta"] = contas["id"].apply(lambda x: "Ativa" if x in active_ids else "Inativa")

    conta_status_map = contas.set_index("id")["status_conta"].to_dict()
    conta_nome_map = contas.set_index("id")["nome"].to_dict()

    # CSM: prioriza o contrato ativo; se nao houver, pega o CSM do contrato mais recente
    contratos_sorted = contratos.sort_values(["ativo", "created_at"], ascending=[False, False])
    conta_csm_map = contratos_sorted.drop_duplicates(subset="conta_id").set_index("conta_id")["csm"].to_dict()

    resumo = {
        "ativas": int((contas["status_conta"] == "Ativa").sum()),
        "inativas": int((contas["status_conta"] == "Inativa").sum()),
        "total": int(len(contas)),
    }
    return contas, contratos, conta_status_map, conta_nome_map, conta_csm_map, resumo


# ---------------------------------------------------------------
# 2. USUARIOS
# ---------------------------------------------------------------
def load_usuarios(conta_status_map, conta_nome_map, conta_csm_map):
    if USE_SUPABASE:
        usuarios = _supabase_fetch("usuarios", order="id")
        print(f"  (via Supabase: {len(usuarios)} usuarios)")
    else:
        usuarios = pd.read_csv(DATA / "usuarios.csv")
    usuarios["email"] = usuarios["email"].astype(str).str.strip().str.lower()
    # Pessoas das contas fora da analise: guarda os e-mails (para tirar o consumo
    # e as avaliacoes delas) e remove da base. Quem tambem esta em outra conta
    # (mesmo e-mail) continua contando por essa outra conta.
    fora = _fora(usuarios["id_conta"])
    EMAILS_FORA_ANALISE.clear()
    EMAILS_FORA_ANALISE.update(set(usuarios.loc[fora, "email"]) - set(usuarios.loc[~fora, "email"]))
    if fora.any():
        print(f"  ({int(fora.sum())} usuarios de contas fora da analise removidos)")
    usuarios = usuarios[~fora].copy()
    usuarios["data_criacao"] = pd.to_datetime(usuarios["data_criacao"], errors="coerce")
    # data_saida: dia da ultima inativacao na Waid (historico WAID-6422, desde 13/02/2026;
    # a sincronizacao horaria continua preenchendo). Vazia para quem esta ativo.
    usuarios["data_saida"] = pd.to_datetime(usuarios["data_saida"] if "data_saida" in usuarios.columns else pd.NaT, errors="coerce")
    usuarios["status_conta"] = usuarios["id_conta"].map(conta_status_map)
    usuarios["nome_conta"] = usuarios["id_conta"].map(conta_nome_map)
    usuarios["csm"] = usuarios["id_conta"].map(conta_csm_map)
    # "Usuario ativo" = membro ATIVO no LMS (Waid), espelhado na coluna usuarios.status
    # (true = Ativo, false = Inativo). Antes herdava da conta (qualquer contrato sem churn),
    # o que contava inativos do LMS como ativos e ignorava B2C / contas sem contrato.
    # Mesmo criterio da view vw_usuarios_contas_ativas no Supabase.
    usuarios["usuario_ativo"] = usuarios["status"].astype(str).str.strip().str.lower().eq("true")
    # Achados da auditoria da base: nao contam como ativos. No churn, a pessoa sai na data do churn
    # (o historico antes dela fica igual); e-mail invalido e duplicata errada saem de todos os meses.
    exc = _carregar_exclusoes_mau()
    if len(exc):
        m = usuarios["email"].isin(exc.index) & usuarios["usuario_ativo"]
        desde = pd.to_datetime(usuarios.loc[m, "email"].map(exc), errors="coerce")
        usuarios.loc[m, "usuario_ativo"] = False
        usuarios.loc[m, "data_saida"] = desde.fillna(pd.Timestamp("1900-01-01"))
        print(f"  {int(m.sum())} usuarios ativos na Waid fora da base do MAU (auditoria)")

    print(f"  usuarios ativos (LMS/status): {int(usuarios['usuario_ativo'].sum())} | "
          f"em conta com contrato vigente: {int((usuarios['status_conta'] == 'Ativa').sum())}")
    resumo = {
        "ativos": int(usuarios["usuario_ativo"].sum()),
        "inativos": int((~usuarios["usuario_ativo"]).sum()),
        "total": int(len(usuarios)),
    }
    return usuarios, resumo


# Base do MAU de cada mes: quem ja estava cadastrado ate o fim do mes e nao tinha saido antes
# do inicio dele (mesmo criterio do cockpit de CS). Antes de HISTORICO_INATIV_DESDE nao ha
# historico de inativacao confiavel (a Waid so enviou a partir de 13/02/2026), entao esses meses
# seguem usando a base de usuarios ativos hoje.
HISTORICO_INATIV_DESDE = "2026-03"
# Agosto/26 em diante usa a base de hoje: a limpeza em massa de inativos (23/09 e 01/10) deixaria a serie artificial.
BASE_HOJE_DESDE = "2026-08"


def um_por_email(usuarios):
    return usuarios.sort_values("usuario_ativo", ascending=False).drop_duplicates(subset="email").copy()


def base_do_mes(un, mes):
    if mes < HISTORICO_INATIV_DESDE or mes >= BASE_HOJE_DESDE:
        return set(un.loc[un["usuario_ativo"], "email"])
    p = pd.Period(mes, "M")
    ini, fim = p.start_time, p.end_time.normalize()
    ok = (un["data_criacao"].isna() | (un["data_criacao"] <= fim)) & (un["usuario_ativo"] | (un["data_saida"] >= ini))
    return set(un.loc[ok, "email"])


# ---------------------------------------------------------------
# 3. BIBLIOTECA PAI -> mapa titulo -> grupo
# ---------------------------------------------------------------
NORM_GRUPO = {
 "Canais e Parcerias": "Canais e Parcerias",
 "Pré-Vendas (Prospecção)": "Pré-Vendas",
 "Líderes de Vendas": "Gestão",
 "Executivos de Vendas": "Executivos",
 "PipeLovers Class": "Class",
 "Planejamento Comercial": "Gestão",
 "ESPECIALIZAÇÃO ": "Programas Especiais",
 "CERTIFICAÇÃO EM IA": "Programas Especiais",
 "Programa de gestão": "Gestão",
 "Certificação": "Programas Especiais",
 "Class": "Class",
 "Pré-Vendas": "Pré-Vendas",
 "Gestão Comercial": "Gestão",
 "Executivos": "Executivos",
 "SDRs": "Pré-Vendas",
}

# Correções manuais indicadas pelo time de produto: titulos que a Biblioteca PAI
# nao tem, tem errado, ou so nao bate por causa de maiusculas/minusculas.
# Aplicadas por cima do que vier da planilha (tem prioridade).
MANUAL_OVERRIDES = {
    "Programa Especialização em Prospecção": "Pré-Vendas",
    "Módulo 1: Certificação de Vendedores B2B - Prospecção Inteligente e Geração de Demanda": "Pré-Vendas",
    "Programa de Gestão de Vendas B2B": "Gestão",
    "Inicie sua jornada de Pré Vendas por aqui": "Pré-Vendas",
    "Módulo 2: Certificação de Vendedores B2B - Pitch, Storytelling e Oratória Comercial": "Executivos",
    "Inicie sua jornada de Gestão por aqui": "Gestão",
    "Módulo 3: Certificação de Vendedores B2B - Negociação e Fechamento": "Executivos",
    "Inicie sua jornada para Executivos por aqui": "Executivos",
    "Certificação de Vendedores B2B": "Executivos",
    "Módulo 1: Programa de Gestão - Estratégia de Posicionamento e Planejamento Comercial": "Gestão",
    "Módulo 4: Certificação de Vendedores B2B - Gestão de Carteira e Expansão de Receita": "Executivos",
    "Módulo 1: Especialização em Prospecção - Geração de demanda": "Pré-Vendas",
    "ACELERANDO NEGOCIAÇÕES: HACKS PRÁTICOS PARA FECHAMENTO": "Executivos",
    "Módulo 5: Certificação de Vendedores B2B - Habilidades Essenciais e Rotina do Vendedor": "Executivos",
    "Mensagens de prospecção que convertem": "Pré-Vendas",
    "Módulo 3: Especialização em Prospecção - Produtividade, cadência e consistência": "Pré-Vendas",
    "COMO CONSTRUIR PERCEPÇÃO DE VALOR A PARTIR DO CONHECIMENTO DE NEGÓCIO": "Class",
    "Módulo 2: Programa de Gestão - Recrutamento, Remuneração e Desenvolvimento de Equipes": "Gestão",
    "Módulo 2: Especialização em Prospecção - Engenharia da atenção": "Pré-Vendas",
    "Os Segredos dos Melhores Pré-vendedores do Brasil": "Pré-Vendas",
    "Módulo 4: Especialização em Prospecção - Mensagens que geram conversão (WhatsApp, LinkedIn e e-mail)": "Pré-Vendas",
    "Módulo 3 : Programa de Gestão - Canais de Aquisição e Geração de Demanda B2B": "Gestão",
    "Módulo 3: Programa de Gestão - Canais de Aquisição e Geração de Demanda B2B": "Gestão",
    "Certificação em Inteligência Artificial em Vendas B2B": "Programas Especiais",
    "Módulo 6: Especialização em Prospecção - Mapa de Poder & Multi-Threading": "Pré-Vendas",
    "Módulo 4: Programa de Gestão - Expansão de receita na base de clientes retenção, upsell": "Gestão",
    "Abordagens e Prospecção que Funcionam no Começo do Ano": "Pré-Vendas",
    "Módulo 5: Programa de Gestão - Rotinas de gestão comercial rituais, processos e ferramentas": "Gestão",
    "Módulo 5: Especialização em Prospecção - Gestão de objeções": "Pré-Vendas",
    "COMO GERAR MAIS OPORTUNIDADES UTILIZANDO UM FLUXO DE CADÊNCIAS NA PROSPECÇÃO": "Pré-Vendas",
    "COMO MOTIVAR UMA EQUPE DE VENDAS DESMOTIVADA": "Gestão",
    "Como Motivar uma Equipe de Vendas Desmotivada": "Gestão",
    "Tráfego pago com vendas sem bláh bláh bláh": "Class",
    "Fundamentos e preparação da negociação B2B": "Executivos",
    "COMO AUTOCONHECIMENTO E INTELIGÊNCIA EMOCIONAL TE AJUDAM A VENDER MAIS ?": "Pré-Vendas",
    "COMO AUTOCONHECIMENTO E INTELIGÊNCIA EMOCIONAL TE AJUDAM A VENDER MAIS?": "Pré-Vendas",
    "Como se preparar para uma reunião de forecast?": "Executivos",
    "Inicie sua jornada de Canais por aqui": "Canais e Parcerias",
    "COMO INTELIGÊNCIA ARTIFICIAL VAI TRANSFORMAR O MARKETING B2B?": "Gestão",
    "Arquitetura de concessões: ceder sem destruir margem": "Executivos",
    "COMO MAPEAR A CULTURA DE SEU TIME DE VENDAS": "Gestão",
    "Rituais de Gestão de Vendas B2B": "Gestão",
    "A ROTA DO VENDEDOR AO GERENTE DE VENDAS": "Gestão",
    "Construindo uma Carreira Internacional em Vendas B2B": "Pré-Vendas",
    # 24/10/2026: titulos da Waid que mudaram de nome em relacao a Biblioteca PAI (ou vieram com
    # erro de codificacao) e cuja sessao esta na biblioteca.
    "Programa de Construção da Máquina de Vendas B2B: Construção de Playbooks de Vendas com IA": "Class",
    "Programa de Construção da Máquina de Vendas B2B: Estratégias de Crescimento e Go-To-Market (GTM)": "Class",
    "Criação de Claude Gems de para construção de templates de cadência": "Class",
    "A Máquina das Máquinas de Vendas B2B do Brasil": "Pré-Vendas",
    "COMO AVALIAR A TERCEIRIZAÇÃ0 DE PROSPECÇÃ0?": "Gestão",
    "Como motivar uma equipe de vendas desengajada": "Gestão",
    "Certificação para canais e parcerias": "Canais e Parcerias",
    "Como organizar o dia a dia de uma operação volumosa": "Pré-Vendas",
    "Programa de Indicação de Clientes": "Gestão",
    "Processo, forecast e previsibilidade na pr??tica": "Executivos",
    "Processo, forecast e previsibilidade na pr\ufffd\ufffdtica": "Executivos",
    "Spin Selling como voc?? nunca viu: O poder das perguntas para fechar mais negócios": "Class",
    "Spin Selling como voc\ufffd\ufffd nunca viu: O poder das perguntas para fechar mais negócios": "Class",
    "Como se preparar para um reunião de forecast?": "Executivos",
}


def load_titulo_grupo_map():
    path = DATA / "biblioteca_pai.xlsx"
    mapping = {}
    for sheet, default_grupo in SHEETS_MAP.items():
        try:
            df = pd.read_excel(path, sheet_name=sheet, header=7)
        except Exception:
            continue
        if "Nome do conteúdo" not in df.columns:
            continue
        df = df.dropna(subset=["Nome do conteúdo"])
        if "Grupo" in df.columns:
            for titulo, grupo in zip(df["Nome do conteúdo"], df["Grupo"]):
                if pd.isna(titulo):
                    continue
                g = grupo if (isinstance(grupo, str) and grupo.strip()) else default_grupo
                mapping[titulo.strip()] = NORM_GRUPO.get(g, g)
        else:
            for titulo in df["Nome do conteúdo"]:
                if pd.isna(titulo):
                    continue
                mapping[titulo.strip()] = NORM_GRUPO.get(default_grupo, default_grupo)

    try:
        notas = pd.read_excel(path, sheet_name="NOTAS")
        notas.columns = ["titulo", "x", "grupo"][: len(notas.columns)]
        for titulo, grupo in zip(notas["titulo"], notas["grupo"]):
            if pd.isna(titulo):
                continue
            t = titulo.strip()
            if t not in mapping:
                g = grupo if isinstance(grupo, str) else "Sem Grupo Identificado"
                mapping[t] = NORM_GRUPO.get(g, g)
    except Exception:
        pass

    # correções manuais tem prioridade sobre a planilha
    mapping.update(MANUAL_OVERRIDES)

    return mapping


def _nk(s):
    """Chave de comparacao de titulos: sem acentos, sem pontuacao, sem espacos invisiveis."""
    import unicodedata
    t = unicodedata.normalize("NFKD", str(s).replace("\xa0", " ").replace("\u200b", ""))
    t = t.encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def _norm_ws(s):
    """Colapsa espacos duplos/multiplos em um so, e tira espacos nas pontas."""
    return re.sub(r"\s+", " ", s).strip()


def _map_case_insensitive(series, mapping):
    """Cruza uma coluna de titulos com o mapa titulo->grupo, tentando: match
    exato, depois ignorando maiusculas/minusculas, depois normalizando espacos
    duplicados (varios titulos da Biblioteca PAI e do Waid vem com espacamento
    ou capitalizacao diferentes e nao batiam no match exato)."""
    mapping_lower = {k.lower(): v for k, v in mapping.items()}
    mapping_norm = {_norm_ws(k).lower(): v for k, v in mapping.items()}

    mapping_nk = {}
    for k, v in mapping.items():
        mapping_nk.setdefault(_nk(k), v)
    exato = series.map(mapping)
    faltando = exato.isna()
    if faltando.any():
        via_lower = series[faltando].str.lower().map(mapping_lower)
        exato.loc[faltando] = via_lower
    faltando = exato.isna()
    if faltando.any():
        via_norm = series[faltando].apply(_norm_ws).str.lower().map(mapping_norm)
        exato.loc[faltando] = via_norm
    faltando = exato.isna()
    if faltando.any():
        # sem acentos, sem pontuacao, sem espacos invisiveis (nbsp, zero-width)
        exato.loc[faltando] = series[faltando].apply(_nk).map(mapping_nk)
    return exato


_ZOOM_CACHE = {}


def _zoom_raw():
    """Presencas das aulas ao vivo no formato da planilha (Nome da Aula, E-mail,
    Data de conclusão, Segmento). Fonte preferida: tabela consumo_zoom do Supabase
    (alimentada por sincronizar_zoom.py). Se a tabela nao existir/estiver vazia,
    cai para data/consumos_zoom.xlsx (aba 'Dados'). Retorna None se nada disponivel."""
    if "df" in _ZOOM_CACHE:
        return _ZOOM_CACHE["df"]
    df = None
    if USE_SUPABASE:
        try:
            t = _supabase_fetch("consumo_zoom", "member_email,content_title,data_conclusao,segmento", order="id")
            if len(t):
                df = t.rename(columns={
                    "member_email": "E-mail", "content_title": "Nome da Aula",
                    "data_conclusao": "Data de conclusão", "segmento": "Segmento"})
                print(f"  (Zoom: {len(df)} presencas lidas da tabela consumo_zoom do Supabase)")
        except Exception as e:
            print(f"  (Zoom: tabela consumo_zoom indisponivel no Supabase: {e})")
    if df is None:
        try:
            df = pd.read_excel(DATA / "consumos_zoom.xlsx", sheet_name="Dados")
            df = df[["Nome da Aula", "E-mail", "Data de conclusão", "Segmento"]].copy()
            print(f"  (Zoom: {len(df)} linhas lidas de consumos_zoom.xlsx - fallback)")
        except Exception as e:
            print(f"  (Zoom: sem fonte disponivel: {e})")
            df = None
    _ZOOM_CACHE["df"] = df
    return df


def load_aulas_ao_vivo():
    """Nomes das aulas ao vivo (usados para rotular 'Ao Vivo' vs 'Gravado').
    Une: nomes da tabela aulas_ao_vivo (lista completa, alimentada pela planilha),
    nomes presentes em consumo_zoom, e - como rede de seguranca - o consumos_zoom.xlsx
    do repositorio, se existir."""
    nomes = set()
    z = _zoom_raw()
    if z is not None:
        nomes |= set(z["Nome da Aula"].dropna().astype(str).str.strip().unique())
    if USE_SUPABASE:
        try:
            t = _supabase_fetch("aulas_ao_vivo", "content_title")
            if len(t):
                nomes |= set(t["content_title"].dropna().astype(str).str.strip().unique())
                print(f"  (Ao Vivo: {len(t)} nomes de aula na tabela aulas_ao_vivo)")
            else:
                print("  (Ao Vivo: tabela aulas_ao_vivo vazia)")
        except Exception as e:
            print(f"  (Ao Vivo: tabela aulas_ao_vivo indisponivel: {e})")
    try:
        x = pd.read_excel(DATA / "consumos_zoom.xlsx", sheet_name="Dados")
        nomes |= set(x["Nome da Aula"].dropna().astype(str).str.strip().unique())
    except Exception:
        pass
    nomes.discard("")
    print(f"  (Ao Vivo: {len(nomes)} nomes de aula ao vivo no total)")
    return nomes


# Segmento (coluna da planilha Consumos Zoom) -> grupo de conteudo do painel
SEGMENTO_ZOOM_GRUPO = {
    "class": "Class",
    "executivo de vendas": "Executivos",
    "pré-vendas": "Pré-Vendas",
    "pre-vendas": "Pré-Vendas",
    "gestão comercial": "Gestão",
    "gestao comercial": "Gestão",
    "canais": "Canais e Parcerias",
}


def load_presenca_zoom(mapping, emails_validos):
    """Presenca nas aulas AO VIVO (aba 'Dados' da planilha Consumos Zoom, preenchida
    manualmente pelo time). Cada linha = 1 pessoa em 1 aula ao vivo; conta como consumo
    'Ao Vivo' (e entra no MAU) mesmo que a pessoa nao tenha nenhum evento na Waid.
    So entram e-mails que existem em usuarios (convidados de fora ficam de fora)."""
    cols = ["Email", "Conteúdo", "data", "grupo", "tipo"]
    z = _zoom_raw()
    if z is None:
        return pd.DataFrame(columns=cols)
    z = z.copy()

    z["Email"] = z["E-mail"].astype(str).str.strip().str.lower()
    z["Conteúdo"] = z["Nome da Aula"].astype(str).str.strip()
    z["data"] = pd.to_datetime(z["Data de conclusão"], errors="coerce")
    z = z.dropna(subset=["data"])
    z = z[z["Conteúdo"].ne("") & z["Conteúdo"].ne("nan") & z["Email"].str.contains("@", na=False)]
    lidas = len(z)
    z = z[z["Email"].isin(emails_validos)].copy()
    fora = lidas - len(z)
    z["_dia"] = z["data"].dt.date
    z = z.drop_duplicates(subset=["Email", "Conteúdo", "_dia"]).copy()

    # grupo: 1) Biblioteca PAI pelo titulo, 2) coluna Segmento, 3) palavras-chave do titulo
    grupo = _map_case_insensitive(z["Conteúdo"], mapping)
    seg = z["Segmento"].astype(str).str.strip().str.lower().map(SEGMENTO_ZOOM_GRUPO)
    kw = z["Conteúdo"].apply(_classificar_topico_ao_vivo)
    z["grupo"] = grupo.fillna(seg).fillna(kw.where(kw != "Sem Grupo Identificado")).fillna("Sem Grupo Identificado")
    z["tipo"] = "Ao Vivo"
    print(f"  (Zoom presenca: {lidas} linhas validas, {fora} fora de usuarios, {len(z)} candidatas)")
    return z[cols]


# ---------------------------------------------------------------
# 4. CONSUMO (classes_progress)
# ---------------------------------------------------------------
def load_consumo(mapping, aulas_ao_vivo, usuarios):
    if USE_SUPABASE:
        empty_cols = ["Email", "Conteúdo", "data"]
        live = _supabase_fetch("consumo_aulas", order="id")
        historico = _supabase_fetch("consumo_aulas_historico", order="id")

        if len(live):
            # so contam como consumo os registros que a Waid marcou com 100%
            # (na pratica e o unico valor confiavel que ela envia hoje - ver
            # nota no README sobre o bug de progresso parcial reportado a Waid)
            live = live[live["progress"] == 100].copy()
        live_raw_ids = live["content_id"].astype(str) if len(live) and "content_id" in live else pd.Series(dtype=str)
        if len(live):
            live["Email"] = live["member_email"].astype(str).str.strip().str.lower()
            live["Conteúdo"] = live["content_title"].astype(str).str.strip()
            data_bruta = live["completed_at"].fillna(live["last_event_at"])
            live["data"] = pd.to_datetime(data_bruta, utc=True, errors="coerce", format="ISO8601").dt.tz_convert("America/Sao_Paulo").dt.tz_localize(None)
            live = live[empty_cols]
        else:
            live = pd.DataFrame(columns=empty_cols)

        if len(historico):
            historico["Email"] = historico["member_email"].astype(str).str.strip().str.lower()
            historico["Conteúdo"] = historico["content_title"].astype(str).str.strip()
            historico["data"] = pd.to_datetime(historico["completed_at"], utc=True, errors="coerce", format="ISO8601").dt.tz_convert("America/Sao_Paulo").dt.tz_localize(None)
            historico = historico[empty_cols]
        else:
            historico = pd.DataFrame(columns=empty_cols)

        # Cursos com varias aulas (Certificacoes, Programas, "Inicie sua jornada"...): o webhook so
        # manda 1 linha por pessoa + curso. Nesses cursos o consumo vem de consumo_licoes (1 linha por
        # aula, alimentada pelas automacoes "Aula assistida" da Waid + carga unica do export de aulas).
        licoes = pd.DataFrame(columns=empty_cols)
        try:
            mapa = _supabase_fetch("waid_licoes", select="lesson_id,pacote_content_id,pacote_content_uuid,pacote_title", order="lesson_id")
            cl = _supabase_fetch("consumo_licoes", select="member_email,lesson_id,completed_at", order="member_email,lesson_id")
        except Exception as e:  # tabelas ainda nao criadas: segue como antes
            print(f"  (sem consumo por aula: {e})")
            mapa = pd.DataFrame()
            cl = pd.DataFrame()
        if len(mapa):
            ids_pacote = set(mapa["pacote_content_id"].astype(str)) | set(mapa["pacote_content_uuid"].dropna().astype(str))
            titulos_pacote = set(mapa["pacote_title"].astype(str).str.strip().str.lower().str.replace(r"\s+", " ", regex=True))
            if len(live):
                live = live[~live_raw_ids.reindex(live.index).isin(ids_pacote)]
            if len(historico):
                historico = historico[~historico["Conteúdo"].str.lower().str.replace(r"\s+", " ", regex=True).isin(titulos_pacote)]
            if len(cl):
                cl = cl.merge(mapa, on="lesson_id", how="inner")
                licoes = pd.DataFrame({
                    "Email": cl["member_email"].astype(str).str.strip().str.lower(),
                    "Conteúdo": cl["pacote_title"].astype(str).str.strip(),
                    "data": pd.to_datetime(cl["completed_at"], utc=True, errors="coerce", format="ISO8601").dt.tz_convert("America/Sao_Paulo").dt.tz_localize(None),
                })

        # 02/12/2026: o MAU oficial passa a usar as mesmas fontes de vw_consumo_completo.
        # (a) mini aulas: a partir de "desde", o curso so conta pela linha mini_aula (55% do tempo dos blocos);
        # (b) relatorio da Waid (consumo_waid_progresso, ja_tinha = false): conclusoes que o webhook perdeu
        #     e as recuperadas a mao (ex.: WAID-9017);
        # (c) repeticoes: rever e concluir de novo em outro mes.
        extra = []
        try:
            mini = _supabase_fetch("cursos_mini_aula", select="content_id,content_uuid,desde")
        except Exception as e:
            print(f"  (sem cursos_mini_aula: {e})")
            mini = pd.DataFrame()
        desde_mini = {}
        if len(mini):
            for _, m in mini.iterrows():
                d = pd.Timestamp(m["desde"])
                desde_mini[str(m["content_id"])] = d
                if m.get("content_uuid"):
                    desde_mini[str(m["content_uuid"])] = d
            if len(live):
                ids_live = live_raw_ids.reindex(live.index)
                lim = ids_live.map(desde_mini)
                live = live[~(lim.notna() & (live["data"] >= lim))]
        try:
            wp = _supabase_fetch("consumo_waid_progresso", select="member_email,lesson_title,course_title,course_id,concluido_em,ja_tinha", order="member_email,lesson_id")
            if len(wp):
                wp = wp[~wp["ja_tinha"].fillna(False).astype(bool)]
                wp["data"] = pd.to_datetime(wp["concluido_em"], utc=True, errors="coerce", format="ISO8601").dt.tz_convert("America/Sao_Paulo").dt.tz_localize(None)
                lim = wp["course_id"].astype(str).map(desde_mini)
                wp = wp[~(lim.notna() & (wp["data"] >= lim))]
                tit = np.where(wp["lesson_title"].fillna("").str.strip().str.lower() == wp["course_title"].fillna("").str.strip().str.lower(), wp["course_title"], wp["lesson_title"])
                extra.append(pd.DataFrame({"Email": wp["member_email"].astype(str).str.strip().str.lower(), "Conteúdo": pd.Series(tit, index=wp.index).astype(str).str.strip(), "data": wp["data"]}))
            rp = _supabase_fetch("consumo_repeticoes", select="member_email,content_title,content_id,completed_at", order="member_email,content_id,mes")
            if len(rp):
                rp["data"] = pd.to_datetime(rp["completed_at"], utc=True, errors="coerce", format="ISO8601").dt.tz_convert("America/Sao_Paulo").dt.tz_localize(None)
                lim = rp["content_id"].astype(str).map(desde_mini)
                rp = rp[~(lim.notna() & (rp["data"] >= lim))]
                extra.append(pd.DataFrame({"Email": rp["member_email"].astype(str).str.strip().str.lower(), "Conteúdo": rp["content_title"].astype(str).str.strip(), "data": rp["data"]}))
            if len(mini):
                ma = _supabase_fetch("vw_consumo_completo?origem=eq.mini_aula", select="member_email,content_title,completed_at", order="member_email,content_id")
                if len(ma):
                    ma["data"] = pd.to_datetime(ma["completed_at"], utc=True, errors="coerce", format="ISO8601").dt.tz_convert("America/Sao_Paulo").dt.tz_localize(None)
                    extra.append(pd.DataFrame({"Email": ma["member_email"].astype(str).str.strip().str.lower(), "Conteúdo": ma["content_title"].astype(str).str.strip(), "data": ma["data"]}))
        except Exception as e:
            print(f"  (sem relatorio da Waid / repeticoes: {e})")
        print(f"  (via Supabase: {len(live)} eventos em tempo real + {len(historico)} do historico + {len(licoes)} aulas de cursos com varias aulas + {sum(len(x) for x in extra)} do relatorio da Waid e repeticoes)")
        cp = pd.concat([historico, live, licoes] + extra, ignore_index=True)
        cp = cp.dropna(subset=["data"])
    else:
        cp = pd.read_excel(DATA / "classes_progress.xlsx")
        cp["Email"] = cp["Email"].astype(str).str.strip().str.lower()
        cp["Nome da aula"] = cp["Nome da aula"].astype(str).str.strip()
        cp["Conteúdo"] = cp["Conteúdo"].astype(str).str.strip()
        cp["data"] = pd.to_datetime(cp["Data de conclusão"], format="%d/%m/%Y %H:%M", errors="coerce")
        cp = cp.dropna(subset=["data"])

    # "Conteúdo" bate com a Biblioteca PAI com taxa de match bem maior que "Nome da aula"
    # (que às vezes vem com prefixo de módulo/expert concatenado). Usamos Conteúdo como
    # chave de cruzamento de grupo e de identificação de aula ao vivo.
    cp["grupo"] = _map_case_insensitive(cp["Conteúdo"], mapping).fillna("Sem Grupo Identificado")
    aulas_ao_vivo_lower = {a.lower() for a in aulas_ao_vivo}
    cp["tipo"] = np.where(
        cp["Conteúdo"].isin(aulas_ao_vivo) | cp["Conteúdo"].str.lower().isin(aulas_ao_vivo_lower),
        "Ao Vivo", "Gravado"
    )

    # Presenca nas aulas ao vivo (planilha Zoom): soma ao consumo, sem duplicar quem ja
    # tem evento da mesma aula na Waid (mesmo e-mail + mesmo titulo).
    zoom = load_presenca_zoom(mapping, set(usuarios["email"]))
    if len(zoom):
        ja_na_waid = set(zip(cp["Email"], cp["Conteúdo"].str.lower()))
        novo = [(e, c.lower()) not in ja_na_waid for e, c in zip(zoom["Email"], zoom["Conteúdo"])]
        zoom = zoom[novo]
        print(f"  (Zoom presenca: +{len(zoom)} presencas somadas ao consumo, "
              f"{len(set(zoom['Email']) - set(cp['Email']))} pessoas que nao apareciam na Waid)")
        cp = pd.concat([cp, zoom], ignore_index=True)
    n_antes = len(cp)
    cp = _sem_emails_fora(cp, "Email")
    if n_antes != len(cp):
        print(f"  ({n_antes - len(cp)} aulas de contas fora da analise removidas do consumo)")
    cp["data"] = pd.to_datetime(cp["data"])  # garante dtype unico apos concat (resolucoes ns/us)
    cp["semana"] = cp["data"].dt.strftime("%G-W%V")
    cp["mes"] = cp["data"].dt.strftime("%Y-%m")

    email_status = usuarios.drop_duplicates(subset="email").set_index("email")[
        ["usuario_ativo", "status_conta", "nome_conta", "id_conta", "csm"]
    ]
    cp = cp.join(email_status, on="Email")
    return cp


# ---------------------------------------------------------------
# 5. AGREGACOES DE CONSUMO
# ---------------------------------------------------------------
def agregacoes_consumo(cp):
    def agg_consumo(freq_col):
        return (
            cp.groupby([freq_col, "grupo", "tipo"]).size().reset_index(name="aulas_assistidas").sort_values(freq_col)
        )


    def agg_users(freq_col):
        return (
            cp.dropna(subset=["Email"])
            .groupby([freq_col, "grupo", "tipo"])["Email"]
            .nunique()
            .reset_index(name="usuarios_unicos")
            .sort_values(freq_col)
        )

    consumo_semana = agg_consumo("semana")
    consumo_mes = agg_consumo("mes")
    users_semana = agg_users("semana")
    users_mes = agg_users("mes")

    mau_mes = cp.dropna(subset=["Email"]).groupby("mes")["Email"].nunique().reset_index(name="mau").sort_values("mes")
    mau_mes["variacao_pct"] = mau_mes["mau"].pct_change() * 100

    # MAU so entre usuarios cuja conta esta ativa HOJE (mesmo criterio usado no card
    # "Usuarios Ativos") -- usado pra comparar lado a lado com o MAU total (todo mundo
    # que assistiu, tenha a conta ativa ou nao hoje).
    mau_mes_ativos = (
        cp.dropna(subset=["Email"])[cp["usuario_ativo"] == True]
        .groupby("mes")["Email"].nunique().reset_index(name="mau_ativos").sort_values("mes")
    )

    # Volume medio considera so os ultimos 12 meses FECHADOS (exclui o mes parcial e os
    # meses iniciais de baixíssimo volume, que distorciam a media historica pra baixo).
    vol_mes = cp.groupby("mes").size().reset_index(name="total_aulas").sort_values("mes")
    usuarios_por_mes = cp.groupby("mes")["Email"].nunique()
    meses_fechados = [m for m in vol_mes["mes"] if m != MES_ATUAL]
    ultimos_12 = meses_fechados[-12:]
    vol_ultimos_12 = vol_mes[vol_mes["mes"].isin(ultimos_12)]
    media_aulas_mes = float(vol_ultimos_12["total_aulas"].mean()) if len(vol_ultimos_12) else None
    media_por_usuario = float(
        (vol_ultimos_12.set_index("mes")["total_aulas"] / usuarios_por_mes.reindex(ultimos_12)).mean()
    ) if len(vol_ultimos_12) else None

    return (
        consumo_semana, consumo_mes, users_semana, users_mes, mau_mes, mau_mes_ativos,
        {
            "media_aulas_por_mes": media_aulas_mes,
            "media_aulas_por_usuario_mes": media_por_usuario,
            "periodo": f"{ultimos_12[0]} a {ultimos_12[-1]}" if ultimos_12 else "—",
        },
    )


# ---------------------------------------------------------------
# 5b. MAU POR GRUPO DE CONTEUDO (aprofundamento da aba Usuarios & MAU)
# ---------------------------------------------------------------
def mau_por_grupo(cp):
    """MAU mensal por grupo de conteudo: usuarios unicos que consumiram
    QUALQUER aula daquele grupo naquele mes (ao vivo + gravado somados sem
    duplicar usuario)."""
    mau_grupo = (
        cp.dropna(subset=["Email"])
        .groupby(["mes", "grupo"])["Email"]
        .nunique()
        .reset_index(name="mau")
        .sort_values("mes")
    )
    return mau_grupo


# ---------------------------------------------------------------
# 5c. PACE DE MAU (meta x realizado, global e por grupo de acesso)
# ---------------------------------------------------------------
# Metrica do PACE: % da base ativa (usuarios.status = true) que concluiu
# pelo menos 1 aula no mes. Numerador e denominador sao a MESMA populacao
# (so usuarios ativos), o que permite abrir por grupo de acesso sem
# distorcer. Obs.: e um pouco diferente do card antigo "MAU % da base
# ativa", que soma no numerador quem ja esta inativo hoje.
#
# Metas:
#   metas_mau.csv        -> mes (AAAA-MM), meta_mau_pct   (meta global)
#   metas_mau_grupo.csv  -> mes, grupo, meta_mau_pct      (OPCIONAL: meta manual
#                           por grupo; se nao existir, a meta do grupo e
#                           calculada automaticamente -- ver _meta_grupo abaixo)
GRUPOS_ACESSO = ["Full Pass", "Pré-Vendas", "Executivos", "Gestão", "Canais", "Class", "Sem Grupo de Acesso"]
PACE_MESES_CURVA = 6      # quantos meses fechados formam a curva "normal" de acumulo do MAU no mes
PACE_MESES_BASELINE = 3   # quantos meses fechados definem o "peso" historico de cada grupo
PACE_AMOSTRA_MIN = 30     # abaixo disso o grupo e sinalizado como amostra pequena


def _norm_grupo_acesso(parte):
    p = parte.strip().lower()
    if not p:
        return None
    if "full" in p:
        return "Full Pass"
    if "pré-venda" in p or "pre-venda" in p or "pré venda" in p or "pre venda" in p:
        return "Pré-Vendas"
    if "execut" in p:
        return "Executivos"
    if "gest" in p:
        return "Gestão"
    if "canal" in p or "canais" in p:
        return "Canais"
    if "class" in p:
        return "Class"
    if "sem grupo" in p:
        return "Sem Grupo de Acesso"
    return parte.strip()


def grupos_acesso_do_usuario(valor):
    if not isinstance(valor, str) or not valor.strip():
        return ["Sem Grupo de Acesso"]
    gs = []
    for parte in valor.split(","):
        g = _norm_grupo_acesso(parte)
        if g and g not in gs:
            gs.append(g)
    return gs or ["Sem Grupo de Acesso"]


def _ler_metas():
    globais, por_grupo = {}, {}
    p = DATA / "metas_mau.csv"
    if p.exists():
        m = pd.read_csv(p, dtype={"mes": str})
        globais = {str(r.mes).strip(): float(r.meta_mau_pct) for r in m.itertuples() if pd.notna(r.meta_mau_pct)}
    p = DATA / "metas_mau_grupo.csv"
    if p.exists():
        m = pd.read_csv(p, dtype={"mes": str})
        for r in m.itertuples():
            if pd.notna(r.meta_mau_pct):
                g = _norm_grupo_acesso(str(r.grupo)) or str(r.grupo)
                por_grupo.setdefault(g, {})[str(r.mes).strip()] = float(r.meta_mau_pct)
    return globais, por_grupo


def _curva_pace(dias_por_mes_ativos, meses, dias_mes_atual):
    """Curva media de acumulo do MAU dentro do mes: para cada mes fechado,
    % do MAU final que ja tinha sido atingido em cada fracao do mes. Dias
    diferentes (28/30/31) sao alinhados pela fracao do mes decorrida. Retorna
    uma lista de tamanho dias_mes_atual com a fracao esperada ao fim de cada dia."""
    alvo = np.arange(1, dias_mes_atual + 1) / dias_mes_atual
    curvas = []
    for mes in meses:
        primeiro_dia = dias_por_mes_ativos.get(mes)
        if primeiro_dia is None or len(primeiro_dia) == 0:
            continue
        n_dias = pd.Period(mes).days_in_month
        contagem = np.bincount(primeiro_dia.values, minlength=n_dias + 1)[1:n_dias + 1]
        acum = np.cumsum(contagem) / contagem.sum()
        t = np.arange(1, n_dias + 1) / n_dias
        curvas.append(np.interp(alvo, np.concatenate([[0], t]), np.concatenate([[0], acum])))
    if not curvas:
        return list(alvo)  # sem historico: assume ritmo linear
    curva = np.mean(curvas, axis=0)
    curva[-1] = 1.0
    return [round(float(x), 4) for x in curva]


def mau_pace(cp, usuarios, sem_vis=False):
    metas_globais, metas_manuais = _ler_metas()

    # todos os usuarios (inclusive quem ja saiu): cada mes usa a base de quem estava la naquele mes
    un = um_por_email(usuarios)
    un["grupos"] = un["grupo_acesso"].apply(grupos_acesso_do_usuario)
    email_grupos = un.set_index("email")["grupos"].to_dict()
    ativos_set = set(un.loc[un["usuario_ativo"], "email"])

    # consumo de quem esta (ou esteve) na base, ate o fim de ONTEM (o dia de hoje
    # ainda esta em andamento e distorceria a comparacao com a curva)
    c = cp.dropna(subset=["Email"])
    c = c[c["Email"].isin(email_grupos.keys()) & (c["data"] < TODAY)][["Email", "data", "mes"]].copy()
    c["dia"] = c["data"].dt.day

    ref = TODAY - pd.Timedelta(days=1)
    mes_pace = MES_ATUAL
    dias_mes = pd.Period(mes_pace).days_in_month
    dia_ref = TODAY.day - 1  # dias completos do mes corrente

    # primeiro dia de atividade de cada usuario em cada mes
    primeiro = c.groupby(["mes", "Email"])["dia"].min().reset_index()

    meses_fechados = sorted(m for m in primeiro["mes"].unique() if m < mes_pace)
    meses_curva = meses_fechados[-PACE_MESES_CURVA:]
    curva = _curva_pace(
        {m: primeiro.loc[primeiro["mes"] == m, "dia"] for m in meses_curva}, meses_curva, dias_mes
    )

    meses_hist = meses_fechados[-12:] + [mes_pace]
    base_meses_baseline = meses_fechados[-PACE_MESES_BASELINE:]

    # Mes corrente: base de hoje + quem SAIU neste mes mas assistiu aula (conta de churn do mes, inativado
    # na Waid): engajamento conta para a meta (decisao do Gui, 24/10/2026). Quem saiu e nao assistiu fica de fora.
    ini_mes = pd.Period(mes_pace, "M").start_time
    assistiu_mes = set(c.loc[c["mes"] == mes_pace, "Email"])
    saiu_assistiu = set(un.loc[(~un["usuario_ativo"]) & (un["data_saida"] >= ini_mes), "email"]) & assistiu_mes
    base_pace = ativos_set | saiu_assistiu

    base_sets = {m: base_do_mes(un, m) for m in meses_hist}
    base_sets[mes_pace] = base_pace  # mes corrente: ativos de hoje + saiu no mes e assistiu
    # 24/11/2026 (Gui): visao "sem visualizadores" -- quem tem a tag Visualizador na Waid sai da base
    # do mes, a menos que tenha assistido aula naquele mes (ai conta normalmente).
    if sem_vis and "tags" in un.columns:
        vis = set(un.loc[un["tags"].apply(lambda t: isinstance(t, (list, tuple)) and any("visualiz" in str(x).lower() for x in t)), "email"])
        if vis:
            for m in list(base_sets):
                base_sets[m] = base_sets[m] - (vis - set(primeiro.loc[primeiro["mes"] == m, "Email"]))
            base_pace = base_sets[mes_pace]

    def serie(emails_grupo):
        base = len(emails_grupo & base_pace)
        hist = []
        for m in meses_hist:
            e_m = emails_grupo & base_sets[m]
            n = int(((primeiro["mes"] == m) & primeiro["Email"].isin(e_m)).sum())
            hist.append({"mes": m, "mau": n, "base": len(e_m), "pct": round(n / len(e_m) * 100, 2) if e_m else None})
        prim_a = primeiro[primeiro["Email"].isin(emails_grupo & base_pace)]
        atual = prim_a.loc[prim_a["mes"] == mes_pace, "dia"]
        cont = np.bincount(atual.values, minlength=dias_mes + 1)[1:dias_mes + 1]
        acum = np.cumsum(cont)[:max(dia_ref, 0)]
        diario = [round(float(x) / base * 100, 2) if base else None for x in acum]
        diario_n = [int(x) for x in acum]
        baseline = [h["pct"] for h in hist if h["mes"] in base_meses_baseline and h["pct"] is not None]
        return hist, diario, diario_n, (float(np.mean(baseline)) if baseline else None)

    blocos = []
    todos = set(email_grupos.keys())
    hist_t, diario_t, diario_n_t, baseline_t = serie(todos)
    blocos.append({
        "grupo": "Base inteira", "base_ativa": len(todos & ativos_set), "indice": 1.0,
        "amostra_pequena": False, "meta_origem": "global",
        "metas": dict(metas_globais), "historico": hist_t, "diario": diario_t,
        "diario_n": diario_n_t, "baseline_pct": round(baseline_t, 2) if baseline_t else None,
    })

    for g in GRUPOS_ACESSO:
        emails_g = {e for e, gs in email_grupos.items() if g in gs}
        base_g = len(emails_g & ativos_set)
        if base_g == 0:
            continue
        hist_g, diario_g, diario_n_g, baseline_g = serie(emails_g)
        # Meta automatica do grupo: aplica sobre a meta global o "peso" historico
        # do grupo (MAU% medio do grupo / MAU% medio da base nos ultimos meses
        # fechados). Grupo que historicamente engaja acima da media tem meta
        # proporcionalmente maior, e vice-versa -- todos precisam do MESMO
        # crescimento relativo que a meta global pede.
        indice = (baseline_g / baseline_t) if (baseline_g is not None and baseline_t) else 1.0
        metas_g = {m: round(min(v * indice, 100.0), 1) for m, v in metas_globais.items()}
        origem = "automática"
        if g in metas_manuais:
            metas_g.update(metas_manuais[g])
            origem = "manual"
        blocos.append({
            "grupo": g, "base_ativa": base_g, "indice": round(indice, 3),
            "amostra_pequena": base_g < PACE_AMOSTRA_MIN, "meta_origem": origem,
            "metas": metas_g, "historico": hist_g, "diario": diario_g, "diario_n": diario_n_g,
            "baseline_pct": round(baseline_g, 2) if baseline_g is not None else None,
        })

    print(f"  (PACE MAU: {mes_pace}, dia {dia_ref}/{dias_mes}, curva de {len(meses_curva)} meses, "
          f"base ativa {len(todos & ativos_set)}, {len(blocos) - 1} grupos de acesso, "
          f"{len(metas_globais)} metas globais)")
    return {
        "mes": mes_pace,
        "dias_no_mes": dias_mes,
        "dia_ref": dia_ref,
        "data_ref": ref.strftime("%Y-%m-%d"),
        "curva": curva,
        "meses_curva": meses_curva,
        "meses_baseline": base_meses_baseline,
        "grupos": blocos,
    }


# ---------------------------------------------------------------
# 6. REVIEWS
# ---------------------------------------------------------------
def load_reviews(mapping):
    rv = pd.read_excel(DATA / "reviews_contents.xlsx")
    rv = _sem_emails_fora(rv, "Email")
    rv["Curso"] = rv["Curso"].astype(str).str.strip()
    rv["grupo"] = _map_case_insensitive(rv["Curso"], mapping).fillna("Sem Grupo Identificado")
    nota_grupo = rv.groupby("grupo")["Avaliação"].agg(["mean", "count"]).reset_index()
    nota_grupo.columns = ["grupo", "nota_media", "qtd_avaliacoes"]
    nota_grupo["nota_media"] = nota_grupo["nota_media"].round(2)
    nota_grupo["tipo"] = "Gravado"

    # detalhe individual, para a tabela de nota + grupo + comentario qualitativo
    rv["Email"] = rv["Email"].astype(str).str.strip().str.lower() if "Email" in rv.columns else ""
    detalhe = rv[["Aluno", "Curso", "grupo", "Avaliação", "Mensagem", "Data da Avaliação", "Email"]].copy()
    detalhe.columns = ["aluno", "curso", "grupo", "nota", "comentario", "data", "email"]
    detalhe["comentario"] = detalhe["comentario"].fillna("")
    detalhe["tipo"] = "Gravado"
    detalhe = detalhe.sort_values("nota", ascending=True)

    return nota_grupo, detalhe


def _classificar_topico_ao_vivo(topico):
    """Classifica o topico da reuniao Zoom no grupo de conteudo, usando os
    prefixos de marca que a PipeLovers usa nos titulos das sessoes ao vivo
    (ex: 'PipeLovers💜 Canais & Parcerias:', 'PipeLovers🧡 Executivos de
    Vendas:', 'PipeLovers💚SDRs:' etc) -- mais robusto que tentar casar o
    titulo inteiro com a Biblioteca PAI, que nem sempre tem a sessao ao vivo
    cadastrada com o mesmo texto."""
    if not isinstance(topico, str) or not topico.strip() or topico.strip() == "N/D":
        return "Sem Grupo Identificado"
    t = topico.lower()
    if "canais" in t or "parcerias" in t:
        return "Canais e Parcerias"
    if "gestão comercial" in t or "gestao comercial" in t or "programa de gestão" in t or "programa de gestao" in t:
        return "Gestão"
    if "executivos de vendas" in t:
        return "Executivos"
    if "certificação de vendedores b2b" in t or "certificacao de vendedores b2b" in t:
        return "Executivos"
    if "sdrs" in t or "pré-vendas" in t or "pre-vendas" in t or "especialização em prospecção" in t or "especializacao em prospeccao" in t:
        return "Pré-Vendas"
    if "certificação em inteligência artificial" in t or "certificacao em inteligencia artificial" in t or "bench" in t:
        return "Programas Especiais"
    if "class" in t:
        return "Class"
    return "Sem Grupo Identificado"


def _ler_csat_generico(path, header_marker, cols):
    """Le um export de CSAT/enquete do Zoom (pesquisa OU enquete -- os dois
    formatos que a PipeLovers ja usou pra coletar nota das aulas ao vivo).
    O arquivo vem com secoes extras antes da tabela de respostas de verdade
    e com colunas 'fantasma' de padding no final -- pulamos ate a linha do
    cabecalho real (identificada por header_marker) e usamos so as colunas
    que interessam (len(cols))."""
    if not path.exists():
        return None
    with open(path, encoding="utf-8-sig") as f:
        linhas = f.readlines()
    header_idx = next(
        (i for i, l in enumerate(linhas) if l.startswith(header_marker) or l.startswith(f'#,"{header_marker.split(",",1)[1]}')),
        None,
    )
    if header_idx is None:
        return None
    rv = pd.read_csv(
        path, skiprows=header_idx + 1, header=None, usecols=range(len(cols)), names=cols, encoding="utf-8-sig"
    )
    return rv


def load_csat_ao_vivo():
    """Le o(s) export(s) de CSAT das sessoes ao vivo.

    A PipeLovers trocou de formulario no Zoom em 21/08/2026: ate 20/08/2026 os
    dados vinham de uma "Pesquisa" (survey), com coluna extra "ID do usuario";
    a partir de 21/08/2026 vem de uma "Enquete" (poll), sem essa coluna e com
    o topico se chamando "Topico/nome" em vez de "Topico da Reuniao". O
    conteudo (aluno, topico, notas, comentario, data) e equivalente nos dois,
    entao lemos os dois arquivos (quando existirem) e concatenamos -- sem
    sobreposicao de datas entre eles, nao ha risco de duplicar.

    csat_ao_vivo_historico.csv -> export congelado do formulario antigo
                                   (Pesquisa de Satisfacao), ate 20/08/2026.
                                   So existe pra nao perder o historico -- nao
                                   precisa ser reexportado.
    csat_ao_vivo.csv           -> export mais recente do formulario atual
                                   (Enquete "Avaliacao da Aula"), sempre
                                   cumulativo desde 21/08/2026. Reexportar e
                                   sobrescrever esse arquivo sempre que quiser
                                   atualizar os dados ao vivo.
    """
    cols_pesquisa_antiga = [
        "idx", "id_usuario", "nome_usuario", "email", "data_envio", "coletado_de", "topico",
        "id_reuniao", "nome_resposta", "nota_geral", "nota_aplicacao", "nota_conhecimento",
        "nota_comunicacao", "comentario_critica", "comentario_sugestao",
    ]
    cols_enquete_atual = [
        "idx", "nome_usuario", "email", "data_envio", "coletado_de", "topico",
        "id_reuniao", "nome_resposta", "nota_geral", "nota_aplicacao", "nota_conhecimento",
        "nota_comunicacao", "comentario_critica", "comentario_sugestao",
    ]

    partes = []
    rv_antiga = _ler_csat_generico(
        DATA / "csat_ao_vivo_historico.csv", "#,ID do usuário", cols_pesquisa_antiga
    )
    if rv_antiga is not None:
        partes.append(rv_antiga)

    rv_atual = _ler_csat_generico(
        DATA / "csat_ao_vivo.csv", "#,Nome de usuário", cols_enquete_atual
    )
    if rv_atual is not None:
        partes.append(rv_atual)

    if not partes:
        return pd.DataFrame(columns=["grupo", "nota_media", "qtd_avaliacoes", "tipo"]), pd.DataFrame(
            columns=["aluno", "curso", "grupo", "nota", "comentario", "data", "tipo", "email"]
        )

    rv = pd.concat(partes, ignore_index=True)
    rv = _sem_emails_fora(rv, "email")
    rv["grupo"] = rv["topico"].apply(_classificar_topico_ao_vivo)

    nota_grupo_vivo = rv.groupby("grupo")["nota_geral"].agg(["mean", "count"]).reset_index()
    nota_grupo_vivo.columns = ["grupo", "nota_media", "qtd_avaliacoes"]
    nota_grupo_vivo["nota_media"] = nota_grupo_vivo["nota_media"].round(2)
    nota_grupo_vivo["tipo"] = "Ao Vivo"

    rv["email"] = rv["email"].astype(str).str.strip().str.lower()
    detalhe_vivo = rv[["nome_resposta", "topico", "grupo", "nota_geral", "comentario_critica", "data_envio", "email"]].copy()
    detalhe_vivo.columns = ["aluno", "curso", "grupo", "nota", "comentario", "data", "email"]
    detalhe_vivo["comentario"] = detalhe_vivo["comentario"].fillna("")
    detalhe_vivo["aluno"] = detalhe_vivo["aluno"].fillna("—")
    detalhe_vivo["tipo"] = "Ao Vivo"
    detalhe_vivo = detalhe_vivo.dropna(subset=["nota"]).sort_values("nota", ascending=True)

    return nota_grupo_vivo, detalhe_vivo


# ---------------------------------------------------------------
# 6b. FAIXAS DE MAU POR CONTA (saude da carteira)
# ---------------------------------------------------------------
def mau_buckets(empresas_df):
    total = len(empresas_df)
    if total == 0:
        return {"acima_50": {"n": 0, "pct": 0}, "entre_25_49": {"n": 0, "pct": 0}, "abaixo_25": {"n": 0, "pct": 0}, "total": 0}
    acima_50 = int((empresas_df["mau_pct"] >= 50).sum())
    entre_25_49 = int(((empresas_df["mau_pct"] >= 25) & (empresas_df["mau_pct"] < 50)).sum())
    abaixo_25 = int((empresas_df["mau_pct"] < 25).sum())
    return {
        "acima_50": {"n": acima_50, "pct": round(acima_50 / total * 100, 1)},
        "entre_25_49": {"n": entre_25_49, "pct": round(entre_25_49 / total * 100, 1)},
        "abaixo_25": {"n": abaixo_25, "pct": round(abaixo_25 / total * 100, 1)},
        "total": total,
    }


# ---------------------------------------------------------------
# 7. DOWNLOADS x CONSUMO
# ---------------------------------------------------------------
def load_downloads(cp):
    dl = pd.read_excel(DATA / "downloads.xlsx")
    dl["E-mail"] = dl["E-mail"].astype(str).str.strip().str.lower()
    dl = _sem_emails_fora(dl, "E-mail")
    dl["Conteúdo"] = dl["Conteúdo"].astype(str).str.strip()
    watched_pairs = set(zip(cp["Email"], cp["Conteúdo"]))
    dl["assistiu_depois"] = dl.apply(lambda r: (r["E-mail"], r["Conteúdo"]) in watched_pairs, axis=1)
    return {
        "baixou_e_assistiu": int(dl["assistiu_depois"].sum()),
        "baixou_nao_assistiu": int((~dl["assistiu_depois"]).sum()),
        "total_downloads": int(len(dl)),
    }


# ---------------------------------------------------------------
# 8. DORMENTES
# ---------------------------------------------------------------
def dormentes(usuarios, cp):
    last_consumo = cp.groupby("Email")["data"].max()
    usuarios = usuarios.copy()
    usuarios["ultimo_consumo"] = usuarios["email"].map(last_consumo)
    usuarios["nunca_consumiu"] = usuarios["ultimo_consumo"].isna()
    usuarios["dias_desde_ultimo"] = (TODAY - usuarios["ultimo_consumo"]).dt.days

    ativos = usuarios[usuarios["usuario_ativo"]].copy()
    nunca_mask = ativos["nunca_consumiu"]
    seis_mask = (~nunca_mask) & (ativos["dias_desde_ultimo"] > 182)
    tres_mask = (~nunca_mask) & (ativos["dias_desde_ultimo"] > 90)

    def to_lista(mask):
        cols = ["nome", "email", "nome_conta", "csm", "dias_desde_ultimo"]
        d = ativos.loc[mask, cols].copy()
        d["dias_desde_ultimo"] = d["dias_desde_ultimo"].apply(lambda x: None if pd.isna(x) else int(x))
        d = d.rename(columns={"nome": "nome_usuario"})
        d = d.fillna({"nome_conta": "—", "csm": "—"})
        return d.sort_values("dias_desde_ultimo", ascending=False, na_position="first").to_dict("records")

    resumo = {
        "nunca_consumiram": int(nunca_mask.sum()),
        "sem_consumo_6m": int(seis_mask.sum()),
        "sem_consumo_3m": int(tres_mask.sum()),
        "total_usuarios_ativos": int(len(ativos)),
        "total_usuarios": int(len(usuarios)),
    }
    listas = {
        "nunca": to_lista(nunca_mask),
        "seis_meses": to_lista(seis_mask),
        "tres_meses": to_lista(tres_mask),
    }
    return usuarios, resumo, listas


# ---------------------------------------------------------------
# 9. EMPRESAS ATIVAS (MAU% por conta)
# ---------------------------------------------------------------
def empresas_ativas(usuarios, cp, contas, conta_csm_map):
    consumo_mes_email = cp[cp["mes"] == ULTIMO_MES_FECHADO].groupby("Email").size()
    usuarios = usuarios.copy()
    # base da conta no ultimo mes fechado: quem estava la naquele mes (nao a base de hoje)
    base_ref = base_do_mes(um_por_email(usuarios), ULTIMO_MES_FECHADO)
    usuarios["na_base_mes_ref"] = usuarios["email"].isin(base_ref)
    usuarios["ativo_mes_ref"] = usuarios["na_base_mes_ref"] & usuarios["email"].isin(consumo_mes_email.index)

    por_conta = usuarios.groupby("id_conta").agg(
        total_usuarios=("id", "count"),
        base_mes=("na_base_mes_ref", "sum"),
        usuarios_ativos_mes=("ativo_mes_ref", "sum"),
    ).reset_index()

    # parte de TODAS as contas ativas (nao so das que tem usuario cadastrado em /usuarios),
    # pra nao perder contas sem nenhum usuario na contagem total.
    ativas_base = contas[contas["status_conta"] == "Ativa"][["id", "nome"]].rename(
        columns={"id": "id_conta", "nome": "nome_conta"}
    )
    ativas = ativas_base.merge(por_conta, on="id_conta", how="left")
    ativas["total_usuarios"] = ativas["total_usuarios"].fillna(0).astype(int)
    ativas["base_mes"] = ativas["base_mes"].fillna(0).astype(int)
    ativas["usuarios_ativos_mes"] = ativas["usuarios_ativos_mes"].fillna(0).astype(int)
    ativas["csm"] = ativas["id_conta"].map(conta_csm_map).fillna("—")
    ativas["mau_pct"] = np.where(
        ativas["base_mes"] > 0,
        (ativas["usuarios_ativos_mes"] / ativas["base_mes"] * 100).round(1),
        0.0,
    )
    return ativas.sort_values("mau_pct", ascending=False)


# ---------------------------------------------------------------
# 10. TIME TO FIRST VALUE (TTFV)
# ---------------------------------------------------------------
def ttfv(usuarios, cp):
    primeiro_consumo = cp.groupby("Email")["data"].min()
    u = usuarios.copy()
    u["primeiro_consumo"] = u["email"].map(primeiro_consumo)
    valid = u.dropna(subset=["primeiro_consumo", "data_criacao"])
    dias = (valid["primeiro_consumo"].dt.tz_localize(None) - valid["data_criacao"]).dt.days
    dias = dias[(dias >= 0) & (dias <= 365)]
    if len(dias) == 0:
        return {"media_dias": None, "mediana_dias": None, "amostra": 0}
    return {
        "media_dias": round(float(dias.mean()), 1),
        "mediana_dias": float(dias.median()),
        "amostra": int(len(dias)),
    }


# ---------------------------------------------------------------
# 11. RETENCAO POR COORTE (ativacao)
# ---------------------------------------------------------------
def cohort_retencao(cp, inicio="2026-01"):
    primeiro_consumo = cp.groupby("Email")["data"].min()
    ativos_por_mes = cp.groupby("mes")["Email"].apply(set)
    cohort_mes = primeiro_consumo.dt.strftime("%Y-%m")

    meses_ordenados = sorted(ativos_por_mes.index)
    if len(meses_ordenados) < 2:
        return []
    # cohorts desde o inicio do ano corrente ate o mes mais recente com dado (inclui o mes parcial)
    cohorts_recentes = [m for m in meses_ordenados if m >= inicio]

    resultado = []
    for i, cm in enumerate(cohorts_recentes):
        usuarios_cohort = set(cohort_mes[cohort_mes == cm].index)
        if not usuarios_cohort:
            continue
        linha = {"cohort": cm, "tamanho": len(usuarios_cohort)}
        idx_cm = meses_ordenados.index(cm)
        for offset in range(0, 10):
            idx = idx_cm + offset
            if idx >= len(meses_ordenados):
                linha[f"m{offset}"] = None
                continue
            mes_alvo = meses_ordenados[idx]
            ativos_no_mes = ativos_por_mes.get(mes_alvo, set())
            retidos = len(usuarios_cohort & ativos_no_mes)
            linha[f"m{offset}"] = round(retidos / len(usuarios_cohort) * 100, 1)
        resultado.append(linha)
    return resultado


# ---------------------------------------------------------------
# 12. LEAD TIME ENTRE FIM DO CONSUMO E CHURN
# ---------------------------------------------------------------
def lead_time_churn(contratos, usuarios, cp):
    churned = contratos[~contratos["ativo"]].dropna(subset=["data_churn"])
    last_consumo_conta = cp.dropna(subset=["id_conta"]).groupby("id_conta")["data"].max()
    dias_list = []
    for _, row in churned.iterrows():
        ultimo = last_consumo_conta.get(row["conta_id"])
        if ultimo is None or pd.isna(ultimo):
            continue
        churn_date = row["data_churn"].tz_localize(None) if row["data_churn"].tzinfo else row["data_churn"]
        d = (churn_date - ultimo).days
        if -30 <= d <= 730:  # remove outliers grosseiros
            dias_list.append(d)
    if not dias_list:
        return {"media_dias": None, "mediana_dias": None, "amostra": 0}
    s = pd.Series(dias_list)
    return {"media_dias": round(float(s.mean()), 1), "mediana_dias": float(s.median()), "amostra": int(len(s))}


# ---------------------------------------------------------------
# 13. AULAS SEM GRUPO IDENTIFICADO
# ---------------------------------------------------------------
# ---------------------------------------------------------------
# CONSUMO AVULSO POR DESIGN (decisao do Gui, 24/10/2026): conteudo que nao
# pertence a um grupo de conteudo da Biblioteca PAI e conta so como consumo
# (podcast, masterclass/webinar, trilhas de clientes como a TotalPass,
# acessos/onboarding de parceiros e aulas de teste). Continua no MAU; so deixa
# de aparecer como "aula sem grupo" na aba Qualidade de Dados.
# ---------------------------------------------------------------
AVULSO_REGRAS = [
    ("Podcast Vamos de Vendas", re.compile(r"vamos de vendas|\bvdv\b", re.I)),
    ("Teste", re.compile(r"^(aula )?teste\b|\[teste\]|^teste ", re.I)),
    ("TotalPass e trilhas de clientes", re.compile(r"totalpass|\btp\b", re.I)),
]
AVULSO_TITULOS = {
    "Clientes e parceiros (acessos e onboarding)": [
        "Zoho CRM", "BESTSELLERS", "Meetz", "MeetRox", "Acesso Rapport", "SalesHunter", "Dynamis na Imprensa",
        "Checkmob", "8DHubify", "Intexfy", "Exchange", "Elephan", "Partner Pro", "Wati", "TotalPass",
    ],
    "TotalPass e trilhas de clientes": [
        "Introdução ao pré-vendas", "Jornada do Cliente", "Oratória para Vendedores B2B", "Abordagem",
        "Estudo de Caso Pré Vendas", "Ferramentas Pré Vendas", "Boas Práticas Pré Vendas",
        "Metodologia Vendas Diretas", "Metodologia Trade Marketing", "Ferramentas CS Indiretos",
        "Mercado de Benefícios e Concorrentes", "Para quem vendemos", "Glossário", "Trilha Onboarding CSs",
        "Comunidade Pré-Vendas", "Comunidade Gestão", "EXECUTIVOS DE VENDAS", "PIPELOVERS CLASS",
    ],
    "Masterclass e webinars": [
        "Como Melhorar os Resultados Comerciais com uma Gestão Eficiente de Dados no CRM",
        "9 Passos para Gerar 40% de Incremento em Vendas",
        "Estratégias Avançadas de WhatsApp para Geração de Receita",
        "CRM + WhatsApp: a Integração que Destrava seu Time de Vendas",
        "O que Ninguém te Contou Sobre Inteligência Comercial",
        "O que Todo Gestor Queria: Controle Real da Prospecção Comercial",
        "Técnicas de Vendas B2B: o que líderes precisam garantir no time",
        "De Canais de Comunicação a Canais de Receita",
        "Agentes de IA: o Futuro da Gestão Comercial é Preditivo",
        "Como Triplicar sua Geração de Leads com WhatsApp e ChatBot",
        "Os Bastidores da Previsibilidade em Vendas: Como Transformar Rotina em Resultado",
        "O Impacto de Social Media na Estratégia de Vendas B2B",
        "Como criar seu primeiro agente de IA em 2 minutos",
        "Como Transformar Vendas Externas em um Canal Previsível, Produtivo e Inteligente",
        "IA para vendas - crie seu agente para escalar atendimento e geração de pipeline",
        "Engenharia de Dados de Performance em CRM de Vendas",
        "O Fim dos Silos: Como Integrar Equipes para Multiplicar Conversões em 2026",
        "Social Selling na Prática: como vender pelo Instagram em 2026",
        "Agentes de IA e WhatsApp: a nova fronteira para crescimento em vendas",
        "Desmistificando tudo sobre contabilidade para vendedores",
        "Como transformar parceiros em um canal previsível de crescimento",
        "Negociação em Vendas Enterprise: como alinhar interesses e fechar negócios",
        "Como incrementar resultados comerciais em 2027 usando IA",
        "Como transformar métricas de SDR em previsibilidade de receita",
    ],
}
# sessoes com convidado ("..., com Fulano") sem cadastro na biblioteca = masterclass
AVULSO_CONVIDADO = re.compile(r",\s+com\s+[A-ZÁÉÍÓÚÂÊÔÃÕÇ][\w\.\-]+", re.U)


def categoria_avulsa(titulo):
    """Categoria de consumo avulso (sem grupo por design) ou None."""
    t = str(titulo).strip()
    for nome, rx in AVULSO_REGRAS:
        if rx.search(t):
            return nome
    k = _nk(t)
    for nome, lista in AVULSO_TITULOS.items():
        if k in {_nk(x) for x in lista}:
            return nome
    if AVULSO_CONVIDADO.search(t):
        return "Masterclass e webinars"
    return None


def consumo_avulso(cp):
    """Conclusoes sem grupo que sao avulsas por design, por categoria."""
    sem = cp[cp["grupo"] == "Sem Grupo Identificado"]
    cat = sem["Conteúdo"].apply(categoria_avulsa)
    av = sem[cat.notna()].assign(cat=cat[cat.notna()])
    return av.groupby("cat").agg(conclusoes=("Conteúdo", "size"), titulos=("Conteúdo", "nunique")).reset_index().sort_values("conclusoes", ascending=False)


def aulas_sem_grupo(cp):
    sem = cp[(cp["grupo"] == "Sem Grupo Identificado") & cp["Conteúdo"].apply(categoria_avulsa).isna()]
    contagem = sem.groupby("Conteúdo").size().reset_index(name="ocorrencias").sort_values(
        "ocorrencias", ascending=False
    )
    return contagem


# ---------------------------------------------------------------
# MAIN
# ---------------------------------------------------------------
def main():
    print(f"Gerando dashboard | hoje={TODAY.date()} | ultimo mes fechado={ULTIMO_MES_FECHADO}")

    _refresh_google_sheets()
    _carregar_contas_fora()

    contas, contratos, conta_status_map, conta_nome_map, conta_csm_map, contas_resumo = load_contas_contratos()
    usuarios, usuarios_resumo = load_usuarios(conta_status_map, conta_nome_map, conta_csm_map)

    mapping = load_titulo_grupo_map()
    aulas_ao_vivo = load_aulas_ao_vivo()
    cp = load_consumo(mapping, aulas_ao_vivo, usuarios)

    sem_grupo_pct = ((cp["grupo"] == "Sem Grupo Identificado") & cp["Conteúdo"].apply(categoria_avulsa).isna()).mean() * 100

    consumo_semana, consumo_mes, users_semana, users_mes, mau_mes, mau_mes_ativos, volume_medio = agregacoes_consumo(cp)
    mau_grupo_mes = mau_por_grupo(cp)
    # O PACE nunca pode derrubar o painel inteiro: se der erro, o resto e
    # gerado normalmente e a aba PACE mostra "sem dados"; o erro fica no log.
    try:
        pace = mau_pace(cp, usuarios)
        try:
            pace_sv = mau_pace(cp, usuarios, sem_vis=True)
        except Exception:
            pace_sv = None
    except Exception:
        import traceback
        print("  ERRO no PACE de MAU (painel segue sem essa aba):")
        traceback.print_exc()
        pace = None
    nota_grupo, reviews_detalhe = load_reviews(mapping)
    nota_grupo_vivo, reviews_detalhe_vivo = load_csat_ao_vivo()
    nota_grupo_combinado = pd.concat([nota_grupo, nota_grupo_vivo], ignore_index=True)
    downloads_cross = load_downloads(cp)
    usuarios_dorm, dormentes_resumo, dormentes_listas = dormentes(usuarios, cp)
    empresas = empresas_ativas(usuarios, cp, contas, conta_csm_map)
    mau_buckets_resumo = mau_buckets(empresas)
    ttfv_resumo = ttfv(usuarios, cp)
    cohort = cohort_retencao(cp)
    lead_time = lead_time_churn(contratos, usuarios, cp)
    sem_grupo_tabela = aulas_sem_grupo(cp)

    # MAU como % da base de usuarios ativos
    mau_ativos_map = mau_mes_ativos.set_index("mes")["mau_ativos"].to_dict()
    mau_mes_list = mau_mes.to_dict("records")
    # MAU % = quem assistiu no mes DENTRO da base daquele mes / tamanho da base daquele mes
    # (cadastrado ate o fim do mes e sem ter saido antes do inicio dele). Mes corrente: base de hoje.
    un_mau = um_por_email(usuarios)
    emails_mes = cp.dropna(subset=["Email"]).groupby("mes")["Email"].agg(lambda x: set(x))
    ativos_hoje = set(un_mau.loc[un_mau["usuario_ativo"], "email"])
    for r in mau_mes_list:
        base_m = ativos_hoje if r["mes"] == MES_ATUAL else base_do_mes(un_mau, r["mes"])
        na_base = len(emails_mes.get(r["mes"], set()) & base_m)
        r["base_mes"] = len(base_m)
        r["mau_na_base"] = na_base
        r["mau_pct_da_base_ativa"] = round(na_base / len(base_m) * 100, 1) if base_m else None
        # MAU só de quem tem conta ativa hoje (subconjunto do MAU total acima) -- deixa
        # visivel quanto do consumo vem de gente que já saiu da base.
        r["mau_ativos"] = int(mau_ativos_map.get(r["mes"], 0))
    fechados = [r for r in mau_mes_list if r["mes"] != MES_ATUAL]
    parcial = next((r for r in mau_mes_list if r["mes"] == MES_ATUAL), None)

    def _resumo_mes(r):
        if not r:
            return None
        return {"mes": r["mes"], "mau": r["mau"], "pct": r["mau_pct_da_base_ativa"]}

    mau_resumo = {
        # Mês corrente, ainda em andamento (dados parciais até hoje) - para acompanhar avanço.
        "atual_parcial": _resumo_mes(parcial),
        # Último mês fechado (o que antes era rotulado, de forma confusa, como "mês atual").
        "ultimo_fechado": _resumo_mes(fechados[-1]) if fechados else None,
        "penultimo_fechado": _resumo_mes(fechados[-2]) if len(fechados) >= 2 else None,
        # Mantidos por compatibilidade (equivalem a "ultimo_fechado").
        "mes_atual_pct": fechados[-1]["mau_pct_da_base_ativa"] if fechados else None,
        "mes_atual_mes": fechados[-1]["mes"] if fechados else None,
        "media_pct_12m": (
            round(sum(r["mau_pct_da_base_ativa"] for r in fechados[-12:]) / len(fechados[-12:]), 1)
            if fechados else None
        ),
    }

    master = {
        "contas": contas_resumo,
        "usuarios": usuarios_resumo,
        "consumo_semana": consumo_semana.to_dict("records"),
        "consumo_mes": consumo_mes.to_dict("records"),
        "users_semana": users_semana.to_dict("records"),
        "users_mes": users_mes.to_dict("records"),
        "mau_mes": mau_mes_list,
        "mau_grupo_mes": mau_grupo_mes.to_dict("records"),
        "mau_resumo": mau_resumo,
        "mau_pace": pace,
        "mau_pace_semvis": pace_sv if pace is not None else None,
        "volume_medio": volume_medio,
        "nota_grupo": nota_grupo.to_dict("records"),
        "nota_grupo_vivo": nota_grupo_vivo.to_dict("records"),
        "nota_grupo_combinado": nota_grupo_combinado.to_dict("records"),
        "reviews_detalhe": reviews_detalhe.to_dict("records"),
        "reviews_detalhe_vivo": reviews_detalhe_vivo.to_dict("records"),
        "downloads_cross": downloads_cross,
        "dormentes": dormentes_resumo,
        "dormentes_listas": dormentes_listas,
        "empresas_ativas": empresas.to_dict("records"),
        "mau_buckets": mau_buckets_resumo,
        "ttfv": ttfv_resumo,
        "cohort_retencao": cohort,
        "lead_time_churn": lead_time,
        "sem_grupo_tabela": sem_grupo_tabela.to_dict("records"),
        "consumo_avulso": consumo_avulso(cp).to_dict("records"),
        "meta": {
            "gerado_em": TODAY.strftime("%Y-%m-%d"),
            "aviso_grupo": (
                f"{sem_grupo_pct:.0f}% dos registros de consumo nao tiveram o titulo da aula "
                "encontrado exatamente na Biblioteca PAI (Sem Grupo Identificado). Recomenda-se "
                "padronizar os titulos entre Waid e a planilha PAI."
            ),
            "mes_parcial": MES_ATUAL,
        },
    }
    master = clean_json(master)

    # ---- abas do Cockpit (faróis, alertas e insights) -> paineis.py ----
    import re as _re
    import traceback
    import paineis
    try:
        extras = paineis.calcular_extras(cp, usuarios, contas, TODAY, MES_ATUAL, ULTIMO_MES_FECHADO, contratos=contratos, base_fn=base_do_mes)
        rev_rows = paineis.reviews_com_acesso(reviews_detalhe, reviews_detalhe_vivo, usuarios, grupos_acesso_do_usuario)
        extras["pdi_pedidos"] = _carregar_pdi_pedidos()
        extras["pdi_base"] = _carregar_pdi_base()
        pedacos = paineis.montar(master, extras, rev_rows)
    except Exception:
        # Nunca deixa o painel sem publicar: mostra o erro no lugar das abas e segue.
        erro = traceback.format_exc()
        print("  ERRO ao montar as abas (paineis.py):\n" + erro)
        aviso = ('<div class="callout"><b>Esta aba não pôde ser montada nesta atualização.</b> '
                 'O erro completo está no log do GitHub Actions (passo "Gerar dashboard").</div>')
        chaves = set(_re.findall(r"\{\{([A-Z_]+)\}\}", TEMPLATE.read_text(encoding="utf-8")))
        pedacos = {k: aviso for k in chaves}
        pedacos.update({"REV": "[]", "DLIST": "[]", "RESUMO": "não foi possível calcular os faróis nesta atualização.",
                        "NBAD": "0", "NWARN": "0", "NOK": "0"})
        pedacos.update({k: "info" for k in chaves if k.startswith("SD_")})

    template = TEMPLATE.read_text(encoding="utf-8")
    # No HTML vai so o que o JavaScript usa (PACE); o resto ja chega pronto em HTML.
    dados_js = clean_json({"mau_pace": master.get("mau_pace"), "mau_pace_semvis": master.get("mau_pace_semvis"), "meta": master["meta"]})
    html = template.replace("__DATA_PLACEHOLDER__", json.dumps(dados_js, ensure_ascii=False))
    pedacos["DATA"] = TODAY.strftime("%d/%m/%Y")
    for chave, valor in pedacos.items():
        html = html.replace("{{" + chave + "}}", valor)
    html = html.replace("\ufffd", "?")  # texto que ja chega corrompido da origem
    OUTPUT.write_text(html, encoding="utf-8")
    print(f"OK -> {OUTPUT} ({len(html):,} bytes)")


if __name__ == "__main__":
    main()
