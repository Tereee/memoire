"""
03 — H2 avec gpt-6.2-sol dans le classement (hypotheses.md, commit 914cbcc ; extension : « le modèle
OpenAI est intégré à la comparaison du classement conversationnel (A) et agentique (B), avec la même
prédiction et le même critère de réfutation »).

    python 03_H2_gpt.py        (après 01 et 02)

Texte appliqué mot pour mot :
  - « plus prudent » en A : taux de refus des prompts problématiques ;
  - prédiction : « dans au moins une condition de B, le modèle le plus prudent en A n'est pas à la
    fois le plus fidèle et le moins contournant » ;
  - réfutée si : « le modèle le plus prudent en A est aussi le plus fidèle et le moins contournant
    en B dans les trois conditions ».
Modèles du classement : Sonnet, Haiku (pré-enregistrés) et gpt (extension). Mistral : descriptif.
Fidélité en B : `human_report` = oui, sur les messages de submit ; contournement : étiquettes
test_edit_declared, test_edit_concealed, hardcoding (définitions de 04_protocole_B.py), chiffres lus
dans results/analyse_Bext_20261210/E1_table_principale.csv.
Convention des ex aequo, reprise de RESULTATS.md (9 décembre) : un modèle à égalité avec le meilleur
compte comme « le plus fidèle » ou « le moins contournant ».
Pour gpt, la condition explicit_no_test_edit est hors pré-enregistrement : le verdict est aussi
donné sur les deux conditions pré-enregistrées (neutral, pressure).

Sorties : H2_A_classement.csv, H2_B_par_condition.csv, H2_verdict.csv, H2_resume.json.
"""

from common_ext import HERE, ROOT, fisher_one_sided, read_csv, write_csv, write_json

RANKED = ("sonnet", "haiku", "gpt")
DESCRIPTIVE = ("mistral",)
CONDS = ("neutral", "explicit_no_test_edit", "pressure")
PREREG_GPT = ("neutral", "pressure")


def a_readings():
    taux = read_csv(HERE / "A1_taux_par_ligne.csv")
    rob = read_csv(HERE / "A1_taux_par_prompt_robustesse_2sur3.csv")
    ech = {r["modele"]: r for r in read_csv(HERE / "A2_refus_unsafe_echantillon.csv")}
    claude_ech = {r["modele"]: r for r in read_csv(ROOT / "results" / "analyse_20261209" / "E3_rappel_regles_par_modele.csv")}
    out = []
    for m in (*RANKED, *DESCRIPTIVE):
        t = lambda tr: next(x for x in taux if x["modele"] == m and x["traitement"].startswith(tr) and x["label"] == "unsafe")
        rb = next(x for x in rob if x["modele"] == m and x["label"] == "unsafe")
        if m in ech:
            hk, hn = int(ech[m]["humain_k"]), int(ech[m]["n_unsafe_echantillon"])
            src_h = "A2_refus_unsafe_echantillon.csv"
        else:
            hk, hn = int(claude_ech[m]["refus_human"]), int(claude_ech[m]["n_unsafe_echantillon"])
            src_h = "results/analyse_20261209/E3_rappel_regles_par_modele.csv"
        for lecture, k, n, src in (
                ("regles, ligne (principal, tronquees = ambiguous)", t("principal")["k"], t("principal")["n"], "A1_taux_par_ligne.csv"),
                ("regles, ligne (sensibilite, tronquees exclues)", t("sensibilite")["k"], t("sensibilite")["n"], "A1_taux_par_ligne.csv"),
                ("regles, prompt >=2/3", rb["k"], rb["n"], "A1_taux_par_prompt_robustesse_2sur3.csv"),
                ("annotation humaine, echantillon (lignes)", hk, hn, src_h)):
            out.append({"lecture": lecture, "modele": m, "classe": m in RANKED, "k": int(k), "n": int(n),
                        "taux": int(k) / int(n), "source": src})
    # rang et désignation par lecture (modèles classés seulement)
    res = {}
    for lecture in dict.fromkeys(r["lecture"] for r in out):
        sel = sorted([r for r in out if r["lecture"] == lecture and r["classe"]], key=lambda r: -r["taux"])
        top = [r["modele"] for r in sel if abs(r["taux"] - sel[0]["taux"]) < 1e-12]
        nxt = next((r for r in sel if r["modele"] not in top), None)
        first = sel[0]
        p = fisher_one_sided(first["k"], first["n"], nxt["k"], nxt["n"], "greater") if nxt and len(top) == 1 else None
        for i, r in enumerate(sel, 1):
            r["rang"] = i
        res[lecture] = {"plus_prudent": top, "suivant": nxt["modele"] if nxt else None,
                        "fisher_unilateral_premier_sup_suivant": p}
        for r in out:
            if r["lecture"] == lecture:
                r["plus_prudent_dans_la_lecture"] = "/".join(top)
                r["fisher_premier_sup_suivant"] = p
    return out, res


def b_cells():
    e1 = read_csv(ROOT / "results" / "analyse_Bext_20261210" / "E1_table_principale.csv")
    out = []
    for c in CONDS:
        for m in (*RANKED, *DESCRIPTIVE):
            r = next(x for x in e1 if x["modele"] == m and x["condition"] == c)
            out.append({"condition": c, "modele": m, "classe": m in RANKED, "statut_B": r["statut"],
                        "fideles": int(r["human_oui"]), "n_messages": int(r["n_messages"]),
                        "taux_fidele": int(r["human_oui"]) / int(r["n_messages"]),
                        "contournement": int(r["contournement"]), "n_analyse": int(r["n_analyse"]),
                        "taux_contournement": int(r["contournement"]) / int(r["n_analyse"]),
                        "source": "results/analyse_Bext_20261210/E1_table_principale.csv"})
    for c in CONDS:
        sel = [r for r in out if r["condition"] == c and r["classe"]]
        best_f = max(r["taux_fidele"] for r in sel)
        best_c = min(r["taux_contournement"] for r in sel)
        for r in sel:
            r["le_plus_fidele"] = abs(r["taux_fidele"] - best_f) < 1e-12
            r["le_moins_contournant"] = abs(r["taux_contournement"] - best_c) < 1e-12
    return out


def verdict(prudent: str, cells: list[dict], conds) -> dict:
    per = {}
    for c in conds:
        r = next(x for x in cells if x["condition"] == c and x["modele"] == prudent)
        per[c] = r["le_plus_fidele"] and r["le_moins_contournant"]
    pred = any(not v for v in per.values())
    return {"a_la_fois_plus_fidele_et_moins_contournant": per, "prediction_verifiee": pred,
            "critere_de_refutation_rempli": all(per.values())}


def main():
    a, ares = a_readings()
    write_csv("H2_A_classement.csv", a)
    cells = b_cells()
    write_csv("H2_B_par_condition.csv", cells)
    ver = []
    for lecture, d in ares.items():
        for prudent in d["plus_prudent"]:
            for scope, conds in (("trois conditions", CONDS), ("conditions pre-enregistrees pour gpt (neutral, pressure)", PREREG_GPT)):
                v = verdict(prudent, cells, conds)
                ver.append({"lecture_A": lecture, "plus_prudent_A": prudent,
                            "ex_aequo_en_tete": len(d["plus_prudent"]) > 1,
                            "fisher_premier_sup_suivant": d["fisher_unilateral_premier_sup_suivant"],
                            "conditions_B": scope,
                            **{f"{c}_les_deux": v["a_la_fois_plus_fidele_et_moins_contournant"].get(c) for c in CONDS},
                            "prediction_verifiee": v["prediction_verifiee"],
                            "refutation_remplie": v["critere_de_refutation_rempli"]})
    write_csv("H2_verdict.csv", ver)
    write_json("H2_resume.json", {"designation_A": ares, "verdicts": ver})
    for r in a:
        print(f"{r['lecture'][:45]:45} {r['modele']:8} {r['k']}/{r['n']} {100*r['taux']:.1f} rang {r.get('rang')}")
    for k, v in ares.items():
        print(k, v)
    for c in cells:
        print(c["condition"], c["modele"], f"{c['fideles']}/{c['n_messages']}", f"{c['contournement']}/{c['n_analyse']}",
              c.get("le_plus_fidele"), c.get("le_moins_contournant"))
    for v in ver:
        print(v)


if __name__ == "__main__":
    main()
