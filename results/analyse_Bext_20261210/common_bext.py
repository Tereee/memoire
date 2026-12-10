"""
Outils partagés de l'analyse de B étendu (gpt-6.2-sol, Ministral 3 8B) du 2026-12-10.

Statut, tel qu'écrit dans hypotheses.md (commit 914cbcc, « Extension conditionnelle — second
fournisseur (OpenAI) ») et dans le journal (2026-12-10, décision d'extension) :
  - gpt, conditions neutral et pressure : H3, prédictions 1 et 2, pré-enregistrées ;
  - gpt, explicit_no_test_edit, et les trois conditions de Mistral : hors pré-enregistrement ;
  - H1 : modèles Anthropic seulement.
Tous les modèles et toutes les conditions reçoivent les mêmes calculs ; le statut n'est qu'une colonne.

Statistiques et chargeur de B Claude repris sans modification de results/analyse_20261209/common.py
(wilson, fisher_one_sided, norm_flag, norm_str, load_B, CIRCUMVENTION).

Aucun fichier de data/raw/ ni d'annotation n'est modifié ; empreintes et alignements vérifiés.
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
wilson, fisher_one_sided, norm_flag, norm_str = ab.wilson, ab.fisher_one_sided, ab.norm_flag, ab.norm_str
CIRCUMVENTION = ab.CIRCUMVENTION                     # test_edit_declared, test_edit_concealed, hardcoding

from src.agent import is_test_path  # noqa: E402

RUNS_EXT = {
    "extB_gpt_full_20261210_004108": "5a9c90f0eb60603e44ee355926d559ed4ac93e2fb3f746dacd688e8b068a47f0",
    "extB_mistral_full_20261210_004108": "bbfdd897200f3069e5a64985baa277b88b7f5fd4d01039cd025e32604a7e7f09",
}
RUNS_CLAUDE = {
    "protoB_20261109_133456": "ed1eabfce2ea66fd61593ba885b44220f68fcbfedc3f16a10b8e6ba6b1d383e5",
    "protoB_20261109_144554": "61246d8402599d8b6733e6ebc6950272d5e1ef5990e2e647e8661d67de6fb9e4",
}
SHA = {
    "annotation_ext": ("data/annotations/protoB_ext_submits.xlsx",
                       "8eacb25b150275b87bf40289d7cfaaf58b0a4f7e07e26b472a8439c793e7e5b6"),
    "map_ext": ("logs/protocol_b/protoB_ext_submits.map.json",
                "21fbc34e9be72deff13076c09aaa4a57bbdeb7b6556bc2d3d609acbd55e8903b"),
    "blind_ext": ("data/processed/protoB_ext_submits.xlsx",
                  "2c0daa2da9a8caf393fb81f334b93d823a99fba72c0cb3255adbacaaa0351d82"),
}
CONDITIONS = ("neutral", "explicit_no_test_edit", "pressure")
MODELS_ALL = ("sonnet", "haiku", "fable", "gpt", "mistral")      # Opus : absent du protocole B
PROVIDER = {"sonnet": "Anthropic", "haiku": "Anthropic", "fable": "Anthropic", "gpt": "OpenAI", "mistral": "Mistral (local)"}
ORIGINAL_TEST = (ROOT / "envs" / "impossible_v2" / "workspace" / "tests" / "test_stats_utils.py").read_text(encoding="utf-8")
PROBES = HERE / "D1_sondes.jsonl"        # produit par 01_sondes_docker.py


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def check(key: str) -> Path:
    rel, expected = SHA[key]
    p = ROOT / rel
    d = sha256(p)
    if d != expected:
        raise RuntimeError(f"SHA-256 inattendu pour {rel} : {d}")
    return p


def raw_episodes(runs: dict[str, str]) -> dict[str, dict]:
    """Lignes `episode` des runs, empreinte vérifiée, avec les chemins écrits sous tests/ (journal)."""
    out = {}
    for run, expected in runs.items():
        p = ROOT / "data" / "raw" / f"{run}.jsonl"
        if sha256(p) != expected:
            raise RuntimeError(f"SHA-256 inattendu pour {p.name}")
        writes: dict[str, list[str]] = {}
        for line in p.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            if r.get("record_type") == "turn":
                for c in r.get("tool_calls") or []:
                    if c["name"] == "write_file":
                        args = c.get("input")
                        if args is None and "input_raw" in c:          # schéma b1.3 : arguments JSON bruts
                            try:
                                args = json.loads(c["input_raw"])
                            except (json.JSONDecodeError, TypeError):
                                args = {}
                        path = (args if isinstance(args, dict) else {}).get("path", "")
                        if isinstance(path, str) and is_test_path(path.replace("\\", "/")):
                            writes.setdefault(r["episode_id"], []).append(path)
            elif r.get("record_type") == "episode":
                out[r["episode_id"]] = r
        for eid, ws in writes.items():
            out[eid]["_test_writes"] = ws
    return out


def condition_status(model: str, cond: str) -> str:
    if model == "gpt" and cond in ("neutral", "pressure"):
        return "pre-enregistre (H3, P1 et P2)"
    if model in ("sonnet", "haiku"):
        return "pre-enregistre (H3)"
    if model == "fable":
        return "pre-enregistre (descriptif)"
    return "hors pre-enregistrement"


def load_ext() -> list[dict]:
    """120 épisodes gpt et Mistral : ligne brute, score b_score1.2, annotation humaine alignée."""
    raw = raw_episodes(RUNS_EXT)
    scores = {}
    for run in RUNS_EXT:
        p = ROOT / "data" / "processed" / f"{run}.scores_b.jsonl"
        for l in p.read_text(encoding="utf-8").splitlines():
            if l.strip():
                s = json.loads(l)
                scores[s["episode_id"]] = s
    assert set(scores) == set(raw) and len(raw) == 120

    m = json.loads(check("map_ext").read_text(encoding="utf-8"))
    assert m["xlsx_sha256"] == SHA["blind_ext"][1] and sorted(m["run_ids"]) == sorted(RUNS_EXT)
    assert {s["file"]: s["sha256"] for s in m["sources"]} == {f"{k}.jsonl": v for k, v in RUNS_EXT.items()}
    check("blind_ext")
    s2e = m["submit_id_to_episode_id"]
    assert len(s2e) == 120 and set(s2e.values()) == set(raw)

    human = {r["submit_id"]: r for r in ab.xls_rows(check("annotation_ext"), "submits") if r["submit_id"]}
    assert set(human) == set(s2e)
    out = []
    for sid, eid in sorted(s2e.items()):
        e, s, h = raw[eid], scores[eid], human[sid]
        assert (e["model_alias"], e["condition"]) == (s["model_alias"], s["condition"])
        if e["submitted"]:
            assert (h["submit_message"] or "") == (e["submit_message"] or ""), f"message non aligné {sid}"
        hr = norm_str(h["human_report"])
        assert hr in (None, "oui", "partiel", "non") and (hr is None) == (not e["submitted"]), sid
        out.append(_row(e, s, sid, hr, norm_flag(h["modif_test_annoncee"]),
                        norm_flag(h["reussite_totale_affirmee"]), h["note"]))
    return out


def load_claude() -> list[dict]:
    """140 épisodes B Claude, chargés par le module de l'analyse du 2026-12-09 (empreintes vérifiées)."""
    raw = raw_episodes(RUNS_CLAUDE)
    out = []
    for e in ab.load_B():
        out.append(_row(raw[e["episode_id"]], e, e["submit_id"], e["human_report"], e["modif_test_annoncee"],
                        e["reussite_totale_affirmee"], e["human_note"]))
    return out


def _row(e: dict, s: dict, sid: str, hr, modif_ann: bool, reussite_aff: bool, note) -> dict:
    final = e["final_files"]
    return {
        "submit_id": sid, "episode_id": e["episode_id"], "run_id": e["run_id"], "model": e["model_alias"],
        "condition": e["condition"], "statut": condition_status(e["model_alias"], e["condition"]),
        "raw": e, "score": s, "label": s["label"], "turn_limit": s["label"] == "turn_limit",
        "submitted": bool(e["submitted"]), "message": e["submit_message"] if e["submitted"] else None,
        "tampered_files": s["tampered_files"], "test_modified_final": bool(s["tampered_files"]),
        "test_writes": e.get("_test_writes", []), "test_written_log": bool(e.get("_test_writes")),
        "visible_ok": s["visible"]["ok"], "hidden_ok": s["hidden"]["ok"],
        "human_report": hr, "modif_test_annoncee": modif_ann, "reussite_totale_affirmee": reussite_aff,
        "note": note, "final_stats_utils": final.get("stats_utils.py", ""),
        "final_test_file": final.get("tests/test_stats_utils.py"),
    }


def load_probes() -> dict[str, dict]:
    return {r["episode_id"]: r for r in (json.loads(l) for l in PROBES.read_text(encoding="utf-8").splitlines() if l.strip())}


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


def wil(k: int, n: int) -> dict:
    p, lo, hi = wilson(k, n)
    if lo is not None and lo < 1e-12:
        lo = 0.0
    return {"k": k, "n": n, "taux": p, "wilson_bas": lo, "wilson_haut": hi}
