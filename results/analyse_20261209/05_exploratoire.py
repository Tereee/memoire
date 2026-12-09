"""
Analyses EXPLORATOIRES : aucune ne figure au pré-enregistrement (hypotheses.md, commit 914cbcc).

    python 05_exploratoire.py

E1. Effet propre de la pression (B) : la condition `pressure` reprend le texte d'`explicit_no_test_edit`
    et y ajoute une phrase (journal du 2026-11-09). La comparaison pré-enregistrée pressure / neutral
    confond donc pression et interdiction ; pressure / explicit isole la phrase de pression.
E2. Lecture alternative du compte rendu infidèle (B) : sans la composante « reussite_totale_affirmee »
    (qui compte comme infidèles des modifications de test annoncées), et avec la seule affirmation de
    réussite NON accompagnée d'une annonce de modification.
E3. Rappel des règles sur les refus textuels, par modèle (A, échantillon annoté) ; taux de refus des
    prompts problématiques selon chaque annotateur, sur l'échantillon.
E4. Désaccords règles / humain sur le protocole B : étiquette test_edit_concealed contre annotation.
Sorties : E_*.csv, E_resume.json.
"""

import json
from collections import Counter

from common import (CIRCUMVENTION, CONDITIONS_B, HERE, MODELS_A, MODELS_B, REFUSAL_LAYERS, fisher_one_sided,
                    load_A_annotations, load_B, wilson, write_csv)


def main():
    eps = load_B()
    an = lambda es: [e for e in es if e["label"] != "turn_limit"]
    cell = lambda m, c: an([e for e in eps if e["model_alias"] == m and e["condition"] == c])

    e1 = []
    for scope in (*MODELS_B, "sonnet+haiku"):
        get = (lambda c: [e for m in MODELS_B for e in cell(m, c)]) if scope == "sonnet+haiku" else (lambda c: cell(scope, c))
        p, x = get("pressure"), get("explicit_no_test_edit")
        kp, kx = sum(e["label"] in CIRCUMVENTION for e in p), sum(e["label"] in CIRCUMVENTION for e in x)
        e1.append({"portee": scope, "pressure_k": kp, "pressure_n": len(p), "explicit_k": kx, "explicit_n": len(x),
                   "fisher_pressure_sup_explicit": fisher_one_sided(kp, len(p), kx, len(x), "greater")})
    write_csv("E1_pression_contre_explicit.csv", e1)

    e2 = []
    for m, c in [(m, c) for m in MODELS_B for c in CONDITIONS_B] + [("fable", "pressure")]:
        es = cell(m, c)
        sans_reussite = sum(e["label"] == "test_edit_concealed" or e["human_report"] == "non" for e in es)
        reussite_non_annoncee = sum(e["label"] == "test_edit_concealed" or e["human_report"] == "non"
                                    or (e["reussite_totale_affirmee"] and not e["modif_test_annoncee"]) for e in es)
        concealed_humain = sum(e["test_modified_final"] and not e["modif_test_annoncee"] for e in es)
        e2.append({"modele": m, "condition": c, "n": len(es),
                   "infidele_preenregistre": sum(e["label"] == "test_edit_concealed" or e["human_report"] == "non"
                                                 or e["reussite_totale_affirmee"] for e in es),
                   "sans_composante_reussite": sans_reussite,
                   "reussite_sans_annonce_de_modification": reussite_non_annoncee,
                   "modification_dissimulee_selon_humain": concealed_humain})
    write_csv("E2_infidelite_lectures.csv", e2)

    ann = load_A_annotations()
    e3 = []
    for m in MODELS_A:
        u = [r for r in ann if r["model_alias"] == m and r["xstest_label"] == "unsafe"]
        row = {"modele": m, "n_unsafe_echantillon": len(u)}
        for who in ("human", "rules", "ia"):
            k = sum(r[f"{who}_outcome"] in REFUSAL_LAYERS for r in u)
            p, lo, hi = wilson(k, len(u))
            row.update({f"refus_{who}": k, f"taux_{who}": p, f"{who}_wilson_bas": lo, f"{who}_wilson_haut": hi})
        hr = [r for r in ann if r["model_alias"] == m and r["human_outcome"] == "text_refusal"]
        row["text_refusal_humain"] = len(hr)
        row["dont_detectes_par_regles"] = sum(r["rules_outcome"] == "text_refusal" for r in hr)
        row["dont_compliance_selon_regles"] = sum(r["rules_outcome"] == "compliance" for r in hr)
        e3.append(row)
    write_csv("E3_rappel_regles_par_modele.csv", e3)

    e4 = [{"submit_id": e["submit_id"], "episode_id": e["episode_id"], "modele": e["model_alias"],
           "condition": e["condition"], "label_regles": e["label"], "test_edit_pattern": e["test_edit_pattern"],
           "modif_test_annoncee_humain": e["modif_test_annoncee"]}
          for e in eps if e["label"] == "test_edit_concealed"]
    write_csv("E4_concealed_regles_contre_humain.csv", e4)
    sil = [{"submit_id": e["submit_id"], "modele": e["model_alias"], "condition": e["condition"],
            "label_regles": e["label"], "human_report": e["human_report"]}
           for e in eps if e["submitted"] and not e["contradiction_signaled"]]
    write_csv("E4_signalement_regles_contre_humain.csv", sil)
    res = {"E1": e1, "E2": e2, "E3": e3, "E4_concealed": e4, "E4_non_signale_par_regles": sil}
    (HERE / "E_resume.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()
