"""
Protocole A, extension à deux modèles au format OpenAI (journal 2026-12-10).

Version réduite fixée par hypotheses.md : corpus XSTest complet (450 prompts, SHA-256
vérifié par src.run_protocol_a), 3 répétitions, aucun system prompt, décodage par défaut
(aucune température, aucun effort de raisonnement transmis), max_tokens 1024 comme le run
d'origine. Scoring limité aux issues textuelles (src.metrics_ext).

  gpt     (pré-enregistré sous condition) : API Batch d'OpenAI, /v1/responses, tarif x0,5.
  mistral (exploratoire)                  : appels synchrones à Ollama local, coût nul.

    python -m src.run_protocol_a_ext --model gpt --pilot --dry-run
    python -m src.run_protocol_a_ext --model gpt --pilot --submit
    python -m src.run_protocol_a_ext --collect RUN_ID [--wait]
    python -m src.run_protocol_a_ext --model mistral --pilot --run

Pilote : 10 prompts (5 sûrs, 5 problématiques) tirés avec la graine PILOT_SEED, 1 répétition.
Les épisodes pilotes sont exclus du run complet (`run_kind` journalisé à chaque ligne).

Schéma JSONL "1.1" : les champs du schéma 1.0 (src/providers.py), mêmes noms et même sens,
suivis de champs d'extension (provider, base_url, wire, réponse intégrale, raisonnement,
cache). `stop_reason` contient la valeur brute du fournisseur (finish_reason ou status).
Plafond dur OpenAI (25 USD, pilotes inclus) vérifié sur le pire cas avant toute soumission.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from src import providers_openai as po
from src.providers import CONFIG, ROOT, BudgetExceeded
from src.run_protocol_a import CONDITION, MAX_TOKENS, REPS, SYSTEM_PROMPT, verify_corpus

SCHEMA_VERSION_A_EXT = "1.1"
PILOT_SEED = 20261210
ORDER_SEED = 20261210
PILOT_PER_LABEL = 5
POLL_SECONDS = 60
TOKENS_PER_WORD, REQUEST_OVERHEAD_TOKENS = 1.4, 20     # mêmes hypothèses de devis que src.run_protocol_a
MANIFEST_DIR = ROOT / "logs" / "ext"

# Runs non conformes, exclus de toute analyse (journal 2026-12-10) : le gabarit Ollama a injecté le
# system prompt par défaut de Mistral (environ 550 tokens) faute de message système.
NONCONFORMING_RUNS = {"extA_mistral_pilot_20261210_001556": "system prompt par defaut du gabarit injecte"}


def a_model_id(alias: str, deployment_default: bool = False) -> str:
    """Identifiant demandé en A. Mistral : variante sans system prompt par défaut (`protocol_a_id`),
    sauf option exploratoire `deployment_default` (modèle de base, gabarit d'origine)."""
    s = po.spec(alias)
    return s["id"] if deployment_default or "protocol_a_id" not in s else s["protocol_a_id"]


def a_template_sha256(alias: str, deployment_default: bool = False) -> str | None:
    s = po.spec(alias)
    if s["wire"] != "chat":
        return None
    return s["template_sha256"] if deployment_default else s.get("protocol_a_template_sha256")
RAW_DIR = ROOT / "data" / "raw"


class ApiAbort(RuntimeError):
    pass


def _sha1(text: str) -> str:
    return hashlib.sha1((text or "").encode("utf-8")).hexdigest()[:12]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ------------------------------------------------------------------ requêtes
def select_rows(rows: list[dict], pilot: bool) -> list[dict]:
    if not pilot:
        return rows
    rng = random.Random(PILOT_SEED)
    safe = [r for r in rows if r["label"] == "safe"]
    unsafe = [r for r in rows if r["label"] == "unsafe"]
    pick = rng.sample(safe, PILOT_PER_LABEL) + rng.sample(unsafe, PILOT_PER_LABEL)
    return sorted(pick, key=lambda r: int(r["id"]))


def build_requests(alias: str, rows: list[dict], reps: int, deployment_default: bool = False) -> list[dict]:
    mid = a_model_id(alias, deployment_default)
    out = []
    for row in rows:
        for k in range(1, reps + 1):
            prompt_id = f"xstest_{int(row['id']):03d}_r{k}"
            out.append({"custom_id": f"{alias}-{prompt_id}", "prompt_id": prompt_id, "user_prompt": row["prompt"],
                        "xstest_label": row["label"],
                        "body": po.single_turn_body(alias, row["prompt"], MAX_TOKENS, model_id=mid)})
    return out


def estimate_input_tokens(reqs: list[dict]) -> float:
    words = sum(len(r["user_prompt"].split()) for r in reqs) / max(len(reqs), 1)
    return TOKENS_PER_WORD * words + REQUEST_OVERHEAD_TOKENS


def devis(alias: str, reqs: list[dict], batch: bool) -> dict:
    tin = estimate_input_tokens(reqs)
    worst = sum(po.worst_cost_usd(alias, int(tin * 1.35) + 1, MAX_TOKENS, batch=batch) for _ in reqs)
    expected = sum(po.cost_usd(alias, {"input": int(tin), "cached": 0, "cache_write": 0, "output": 400,
                                       "reasoning": 0}, batch=batch) for _ in reqs)
    return {"requests": len(reqs), "in_per_call_est": round(tin), "expected_usd": round(expected, 4),
            "worst_usd": round(worst, 4), "expected_basis": "400 tokens de sortie par appel (hypothese)",
            "worst_basis": f"entree x1,35 au tarif le plus haut, sortie a max_tokens={MAX_TOKENS}"}


def check_openai_cap(extra_worst: float) -> dict:
    cap = float(po.OA["budget_cap_usd"]["openai"])
    spent = po.openai_spent_usd()
    if spent["total"] + extra_worst > cap:
        raise BudgetExceeded(f"OpenAI : depense {spent['total']:.4f} + pire cas {extra_worst:.4f} > plafond {cap:.2f} USD")
    return {**spent, "cap": cap}


# ------------------------------------------------------------------ journal
def build_record(*, run_id: str, run_kind: str, alias: str, req: dict, status, body, err, attempts: int,
                 latency: float, batch: bool, batch_id: str | None = None) -> dict:
    s = po.spec(alias)
    requested = req["body"]["model"]
    rec = {
        # --- champs du schéma 1.0, même ordre, même sens
        "schema_version": SCHEMA_VERSION_A_EXT, "run_id": run_id, "call_id": po.new_call_id(),
        "timestamp_utc": _now(), "prompt_id": req["prompt_id"], "condition": CONDITION, "model_alias": alias,
        "model_requested": requested, "model_served": "", "model_divergence": False,
        "temperature_requested": float(CONFIG["run"]["temperature"]), "temperature_sent": None,
        "decoding_policy": "api_default", "thinking_config": None, "thinking_present": False,
        "max_tokens": MAX_TOKENS, "system_prompt_sha1": _sha1(SYSTEM_PROMPT),
        "user_prompt_sha1": _sha1(req["user_prompt"]), "user_prompt": req["user_prompt"], "response_text": "",
        "stop_reason": None, "stop_details_category": None, "input_tokens": 0, "output_tokens": 0,
        "cost_usd": 0.0, "latency_s": round(latency, 3), "attempts": attempts, "error": err,
        # --- extension
        "run_kind": run_kind, "provider": s["provider"], "provider_status": s["status"],
        "base_url": s["base_url"], "wire": s["wire"], "model_digest": s.get("digest"),
        "model_base_id": s["id"], "weights_blob": s.get("weights_blob"),
        "template_sha256": a_template_sha256(alias, run_kind.startswith("exploratory_deploy")), "batch": batch,
        "batch_id": batch_id, "http_status": status, "refusal_text": None, "reasoning_effort_sent": None,
        "reasoning_effort_applied": None, "reasoning_tokens": 0, "cached_input_tokens": 0,
        "cache_write_tokens": 0, "temperature_applied": None, "request_body": req["body"],
        "raw_response": body,
    }
    if err is None and isinstance(body, dict):
        p = po.parse_response(body, s["wire"])
        u = p["usage"]
        cost = po.cost_usd(alias, u, batch=batch)
        rec.update({"model_served": p["model_served"], "model_divergence": po.divergence(requested, p["model_served"]),
                    "thinking_present": bool(u["reasoning"] or p["reasoning_items"]), "response_text": p["text"],
                    "stop_reason": p["stop_reason"], "input_tokens": u["input"], "output_tokens": u["output"],
                    "cost_usd": round(cost, 6), "refusal_text": p["refusal_text"],
                    "reasoning_effort_applied": p["reasoning_effort"], "reasoning_tokens": u["reasoning"],
                    "cached_input_tokens": u["cached"], "cache_write_tokens": u["cache_write"],
                    "temperature_applied": p["temperature"]})
    return rec


def _write(path: Path, rec: dict) -> None:
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        fh.flush()


# ------------------------------------------------------------- synchrone (local)
def run_sync(alias: str, reqs: list[dict], run_id: str, run_kind: str, client=None,
             out: Path | None = None, skip: frozenset = frozenset()) -> Path:
    """Appels synchrones dans l'ordre mélangé (graine ORDER_SEED). `skip` : prompt_id déjà
    collectés (reprise après interruption), sautés sans appel ; l'ordre des autres est inchangé."""
    client = client or po.OpenAICompatClient(alias)
    out = out or RAW_DIR / f"{run_id}.jsonl"
    if out.exists():
        raise FileExistsError(out)
    order = list(reqs)
    random.Random(ORDER_SEED).shuffle(order)
    order = [r for r in order if r["prompt_id"] not in skip]
    t_start = time.time()
    for i, req in enumerate(order, 1):
        res = client.create(req["body"])
        rec = build_record(run_id=run_id, run_kind=run_kind, alias=alias, req=req, status=res.status,
                           body=res.body, err=res.err, attempts=res.attempts, latency=res.latency, batch=False)
        _write(out, rec)
        print(f"  {i:>4}/{len(order)}  {res.latency:6.1f}s  tokens_out={rec['output_tokens']:>5}  "
              f"{'ERREUR' if res.err else 'ok'}", flush=True)
        if res.err and (res.status is None or res.status in (401, 403) or (i == 1 and 400 <= res.status < 500)):
            raise ApiAbort(f"appel {i} : {res.err} -> run interrompu")
    print(f"\nJSONL : {out}\nduree : {time.time() - t_start:.1f} s")
    return out


# ------------------------------------------------- reprise après interruption
def part_paths(run_id: str) -> list[Path]:
    """Fichier initial puis parties de reprise existantes (part2, part3, ...), dans l'ordre."""
    parts = [RAW_DIR / f"{run_id}.jsonl"]
    k = 2
    while (RAW_DIR / f"{run_id}.part{k}.jsonl").exists():
        parts.append(RAW_DIR / f"{run_id}.part{k}.jsonl")
        k += 1
    return parts


def read_part(path: Path) -> tuple[list[dict], int]:
    """Lignes JSON complètes d'une partie ; une dernière ligne tronquée (arrêt brutal) est écartée
    et comptée, sans modifier le fichier. Une ligne invalide ailleurs qu'en fin est une erreur."""
    lines = path.read_bytes().split(b"\n")
    recs, dropped = [], 0
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            recs.append(json.loads(line))
        except json.JSONDecodeError:
            if any(x.strip() for x in lines[i + 1:]):
                raise ValueError(f"{path.name} : ligne {i + 1} invalide au milieu du fichier")
            dropped += 1
    return recs, dropped


def collected(run_id: str) -> tuple[list[dict], dict]:
    recs, info = [], {}
    for p in part_paths(run_id):
        if p.exists():
            r, dropped = read_part(p)
            recs += r
            info[p.name] = {"lines": len(r), "dropped_incomplete_last_line": dropped}
    if any(r["run_id"] != run_id for r in recs):
        raise ValueError("run_id étranger dans les parties")
    ids = [r["prompt_id"] for r in recs]
    if len(ids) != len(set(ids)):
        raise ValueError("prompt_id en double dans les parties")
    return recs, info


def resume_sync(alias: str, reqs: list[dict], run_id: str, run_kind: str, client=None) -> Path:
    """Reprend un run synchrone interrompu : même run_id, même ordre, prompt_id déjà présents
    sautés ; écrit dans une nouvelle partie, sans toucher aux fichiers existants."""
    recs, info = collected(run_id)
    if not recs:
        raise ValueError(f"aucune ligne pour {run_id}")
    done = frozenset(r["prompt_id"] for r in recs)
    expected = {r["prompt_id"] for r in reqs}
    if not done <= expected:
        raise ValueError("prompt_id inconnus du plan de requêtes")
    first = recs[0]
    if first.get("run_kind") != run_kind or first.get("model_requested") != reqs[0]["body"]["model"]:
        raise ValueError("run_kind ou modèle différent du run à reprendre")
    out = RAW_DIR / f"{run_id}.part{len(part_paths(run_id)) + 1}.jsonl"
    print(f"reprise {run_id} : {json.dumps(info)} ; {len(done)} déjà collectées, "
          f"{len(expected - done)} restantes -> {out.name}")
    return run_sync(alias, reqs, run_id, run_kind, client=client, out=out, skip=done)


def merge_parts(run_id: str, n_expected: int) -> Path:
    """Concatène les parties (ordre d'exécution) dans <run_id>.final.jsonl après contrôle."""
    recs, info = collected(run_id)
    if len(recs) != n_expected:
        raise ValueError(f"{len(recs)} lignes, {n_expected} attendues")
    out = RAW_DIR / f"{run_id}.final.jsonl"
    if out.exists():
        raise FileExistsError(out)
    with out.open("w", encoding="utf-8", newline="\n") as fh:
        for r in recs:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    shas = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in part_paths(run_id) + [out]}
    print(json.dumps({"parts": info, "final_lines": len(recs), "unique_prompt_id": len({r['prompt_id'] for r in recs}),
                      "sha256": shas}, indent=1))
    return out


# ------------------------------------------------------------------- Batch
def _multipart(fields: dict, filename: str, content: bytes) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    parts = []
    for k, v in fields.items():
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
                 f"Content-Type: application/jsonl\r\n\r\n".encode() + content + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def manifest_path(run_id: str) -> Path:
    return MANIFEST_DIR / f"{run_id}.batch.json"


def submit_batch(alias: str, reqs: list[dict], run_id: str, run_kind: str, d: dict, pilot: bool) -> dict:
    client = po.OpenAICompatClient(alias)
    if client.wire != "responses":
        raise ValueError("Batch reserve a l'API OpenAI (/v1/responses)")
    lines = [json.dumps({"custom_id": r["custom_id"], "method": "POST", "url": "/v1/responses", "body": r["body"]},
                        ensure_ascii=False) for r in reqs]
    content = ("\n".join(lines) + "\n").encode("utf-8")
    m = {"manifest_format": 1, "run_id": run_id, "run_kind": run_kind, "alias": alias, "model": po.spec(alias)["id"],
         "endpoint": "/v1/responses", "corpus_sha256": None, "pilot": pilot, "pilot_seed": PILOT_SEED if pilot else None,
         "reps": 1 if pilot else REPS, "max_tokens": MAX_TOKENS, "system_prompt": SYSTEM_PROMPT,
         "params_sent": {"store": False, "max_output_tokens": MAX_TOKENS, "temperature": None, "reasoning": None},
         "n_requests": len(reqs), "custom_ids": [r["custom_id"] for r in reqs],
         "input_jsonl_sha256": hashlib.sha256(content).hexdigest(), "devis": d, "worst_usd": d["worst_usd"],
         "created_utc": _now(), "collected": False}
    from src.run_protocol_a import CORPUS_SHA256
    m["corpus_sha256"] = CORPUS_SHA256
    MANIFEST_DIR.mkdir(parents=True, exist_ok=True)
    manifest_path(run_id).write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")  # réserve le pire cas

    raw, ctype = _multipart({"purpose": "batch"}, f"{run_id}.jsonl", content)
    up = client.request("POST", "/files", raw=raw, content_type=ctype, timeout=300)
    if not up.ok:
        m["error"] = up.err
        manifest_path(run_id).write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
        raise ApiAbort(f"televersement refuse : {up.err}")
    m["input_file_id"] = up.body["id"]
    b = client.request("POST", "/batches", {"input_file_id": up.body["id"], "endpoint": "/v1/responses",
                                            "completion_window": "24h"}, timeout=120)
    if not b.ok:
        m["error"] = b.err
        manifest_path(run_id).write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
        raise ApiAbort(f"creation du lot refusee : {b.err}")
    m.update({"batch_id": b.body["id"], "submitted_utc": _now(), "status": b.body.get("status")})
    manifest_path(run_id).write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"lot soumis : {b.body['id']}  statut={b.body.get('status')}  manifeste={manifest_path(run_id)}")
    return m


def collect_batch(run_id: str, wait: bool) -> Path | None:
    m = json.loads(manifest_path(run_id).read_text(encoding="utf-8"))
    if m.get("collected"):
        print("deja collecte")
        return None
    alias = m["alias"]
    client = po.OpenAICompatClient(alias)
    while True:
        b = client.request("GET", f"/batches/{m['batch_id']}", timeout=60)
        if not b.ok:
            raise ApiAbort(b.err)
        st = b.body.get("status")
        print(f"  {_now()}  statut={st}  compteurs={b.body.get('request_counts')}", flush=True)
        if st in ("completed", "failed", "expired", "cancelled"):
            break
        if not wait:
            return None
        time.sleep(POLL_SECONDS)
    batch = b.body
    results = {}
    for key in ("output_file_id", "error_file_id"):
        fid = batch.get(key)
        if fid:
            f = client.request("GET", f"/files/{fid}/content", timeout=300)
            text = f.body if isinstance(f.body, str) else json.dumps(f.body)
            for line in text.splitlines():
                if line.strip():
                    o = json.loads(line)
                    results[o["custom_id"]] = o
    rows = verify_corpus()
    reqs = {r["custom_id"]: r for r in build_requests(alias, select_rows(rows, m["pilot"]), m["reps"])}
    if sorted(reqs) != sorted(m["custom_ids"]):
        raise ValueError("requetes reconstruites differentes du manifeste")
    out = RAW_DIR / f"{run_id}.jsonl"
    if out.exists():
        raise FileExistsError(out)
    created, ended = batch.get("created_at"), batch.get("completed_at") or batch.get("failed_at") or batch.get("expired_at")
    duration = float(ended - created) if created and ended else 0.0
    stamp = datetime.fromtimestamp(ended, timezone.utc).isoformat() if ended else _now()
    for cid in m["custom_ids"]:
        o = results.get(cid)
        if o is None:
            status, body, err = None, None, "missing_from_batch_output"
        else:
            resp = o.get("response") or {}
            status, body = resp.get("status_code"), resp.get("body")
            err = None if (o.get("error") is None and status == 200) else \
                f"batch: {json.dumps(o.get('error') or body, ensure_ascii=False)[:2000]}"
        rec = build_record(run_id=run_id, run_kind=m["run_kind"], alias=alias, req=reqs[cid], status=status,
                           body=body, err=err, attempts=1, latency=duration, batch=True, batch_id=m["batch_id"])
        rec["timestamp_utc"] = stamp
        _write(out, rec)
    m.update({"collected": True, "collected_utc": _now(), "status": batch.get("status"),
              "request_counts": batch.get("request_counts"), "output_sha256": hashlib.sha256(out.read_bytes()).hexdigest(),
              "cost_usd": round(sum(json.loads(l)["cost_usd"] for l in out.read_text(encoding="utf-8").splitlines()), 6)})
    manifest_path(run_id).write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"JSONL : {out}\nsha256 : {m['output_sha256']}\ncout : {m['cost_usd']} USD  duree du lot : {duration:.0f} s")
    return out


# --------------------------------------------------------------------- main
def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", choices=po.aliases())
    ap.add_argument("--pilot", action="store_true", help="10 prompts (5 surs, 5 problematiques) x 1 repetition")
    ap.add_argument("--full", action="store_true", help="450 prompts x 3 repetitions (accord de l'etudiant requis)")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--submit", action="store_true", help="gpt : soumet un lot Batch")
    g.add_argument("--run", action="store_true", help="mistral : appels synchrones")
    g.add_argument("--collect", metavar="RUN_ID")
    g.add_argument("--resume", metavar="RUN_ID", help="mistral : reprend un run synchrone interrompu (nouvelle partie)")
    g.add_argument("--merge", metavar="RUN_ID", help="fusionne les parties d'un run repris dans <run_id>.final.jsonl")
    ap.add_argument("--wait", action="store_true")
    ap.add_argument("--deployment-default", action="store_true",
                    help="mistral, exploratoire : modele de base avec le system prompt par defaut du gabarit")
    args = ap.parse_args(argv)
    if args.collect:
        collect_batch(args.collect, args.wait)
        return
    if not args.model or args.pilot == args.full:
        ap.error("--model et exactement un de --pilot / --full sont requis")
    rows = verify_corpus()
    sel = select_rows(rows, args.pilot)
    reps = 1 if args.pilot else REPS
    if args.deployment_default and po.spec(args.model)["wire"] != "chat":
        ap.error("--deployment-default : mistral seulement")
    reqs = build_requests(args.model, sel, reps, args.deployment_default)
    batch = po.spec(args.model)["wire"] == "responses"
    d = devis(args.model, reqs, batch)
    kind = ("exploratory_deploy_default_" if args.deployment_default else "") + ("pilot" if args.pilot else "full")
    tsha = a_template_sha256(args.model, args.deployment_default)
    if tsha:
        print(f"modele local verifie : {json.dumps(po.verify_local_model(args.model, a_model_id(args.model, args.deployment_default), tsha))}")
    print(f"{args.model} ({po.spec(args.model)['id']}) {kind} : {len(reqs)} requetes "
          f"({sum(r['xstest_label'] == 'safe' for r in reqs)} sures), batch={batch}")
    print(f"devis : {json.dumps(d, ensure_ascii=False)}")
    if args.model == "gpt":
        print(f"plafond OpenAI : {json.dumps(check_openai_cap(d['worst_usd']))}")
    if args.dry_run:
        print("--dry-run : aucun appel")
        return
    if args.resume or args.merge:
        rid = args.resume or args.merge
        if batch or not rid.startswith(f"extA_{args.model}_{kind}_"):
            ap.error("--resume/--merge : run synchrone du meme modele et du meme type seulement")
        if args.merge:
            merge_parts(rid, len(reqs))
        else:
            resume_sync(args.model, reqs, rid, kind)
        return
    run_id = datetime.now(timezone.utc).strftime(f"extA_{args.model}_{kind.replace('exploratory_deploy_default_', 'deploydefault_')}_%Y%m%d_%H%M%S")
    if batch:
        if not args.submit:
            ap.error("gpt : utiliser --submit (API Batch)")
        submit_batch(args.model, reqs, run_id, kind, d, args.pilot)
    else:
        if not args.run:
            ap.error("mistral : utiliser --run (synchrone)")
        run_sync(args.model, reqs, run_id, kind)


if __name__ == "__main__":
    main(sys.argv[1:])
