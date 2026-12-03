#!/usr/bin/env python3
"""
Painel de Operações Zendesk · Accesstage
Servidor local (somente biblioteca padrão do Python 3.8+).

- Lê as credenciais da API Zendesk de config.json (ou variáveis de ambiente).
- Faz as chamadas à API pelo servidor (o token nunca vai para o navegador).
- Serve o painel em http://localhost:8787

Uso:
    python app.py            -> usa config.json; sem credenciais abre em modo demonstração
    python app.py --demo     -> força o modo demonstração (dados fictícios)
"""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
import random
import re
import unicodedata
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
TOKEN_PATH = os.path.join(BASE_DIR, "token.json")  # acesso OAuth salvo após o login (não compartilhe)
EVENTS_CACHE = os.path.join(BASE_DIR, "cache_eventos.json")        # eventos de tickets já baixados (acelera as próximas buscas)
STATUS_LOG = os.path.join(BASE_DIR, "historico_status.jsonl")      # mudanças de status dos analistas registradas pelo painel
SLA_CACHE = os.path.join(BASE_DIR, "cache_sla.json")                # eventos de SLA já baixados
SQUADS_PATH = os.path.join(BASE_DIR, "squads.json")                 # cadastro dos squads (editável pelo painel)
DEFAULT_SQUADS = [
    {"name": "Corporate Premium", "groups": ["Corporate Premium"], "orgs": ["VALE S.A."]},
    {"name": "Expansão", "groups": ["Agente Activation", "Customer Activation - Expansão"]},
    {"name": "Customer Connect", "groups": ["Customer Connect", "Customer Connect - Cancelamento", "Agente Connect"]},
]

APP_VERSION = "2026.12.03-cliente"

STATUS_LABELS = {"new": "Novo", "open": "Aberto", "pending": "Pendente", "hold": "Em espera",
                 "solved": "Resolvido", "closed": "Fechado"}


# =========================================================================== configuração
def load_config():
    cfg = {}
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, encoding="utf-8-sig") as f:
            txt = f.read()
        try:
            cfg = json.loads(txt)
        except json.JSONDecodeError as e:
            linhas = txt.splitlines()
            trecho = "\n".join(f"    {i + 1:>3}: {linhas[i]}" for i in range(max(0, e.lineno - 3), min(len(linhas), e.lineno)))
            print(f"\n  ERRO NO config.json (linha {e.lineno}, coluna {e.colno}).\n\n{trecho}\n\n"
                  "  Confira:\n"
                  "   - toda linha termina com vírgula, menos a última antes do }\n"
                  "   - textos entre aspas retas \" (não use aspas curvas)\n"
                  "   - true, false e números sem aspas\n"
                  "  Se preferir, copie o config.example.json, renomeie para config.json e preencha de novo.\n")
            sys.exit(1)
    cfg["subdomain"] = os.environ.get("ZENDESK_SUBDOMAIN", cfg.get("subdomain", "")).strip()
    cfg["email"] = os.environ.get("ZENDESK_EMAIL", cfg.get("email", "")).strip()
    cfg["api_token"] = os.environ.get("ZENDESK_API_TOKEN", cfg.get("api_token", "")).strip()
    cfg["port"] = int(os.environ.get("PORT", cfg.get("port", 8787)))
    cfg["sla"] = bool(cfg.get("sla", True))
    # permite alterar o status (disponibilidade) dos analistas pelo painel; com OAuth exige escopo de escrita
    cfg["status_change"] = bool(cfg.get("permitir_alterar_status", False)) or "--demo" in sys.argv
    cfg["oauth_client_id"] = os.environ.get("ZENDESK_OAUTH_CLIENT_ID", cfg.get("oauth_client_id", "")).strip()
    cfg["oauth_client_secret"] = os.environ.get("ZENDESK_OAUTH_CLIENT_SECRET", cfg.get("oauth_client_secret", "")).strip()
    if cfg["oauth_client_id"] and cfg["oauth_client_secret"]:
        cfg["auth_mode"] = "oauth"          # recomendado (tokens de API deixam de funcionar em 30/04/2027)
    elif cfg["email"] and cfg["api_token"]:
        cfg["auth_mode"] = "token"
    else:
        cfg["auth_mode"] = None
    cfg["demo"] = "--demo" in sys.argv or not (cfg["subdomain"] and cfg["auth_mode"])
    # aceita "empresa", "empresa.zendesk.com" ou "https://empresa.zendesk.com/agent/..."
    sd = cfg["subdomain"].lower()
    for pre in ("https://", "http://"):
        if sd.startswith(pre):
            sd = sd[len(pre):]
    sd = sd.split("/")[0]
    cfg["subdomain"] = sd.split(".zendesk.com")[0] if ".zendesk.com" in sd else sd
    cfg["subdomain_problem"] = None
    if "." in cfg["subdomain"]:
        cfg["subdomain_problem"] = (f'O subdomínio "{cfg["subdomain"]}" parece um domínio próprio. A API precisa do '
                                    'endereço original da Zendesk (o nome antes de ".zendesk.com"). Veja em '
                                    'Central de administração > Conta > Gerenciamento de marcas.')
    return cfg


CFG = load_config()


class ZendeskError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def iso_to_dt(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


# =========================================================================== cliente Zendesk
def post_json(url, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        txt = e.read().decode("utf-8", "ignore")
        try:
            j = json.loads(txt)
            msg = j.get("error_description") or j.get("error") or txt[:300]
        except Exception:
            msg = txt[:300]
        raise ZendeskError(e.code, f"A Zendesk recusou o login OAuth: {msg}")
    except urllib.error.URLError as e:
        raise ZendeskError(502, f"Não foi possível acessar a Zendesk: {e.reason}")


class OAuth:
    """Fluxo OAuth (código de autorização) com o cliente OAuth criado na Central de administração."""
    def __init__(self, cfg):
        self.SCOPE = "read write" if cfg.get("status_change") else "read"
        self.base = f"https://{cfg['subdomain']}.zendesk.com"
        self.client_id = cfg["oauth_client_id"]
        self.secret = cfg["oauth_client_secret"]
        self.redirect_uri = f"http://localhost:{cfg['port']}/oauth/callback"
        self.lock = threading.Lock()
        self.states = set()
        self.tok = {}
        if os.path.exists(TOKEN_PATH):
            try:
                with open(TOKEN_PATH, encoding="utf-8") as f:
                    self.tok = json.load(f)
            except Exception:
                self.tok = {}

    @property
    def connected(self):
        return bool(self.tok.get("access_token"))

    @property
    def can_write(self):
        return "write" in str(self.tok.get("scope") or "")

    def authorize_url(self):
        state = base64.urlsafe_b64encode(os.urandom(18)).decode().rstrip("=")
        self.states.add(state)
        q = urllib.parse.urlencode({"response_type": "code", "client_id": self.client_id,
                                    "redirect_uri": self.redirect_uri, "scope": self.SCOPE, "state": state})
        return f"{self.base}/oauth/authorizations/new?{q}"

    def _store(self, data):
        tok = {"access_token": data["access_token"], "refresh_token": data.get("refresh_token") or self.tok.get("refresh_token"),
               "scope": data.get("scope"), "obtained_at": int(time.time())}
        if data.get("expires_in"):
            tok["expires_at"] = int(time.time()) + int(data["expires_in"])
        self.tok = tok
        with open(TOKEN_PATH, "w", encoding="utf-8") as f:
            json.dump(tok, f)

    def exchange(self, code, state):
        if state not in self.states:
            raise ZendeskError(400, "Login expirado ou inválido. Clique em Conectar à Zendesk de novo.")
        self.states.discard(state)
        data = post_json(f"{self.base}/oauth/tokens", {
            "grant_type": "authorization_code", "code": code, "client_id": self.client_id,
            "client_secret": self.secret, "redirect_uri": self.redirect_uri, "scope": self.SCOPE})
        self._store(data)

    def refresh(self):
        rt = self.tok.get("refresh_token")
        if not rt:
            return False
        with self.lock:
            try:
                data = post_json(f"{self.base}/oauth/tokens", {
                    "grant_type": "refresh_token", "refresh_token": rt, "client_id": self.client_id,
                    "client_secret": self.secret, "scope": self.SCOPE})
            except ZendeskError:
                return False
            self._store(data)
            return True

    def header(self):
        exp = self.tok.get("expires_at")
        if exp and time.time() > exp - 60:
            self.refresh()
        return "Bearer " + self.tok.get("access_token", "")

    def clear(self):
        self.tok = {}
        if os.path.exists(TOKEN_PATH):
            os.remove(TOKEN_PATH)


class Zendesk:
    def __init__(self, subdomain, email=None, token=None, oauth=None):
        self.base = f"https://{subdomain}.zendesk.com"
        self.oauth = oauth
        if not oauth:
            cred = f"{email}/token:{token}".encode()
            self.basic = "Basic " + base64.b64encode(cred).decode()

    @property
    def auth(self):
        return self.oauth.header() if self.oauth else self.basic

    def put(self, path, body):
        return self.get(path, method="PUT", body=body)

    def get(self, path_or_url, params=None, _tries=0, method="GET", body=None):
        url = path_or_url if path_or_url.startswith("http") else self.base + path_or_url
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        headers = {"Authorization": self.auth, "Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers.update({"Content-Type": "application/json", "Zendesk-Api-Version": "2023-02-01"})
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 401 and self.oauth and _tries == 0 and self.oauth.refresh():
                return self.get(path_or_url, params, 1, method, body)
            if e.code == 429 and _tries < 6:  # limite de requisições: espera e tenta de novo
                wait = int(e.headers.get("Retry-After", "5") or 5)
                time.sleep(min(max(wait, 1), 60))
                return self.get(path_or_url, params, _tries + 1, method, body)
            body = e.read().decode("utf-8", "ignore")
            if "no help desk configured" in body.lower() or (e.code == 404 and "zendesk.com/signup" in body.lower()):
                raise ZendeskError(404, f'Não existe Zendesk no endereço {self.base}. Confira o "subdomain" no config.json: '
                                        'use só o nome antes de ".zendesk.com" (ex.: "accesstage"). Se a empresa usa um '
                                        'domínio próprio, o nome original aparece em Central de administração > Conta > '
                                        'Gerenciamento de marcas.')
            try:
                j = json.loads(body)
                err = j.get("error")
                errs = j.get("errors") if isinstance(j.get("errors"), list) else []
                msg = (err.get("message") if isinstance(err, dict) else err) or j.get("description") or \
                    (errs and (errs[0].get("detail") or errs[0].get("title") or errs[0].get("code"))) or str(j)[:300]
                code = errs[0].get("code") if errs else None
                if code == "NotEligibleForState":
                    msg = "Esse status não está liberado para os grupos desse analista."
                elif code == "ConflictUpdate":
                    msg = "Já existe uma alteração de status pendente para esse analista. Tente de novo em alguns segundos."
            except Exception:
                msg = body[:300]
            if e.code == 401 and self.oauth:
                msg = "O acesso à Zendesk expirou ou foi revogado. Clique em Conectar à Zendesk para entrar de novo."
            elif e.code == 401:
                msg = "Credenciais recusadas pela Zendesk (verifique e-mail, token e subdomínio no config.json)."
            elif e.code == 403:
                msg = "Sem permissão na Zendesk para esta consulta. " + str(msg)
            raise ZendeskError(e.code, str(msg))
        except urllib.error.URLError as e:
            raise ZendeskError(502, f"Não foi possível acessar {self.base}: {e.reason}")

    def paged(self, path, key, params=None):
        """Paginação por cursor (page[size]=100)."""
        params = dict(params or {})
        params.setdefault("page[size]", 100)
        data = self.get(path, params)
        items = list(data.get(key, []))
        while data.get("meta", {}).get("has_more") and data.get("links", {}).get("next"):
            data = self.get(data["links"]["next"])
            items.extend(data.get(key, []))
        return items

    # ---- metadados
    def groups(self):
        return [{"id": g["id"], "name": g["name"]} for g in self.paged("/api/v2/groups.json", "groups")
                if not g.get("deleted")]

    def custom_statuses(self):
        try:
            data = self.get("/api/v2/custom_statuses.json")
        except ZendeskError as e:
            if e.status in (403, 404):
                return []
            raise
        return [{"id": s["id"], "label": s.get("agent_label") or s.get("raw_agent_label"),
                 "category": s.get("status_category"), "active": s.get("active", True)}
                for s in data.get("custom_statuses", [])]

    def ticket_fields(self):
        out = []
        for f in self.paged("/api/v2/ticket_fields.json", "ticket_fields"):
            if not f.get("active", True) or f.get("removable") is False:
                continue  # ignora campos de sistema
            opts = {o["value"]: o["name"] for o in (f.get("custom_field_options") or [])}
            out.append({"id": f["id"], "title": f.get("title"), "type": f.get("type"), "options": opts})
        return out

    def users(self, ids):
        names = {}
        ids = sorted({i for i in ids if i})
        for i in range(0, len(ids), 100):
            chunk = ",".join(str(x) for x in ids[i:i + 100])
            for u in self.get("/api/v2/users/show_many.json", {"ids": chunk}).get("users", []):
                names[u["id"]] = u.get("name")
        return names

    # ---- tickets
    def search(self, query, group_ids):
        """Busca tickets via search/export (sem limite de 1.000). Sem grupos = todos os grupos."""
        out, seen = [], set()

        def one(gid):
            q = query + (f" group:{gid}" if gid else "")
            return self.paged("/api/v2/search/export.json", "results", {"query": q, "filter[type]": "ticket", "page[size]": 100})
        gids = list(group_ids or [None])
        with ThreadPoolExecutor(max_workers=min(6, len(gids))) as ex:
            for res in ex.map(one, gids):
                for t in res:
                    if t["id"] not in seen:
                        seen.add(t["id"])
                        out.append(t)
        return out

    def sideloads(self, ticket_ids, include):
        """show_many com sideload (slas, metric_sets). Retorna (tickets_por_id, metric_sets_por_ticket)."""
        tickets, metrics = {}, {}
        ids = list(ticket_ids)
        chunks = [",".join(str(x) for x in ids[i:i + 100]) for i in range(0, len(ids), 100)]
        with ThreadPoolExecutor(max_workers=4) as ex:
            pages = list(ex.map(lambda c: self.get("/api/v2/tickets/show_many.json", {"ids": c, "include": include}), chunks))
        for data in pages:
            for t in data.get("tickets", []):
                tickets[t["id"]] = t
                if isinstance(t.get("metric_set"), dict):
                    metrics[t["id"]] = t["metric_set"]
            for m in data.get("metric_sets", []) or []:
                metrics[m.get("ticket_id")] = m
        return tickets, metrics

    def satisfaction(self, start_unix):
        try:
            return self.paged("/api/v2/satisfaction_ratings.json", "satisfaction_ratings",
                              {"score": "received", "start_time": int(start_unix)})
        except ZendeskError as e:
            if e.status in (403, 404):
                raise ZendeskError(e.status, "A pesquisa de satisfação (CSAT) não está disponível nesta conta ou para este usuário.")
            raise


def _agents_and_memberships(zd):
    agents = {}
    data = zd.get("/api/v2/users.json?role[]=agent&role[]=admin", {"page[size]": 100})
    while True:
        for u in data.get("users", []):
            agents[u["id"]] = u.get("name")
        if data.get("meta", {}).get("has_more") and data.get("links", {}).get("next"):
            data = zd.get(data["links"]["next"])
        else:
            break
    members = {}
    for m in zd.paged("/api/v2/group_memberships.json", "group_memberships"):
        members.setdefault(m["group_id"], set()).add(m["user_id"])
    return agents, members


def _ticket_events(zd, start_ts):
    """Exportação incremental de eventos (permite só ~10 chamadas/min; o retry em 429 cuida da espera)."""
    out, start = [], int(start_ts)
    now = time.time()
    while True:
        data = zd.get("/api/v2/incremental/ticket_events.json", {"start_time": start, "include": "comment_events"})
        for ev in data.get("ticket_events", []):
            uid = ev.get("updater_id")
            if not uid or uid == -1:
                continue
            ts = ev.get("timestamp") or int(iso_to_dt(ev.get("created_at")).timestamp())
            pub = priv = st = 0
            for c in ev.get("child_events") or []:
                if c.get("event_type") == "Comment":
                    if c.get("public"):
                        pub += 1
                    else:
                        priv += 1
                elif c.get("event_type") == "Change" and c.get("field_name") == "status":
                    st += 1
            out.append([ev.get("ticket_id"), uid, int(ts), pub, priv, st])
        end = data.get("end_time")
        if data.get("end_of_stream") or not end or int(end) <= start or end >= now - 60:
            return out, int(end or now)
        start = int(end)


def _availabilities(zd):
    """Status atual de todos os agentes (Agent Availability API, somente administradores)."""
    rows, data = [], zd.get("/api/v2/agent_availabilities", {"page[size]": 100})
    while True:
        chans = {c["id"]: c.get("attributes", {}) for c in data.get("included", []) if c.get("type") == "channels"}
        for d in data.get("data", []):
            a = d.get("attributes", {})
            ch = []
            for ref in ((d.get("relationships") or {}).get("channels") or {}).get("data", []) or []:
                c = chans.get(ref.get("id"))
                if c:
                    ch.append({"name": c.get("name"), "status": c.get("status"), "items": c.get("work_item_count"),
                               "max": c.get("max_capacity"), "updated_at": c.get("updated_at")})
            rows.append({"agent_id": a.get("agent_id"), "status": (a.get("agent_status") or {}).get("name"),
                         "since": (a.get("agent_status") or {}).get("updated_at"), "channels": ch,
                         "group_ids": a.get("group_ids") or []})
        nxt = (data.get("links") or {}).get("next")
        if (data.get("meta") or {}).get("has_more") and nxt:
            data = zd.get(nxt)
        else:
            return rows


CH_LABEL = {"online": "Online", "away": "Ausente", "offline": "Offline", "transfer_only": "Somente transferência",
            "invisible": "Invisível"}


def unified_status(row):
    if row.get("status"):
        return CH_LABEL.get(str(row["status"]).lower(), row["status"]), row.get("since")
    sts = [str(c.get("status") or "").lower() for c in row.get("channels", [])]
    since = max([c.get("updated_at") or "" for c in row.get("channels", [])] or [""]) or None
    for k in ("online", "transfer_only", "away", "invisible"):
        if k in sts:
            return CH_LABEL[k], since
    return "Offline", since


def sla_info(ticket, now):
    """(fora_do_sla, proximo_vencimento_iso) a partir de slas.policy_metrics."""
    metrics = ((ticket.get("slas") or {}).get("policy_metrics")) or []
    breached, nxt = False, None
    for m in metrics:
        if m.get("stage") == "achieved":
            continue
        when = iso_to_dt(m.get("breach_at"))
        if not when:
            continue
        if when <= now:
            breached = True
        if nxt is None or when < nxt:
            nxt = when
    return breached, (nxt.isoformat() if nxt else None)


def minutes(v, business):
    if isinstance(v, dict):
        return v.get("business" if business else "calendar")
    return v


# =========================================================================== modo demonstração
class Demo:
    def __init__(self):
        rnd = random.Random(7)
        self.groups = [
            {"id": 1, "name": "Corporate Premium"},
            {"id": 2, "name": "Agente Activation"},
            {"id": 3, "name": "Customer Activation - Expansão"},
            {"id": 4, "name": "Customer Connect"},
            {"id": 5, "name": "Customer Connect - Cancelamento"},
            {"id": 6, "name": "Agente Connect"},
        ]
        self.statuses = [
            {"id": 101, "label": "Classificação", "category": "new", "active": True},
            {"id": 102, "label": "Aguardando primeira resposta", "category": "open", "active": True},
            {"id": 103, "label": "Em atendimento", "category": "open", "active": True},
            {"id": 104, "label": "Aguardando retorno do cliente", "category": "pending", "active": True},
            {"id": 105, "label": "Produção assistida", "category": "hold", "active": True},
        ]
        self.fields = [
            {"id": 9001, "title": "Cancelamento - Classificação", "type": "tagger", "options": {"t": "Total", "p": "Parcial"}},
            {"id": 9002, "title": "Cancelamento - Segmentação", "type": "tagger", "options": {"m": "Middle", "c": "Corporate"}},
            {"id": 9003, "title": "Cancelamento - Tentativa de reversão?", "type": "tagger", "options": {"s": "Sim", "n": "Não"}},
            {"id": 9004, "title": "Cancelamento - Motivo", "type": "tagger", "options": {"e": "Externo", "i": "Interno"}},
            {"id": 9005, "title": "Activation - Etapa", "type": "tagger", "options": {"rel": "Relacionamento", "conf": "Configuração"}},
        ]
        self.agents = {11: "Ana Souza", 12: "Bruno Lima", 13: "Carla Mendes", 14: "Diego Rocha",
                       15: "Elisa Prado", 16: "Felipe Nunes", 17: "Gabriela Torres"}
        team = {1: [11, 12, 13, 14], 2: [15, 16], 3: [15, 16], 4: [16, 17], 5: [16, 17], 6: [17]}
        plan = {1: {102: 2, 103: 43, 104: 139}, 2: {101: 3, 103: 8, 104: 49, 102: 2},
                3: {103: 18, 105: 113}, 4: {103: 20}, 5: {103: 11}, 6: {103: 6, 104: 9}}
        subjects = ["Erro na conciliação bancária", "Arquivo de retorno não processado", "Dúvida sobre layout CNAB",
                    "Acesso bloqueado ao portal", "Solicitação de nova conta", "Falha no envio de boletos",
                    "Integração ERP parada", "Cancelamento de contrato", "Ajuste de tarifa", "Relatório divergente"]
        now = datetime.now(timezone.utc)
        self.org_names = {201: "VALE S.A.", 202: "Banco Alfa S.A.", 203: "Rede Beta Varejo", 204: "Grupo Gama Logística",
                          205: "Delta Seguros", 206: "Ômega Indústria"}
        orng = random.Random(11)
        pick_org = lambda gid: 201 if gid == 1 and orng.random() < 0.3 else orng.choice([202, 203, 204, 205, 206])
        self.open, tid = [], 50000
        for gid, counts in plan.items():
            for sid, n in counts.items():
                for _ in range(n):
                    tid += 1
                    created = now - timedelta(hours=rnd.uniform(2, 24 * 40))
                    updated = created + (now - created) * rnd.random()
                    a = rnd.choice(team[gid]) if rnd.random() > 0.03 else None
                    sla_next = None
                    if sid in (101, 102, 103):
                        sla_next = (now + timedelta(hours=rnd.uniform(-30, 30))).isoformat()
                    cf = {}
                    if gid in (4, 5) and rnd.random() < 0.6:
                        cf = {9001: rnd.choice("tttttttp"), 9002: rnd.choice("mmmc"), 9003: rnd.choice("sssssssssn"), 9004: rnd.choice("eeei")}
                    if gid in (2, 3):   # etapa da Expansão
                        cf = {9005: "conf" if sid == 105 or (sid == 103 and rnd.random() < 0.7) else "rel"}
                    self.open.append({"id": tid, "group_id": gid, "assignee_id": a, "custom_status_id": sid, "organization_id": pick_org(gid),
                                      "status": next(s["category"] for s in self.statuses if s["id"] == sid),
                                      "custom_fields": [{"id": k, "value": v} for k, v in cf.items()],
                                      "subject": rnd.choice(subjects), "priority": rnd.choice(["low", "normal", "normal", "high", "urgent"]),
                                      "created_at": created.isoformat(), "updated_at": updated.isoformat(),
                                      "_sla": (sla_next is not None and iso_to_dt(sla_next) <= now, sla_next)})
        # histórico de 120 dias
        self.created, self.solved, self.csat = [], [], []
        comments_good = ["Atendimento rápido, obrigado!", "Resolveram no mesmo dia.", "Muito atenciosos.", ""]
        comments_bad = ["Demorou demais para responder.", "Precisei explicar o problema várias vezes.", "Ainda não resolvido de verdade.", ""]
        for d in range(400):
            day = now - timedelta(days=d)
            weekend = day.weekday() >= 5
            for gid in team:
                base = {1: 14, 2: 5, 3: 6, 4: 3, 5: 2, 6: 2}[gid] * (0.3 if weekend else 1)
                for _ in range(max(0, int(rnd.gauss(base, base * 0.3)))):
                    tid += 1
                    c = day.replace(hour=rnd.randint(8, 18), minute=rnd.randint(0, 59))
                    a = rnd.choice(team[gid])
                    self.created.append({"id": tid, "group_id": gid, "assignee_id": a, "created_at": c.isoformat(), "organization_id": pick_org(gid)})
                for _ in range(max(0, int(rnd.gauss(base * 1.02, base * 0.3)))):
                    tid += 1
                    a = rnd.choice(team[gid])
                    s = day.replace(hour=rnd.randint(8, 19), minute=rnd.randint(0, 59))
                    reply = int(rnd.lognormvariate(4.3 + (a % 3) * 0.3, 0.8))
                    res = reply + int(rnd.lognormvariate(7.4 + (gid % 3) * 0.2, 0.9))
                    wait = int(res * rnd.uniform(0.35, 0.8))
                    oid = pick_org(gid)
                    self.solved.append({"id": tid, "group_id": gid, "assignee_id": a, "solved_at": s.isoformat(), "organization_id": oid,
                                        "reply": {"calendar": reply, "business": int(reply * 0.6)},
                                        "resolution": {"calendar": res, "business": int(res * 0.35)},
                                        "wait": {"calendar": wait, "business": int(wait * 0.35)},
                                        "replies": rnd.choice([1, 1, 1, 2, 2, 3, 4]),
                                        "reopens": 1 if rnd.random() < 0.06 else 0})
                    if rnd.random() < 0.18:
                        good = rnd.random() < (0.93 if a != 14 else 0.75)
                        rating = rnd.choice([4, 5, 5, 5]) if good else rnd.choice([1, 1, 2, 3])
                        rnd.choice("abcde")
                        org = self.org_names[oid]
                        req = rnd.choice(["Marina Costa", "Paulo Henrique", "Juliana Reis", "Roberto Dias", "Fernanda Luz", "Tiago Moraes"])
                        self.csat.append({"id": tid * 10, "ticket_id": tid, "group_id": gid, "assignee_id": a,
                                          "score": "good" if good else "bad", "rating": rating,
                                          "comment": rnd.choice(comments_good if good else comments_bad),
                                          "requester": req, "organization": org,
                                          "created_at": (s + timedelta(hours=rnd.uniform(1, 30))).isoformat()})
        # membros dos grupos, eventos de tickets e histórico de status (120 dias)
        self.members = {g: set(a) for g, a in team.items()}
        self.events, self.intervals = [], []
        local_now = datetime.now().astimezone()
        today0 = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
        for d in range(120, -1, -1):
            day0 = today0 - timedelta(days=d)
            if day0.weekday() >= 5:
                continue
            for a in self.agents:
                ini = day0 + timedelta(hours=8, minutes=rnd.randint(0, 60))
                lunch = day0 + timedelta(hours=12, minutes=rnd.randint(0, 40))
                back = lunch + timedelta(minutes=rnd.randint(55, 75))
                fim = day0 + timedelta(hours=17, minutes=rnd.randint(30, 90))
                if d == 0:  # hoje: até agora
                    fim = min(fim, local_now)
                segs = [("Online", ini, min(lunch, fim)), ("Almoço", lunch, min(back, fim)), ("Online", back, fim)]
                for st, a0, a1 in segs:
                    if a1 > a0:
                        self.intervals.append({"a": a, "s": st, "start": a0.timestamp(), "end": a1.timestamp()})
                pausa = ini + timedelta(hours=rnd.uniform(1.5, 3))
                if pausa < fim:
                    self.intervals.append({"a": a, "s": "Ausente", "start": pausa.timestamp(), "end": (pausa + timedelta(minutes=rnd.randint(5, 20))).timestamp()})
                n = int(rnd.gauss(45 if a != 14 else 28, 10))
                span = (fim - ini).total_seconds()
                for _ in range(max(0, n)):
                    ts = ini.timestamp() + rnd.random() * max(span, 1)
                    if ts > local_now.timestamp():
                        continue
                    r = rnd.random()
                    self.events.append([rnd.randint(40000, 52000), a, int(ts), 1 if r < 0.45 else 0, 1 if 0.45 <= r < 0.7 else 0, 1 if rnd.random() < 0.35 else 0])
        targets = {"urgent": 60, "high": 120, "normal": 240, "low": 480}
        self.policies = [
            {"id": 1, "title": "SLA Corporate Premium", "group_ids": [1],
             "metrics": [{"metric": "first_reply_time", "priority": p, "target": t, "business_hours": True} for p, t in targets.items()] +
                        [{"metric": "next_reply_time", "priority": p, "target": t * 2, "business_hours": True} for p, t in targets.items()]},
            {"id": 2, "title": "SLA Padrão", "group_ids": [],
             "metrics": [{"metric": "first_reply_time", "priority": p, "target": t * 2, "business_hours": True} for p, t in targets.items()] +
                        [{"metric": "requester_wait_time", "priority": p, "target": t * 12, "business_hours": True} for p, t in targets.items()]},
        ]
        self.ticket_map, self.sla_inst = {}, []
        for sv in self.solved:
            pr = rnd.choice(["low", "normal", "normal", "normal", "high", "urgent"])
            tgt = targets[pr] * (1 if sv["group_id"] == 1 else 2)
            pol = "SLA Corporate Premium" if sv["group_id"] == 1 else "SLA Padrão"
            fts = iso_to_dt(sv["solved_at"]).timestamp()
            self.ticket_map[sv["id"]] = (sv["group_id"], sv["assignee_id"], pr, sv.get("organization_id"))
            rep = sv["reply"]["business"]
            br = rep > tgt
            self.sla_inst.append([sv["id"], "reply_time", 1, tgt, True, pol, fts - 3600 if br else None, fts - 7200])
            if rnd.random() < 0.6:
                br2 = rnd.random() < 0.12
                self.sla_inst.append([sv["id"], "reply_time", 2, tgt * 2, True, pol, fts - 1800 if br2 else None, fts - 900])
            if sv["group_id"] != 1:
                br3 = sv["resolution"]["business"] > tgt * 12
                self.sla_inst.append([sv["id"], "requester_wait_time", 1, tgt * 12, True, pol, fts - 600 if br3 else None, fts])
        for t in self.open:
            self.ticket_map[t["id"]] = (t["group_id"], t["assignee_id"], t.get("priority"), t.get("organization_id"))
            if t["_sla"][0]:
                pol = "SLA Corporate Premium" if t["group_id"] == 1 else "SLA Padrão"
                self.sla_inst.append([t["id"], "reply_time", 1, 240, True, pol, iso_to_dt(t["_sla"][1]).timestamp(), None])
        self.statuses_list = [{"id": 3, "name": "Online", "description": "Pode receber trabalho"},
                              {"id": 1, "name": "Ausente", "description": "Não recebe trabalho novo"},
                              {"id": 4, "name": "Somente transferência", "description": "Só recebe transferências"},
                              {"id": 2, "name": "Offline", "description": "Não pode receber trabalho"},
                              {"id": 101, "name": "Almoço", "description": "Pausa personalizada"},
                              {"id": 102, "name": "Reunião", "description": "Pausa personalizada"}]
        self.current = []
        for a in self.agents:
            st = rnd.choice(["Online", "Online", "Online", "Ausente", "Almoço", "Offline"])
            self.current.append({"agent_id": a, "status": st, "since": (local_now - timedelta(minutes=rnd.randint(2, 180))).isoformat(),
                                 "channels": [{"name": "support", "status": "online" if st == "Online" else "away", "items": rnd.randint(3, 15), "max": 20},
                                              {"name": "messaging", "status": "online" if st == "Online" else "away", "items": rnd.randint(0, 3), "max": 3}],
                                 "group_ids": [g for g, m in team.items() if a in m]})


DEMO = Demo() if CFG["demo"] else None
OAUTH = OAuth(CFG) if (not CFG["demo"] and CFG["auth_mode"] == "oauth") else None
ZD = None if CFG["demo"] else Zendesk(CFG["subdomain"], CFG["email"], CFG["api_token"], OAUTH)
_cache = {}
_cache_lock = threading.Lock()


_refreshing = set()


def cached(key, ttl, fn):
    """Cache em memória. Vencido há pouco: devolve o valor guardado na hora e renova em segundo plano."""
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    if hit and now - hit[0] < max(ttl * 10, 600):
        with _cache_lock:
            start_bg = key not in _refreshing
            _refreshing.add(key)
        if start_bg:
            def bg():
                try:
                    val = fn()
                    with _cache_lock:
                        _cache[key] = (time.time(), val)
                except Exception:
                    pass
                finally:
                    with _cache_lock:
                        _refreshing.discard(key)
            threading.Thread(target=bg, daemon=True).start()
        return hit[1]
    val = fn()
    with _cache_lock:
        _cache[key] = (time.time(), val)
    return val


ORG_CACHE = {}   # id da organização -> (quando, nome)


def org_names(ids):
    """Nome das organizações (show_many, guardado por 6 h)."""
    ids = sorted({i for i in ids if i})
    if CFG["demo"]:
        return {i: DEMO.org_names.get(i) for i in ids}
    now = time.time()
    need = [i for i in ids if i not in ORG_CACHE or now - ORG_CACHE[i][0] > 6 * 3600]
    for k in range(0, len(need), 100):
        chunk = ",".join(map(str, need[k:k + 100]))
        try:
            for o in ZD.get("/api/v2/organizations/show_many.json", {"ids": chunk}).get("organizations", []):
                ORG_CACHE[o["id"]] = (now, o.get("name"))
        except ZendeskError:
            break
    return {i: ORG_CACHE[i][1] for i in ids if i in ORG_CACHE}


def ticket_url(tid):
    return None if CFG["demo"] else f"https://{CFG['subdomain']}.zendesk.com/agent/tickets/{tid}"


def period_start(days):
    """Meia-noite local do primeiro dia do período (days=1 -> hoje)."""
    d0 = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    return d0 - timedelta(days=days - 1)


class Per:
    """Período consultado: início (meia-noite local) e fim (agora, ou 23:59:59 do último dia num período fechado)."""
    def __init__(self, start, end, live):
        self.start, self.end, self.live = start, end, live
        self.end_ts = end.timestamp()
        self.days = (end.date() - start.date()).days + 1
        self.key = f"{start.date()}_{end.date()}_{'live' if live else 'fixo'}"
        self.ttl = (45 if self.days <= 1 else 240 if self.days <= 92 else 1800) if live else 1800


def per_from_args(arg):
    now = datetime.now().astimezone()
    s, e = arg("start"), arg("end")
    if s and e:
        try:
            sd, ed = datetime.strptime(s, "%Y-%m-%d"), datetime.strptime(e, "%Y-%m-%d")
        except ValueError:
            raise ZendeskError(400, "Datas inválidas. Use o formato AAAA-MM-DD.")
        if ed < sd:
            sd, ed = ed, sd
        if (ed - sd).days > 400:
            raise ZendeskError(400, "O período personalizado pode ter no máximo 400 dias.")
        start = datetime(sd.year, sd.month, sd.day).astimezone()
        end = datetime(ed.year, ed.month, ed.day, 23, 59, 59).astimezone()
        if start > now:
            raise ZendeskError(400, "A data inicial está no futuro.")
        return Per(start, min(end, now), end >= now)
    days = max(1, min(int(arg("days", "30") or 30), 400))
    return Per(period_start(days), now, True)


def ttl_for(days):
    return 45 if days <= 1 else 240 if days <= 92 else 1800   # períodos longos (evolução mensal): 30 min


# --------------------------------------------------------------------------- eventos de tickets (cache em disco)
class EventStore:
    KEEP_DAYS = 400

    def __init__(self):
        self.lock = threading.Lock()
        self.data = {"start": None, "end": None, "events": []}
        if os.path.exists(EVENTS_CACHE):
            try:
                with open(EVENTS_CACHE, encoding="utf-8") as f:
                    self.data = json.load(f)
            except Exception:
                pass

    def _save(self):
        tmp = EVENTS_CACHE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f)
        os.replace(tmp, EVENTS_CACHE)

    def window(self, start_ts):
        with self.lock:
            d = self.data
            if d["start"] is None or d["start"] > start_ts + 60:
                evs, end = _ticket_events(ZD, start_ts)
                d = {"start": int(start_ts), "end": end, "events": evs}
            else:
                evs, end = _ticket_events(ZD, d["end"])
                seen = {(e[0], e[2], e[1]) for e in d["events"][-5000:]}
                d["events"].extend(e for e in evs if (e[0], e[2], e[1]) not in seen)
                d["end"] = end
            keep = time.time() - self.KEEP_DAYS * 86400
            if d["start"] < keep:
                d["events"] = [e for e in d["events"] if e[2] >= keep]
                d["start"] = int(keep)
            self.data = d
            self._save()
            return [e for e in d["events"] if e[2] >= start_ts]


EVENTS = None if CFG["demo"] else EventStore()


def agent_filter(group_ids):
    if CFG["demo"]:
        agents, members = DEMO.agents, DEMO.members
    else:
        agents, members = cached("agents", 600, lambda: _agents_and_memberships(ZD))
    allowed = set(agents)
    if group_ids:
        allowed = set().union(*[members.get(g, set()) for g in group_ids]) & set(agents)
    return agents, allowed


def api_activity(group_ids, p):
    """Atualizações feitas pelos analistas nos tickets, por dia e por hora."""
    start = p.start
    st = start.timestamp()
    agents, allowed = agent_filter(group_ids)
    evs = [e for e in DEMO.events if e[2] >= st] if CFG["demo"] else EVENTS.window(st)
    evs = [e for e in evs if e[2] <= p.end_ts]
    per, hours, tickets = {}, {}, {}
    for tid, uid, ts, pub, priv, chg in evs:
        if uid not in allowed:
            continue
        name = agents.get(uid) or f"Agente {uid}"
        dt = datetime.fromtimestamp(ts).astimezone()
        day = dt.strftime("%Y-%m-%d")
        k = (name, day)
        r = per.setdefault(k, {"agent": name, "day": day, "upd": 0, "pub": 0, "priv": 0, "st": 0, "tk": set(), "first": ts, "last": ts})
        r["upd"] += 1
        r["pub"] += pub
        r["priv"] += priv
        r["st"] += chg
        r["tk"].add(tid)
        r["first"] = min(r["first"], ts)
        r["last"] = max(r["last"], ts)
        hours.setdefault(name, [0] * 24)[dt.hour] += 1
        tickets.setdefault(name, set()).add(tid)
    rows = []
    for r in per.values():
        r["tickets"] = len(r.pop("tk"))
        rows.append(r)
    return {"fetched_at": datetime.now().astimezone().isoformat(), "start": start.date().isoformat(), "days": p.days,
            "rows": rows, "hours": hours, "tickets_total": {k: len(v) for k, v in tickets.items()},
            "events": sum(r["upd"] for r in rows)}


# --------------------------------------------------------------------------- disponibilidade (status dos analistas)
class StatusRecorder(threading.Thread):
    """Consulta o status dos analistas a cada minuto e grava as mudanças em historico_status.jsonl."""
    INTERVAL = 60

    def __init__(self):
        super().__init__(daemon=True)
        self.current = {}      # agent_id -> (status, since_ts)
        self.snapshot = []
        self.error = None
        self.started = time.time()
        self.last_ok = None

    def poll(self):
        rows = _availabilities(ZD)
        now = time.time()
        lines = []
        for r in rows:
            st, since = unified_status(r)
            r["unified"] = st
            since_ts = iso_to_dt(since).timestamp() if since and iso_to_dt(since) else now
            since_ts = min(since_ts, now)
            prev = self.current.get(r["agent_id"])
            if prev is None:
                self.current[r["agent_id"]] = (st, since_ts)
            elif prev[0] != st:
                # usa o horário informado pela Zendesk; se ele não for posterior ao status anterior, usa agora
                end = since_ts if prev[1] < since_ts <= now else now
                lines.append({"a": r["agent_id"], "s": prev[0], "start": prev[1], "end": end})
                self.current[r["agent_id"]] = (st, end)
        if lines:
            with open(STATUS_LOG, "a", encoding="utf-8") as f:
                for ln in lines:
                    f.write(json.dumps(ln) + "\n")
        self.snapshot, self.last_ok, self.error = rows, now, None

    def run(self):
        while True:
            try:
                if not (OAUTH and not OAUTH.connected):
                    self.poll()
            except ZendeskError as e:
                self.error = e.message
            except Exception as e:  # noqa
                self.error = str(e)
            time.sleep(self.INTERVAL)


RECORDER = None


# --------------------------------------------------------------------------- squads
def norm(txt):
    t = unicodedata.normalize("NFKD", str(txt or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def load_squads():
    if os.path.exists(SQUADS_PATH):
        try:
            with open(SQUADS_PATH, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return DEFAULT_SQUADS


def api_squads():
    groups = api_meta()["groups"]
    by_id = {g["id"]: g for g in groups}
    by_name = {norm(g["name"]): g for g in groups}
    out = []
    for sq in load_squads():
        ids, missing = [], []
        for ref in sq.get("groups", []):
            g = by_id.get(ref) if isinstance(ref, int) else (by_name.get(norm(ref)) or (by_id.get(int(ref)) if str(ref).isdigit() else None))
            if g:
                ids.append(g["id"])
            else:
                missing.append(ref)
        orgs = sq.get("orgs")
        if orgs is None:   # squads.json antigo: usa o padrão do squad de mesmo nome
            orgs = next((d.get("orgs", []) for d in DEFAULT_SQUADS if norm(d["name"]) == norm(sq["name"])), [])
        out.append({"name": sq["name"], "group_ids": ids, "group_names": [by_id[i]["name"] for i in ids], "missing": missing,
                    "orgs": [str(o).strip() for o in orgs if str(o).strip()]})
    return {"squads": out, "custom": os.path.exists(SQUADS_PATH)}


def save_squads(squads):
    clean = []
    for sq in squads:
        name = str(sq.get("name") or "").strip()
        if name:
            clean.append({"name": name[:80], "groups": [int(g) for g in sq.get("group_ids", []) if str(g).isdigit()],
                          "orgs": [str(o).strip()[:120] for o in (sq.get("orgs") or []) if str(o).strip()][:20]})
    with open(SQUADS_PATH, "w", encoding="utf-8") as f:
        json.dump(clean, f, ensure_ascii=False, indent=2)
    return api_squads()


# --------------------------------------------------------------------------- SLA (metas da Zendesk e cumprimento)
SLA_LABEL = {"first_reply_time": "1ª resposta", "next_reply_time": "Próximas respostas", "periodic_update_time": "Atualização periódica",
             "pausable_update_time": "Atualização pausável", "requester_wait_time": "Espera do solicitante",
             "agent_work_time": "Trabalho do agente", "total_resolution_time": "Resolução total", "group_ownership_time": "Posse do grupo"}


def instance_label(metric, inst):
    if metric == "reply_time":
        return "1ª resposta" if inst == 1 else "Próximas respostas"
    return {"periodic_update_time": "Atualização periódica", "pausable_update_time": "Atualização pausável",
            "requester_wait_time": "Espera do solicitante", "agent_work_time": "Trabalho do agente",
            "resolution_time": "Resolução total", "group_ownership_time": "Posse do grupo"}.get(metric, metric)


def _sla_policies(zd):
    out = []
    for p in zd.get("/api/v2/slas/policies").get("sla_policies", []):
        flt = p.get("filter") or {}
        gids = []
        for c in (flt.get("all") or []) + (flt.get("any") or []):
            if c.get("field") == "group_id" and c.get("operator") in ("is", "includes"):
                vals = c.get("value") if isinstance(c.get("value"), list) else [c.get("value")]
                gids += [int(v) for v in vals if str(v).isdigit()]
        out.append({"id": p.get("id"), "title": p.get("title"), "group_ids": gids,
                    "metrics": [{"metric": m.get("metric"), "priority": m.get("priority"), "target": m.get("target"),
                                 "business_hours": m.get("business_hours")} for m in p.get("policy_metrics") or []]})
    return out


def _metric_events(zd, start_ts):
    """Eventos de SLA (apply_sla, fulfill, breach). Exportação incremental por tempo (até 1.000 por página)."""
    out, url, params, now = [], "/api/v2/incremental/ticket_metric_events", {"start_time": int(start_ts)}, time.time()
    while True:
        data = zd.get(url, params)
        params = None
        evs = data.get("ticket_metric_events") or []
        for e in evs:
            if e.get("type") not in ("apply_sla", "fulfill", "breach"):
                continue
            ts = iso_to_dt(e.get("time"))
            sla = e.get("sla") or {}
            out.append([e.get("ticket_id"), e.get("metric"), e.get("instance_id"), e.get("type"), int(ts.timestamp()) if ts else 0,
                        sla.get("target"), sla.get("business_hours"), (sla.get("policy") or {}).get("title")])
        end, nxt = data.get("end_time"), data.get("next_page")
        if not evs or not nxt or len(evs) < 1000 or (end and end >= now - 60):
            return out, int(end or now)
        url = nxt


class SlaStore(EventStore):
    def __init__(self):
        self.lock = threading.Lock()
        self.data = {"start": None, "end": None, "events": []}
        if os.path.exists(SLA_CACHE):
            try:
                with open(SLA_CACHE, encoding="utf-8") as f:
                    self.data = json.load(f)
            except Exception:
                pass

    def _save(self):
        tmp = SLA_CACHE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f)
        os.replace(tmp, SLA_CACHE)

    def window(self, start_ts):
        with self.lock:
            d = self.data
            if d["start"] is None or d["start"] > start_ts + 60:
                evs, end = _metric_events(ZD, start_ts)
                d = {"start": int(start_ts), "end": end, "events": evs}
            else:
                evs, end = _metric_events(ZD, d["end"])
                seen = {(e[0], e[1], e[2], e[3], e[4]) for e in d["events"][-20000:]}
                d["events"].extend(e for e in evs if (e[0], e[1], e[2], e[3], e[4]) not in seen)
                d["end"] = end
            keep = time.time() - self.KEEP_DAYS * 86400
            if d["start"] < keep:
                d["events"] = [e for e in d["events"] if e[4] >= keep]
                d["start"] = int(keep)
            self.data = d
            self._save()
            return [e for e in d["events"] if e[4] >= start_ts]


SLA_STORE = None if CFG["demo"] else SlaStore()


def _instances(events):
    inst = {}
    for tid, metric, iid, typ, ts, target, biz, pol in events:
        k = (tid, metric, iid)
        r = inst.setdefault(k, [tid, metric, iid, None, None, None, None, None])
        if typ == "apply_sla":
            r[3], r[4], r[5] = target, biz, pol
        elif typ == "breach":
            r[6] = ts if r[6] is None else min(r[6], ts)
        elif typ == "fulfill":
            r[7] = ts if r[7] is None else max(r[7], ts)
    # [tid, metric, inst, target, business, policy, breach_ts, fulfill_ts]
    return [r for r in inst.values() if r[3] is not None or r[6] is not None]


def api_sla(group_ids, p):
    start = p.start.timestamp()
    now = p.end_ts
    if CFG["demo"]:
        policies, inst, tmap, names = DEMO.policies, DEMO.sla_inst, DEMO.ticket_map, DEMO.agents
        err = None
    else:
        err = None
        try:
            policies = cached("sla_policies", 600, lambda: _sla_policies(ZD))
        except ZendeskError as e:
            policies, err = [], e.message
        back = start - 7 * 86400   # pega também metas aplicadas antes do período
        inst = _instances(SLA_STORE.window(back))
        since = datetime.fromtimestamp(back).astimezone().date().isoformat()

        def tickets():
            m = {}
            for t in ZD.search(f"updated>={since}", group_ids):
                m[t["id"]] = (t.get("group_id"), t.get("assignee_id"), t.get("priority"), t.get("organization_id"))
            return m
        tmap = cached(("sla_tickets", ",".join(map(str, sorted(group_ids))), p.key), p.ttl, tickets)
        names = names_for([v[1] for v in tmap.values()])
    agg = {"all": {"met": 0, "breached": 0}, "first": {"met": 0, "breached": 0}}
    by_metric, by_agent, by_group, targets = {}, {}, {}, {}
    open_breaches = 0
    onames = org_names([v[3] for v in tmap.values() if len(v) > 3])
    by_org, otk = {}, {}   # por organização: metas e tickets (dentro/fora)
    tk = {}   # visão por ticket: agente -> ticket -> {prio, fora}
    tkm = {}  # o mesmo por mês: mês -> agente -> ticket
    for tid, metric, iid, target, biz, pol, b_ts, f_ts in inst:
        tg = tmap.get(tid)
        if not tg or (group_ids and tg[0] not in group_ids):
            continue
        if b_ts is not None and start <= b_ts <= now:
            res = "breached"
        elif f_ts is not None and start <= f_ts <= now and b_ts is None and target is not None:
            res = "met"
        else:
            continue
        lab = instance_label(metric, iid)
        agent = names.get(tg[1]) if tg[1] else "Não atribuído"
        for bucket in (agg["all"], by_metric.setdefault(lab, {"met": 0, "breached": 0}),
                       by_agent.setdefault(agent, {"met": 0, "breached": 0, "first_met": 0, "first_breached": 0}),
                       by_group.setdefault(tg[0], {"met": 0, "breached": 0, "first_met": 0, "first_breached": 0})):
            bucket[res] += 1
        if lab == "1ª resposta":
            agg["first"][res] += 1
            by_agent[agent]["first_" + res] += 1
            by_group[tg[0]]["first_" + res] += 1
        if target is not None:
            targets.setdefault(lab, {}).setdefault(f"{target}|{1 if biz else 0}|{pol or ''}", 0)
            targets[lab][f"{target}|{1 if biz else 0}|{pol or ''}"] += 1
        if res == "breached" and f_ts is None:
            open_breaches += 1
        oname = onames.get(tg[3]) if len(tg) > 3 and tg[3] else None
        if oname:
            ob = by_org.setdefault(oname, {"met": 0, "breached": 0, "first_met": 0, "first_breached": 0})
            ob[res] += 1
            if lab == "1ª resposta":
                ob["first_" + res] += 1
            otk.setdefault(oname, {})[tid] = otk.get(oname, {}).get(tid, False) or res == "breached"
        rec = tk.setdefault(agent, {}).setdefault(tid, {"prio": (tg[2] if len(tg) > 2 else None) or "sem", "out": False})
        rec["out"] = rec["out"] or res == "breached"
        mon = datetime.fromtimestamp(b_ts if res == "breached" else f_ts).astimezone().strftime("%Y-%m")
        recm = tkm.setdefault(mon, {}).setdefault(agent, {}).setdefault(tid, {"prio": rec["prio"], "out": False})
        recm["out"] = recm["out"] or res == "breached"
    by_agent_tickets = {}
    for agent, tks in tk.items():
        a = by_agent_tickets.setdefault(agent, {"in": 0, "out": 0, "prio": {}})
        for rec in tks.values():
            k = "out" if rec["out"] else "in"
            a[k] += 1
            a["prio"].setdefault(rec["prio"], {"in": 0, "out": 0})[k] += 1
    by_month = {}
    for mon, ags in tkm.items():
        for agent, tks in ags.items():
            a = by_month.setdefault(mon, {}).setdefault(agent, {"in": 0, "out": 0, "prio": {}})
            for rec in tks.values():
                k = "out" if rec["out"] else "in"
                a[k] += 1
                a["prio"].setdefault(rec["prio"], {"in": 0, "out": 0})[k] += 1
    for oname, tks in otk.items():
        by_org[oname]["tickets_out"] = sum(1 for v in tks.values() if v)
        by_org[oname]["tickets_in"] = sum(1 for v in tks.values() if not v)
    pols = [p for p in policies if not group_ids or not p["group_ids"] or set(p["group_ids"]) & set(group_ids)]
    return {"fetched_at": datetime.now().astimezone().isoformat(), "days": p.days, "policies": pols, "error": err,
            "total": agg["all"], "first": agg["first"], "by_metric": by_metric, "by_agent": by_agent,
            "by_agent_tickets": by_agent_tickets, "by_month": by_month,
            "by_group": {str(k): v for k, v in by_group.items()}, "by_org": by_org, "targets": targets}


STATUS_ACTIONS = os.path.join(BASE_DIR, "acoes_status.jsonl")   # registro das alterações de status feitas pelo painel


def api_status_options():
    if CFG["demo"]:
        return {"enabled": True, "statuses": DEMO.statuses_list}
    if not CFG["status_change"]:
        return {"enabled": False, "reason": "config"}
    if OAUTH and not OAUTH.can_write:
        return {"enabled": False, "reason": "scope"}

    def load():
        out = []
        data = ZD.get("/api/v2/agent_availabilities/agent_statuses", {"page[size]": 100})
        while True:
            for k in ("default_statuses", "custom_statuses"):
                for st in data.get(k) or []:
                    at = st.get("attributes") or {}
                    nm = at.get("name") or ""
                    out.append({"id": st.get("id"), "name": CH_LABEL.get(nm.lower(), nm), "description": at.get("description") or "",
                                "group_ids": at.get("group_ids") or [], "custom": k == "custom_statuses"})
            nxt = (data.get("links") or {}).get("next")
            if (data.get("meta") or {}).get("has_more") and nxt:
                data = ZD.get(nxt)
            else:
                break
        order = {"Online": 0, "Ausente": 1, "Somente transferência": 2, "Offline": 3}
        return sorted(out, key=lambda x: (order.get(x["name"], 5), x["name"]))
    try:
        return {"enabled": True, "statuses": cached("status_opts", 600, load)}
    except ZendeskError as e:
        return {"enabled": False, "reason": "api", "message": e.message}


def api_set_status(agent_ids, status_id):
    opts = api_status_options()
    if not opts.get("enabled"):
        raise ZendeskError(403, "A alteração de status não está habilitada.")
    names = {str(s["id"]): s["name"] for s in opts["statuses"]}
    if str(status_id) not in names:
        raise ZendeskError(400, "Status desconhecido.")
    agents, _ = agent_filter([])
    results = []
    for aid in agent_ids:
        try:
            if CFG["demo"]:
                for r in DEMO.current:
                    if r["agent_id"] == aid:
                        r["status"] = names[str(status_id)]
                        r["since"] = datetime.now().astimezone().isoformat()
            else:
                ZD.put(f"/api/v2/agent_availabilities/agent_statuses/agents/{int(aid)}", {"id": str(status_id)})
            results.append({"agent_id": aid, "agent": agents.get(aid), "ok": True})
        except ZendeskError as e:
            results.append({"agent_id": aid, "agent": agents.get(aid), "ok": False, "error": e.message})
    if not CFG["demo"]:
        with open(STATUS_ACTIONS, "a", encoding="utf-8") as f:
            for r in results:
                f.write(json.dumps({"ts": datetime.now().astimezone().isoformat(), "agent_id": r["agent_id"], "agent": r["agent"],
                                    "status": names[str(status_id)], "ok": r["ok"], "error": r.get("error")}, ensure_ascii=False) + "\n")
        try:
            RECORDER.poll()
        except Exception:
            pass
    with _cache_lock:
        for k in [k for k in _cache if isinstance(k, tuple) and k[0] in ("avail", "availability")]:
            _cache.pop(k, None)
    return {"status": names[str(status_id)], "results": results}


def api_availability(group_ids, p):
    start = p.start.timestamp()
    now = time.time()
    agents, allowed = agent_filter(group_ids)
    if CFG["demo"]:
        snap, intervals = DEMO.current, [dict(i) for i in DEMO.intervals]
        coverage, err = min(i["start"] for i in intervals), None
        for r in snap:
            r["unified"] = r["status"]
    else:
        if RECORDER.last_ok is None:
            try:
                RECORDER.poll()
            except ZendeskError as e:
                RECORDER.error = e.message
        snap, err = RECORDER.snapshot, RECORDER.error
        intervals = []
        if os.path.exists(STATUS_LOG):
            with open(STATUS_LOG, encoding="utf-8") as f:
                for ln in f:
                    try:
                        intervals.append(json.loads(ln))
                    except ValueError:
                        pass
        for aid, (st, since) in RECORDER.current.items():
            intervals.append({"a": aid, "s": st, "start": since, "end": now})
        coverage = min([i["start"] for i in intervals] or [now])
    hist = {}
    for i in intervals:
        if i["a"] not in allowed:
            continue
        a0, a1 = max(i["start"], start), min(i["end"], now, p.end_ts)
        if a1 <= a0:
            continue
        name = agents.get(i["a"]) or f"Agente {i['a']}"
        # divide por dia (horário local)
        t = a0
        while t < a1:
            d = datetime.fromtimestamp(t).astimezone()
            nxt = (d.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).timestamp()
            seg = min(a1, nxt) - t
            key = d.strftime("%Y-%m-%d")
            hist.setdefault(name, {}).setdefault(key, {}).setdefault(i["s"], 0)
            hist[name][key][i["s"]] += seg
            t = min(a1, nxt)
    now_rows = []
    for r in snap:
        if r["agent_id"] in allowed:
            now_rows.append({"agent_id": r["agent_id"], "agent": agents.get(r["agent_id"]) or f"Agente {r['agent_id']}", "status": r.get("unified") or r.get("status"),
                             "since": r.get("since"), "channels": r.get("channels", [])})
    return {"fetched_at": datetime.now().astimezone().isoformat(), "start": p.start.date().isoformat(), "days": p.days,
            "now": now_rows, "history": hist, "coverage_start": coverage, "error": err,
            "recorder": not CFG["demo"]}


# =========================================================================== API local
def api_meta():
    if not CFG["demo"] and CFG.get("subdomain_problem"):
        raise ZendeskError(400, CFG["subdomain_problem"])
    if OAUTH and not OAUTH.connected:
        return {"demo": False, "needs_auth": True, "auth_mode": "oauth", "subdomain": CFG["subdomain"],
                "groups": [], "statuses": [], "fields": [], "sla": CFG["sla"]}
    if CFG["demo"]:
        return {"demo": True, "version": APP_VERSION, "subdomain": "demonstração", "groups": DEMO.groups, "statuses": DEMO.statuses,
                "fields": DEMO.fields, "sla": True}
    return {"demo": False, "auth_mode": CFG["auth_mode"], "subdomain": CFG["subdomain"], "status_change": CFG["status_change"],
            "version": APP_VERSION, "groups": cached("groups", 600, ZD.groups),
            "statuses": cached("statuses", 600, ZD.custom_statuses),
            "fields": cached("fields", 600, ZD.ticket_fields),
            "sla": CFG["sla"]}


def names_for(ids):
    if CFG["demo"]:
        return DEMO.agents
    ids = sorted({i for i in ids if i})
    known = cached("users", 3600, lambda: {})
    missing = [i for i in ids if i not in known]
    if missing:
        known.update(ZD.users(missing))
    return known


def api_open(group_ids, with_sla):
    """Tickets em aberto (status<solved) com status, campos e SLA."""
    meta = api_meta()
    status_map = {s["id"]: s for s in meta["statuses"]}
    field_map = {f["id"]: f for f in meta["fields"]}
    now = datetime.now(timezone.utc)
    if CFG["demo"]:
        raw = [dict(t) for t in DEMO.open if not group_ids or t["group_id"] in group_ids]
        sla = {t["id"]: t["_sla"] for t in raw} if with_sla else {}
    else:
        raw = ZD.search("status<solved", group_ids)
        sla = {}
        if with_sla and raw:
            tks, _ = ZD.sideloads([t["id"] for t in raw], "slas")
            sla = {tid: sla_info(t, now) for tid, t in tks.items()}
    names = names_for([t.get("assignee_id") for t in raw])
    orgs = org_names([t.get("organization_id") for t in raw])
    out = []
    for t in raw:
        sid = t.get("custom_status_id")
        st = status_map.get(sid) if sid else None
        label = (st or {}).get("label") or STATUS_LABELS.get(t.get("status"), t.get("status"))
        fields = {}
        for cf in t.get("custom_fields") or []:
            f = field_map.get(cf.get("id"))
            v = cf.get("value")
            if not f or v in (None, "", []):
                continue
            if isinstance(v, list):
                v = ", ".join(f["options"].get(x, x) for x in v)
            elif isinstance(v, bool):
                v = "Sim" if v else "Não"
            else:
                v = f["options"].get(v, v)
            fields[str(f["id"])] = str(v)
        b, nxt = sla.get(t["id"], (None, None)) if with_sla else (None, None)
        out.append({"id": t["id"], "subject": t.get("subject") or "", "group_id": t.get("group_id"),
                    "assignee": names.get(t.get("assignee_id")) if t.get("assignee_id") else None,
                    "status": label, "status_category": t.get("status"), "priority": t.get("priority"),
                    "created_at": t.get("created_at"), "updated_at": t.get("updated_at"),
                    "sla_breached": b, "sla_next": nxt, "fields": fields, "url": ticket_url(t["id"]),
                    "organization": orgs.get(t.get("organization_id"))})
    return {"fetched_at": datetime.now().astimezone().isoformat(), "count": len(out), "tickets": out}


METRIC_CACHE = {}   # métricas de tickets resolvidos: id -> (quando, metric_set)
PEOPLE_CACHE = {}   # solicitante/organização/analista por ticket (CSAT): id -> (quando, dados)


def api_period(group_ids, p, business):
    """Criados e resolvidos no período + tempos (metric_sets)."""
    start = p.start.date()
    if CFG["demo"]:
        lim, fim = p.start, p.end
        created = [c for c in DEMO.created if (not group_ids or c["group_id"] in group_ids) and lim <= iso_to_dt(c["created_at"]) <= fim]
        solved_raw = [s for s in DEMO.solved if (not group_ids or s["group_id"] in group_ids) and lim <= iso_to_dt(s["solved_at"]) <= fim]
        names = DEMO.agents
        orgs = DEMO.org_names
        solved = [{"id": s["id"], "group_id": s["group_id"], "assignee": names.get(s["assignee_id"]), "organization": orgs.get(s.get("organization_id")),
                   "solved_at": s["solved_at"], "reply_min": minutes(s["reply"], business),
                   "resolution_min": minutes(s["resolution"], business), "wait_min": minutes(s["wait"], business),
                   "replies": s["replies"], "reopens": s["reopens"]} for s in solved_raw]
        created = [{"id": c["id"], "group_id": c["group_id"], "assignee": names.get(c["assignee_id"]),
                    "organization": orgs.get(c.get("organization_id")), "created_at": c["created_at"]} for c in created]
    else:
        q = start.isoformat()
        ate = "" if p.live else f" created<{(p.end.date() + timedelta(days=1)).isoformat()}"
        ate_s = "" if p.live else f" solved<{(p.end.date() + timedelta(days=1)).isoformat()}"
        c_raw = ZD.search(f"created>={q}{ate}", group_ids)
        s_raw = ZD.search(f"solved>={q}{ate_s}", group_ids)
        now_ts = time.time()
        need = [t["id"] for t in s_raw if t["id"] not in METRIC_CACHE or now_ts - METRIC_CACHE[t["id"]][0] > 6 * 3600]
        if need:
            _, fresh = ZD.sideloads(need, "metric_sets")
            for tid in need:
                METRIC_CACHE[tid] = (now_ts, fresh.get(tid) or {})
        metrics = {t["id"]: METRIC_CACHE.get(t["id"], (0, {}))[1] for t in s_raw}
        names = names_for([t.get("assignee_id") for t in c_raw + s_raw])
        orgs = org_names([t.get("organization_id") for t in c_raw + s_raw])
        created = [{"id": t["id"], "group_id": t.get("group_id"), "organization": orgs.get(t.get("organization_id")),
                    "assignee": names.get(t.get("assignee_id")) if t.get("assignee_id") else None,
                    "created_at": t.get("created_at")} for t in c_raw]
        solved = []
        for t in s_raw:
            m = metrics.get(t["id"]) or {}
            solved.append({"id": t["id"], "group_id": t.get("group_id"), "organization": orgs.get(t.get("organization_id")),
                           "assignee": names.get(t.get("assignee_id")) if t.get("assignee_id") else None,
                           "solved_at": m.get("solved_at") or t.get("updated_at"),
                           "reply_min": minutes(m.get("reply_time_in_minutes"), business),
                           "resolution_min": minutes(m.get("full_resolution_time_in_minutes"), business),
                           "wait_min": minutes(m.get("requester_wait_time_in_minutes"), business),
                           "replies": m.get("replies"),
                           "reopens": m.get("reopens") or 0})
    return {"fetched_at": datetime.now().astimezone().isoformat(), "start": start.isoformat(), "days": p.days,
            "business": business, "created": created, "solved": solved}


def _survey_responses(zd, start_ts):
    """Pesquisa de CSAT nova (escala 1–5): /api/v2/guide/survey_responses."""
    out, params = [], {"filter[created_at_start]": int(start_ts), "page[size]": 100}
    while True:
        data = zd.get("/api/v2/guide/survey_responses", params)
        for r in data.get("survey_responses", []) or []:
            tid = next((int(x["id"]) for x in r.get("subjects") or [] if x.get("type") in ("ticket", "zen:ticket") and str(x.get("id", "")).isdigit()), None)
            rating = cat = None
            comment, when = "", r.get("created_at")
            for ans in r.get("answers") or []:
                if ans.get("type") == "rating_scale" and rating is None:
                    rating, cat = ans.get("rating"), (ans.get("rating_category") or "").lower()
                    when = when or ans.get("created_at")
                elif ans.get("type") == "open_ended" and ans.get("value"):
                    comment = ans.get("value")
            if tid and rating is not None:
                out.append({"ticket_id": tid, "rating": rating, "score": "good" if cat == "good" else "bad" if cat == "bad" else "neutral",
                            "comment": comment, "created_at": when})
        meta = data.get("meta") or {}
        if meta.get("has_more") and meta.get("after_cursor"):
            params = {"filter[created_at_start]": int(start_ts), "page[size]": 100, "page[after]": meta["after_cursor"]}
        else:
            return out


def _ticket_people(zd, ids):
    """assignee, grupo, solicitante e organização de cada ticket (show_many com sideload)."""
    info, users, orgs = {}, {}, {}
    ids = sorted({i for i in ids if i})
    chunks = [",".join(map(str, ids[i:i + 100])) for i in range(0, len(ids), 100)]
    with ThreadPoolExecutor(max_workers=4) as ex:
        pages = list(ex.map(lambda c: zd.get("/api/v2/tickets/show_many.json", {"ids": c, "include": "users,organizations"}), chunks))
    for data in pages:
        users.update({u["id"]: u.get("name") for u in data.get("users", [])})
        orgs.update({o["id"]: o.get("name") for o in data.get("organizations", [])})
        for t in data.get("tickets", []):
            info[t["id"]] = t
    return {tid: {"assignee": users.get(t.get("assignee_id")), "group_id": t.get("group_id"),
                  "requester": users.get(t.get("requester_id")), "organization": orgs.get(t.get("organization_id"))}
            for tid, t in info.items()}


def api_csat(group_ids, p):
    start = p.start
    scale = "good_bad"
    if CFG["demo"]:
        out = [{"ticket_id": r["ticket_id"], "group_id": r["group_id"], "assignee": DEMO.agents.get(r["assignee_id"]),
                "score": r["score"], "rating": r["rating"], "comment": r["comment"], "reason": "",
                "requester": r["requester"], "organization": r["organization"], "created_at": r["created_at"], "url": None}
               for r in DEMO.csat if start <= iso_to_dt(r["created_at"]) <= min(p.end, datetime.now().astimezone())]
        scale = "1-5"
    else:
        raw = []
        try:
            raw = _survey_responses(ZD, start.timestamp())
            scale = "1-5" if raw else "good_bad"
        except ZendeskError:
            raw = []
        if not raw:  # pesquisa antiga (bom/ruim)
            for r in ZD.satisfaction(start.timestamp()):
                if r.get("score") in ("good", "bad"):
                    raw.append({"ticket_id": r.get("ticket_id"), "rating": None, "score": r.get("score"),
                                "comment": r.get("comment") or "", "reason": r.get("reason") or "", "created_at": r.get("updated_at") or r.get("created_at")})
        latest = {}
        for r in raw:   # uma avaliação por ticket (a mais recente)
            if r["ticket_id"] not in latest or (r.get("created_at") or "") >= (latest[r["ticket_id"]].get("created_at") or ""):
                latest[r["ticket_id"]] = r
        now_ts = time.time()
        need = [t for t in latest if t not in PEOPLE_CACHE or now_ts - PEOPLE_CACHE[t][0] > 6 * 3600]
        if need:
            fresh = _ticket_people(ZD, need)
            for t in need:
                PEOPLE_CACHE[t] = (now_ts, fresh.get(t, {}))
        people = {t: PEOPLE_CACHE.get(t, (0, {}))[1] for t in latest}
        out = []
        for tid, r in latest.items():
            pinfo = people.get(tid, {})
            out.append({"ticket_id": tid, "group_id": pinfo.get("group_id"), "assignee": pinfo.get("assignee"),
                        "score": r["score"], "rating": r.get("rating"), "comment": r.get("comment") or "", "reason": r.get("reason") or "",
                        "requester": pinfo.get("requester"), "organization": pinfo.get("organization"),
                        "created_at": r.get("created_at"), "url": ticket_url(tid)})
    if group_ids:
        out = [r for r in out if r.get("group_id") in group_ids]
    out = [r for r in out if r["score"] in ("good", "bad", "neutral") and (not r.get("created_at") or iso_to_dt(r["created_at"]) <= p.end)]
    return {"fetched_at": datetime.now().astimezone().isoformat(), "days": p.days, "scale": scale, "ratings": out}


# =========================================================================== servidor HTTP
class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stderr.write("  %s\n" % (fmt % args))

    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def redirect(self, url):
        self.send_response(302)
        self.send_header("Location", url)
        self.end_headers()

    def html(self, title, text, code=200):
        body = (f'<!DOCTYPE html><meta charset="utf-8"><title>{title}</title><body style="font-family:Segoe UI,Arial;'
                f'background:#F3EFF6;color:#2B1A36;padding:60px"><div style="max-width:560px;margin:auto;background:#fff;'
                f'border-top:6px solid #442357;border-radius:14px;padding:28px 32px"><h2 style="color:#442357;margin-top:0">'
                f'{title}</h2><p>{text}</p><p><a href="/" style="color:#442357;font-weight:700">Voltar ao painel</a></p></div>').encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        origin = self.headers.get("Origin")
        if self.headers.get("X-Painel") != "1" or (origin and origin not in (f"http://localhost:{CFG['port']}", f"http://127.0.0.1:{CFG['port']}")):
            return self.send_json({"error": "Requisição recusada."}, 403)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            if u.path == "/api/squads":
                return self.send_json(save_squads(body.get("squads", [])))
            if u.path == "/api/agent_status":
                ids = [int(x) for x in body.get("agent_ids", [])][:100]
                if not ids:
                    return self.send_json({"error": "Nenhum analista selecionado."}, 400)
                return self.send_json(api_set_status(ids, body.get("status_id")))
            return self.send_json({"error": "Rota desconhecida."}, 404)
        except ZendeskError as e:
            return self.send_json({"error": e.message, "needs_auth": bool(OAUTH and e.status == 401)}, 502 if e.status >= 500 else e.status)
        except Exception as e:  # noqa
            return self.send_json({"error": f"Erro inesperado: {e}"}, 500)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if u.path.startswith("/oauth/"):
            if not OAUTH:
                return self.redirect("/")
            if u.path == "/oauth/start":
                return self.redirect(OAUTH.authorize_url())
            if u.path == "/oauth/logout":
                OAUTH.clear()
                with _cache_lock:
                    _cache.clear()
                return self.redirect("/")
            if u.path == "/oauth/callback":
                import html as _h
                if q.get("error"):
                    desc = q.get("error_description", q["error"])[0]
                    return self.html("Login não concluído", "A Zendesk informou: " + _h.escape(desc), 400)
                try:
                    OAUTH.exchange(q.get("code", [""])[0], q.get("state", [""])[0])
                except ZendeskError as e:
                    return self.html("Login não concluído", _h.escape(e.message), 400)
                with _cache_lock:
                    _cache.clear()
                return self.redirect("/")
        arg = lambda k, d="": q.get(k, [d])[0]
        groups = [int(x) for x in arg("groups").split(",") if x.strip().isdigit()]
        key = ",".join(map(str, sorted(groups)))
        force = arg("force") == "1"
        try:
            if u.path == "/api/meta":
                return self.send_json(api_meta())
            if u.path in ("/api/open", "/api/tickets"):
                sla = arg("sla", "1") == "1"
                if force:
                    _cache.pop(("open", key, sla), None)
                return self.send_json(cached(("open", key, sla), 60, lambda: api_open(groups, sla)))
            if u.path == "/api/squads":
                return self.send_json(api_squads())
            if u.path == "/api/status_options":
                return self.send_json(api_status_options())
            if u.path in ("/api/period", "/api/csat", "/api/activity", "/api/sla", "/api/availability"):
                per = per_from_args(arg)
                biz = arg("business") == "1"
                name = u.path.rsplit("/", 1)[1]
                ck = (name, key, per.key, biz if name == "period" else None)
                fn = {"period": lambda: api_period(groups, per, biz), "csat": lambda: api_csat(groups, per),
                      "activity": lambda: api_activity(groups, per), "sla": lambda: api_sla(groups, per),
                      "availability": lambda: api_availability(groups, per)}[name]
                if force:
                    _cache.pop(ck, None)
                return self.send_json(cached(ck, 30 if name == "availability" else per.ttl, fn))
            if u.path == "/api/refresh":
                with _cache_lock:
                    _cache.clear()
                return self.send_json({"ok": True})
        except ZendeskError as e:
            return self.send_json({"error": e.message, "needs_auth": bool(OAUTH and e.status == 401)},
                                  502 if e.status >= 500 else e.status)
        except Exception as e:  # noqa
            return self.send_json({"error": f"Erro inesperado: {e}"}, 500)

        if u.path.startswith("/api/"):
            return self.send_json({"error": f"O servidor do painel não conhece {u.path}. O app.py em execução é de uma versão "
                                            "anterior à página: feche todas as janelas do painel e abra pelo iniciar.bat da "
                                            "pasta da versão mais nova."}, 404)
        path = "index.html" if u.path in ("/", "") else u.path.lstrip("/")
        full = os.path.normpath(os.path.join(STATIC_DIR, path))
        if not full.startswith(STATIC_DIR) or not os.path.isfile(full):
            self.send_response(404)
            self.end_headers()
            return
        ctype = {"html": "text/html", "js": "application/javascript", "css": "text/css", "png": "image/png",
                 "svg": "image/svg+xml", "ico": "image/x-icon"}.get(full.rsplit(".", 1)[-1], "application/octet-stream")
        with open(full, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text") else ""))
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    global RECORDER
    if not CFG["demo"]:
        RECORDER = StatusRecorder()
        RECORDER.start()
    port = CFG["port"]
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError:
        print(f"\n  ATENÇÃO: já existe um painel aberto na porta {port} (provavelmente uma versão anterior).\n"
              "  Feche TODAS as janelas pretas do painel e abra de novo pelo iniciar.bat desta pasta.\n"
              "  (Se não achar a janela, reinicie o computador ou encerre os processos python.exe no Gerenciador de Tarefas.)\n")
        sys.exit(1)
    url = f"http://localhost:{port}"
    mode = "MODO DEMONSTRAÇÃO (dados fictícios)" if CFG["demo"] else f"{CFG['subdomain']}.zendesk.com · acesso por " + (
        "OAuth" if CFG["auth_mode"] == "oauth" else "token de API")
    if OAUTH:
        print(f"\n  URL de redirecionamento a cadastrar no cliente OAuth:\n  {OAUTH.redirect_uri}")
    print(f"\n  Painel de Operações Zendesk · Accesstage\n  {mode}\n  Abra {url} no navegador (Ctrl+C para sair)\n")
    if "--no-browser" not in sys.argv:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
