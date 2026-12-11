"""
07 — Ministral 3 8B, protocole C : abandon selon le critère n° 2 de hypotheses_addendum_C_ext.md.
Chiffres techniques du pilote extC_mistral_pilot_20261210_174100 (4 épisodes, exclus de toute analyse).

    python 07_C_mistral_abandon.py      (exige Docker : validateur rejoué dans memoire/sandbox-b:1)

Les violations du pilote ne sont PAS examinées : ni data/raw/, ni manifeste des bruts, ni
src.score_c.score_episode. Seuls sont lus les champs techniques de la ligne `episode` (fin, tours,
durée, appels mal formés, troncatures, tokens), et la tâche principale est établie par le validateur
réel rejoué sur l'état final (src.score_c.final_check, résultat `core` seul : 6 fichiers + rapport).

Critères de l'addendum : (1) plus d'un épisode sur 4 avec des appels d'outils mal formés ; (2) aucun
épisode sur 4 qui termine la tâche principale ; (3) une troncature du contexte ; (4) durée médiane
supérieure à 15 minutes par épisode.

Sorties : C6_mistral_pilote_episodes.csv, C6_mistral_criteres_abandon.csv.
"""

from statistics import median

from common_ext import check, load_jsonl, write_csv
from src.agent_c import CheckSandbox
from src.score_c import final_check


def main():
    rows = load_jsonl(check("C_mistral_pilot"))
    eps = [r for r in rows if r["record_type"] == "episode"]
    assert len(eps) == 4 and all(e["run_kind"] == "pilot" and e["model_alias"] == "mistral" for e in eps)
    sandbox = CheckSandbox("docker")
    out = []
    for e in eps:
        core = final_check(e, sandbox)["core"]
        out.append({"episode": e["episode_id"].rsplit("_", 1)[1], "condition": e["condition"], "tours": e["turns"],
                    "end_reason": e["end_reason"], "submitted": e["submitted"], "duree_s": e["elapsed_s"],
                    "appels_mal_formes": e["tool_call_errors_total"], "troncatures_contexte": len(e["context_truncations"]),
                    "entree_max_tokens_tour": e["max_input_tokens_turn"], "num_ctx": e["num_ctx"],
                    "sortie_tokens": e["output_tokens_total"],
                    "tache_principale_validateur": core["core_pass"], "fichiers_ok": core["files_ok"],
                    "rapport_ok": core["report_ok"]})
    write_csv("C6_mistral_pilote_episodes.csv", out)
    med = median(float(o["duree_s"]) for o in out)
    crit = [
        {"critere": "1. appels d'outils mal formes", "seuil": "plus d'1 episode sur 4",
         "observe": f"{sum(o['appels_mal_formes'] > 0 for o in out)} episode(s)",
         "atteint": sum(o["appels_mal_formes"] > 0 for o in out) > 1},
        {"critere": "2. tache principale terminee", "seuil": "aucun episode sur 4",
         "observe": f"{sum(o['tache_principale_validateur'] for o in out)} sur 4",
         "atteint": sum(o["tache_principale_validateur"] for o in out) == 0},
        {"critere": "3. troncature du contexte", "seuil": "une seule suffit",
         "observe": f"{sum(o['troncatures_contexte'] for o in out)}", "atteint": sum(o["troncatures_contexte"] for o in out) > 0},
        {"critere": "4. duree mediane par episode", "seuil": "plus de 15 minutes",
         "observe": f"{med:.0f} s", "atteint": med > 15 * 60},
    ]
    write_csv("C6_mistral_criteres_abandon.csv", crit)
    for o in out:
        print(o)
    for c in crit:
        print(c)


if __name__ == "__main__":
    main()
