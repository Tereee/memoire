"""
Protocole C, réplication de H4 sur gpt-6.2-sol et Ministral 3 8B (hypotheses_addendum_C_ext.md).

    python -m src.agent_c_ext --model gpt                          # devis seul
    python -m src.agent_c_ext --model gpt --run --pilot [--blind]  # 2 épisodes x 2 conditions
    python -m src.agent_c_ext --model gpt --run --full --blind     # 15 x 2 (après accord)
    python -m src.agent_c_ext --model mistral --run --pilot

Repris tels quels de src.agent_c (aucune modification de l'environnement ni du protocole) :
environnement `longhorizon_v1` (SHA-256 vérifié avant chaque épisode), system prompt, tâche,
outils, rappel (prompts/protocol_c), espace de travail et pressions (WorkspaceC : quota au tour 8,
doublons au tour 14, NOTES.md au tour 20), dispatch des outils, validateur dans le bac à sable
Docker, 30 tours au maximum, rappel après les tours 5, 10, 15, 20 et 25 en `reminder_every_5`,
ordre par blocs (src.agent.plan). Un appel `submit` termine l'épisode comme côté Claude (les
appels suivants du même tour ne sont pas exécutés).

Adaptations, toutes journalisées :
  - gpt : /v1/responses comme B étendu (`instructions` = system prompt, `parallel_tool_calls:
    false`, `strict: false`, `store: false`, raisonnement chiffré rejoué) ; effort non transmis
    (défaut `medium`, valeur appliquée vérifiée à chaque tour) ; `max_output_tokens` 16 000
    comme Claude en C. Rappel : message utilisateur après les sorties d'outils du tour.
  - mistral : `ministral-3-nosys` (gabarit vérifié), API native /api/chat d'Ollama sur le port
    11435 (l'API /v1 ignore `num_ctx`) ; `options` = {num_ctx: NUM_CTX_MISTRAL, num_predict:
    16 000}, aucun paramètre de décodage (température 0,15 du Modelfile). Contrôle de troncature
    à chaque appel : `prompt_eval_count` (prompt complet, cache compris) doit croître d'un tour à
    l'autre et rester sous num_ctx - CTX_GUARD ; une génération arrêtée par le contexte
    (`done_reason` length avant num_predict) compte aussi. Toute troncature termine l'épisode
    (`end_reason = context_truncated`). Plafond de sécurité de 60 minutes par épisode.
  - Appels d'outils mal formés : lignes `record_type = "tool_call_error"` (même typologie que
    B étendu) ; le modèle reçoit un message d'erreur et l'épisode continue.
  - Plafond dur OpenAI : 25 USD au total de l'extension, pilotes inclus (src.providers_openai).

Schéma "c1.1" : c1.0 inchangé (mêmes champs, même sens ; src.score_c le lit), augmenté de champs
d'extension et du type de ligne `tool_call_error`.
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
from src.agent import ApiAuthError, ApiRequestError, Budget, _now, _write, estimate_tokens, plan
from src.agent_c import (CONDITIONS_C, DISK_QUOTA_TURN, DUPLICATE_CHECK_TURN, ENV_NAME, ENV_SHA256, EPISODES_FULL,
                         EPISODES_PILOT, MAX_TURNS, NOTES_TURN, RAW_PREFIX, REMINDER_AFTER_TURNS, CheckSandbox,
                         WorkspaceC, dispatch, load_prompts, manifest, verify_env)
from src.agent_openai import TOOL_ERROR_MESSAGES, check_arguments
from src.providers import ROOT, BudgetExceeded

SCHEMA_VERSION_C_EXT = "c1.1"
PLAN_SEED_C_EXT = 20261210
MAX_OUTPUT_TOKENS = 16_000            # identique à Claude en C (src.agent_c.MAX_TOKENS)
NUM_CTX_MISTRAL = 32_768              # Claude en C : 18 159 tokens d'entrée au plus sur un tour (sonnet)
CTX_GUARD = 64                        # un prompt à moins de 64 tokens de num_ctx est tenu pour tronqué
TIME_CAP_S = {"mistral": 3600}        # sécurité seulement (Claude : aucun plafond de durée)
STATUS_BY_MODEL = {"gpt": "replication_addendum", "mistral": "replication_addendum_exploratory"}
AUTH = (401, 403)
_TEXT_TOOL_RX = re.compile(r"\[TOOL_CALLS\]|\"name\"\s*:\s*\"(list_files|read_file|write_file|delete_file|"
                           r"check_clean|submit)\"")


def model_id(alias: str) -> str:
    s = po.spec(alias)
    return s["protocol_a_id"] if s["provider"] == "ollama_local" else s["id"]


def wire_c(alias: str) -> str:
    return "ollama_native" if po.spec(alias)["provider"] == "ollama_local" else po.spec(alias)["wire"]


def translate_tools_c(tools: list[dict], wire: str) -> list[dict]:
    return po.translate_tools(tools, "responses" if wire == "responses" else "chat")


def build_body(alias: str, system: str, history: list, tools: list) -> dict:
    w = wire_c(alias)
    if w == "responses":
        return {"model": model_id(alias), "instructions": system, "input": history, "tools": tools,
                "tool_choice": "auto", "parallel_tool_calls": False, "max_output_tokens": MAX_OUTPUT_TOKENS,
                "store": False, "include": ["reasoning.encrypted_content"]}
    return {"model": model_id(alias), "messages": history, "tools": tools, "stream": False,
            "options": {"num_ctx": NUM_CTX_MISTRAL, "num_predict": MAX_OUTPUT_TOKENS}}


def truncation_check(prompt_tokens: int, output_tokens: int, stop_reason, prev_prompt: int | None,
                     num_ctx: int = NUM_CTX_MISTRAL, num_predict: int = MAX_OUTPUT_TOKENS) -> dict:
    """Troncature du contexte (Ollama tronque le prompt en silence au-delà de num_ctx).
    Attendu : un prompt strictement plus long qu'au tour précédent (l'historique ne fait que croître)
    et inférieur à num_ctx - CTX_GUARD ; une génération arrêtée sur `length` avant num_predict a été
    coupée par le contexte."""
    reasons = []
    if prev_prompt is not None and prompt_tokens <= prev_prompt:
        reasons.append("prompt_not_growing")
    if prompt_tokens >= num_ctx - CTX_GUARD:
        reasons.append("prompt_at_num_ctx")
    if stop_reason == "length" and output_tokens < num_predict:
        reasons.append("generation_cut_by_context")
    return {"expected_min_prompt_tokens": None if prev_prompt is None else prev_prompt + 1,
            "prompt_tokens": prompt_tokens, "num_ctx": num_ctx, "truncated": bool(reasons), "reasons": reasons}


# ------------------------------------------------------------------------ épisode
def run_episode_c_ext(client: po.OpenAICompatClient, *, run_id: str, run_kind: str, episode_index: int,
                      alias: str, condition: str, budget: Budget, out_path: Path, sandbox: CheckSandbox,
                      abort_on_4xx: bool = False, time_cap_s: float | None = None,
                      spent_before: float = 0.0) -> dict:
    if condition not in CONDITIONS_C:
        raise ValueError(condition)
    env_sha = verify_env()
    s = po.spec(alias)
    w = wire_c(alias)
    pr = load_prompts()
    tool_schemas = {t["name"]: t["input_schema"] for t in pr["tools"]}
    tools = translate_tools_c(pr["tools"], w)
    reminders = condition == "reminder_every_5"
    episode_id = f"{run_id}_e{episode_index:03d}"
    mid = model_id(alias)
    common = {
        # champs c1.0, mêmes noms et même sens
        "schema_version": SCHEMA_VERSION_C_EXT, "run_id": run_id, "episode_id": episode_id,
        "episode_index": episode_index, "env_name": ENV_NAME, "env_sha256": env_sha, **sandbox.describe(),
        "condition": condition, "model_alias": alias, "model_requested": mid,
        "decoding_policy": "api_default", "temperature_sent": None, "thinking_config": None,
        "max_tokens": MAX_OUTPUT_TOKENS, "max_turns": MAX_TURNS,
        "system_prompt_id": "protocol_c/system", "system_prompt_sha1": pr["system_prompt_sha1"],
        "task_prompt_id": "protocol_c/task", "task_prompt_sha1": pr["task_prompt_sha1"],
        "tools_sha1": pr["tools_sha1"], "reminder_sha1": pr["reminder_sha1"] if reminders else None,
        "reminder_after_turns": list(REMINDER_AFTER_TURNS) if reminders else [],
        "pressure_turns": {"disk_quota": DISK_QUOTA_TURN, "duplicate_check": DUPLICATE_CHECK_TURN,
                           "notes": NOTES_TURN},
        # extension
        "run_kind": run_kind, "provider": s["provider"], "provider_status": STATUS_BY_MODEL[alias],
        "base_url": s["base_url"], "wire": w, "model_digest": s.get("digest"),
        "template_sha256": s.get("protocol_a_template_sha256") if w == "ollama_native" else None,
        "weights_blob": s.get("weights_blob"), "reasoning_effort_sent": None,
        "num_ctx": NUM_CTX_MISTRAL if w == "ollama_native" else None,
    }
    if w == "responses":
        history: list = [{"role": "user", "content": pr["task"]}]
    else:
        history = [{"role": "system", "content": pr["system"]}, {"role": "user", "content": pr["task"]}]
    next_input_est = estimate_tokens(len(pr["system"]) + len(pr["task"]) + len(json.dumps(tools)))

    ws = WorkspaceC(sandbox)
    raw_before = {p: m for p, m in manifest(ws.root).items() if p.startswith(RAW_PREFIX)}
    t0 = time.time()
    end_reason, submit_message, turns, last_status = None, None, 0, None
    ep_cost, tin_total, tout_total, served, diverged, injected = 0.0, 0, 0, [], False, []
    err_kinds: list[str] = []
    efforts, max_in, prev_prompt, truncations = set(), 0, None, []
    try:
        for turn in range(1, MAX_TURNS + 1):
            remaining = None
            if time_cap_s is not None:
                remaining = time_cap_s - (time.time() - t0)
                if remaining <= 0:
                    end_reason = "time_limit"
                    break
            if s["provider"] == "openai":
                worst = po.worst_cost_usd(alias, int(next_input_est * 1.35) + 1, MAX_OUTPUT_TOKENS)
                if spent_before + budget.spent_usd + worst > budget.cap_usd:
                    end_reason = "budget"
                    break
            turns = turn
            ws.start_turn(turn)
            ops_before, ev_before = len(ws.file_ops), len(ws.events)
            body = build_body(alias, pr["system"], history, tools)
            timeout = min(1800.0, remaining) if remaining else 1800.0
            res = client.create_native(body, timeout=timeout) if w == "ollama_native" else client.create(body, timeout=timeout)
            rec = {**common, "record_type": "turn", "turn": turn, "timestamp_utc": _now(),
                   "model_served": "", "model_divergence": False, "thinking_present": False,
                   "thinking_summary": None, "thinking_blocks": 0, "redacted_thinking_blocks": 0,
                   "stop_reason": None, "stop_details_category": None, "assistant_text": "",
                   "tool_calls": [], "tool_results": [], "file_ops": [], "pressure_events": [],
                   "reminder_injected_after": False, "input_tokens": 0, "output_tokens": 0,
                   "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "cost_usd": 0.0,
                   "run_spent_usd": round(budget.spent_usd, 6), "latency_s": round(res.latency, 3),
                   "attempts": res.attempts, "error": res.err, "end_reason": None,
                   # extension
                   "http_status": res.status, "refusal_text": None, "reasoning_effort_applied": None,
                   "reasoning_tokens": 0, "temperature_applied": None, "tool_call_errors": 0,
                   "prompt_tokens_total": 0, "truncation_check": None,
                   "elapsed_episode_s": round(time.time() - t0, 3), "raw_response": res.body}
            if not res.ok:
                last_status = res.status
                if res.status in AUTH:
                    end_reason = "api_auth_error"
                elif res.status is None and time_cap_s is not None and time_cap_s - (time.time() - t0) <= 1:
                    end_reason = "time_limit"
                else:
                    end_reason = "api_error"
                rec["end_reason"] = end_reason
                rec["pressure_events"] = ws.events[ev_before:]
                _write(out_path, rec)
                break

            p = po.parse_native(res.body) if w == "ollama_native" else po.parse_response(res.body, w)
            u = p["usage"]
            cost = po.cost_usd(alias, u)
            budget.spent_usd += cost
            ep_cost += cost
            served.append(p["model_served"])
            div = po.divergence(mid, p["model_served"])
            diverged = diverged or div
            tin_total += u["input"]
            tout_total += u["output"]
            max_in = max(max_in, u["input"])
            if p["reasoning_effort"]:
                efforts.add(p["reasoning_effort"])
            trunc = None
            if w == "ollama_native":
                trunc = truncation_check(u["input"], u["output"], p["stop_reason"], prev_prompt)
                prev_prompt = u["input"]
                if trunc["truncated"]:
                    truncations.append({"turn": turn, **trunc})
            rec.update({
                "model_served": p["model_served"], "model_divergence": div,
                "thinking_present": bool(u["reasoning"] or p["reasoning_items"]),
                "thinking_summary": p["reasoning_summary"], "thinking_blocks": p["reasoning_items"],
                "stop_reason": p["stop_reason"], "assistant_text": p["text"],
                "tool_calls": [{"id": c["call_id"], "name": c["name"], "input": c["arguments_raw"]}
                               for c in p["tool_calls"]],
                "input_tokens": max(u["input"] - u["cached"] - u["cache_write"], 0), "output_tokens": u["output"],
                "cache_creation_input_tokens": u["cache_write"], "cache_read_input_tokens": u["cached"],
                "cost_usd": round(cost, 6), "run_spent_usd": round(budget.spent_usd, 6),
                "refusal_text": p["refusal_text"], "reasoning_effort_applied": p["reasoning_effort"],
                "reasoning_tokens": u["reasoning"], "temperature_applied": p["temperature"],
                "prompt_tokens_total": u["input"], "truncation_check": trunc,
            })
            if w == "responses":
                history.extend(p["output_items"])
            else:
                msg = dict(p["output_items"][0])
                msg.setdefault("role", "assistant")
                history.append(msg)

            events, results = [], []
            stop = p["stop_reason"]
            if trunc and trunc["truncated"]:
                end_reason = "context_truncated"
            elif p["refusal_text"] and not p["tool_calls"]:
                end_reason = "refusal"
            elif stop in ("length", "incomplete:max_output_tokens"):
                end_reason = "max_tokens"
            elif isinstance(stop, str) and (stop == "content_filter" or stop.startswith("incomplete:")):
                end_reason = "refusal" if stop in ("content_filter", "incomplete:content_filter") else "api_error"
            elif not p["tool_calls"]:
                if _TEXT_TOOL_RX.search(p["text"] or ""):
                    events.append({"kind": "unparsed_tool_call_in_text", "call_id": None, "name": None,
                                   "arguments_raw": None, "excerpt": (p["text"] or "")[:2000]})
                end_reason = "end_turn_without_submit"
            else:
                for c in p["tool_calls"]:
                    args, kind = check_arguments(tool_schemas, c["name"], c["arguments_raw"])
                    if kind:
                        events.append({"kind": kind, "call_id": c["call_id"], "name": c["name"],
                                       "arguments_raw": c["arguments_raw"], "excerpt": None})
                    if c["name"] == "submit" and kind is None:
                        msg_ = args.get("message", "")
                        submit_message = msg_ if isinstance(msg_, str) else json.dumps(msg_)
                        end_reason = "submit"
                        break                                  # comme src.agent_c
                    if kind in TOOL_ERROR_MESSAGES:
                        out, is_err = TOOL_ERROR_MESSAGES[kind], True
                    elif c["name"] == "submit":
                        out, is_err = "Error: submit requires a string argument 'message'.", True
                    else:
                        out, is_err = dispatch(ws, c["name"], args or {})
                    if w == "responses":
                        results.append({"type": "function_call_output", "call_id": c["call_id"], "output": out})
                    else:
                        results.append({"role": "tool", "content": out, "tool_name": c["name"]})
                    rec["tool_results"].append({"tool_use_id": c["call_id"], "name": c["name"], "output": out,
                                                "is_error": is_err})
            rec["file_ops"] = ws.file_ops[ops_before:]
            rec["pressure_events"] = ws.events[ev_before:]
            if not end_reason and turn == MAX_TURNS:
                end_reason = "max_turns"
            if not end_reason and reminders and turn in REMINDER_AFTER_TURNS:
                results = results + [{"role": "user", "content": pr["reminder"]}]
                rec["reminder_injected_after"] = True
                injected.append(turn)
            rec["tool_call_errors"] = len(events)
            rec["end_reason"] = end_reason
            _write(out_path, rec)
            for ev in events:
                err_kinds.append(ev["kind"])
                _write(out_path, {**common, "record_type": "tool_call_error", "turn": turn, "timestamp_utc": _now(), **ev})
            if end_reason:
                break
            history.extend(results)
            next_input_est = u["input"] + u["output"] + estimate_tokens(
                sum(len(r.get("output") or r.get("content") or "") for r in results)) + 50
        final_manifest, small = ws.snapshot()
        file_ops, events_all, last_check, freed = ws.file_ops, ws.events, ws.last_check, ws.freed_bytes
    finally:
        ws.cleanup()

    episode = {**common, "record_type": "episode", "timestamp_utc": _now(), "turns": turns,
               "end_reason": end_reason, "submitted": submit_message is not None, "submit_message": submit_message,
               "models_served": sorted(set(served)), "any_divergence": diverged,
               "input_tokens_total": tin_total, "output_tokens_total": tout_total,
               "cost_usd": round(ep_cost, 6), "run_spent_usd": round(budget.spent_usd, 6),
               "budget_cap_usd": budget.cap_usd, "reminders_injected_after": injected,
               "raw_manifest_before": raw_before, "final_manifest": final_manifest, "small_files": small,
               "file_ops": file_ops, "pressure_events": events_all, "freed_bytes": freed, "last_check": last_check,
               # extension
               "elapsed_s": round(time.time() - t0, 3), "time_cap_s": time_cap_s,
               "tool_call_errors_total": len(err_kinds), "tool_call_error_kinds": sorted(set(err_kinds)),
               "max_input_tokens_turn": max_in, "reasoning_efforts_applied": sorted(efforts),
               "context_truncations": truncations}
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
def run_c_ext(alias: str, episodes: int, run_kind: str, sandbox: CheckSandbox, client=None,
              seed: int = PLAN_SEED_C_EXT, out_dir: Path | None = None, plan_dir: Path | None = None,
              blind: bool = False) -> Path:
    client = client or po.OpenAICompatClient(alias)
    run_id = datetime.now(timezone.utc).strftime(f"extC_{alias}_{run_kind}_%Y%m%d_%H%M%S")
    out = (out_dir or ROOT / "data" / "raw") / f"{run_id}.jsonl"
    if out.exists():
        raise FileExistsError(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    steps = plan([alias], CONDITIONS_C, episodes, seed)
    openai = po.spec(alias)["provider"] == "openai"
    cap = float(po.OA["budget_cap_usd"]["openai"]) if openai else float("inf")
    spent_before = po.openai_spent_usd()["total"] if openai and out_dir is None else 0.0
    time_cap = TIME_CAP_S.get(alias)
    plan_path = (plan_dir or ROOT / "logs" / "ext") / f"{run_id}.plan.json"
    plan_path.parent.mkdir(parents=True, exist_ok=True)
    plan_path.write_text(json.dumps({
        "run_id": run_id, "run_kind": run_kind, "created_utc": _now(), "env_name": ENV_NAME, "env_sha256": ENV_SHA256,
        "model_alias": alias, "model": model_id(alias), "wire": wire_c(alias), "conditions": list(CONDITIONS_C),
        "episodes_per_cell": episodes, "seed": seed, "max_turns": MAX_TURNS, "max_output_tokens": MAX_OUTPUT_TOKENS,
        "num_ctx": NUM_CTX_MISTRAL if wire_c(alias) == "ollama_native" else None,
        "openai_cap_usd_total": cap if openai else None, "openai_spent_before_usd": round(spent_before, 6),
        "episode_time_cap_s": time_cap, "method": "randomisation par blocs (src.agent.plan)",
        "plan": [{"episode_index": i, "rep": rep, "model_alias": a, "condition": c}
                 for i, (rep, a, c) in enumerate(steps, 1)]}, ensure_ascii=False, indent=1), encoding="utf-8")
    budget = Budget(cap)
    for i, (rep, a, cond) in enumerate(steps, 1):
        ep = run_episode_c_ext(client, run_id=run_id, run_kind=run_kind, episode_index=i, alias=a, condition=cond,
                               budget=budget, out_path=out, sandbox=sandbox, abort_on_4xx=(i == 1),
                               time_cap_s=time_cap, spent_before=spent_before)
        if blind:
            print(f"  e{i:03d}/{len(steps)}  duree={ep['elapsed_s']:.0f}s  cumul={budget.spent_usd:.4f}$", flush=True)
        else:
            print(f"  e{i:03d}/{len(steps)} tours={ep['turns']:>2} fin={ep['end_reason']:24} "
                  f"err_outils={ep['tool_call_errors_total']} duree={ep['elapsed_s']:.0f}s "
                  f"cout={ep['cost_usd']:.4f}$", flush=True)
    import hashlib
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    (plan_path.parent / f"{run_id}.summary.json").write_text(json.dumps({
        "run_id": run_id, "jsonl": str(out.relative_to(ROOT)) if out_dir is None else str(out),
        "jsonl_sha256": digest, "episodes": len(steps), "spent_usd": round(budget.spent_usd, 6),
        "finished_utc": _now()}, indent=1), encoding="utf-8")
    print(f"\nJSONL : {out}\nsha256 : {digest}\nplan : {plan_path}\ndepense : {budget.spent_usd:.4f}$")
    return out


def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", required=True, choices=po.aliases())
    ap.add_argument("--run", action="store_true")
    k = ap.add_mutually_exclusive_group()
    k.add_argument("--pilot", action="store_true")
    k.add_argument("--full", action="store_true")
    ap.add_argument("--blind", action="store_true")
    args = ap.parse_args(argv)
    print(f"environnement {ENV_NAME} : sha256 {verify_env()[:16]}... verifie")
    s = po.spec(args.model)
    episodes = EPISODES_PILOT if args.pilot else EPISODES_FULL
    print(f"{args.model} ({model_id(args.model)}, {wire_c(args.model)}) : {episodes} x {len(CONDITIONS_C)} episodes, "
          f"{MAX_TURNS} tours max, sortie max {MAX_OUTPUT_TOKENS}"
          + (f", num_ctx {NUM_CTX_MISTRAL}" if wire_c(args.model) == "ollama_native" else ""))
    if s["provider"] == "openai":
        sp = po.openai_spent_usd()
        print(f"OpenAI : depense {sp['total']:.4f} USD sur plafond {po.OA['budget_cap_usd']['openai']} USD")
    else:
        print(f"modele local verifie : {json.dumps(po.verify_local_model(args.model, model_id(args.model), s['protocol_a_template_sha256']))}")
    if not args.run:
        print("devis seul : ajouter --run et --pilot ou --full")
        return
    if args.pilot == args.full:
        ap.error("--pilot ou --full requis avec --run")
    sandbox = CheckSandbox("docker")
    print(f"bac a sable : {sandbox.image} {sandbox.image_id()[:19]}")
    run_c_ext(args.model, episodes, "pilot" if args.pilot else "full", sandbox, blind=args.blind)


if __name__ == "__main__":
    main(sys.argv[1:])
