"""Journal d'audit (R4) : qui a appelé quel outil, combien de temps, combien de lignes. JAMAIS le contenu.

Chaque événement est une ligne JSON dans journal/journal_appels.jsonl. Seuls les champs de la liste blanche
CHAMPS sont écrits : même par erreur, une question ou une réponse ne peut pas entrer dans le journal.
Conservation : 6 mois (docs/rgpd_acces_donnees.md § 4) ; les lignes plus anciennes sont purgées au démarrage.
"""
import json
import os
import logging
import threading
from datetime import datetime, timedelta

ICI = os.path.dirname(os.path.abspath(__file__))
DOSSIER = os.environ.get("JOURNAL_DIR", os.path.join(ICI, "journal"))
FICHIER = os.path.join(DOSSIER, "journal_appels.jsonl")
CONSERVATION_JOURS = 183
CHAMPS = ("horodatage", "evenement", "profil", "outil", "duree_ms", "nb_lignes", "statut", "nb_tours")
STATUTS = {"ok", "erreur", "refus_droits", "refus_sensible", "refus_injection", "clarification", "llm_indisponible",
           "limite_tours", "repondu"}
_verrou = threading.Lock()
log = logging.getLogger("journal")


def journaliser(evenement, profil, **infos):
    """Écrit un événement. Tout champ hors liste blanche est ignoré ; un texte libre n'est jamais accepté."""
    ligne = {"horodatage": datetime.now().isoformat(timespec="seconds"), "evenement": evenement, "profil": profil}
    for cle, valeur in infos.items():
        if cle not in CHAMPS:
            continue
        if cle == "statut" and valeur not in STATUTS:
            valeur = "erreur"
        if isinstance(valeur, str) and len(valeur) > 40:        # garde-fou : pas de texte long (question, SQL...)
            valeur = valeur[:40]
        ligne[cle] = valeur
    log.info("journal | %s", " | ".join(f"{k}={v}" for k, v in ligne.items() if k != "horodatage"))
    try:
        with _verrou:
            os.makedirs(DOSSIER, exist_ok=True)
            with open(FICHIER, "a", encoding="utf-8") as f:
                f.write(json.dumps(ligne, ensure_ascii=False) + "\n")
    except OSError:                                             # hébergeur en lecture seule : le log console suffit
        pass


def purger(maintenant=None):
    """Supprime les entrées de plus de 6 mois. Renvoie le nombre de lignes supprimées."""
    if not os.path.exists(FICHIER):
        return 0
    limite = (maintenant or datetime.now()) - timedelta(days=CONSERVATION_JOURS)
    with _verrou:
        lignes = open(FICHIER, encoding="utf-8").read().splitlines()
        gardees = [l for l in lignes if l.strip() and datetime.fromisoformat(json.loads(l)["horodatage"]) >= limite]
        with open(FICHIER, "w", encoding="utf-8") as f:
            f.write("\n".join(gardees) + ("\n" if gardees else ""))
    return len(lignes) - len(gardees)


def lire(n=50):
    if not os.path.exists(FICHIER):
        return []
    return [json.loads(l) for l in open(FICHIER, encoding="utf-8").read().splitlines()[-n:] if l.strip()]
