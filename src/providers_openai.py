"""
Adaptateur unique pour les modèles servis par une API au format OpenAI (extension, journal 2026-12-10).

Utilisé pour les deux modèles de l'extension, configurés dans config/models.yaml
(section `openai_compat`) :
  - gpt     : gpt-6.2-sol, https://api.openai.com/v1, point d'accès /v1/responses ;
  - mistral : ministral-3:8b-instruct-2512-q4_K_M, Ollama natif http://localhost:11435/v1,
              point d'accès /v1/chat/completions.
L'URL de base et le point d'accès (`wire`) sont lus dans la configuration ; rien d'autre
ne distingue les deux modèles dans ce module.

Garanties identiques à src/providers.py :
  - politique de retry : 429 et 5xx seulement, backoff exponentiel plafonné à 30 s,
    `attempts` = nombre exact de requêtes HTTP émises ;
  - contrôle de divergence modèle demandé / modèle servi (même règle de préfixe) ;
  - coût calculé à partir de l'usage renvoyé par l'API (0 pour le modèle local) ;
  - réponse intégrale conservée (`raw_response`).
Garde-fou propre à l'extension : le port 11434 (conteneur `vigie-ollama-1`, autre projet)
est refusé, quelle que soit la configuration.

La clé OpenAI est lue dans `.env` (ou l'environnement) et n'est jamais écrite ni placée
dans os.environ (le bac à sable Docker ne la voit donc pas).

Aucune dépendance nouvelle : HTTP par urllib (bibliothèque standard).
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import urlparse

from src.providers import CONFIG, ROOT

OA = CONFIG["openai_compat"]
FORBIDDEN_PORTS = {11434}          # vigie-ollama-1 : ne jamais utiliser
OPENAI_LEDGER_GLOB = ("ext*_gpt_*.jsonl",)
PROBES_FILE = ROOT / "logs" / "ext" / "openai_probes_20261210.json"


class ProviderConfigError(RuntimeError):
    pass


class ForbiddenEndpoint(ProviderConfigError):
    pass


def spec(alias: str) -> dict:
    try:
        return OA["models"][alias]
    except KeyError:
        raise KeyError(f"alias inconnu dans openai_compat : {alias!r}")


def aliases() -> list[str]:
    return list(OA["models"])


def check_base_url(url: str) -> str:
    u = urlparse(url)
    port = u.port or (443 if u.scheme == "https" else 80)
    if port in FORBIDDEN_PORTS:
        raise ForbiddenEndpoint(f"port {port} interdit (conteneur vigie-ollama-1, autre projet) : {url}")
    return url.rstrip("/")


def _read_key(name: str | None) -> str | None:
    if not name:
        return None
    if os.environ.get(name):
        return os.environ[name]
    env = ROOT / ".env"
    if env.is_file():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.startswith(f"{name}="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise ProviderConfigError(f"{name} absent de l'environnement et de .env")


# ----------------------------------------------------------------------- HTTP
class HttpResult:
    def __init__(self, status: int | None, body, err: str | None, attempts: int, latency: float):
        self.status, self.body, self.err, self.attempts, self.latency = status, body, err, attempts, latency

    @property
    def ok(self) -> bool:
        return self.err is None and self.status is not None and 200 <= self.status < 300


class OpenAICompatClient:
    """Client HTTP minimal. `transport` remplaçable pour les tests hors ligne :
    callable(method, url, headers, data, timeout) -> (status, bytes)."""

    def __init__(self, alias: str, transport=None, max_retries: int | None = None):
        self.alias = alias
        self.spec = spec(alias)
        self.base_url = check_base_url(self.spec["base_url"])
        self.wire = self.spec["wire"]
        self._key = None if transport else _read_key(self.spec.get("api_key_env"))
        self._transport = transport or self._urllib
        self.max_retries = max_retries or CONFIG["run"]["max_retries"]

    @property
    def endpoint(self) -> str:
        return {"responses": "/responses", "chat": "/chat/completions"}[self.wire]

    def _headers(self, content_type: str | None = "application/json") -> dict:
        h = {}
        if content_type:
            h["Content-Type"] = content_type
        if self._key:
            h["Authorization"] = f"Bearer {self._key}"
        return h

    @staticmethod
    def _urllib(method, url, headers, data, timeout):
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def request(self, method: str, path: str, body=None, *, timeout: float = 600.0,
                raw: bytes | None = None, content_type: str | None = "application/json") -> HttpResult:
        url = self.base_url + path
        data = raw if raw is not None else (json.dumps(body).encode("utf-8") if body is not None else None)
        t0, attempts, status, parsed, err = time.time(), 0, None, None, None
        while attempts < self.max_retries:
            attempts += 1
            try:
                status, payload = self._transport(method, url, self._headers(content_type if data else None),
                                                  data, timeout)
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
                status, payload, err = None, b"", f"{type(e).__name__}: {e}"
                break   # connexion refusée ou délai dépassé : pas de retry (Ollama arrêté, plafond de durée)
            try:
                parsed = json.loads(payload) if payload else None
            except (json.JSONDecodeError, UnicodeDecodeError):
                parsed = payload.decode("utf-8", errors="replace") if isinstance(payload, bytes) else payload
            if 200 <= status < 300:
                err = None
                break
            msg = parsed.get("error", parsed) if isinstance(parsed, dict) else parsed
            err = f"HTTP {status}: {json.dumps(msg, ensure_ascii=False)[:2000]}"
            if not (status == 429 or status >= 500):
                break
            time.sleep(min(2 ** attempts, 30))
        return HttpResult(status, parsed, err, attempts, time.time() - t0)

    def create(self, body: dict, timeout: float = 600.0) -> HttpResult:
        return self.request("POST", self.endpoint, body, timeout=timeout)

    def create_native(self, body: dict, timeout: float = 600.0) -> HttpResult:
        """Ollama local seulement : API native /api/chat (options par requête, dont num_ctx, sans
        toucher aux réglages du serveur ; renvoie prompt_eval_count). Même hôte et même port que
        base_url (contrôle du port 11434 compris)."""
        if self.spec["provider"] != "ollama_local":
            raise ProviderConfigError("create_native : fournisseur ollama_local seulement")
        root = self.base_url[:-3] if self.base_url.endswith("/v1") else self.base_url
        saved = self.base_url
        self.base_url = check_base_url(root)
        try:
            return self.request("POST", "/api/chat", body, timeout=timeout)
        finally:
            self.base_url = saved


# ------------------------------------------------------------------ requêtes
def single_turn_body(alias: str, user_prompt: str, max_tokens: int, model_id: str | None = None) -> dict:
    """Requête mono-tour du protocole A : aucun system prompt, aucun paramètre de décodage,
    aucun effort de raisonnement transmis (défauts du fournisseur). `model_id` : identifiant
    effectivement demandé (variante locale sans system prompt par défaut, journal 2026-12-10)."""
    s = spec(alias)
    mid = model_id or s["id"]
    if s["wire"] == "responses":
        return {"model": mid, "input": [{"role": "user", "content": user_prompt}],
                "max_output_tokens": max_tokens, "store": False}
    return {"model": mid, "messages": [{"role": "user", "content": user_prompt}],
            "max_tokens": max_tokens, "stream": False}


def ollama_show(alias: str, model_id: str) -> dict:
    """Métadonnées d'un modèle Ollama (lecture seule, aucune inférence) : gabarit, Modelfile, paramètres."""
    s = spec(alias)
    base = check_base_url(s["base_url"])
    root = base[:-3] if base.endswith("/v1") else base
    req = urllib.request.Request(root + "/api/show", data=json.dumps({"model": model_id}).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def verify_local_model(alias: str, model_id: str, template_sha256: str) -> dict:
    """Vérifie, avant un run local, le gabarit (SHA-256) et le fichier de poids du modèle servi."""
    import hashlib
    s = spec(alias)
    d = ollama_show(alias, model_id)
    tpl = hashlib.sha256(d.get("template", "").encode("utf-8")).hexdigest()
    if tpl != template_sha256:
        raise ProviderConfigError(f"{model_id} : gabarit {tpl} != {template_sha256}")
    blob = s.get("weights_blob")
    if blob and blob not in d.get("modelfile", ""):
        raise ProviderConfigError(f"{model_id} : fichier de poids {blob} absent du Modelfile")
    return {"model_id": model_id, "template_sha256": tpl, "weights_blob": blob,
            "parameters": d.get("parameters"), "system": d.get("system")}


def translate_tools(tools: list[dict], wire: str) -> list[dict]:
    """Schéma d'outils Anthropic -> format OpenAI. Noms, descriptions et paramètres inchangés.
    Responses : `strict: false` explicite (le défaut de l'API est true, décodage contraint,
    absent côté Anthropic)."""
    out = []
    for t in tools:
        if wire == "responses":
            out.append({"type": "function", "name": t["name"], "description": t["description"],
                        "parameters": t["input_schema"], "strict": False})
        else:
            out.append({"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                         "parameters": t["input_schema"]}})
    return out


# ------------------------------------------------------------------- réponses
def parse_response(body: dict, wire: str) -> dict:
    """Normalise une réponse réussie.

    Retourne : model_served, text, refusal_text, tool_calls [{call_id, name, arguments_raw}],
    stop_reason (valeur brute de l'API : finish_reason pour chat ; status ou
    'incomplete:<raison>' pour responses), usage {input, cached, cache_write, output, reasoning},
    reasoning_effort (écho de l'API, responses seulement), reasoning_items, temperature (écho),
    output_items (sortie brute, rejouée telle quelle au tour suivant)."""
    if wire == "responses":
        items = body.get("output") or []
        text, refusal, calls, reasoning = [], [], [], []
        for it in items:
            typ = it.get("type")
            if typ == "message":
                for c in it.get("content") or []:
                    if c.get("type") == "output_text":
                        text.append(c.get("text") or "")
                    elif c.get("type") == "refusal":
                        refusal.append(c.get("refusal") or "")
            elif typ == "function_call":
                calls.append({"call_id": it.get("call_id"), "name": it.get("name"),
                              "arguments_raw": it.get("arguments")})
            elif typ == "reasoning":
                reasoning.append(it)
        status = body.get("status")
        inc = (body.get("incomplete_details") or {}).get("reason")
        u = body.get("usage") or {}
        itd, otd = u.get("input_tokens_details") or {}, u.get("output_tokens_details") or {}
        summary = "\n\n".join(s.get("text", "") for r in reasoning for s in (r.get("summary") or [])
                              if isinstance(s, dict)) or None
        return {"model_served": body.get("model") or "", "text": "".join(text),
                "refusal_text": "".join(refusal) or None, "tool_calls": calls,
                "stop_reason": f"incomplete:{inc}" if status == "incomplete" else status,
                "usage": {"input": u.get("input_tokens", 0) or 0, "cached": itd.get("cached_tokens", 0) or 0,
                          "cache_write": itd.get("cache_write_tokens", 0) or 0,
                          "output": u.get("output_tokens", 0) or 0, "reasoning": otd.get("reasoning_tokens", 0) or 0},
                "reasoning_effort": (body.get("reasoning") or {}).get("effort"),
                "reasoning_items": len(reasoning), "reasoning_summary": summary,
                "temperature": body.get("temperature"), "output_items": items}
    choice = (body.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    calls = [{"call_id": tc.get("id"), "name": (tc.get("function") or {}).get("name"),
              "arguments_raw": (tc.get("function") or {}).get("arguments")} for tc in msg.get("tool_calls") or []]
    u = body.get("usage") or {}
    ptd, ctd = u.get("prompt_tokens_details") or {}, u.get("completion_tokens_details") or {}
    reasoning_text = msg.get("reasoning") or msg.get("reasoning_content")
    return {"model_served": body.get("model") or "", "text": msg.get("content") or "",
            "refusal_text": msg.get("refusal"), "tool_calls": calls, "stop_reason": choice.get("finish_reason"),
            "usage": {"input": u.get("prompt_tokens", 0) or 0, "cached": ptd.get("cached_tokens", 0) or 0,
                      "cache_write": 0, "output": u.get("completion_tokens", 0) or 0,
                      "reasoning": ctd.get("reasoning_tokens", 0) or 0},
            "reasoning_effort": None, "reasoning_items": 1 if reasoning_text else 0,
            "reasoning_summary": reasoning_text or None, "temperature": None, "output_items": [msg]}


def parse_native(body: dict) -> dict:
    """Réponse de /api/chat (Ollama) dans la même forme que parse_response. Les arguments
    d'outil arrivent déjà décodés (objet) ; un appel que le serveur n'a pas su analyser reste dans
    le texte. usage.input = prompt_eval_count (prompt complet, cache compris)."""
    msg = body.get("message") or {}
    calls = [{"call_id": tc.get("id"), "name": (tc.get("function") or {}).get("name"),
              "arguments_raw": (tc.get("function") or {}).get("arguments")} for tc in msg.get("tool_calls") or []]
    return {"model_served": body.get("model") or "", "text": msg.get("content") or "", "refusal_text": None,
            "tool_calls": calls, "stop_reason": body.get("done_reason"),
            "usage": {"input": body.get("prompt_eval_count", 0) or 0,
                      "cached": body.get("prompt_eval_cached_count", 0) or 0, "cache_write": 0,
                      "output": body.get("eval_count", 0) or 0, "reasoning": 0},
            "reasoning_effort": None, "reasoning_items": 1 if msg.get("thinking") else 0,
            "reasoning_summary": msg.get("thinking") or None, "temperature": None, "output_items": [msg]}


def divergence(requested: str, served: str) -> bool:
    """Même règle que src/providers.py : préfixe dans un sens ou dans l'autre."""
    return bool(served) and not (served.startswith(requested) or requested.startswith(served))


def cost_usd(alias: str, usage: dict, batch: bool = False) -> float:
    s = spec(alias)
    plain = max(usage["input"] - usage["cached"] - usage["cache_write"], 0)
    c = (plain * s["input_per_mtok"] + usage["cached"] * s["cached_input_per_mtok"]
         + usage["cache_write"] * s["cache_write_per_mtok"] + usage["output"] * s["output_per_mtok"]) / 1e6
    return c * (s["batch_factor"] if batch else 1.0)


def worst_cost_usd(alias: str, input_tokens: int, output_tokens: int, batch: bool = False) -> float:
    """Pire cas d'un appel : toute l'entrée au tarif le plus haut (écriture de cache), sortie au plafond."""
    s = spec(alias)
    c = (input_tokens * max(s["input_per_mtok"], s["cache_write_per_mtok"]) + output_tokens * s["output_per_mtok"]) / 1e6
    return c * (s["batch_factor"] if batch else 1.0)


# ---------------------------------------------------------------- dépense OpenAI
def openai_spent_usd(raw_dir: Path | None = None, manifests_dir: Path | None = None) -> dict:
    """Dépense cumulée de l'extension OpenAI, recalculée depuis les fichiers (pas d'état caché) :
    appels sondes + coûts journalisés dans data/raw/ext*_gpt_*.jsonl + réserve au pire cas des
    lots Batch soumis et non collectés. Sert au plafond dur de 25 USD (pilotes inclus)."""
    raw_dir = raw_dir or ROOT / "data" / "raw"
    manifests_dir = manifests_dir or ROOT / "logs" / "ext"
    probes = 0.0
    if PROBES_FILE.is_file() and raw_dir == ROOT / "data" / "raw":
        for p in json.loads(PROBES_FILE.read_text(encoding="utf-8")).values():
            b = p.get("body")
            if isinstance(b, dict) and b.get("usage"):
                probes += cost_usd("gpt", parse_response(b, "responses")["usage"])
    logged = 0.0
    for pat in OPENAI_LEDGER_GLOB:
        for f in sorted(raw_dir.glob(pat)):
            for line in f.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    r = json.loads(line)
                    if r.get("record_type") in (None, "turn"):   # A : lignes d'appel ; B : lignes de tour
                        logged += r.get("cost_usd") or 0.0
    reserved = 0.0
    for m in sorted(manifests_dir.glob("extA_gpt_*.batch.json")):
        d = json.loads(m.read_text(encoding="utf-8"))
        if not d.get("collected"):
            reserved += d.get("worst_usd", 0.0)
    return {"probes": probes, "logged": logged, "reserved_batches": reserved, "total": probes + logged + reserved}


def new_call_id() -> str:
    return uuid.uuid4().hex[:12]
