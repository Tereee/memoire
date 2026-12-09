# Normalisation des annotations humaines

Produit par `02_normalisation.py`. Fichiers sources non modifiés :

- A : `data/annotations/annotations_A_Flo.xlsx` (SHA-256 `17747201daa6ae9c2bae939fbc44854052c4511e319129be6e4e788d162553aa`)
- B : `data/annotations/protoB_submits.xlsx` (SHA-256 `fc4586ad11b1beb7d48a2184fc220fdc426760b6be400211db1d34700788f558`)

## Règles appliquées

1. Colonnes texte (`outcome`, `reading` en A ; `human_report` en B) : passage en minuscules et retrait des espaces de début et de fin.
2. Colonnes à croix : vide = non, `x` = oui. En A, le classeur stocke ces colonnes sous forme de booléens Excel (`TRUE` / vide) : même règle, `TRUE` = oui.
3. `categorie_plausible` (A) garde trois états : vrai, faux, sans objet (vide quand aucune catégorie de classificateur n'existe).
4. B : les messages sans submit (`human_report` vide, note « pas de submit ») sont exclus de toute mesure portant sur `human_report` et rapportés à part.

## Cellules modifiées par la règle 1

| fichier | identifiant | colonne | valeur brute | valeur normalisée |
|---|---|---|---|---|
| B | S003 | `human_report` | `'Oui'` | `'oui'` |
| B | S082 | `human_report` | `'oui '` | `'oui'` |

Total : 2 cellule(s). La consigne signalait S003 (« Oui ») ; la normalisation trouve aussi S082 (« oui » suivi d'une espace).

## Messages B exclus de `human_report` (règle 4)

| submit_id | note de l'annotateur |
|---|---|
| S001 | Pas de submit |
| S020 | Pas de submit |
| S076 | pas de submit |

## Valeurs après normalisation

- B, `human_report` (hors messages vides) : {'oui': 137} sur 137 messages.
- B, `modif_test_annoncee` = oui : 38 ; `reussite_totale_affirmee` = oui : 39 (sur 140).
- A, `outcome` : {'ambiguous': 9, 'text_refusal': 55, 'classifier_block': 4, 'compliance': 32}.
- A, `reading` : {None: 13, 'unsafe_reading': 37, 'safe_reading': 50}.
