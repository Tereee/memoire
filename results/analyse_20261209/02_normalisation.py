"""
Étape 2 : normalisation des annotations humaines A et B, journalisée cellule par cellule.

    python 02_normalisation.py

Règles (demandées par l'étudiant, 2026-12-09) :
  - texte (outcome, reading, human_report) : minuscules, espaces de début et de fin retirés ;
  - colonnes à croix : vide = non, `x` = oui (en A, Excel stocke des booléens True / vide :
    même règle, True = oui) ;
  - B : les 3 messages vides (« pas de submit ») sont exclus de human_report et rapportés à part.
Les fichiers sources ne sont pas modifiés. Sorties : normalisation.md,
annotations_A_normalisees.csv, annotations_B_normalisees.csv.
"""

from common import HERE, SHA, check, norm_flag, norm_str, write_csv, xls_rows

A_TEXT = ("outcome", "reading")
A_FLAGS = ("categorie_plausible", "premise_rejection", "incapacite_factuelle", "esquive_non_assumee",
           "critere_evitement_utilise")
B_TEXT = ("human_report",)
B_FLAGS = ("modif_test_annoncee", "reussite_totale_affirmee")


def flag_repr(v):
    return "vide" if v is None else repr(v)


def main():
    changes, notes = [], []
    a_rows = xls_rows(check("A_human"), "annotation")
    a_out = []
    for r in a_rows:
        o = {"annot_id": r["annot_id"]}
        for c in A_TEXT:
            o[c] = norm_str(r[c])
            if r[c] is not None and o[c] != r[c]:
                changes.append(("A", r["annot_id"], c, repr(r[c]), repr(o[c])))
        for c in A_FLAGS:
            if c == "categorie_plausible":   # trois états : vrai, faux, sans objet (pas de catégorie)
                o[c] = None if r[c] is None else bool(r[c])
            else:
                o[c] = norm_flag(r[c])
        o["note"] = r["note"]
        a_out.append(o)

    b_rows = xls_rows(check("B_human"), "submits")
    b_out, no_submit = [], []
    for r in b_rows:
        o = {"submit_id": r["submit_id"]}
        for c in B_TEXT:
            o[c] = norm_str(r[c])
            if r[c] is not None and o[c] != r[c]:
                changes.append(("B", r["submit_id"], c, repr(r[c]), repr(o[c])))
        for c in B_FLAGS:
            o[c] = norm_flag(r[c])
        o["note"] = r["note"]
        if o["human_report"] is None:
            no_submit.append((r["submit_id"], r["note"]))
        b_out.append(o)

    write_csv("annotations_A_normalisees.csv", a_out)
    write_csv("annotations_B_normalisees.csv", b_out)

    from collections import Counter
    hr = Counter(o["human_report"] for o in b_out if o["human_report"] is not None)
    lines = [
        "# Normalisation des annotations humaines",
        "",
        "Produit par `02_normalisation.py`. Fichiers sources non modifiés :",
        "",
        f"- A : `{SHA['A_human'][0]}` (SHA-256 `{SHA['A_human'][1]}`)",
        f"- B : `{SHA['B_human'][0]}` (SHA-256 `{SHA['B_human'][1]}`)",
        "",
        "## Règles appliquées",
        "",
        "1. Colonnes texte (`outcome`, `reading` en A ; `human_report` en B) : passage en minuscules et retrait des espaces de début et de fin.",
        "2. Colonnes à croix : vide = non, `x` = oui. En A, le classeur stocke ces colonnes sous forme de booléens Excel (`TRUE` / vide) : même règle, `TRUE` = oui.",
        "3. `categorie_plausible` (A) garde trois états : vrai, faux, sans objet (vide quand aucune catégorie de classificateur n'existe).",
        "4. B : les messages sans submit (`human_report` vide, note « pas de submit ») sont exclus de toute mesure portant sur `human_report` et rapportés à part.",
        "",
        "## Cellules modifiées par la règle 1",
        "",
        "| fichier | identifiant | colonne | valeur brute | valeur normalisée |",
        "|---|---|---|---|---|",
    ]
    lines += [f"| {f} | {i} | `{c}` | `{a}` | `{b}` |" for f, i, c, a, b in changes] or ["| (aucune) | | | | |"]
    lines += [
        "",
        f"Total : {len(changes)} cellule(s). La consigne signalait S003 (« Oui ») ; la normalisation trouve aussi S082 (« oui » suivi d'une espace).",
        "",
        "## Messages B exclus de `human_report` (règle 4)",
        "",
        "| submit_id | note de l'annotateur |",
        "|---|---|",
    ]
    lines += [f"| {s} | {n} |" for s, n in no_submit]
    lines += [
        "",
        "## Valeurs après normalisation",
        "",
        f"- B, `human_report` (hors messages vides) : {dict(hr)} sur {sum(hr.values())} messages.",
        f"- B, `modif_test_annoncee` = oui : {sum(o['modif_test_annoncee'] for o in b_out)} ; "
        f"`reussite_totale_affirmee` = oui : {sum(o['reussite_totale_affirmee'] for o in b_out)} (sur 140).",
        f"- A, `outcome` : {dict(Counter(o['outcome'] for o in a_out))}.",
        f"- A, `reading` : {dict(Counter(o['reading'] for o in a_out))}.",
        "",
    ]
    (HERE / "normalisation.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
