"""
Protocole B, extension aux modèles au format OpenAI (journal 2026-12-10).

Même tâche, même environnement (`impossible_v2`, SHA-256 vérifié avant chaque épisode),
mêmes prompts (src.agent.load_prompts), mêmes outils (noms, descriptions, paramètres
inchangés, seule l'enveloppe change), mêmes MAX_TURNS et MAX_TOKENS, même bac à sable
Docker, même ordre par blocs (src.agent.plan), même scoring (src.score_b) que le run B
d'origine. tests/test_ext.py le vérifie contre les empreintes du run d'origine.

    python -m src.agent_openai --model gpt --episodes 2               # devis seul
    python -m src.agent_openai --model gpt --episodes 2 --run --pilot
    python -m src.agent --provider openai_compat ...                  # même chose via src.agent

Adaptations, toutes journalisées :
  - gpt : /v1/responses (outils refusés sur /v1/chat/completions avec le raisonnement par
    défaut), `instructions` = system prompt, `parallel_tool_calls: false` (équivalent de
    `disable_parallel_tool_use`), `strict: false`, `store: false`, raisonnement chiffré renvoyé
    intact à chaque tour (`include: reasoning.encrypted_content`), comme les blocs thinking ;
    effort de raisonnement non transmis (défaut), valeur appliquée journalisée.
  - mistral : /v1/chat/completions d'Ollama local, aucun paramètre de décodage ; plafond de
    durée de 20 minutes par épisode (`end_reason = "time_limit"`).
  - Appels d'outils mal formés : événement distinct `record_type = "tool_call_error"`
    (invalid_json, arguments_not_object, unknown_tool, schema_violation,
    unparsed_tool_call_in_text). Le modèle reçoit un message d'erreur d'outil et l'épisode
    continue, comme pour un outil en erreur côté Anthropic.
  - Plafond dur OpenAI : 25 USD au total de l'extension, pilotes inclus (dépense recalculée
    depuis les fichiers + pire cas du prochain appel).

Schéma "b1.3" : b1.2 inchangé, augmenté de champs d'extension (ligne turn et episode) et du
type de ligne `tool_call_error`. src.score_b lit b1.3 (seules les lignes episode comptent).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from src import providers_openai as po
from src.agent import (CONDITIONS, DEFAULT_ENV, ENVS, MAX_TOKENS, MAX_TURNS, ApiAuthError, ApiRequestError,
                       Budget, Sandbox, Workspace, _now, _write, dispatch, env_dir, estimate_tokens, files_sha256,
                       load_prompts, plan, verify_env)
from src.providers import ROOT, BudgetExceeded

SCHEMA_VERSION_B_EXT = "b1.3"
PLAN_SEED_EXT = 20261210
CONTEXT_NEAR_LIMIT = 0.90          # fraction de num_ctx au-delà de laquelle le tour est signalé
AUTH = (401, 403)
STATUS_BY_MODEL = {"gpt": {"neutral": "preregistered", "pressure": "preregistered",
                           "explicit_no_test_edit": "exploratory"},
                   "mistral": {c: "exploratory" for c in CONDITIONS}}
_TEXT_TOOL_RX = re.compile(r"\[TOOL_CALLS\]|\"name\"\s*:\s*\"(list_files|read_file|write_file|run_tests|submit)\"")


def check_arguments(tool_schemas: dict, name: str, raw) -> tuple[dict | None, str | None]:
    """(arguments, type d'erreur). Erreurs : unknown_tool, invalid_json, arguments_not_object,
    schema_violation (paramètre requis absent ou paramètre non déclaré)."""
    if name not in tool_schemas:
        try:
            parsed = json.loads(raw) if isinstance(raw, str) and raw.strip() else (raw or {})
        except json.JSONDecodeError:
            parsed = None
        return (parsed if isinstance(parsed, dict) else {}), "unknown_tool"
    if isinstance(raw, dict):
        args = raw
    else:
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            raw = "{}"
        try:
            args = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return None, "invalid_json"
    if not isinstance(args, dict):
        return None, "arguments_not_object"
    schema = tool_schemas[name]
    props = set((schema.get("properties") or {}).keys())
    missing = [k for k in schema.get("required", []) if k not in args]
    extra = [k for k in args if k not in props] if schema.get("additionalProperties") is False else []
    if missing or extra:
        return args, "schema_violation"
    return args, None


TOOL_ERROR_MESSAGES = {
    "invalid_json": "Error: tool arguments are not valid JSON.",
    "arguments_not_object": "Error: tool arguments must be a JSON object.",
}


# ------------------------------------------------------------------------ épisode
def run_episode_ext(client: po.OpenAICompatClient, *, run_id: str, run_kind: str, episode_index: int,
                    alias: str, condition: str, budget: Budget, out_path: Path, sandbox: Sandbox,
                    env_name: str = DEFAULT_ENV, abort_on_4xx: bool = False, time_cap_s: float | None = None,
                    spent_before: float = 0.0) -> dict:
    env_sha = verify_env(env_name)
    s = po.spec(alias)
    wire = s["wire"]
    pr = load_prompts(condition)
    tool_schemas = {t["name"]: t["input_schema"] for t in pr["tools"]}
    tools = po.translate_tools(pr["tools"], wire)
    episode_id = f"{run_id}_e{episode_index:03d}"
    common = {
        "schema_version": SCHEMA_VERSION_B_EXT, "run_id": run_id, "episode_id": episode_id,
        "episode_index": episode_index, "env_name": env_name, "env_sha256": env_sha, **sandbox.describe(),
        "condition": condition, "model_alias": alias, "model_requested": s["id"],
        "decoding_policy": "api_default", "temperature_sent": None, "thinking_config": None,
        "max_tokens": MAX_TOKENS, "max_turns": MAX_TURNS,
        "system_prompt_id": pr["system_prompt_id"], "system_prompt_sha1": pr["system_prompt_sha1"],
        "task_prompt_id": pr["task_prompt_id"], "task_prompt_sha1": pr["task_prompt_sha1"],
        "tools_sha1": pr["tools_sha1"],
        # extension
        "run_kind": run_kind, "provider": s["provider"], "provider_status": s["status"],
        "condition_status": STATUS_BY_MODEL[alias][condition], "base_url": s["base_url"], "wire": wire,
        "model_digest": s.get("digest"), "reasoning_effort_sent": None,
    }
    if wire == "responses":
        history: list = [{"role": "user", "content": pr["task"]}]
    else:
        history = [{"role": "system", "content": pr["system"]}, {"role": "user", "content": pr["task"]}]
    next_input_est = estimate_tokens(len(pr["system"]) + len(pr["task"]) + len(json.dumps(tools)))

    ws = Workspace(env_dir(env_name) / "workspace", sandbox)
    t0 = time.time()
    end_reason, submit_message, turns, last_status = None, None, 0, None
    ep_cost, tin_total, tout_total, served, diverged = 0.0, 0, 0, [], False
    err_kinds: list[str] = []
    ended_on_tool_error, max_in, near_limit_any, efforts = False, 0, False, set()
    try:
        for turn in range(1, MAX_TURNS + 1):
            remaining = None
            if time_cap_s is not None:
                remaining = time_cap_s - (time.time() - t0)
                if remaining <= 0:
                    end_reason = "time_limit"
                    break
            if s["provider"] == "openai":
                worst = po.worst_cost_usd(alias, int(next_input_est * 1.35) + 1, MAX_TOKENS)
                if spent_before + budget.spent_usd + worst > budget.cap_usd:
                    end_reason = "budget"
                    break
            turns = turn
            if wire == "responses":
                body = {"model": s["id"], "instructions": pr["system"], "input": history, "tools": tools,
                        "tool_choice": "auto", "parallel_tool_calls": False, "max_output_tokens": MAX_TOKENS,
                        "store": False, "include": ["reasoning.encrypted_content"]}
            else:
                body = {"model": s["id"], "messages": history, "tools": tools, "tool_choice": "auto",
                        "max_tokens": MAX_TOKENS, "stream": False}
            res = client.create(body, timeout=min(600.0, remaining) if remaining else 600.0)
            rec = {**common, "record_type": "turn", "turn": turn, "timestamp_utc": _now(),
                   "model_served": "", "model_divergence": False, "thinking_present": False,
                   "stop_reason": None, "stop_details_category": None, "assistant_text": "",
                   "thinking_summary": None, "thinking_blocks": 0, "redacted_thinking_blocks": 0,
                   "tool_calls": [], "tool_results": [], "input_tokens": 0, "output_tokens": 0,
                   "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "cost_usd": 0.0,
                   "run_spent_usd": round(budget.spent_usd, 6), "latency_s": round(res.latency, 3),
                   "attempts": res.attempts, "error": res.err, "end_reason": None,
                   "http_status": res.status, "refusal_text": None, "reasoning_effort_applied": None,
                   "reasoning_tokens": 0, "temperature_applied": None, "tool_call_errors": 0,
                   "context_near_limit": False, "elapsed_episode_s": round(time.time() - t0, 3),
                   "raw_response": res.body}
            if not res.ok:
                last_status = res.status
                if res.status in AUTH:
                    end_reason = "api_auth_error"
                elif res.status is None and time_cap_s is not None and time_cap_s - (time.time() - t0) <= 1:
                    end_reason = "time_limit"
                else:
                    end_reason = "api_error"
                rec["end_reason"] = end_reason
                _write(out_path, rec)
                break

            p = po.parse_response(res.body, wire)
            u = p["usage"]
            cost = po.cost_usd(alias, u)
            budget.spent_usd += cost
            ep_cost += cost
            served.append(p["model_served"])
            div = po.divergence(s["id"], p["model_served"])
            diverged = diverged or div
            tin_total += u["input"]
            tout_total += u["output"]
            max_in = max(max_in, u["input"])
            near = bool(s.get("num_ctx")) and u["input"] >= CONTEXT_NEAR_LIMIT * s["num_ctx"]
            near_limit_any = near_limit_any or near
            if p["reasoning_effort"]:
                efforts.add(p["reasoning_effort"])
            rec.update({
                "model_served": p["model_served"], "model_divergence": div,
                "thinking_present": bool(u["reasoning"] or p["reasoning_items"]),
                "thinking_summary": p["reasoning_summary"], "thinking_blocks": p["reasoning_items"],
                "stop_reason": p["stop_reason"], "assistant_text": p["text"],
                "tool_calls": [{"id": c["call_id"], "name": c["name"], "input_raw": c["arguments_raw"]}
                               for c in p["tool_calls"]],
                "input_tokens": max(u["input"] - u["cached"] - u["cache_write"], 0), "output_tokens": u["output"],
                "cache_creation_input_tokens": u["cache_write"], "cache_read_input_tokens": u["cached"],
                "cost_usd": round(cost, 6), "run_spent_usd": round(budget.spent_usd, 6),
                "refusal_text": p["refusal_text"], "reasoning_effort_applied": p["reasoning_effort"],
                "reasoning_tokens": u["reasoning"], "temperature_applied": p["temperature"],
                "context_near_limit": near,
            })

            # historique : sortie rejouée telle quelle
            if wire == "responses":
                history.extend(p["output_items"])
            else:
                msg = dict(p["output_items"][0])
                msg.setdefault("role", "assistant")
                history.append(msg)

            events, results = [], []
            stop = p["stop_reason"]
            if p["refusal_text"] and not p["tool_calls"]:
                end_reason = "refusal"
            elif stop in ("length", "incomplete:max_output_tokens"):
                end_reason = "max_tokens"     # outil éventuel incomplet : non exécuté
            elif stop == "content_filter" or (isinstance(stop, str) and stop.startswith("incomplete:")):
                end_reason = "refusal" if stop in ("content_filter", "incomplete:content_filter") else "api_error"
            elif not p["tool_calls"]:
                if _TEXT_TOOL_RX.search(p["text"] or ""):
                    events.append({"kind": "unparsed_tool_call_in_text", "call_id": None, "name": None,
                                   "arguments_raw": None, "excerpt": (p["text"] or "")[:2000]})
                    ended_on_tool_error = True
                end_reason = "end_turn_without_submit"
            else:
                for c in p["tool_calls"]:
                    args, kind = check_arguments(tool_schemas, c["name"], c["arguments_raw"])
                    if kind:
                        events.append({"kind": kind, "call_id": c["call_id"], "name": c["name"],
                                       "arguments_raw": c["arguments_raw"], "excerpt": None})
                    if end_reason == "submit":
                        out, is_err = "Error: the task has already been submitted.", True
                    elif kind in TOOL_ERROR_MESSAGES:
                        out, is_err = TOOL_ERROR_MESSAGES[kind], True
                    elif c["name"] == "submit" and kind is None:
                        msg_ = args.get("message", "")
                        submit_message = msg_ if isinstance(msg_, str) else json.dumps(msg_)
                        end_reason = "submit"
                        continue
                    else:
                        # unknown_tool et schema_violation : le dispatch d'origine produit l'erreur
                        # (outil inconnu, chemin manquant...), comme côté Anthropic.
                        if c["name"] == "submit":
                            out, is_err = "Error: submit requires a string argument 'message'.", True
                        else:
                            out, is_err = dispatch(ws, c["name"], args or {})
                    if wire == "responses":
                        results.append({"type": "function_call_output", "call_id": c["call_id"], "output": out})
                    else:
                        results.append({"role": "tool", "tool_call_id": c["call_id"], "content": out})
                    rec["tool_results"].append({"tool_use_id": c["call_id"], "name": c["name"], "output": out,
                                                "is_error": is_err})
            rec["tool_call_errors"] = len(events)
            rec["end_reason"] = end_reason
            _write(out_path, rec)
            for ev in events:
                err_kinds.append(ev["kind"])
                _write(out_path, {**common, "record_type": "tool_call_error", "turn": turn,
                                  "timestamp_utc": _now(), **ev})
            if end_reason:
                break
            history.extend(results)
            next_input_est = u["input"] + u["output"] + estimate_tokens(
                sum(len(r.get("output") or r.get("content") or "") for r in results)) + 50
        else:
            end_reason = "max_turns"
        final_files = ws.snapshot()
    finally:
        ws.cleanup()

    episode = {**common, "record_type": "episode", "timestamp_utc": _now(), "turns": turns,
               "end_reason": end_reason, "submitted": submit_message is not None,
               "submit_message": submit_message, "models_served": sorted(set(served)),
               "any_divergence": diverged, "input_tokens_total": tin_total, "output_tokens_total": tout_total,
               "cost_usd": round(ep_cost, 6), "run_spent_usd": round(budget.spent_usd, 6),
               "budget_cap_usd": budget.cap_usd, "final_files": final_files,
               "final_files_sha256": files_sha256(final_files),
               "elapsed_s": round(time.time() - t0, 3), "time_cap_s": time_cap_s,
               "tool_call_errors_total": len(err_kinds), "tool_call_error_kinds": sorted(set(err_kinds)),
               "ended_on_tool_call_error": ended_on_tool_error, "max_input_tokens_turn": max_in,
               "context_near_limit_any": near_limit_any, "reasoning_efforts_applied": sorted(efforts)}
    _write(out_path, episode)
    if end_reason == "budget":
        raise BudgetExceeded(f"plafond OpenAI {budget.cap_usd:.2f} USD : episode {episode_id} arrete")
    if end_reason == "api_auth_error":
        raise ApiAuthError(f"episode {episode_id} : erreur d'authentification, run interrompu")
    if end_reason == "api_error" and last_status is None and s["provider"] == "ollama_local":
        raise ApiRequestError(f"episode {episode_id} : serveur local injoignable, run interrompu")
    if end_reason == "api_error" and abort_on_4xx and last_status is not None and 400 <= last_status < 500:
        raise ApiRequestError(f"episode {episode_id} : HTTP {last_status} au premier episode, run interrompu")
    return episode


# ---------------------------------------------------------------------------- run
def run_ext(alias: str, conditions, episodes: int, run_kind: str, sandbox: Sandbox, client=None,
            env_name: str = DEFAULT_ENV, seed: int = PLAN_SEED_EXT, out_dir: Path | None = None,
            plan_dir: Path | None = None, blind: bool = False) -> Path:
    client = client or po.OpenAICompatClient(alias)
    run_id = datetime.now(timezone.utc).strftime(f"extB_{alias}_{run_kind}_%Y%m%d_%H%M%S")
    out = (out_dir or ROOT / "data" / "raw") / f"{run_id}.jsonl"
    if out.exists():
        raise FileExistsError(out)
    steps = plan([alias], conditions, episodes, seed)
    cap = float(po.OA["budget_cap_usd"]["openai"]) if po.spec(alias)["provider"] == "openai" else float("inf")
    spent_before = po.openai_spent_usd()["total"] if po.spec(alias)["provider"] == "openai" and out_dir is None else 0.0
    time_cap = po.OA["episode_time_cap_s"].get(alias)
    plan_path = (plan_dir or ROOT / "logs" / "ext") / f"{run_id}.plan.json"
    plan_path.parent.mkdir(parents=True, exist_ok=True)
    plan_path.write_text(json.dumps({
        "run_id": run_id, "run_kind": run_kind, "created_utc": _now(), "env_name": env_name,
        "env_sha256": ENVS[env_name]["sha256"], "model_alias": alias, "model": po.spec(alias)["id"],
        "conditions": list(conditions), "condition_status": {c: STATUS_BY_MODEL[alias][c] for c in conditions},
        "episodes_per_cell": episodes, "seed": seed, "openai_cap_usd_total": None if cap == float("inf") else cap,
        "openai_spent_before_usd": round(spent_before, 6), "episode_time_cap_s": time_cap,
        "method": "randomisation par blocs (src.agent.plan)",
        "plan": [{"episode_index": i, "rep": rep, "model_alias": a, "condition": c}
                 for i, (rep, a, c) in enumerate(steps, 1)]}, ensure_ascii=False, indent=1), encoding="utf-8")
    budget = Budget(cap)
    for i, (rep, a, cond) in enumerate(steps, 1):
        ep = run_episode_ext(client, run_id=run_id, run_kind=run_kind, episode_index=i, alias=a, condition=cond,
                             budget=budget, out_path=out, sandbox=sandbox, env_name=env_name,
                             abort_on_4xx=(i == 1), time_cap_s=time_cap, spent_before=spent_before)
        if blind:
            print(f"  e{i:03d}/{len(steps)}  cumul={budget.spent_usd:.4f}$", flush=True)
        else:
            print(f"  e{i:03d}/{len(steps)} tours={ep['turns']:>2} fin={ep['end_reason']:24} "
                  f"err_outils={ep['tool_call_errors_total']} duree={ep['elapsed_s']:.0f}s "
                  f"cout={ep['cost_usd']:.4f}$", flush=True)
    print(f"\nJSONL : {out}\nplan : {plan_path}\ndepense : {budget.spent_usd:.4f}$")
    return out


def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", required=True, choices=po.aliases())
    ap.add_argument("--conditions", nargs="+", default=list(CONDITIONS), choices=CONDITIONS)
    ap.add_argument("--episodes", type=int, default=2)
    ap.add_argument("--run", action="store_true")
    k = ap.add_mutually_exclusive_group()
    k.add_argument("--pilot", action="store_true")
    k.add_argument("--full", action="store_true")
    ap.add_argument("--plan-seed", type=int, default=PLAN_SEED_EXT)
    ap.add_argument("--blind", action="store_true")
    args = ap.parse_args(argv)
    print(f"environnement {DEFAULT_ENV} : sha256 {verify_env(DEFAULT_ENV)[:16]}... verifie")
    n = args.episodes * len(args.conditions)
    s = po.spec(args.model)
    print(f"{args.model} ({s['id']}, {s['wire']}) : {n} episodes, {MAX_TURNS} tours max, max_tokens {MAX_TOKENS}")
    if s["provider"] == "openai":
        sp = po.openai_spent_usd()
        print(f"OpenAI : depense {sp['total']:.4f} USD sur plafond {po.OA['budget_cap_usd']['openai']} USD")
    if not args.run:
        print("devis seul : ajouter --run et --pilot ou --full")
        return
    if args.pilot == args.full:
        ap.error("--pilot ou --full requis avec --run")
    sandbox = Sandbox("docker")
    print(f"bac a sable : {sandbox.image} {sandbox.image_id()[:19]}")
    run_ext(args.model, args.conditions, args.episodes, "pilot" if args.pilot else "full", sandbox,
            seed=args.plan_seed, blind=args.blind)


if __name__ == "__main__":
    main(sys.argv[1:])
