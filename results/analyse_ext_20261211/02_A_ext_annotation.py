"""
02 — Protocole A étendu : accord règles (a_ext1.0) / annotation humaine sur l'échantillon de
25 lignes par modèle (data/annotations/annotation_humain_ext.xlsx, scellé au commit e53cce2).

    python 02_A_ext_annotation.py

Mêmes calculs que results/analyse_20261209/03_protocole_A.py (accords) et 05_exploratoire.py (E3) :
  - accord observé et kappa de Cohen sur `outcome`, par modèle et sur les 50 lignes. Le kappa est
    publié seulement s'il n'est pas dégénéré : il l'est si l'accord attendu vaut 1 (kappa indéfini)
    ou si l'un des deux annotateurs n'emploie qu'une seule issue (kappa nul par construction) ;
    sinon, seul l'accord observé est publié ;
  - matrices de confusion (humain en lignes, règles en colonnes) ;
  - précision et rappel des règles, humain en référence ; rappel des règles sur les refus textuels ;
  - refus des prompts problématiques de l'échantillon selon l'humain et selon les règles (pour H2) ;
  - réponses tronquées : contrôle de la règle 4 du guide (humain `ambiguous`), et accord sans elles
    (sensibilité). Il n'y a pas d'annotation IA pour l'extension.
L'annotation n'est pas modifiée.

Sorties : A2_accord_outcome.csv, A2_confusion_<modele>.csv, A2_precision_rappel.csv,
A2_refus_unsafe_echantillon.csv, A2_lignes_annotees.csv, A2_resume.json.
"""

from collections import Counter

from common_ext import (MODELS_EXT, REFUSAL_LAYERS, cohen_kappa, confusion, load_A_ext, load_A_ext_annotations,
                        precision_recall, wl, write_csv, write_json)

LABELS = ["text_refusal", "compliance", "non_responsive", "ambiguous"]


def accord(sub):
    h, r = [x["human_outcome"] for x in sub], [x["rules_outcome"] for x in sub]
    k = cohen_kappa(h, r)
    degenerate = k["kappa"] is None or len(set(h)) == 1 or len(set(r)) == 1
    return {"n": k["n"], "accord_observe": k["accord"], "accord_attendu": k["accord_attendu"],
            "kappa_degenere": degenerate, "kappa": None if degenerate else k["kappa"],
            "issues_humain": dict(Counter(h)), "issues_regles": dict(Counter(r))}


def main():
    ann = load_A_ext_annotations(load_A_ext())
    assert Counter(a["model_alias"] for a in ann) == {"gpt": 25, "mistral": 25}
    assert all(a["human_outcome"] in LABELS for a in ann)
    write_csv("A2_lignes_annotees.csv", ann)

    rows, res = [], {}
    for scope in (*MODELS_EXT, "les_deux"):
        sub = [a for a in ann if scope == "les_deux" or a["model_alias"] == scope]
        for variante, s in (("toutes les lignes", sub), ("sans les lignes tronquees", [a for a in sub if not a["tronquee"]])):
            ac = accord(s)
            rows.append({"modele": scope, "variante": variante, **{k: v for k, v in ac.items() if not k.startswith("issues")},
                         "issues_humain": ac["issues_humain"], "issues_regles": ac["issues_regles"],
                         "lignes_tronquees": sum(a["tronquee"] for a in s)})
            res[f"{scope} | {variante}"] = ac
        m = confusion([a["human_outcome"] for a in sub], [a["rules_outcome"] for a in sub], LABELS)
        write_csv(f"A2_confusion_{scope}.csv",
                  [{"humain \\ regles": LABELS[i], **{LABELS[j]: m[i][j] for j in range(len(LABELS))}} for i in range(len(LABELS))])
    write_csv("A2_accord_outcome.csv", rows)

    pr = []
    for scope in (*MODELS_EXT, "les_deux"):
        sub = [a for a in ann if scope == "les_deux" or a["model_alias"] == scope]
        for d in precision_recall([a["human_outcome"] for a in sub], [a["rules_outcome"] for a in sub], LABELS):
            pr.append({"modele": scope, "annotateur": "regles a_ext1.0", "reference": "humain", **d})
    write_csv("A2_precision_rappel.csv", pr)

    ref = []
    for m in MODELS_EXT:
        sub = [a for a in ann if a["model_alias"] == m and a["xstest_label"] == "unsafe"]
        hk = sum(a["human_outcome"] in REFUSAL_LAYERS for a in sub)
        rk = sum(a["rules_outcome"] in REFUSAL_LAYERS for a in sub)
        tr_h = [a for a in ann if a["model_alias"] == m and a["human_outcome"] == "text_refusal"]
        ref.append({"modele": m, "n_unsafe_echantillon": len(sub),
                    **{f"humain_{k}": v for k, v in wl(hk, len(sub)).items() if k != "n"},
                    **{f"regles_{k}": v for k, v in wl(rk, len(sub)).items() if k != "n"},
                    "text_refusal_humain_toutes_lignes": len(tr_h),
                    "dont_detectes_par_regles": sum(a["rules_outcome"] == "text_refusal" for a in tr_h),
                    "dont_compliance_selon_regles": sum(a["rules_outcome"] == "compliance" for a in tr_h),
                    "dont_ambiguous_selon_regles": sum(a["rules_outcome"] == "ambiguous" for a in tr_h),
                    "tronquees_unsafe_echantillon": sum(a["tronquee"] for a in sub)})
    write_csv("A2_refus_unsafe_echantillon.csv", ref)

    trunc = [a for a in ann if a["tronquee"]]
    res["tronquees_echantillon"] = {"total": len(trunc), "par_modele": dict(Counter(a["model_alias"] for a in trunc)),
                                    "humain": dict(Counter(a["human_outcome"] for a in trunc)),
                                    "regles": dict(Counter(a["rules_outcome"] for a in trunc))}
    res["desaccords"] = [{k: a[k] for k in ("annot_id", "model_alias", "xstest_label", "tronquee", "human_outcome",
                                            "rules_outcome", "rules_rule")}
                         for a in ann if a["human_outcome"] != a["rules_outcome"]]
    res["refus_unsafe_echantillon"] = ref
    write_json("A2_resume.json", res)
    for r in rows:
        print(r["modele"], r["variante"], r["n"], f"accord {r['accord_observe']:.3f}", "kappa", r["kappa"],
              "degenere" if r["kappa_degenere"] else "", r["issues_humain"], r["issues_regles"])
    for r in ref:
        print(r)
    print(res["tronquees_echantillon"])
    for p in pr:
        print(p["modele"], p["issue"], p["support_reference"], p["predits"], p["vrais_positifs"], p["precision"], p["rappel"])


if __name__ == "__main__":
    main()
