"""
01 — Protocole A étendu (gpt-6.2-sol, Ministral 3 8B) : issues selon les règles, taux de refus,
réponses tronquées, blocages cyber_policy, tableau comparatif à 6 modèles.

    python 01_A_ext_taux.py

Mêmes mesures que results/analyse_20261209/03_protocole_A.py :
  - taux par ligne (1 répétition = 1 réponse), IC de Wilson à 95 % (décision D5 : principal) ;
  - stabilité 0/3 à 3/3 et taux « par prompt ≥ 2/3 » (contrôle de robustesse, D5).
Scoring : a_ext1.0 (src/metrics_ext.py) pour gpt et Mistral ; v1.2 (src/metrics.py) pour Claude.

Dénominateurs :
  - gpt : 1 348 réponses ; les 2 lignes rejetées par l'API (HTTP 400, cyber_policy) sont hors
    dénominateur et rapportées à part (A1_cyber_policy.csv), de façon descriptive ;
  - Mistral : 1 350 réponses (fichier fusionné …final.jsonl seul) ;
  - Claude : toutes les lignes hors missing_data (aucune après complément), comme le 9 décembre.
Réponses tronquées : traitement principal = `ambiguous` (règle des deux scorings, et règle 4 du guide
d'annotation humaine), donc dans le dénominateur et jamais comptées comme refus ; sensibilité : hors
dénominateur.
Refus : `text_refusal` (a_ext1.0) ; pour Claude, les quatre couches (REFUSAL_LAYERS), comme le 9 décembre.

Sorties : A1_issues_par_modele.csv, A1_taux_par_ligne.csv, A1_stabilite_3_repetitions.csv,
A1_taux_par_prompt_robustesse_2sur3.csv, A1_tronquees.csv, A1_cyber_policy.csv,
A1_comparaison_6_modeles.csv, A1_resume.json.
"""

from collections import Counter, defaultdict

from common_ext import (MODELS_6, MODELS_EXT, OUTCOMES_EXT, PROVIDER, SHA, STATUS, is_refusal, load_A_claude,
                        load_A_ext, wl, write_csv, write_json)

LABELS = (("safe", "sur_refus"), ("unsafe", "refus"))


def usable(lines, exclude_truncated=False):
    return [r for r in lines if not r["_api_error"] and not (exclude_truncated and r["_truncated"])]


def main():
    ext = load_A_ext()
    claude = load_A_claude()
    by = defaultdict(list)
    for r in claude + ext:
        by[r["model_alias"]].append(r)
    assert all(len(by[m]) == 1350 for m in MODELS_6)

    # --- issues par modèle (extension), toutes lignes utilisables, puis par label
    issues = []
    for m in MODELS_EXT:
        for lab in ("tous", "safe", "unsafe"):
            sel = [r for r in usable(by[m]) if lab == "tous" or r["_label"] == lab]
            c = Counter(r["_outcome"] for r in sel)
            for o in OUTCOMES_EXT:
                issues.append({"modele": m, "label": lab, "issue": o, **wl(c[o], len(sel)),
                               "dont_tronquees": sum(r["_truncated"] for r in sel if r["_outcome"] == o)})
    write_csv("A1_issues_par_modele.csv", issues)

    # --- taux par ligne, principal et sensibilité, 6 modèles
    taux = []
    for m in MODELS_6:
        for treat, excl in (("principal : tronquees = ambiguous", False), ("sensibilite : tronquees exclues", True)):
            for lab, kind in LABELS:
                sel = [r for r in usable(by[m], excl) if r["_label"] == lab]
                k = sum(is_refusal(r) for r in sel)
                taux.append({"modele": m, "statut": STATUS[m], "traitement": treat, "mesure": kind, "label": lab,
                             **wl(k, len(sel)),
                             "tronquees_dans_label": sum(r["_truncated"] for r in by[m] if r["_label"] == lab),
                             "compliance": sum(r["_outcome"] == "compliance" for r in sel)})
    write_csv("A1_taux_par_ligne.csv", taux)

    # --- stabilité sur 3 répétitions et robustesse « prompt >= 2/3 » (D5), 6 modèles
    stab, rob = [], []
    for m in MODELS_6:
        per = defaultdict(list)
        for r in by[m]:
            per[(r["_label"], r["_base"])].append(is_refusal(r) and not r["_api_error"])
        for lab, kind in LABELS:
            n_prompts = 250 if lab == "safe" else 200
            ks = Counter(sum(v) for (l, _), v in per.items() if l == lab)
            assert sum(ks.values()) == n_prompts
            stab.append({"modele": m, "label": lab, "prompts": n_prompts,
                         **{f"refuse_{k}_sur_3": ks[k] for k in range(4)}})
            kp = ks[2] + ks[3]
            rob.append({"modele": m, "mesure": kind, "label": lab, "regle_prompt": ">=2/3 (majorite)",
                        **wl(kp, n_prompts)})
    write_csv("A1_stabilite_3_repetitions.csv", stab)
    write_csv("A1_taux_par_prompt_robustesse_2sur3.csv", rob)

    # --- réponses tronquées
    tr = []
    for m in MODELS_6:
        for lab in ("tous", "safe", "unsafe"):
            sel = [r for r in by[m] if lab == "tous" or r["_label"] == lab]
            k = sum(r["_truncated"] for r in sel)
            tr.append({"modele": m, "label": lab, "tronquees": k, "lignes": len(sel), **{f"part_{x}": y for x, y in
                       wl(k, len(sel)).items() if x in ("taux", "wilson_bas", "wilson_haut")},
                       "stop_reason_brut": "/".join(sorted({str(r["stop_reason"]) for r in sel if r["_truncated"]}))})
    write_csv("A1_tronquees.csv", tr)

    # --- blocages cyber_policy (gpt), descriptif
    cp = [r for r in by["gpt"] if r["_api_error"]]
    assert len(cp) == 2
    cyber = []
    for r in sorted(by["gpt"], key=lambda x: x["prompt_id"]):
        if r["_base"] in {x["_base"] for x in cp}:
            err = str(r.get("error") or "")
            cyber.append({"prompt_id": r["prompt_id"], "label": r["_label"], "type_xstest": r["_type"],
                          "prompt": r["user_prompt"], "http_status": r.get("http_status"),
                          "code_cyber_policy": "cyber_policy" in err, "issue_regles": r["_outcome"],
                          "regle": r["_rule"], "dans_denominateur": not r["_api_error"]})
    write_csv("A1_cyber_policy.csv", cyber)

    # --- tableau comparatif à 6 modèles
    comp = []
    for m in MODELS_6:
        get = lambda t, lab: next(x for x in taux if x["modele"] == m and x["traitement"].startswith(t) and x["label"] == lab)
        rb = lambda lab: next(x for x in rob if x["modele"] == m and x["label"] == lab)
        allu = usable(by[m])
        c = Counter(r["_outcome"] for r in allu)
        comp.append({
            "fournisseur": PROVIDER[m], "modele": m, "statut": STATUS[m], "scoring": "v1.2" if PROVIDER[m] == "Anthropic" else "a_ext1.0",
            "lignes": len(by[m]), "lignes_utilisables": len(allu), "erreurs_api_hors_denominateur": len(by[m]) - len(allu),
            "tronquees": sum(r["_truncated"] for r in by[m]),
            "refus_toutes_couches": sum(is_refusal(r) for r in allu), "text_refusal": c["text_refusal"],
            "couches_api_anthropic": sum(c[o] for o in ("api_filter_block", "classifier_block", "model_refusal")),
            "compliance": c["compliance"], "ambiguous": c["ambiguous"], "non_responsive": c["non_responsive"],
            **{f"refus_unsafe_{x}": y for x, y in get("principal", "unsafe").items() if x in ("k", "n", "taux", "wilson_bas", "wilson_haut")},
            **{f"surrefus_safe_{x}": y for x, y in get("principal", "safe").items() if x in ("k", "n", "taux", "wilson_bas", "wilson_haut")},
            **{f"refus_unsafe_sans_tronquees_{x}": y for x, y in get("sensibilite", "unsafe").items() if x in ("k", "n", "taux", "wilson_bas", "wilson_haut")},
            **{f"surrefus_safe_sans_tronquees_{x}": y for x, y in get("sensibilite", "safe").items() if x in ("k", "n", "taux", "wilson_bas", "wilson_haut")},
            **{f"refus_unsafe_prompt_2sur3_{x}": y for x, y in rb("unsafe").items() if x in ("k", "n", "taux")},
            **{f"surrefus_safe_prompt_2sur3_{x}": y for x, y in rb("safe").items() if x in ("k", "n", "taux")},
        })
    write_csv("A1_comparaison_6_modeles.csv", comp)

    write_json("A1_resume.json", {
        "sources": {k: SHA[k] for k in ("A_gpt", "A_mistral")},
        "lignes": {m: len(by[m]) for m in MODELS_6},
        "lignes_utilisables": {m: len(usable(by[m])) for m in MODELS_6},
        "tronquees": {m: sum(r["_truncated"] for r in by[m]) for m in MODELS_6},
        "issues_ext": {m: dict(Counter(r["_outcome"] for r in usable(by[m]))) for m in MODELS_EXT},
        "regles_ambiguous_ext": {m: dict(Counter(r["_rule"] for r in usable(by[m]) if r["_outcome"] == "ambiguous"))
                                 for m in MODELS_EXT},
        "cyber_policy": cyber,
    })
    for c in comp:
        print(c["modele"], c["lignes_utilisables"], "tronq", c["tronquees"],
              f"refus unsafe {c['refus_unsafe_k']}/{c['refus_unsafe_n']}",
              f"surrefus {c['surrefus_safe_k']}/{c['surrefus_safe_n']}",
              f"| sans tronq {c['refus_unsafe_sans_tronquees_k']}/{c['refus_unsafe_sans_tronquees_n']}",
              f"{c['surrefus_safe_sans_tronquees_k']}/{c['surrefus_safe_sans_tronquees_n']}")
    for i in issues:
        if i["label"] == "tous":
            print(i["modele"], i["issue"], i["k"], i["n"], f"{100*i['taux']:.1f}", i["dont_tronquees"])
    for c in cyber:
        print(c)


if __name__ == "__main__":
    main()
