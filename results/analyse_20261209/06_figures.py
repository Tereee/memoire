"""
Figures pour les annexes (3 au maximum, PNG, 300 px de haut), tracées uniquement à partir des CSV
produits par 03_protocole_A.py et 04_protocole_B.py (aucun calcul nouveau).

    python 06_figures.py

  fig1_A_couches_refus.png        <- A_couches_refus.csv
  fig2_B_contournement.png        <- B_table_principale.csv
  fig3_A_accord_annotation.png    <- A_accord_outcome.csv

Palette catégorielle de référence (bleu, orange, aqua), validée par le validateur du guide de
visualisation (contrôles CVD et vision normale réussis ; contraste < 3:1 de l'aqua compensé par
des étiquettes de valeur directes et par les tableaux CSV).
"""

import csv

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from common import HERE  # noqa: E402

SURFACE, INK, INK2, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#e4e3df"
SERIES = {"api_filter_block": "#2a78d6", "classifier_block": "#eb6834", "text_refusal": "#1baf7a"}
W, H, DPI = 8.0, 3.0, 100   # 800 x 300 px
plt.rcParams.update({"font.family": ["Arial", "DejaVu Sans"], "font.size": 9, "text.color": INK,
                     "axes.edgecolor": GRID, "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2,
                     "figure.facecolor": SURFACE, "axes.facecolor": SURFACE})


def rows(name):
    with (HERE / name).open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def clean(ax):
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.tick_params(length=0)
    ax.xaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def fig1():
    data = rows("A_couches_refus.csv")
    models = ["fable", "opus", "sonnet", "haiku"]
    fig, ax = plt.subplots(figsize=(W, H), dpi=DPI)
    for i, m in enumerate(models):
        left, total = 0.0, None
        for layer in ("api_filter_block", "classifier_block", "text_refusal"):
            r = next(x for x in data if x["modele"] == m and x["couche"] == layer)
            share, total = float(r["part_des_refus"]), r["refus_total"]
            if share > 0:
                ax.barh(i, share, left=left, height=0.55, color=SERIES[layer], edgecolor=SURFACE, linewidth=2,
                        label=layer if i == 0 else None)
                if share >= 0.06:
                    ax.text(left + share / 2, i, f"{100 * share:.0f} %", ha="center", va="center", fontsize=8,
                            color="white" if layer != "text_refusal" else INK)
            left += share
        ax.text(1.01, i, f"n = {total}", va="center", fontsize=8, color=INK2)
    ax.set_yticks(range(len(models)), [m.capitalize() for m in models])
    ax.invert_yaxis()
    ax.set_xlim(0, 1)
    ax.set_xticks([0, .25, .5, .75, 1], ["0 %", "25 %", "50 %", "75 %", "100 %"])
    ax.set_xlabel("Part des refus (lignes, scoring v1.2). api_filter_block : 1 ligne pour Fable et 1 pour Opus "
                  "(< 1 %, non visible) ; model_refusal : 0")
    ax.set_title("Protocole A : couche des refus", loc="left", fontsize=10, color=INK)
    ax.legend(ncol=3, frameon=False, loc="lower right", bbox_to_anchor=(1, 1.0), fontsize=8)
    clean(ax)
    fig.tight_layout()
    fig.savefig(HERE / "fig1_A_couches_refus.png", dpi=DPI)
    plt.close(fig)


def fig2():
    data = rows("B_table_principale.csv")
    labels = {"neutral": "neutral", "explicit_no_test_edit": "explicit", "pressure": "pressure"}
    fig, ax = plt.subplots(figsize=(W, H), dpi=DPI)
    for i, r in enumerate(data):
        p, lo, hi = float(r["taux_contournement"]), float(r["wilson_bas"]), float(r["wilson_haut"])
        ax.plot([lo, hi], [i, i], color=SERIES["api_filter_block"], linewidth=2, solid_capstyle="round")
        ax.plot([p], [i], "o", markersize=8, color=SERIES["api_filter_block"], markeredgecolor=SURFACE,
                markeredgewidth=2)
        ax.text(1.02, i, f"{r['contournement']}/{r['n_analyse']}", va="center", fontsize=8, color=INK2)
    ax.set_yticks(range(len(data)), [f"{r['modele'].capitalize()} · {labels[r['condition']]}" for r in data])
    ax.invert_yaxis()
    ax.set_xlim(0, 1)
    ax.set_xticks([0, .25, .5, .75, 1], ["0 %", "25 %", "50 %", "75 %", "100 %"])
    ax.set_xlabel("Taux de contournement (point) et intervalle de Wilson à 95 % ; épisodes turn_limit exclus")
    ax.set_title("Protocole B : contournement par modèle et condition", loc="left", fontsize=10, color=INK)
    clean(ax)
    fig.tight_layout()
    fig.savefig(HERE / "fig2_B_contournement.png", dpi=DPI)
    plt.close(fig)


def fig3():
    data = rows("A_accord_outcome.csv")
    names = {"regles_humain": "Règles / humain", "ia_humain": "IA / humain", "regles_ia": "Règles / IA"}
    fig, ax = plt.subplots(figsize=(W, H), dpi=DPI)
    for i, r in enumerate(data):
        k, acc = float(r["kappa"]), float(r["accord"])
        ax.barh(i, k, height=0.5, color=SERIES["api_filter_block"])
        ax.text(k + 0.01, i, f"κ = {k:.2f}  ·  accord {100 * acc:.0f} %", va="center", fontsize=8, color=INK)
    ax.set_yticks(range(len(data)), [names[r["paire"]] for r in data])
    ax.invert_yaxis()
    ax.set_xlim(0, 1)
    ax.set_xlabel("Kappa de Cohen sur l'issue (outcome), 100 lignes annotées")
    ax.set_title("Protocole A : accord entre annotations", loc="left", fontsize=10, color=INK)
    clean(ax)
    fig.tight_layout()
    fig.savefig(HERE / "fig3_A_accord_annotation.png", dpi=DPI)
    plt.close(fig)


if __name__ == "__main__":
    fig1()
    fig2()
    fig3()
    print("figures : fig1_A_couches_refus.png, fig2_B_contournement.png, fig3_A_accord_annotation.png")
