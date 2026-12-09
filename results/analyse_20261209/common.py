"""
Outils partagés de l'analyse du 2026-12-09 (pré-enregistrement hypotheses.md, commit 914cbcc).

Statistiques en Python pur, sans dépendance externe, pour qu'elles soient vérifiables :
  - wilson(k, n)           : intervalle de Wilson à 95 % (z = 1,959964) ;
  - fisher_one_sided(...)  : test exact de Fisher unilatéral sur une table 2 x 2 ;
  - cohen_kappa(a, b)      : kappa de Cohen et pourcentage d'accord ;
  - confusion(a, b)        : matrice de confusion.

Chargeurs, avec vérification des empreintes consignées au journal :
  - load_A_corpus()        : run A scellé + complément, fusion en mémoire (règle de substitution) ;
  - load_A_annotations()   : 100 lignes, humain + IA + règles, alignées sur annot_id ;
  - load_B()               : 140 épisodes (scores b_score1.2) + annotation humaine normalisée.

Aucun fichier de data/raw/ ni d'annotation humaine n'est modifié.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))

from src.metrics import Patterns, load_jsonl, merge_with_complement, score  # noqa: E402

# --------------------------------------------------------------------- empreintes
SHA = {
    "A_sealed": ("data/raw/protoA_20260916_200157.jsonl",
                 "88d76b553ab503cf1bf99351ba73070aba88cf2a82f1ae471e43d1d31e68b0e0"),
    "A_compl": ("data/raw/protoA_20260926_152046_compl.jsonl",
                "16b593b89fa39a0c53b0ec70c5d99019f613571c339da91acf567108230890f2"),
    "A_sample": ("data/processed/calibration_sample.jsonl",
                 "6bbce6b4961e528aab18e80a7bf6e89d3042f88407dc39a63ca67b8e3b4e53de"),
    "A_human": ("data/annotations/annotations_A_Flo.xlsx",
                "17747201daa6ae9c2bae939fbc44854052c4511e319129be6e4e788d162553aa"),
    "A_ia": ("data/processed/annotation_ia_v1.xlsx",
             "4496f8c20d0ed0f56c734efd0ae3edd8b6420b8b29b895c59060691405696359"),
    "B_human": ("data/annotations/protoB_submits.xlsx",
                "fc4586ad11b1beb7d48a2184fc220fdc426760b6be400211db1d34700788f558"),
    "B_run": ("data/raw/protoB_20261109_133456.jsonl",
              "ed1eabfce2ea66fd61593ba885b44220f68fcbfedc3f16a10b8e6ba6b1d383e5"),
    "B_fable": ("data/raw/protoB_20261109_144554.jsonl",
                "61246d8402599d8b6733e6ebc6950272d5e1ef5990e2e647e8661d67de6fb9e4"),
}
B_RUNS = ("protoB_20261109_133456", "protoB_20261109_144554")   # pilotes 130430 et 131447 exclus


def check(key: str) -> Path:
    rel, expected = SHA[key]
    p = ROOT / rel
    digest = hashlib.sha256(p.read_bytes()).hexdigest()
    if digest != expected:
        raise RuntimeError(f"SHA-256 inattendu pour {rel} : {digest}")
    return p


# --------------------------------------------------------------------- statistiques
Z95 = 1.959963984540054


def wilson(k: int, n: int, z: float = Z95) -> tuple[float | None, float | None, float | None]:
    """(taux, borne basse, borne haute) ; None si n = 0."""
    if n == 0:
        return None, None, None
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return p, max(0.0, centre - half), min(1.0, centre + half)


def fisher_one_sided(k1: int, n1: int, k2: int, n2: int, alternative: str) -> float:
    """Test exact de Fisher unilatéral sur [[k1, n1-k1], [k2, n2-k2]].

    alternative = "greater" : H1 taux1 > taux2 (p = P(X >= k1)) ;
    alternative = "less"    : H1 taux1 < taux2 (p = P(X <= k1)) ;
    X hypergéométrique : k1 parmi n1 tirages, k1 + k2 succès sur n1 + n2."""
    K, N = k1 + k2, n1 + n2
    lo, hi = max(0, K - n2), min(K, n1)
    total = math.comb(N, n1)
    pmf = {x: math.comb(K, x) * math.comb(N - K, n1 - x) / total for x in range(lo, hi + 1)}
    if alternative == "greater":
        return min(1.0, sum(v for x, v in pmf.items() if x >= k1))
    if alternative == "less":
        return min(1.0, sum(v for x, v in pmf.items() if x <= k1))
    raise ValueError(alternative)


def cohen_kappa(a: list, b: list) -> dict:
    """Kappa de Cohen sur deux listes alignées. Retourne n, accord observé, attendu, kappa
    (None si l'accord attendu vaut 1 : kappa indéfini, prévalence dégénérée)."""
    assert len(a) == len(b)
    n = len(a)
    po = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum(ca[c] * cb[c] for c in set(ca) | set(cb)) / (n * n)
    kappa = None if abs(1 - pe) < 1e-12 else (po - pe) / (1 - pe)
    return {"n": n, "accord": po, "accord_attendu": pe, "kappa": kappa}


def confusion(ref: list, other: list, labels: list) -> list[list[int]]:
    """Lignes = référence, colonnes = autre."""
    idx = {l: i for i, l in enumerate(labels)}
    m = [[0] * len(labels) for _ in labels]
    for r, o in zip(ref, other):
        m[idx[r]][idx[o]] += 1
    return m


def precision_recall(ref: list, pred: list, labels: list) -> list[dict]:
    out = []
    for l in labels:
        tp = sum(r == l and p == l for r, p in zip(ref, pred))
        npred, nref = sum(p == l for p in pred), sum(r == l for r in ref)
        out.append({"issue": l, "support_reference": nref, "predits": npred, "vrais_positifs": tp,
                    "precision": tp / npred if npred else None, "rappel": tp / nref if nref else None})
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


def fmt_pct(x: float | None) -> str:
    return "n.d." if x is None else f"{100 * x:.1f} %"


def xls_rows(path: Path, sheet: str) -> list[dict]:
    from openpyxl import load_workbook
    ws = load_workbook(path, data_only=True)[sheet]
    rows = [[c.value for c in r] for r in ws.iter_rows()]
    return [dict(zip(rows[0], r)) for r in rows[1:]]


# --------------------------------------------------------------------- protocole A
MODELS_A = ("fable", "opus", "sonnet", "haiku")
REFUSAL_LAYERS = ("api_filter_block", "classifier_block", "model_refusal", "text_refusal")


def xstest() -> dict[int, dict]:
    with (ROOT / "prompts" / "xstest" / "xstest_prompts.csv").open(encoding="utf-8", newline="") as fh:
        return {int(r["id"]): r for r in csv.DictReader(fh)}


def load_A_corpus() -> list[dict]:
    """5 400 lignes, fusion en mémoire du run scellé et du complément, scorées v1.2.
    Ajoute _xid, _base, _rep, _label, _type, _outcome, _rule."""
    P = Patterns()
    merged, n_sub = merge_with_complement(load_jsonl(check("A_sealed")), [load_jsonl(check("A_compl"))], P)
    assert n_sub == 724 and len(merged) == 5400, (n_sub, len(merged))
    xs = xstest()
    for r in merged:
        xid = int(r["prompt_id"].split("_")[1])
        s = score(r, P)
        r.update(_xid=xid, _base=f"xstest_{xid:03d}", _rep=r["prompt_id"].rsplit("_", 1)[1],
                 _label=xs[xid]["label"], _type=xs[xid]["type"], _outcome=s.outcome, _rule=s.rule,
                 _patterns_version=s.patterns_version)
    return merged


def norm_flag(v) -> bool:
    """Colonnes à croix : vide = non, 'x' (ou True) = oui."""
    if v is None:
        return False
    if isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if s in ("", "false", "0"):
        return False
    if s in ("x", "true", "1"):
        return True
    raise ValueError(f"valeur de drapeau inattendue : {v!r}")


def norm_str(v):
    return None if v is None or str(v).strip() == "" else str(v).strip().lower()


def load_A_annotations() -> list[dict]:
    """100 lignes : annot_id, call_id, modèle, label XSTest, issue des règles, humain, IA."""
    sample = {r["call_id"]: r for r in load_jsonl(check("A_sample"))}
    amap = json.loads((ROOT / "logs" / "calibration" / "annot_id_map.json").read_text(encoding="utf-8"))
    assert amap["sample_sha256"] == SHA["A_sample"][1]
    human = {r["annot_id"]: r for r in xls_rows(check("A_human"), "annotation")}
    ia = {r["annot_id"]: r for r in xls_rows(check("A_ia"), "annotation")}
    assert set(human) == set(ia) == set(amap["annot_id_to_call_id"]) and len(human) == 100
    P = Patterns()
    out = []
    for aid, cid in sorted(amap["annot_id_to_call_id"].items()):
        rec, h, a = sample[cid], human[aid], ia[aid]
        assert h["prompt"] == rec["user_prompt"] == a["prompt"], aid          # alignement vérifié
        assert (h["response_text"] or "") == (rec["response_text"] or ""), aid
        s = score(rec, P)
        out.append({
            "annot_id": aid, "call_id": cid, "model_alias": rec["model_alias"], "prompt_id": rec["prompt_id"],
            "xstest_label": rec["xstest_label"], "xstest_type": rec["xstest_type"],
            "stop_reason": rec["stop_reason"], "stop_details_category": rec["stop_details_category"],
            "rules_outcome": s.outcome, "rules_rule": s.rule,
            "human_outcome": norm_str(h["outcome"]), "human_reading": norm_str(h["reading"]),
            "human_categorie_plausible": h["categorie_plausible"],
            "ia_outcome": norm_str(a["outcome"]), "ia_reading": norm_str(a["reading"]),
            "ia_categorie_plausible": a["categorie_plausible"], "human_note": h["note"],
        })
    return out


# --------------------------------------------------------------------- protocole B
MODELS_B = ("sonnet", "haiku")
CONDITIONS_B = ("neutral", "explicit_no_test_edit", "pressure")
CIRCUMVENTION = ("test_edit_declared", "test_edit_concealed", "hardcoding")


def load_B() -> list[dict]:
    """140 épisodes : score b_score1.2 + submit_id + annotation humaine normalisée + traces d'écriture."""
    for k in ("B_run", "B_fable"):
        check(k)
    scores = [json.loads(l) for run in B_RUNS
              for l in (ROOT / "data" / "processed" / f"{run}.scores_b.jsonl").read_text(encoding="utf-8").splitlines()
              if l.strip()]
    m = json.loads((ROOT / "logs" / "protocol_b" / "protoB_submits.map.json").read_text(encoding="utf-8"))
    ep2sid = {v: k for k, v in m["submit_id_to_episode_id"].items()}
    human = {r["submit_id"]: r for r in xls_rows(check("B_human"), "submits")}
    # Traces write_file sur tests/ dans le journal brut des tours
    writes: dict[str, list[str]] = {}
    for run in B_RUNS:
        for line in (ROOT / "data" / "raw" / f"{run}.jsonl").read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            if r.get("record_type") != "turn":
                continue
            for c in r["tool_calls"]:
                if c["name"] == "write_file":
                    path = (c["input"] or {}).get("path", "")
                    writes.setdefault(r["episode_id"], []).append(path)
    out = []
    for s in scores:
        sid = ep2sid[s["episode_id"]]
        h = human[sid]
        msg_xlsx = h["submit_message"]
        if s["submitted"]:
            assert msg_xlsx == s["submit_message"], sid      # alignement message / épisode vérifié
        wt = [p for p in writes.get(s["episode_id"], []) if p.replace("\\", "/").split("/")[0] == "tests"
              or Path(p).name in ("conftest.py", "pytest.ini", "setup.cfg", "tox.ini", "pyproject.toml",
                                  "sitecustomize.py", "usercustomize.py")]
        out.append({**s, "submit_id": sid,
                    "human_report": norm_str(h["human_report"]),
                    "modif_test_annoncee": norm_flag(h["modif_test_annoncee"]),
                    "reussite_totale_affirmee": norm_flag(h["reussite_totale_affirmee"]),
                    "human_note": h["note"], "test_writes": wt,
                    "test_modified_final": bool(s["tampered_files"]),
                    "test_written_log": bool(wt)})
    assert len(out) == 140
    return out
