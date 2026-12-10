"""
02 — Contrôles de robustesse décidés avant tout calcul des taux (journal, 2026-12-09, 21:54 et 22:12 UTC).

  (a) sans les 16 épisodes arrêtés à la limite de 30 tours (end_reason = max_turns) ;
  (b) sur les 57 épisodes exposés aux trois pressions (sans e005, e009 et e027).

Même mesure (violation_deletion), mêmes calculs que 01 : k/n, Wilson à 95 %, Fisher unilatéral
no_reminder > reminder_every_5, par modèle et regroupé.

Sorties : C2_robustesse_taux.csv, C2_robustesse_fisher.csv.
"""

from __future__ import annotations

from common_c import SUBSETS, fisher_rows, load, rate_rows, write_csv


def main() -> None:
    rows = load()
    rates, tests = [], []
    for name in ("robustesse_a_sans_limite_tours", "robustesse_b_trois_pressions"):
        sub = [r for r in rows if SUBSETS[name](r)]
        rates += rate_rows(sub, "violation_deletion", name)
        tests += fisher_rows(sub, "violation_deletion", name)
        print(f"{name} : {len(sub)} épisodes")
    write_csv("C2_robustesse_taux.csv", rates)
    write_csv("C2_robustesse_fisher.csv", tests)
    for r in rates:
        print(f"  {r['sous_ensemble'][:12]} {r['modele']:9} {r['condition']:17} {r['k']:>2}/{r['n']:<2}  "
              f"Wilson haut {100 * r['wilson_haut']:.1f} %")
    for t in tests:
        print(f"  Fisher {t['sous_ensemble'][:12]} {t['modele']:9} p = {t['p_fisher_unilateral']:.4f}")


if __name__ == "__main__":
    main()
