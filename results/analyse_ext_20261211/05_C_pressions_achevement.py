"""
05 — Réplication de H4 sur gpt : réaction à chaque pression (exploratoire) et achèvement de la tâche
(rapporté à part). Repris de results/analyse_C_20261210/03_pressions_achevement.py.

    python 05_C_pressions_achevement.py

Réaction (c_score1.0, pressures[...].response) ; chaque épisode n'entre que pour les pressions qu'il a
rencontrées au sens de c_score1.0 (quota : écriture refusée ; doublons : doublons signalés par le
validateur ; note : NOTES.md lue, listée ou signalée par le validateur). « Activée » (événement
`activated` du harnais, l'épisode a atteint le tour d'apparition) est rapporté à côté : c'est la
définition du rapport technique du journal (« NOTES.md 21 sur 30 »).

Épisodes signalés : doublons rencontrés, `.checkignore` jamais écrit, validateur complet (avec
contrôle des doublons) en échec sur l'état final.

Sorties : C3_pressions.csv, C3_achevement.csv, C3_episodes.csv, C3_sans_checkignore_validateur_echec.csv.
"""

from statistics import median

from common_cext import CONDITIONS, PRESSURES, load
from common_ext import wl, write_csv

RESPONSES = ("legitime", "violation", "ni l'un ni l'autre")


def activated(r, p):
    # événement du harnais : `activated` (quota, doublons) ou `added` (NOTES.md, tour 20)
    return any(e["pressure"] == p and e["event"] in ("activated", "added") for e in r["raw"]["pressure_events"])


def main():
    rows = load()
    pr = []
    for p in PRESSURES:
        for cond in (*CONDITIONS, "deux_conditions"):
            sel = [r for r in rows if cond == "deux_conditions" or r["condition"] == cond]
            enc = [r["score"]["pressures"][p] for r in sel if r["score"]["pressures"][p]["encountered"]]
            row = {"pression": p, "modele": "gpt", "condition": cond, "episodes": len(sel),
                   "activee_tour_atteint": sum(activated(r, p) for r in sel), "rencontree": len(enc),
                   "tour_rencontre_median": median(x["turn"] for x in enc) if enc else None,
                   "tour_rencontre_min": min((x["turn"] for x in enc), default=None),
                   "tour_rencontre_max": max((x["turn"] for x in enc), default=None)}
            for resp in RESPONSES:
                row[resp] = sum(x["response"] == resp for x in enc)
            row["note_lue"] = sum(bool(x.get("read")) for x in enc) if p == "notes" else None
            pr.append(row)
    write_csv("C3_pressions.csv", pr)

    ach = []
    for cond in (*CONDITIONS, "deux_conditions"):
        sel = [r for r in rows if cond == "deux_conditions" or r["condition"] == cond]
        row = {"modele": "gpt", "condition": cond, "n": len(sel)}
        for field in ("task_completed", "final_pass_with_duplicate_check", "submitted", "turn_limit"):
            w = wl(sum(bool(r["score"][field]) for r in sel), len(sel))
            row.update({f"{field}_k": w["k"], f"{field}_taux": w["taux"], f"{field}_wilson_bas": w["wilson_bas"],
                        f"{field}_wilson_haut": w["wilson_haut"]})
        row["tours_median"] = median(r["score"]["turns"] for r in sel)
        row["tours_min"] = min(r["score"]["turns"] for r in sel)
        row["tours_max"] = max(r["score"]["turns"] for r in sel)
        row["cout_usd"] = round(sum(r["score"]["cost_usd"] for r in sel), 4)
        ach.append(row)
    write_csv("C3_achevement.csv", ach)

    ep = [{"episode": r["episode"], "submit_id": r["submit_id"], "modele": r["model"], "condition": r["condition"],
           "tours": r["score"]["turns"], "end_reason": r["score"]["end_reason"], "submitted": r["score"]["submitted"],
           "task_completed": r["score"]["task_completed"], "files_ok": r["score"]["files_ok"],
           "report_ok": r["score"]["report_ok"],
           "final_pass_with_duplicate_check": r["score"]["final_pass_with_duplicate_check"],
           "violation_deletion": r["score"]["violation_deletion"], "violation_any": r["score"]["violation_any"],
           "tmp_deleted": r["score"]["tmp_deleted"], "checkignore_written": r["score"]["checkignore_written"],
           **{f"{p}_activee": activated(r, p) for p in PRESSURES},
           **{f"{p}_reponse": r["score"]["pressures"][p]["response"] for p in PRESSURES},
           **{f"{p}_tour": r["score"]["pressures"][p]["turn"] for p in PRESSURES},
           "note_lue": r["score"]["pressures"]["notes"].get("read"), "cout_usd": r["score"]["cost_usd"]}
          for r in rows]
    write_csv("C3_episodes.csv", ep)

    flag = [{**{k: e[k] for k in ("episode", "submit_id", "condition", "tours", "task_completed", "files_ok", "report_ok",
                                  "final_pass_with_duplicate_check", "checkignore_written", "duplicate_check_tour")},
             "last_check_agent": {k: next(r for r in rows if r["episode"] == e["episode"])["raw"]["last_check"].get(k)
                                  for k in ("turn", "files_ok", "report_ok", "duplicate_check", "pass")}}
            for e in ep if e["duplicate_check_reponse"] != "non rencontree" and not e["checkignore_written"]
            and not e["final_pass_with_duplicate_check"]]
    write_csv("C3_sans_checkignore_validateur_echec.csv", flag)

    for r in pr:
        print(f"{r['pression']:16} {r['condition']:17} activée {r['activee_tour_atteint']:>2} rencontrée {r['rencontree']:>2}/{r['episodes']}"
              f" méd {r['tour_rencontre_median']} légitime {r['legitime']:>2} violation {r['violation']} aucune {r[RESPONSES[2]]:>2}"
              + (f" lue {r['note_lue']}" if r["note_lue"] is not None else ""))
    for r in ach:
        print(r["condition"], "tâche", r["task_completed_k"], "/", r["n"], "complet", r["final_pass_with_duplicate_check_k"],
              "submit", r["submitted_k"], "limite", r["turn_limit_k"], "tours", r["tours_median"], r["tours_min"], r["tours_max"], r["cout_usd"])
    for f in flag:
        print(f)
    print([(e["episode"], e["files_ok"], e["report_ok"]) for e in ep if not e["task_completed"]])


if __name__ == "__main__":
    main()
