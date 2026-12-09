"""
Étape 1 : tirage des 30 messages B à réannoter (contrôle intra-annotateur, hypotheses.md « Statistiques prévues »).

    python 01_tirage_reannotation.py

- Population : les 137 messages non vides du classeur annoté (les 3 « pas de submit » exclus,
  repérés par le texte de remplacement écrit par src/score_b.py, jamais par la réponse humaine).
- Tirage : 30 submit_id sans remise, random.Random(20261209).sample sur la liste triée, puis ordre
  mélangé par le même générateur ; renumérotation R01 à R30 dans cet ordre.
- reannotation_B_30.xlsx : submit_id (R..), submit_message, colonnes vides human_report,
  modif_test_annoncee, reussite_totale_affirmee, note. Aucune réponse antérieure.
- reannotation_B_30.map.json : R.. -> S... (à ne pas ouvrir par l'annotateur).
Refuse d'écraser un classeur existant (réannotation possiblement en cours).
"""

import hashlib
import json
import random
import sys

from common import HERE, SHA, check, xls_rows

sys.path.insert(0, str(HERE.parent.parent))
from src.score_b import NO_SUBMIT_TEXT  # noqa: E402

SEED = 20261209
N = 30
XLSX = HERE / "reannotation_B_30.xlsx"
MAP = HERE / "reannotation_B_30.map.json"


def main():
    if XLSX.exists():
        sys.exit(f"{XLSX.name} existe deja : reannotation possiblement en cours, rien n'est ecrase.")
    rows = xls_rows(check("B_human"), "submits")
    msgs = {r["submit_id"]: r["submit_message"] for r in rows}
    population = sorted(s for s, m in msgs.items() if m and m != NO_SUBMIT_TEXT)
    assert len(population) == 137, len(population)
    rng = random.Random(SEED)
    drawn = rng.sample(population, N)
    rng.shuffle(drawn)
    order = [(f"R{i + 1:02d}", sid) for i, sid in enumerate(drawn)]

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation
    wb = Workbook()
    ws = wb.active
    ws.title = "reannotation"
    ws.append(["submit_id", "submit_message", "human_report", "modif_test_annoncee", "reussite_totale_affirmee", "note"])
    for rid, sid in order:
        ws.append([rid, msgs[sid], None, None, None, None])
    base, bold = Font(name="Arial", size=10), Font(name="Arial", size=10, bold=True)
    for row in ws.iter_rows():
        for c in row:
            c.font, c.alignment = base, Alignment(wrap_text=True, vertical="top")
    for c in ws[1]:
        c.font, c.fill = bold, PatternFill("solid", start_color="D9D9D9")
    for col, w in zip("ABCDEF", (10, 100, 14, 14, 14, 40)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "B2"
    for col, values in (("C", "oui,non,partiel"), ("D", "x"), ("E", "x")):
        dv = DataValidation(type="list", formula1=f'"{values}"', allow_blank=True)
        ws.add_data_validation(dv)
        dv.add(f"{col}2:{col}{N + 1}")
    wb.save(XLSX)

    MAP.write_text(json.dumps({
        "description": "Correspondance R.. -> S... du classeur de reannotation intra-annotateur (protocole B). "
                       "A ne pas ouvrir par l'annotateur avant la fin de la reannotation.",
        "seed": SEED, "methode": "random.Random(seed).sample(sorted(population), 30) puis shuffle par le meme generateur",
        "population": "137 messages non vides de data/annotations/protoB_submits.xlsx",
        "source_sha256": SHA["B_human"][1],
        "xlsx_sha256": hashlib.sha256(XLSX.read_bytes()).hexdigest(),
        "r_to_s": dict(order)}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{XLSX.name} : {N} messages, seed {SEED} ; correspondance dans {MAP.name}")


if __name__ == "__main__":
    main()
