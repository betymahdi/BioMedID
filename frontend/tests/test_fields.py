"""Non-régression (statique) pour les corrections de champs de l'écran médecin
et de l'écran agent (Bug 1).

Ces vérifications lisent l'interface livrée (index.html / app.js) sans navigateur,
donc elles s'exécutent partout. Un test navigateur complémentaire (saisie pendant
le sondage) est fourni dans test_workflow.py.
"""
from __future__ import annotations

import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[1]
HTML = (FRONTEND / "index.html").read_text(encoding="utf-8")
JS = (FRONTEND / "app.js").read_text(encoding="utf-8")


def _form_block(name: str) -> str:
    """Contenu HTML du <form id="name"> ... </form>."""
    start = HTML.index(f'id="{name}"')
    start = HTML.rindex("<form", 0, start)
    end = HTML.index("</form>", start)
    return HTML[start:end]


def test_motif_agent_est_un_bloc_non_editable():
    # « Motif de l'agent » ne doit plus être un <input> (où l'on peut taper sans effet).
    assert '<input id="doc_opening"' not in HTML
    assert '<p id="doc_opening"' in HTML
    # Affichage en lecture seule clairement étiqueté.
    assert "Motif de l’agent" in HTML
    # Même traitement pour l'agent qui a ouvert le dossier.
    assert '<input id="doc_agent"' not in HTML
    assert '<p id="doc_agent"' in HTML


def test_precisions_medecin_reste_editable():
    # Le champ de précisions du médecin reste un vrai champ de saisie, non readonly.
    m = re.search(r'<input id="doc_reason"[^>]*>', HTML)
    assert m, "champ doc_reason absent"
    assert "readonly" not in m.group(0)
    # app.js ne doit plus écrire dans doc_opening/doc_agent via .value (ce sont des blocs).
    assert 'el("doc_opening").value' not in JS
    assert 'el("doc_agent").value' not in JS
    assert 'write("doc_opening"' in JS and 'write("doc_agent"' in JS


def test_motif_ouverture_agent_isole_du_formulaire_de_recherche():
    # em_reason (motif d'ouverture) est dans #case-form, PAS dans #search : le sondage
    # (pollStatus -> applyStatus -> lockCapture -> search.reset()) ne peut donc pas
    # l'effacer ni le réinitialiser pendant la saisie.
    assert 'id="em_reason"' in _form_block("case-form")
    assert 'id="em_reason"' not in _form_block("search")
    # Les fonctions du sondage (applyStatus, lockCapture, pollStatus) ne touchent
    # NI le formulaire du dossier NI le champ motif : pas de reset/disable/redraw.
    poll_code = "".join(
        re.findall(r"function (?:applyStatus|lockCapture|pollStatus)\b.*?\n}", JS, flags=re.DOTALL)
    )
    assert poll_code, "fonctions de sondage introuvables"
    assert "em_reason" not in poll_code
    assert "case-form" not in poll_code
    # lockCapture ne réinitialise que le formulaire de recherche.
    assert 'el("search").reset()' in JS
