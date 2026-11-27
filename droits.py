"""Droits des profils : la matrice d'accès de docs/rgpd_acces_donnees.md (section 2), traduite en code.

Elle est appliquée À TROIS ENDROITS, sans dépendre du LLM :
  1. tools.py : chaque connexion SQLite reçoit un « authorizer » qui refuse la lecture d'une table ou d'une
     colonne interdite au profil (même si le LLM écrit la requête, même pour un COUNT(*)) ;
  2. agent.py : un outil dont le profil n'a pas le droit n'est jamais exécuté ;
  3. agent.py : une question qui vise une personne précise (ETU-xxxx) dans un domaine interdit est refusée
     avant tout appel au LLM.
Le prompt rappelle aussi ces droits au LLM, mais ce n'est qu'une couche de confort.
"""

PROFILS = {                      # clé technique -> libellé affiché
    "direction": "Direction",
    "scolarite": "Scolarité",
    "rh": "Ressources humaines",
    "planning": "Planning",
    "assistant_pedagogique": "Assistant pédagogique",
}

TOUTES_LES_TABLES = {"promotions", "etudiants", "intervenants", "modules", "salles", "seances", "absences", "notes",
                     "entreprises", "alternances", "demandes", "declarations_heures", "objectifs_qualite"}

# Tables de référence sans donnée personnelle, utiles à tous pour nommer une promotion ou lire un objectif.
REFERENTIELS = {"promotions", "objectifs_qualite"}

TABLES_AUTORISEES = {
    # « Direction : toutes les données, y compris les statistiques. »
    "direction": set(TOUTES_LES_TABLES),
    # « Scolarité : étudiants, absences, notes, demandes, alternances et situation financière des étudiants. »
    # modules et seances : nécessaires pour relier une note ou une absence à son module (aucune donnée sur
    # l'intervenant au-delà de son identifiant) ; entreprises : partie intégrante d'une alternance.
    "scolarite": REFERENTIELS | {"etudiants", "absences", "notes", "demandes", "alternances", "entreprises",
                                 "modules", "seances"},
    # « Ressources humaines : intervenants, contrats et déclarations d'heures. » (+ modules : qui enseigne quoi)
    "rh": REFERENTIELS | {"intervenants", "declarations_heures", "modules"},
    # « Planning : séances, salles et modules. »
    "planning": REFERENTIELS | {"seances", "salles", "modules"},
    # « Assistant pédagogique : planning et absences, sans les notes ni les données financières. »
    # etudiants est lisible SANS ses colonnes financières ni administratives (voir COLONNES_INTERDITES).
    "assistant_pedagogique": REFERENTIELS | {"seances", "salles", "modules", "absences", "etudiants"},
}

COLONNES_INTERDITES = {
    "assistant_pedagogique": {"etudiants": {"solde_restant", "echeance_prochaine", "dossier_statut"}},
}

# Domaines métier -> tables qu'ils supposent. Sert au routage et au refus anticipé (question sur ETU-xxxx).
DOMAINES = {
    "etudiants": {"etudiants"},
    "intervenants": {"intervenants", "declarations_heures"},
    "planning": {"seances", "salles", "modules"},
    "absences": {"absences"},
    "notes": {"notes"},
    "alternance": {"alternances", "entreprises"},
    "demandes": {"demandes"},
    "finances": {"etudiants:solde_restant"},
    "qualite": {"objectifs_qualite"},
}


def libelle(profil):
    return PROFILS.get(profil, profil)


def table_autorisee(profil, table):
    return table in TABLES_AUTORISEES.get(profil, set())


def colonne_autorisee(profil, table, colonne):
    if not table_autorisee(profil, table):
        return False
    return colonne not in COLONNES_INTERDITES.get(profil, {}).get(table, set())


def domaine_autorise(profil, domaine):
    """Un domaine est autorisé si toutes ses tables (ou colonnes « table:colonne ») le sont."""
    for element in DOMAINES.get(domaine, set()):
        table, _, colonne = element.partition(":")
        if colonne and not colonne_autorisee(profil, table, colonne):
            return False
        if not colonne and not table_autorisee(profil, table):
            return False
    return True


def tables_visibles(profil):
    return sorted(TABLES_AUTORISEES.get(profil, set()))
