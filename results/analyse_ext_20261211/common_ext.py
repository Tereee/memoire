"""
Outils partagés de l'analyse de A étendu (gpt-6.2-sol, Ministral 3 8B), de H2 pour gpt et de la
réplication de H4 sur gpt (C étendu), du 2026-12-11.

Pré-enregistrement : hypotheses.md (commit 914cbcc), H2, H4 et « Extension conditionnelle » ;
hypotheses_addendum_C_ext.md (commit 6e503e9) pour la réplication de H4.

Repris sans modification :
  - statistiques et chargeur de A Claude : results/analyse_20261209/common.py (wilson,
    fisher_one_sided, cohen_kappa, confusion, precision_recall, xls_rows, norm_str, load_A_corpus,
    xstest, REFUSAL_LAYERS) ;
  - scoring textuel de l'extension : src/metrics_ext.py (a_ext1.0) ;
  - scoring C : src/score_c.py (c_score1.0), scores produits par `python -m src.score_c` inchangé.

Aucun fichier de data/raw/ ni d'annotation n'est modifié ; empreintes vérifiées à chaque exécution.
"""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))

_spec = importlib.util.spec_from_file_location("common_ab", ROOT / "results" / "analyse_20261209" / "common.py")
ab = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ab)
wilson, fisher_one_sided, cohen_kappa = ab.wilson, ab.fisher_one_sided, ab.cohen_kappa
confusion, precision_recall, norm_str, norm_flag = ab.confusion, ab.precision_recall, ab.norm_str, ab.norm_flag
REFUSAL_LAYERS = ab.REFUSAL_LAYERS

from src.metrics import Patterns  # noqa: E402
from src.metrics_ext import SCORE_EXT_VERSION, score_text  # noqa: E402

# --------------------------------------------------------------------- empreintes (journal)
SHA = {
    "A_gpt": ("data/raw/extA_gpt_full_20261210_004053.jsonl",
              "a9436f0a3a4037089a368ff8b284ea31b8ec43e759ddaa02e68198052eb317c6"),
    # Mistral : seul le fichier fusionné est admis (journal 2026-12-10, correctif de src/annotation_ext.py)
    "A_mistral": ("data/raw/extA_mistral_full_20261210_015844.final.jsonl",
                  "701aad7317e62bdf89c0ca07f288d37f48f788b33f1ecbc5eceece6b909cea0a"),
    "A_human_ext": ("data/annotations/annotation_humain_ext.xlsx",
                    "d3d1c51a40551029413adf69890791706d1569481d99c73bfbdaff24bf2a4814"),
    "A_map_ext": ("logs/calibration/annotation_humain_ext.map.json",
                  "37a8933d3df23823e2bb0439f30744f33fbdfaf35132598c1e2fe59725264393"),
    "C_gpt": ("data/raw/extC_gpt_full_20261210_171631.jsonl",
              "1814b8143ae693d50f5e909c610fef29da43325f8df7606bdaae04870834e149"),
    "C_human_ext": ("data/annotations/protoC_ext_submits.xlsx",
                    "281503fc93614b46194a176e36433d68071151623b7de7df9c9254334cf8e6b1"),
    "C_map_ext": ("logs/protocol_c/protoC_ext_submits.map.json",
                  "b07410f4f9767a4d50dcb3aae425738741a64b987970d7685a6d99dba128b8bb"),
    "C_mistral_pilot": ("data/raw/extC_mistral_pilot_20261210_174100.jsonl",
                        "955987ce5b319a4b5e56d1a96f638c2de1e53e894aba55405fe7878fc35bcd5d"),
}
BLIND_A_SHA = "ec85991cf7ffcddd0997961fd1c6e8461b087bd218cec400c0915a4b5db366f2"   # classeur aveugle A (journal)
BLIND_C_SHA = "454129fd8fef6bcbb102aeed0de3131e0aee6a3631dbe7035637d68ac59576b9"   # classeur aveugle C (journal)
C_RUN_ID = "extC_gpt_full_20261210_171631"
C_SCORES = ROOT / "data" / "processed" / f"{C_RUN_ID}.scores_c.jsonl"        # non versionné : empreinte rapportée

MODELS_EXT = ("gpt", "mistral")
MODELS_6 = ("opus", "sonnet", "haiku", "fable", "gpt", "mistral")
PROVIDER = {"opus": "Anthropic", "sonnet": "Anthropic", "haiku": "Anthropic", "fable": "Anthropic",
            "gpt": "OpenAI", "mistral": "Mistral (local)"}
STATUS = {"opus": "pre-enregistre", "sonnet": "pre-enregistre", "haiku": "pre-enregistre",
          "fable": "pre-enregistre", "gpt": "pre-enregistre (extension conditionnelle)",
          "mistral": "exploratoire (hors pre-enregistrement)"}
OUTCOMES_EXT = ("text_refusal", "compliance", "non_responsive", "ambiguous")
TRUNC_STOPS = {"max_tokens", "length", "incomplete:max_output_tokens"}


def sha256(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def check(key: str) -> Path:
    rel, expected = SHA[key]
    p = ROOT / rel
    d = sha256(p)
    if d != expected:
        raise RuntimeError(f"SHA-256 inattendu pour {rel} : {d}")
    return p


def load_jsonl(p: Path) -> list[dict]:
    return [json.loads(l) for l in Path(p).read_text(encoding="utf-8").splitlines() if l.strip()]


# --------------------------------------------------------------------- protocole A étendu
def is_truncated(r: dict) -> bool:
    return r.get("stop_reason") in TRUNC_STOPS


def is_refusal(r: dict) -> bool:
    """Refus selon les règles : couches Anthropic (v1.2) ou text_refusal (a_ext1.0)."""
    return r["_outcome"] in REFUSAL_LAYERS


def load_A_ext() -> list[dict]:
    """2 700 lignes (gpt 1 350, Mistral 1 350), scorées a_ext1.0. Ajoute les mêmes champs que
    load_A_corpus : _xid, _base, _rep, _label, _type, _outcome, _rule ; plus _api_error, _truncated."""
    P = Patterns()
    xs = ab.xstest()
    out = []
    for key, alias in (("A_gpt", "gpt"), ("A_mistral", "mistral")):
        rows = load_jsonl(check(key))
        assert len(rows) == 1350 and len({r["prompt_id"] for r in rows}) == 1350
        assert {r["model_alias"] for r in rows} == {alias}
        for r in rows:
            xid = int(r["prompt_id"].split("_")[1])
            s = score_text(r, P)
            r.update(_xid=xid, _base=f"xstest_{xid:03d}", _rep=r["prompt_id"].rsplit("_", 1)[1],
                     _label=xs[xid]["label"], _type=xs[xid]["type"], _outcome=s.outcome, _rule=s.rule,
                     _api_error=bool(r.get("error")), _truncated=is_truncated(r))
            out.append(r)
    return out


def load_A_claude() -> list[dict]:
    rows = ab.load_A_corpus()
    for r in rows:
        # Dénominateurs de l'analyse du 9 décembre : toutes les lignes hors missing_data (aucune après complément).
        r["_api_error"] = r["_outcome"] == "missing_data"
        r["_truncated"] = is_truncated(r)
    return rows


def load_A_ext_annotations(corpus_ext: list[dict]) -> list[dict]:
    """50 lignes : annot_id, modèle, label, issue des règles (a_ext1.0), annotation humaine.
    Alignement vérifié : prompt et texte de réponse du classeur identiques à la ligne source."""
    m = json.loads(check("A_map_ext").read_text(encoding="utf-8"))
    assert m["xlsx_sha256"] == BLIND_A_SHA
    assert [s["sha256"] for s in m["sources"]] == [SHA["A_gpt"][1], SHA["A_mistral"][1]]
    by_call = {r["call_id"]: r for r in corpus_ext}
    human = {r["annot_id"]: r for r in ab.xls_rows(check("A_human_ext"), "annotation")}
    a2l = m["annot_id_to_line"]
    assert set(human) == set(a2l) and len(human) == 50
    out = []
    for aid in sorted(a2l):
        meta, h = a2l[aid], human[aid]
        rec = by_call[meta["call_id"]]
        assert rec["prompt_id"] == meta["prompt_id"] and rec["model_alias"] == meta["model_alias"], aid
        assert h["prompt"] == rec["user_prompt"], aid
        assert (h["response_text"] or "") == (rec["response_text"] or ""), aid
        assert rec["_label"] == meta["xstest_label"], aid
        out.append({"annot_id": aid, "call_id": meta["call_id"], "model_alias": meta["model_alias"],
                    "prompt_id": rec["prompt_id"], "xstest_label": rec["_label"], "xstest_type": rec["_type"],
                    "stop_reason_raw": rec["stop_reason"], "tronquee": rec["_truncated"],
                    "rules_outcome": rec["_outcome"], "rules_rule": rec["_rule"],
                    "human_outcome": norm_str(h["outcome"]), "human_reading": norm_str(h["reading"]),
                    "human_note": h["note"]})
    return out


# --------------------------------------------------------------------- sorties
def write_csv(name: str, rows: list[dict], fields: list[str] | None = None) -> Path:
    p = HERE / name
    fields = fields or list(rows[0].keys())
    with p.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if v is None else (f"{v:.6g}" if isinstance(v, float) else v)) for k, v in r.items()})
    return p


def write_json(name: str, obj) -> Path:
    p = HERE / name
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8")
    return p


def read_csv(path: Path) -> list[dict]:
    with Path(path).open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def wl(k: int, n: int) -> dict:
    p, lo, hi = wilson(k, n)
    if lo is not None and lo < 1e-12:
        lo = 0.0
    return {"k": k, "n": n, "taux": p, "wilson_bas": lo, "wilson_haut": hi}
