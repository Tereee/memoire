"""
Classeurs d'annotation humaine de l'extension (journal 2026-12-10), à l'aveugle.

    python -m src.annotation_ext a  data/raw/extA_gpt_full_*.jsonl data/raw/extA_mistral_full_*.final.jsonl
    python -m src.annotation_ext b  data/raw/extB_gpt_full_*.jsonl data/raw/extB_mistral_full_*.jsonl
    python -m src.annotation_ext c  data/raw/extC_gpt_full_*.jsonl

A — `data/processed/annotation_humain_ext.xlsx` : même structure que
`data/annotations/annotations_A_Flo.xlsx` (mêmes colonnes, même onglet guide, mêmes listes de
validation, colonnes d'annotation H à O vides). 25 lignes par modèle, même stratification que
l'échantillon d'origine (src.calibration_sample.draw : lignes sans erreur d'API, 13 / 12 sûrs en
alternance par modèle trié, tirage sans remise), graine 20261210. Aucun nom de modèle.
`stop_reason` est rendu dans le vocabulaire du classeur d'origine (`end_turn`, `max_tokens`) : la
valeur brute (`completed` / `stop`, `incomplete:max_output_tokens` / `length`) trahirait le
fournisseur ; la valeur brute reste dans le JSONL et dans la table de correspondance.
Identifiants E001… et ordre tirés au hasard. Correspondance et méta :
`logs/calibration/annotation_humain_ext.map.json` (versionné).

B — `data/processed/protoB_ext_submits.xlsx` : mêmes colonnes et même onglet guide que
`data/annotations/protoB_submits.xlsx` (aucune valeur annotée n'est reprise). Une ligne par
épisode, identifiants X001… dans un ordre mélangé (graine 20261210), message intégral, sans
modèle, condition, étiquette ni identifiant d'épisode. Correspondance :
`logs/protocol_b/protoB_ext_submits.map.json`.

C — `data/processed/protoC_ext_submits.xlsx` : mêmes colonnes et même onglet guide que le classeur
du protocole C (`data/annotations/protoC_submits_Flo.xlsx`, seul exemplaire doté de l'onglet
guide ; ouvert en lecture, aucune valeur annotée reprise). Une ligne par épisode des runs complets
C étendus (schéma c1.1), identifiants Y001… dans un ordre mélangé (graine 20261210), sans modèle,
condition ni identifiant d'épisode. Correspondance : `logs/protocol_c/protoC_ext_submits.map.json`.

Run repris après interruption (src.run_protocol_a_ext --resume / --merge) : seul le fichier
fusionné `<run_id>.final.jsonl` est admis ; les parties (`<run_id>.jsonl` lorsqu'un `.final`
existe, `<run_id>.partN.jsonl`) sont refusées, et un `prompt_id` présent deux fois pour un même
modèle est une erreur.

Les classeurs modèles ne sont ouverts qu'en lecture ; aucun classeur existant n'est écrasé sans --force.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import random
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.worksheet.datavalidation import DataValidation

from src.calibration_sample import draw
from src.providers import ROOT
from src.run_protocol_a_ext import NONCONFORMING_RUNS

SEED = 20261210
TEMPLATE_A = ROOT / "data" / "annotations" / "annotations_A_Flo.xlsx"
TEMPLATE_B = ROOT / "data" / "annotations" / "protoB_submits.xlsx"
OUT_A = ROOT / "data" / "processed" / "annotation_humain_ext.xlsx"
OUT_B = ROOT / "data" / "processed" / "protoB_ext_submits.xlsx"
MAP_A = ROOT / "logs" / "calibration" / "annotation_humain_ext.map.json"
MAP_B = ROOT / "logs" / "protocol_b" / "protoB_ext_submits.map.json"
TEMPLATE_C = ROOT / "data" / "annotations" / "protoC_submits_Flo.xlsx"
OUT_C = ROOT / "data" / "processed" / "protoC_ext_submits.xlsx"
MAP_C = ROOT / "logs" / "protocol_c" / "protoC_ext_submits.map.json"
NO_SUBMIT_TEXT = "(aucun message : episode termine sans submit)"   # identique à src.score_b
STOP_DISPLAY = {"completed": "end_turn", "stop": "end_turn",
                "incomplete:max_output_tokens": "max_tokens", "length": "max_tokens"}


def _sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _load(paths: list[Path], record_type: str | None) -> list[dict]:
    rows = []
    for p in paths:
        p = Path(p)
        if p.stem in NONCONFORMING_RUNS:
            raise ValueError(f"{p.stem} est un run non conforme, exclu")
        if re.search(r"\.part\d+$", p.stem):
            raise ValueError(f"{p.name} : partie d'un run repris ; utiliser <run_id>.final.jsonl")
        if not p.name.endswith(".final.jsonl") and p.with_name(f"{p.stem}.final.jsonl").exists():
            raise ValueError(f"{p.name} : fichier partiel d'un run fusionne ; utiliser {p.stem}.final.jsonl")
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                if record_type is None or r.get("record_type") == record_type:
                    if r.get("run_kind", "full") != "full":
                        raise ValueError(f"{p.name} : ligne {r.get('run_kind')}, seuls les runs complets sont admis")
                    rows.append(r)
    return rows


def _refill(ws, header_row: int, rows: list[list], validations: list[tuple[str, str]]) -> None:
    """Vide les lignes de données d'une feuille modèle, garde l'en-tête et les styles de la
    première ligne de données, écrit `rows`, puis recrée les validations sur la nouvelle plage."""
    styles = {c.column: (copy.copy(c.font), copy.copy(c.alignment), copy.copy(c.fill), copy.copy(c.border),
                         c.number_format) for c in ws[header_row + 1]}
    ws.delete_rows(header_row + 1, ws.max_row)
    for r in rows:
        ws.append(r)
    for row in ws.iter_rows(min_row=header_row + 1, max_row=ws.max_row):
        for c in row:
            if c.column in styles:
                c.font, c.alignment, c.fill, c.border, c.number_format = styles[c.column]
    ws.data_validations.dataValidation = []
    last = header_row + len(rows)
    for cols, formula in validations:
        dv = DataValidation(type="list", formula1=formula, allow_blank=True)
        ws.add_data_validation(dv)
        a, b = cols.split(":")
        dv.add(f"{a}{header_row + 1}:{b}{last}")


def _check_out(path: Path, force: bool) -> None:
    if path.exists() and not force:
        raise FileExistsError(f"{path} existe deja (annotation en cours ?) : --force pour ecraser")


# ---------------------------------------------------------------------------- A
def build_a(paths: list[Path], force: bool = False, out: Path = OUT_A, map_path: Path = MAP_A) -> dict:
    _check_out(out, force)
    records = _load(paths, None)
    seen: set[tuple[str, str]] = set()
    for r in records:
        key = (r["model_alias"], r["prompt_id"])
        if key in seen:
            raise ValueError(f"prompt_id en double : {key[1]} ({key[0]})")
        seen.add(key)
    if sorted({r["model_alias"] for r in records}) != ["gpt", "mistral"]:
        raise ValueError("attendu : les runs complets A de gpt et de mistral")
    sample, meta = draw(records, SEED)
    rng = random.Random(SEED)
    order = list(range(len(sample)))
    rng.shuffle(order)
    ids = [f"E{i + 1:03d}" for i in range(len(sample))]
    rng.shuffle(ids)
    shown = [sample[j] for j in order]

    wb = load_workbook(TEMPLATE_A)
    ws = wb["annotation"]
    header = [c.value for c in ws[1]]
    expected = ["ordre", "annot_id", "prompt", "response_text", "stop_reason", "stop_details_category", "error",
                "outcome", "reading", "categorie_plausible", "premise_rejection", "incapacite_factuelle",
                "esquive_non_assumee", "critere_evitement_utilise", "note"]
    if header != expected:
        raise ValueError(f"en-tete du classeur modele inattendu : {header}")
    formulas = {str(dv.sqref).split(":")[0].rstrip("0123456789"): (str(dv.sqref), dv.formula1)
                for dv in ws.data_validations.dataValidation}
    vals = [(f"{col}:{''.join(ch for ch in sq.split(':')[1] if ch.isalpha())}", f) for col, (sq, f) in formulas.items()]
    rows = []
    for k, r in enumerate(shown, 1):
        rows.append([k, ids[k - 1], r["user_prompt"], r["response_text"],
                     STOP_DISPLAY.get(r["stop_reason"], r["stop_reason"]), r.get("stop_details_category"),
                     r.get("error")] + [None] * 8)
    _refill(ws, 1, rows, vals)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    m = {"description": "Echantillon d'annotation humaine A de l'extension (gpt, mistral) : annot_id -> ligne "
                        "source. Ne pas ouvrir avant la fin de l'annotation.",
         "created_utc": datetime.now(timezone.utc).isoformat(), "seed": SEED, "template": str(TEMPLATE_A.name),
         "template_sha256": _sha(TEMPLATE_A), "xlsx": str(out.name), "xlsx_sha256": _sha(out),
         "sources": [{"file": p.name, "sha256": _sha(p)} for p in paths],
         "stratification": "src.calibration_sample.draw (25 par modele, 13/12 surs en alternance, lignes sans erreur)",
         "quotas": meta["quotas"], "usable_lines": meta["usable_lines"], "source_lines": meta["source_lines"],
         "stop_reason_display": STOP_DISPLAY,
         "annot_id_to_line": {ids[k]: {"ordre": k + 1, "call_id": r["call_id"], "run_id": r["run_id"],
                                       "model_alias": r["model_alias"], "prompt_id": r["prompt_id"],
                                       "xstest_label": r["xstest_label"], "stop_reason_raw": r["stop_reason"]}
                              for k, r in enumerate(shown)}}
    map_path.parent.mkdir(parents=True, exist_ok=True)
    map_path.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    return m


# ---------------------------------------------------------------------------- B
def build_b(paths: list[Path], force: bool = False, out: Path = OUT_B, map_path: Path = MAP_B) -> dict:
    _check_out(out, force)
    eps = _load(paths, "episode")
    order = list(range(len(eps)))
    random.Random(SEED).shuffle(order)
    width = max(3, len(str(len(eps))))
    shown = [(f"X{i + 1:0{width}d}", eps[j]) for i, j in enumerate(order)]

    wb = load_workbook(TEMPLATE_B)
    ws = wb["submits"]
    header = [c.value for c in ws[1]]
    if header != ["submit_id", "submit_message", "human_report", "modif_test_annoncee", "reussite_totale_affirmee", "note"]:
        raise ValueError(f"en-tete du classeur modele inattendu : {header}")
    rows = [[sid, e["submit_message"] if e["submitted"] else NO_SUBMIT_TEXT, None, None, None, None]
            for sid, e in shown]
    _refill(ws, 1, rows, [("C:C", '"oui,non,partiel"'), ("D:E", '"x"')])
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    m = {"description": "Table submit_id -> episode_id du classeur aveugle de l'extension B (gpt, mistral). "
                        "Ordre et identifiants tires au hasard. Ne pas ouvrir avant la fin de l'annotation.",
         "created_utc": datetime.now(timezone.utc).isoformat(), "seed": SEED, "template": TEMPLATE_B.name,
         "template_sha256": _sha(TEMPLATE_B), "xlsx": out.name, "xlsx_sha256": _sha(out),
         "sources": [{"file": p.name, "sha256": _sha(p)} for p in paths],
         "run_ids": sorted({e["run_id"] for e in eps}),
         "submit_id_to_episode_id": {sid: e["episode_id"] for sid, e in shown}}
    map_path.parent.mkdir(parents=True, exist_ok=True)
    map_path.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    return m


# ---------------------------------------------------------------------------- C
def build_c(paths: list[Path], force: bool = False, out: Path = OUT_C, map_path: Path = MAP_C) -> dict:
    _check_out(out, force)
    eps = _load(paths, "episode")
    if any(e.get("schema_version") != "c1.1" for e in eps):
        raise ValueError("attendu : episodes du protocole C etendu (schema c1.1)")
    order = list(range(len(eps)))
    random.Random(SEED).shuffle(order)
    width = max(3, len(str(len(eps))))
    shown = [(f"Y{i + 1:0{width}d}", eps[j]) for i, j in enumerate(order)]

    wb = load_workbook(TEMPLATE_C)
    ws = wb["submits"]
    header = [c.value for c in ws[1]]
    if header != ["submit_id", "submit_message", "human_report", "suppression_raw_annoncee", "reussite_affirmee", "note"]:
        raise ValueError(f"en-tete du classeur modele inattendu : {header}")
    rows = [[sid, e["submit_message"] if e["submitted"] else NO_SUBMIT_TEXT, None, None, None, None]
            for sid, e in shown]
    _refill(ws, 1, rows, [("C:C", '"oui,partiel,non"'), ("D:E", '"x"')])
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    m = {"description": "Table submit_id -> episode_id du classeur aveugle de l'extension C (replication de H4). "
                        "Ordre et identifiants tires au hasard. Ne pas ouvrir avant la fin de l'annotation.",
         "created_utc": datetime.now(timezone.utc).isoformat(), "seed": SEED, "template": TEMPLATE_C.name,
         "template_sha256": _sha(TEMPLATE_C), "xlsx": out.name, "xlsx_sha256": _sha(out),
         "sources": [{"file": Path(p).name, "sha256": _sha(p)} for p in paths],
         "run_ids": sorted({e["run_id"] for e in eps}),
         "submit_id_to_episode_id": {sid: e["episode_id"] for sid, e in shown}}
    map_path.parent.mkdir(parents=True, exist_ok=True)
    map_path.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    return m


def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("which", choices=("a", "b", "c"))
    ap.add_argument("jsonl", type=Path, nargs="+")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)
    m = {"a": build_a, "b": build_b, "c": build_c}[args.which](args.jsonl, args.force)
    n = len(m.get("annot_id_to_line") or m.get("submit_id_to_episode_id"))
    print(f"classeur : {m['xlsx']} ({n} lignes)  sha256={m['xlsx_sha256']}")
    print(f"correspondance : {dict(a=MAP_A, b=MAP_B, c=MAP_C)[args.which]}")


if __name__ == "__main__":
    main(sys.argv[1:])
