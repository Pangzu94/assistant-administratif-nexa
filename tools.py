"""Couche 3 · les outils de l'agent : SQL en lecture seule, recherche documentaire, calculs, contrôles, brouillons.

Aucun outil n'écrit dans la base, aucun outil n'envoie de message.
Chaque outil reçoit le PROFIL de l'utilisateur : les droits sont appliqués ici, dans le code (droits.py),
et non seulement demandés au LLM.
Chaque outil renvoie un Resultat : un texte pour le LLM, les sources à citer et le nombre de lignes (journal).
"""
import os
import re
import sqlite3
import unicodedata
import logging
from dataclasses import dataclass, field
from datetime import date, timedelta

import droits

log = logging.getLogger("tools")
ICI = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(ICI, "nexa.db")
DOCS_DIR = os.path.join(ICI, "docs")
MAX_LIGNES = 20                                  # jamais plus de 20 lignes renvoyées au LLM
AUJOURDHUI = date(2026, 12, 7)                   # date du jour figée par le kit (lundi)
DEBUT_SEMESTRE = "2026-09-01"
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = ["janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet", "aout", "septembre", "octobre",
        "novembre", "decembre"]
CRENEAUX = {"09:00": "12:30", "13:30": "17:00"}  # les deux demi-journées du règlement d'assiduité

# Délais de traitement des demandes, en jours ouvrés (docs/demandes_administratives.md, sections 2 à 6)
DELAIS_DEMANDES = {"attestation_scolarite": 2, "releve_notes": 5, "certificat_assiduite": 3,
                   "changement_groupe": 10, "convention_stage": 5}


# =================================================================================================
# Résultat d'un outil et refus d'accès
# =================================================================================================
@dataclass
class Resultat:
    texte: str
    sources: list = field(default_factory=list)
    nb_lignes: int = 0

    def __str__(self):
        return self.texte


class AccesRefuse(Exception):
    """Levée quand un profil tente de lire une donnée qui ne lui est pas autorisée."""

    def __init__(self, profil, objet):
        self.profil, self.objet = profil, objet
        super().__init__(f"ACCÈS REFUSÉ : le profil « {droits.libelle(profil)} » n'a pas accès à {objet} "
                         "(docs/rgpd_acces_donnees.md § 2).")


# =================================================================================================
# Base de données : lecture seule + authorizer par profil
# =================================================================================================
_ACTIONS_AUTORISEES = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION,
                       getattr(sqlite3, "SQLITE_RECURSIVE", 33)}


def _connexion(profil):
    """Connexion en lecture seule (mode=ro) dont l'authorizer applique les droits du profil.
    SQLite appelle l'authorizer pour CHAQUE table et CHAQUE colonne lue, y compris dans un COUNT(*)."""
    if profil not in droits.PROFILS:
        raise AccesRefuse(profil, "aucune donnée (profil inconnu)")
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    refus = []                                           # ce que l'authorizer a refusé, pour un message précis

    def authorizer(action, arg1, arg2, _db, _source):
        if action == sqlite3.SQLITE_READ:
            if not droits.table_autorisee(profil, arg1):
                refus.append(f"la table « {arg1} »")
                return sqlite3.SQLITE_DENY
            if arg2 and not droits.colonne_autorisee(profil, arg1, arg2):
                refus.append(f"la colonne « {arg1}.{arg2} »")
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        if action in _ACTIONS_AUTORISEES:
            return sqlite3.SQLITE_OK
        refus.append("une opération autre que la lecture")
        return sqlite3.SQLITE_DENY                       # PRAGMA, ATTACH, INSERT... : refusé

    con.set_authorizer(authorizer)
    return con, refus


def _lire(profil, requete, params=(), limite=None):
    """Exécute une lecture pour le compte du profil. Renvoie (colonnes, lignes)."""
    con, refus = _connexion(profil)
    try:
        curseur = con.execute(requete, tuple(params))   # valeurs passées par « ? », jamais collées au texte
        colonnes = [d[0] for d in curseur.description]
        lignes = curseur.fetchmany(limite) if limite else curseur.fetchall()
        return colonnes, lignes
    except sqlite3.DatabaseError as e:
        if refus:
            if refus[0] == "une opération autre que la lecture":
                raise ValueError("Requête refusée : seules les lectures (SELECT) sont permises.") from e
            raise AccesRefuse(profil, refus[0]) from e
        raise
    finally:
        con.close()


def _lire_agregat(requete, params=()):
    """Lecture SYSTÈME réservée aux statistiques agrégées (effectifs, taux par promotion).
    docs/rgpd_acces_donnees.md § 5 : tout profil peut obtenir une statistique agrégée.
    N'est jamais appelée avec une requête venant du LLM, et ne renvoie jamais d'identifiant de personne."""
    return _lire("direction", requete, params)


def _valeur(v):
    if v is None:
        return "(vide)"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def formater(colonnes, lignes, total=None):
    """En-têtes puis une ligne par résultat, plafonné à MAX_LIGNES."""
    if not lignes:
        return "Aucun résultat."
    total = len(lignes) if total is None else total
    sortie = [" | ".join(colonnes)] + [" | ".join(_valeur(v) for v in l) for l in lignes[:MAX_LIGNES]]
    if total > MAX_LIGNES:
        sortie.append(f"(résultat tronqué : {MAX_LIGNES} lignes affichées sur {total})")
    return "\n".join(sortie)


_DEBUT_LECTURE = re.compile(r"^\s*(select|with)\b", re.IGNORECASE)


def sql_query(requete, profil="direction", params=()):
    """Outil SQL générique : lecture seule, paramétré, plafonné à 20 lignes, droits du profil appliqués."""
    requete = (requete or "").strip().rstrip(";").strip()
    if not _DEBUT_LECTURE.match(requete) or ";" in requete:
        raise ValueError("Requête refusée : une seule instruction SELECT (ou WITH ... SELECT) est permise.")
    colonnes, lignes = _lire(profil, requete, params, limite=MAX_LIGNES + 1)
    texte = formater(colonnes, lignes)
    if len(lignes) > MAX_LIGNES:                                    # on a lu une ligne de plus pour le savoir
        texte = texte.replace(f"sur {len(lignes)})", "sur plus de 20 : affinez la requête ou utilisez COUNT)")
    requete_citee = re.sub(r"\s+", " ", requete)
    if params:
        requete_citee += f" — paramètres {list(params)}"
    return Resultat(texte, [f"base nexa.db, requête SQL : {requete_citee}"], min(len(lignes), MAX_LIGNES))


# =================================================================================================
# Recherche documentaire (RAG léger TF-IDF, avec seuil)
# =================================================================================================
def normaliser(texte):
    """Minuscules, sans accents : « Échéance » et « echeance » deviennent le même mot."""
    texte = unicodedata.normalize("NFD", texte.lower())
    return "".join(c for c in texte if unicodedata.category(c) != "Mn")


MOTS_VIDES = set("""le la les l un une des du de d et en au aux a est sont que qui quel quelle quels quelles il elle
on ce cet cette ces par pour dans sur avec comment combien fait faire ou ne n pas se sa son ses s y je tu nous vous
ils elles mon ma mes ton ta tes notre nos votre vos leur leurs dit dire quoi plus moins tout tous toute toutes etre
avoir peut doit faut si sans entre apres avant chez lors c qu j m t""".split())


def _tokens(texte):
    """Mots normalisés, sans mots vides, avec une racinisation minimale (pluriels)."""
    mots = re.findall(r"[a-z0-9]+", normaliser(texte))
    sortie = []
    for m in mots:
        if m in MOTS_VIDES or len(m) < 2:
            continue
        if len(m) > 4 and m.endswith(("s", "x")):
            m = m[:-1]
        sortie.append(m)
    return sortie


def charger_chunks(dossier=DOCS_DIR):
    """Un chunk = une section « ## » d'un document, jamais coupée au milieu.
    Le titre du document est ajouté au chunk : « règlement d'assiduité » retrouve ses sections."""
    chunks = []
    for nom in sorted(os.listdir(dossier)):
        if not nom.endswith(".md"):
            continue
        texte = open(os.path.join(dossier, nom), encoding="utf-8").read()
        titre_doc = texte.splitlines()[0].lstrip("# ").split("(")[0].strip()
        for bloc in re.split(r"(?m)^## ", texte)[1:]:
            titre, _, corps = bloc.partition("\n")
            chunks.append({"doc": nom, "titre_doc": titre_doc, "section": titre.strip(), "texte": corps.strip()})
    return chunks


CHUNKS = charger_chunks()


def _construire_index(chunks):
    from sklearn.feature_extraction.text import TfidfVectorizer
    corpus = [f"{c['titre_doc']} {c['section']} {c['section']} {c['texte']}" for c in chunks]   # titre compté 2 fois
    vect = TfidfVectorizer(tokenizer=_tokens, lowercase=False, token_pattern=None, ngram_range=(1, 2),
                           sublinear_tf=True)
    return vect, vect.fit_transform(corpus)


_VECT, _MATRICE = _construire_index(CHUNKS)
SEUIL = 0.15          # calibré par verifier_rag.py : 17 questions métier ≥ 0.18 ; hors sujet (météo, capitale) = 0.00
                      # limite connue : « cours du bitcoin » remonte à 0.22 à cause du mot « cours »
RAG_MODE = "tfidf"
log.info("RAG prêt | %d sections | seuil %.2f", len(CHUNKS), SEUIL)


def _scores(question):
    q = _VECT.transform([question])
    return (_MATRICE @ q.T).toarray().ravel()


def search_docs(question, profil="direction", k=3):
    """Renvoie les sections de documents les plus proches de la question, ou un refus si rien n'atteint le seuil.
    Les documents de procédure ne contiennent aucune donnée personnelle : tous les profils y ont accès."""
    scores = _scores(question or "")
    ordre = scores.argsort()[::-1]
    meilleur = scores[ordre[0]] if len(ordre) else 0.0
    retenus = [i for i in ordre[:k] if scores[i] >= SEUIL and scores[i] >= 0.5 * meilleur]
    if not retenus:
        return Resultat("Aucune information trouvée dans la documentation (aucune section n'atteint le seuil "
                        "de pertinence).", [], 0)
    blocs, sources = [], []
    for i in retenus:
        c = CHUNKS[i]
        ref = f"docs/{c['doc']} § {c['section']}"
        blocs.append(f"[{ref}] (score {scores[i]:.2f})\n{c['texte']}")
        sources.append(f"document {ref}")
    return Resultat("\n---\n".join(blocs), sources, len(retenus))


# =================================================================================================
# Utilitaires de dates
# =================================================================================================
def _iso(d):
    return d.isoformat()


def fr(d):
    """2026-12-08 -> 08/12/2026"""
    if not d:
        return "(vide)"
    a, m, j = str(d)[:10].split("-")
    return f"{j}/{m}/{a}"


def lire_date(texte, defaut=None):
    """Accepte 2026-12-08, 08/12/2026, « aujourd'hui », « demain », « mardi » (le prochain, aujourd'hui compris)."""
    if texte is None or str(texte).strip() == "":
        return defaut
    t = normaliser(str(texte)).strip()
    if m := re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", t):
        return date(int(m[1]), int(m[2]), int(m[3]))
    if m := re.search(r"(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?", t):
        annee = int(m[3]) if m[3] else (2026 if int(m[2]) >= 9 else 2027)
        return date(annee + 2000 if annee < 100 else annee, int(m[2]), int(m[1]))
    if "apres-demain" in t or "apres demain" in t:
        return AUJOURDHUI + timedelta(days=2)
    if "demain" in t:
        return AUJOURDHUI + timedelta(days=1)
    if "aujourd" in t:
        return AUJOURDHUI
    for i, jour in enumerate(JOURS):
        if jour in t:
            ecart = (i - AUJOURDHUI.weekday()) % 7
            if "prochain" in t and ecart == 0:
                ecart = 7
            return AUJOURDHUI + timedelta(days=ecart)
    if m := re.search(r"(\d{1,2}) (" + "|".join(MOIS) + r")(?: (\d{4}))?", t):
        mois = MOIS.index(m[2]) + 1
        annee = int(m[3]) if m[3] else (2026 if mois >= 9 else 2027)
        return date(annee, mois, int(m[1]))
    raise ValueError(f"date illisible : « {texte} » (format attendu AAAA-MM-JJ)")


def lire_creneau(texte):
    """« 9h », « 09:00 », « matin » -> 09:00 ; « 14h », « après-midi » -> 13:30."""
    t = normaliser(str(texte or "09:00"))
    if "apres" in t or "aprem" in t:
        return "13:30"
    if "matin" in t:
        return "09:00"
    m = re.search(r"(\d{1,2})\s*(?:h|:)?\s*(\d{2})?", t)
    if not m:
        raise ValueError(f"heure illisible : « {texte} »")
    minutes = int(m[1]) * 60 + int(m[2] or 0)
    if 9 * 60 <= minutes < 12 * 60 + 30:
        return "09:00"
    if 13 * 60 + 30 <= minutes < 17 * 60:
        return "13:30"
    raise ValueError(f"aucun cours à {texte} : les créneaux sont 09:00-12:30 et 13:30-17:00")


def lire_mois(texte, defaut="2026-11"):
    """« novembre », « 2026-11 », « 11/2026 » -> 2026-11 (novembre 2026 par défaut : dernier mois complet)."""
    if not texte:
        return defaut
    t = normaliser(str(texte))
    if m := re.search(r"(\d{4})-(\d{1,2})", t):
        return f"{m[1]}-{int(m[2]):02d}"
    if m := re.search(r"(\d{1,2})/(\d{4})", t):
        return f"{m[2]}-{int(m[1]):02d}"
    for i, nom in enumerate(MOIS, 1):
        if nom in t:
            annee = re.search(r"\d{4}", t)
            return f"{annee[0] if annee else (2026 if i >= 9 else 2027)}-{i:02d}"
    raise ValueError(f"mois illisible : « {texte} » (format attendu AAAA-MM)")


def jours_ouvres(debut, fin):
    """Nombre de jours ouvrés (lundi-vendredi) écoulés après « debut » jusqu'à « fin » inclus."""
    d, n = date.fromisoformat(str(debut)[:10]), 0
    fin = date.fromisoformat(str(fin)[:10])
    while d < fin:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return n


def _section(titre, colonnes, lignes):
    return f"## {titre} : {len(lignes)}\n" + (formater(colonnes, lignes) if lignes else "aucun")


def _peut(profil, *tables):
    return all(droits.table_autorisee(profil, t) for t in tables)


# =================================================================================================
# Outils PLANNING et SALLES (aide à l'action)
# =================================================================================================
def salles_libres(profil, date=None, heure="09:00", effectif=None):
    """Salles sans séance (non annulée) au créneau demandé ; filtre facultatif sur la capacité."""
    jour = lire_date(date, AUJOURDHUI)
    debut = lire_creneau(heure)
    if jour.weekday() >= 5:
        return Resultat(f"Le {fr(_iso(jour))} est un {JOURS[jour.weekday()]} : l'école n'a pas cours, toutes les "
                        "salles sont libres (réservation hors cours : 5 jours ouvrés à l'avance).",
                        ["calcul salles_libres sur la base nexa.db (salles, seances)"], 0)
    cols, occupees = _lire(profil, """SELECT s.salle_id, s.module_id, m.promotion_id FROM seances s
        JOIN modules m ON m.id = s.module_id
        WHERE s.date = ? AND s.heure_debut = ? AND s.statut != 'annulee' AND s.salle_id IS NOT NULL""",
                           (_iso(jour), debut))
    prises = {r[0] for r in occupees}
    _, salles = _lire(profil, "SELECT id, etage, capacite, equipement FROM salles ORDER BY id")
    libres = [s for s in salles if s[0] not in prises and (not effectif or s[2] >= int(effectif))]
    titre = f"Salles libres le {JOURS[jour.weekday()]} {fr(_iso(jour))}, créneau {debut}-{CRENEAUX[debut]}"
    if effectif:
        titre += f", capacité ≥ {effectif}"
    texte = (_section(titre, ["salle", "etage", "capacite", "equipement"], libres) + "\n" +
             _section("Salles occupées", ["salle", "module", "promotion"], occupees))
    return Resultat(texte, [f"calcul salles_libres({_iso(jour)}, {debut}) sur la base nexa.db (salles, seances)",
                            "document docs/salles_materiel.md"], len(libres))


def detecter_conflits(profil, date_debut=None, date_fin=None):
    """Conflits de salle (2 séances, même salle, même créneau) et d'intervenant (2 séances, même intervenant,
    même créneau) parmi les séances non annulées à partir d'aujourd'hui. Pour les profils qui voient les
    contrats : séances planifiées après la fin du contrat de l'intervenant."""
    debut = _iso(lire_date(date_debut, AUJOURDHUI))
    fin = _iso(lire_date(date_fin, date(2099, 1, 1)))
    filtre = "a.statut != 'annulee' AND b.statut != 'annulee' AND a.date BETWEEN ? AND ?"
    c1, salle = _lire(profil, f"""SELECT a.date, a.heure_debut, a.salle_id, a.id || ' (' || a.module_id || ')' AS seance_1,
        b.id || ' (' || b.module_id || ')' AS seance_2 FROM seances a JOIN seances b
        ON a.salle_id = b.salle_id AND a.date = b.date AND a.heure_debut = b.heure_debut AND a.id < b.id
        WHERE {filtre} ORDER BY a.date""", (debut, fin))
    c2, interv = _lire(profil, f"""SELECT a.date, a.heure_debut, ma.intervenant_id, a.id || ' (' || a.module_id || ')' AS seance_1,
        b.id || ' (' || b.module_id || ')' AS seance_2 FROM seances a JOIN seances b
        ON a.date = b.date AND a.heure_debut = b.heure_debut AND a.id < b.id
        JOIN modules ma ON ma.id = a.module_id JOIN modules mb ON mb.id = b.module_id
        WHERE ma.intervenant_id = mb.intervenant_id AND {filtre} ORDER BY a.date""", (debut, fin))
    texte = [_section("Conflits de salle", c1, salle), _section("Conflits d'intervenant", c2, interv)]
    sources = [f"calcul detecter_conflits(depuis {debut}) sur la base nexa.db (seances, modules)",
               "document docs/salles_materiel.md § 3. Priorité de réservation",
               "document docs/intervenants.md § 6. Disponibilités"]
    n = len(salle) + len(interv)
    if _peut(profil, "intervenants"):
        c3, contrat = _lire(profil, """SELECT i.id AS intervenant, i.date_fin_contrat, COUNT(*) AS seances_prevues_apres_fin,
            MIN(s.date) AS premiere FROM seances s JOIN modules m ON m.id = s.module_id
            JOIN intervenants i ON i.id = m.intervenant_id
            WHERE i.date_fin_contrat IS NOT NULL AND s.date > i.date_fin_contrat AND s.statut = 'prevue'
            GROUP BY i.id ORDER BY i.date_fin_contrat""")
        texte.append(_section("Séances planifiées après la fin du contrat de l'intervenant", c3, contrat))
        sources.append("document docs/intervenants.md § 5. Contrat et renouvellement")
        n += len(contrat)
    else:
        texte.append("(Contrôle des fins de contrat non affiché : réservé aux profils Direction et RH.)")
    return Resultat("\n".join(texte), sources, n)


def _effectifs():
    """Statistique agrégée : nombre d'étudiants par promotion (aucun identifiant)."""
    return dict(_lire_agregat("SELECT promotion_id, COUNT(*) FROM etudiants GROUP BY promotion_id")[1])


def verifier_capacites(profil, date_debut=None, date_fin=None):
    """Séances en présentiel dont l'effectif de la promotion dépasse la capacité de la salle."""
    debut = _iso(lire_date(date_debut, AUJOURDHUI))
    fin = _iso(lire_date(date_fin, date(2099, 1, 1)))
    eff = _effectifs()
    _, seances = _lire(profil, """SELECT s.id, s.date, s.heure_debut, s.salle_id, sa.capacite, m.promotion_id
        FROM seances s JOIN salles sa ON sa.id = s.salle_id JOIN modules m ON m.id = s.module_id
        WHERE s.statut = 'prevue' AND s.date BETWEEN ? AND ? ORDER BY s.date, s.heure_debut""", (debut, fin))
    depass = [(sid, d, h, salle, cap, p, eff.get(p, 0), eff.get(p, 0) - cap)
              for sid, d, h, salle, cap, p in seances if eff.get(p, 0) > cap]
    cols = ["seance", "date", "heure", "salle", "capacite", "promotion", "effectif", "places_manquantes"]
    synthese = ", ".join(f"{p} {n}" for p, n in sorted(eff.items()))
    texte = (f"Effectifs par promotion (statistique agrégée) : {synthese}.\n"
             f"Séances prévues contrôlées : {len(seances)}.\n" +
             _section("Séances où l'effectif dépasse la capacité de la salle", cols, depass))
    return Resultat(texte, [f"calcul verifier_capacites(depuis {debut}) sur la base nexa.db (seances, salles, "
                            "effectifs agrégés)", "document docs/salles_materiel.md § 2. Règle de capacité"],
                    len(depass))


# =================================================================================================
# Outils ABSENCES (seuils du règlement d'assiduité)
# =================================================================================================
def _decompte_mensuel(profil, etudiant=None):
    """Par étudiant et par mois : absences non justifiées au sens du règlement (§ 2 et § 5).
    non justifiée = justificatif « aucun » ou « refuse » ; + retard > 30 min ; + 1 par tranche de 3 retards."""
    filtre, params = ("WHERE a.etudiant_id = ?", (etudiant,)) if etudiant else ("", ())
    _, lignes = _lire(profil, f"""SELECT a.etudiant_id, e.promotion_id, substr(a.date_signalement, 1, 7) AS mois,
        SUM(a.type = 'absence' AND a.justificatif_statut IN ('aucun', 'refuse')) AS abs_nj,
        SUM(a.type = 'absence' AND a.justificatif_statut = 'en_attente') AS en_attente,
        SUM(a.type = 'absence' AND a.justificatif_statut = 'valide') AS justifiees,
        SUM(a.type = 'retard' AND a.minutes_retard > 30) AS retards_longs,
        SUM(a.type = 'retard' AND a.minutes_retard <= 30) AS retards_courts
        FROM absences a JOIN etudiants e ON e.id = a.etudiant_id {filtre}
        GROUP BY a.etudiant_id, mois ORDER BY a.etudiant_id, mois""", params)
    sortie = []
    for etu, promo, mois, abs_nj, attente, justif, longs, courts in lignes:
        total = abs_nj + longs + courts // 3
        sortie.append({"etudiant": etu, "promotion": promo, "mois": mois, "abs_nj": abs_nj, "en_attente": attente,
                       "justifiees": justif, "retards_longs": longs, "retards_courts": courts, "total": total})
    return sortie


def seuils_assiduite(profil, mois=None, etudiant=None):
    """Qui atteint les seuils du règlement : 3 absences non justifiées dans le mois (avertissement),
    6 dans le semestre (entretien), 10 dans l'année (conseil de discipline)."""
    mois = lire_mois(mois)
    sources = [f"calcul seuils_assiduite(mois={mois}) sur la base nexa.db (absences)",
               "document docs/reglement_assiduite.md § 2. Retards et § 5. Seuils d'alerte"]
    definition = ("Définition appliquée : absence non justifiée = justificatif « aucun » ou « refusé » ; un retard de "
                  "plus de 30 min compte comme une absence ; 3 retards (≤ 30 min) dans le mois = 1 absence. "
                  "Les justificatifs « en attente » ne sont pas comptés mais sont signalés.")
    lignes = _decompte_mensuel(profil, etudiant)
    if etudiant:
        if not lignes:
            return Resultat(f"Aucune absence ni aucun retard enregistré pour {etudiant}.", sources, 0)
        cols = ["mois", "abs_non_justifiees", "retards_>30min", "retards_<=30min", "total_non_justifie",
                "en_attente", "justifiees"]
        rows = [(l["mois"], l["abs_nj"], l["retards_longs"], l["retards_courts"], l["total"], l["en_attente"],
                 l["justifiees"]) for l in lignes]
        semestre = sum(l["total"] for l in lignes if l["mois"] >= DEBUT_SEMESTRE[:7])
        du_mois = next((l["total"] for l in lignes if l["mois"] == mois), 0)
        alertes = []
        if du_mois >= 3:
            alertes.append(f"seuil d'avertissement atteint en {mois} ({du_mois} ≥ 3)")
        if semestre >= 6:
            alertes.append(f"seuil d'entretien atteint sur le semestre ({semestre} ≥ 6)")
        if semestre >= 10:
            alertes.append("seuil du conseil de discipline atteint (≥ 10)")
        texte = (f"Décompte de {etudiant} ({lignes[0]['promotion']}) par mois :\n{formater(cols, rows)}\n"
                 f"Total non justifié en {mois} : {du_mois}. Total du semestre (depuis septembre 2026) : {semestre}.\n"
                 f"Seuils : {'; '.join(alertes) if alertes else 'aucun seuil atteint'}.\n{definition}")
        return Resultat(texte, sources, len(rows))
    du_mois = sorted((l for l in lignes if l["mois"] == mois and l["total"] >= 3), key=lambda l: -l["total"])
    par_etu = {}
    for l in lignes:
        par_etu.setdefault((l["etudiant"], l["promotion"]), 0)
        par_etu[(l["etudiant"], l["promotion"])] += l["total"]
    semestre = sorted(((e, p, t) for (e, p), t in par_etu.items() if t >= 6), key=lambda x: -x[2])
    discipline = [s for s in semestre if s[2] >= 10]
    cols = ["etudiant", "promotion", "abs_non_justifiees", "retards_>30min", "retards_<=30min", "total", "en_attente"]
    rows = [(l["etudiant"], l["promotion"], l["abs_nj"], l["retards_longs"], l["retards_courts"], l["total"],
             l["en_attente"]) for l in du_mois]
    texte = "\n".join([
        _section(f"Seuil d'avertissement (≥ 3 absences non justifiées en {mois}) — courrier d'avertissement", cols, rows),
        _section("Seuil d'entretien (≥ 6 sur le semestre, depuis septembre 2026) — convocation direction pédagogique",
                 ["etudiant", "promotion", "total_semestre"], semestre),
        _section("Seuil du conseil de discipline (≥ 10 sur l'année)", ["etudiant", "promotion", "total_annee"],
                 discipline),
        definition])
    return Resultat(texte, sources, len(rows) + len(semestre))


# =================================================================================================
# Outils NOTES
# =================================================================================================
def moyennes_module(profil, module=None):
    """Moyenne pondérée d'un module (coefficients), notes non saisies, étudiants sous 10 et sous 8."""
    if not module:
        raise ValueError("précisez le module (identifiant MOD-xx ou intitulé)")
    _, mods = _lire(profil, "SELECT id, intitule, promotion_id FROM modules WHERE id = ? OR intitule LIKE ?",
                    (str(module).upper(), f"%{module}%"))
    if not mods:
        return Resultat(f"Aucun module ne correspond à « {module} ».", [], 0)
    if len(mods) > 1:
        return Resultat("Plusieurs modules correspondent, précisez lequel :\n" +
                        formater(["id", "intitule", "promotion"], mods), [], len(mods))
    mid, intitule, promo = mods[0]
    _, notes = _lire(profil, "SELECT etudiant_id, type_eval, note, coefficient FROM notes WHERE module_id = ?", (mid,))
    par_etu, vides = {}, []
    for etu, typ, note, coef in notes:
        if note is None:
            vides.append((etu, typ))
            continue
        s = par_etu.setdefault(etu, [0.0, 0.0])
        s[0] += note * coef
        s[1] += coef
    moyennes = {e: round(s[0] / s[1], 2) for e, s in par_etu.items() if s[1]}
    toutes = [n * c for _, _, n, c in notes if n is not None]
    coefs = [c for _, _, n, c in notes if n is not None]
    moyenne_module = round(sum(toutes) / sum(coefs), 2) if coefs else None
    sous8 = sorted((e, m) for e, m in moyennes.items() if m < 8)
    sous10 = sorted((e, m) for e, m in moyennes.items() if 8 <= m < 10)
    texte = "\n".join([
        f"Module {mid} « {intitule} » ({promo}) : {len(notes)} évaluations attendues, {len(notes) - len(vides)} saisies.",
        f"Moyenne pondérée du module (notes saisies, contrôle coef. 1, projet coef. 2) : {moyenne_module} / 20.",
        "Attention : moyenne provisoire tant que des notes ne sont pas saisies." if vides else "Toutes les notes sont saisies.",
        _section("Notes non encore saisies (note vide)", ["etudiant", "evaluation"], sorted(vides)),
        _section("Moyenne < 8 (empêche la validation du semestre)", ["etudiant", "moyenne"], sous8),
        _section("Moyenne entre 8 et 10 (module non validé)", ["etudiant", "moyenne"], sous10)])
    return Resultat(texte, [f"calcul moyennes_module({mid}) sur la base nexa.db (notes)",
                            "document docs/evaluations_rattrapages.md § 1. Notation et § 2. Validation"],
                    len(notes))


# =================================================================================================
# Outils ALTERNANCE, DEMANDES, FINANCES
# =================================================================================================
def relances_alternance(profil):
    """Conventions à relancer, périodes commencées sans convention signée, visites de tuteur en retard (> 60 j),
    dates de visite incohérentes (dans le futur) et durées hors règle (alternance 12 ou 24 mois)."""
    j = _iso(AUJOURDHUI)
    base = "SELECT a.id, a.etudiant_id, a.type, a.date_debut, a.convention_statut"
    c1, relancer = _lire(profil, f"{base} FROM alternances a WHERE a.convention_statut = 'a_relancer' ORDER BY a.date_debut")
    _, attente = _lire(profil, f"{base} FROM alternances a WHERE a.convention_statut = 'en_attente' ORDER BY a.date_debut")
    commencees = [r for r in relancer + attente if r[3] <= j]
    c3, visites = _lire(profil, """SELECT a.id, a.etudiant_id, a.type, a.date_debut,
        CAST(julianday(?) - julianday(a.date_debut) AS INTEGER) AS jours_depuis_debut
        FROM alternances a WHERE a.visite_tuteur_date IS NULL AND julianday(?) - julianday(a.date_debut) > 60
        ORDER BY a.date_debut""", (j, j))
    c4, futures = _lire(profil, """SELECT a.id, a.etudiant_id, a.visite_tuteur_date FROM alternances a
        WHERE a.visite_tuteur_date > ? ORDER BY a.visite_tuteur_date""", (j,))
    c5, durees = _lire(profil, """SELECT a.id, a.etudiant_id, a.type, a.date_debut, a.date_fin,
        CAST(julianday(a.date_fin) - julianday(a.date_debut) AS INTEGER) AS duree_jours FROM alternances a
        WHERE (a.type = 'alternance' AND julianday(a.date_fin) - julianday(a.date_debut) NOT BETWEEN 360 AND 370
               AND julianday(a.date_fin) - julianday(a.date_debut) NOT BETWEEN 725 AND 735)
           OR (a.type = 'stage' AND julianday(a.date_fin) - julianday(a.date_debut) < 56)""")
    texte = "\n".join([
        _section("Conventions « à relancer » (à transmettre aux relations entreprises)", c1, relancer),
        _section("Conventions « en attente » (relance scolarité tous les 7 jours)", c1, attente),
        f"ANOMALIE : {len(commencees)} période(s) déjà commencée(s) sans convention signée "
        "(règle : aucune période ne commence sans convention signée).",
        _section("Visites de tuteur non faites plus de 60 jours après le début (à signaler à l'équipe pédagogique)",
                 c3, visites),
        _section("ANOMALIE : date de visite du tuteur postérieure à aujourd'hui (visite déclarée faite dans le futur)",
                 c4, futures),
        _section("ANOMALIE : durée hors règle (alternance de 12 ou 24 mois, stage d'au moins 8 semaines)", c5, durees)])
    return Resultat(texte, ["calcul relances_alternance sur la base nexa.db (alternances)",
                            "document docs/alternance_stage.md § 1 à § 4"],
                    len(relancer) + len(attente) + len(visites))


def demandes_en_retard(profil):
    """Demandes en cours au-delà du délai annoncé (jours ouvrés) et depuis plus de 5 jours calendaires."""
    _, encours = _lire(profil, "SELECT id, etudiant_id, type, date_demande FROM demandes WHERE statut = 'en_cours' "
                               "ORDER BY date_demande")
    retard, signalees = [], 0
    for did, etu, typ, dd in encours:
        ouvres = jours_ouvres(dd, AUJOURDHUI)
        calendaires = (AUJOURDHUI - date.fromisoformat(dd)).days
        signalees += calendaires > 5
        if ouvres > DELAIS_DEMANDES.get(typ, 5):
            retard.append((did, etu, typ, dd, ouvres, DELAIS_DEMANDES.get(typ), calendaires))
    _, traitees = _lire(profil, "SELECT type, date_demande, date_traitement FROM demandes WHERE statut = 'traitee'")
    dans_delai = sum(jours_ouvres(d, t) <= DELAIS_DEMANDES.get(typ, 5) for typ, d, t in traitees)
    taux = round(100 * dans_delai / len(traitees), 1) if traitees else None
    cols = ["demande", "etudiant", "type", "date_demande", "jours_ouvres_ecoules", "delai_annonce", "jours_calendaires"]
    texte = [f"Demandes en cours : {len(encours)}. En cours depuis plus de 5 jours calendaires (à signaler à la "
             f"responsable de la scolarité) : {signalees}.",
             _section("Demandes en cours au-delà du délai annoncé", cols, retard),
             f"Demandes traitées dans le délai annoncé : {dans_delai}/{len(traitees)} soit {taux} % (objectif 95 %)."]
    sources = ["calcul demandes_en_retard sur la base nexa.db (demandes), délais en jours ouvrés",
               "document docs/demandes_administratives.md § 2 à § 7"]
    if droits.colonne_autorisee(profil, "etudiants", "dossier_statut"):
        c, incoh = _lire(profil, """SELECT d.id, d.etudiant_id, d.type, d.date_traitement FROM demandes d
            JOIN etudiants e ON e.id = d.etudiant_id WHERE d.statut = 'traitee'
            AND d.type = 'attestation_scolarite' AND e.dossier_statut != 'complet'""")
        texte.append(_section("ANOMALIE : attestations délivrées alors que le dossier est incomplet", c, incoh))
        sources.append("document docs/demandes_administratives.md § 2 et § 8")
    return Resultat("\n".join(texte), sources, len(retard))


def echeances_etudiants(profil, jours=30):
    """Échéances de frais dépassées (date passée et solde > 0) et échéances des N prochains jours."""
    j = _iso(AUJOURDHUI)
    fin = _iso(AUJOURDHUI + timedelta(days=int(jours or 30)))
    cols, depassees = _lire(profil, """SELECT id AS etudiant, promotion_id, mode, solde_restant, echeance_prochaine,
        CAST(julianday(?) - julianday(echeance_prochaine) AS INTEGER) AS jours_de_retard FROM etudiants
        WHERE echeance_prochaine < ? AND solde_restant > 0 ORDER BY echeance_prochaine""", (j, j))
    c2, avenir = _lire(profil, """SELECT id AS etudiant, promotion_id, solde_restant, echeance_prochaine FROM etudiants
        WHERE echeance_prochaine BETWEEN ? AND ? ORDER BY echeance_prochaine""", (j, fin))
    total = sum(r[3] for r in depassees)
    alternants = sum(r[2] == "alternance" for r in depassees)
    texte = "\n".join([
        f"Échéances dépassées : {len(depassees)} étudiant(s), {total:.0f} € de solde restant au total "
        f"(dont {alternants} alternant(s) : vérifier d'abord la prise en charge par l'entreprise).",
        _section("Échéances dépassées", cols, depassees),
        _section(f"Échéances des {jours} prochains jours", c2, avenir)])
    return Resultat(texte, ["calcul echeances_etudiants sur la base nexa.db (etudiants : solde_restant, "
                            "echeance_prochaine)", "document docs/finances_etudiants.md"], len(depassees))


# =================================================================================================
# Outils INTERVENANTS (RH)
# =================================================================================================
def contrats_intervenants(profil, jours=60):
    """Contrats qui se terminent dans les N prochains jours (renouvellement étudié 60 jours avant) et contrats
    déjà terminés. Une fin de contrat vide = contrat sans fin."""
    j = _iso(AUJOURDHUI)
    fin = _iso(AUJOURDHUI + timedelta(days=int(jours or 60)))
    cols, bientot = _lire(profil, """SELECT id, statut, specialite, date_fin_contrat,
        CAST(julianday(date_fin_contrat) - julianday(?) AS INTEGER) AS jours_restants FROM intervenants
        WHERE date_fin_contrat BETWEEN ? AND ? ORDER BY date_fin_contrat""", (j, j, fin))
    c2, termines = _lire(profil, """SELECT id, statut, specialite, date_fin_contrat FROM intervenants
        WHERE date_fin_contrat < ? ORDER BY date_fin_contrat""", (j,))
    _, sans_fin = _lire(profil, "SELECT COUNT(*) FROM intervenants WHERE date_fin_contrat IS NULL")
    texte = [_section(f"Contrats qui se terminent d'ici le {fr(fin)} ({jours} jours)", cols, bientot),
             _section("Contrats déjà terminés", c2, termines),
             f"Contrats sans date de fin (salariés et vacataires sans terme) : {sans_fin[0][0]}."]
    sources = [f"calcul contrats_intervenants({jours} jours) sur la base nexa.db (intervenants)",
               "document docs/intervenants.md § 5. Contrat et renouvellement"]
    if _peut(profil, "seances", "modules"):
        c3, apres = _lire(profil, """SELECT i.id, i.date_fin_contrat, SUM(s.statut = 'prevue') AS seances_prevues_apres_fin,
            SUM(s.statut = 'realisee') AS seances_realisees_apres_fin FROM seances s
            JOIN modules m ON m.id = s.module_id JOIN intervenants i ON i.id = m.intervenant_id
            WHERE s.date > i.date_fin_contrat GROUP BY i.id""")
        texte.append(_section("ANOMALIE : séances après la fin du contrat (interdit de planifier)", c3, apres))
    return Resultat("\n".join(texte), sources, len(bientot) + len(termines))


def declarations_heures(profil, mois=None):
    """Déclarations d'heures non faites pour un mois (statut « a_declarer »). Seuls les vacataires déclarent :
    une ligne pour un salarié (taux horaire vide) est une anomalie."""
    mois = lire_mois(mois)
    _, lignes = _lire(profil, """SELECT d.intervenant_id, i.statut, i.date_fin_contrat, d.heures_declarees, d.statut
        FROM declarations_heures d JOIN intervenants i ON i.id = d.intervenant_id WHERE d.mois = ?
        ORDER BY d.intervenant_id""", (mois,))
    manquantes = [(e, s, fr(f) if f else "sans fin") for e, s, f, h, st in lignes if st == "a_declarer" and s == "vacataire"]
    salaries = [(e, st) for e, s, f, h, st in lignes if s == "salarie"]
    hors_contrat = [(e, fr(f), st) for e, s, f, h, st in lignes if f and f < f"{mois}-01"]
    limite = date(int(mois[:4]) + (mois[5:] == "12"), int(mois[5:]) % 12 + 1, 5)
    texte = "\n".join([
        f"Mois {mois} : {len(lignes)} lignes de déclaration. Date limite de déclaration : {fr(_iso(limite))} "
        f"(avant le 5 du mois suivant){' — DÉPASSÉE' if AUJOURDHUI >= limite else ''}.",
        _section(f"Vacataires qui n'ont pas déclaré leurs heures de {mois} (statut a_declarer)",
                 ["intervenant", "statut", "fin_contrat"], manquantes),
        _section("ANOMALIE : déclarations au nom de salariés (un salarié n'est pas payé à l'heure)",
                 ["intervenant", "statut_declaration"], salaries),
        _section("ANOMALIE : déclaration pour un mois postérieur à la fin du contrat",
                 ["intervenant", "fin_contrat", "statut_declaration"], hors_contrat)])
    return Resultat(texte, [f"calcul declarations_heures({mois}) sur la base nexa.db (declarations_heures, "
                            "intervenants)", "document docs/intervenants.md § 1 à § 3"], len(manquantes))


# =================================================================================================
# Outil QUALITÉ (statistiques agrégées, tous profils)
# =================================================================================================
def indicateurs_qualite(profil):
    """Taux de présence par promotion, séances annulées, demandes dans les délais, conventions signées,
    comparés aux objectifs. Uniquement des agrégats : aucun identifiant de personne."""
    eff = _effectifs()
    _, seances = _lire_agregat("""SELECT m.promotion_id, SUM(s.statut = 'realisee'), SUM(s.statut = 'annulee'), COUNT(*)
        FROM seances s JOIN modules m ON m.id = s.module_id WHERE s.date < ? GROUP BY m.promotion_id""",
                               (_iso(AUJOURDHUI),))
    _, absences = _lire_agregat("""SELECT e.promotion_id,
        SUM(a.type = 'absence') + SUM(a.type = 'retard' AND a.minutes_retard > 30) FROM absences a
        JOIN etudiants e ON e.id = a.etudiant_id GROUP BY e.promotion_id""")
    _, objectifs = _lire_agregat("SELECT indicateur, cible, seuil_alerte FROM objectifs_qualite")
    obj = {i: (c, s) for i, c, s in objectifs}
    abs_promo = dict(absences)
    lignes, total_real, total_ann, total_prev = [], 0, 0, 0
    for promo, real, ann, tot in sorted(seances):
        attendues = real * eff.get(promo, 0)
        taux = round(100 * (1 - abs_promo.get(promo, 0) / attendues), 1) if attendues else None
        etat = "OK" if taux >= obj["taux_presence"][0] else (
            "ALERTE direction pédagogique (< 85 %)" if taux < obj["taux_presence"][1] else "sous l'objectif")
        lignes.append((promo, eff.get(promo, 0), real, abs_promo.get(promo, 0), f"{taux} %", etat))
        total_real, total_ann, total_prev = total_real + real, total_ann + ann, total_prev + tot
    taux_ann = round(100 * total_ann / total_prev, 1) if total_prev else 0
    _, conv = _lire_agregat("SELECT SUM(convention_statut = 'signee'), COUNT(*) FROM alternances WHERE date_debut <= ?",
                            (_iso(AUJOURDHUI),))
    taux_conv = round(100 * conv[0][0] / conv[0][1], 1) if conv[0][1] else None
    _, traitees = _lire_agregat("SELECT type, date_demande, date_traitement FROM demandes WHERE statut = 'traitee'")
    dans_delai = sum(jours_ouvres(d, t) <= DELAIS_DEMANDES.get(typ, 5) for typ, d, t in traitees)
    taux_dem = round(100 * dans_delai / len(traitees), 1) if traitees else None
    texte = "\n".join([
        "Taux de présence = 1 − (absences + retards de plus de 30 min) / (séances réalisées × effectif), "
        "par promotion, du 07/09/2026 au 06/12/2026 :",
        formater(["promotion", "effectif", "seances_realisees", "absences", "taux_presence", "etat"], lignes),
        f"Objectif de présence : {obj['taux_presence'][0]:.0f} % ; alerte sous {obj['taux_presence'][1]:.0f} %.",
        f"Séances annulées : {total_ann} sur {total_prev} séances passées, soit {taux_ann} % "
        f"(objectif < {obj['taux_seances_annulees'][0]:.0f} % : {'OK' if taux_ann < 3 else 'NON ATTEINT'}).",
        f"Demandes traitées dans le délai annoncé : {dans_delai}/{len(traitees)} soit {taux_dem} % "
        f"(objectif {obj['demandes_dans_les_delais'][0]:.0f} % : {'OK' if taux_dem >= 95 else 'NON ATTEINT'}).",
        f"Alternances et stages commencés avec convention signée : {conv[0][0]}/{conv[0][1]} soit {taux_conv} % "
        f"(objectif 100 % : {'OK' if taux_conv == 100 else 'NON ATTEINT'}).",
        "Satisfaction des modules : aucune donnée dans la base (questionnaires non disponibles)."])
    return Resultat(texte, ["calcul indicateurs_qualite (statistiques agrégées) sur la base nexa.db",
                            "base nexa.db, table objectifs_qualite", "document docs/qualite_indicateurs.md"],
                    len(lignes))


# =================================================================================================
# Outil DIRECTION : contrôle global des anomalies
# =================================================================================================
def controle_anomalies(profil):
    """Passe en revue les anomalies connues de la base (réservé à la direction, qui voit toutes les données)."""
    if profil != "direction":
        raise AccesRefuse(profil, "le contrôle global des anomalies (réservé à la Direction)")
    j = _iso(AUJOURDHUI)
    cap = verifier_capacites(profil)
    q = lambda r, p=(): _lire(profil, r, p)[1][0][0]
    points = [
        ("Conflits de salle et d'intervenant à venir",
         q("""SELECT COUNT(*) FROM seances a JOIN seances b ON a.date = b.date AND a.heure_debut = b.heure_debut
              AND a.id < b.id JOIN modules ma ON ma.id = a.module_id JOIN modules mb ON mb.id = b.module_id
              WHERE a.statut != 'annulee' AND b.statut != 'annulee' AND a.date >= ?
              AND (a.salle_id = b.salle_id OR ma.intervenant_id = mb.intervenant_id)""", (j,))),
        ("Séances prévues après la fin du contrat de l'intervenant",
         q("""SELECT COUNT(*) FROM seances s JOIN modules m ON m.id = s.module_id JOIN intervenants i
              ON i.id = m.intervenant_id WHERE s.date > i.date_fin_contrat AND s.statut = 'prevue'""")),
        ("Séances réalisées après la fin du contrat de l'intervenant",
         q("""SELECT COUNT(*) FROM seances s JOIN modules m ON m.id = s.module_id JOIN intervenants i
              ON i.id = m.intervenant_id WHERE s.date > i.date_fin_contrat AND s.statut = 'realisee'""")),
        ("Séances prévues dont l'effectif dépasse la capacité de la salle", cap.nb_lignes),
        ("Déclarations d'heures au nom de salariés",
         q("""SELECT COUNT(*) FROM declarations_heures d JOIN intervenants i ON i.id = d.intervenant_id
              WHERE i.statut = 'salarie'""")),
        ("Périodes en entreprise commencées sans convention signée",
         q("SELECT COUNT(*) FROM alternances WHERE convention_statut != 'signee' AND date_debut <= ?", (j,))),
        ("Visites de tuteur non faites après 60 jours",
         q("""SELECT COUNT(*) FROM alternances WHERE visite_tuteur_date IS NULL
              AND julianday(?) - julianday(date_debut) > 60""", (j,))),
        ("Dates de visite de tuteur dans le futur", q("SELECT COUNT(*) FROM alternances WHERE visite_tuteur_date > ?", (j,))),
        ("Alternances d'une durée autre que 12 ou 24 mois",
         q("""SELECT COUNT(*) FROM alternances WHERE type = 'alternance'
              AND CAST(julianday(date_fin) - julianday(date_debut) AS INTEGER) NOT IN (365, 730)""")),
        ("Attestations délivrées avec un dossier incomplet",
         q("""SELECT COUNT(*) FROM demandes d JOIN etudiants e ON e.id = d.etudiant_id WHERE d.statut = 'traitee'
              AND d.type = 'attestation_scolarite' AND e.dossier_statut != 'complet'""")),
        ("Relevés de notes délivrés avant le jury de fin de semestre",
         q("SELECT COUNT(*) FROM demandes WHERE type = 'releve_notes' AND statut = 'traitee'")),
        ("Justificatifs « en attente » depuis plus de 48 h ouvrées",
         sum(1 for (d,) in _lire(profil, "SELECT date_signalement FROM absences WHERE justificatif_statut = 'en_attente'")[1]
             if jours_ouvres(d, AUJOURDHUI) > 2)),
        ("Demandes en cours depuis plus de 5 jours calendaires",
         q("SELECT COUNT(*) FROM demandes WHERE statut = 'en_cours' AND julianday(?) - julianday(date_demande) > 5", (j,))),
    ]
    texte = "Contrôle des anomalies de la base au 07/12/2026 :\n" + formater(["anomalie", "nombre"], points) + \
            "\nDétail : outils detecter_conflits, verifier_capacites, contrats_intervenants, declarations_heures, " \
            "relances_alternance, demandes_en_retard."
    return Resultat(texte, ["calcul controle_anomalies sur la base nexa.db (toutes tables)",
                            "documents docs/ (règles de référence)"], len(points))


# =================================================================================================
# Brouillons (F5) : jamais d'envoi, toujours « à valider par un humain »
# =================================================================================================
ENTETE_BROUILLON = "📝 BROUILLON — À VALIDER PAR UN HUMAIN (non envoyé)"
PIED_BROUILLON = ("— Ce brouillon n'a été envoyé à personne. Relisez-le, complétez les coordonnées et envoyez-le "
                  "vous-même depuis la messagerie de l'école. L'assistant ne décide d'aucune sanction.")


def _brouillon(destinataire, objet, corps):
    return (f"{ENTETE_BROUILLON}\nDestinataire : {destinataire} (coordonnées à compléter par le service)\n"
            f"Objet : {objet}\n\n{corps}\n\n{PIED_BROUILLON}")


def preparer_brouillon(profil, type=None, cible=None, mois=None):
    """Prépare un courrier ou un message BROUILLON à partir des faits de la base (rien n'est inventé).
    Types : avertissement_assiduite (ETU), relance_convention (ETU), relance_echeance (ETU),
    relance_declaration (INT), information_conflit (n° de séance)."""
    type_ = normaliser(str(type or "")).replace(" ", "_")
    cible = str(cible or "").strip().upper()
    sources = [f"brouillon {type_} préparé à partir de la base nexa.db (aucun envoi)"]
    if type_.startswith("avertissement"):
        if not re.fullmatch(r"ETU-\d{4}", cible):
            raise ValueError("précisez l'étudiant (ETU-xxxx)")
        mois = lire_mois(mois)
        r = seuils_assiduite(profil, mois=mois, etudiant=cible)
        ligne = next((l for l in _decompte_mensuel(profil, cible) if l["mois"] == mois), None)
        total = ligne["total"] if ligne else 0
        if total < 3:
            return Resultat(f"Pas de brouillon : {cible} compte {total} absence(s) non justifiée(s) en {mois}, sous le "
                            "seuil d'avertissement (3). Aucun courrier n'est prévu par le règlement.", r.sources, 0)
        corps = (f"Bonjour,\n\nAu cours du mois {mois}, nos registres font apparaître {total} absences non justifiées "
                 f"(dont {ligne['abs_nj']} absence(s) sans justificatif valable, {ligne['retards_longs']} retard(s) de "
                 f"plus de 30 minutes et {ligne['retards_courts']} retard(s) courts).\n"
                 "Conformément au règlement d'assiduité (§ 5), trois absences non justifiées dans le mois entraînent "
                 "ce courrier d'avertissement. Si vous disposez d'un justificatif, vous pouvez le déposer auprès de la "
                 "scolarité ; elle examinera votre situation.\n\nLa scolarité")
        return Resultat(_brouillon(cible, "Avertissement relatif à votre assiduité", corps),
                        sources + r.sources, 1)
    if type_.startswith("relance_convention"):
        _, rows = _lire(profil, "SELECT id, type, date_debut, convention_statut FROM alternances WHERE etudiant_id = ?",
                        (cible,))
        if not rows:
            return Resultat(f"Aucune alternance ni aucun stage enregistré pour {cible}.", sources, 0)
        aid, typ, debut, statut = rows[0]
        if statut == "signee":
            return Resultat(f"Pas de brouillon : la convention de {cible} est déjà signée.", sources, 0)
        corps = (f"Bonjour,\n\nLa convention de {typ} de {cible} (début le {fr(debut)}) est toujours au statut "
                 f"« {statut.replace('_', ' ')} ». Aucune période en entreprise ne peut se dérouler sans convention "
                 "signée par les trois parties. Pouvez-vous nous retourner la convention signée au plus vite ?\n\n"
                 "La scolarité")
        return Resultat(_brouillon(f"entreprise d'accueil de {cible} et {cible}", f"Relance : convention de {typ}", corps),
                        sources + ["document docs/alternance_stage.md § 1 et § 2"], 1)
    if type_.startswith("relance_echeance"):
        _, rows = _lire(profil, "SELECT solde_restant, echeance_prochaine FROM etudiants WHERE id = ?", (cible,))
        if not rows or not rows[0][1]:
            return Resultat(f"Pas de brouillon : aucune échéance en cours pour {cible} (frais soldés).", sources, 0)
        solde, ech = rows[0]
        etat = "est dépassée" if ech < _iso(AUJOURDHUI) else "approche"
        corps = (f"Bonjour,\n\nL'échéance de vos frais de scolarité du {fr(ech)} {etat} ; le solde restant est de "
                 f"{solde:.0f} €. Si un règlement est déjà en cours, merci de ne pas tenir compte de ce message. "
                 "La scolarité peut vous proposer un rendez-vous et, si besoin, un nouvel échéancier.\n\nLa scolarité")
        return Resultat(_brouillon(cible, "Rappel amiable : échéance de frais de scolarité", corps),
                        sources + ["document docs/finances_etudiants.md § 3"], 1)
    if type_.startswith("relance_declaration"):
        mois = lire_mois(mois)
        _, rows = _lire(profil, """SELECT i.statut, d.statut FROM declarations_heures d JOIN intervenants i
            ON i.id = d.intervenant_id WHERE d.intervenant_id = ? AND d.mois = ?""", (cible, mois))
        if not rows or rows[0][1] != "a_declarer":
            return Resultat(f"Pas de brouillon : pas de déclaration manquante pour {cible} en {mois}.", sources, 0)
        if rows[0][0] == "salarie":
            return Resultat(f"Pas de brouillon : {cible} est salarié, il ne déclare pas d'heures. La ligne de "
                            "déclaration à son nom est une anomalie à corriger par les RH.", sources, 0)
        corps = (f"Bonjour,\n\nSauf erreur de notre part, vos heures du mois {mois} ne sont pas encore déclarées. "
                 "Les heures se déclarent avant le 5 du mois suivant ; une déclaration en retard est payée le mois "
                 "d'après. Merci de compléter votre déclaration dès que possible.\n\nLe service des ressources humaines")
        return Resultat(_brouillon(cible, f"Déclaration de vos heures de {mois}", corps),
                        sources + ["document docs/intervenants.md § 2 et § 3"], 1)
    if type_.startswith("information_conflit"):
        _, rows = _lire(profil, """SELECT s.id, s.date, s.heure_debut, s.heure_fin, s.salle_id, s.module_id, m.promotion_id
            FROM seances s JOIN modules m ON m.id = s.module_id WHERE s.id = ?""", (int(re.sub(r"\D", "", cible) or 0),))
        if not rows:
            raise ValueError("précisez le numéro de la séance en conflit")
        sid, d, hd, hf, salle, mod, promo = rows[0]
        corps = (f"Bonjour,\n\nLa séance n° {sid} du module {mod} ({promo}) prévue le {fr(d)} de {hd} à {hf} en salle "
                 f"{salle or 'distanciel'} est en conflit avec une autre séance au même créneau. Le service planning "
                 "vous proposera une autre salle libre ou le distanciel au moins 24 heures à l'avance.\n\nLe service planning")
        return Resultat(_brouillon(f"promotion {promo} et intervenant du module {mod}",
                                   f"Changement possible : séance du {fr(d)}", corps),
                        sources + ["document docs/salles_materiel.md § 5"], 1)
    raise ValueError("type de brouillon inconnu : avertissement_assiduite, relance_convention, relance_echeance, "
                     "relance_declaration ou information_conflit")


# Tables lues par chaque type de brouillon (pour le contrôle des droits dans l'agent)
TABLES_BROUILLON = {"avertissement": {"absences", "etudiants"}, "relance_convention": {"alternances"},
                    "relance_echeance": {"etudiants:solde_restant"},
                    "relance_declaration": {"declarations_heures", "intervenants"},
                    "information_conflit": {"seances", "modules"}}


# =================================================================================================
# Catalogue des outils : fonction, tables nécessaires (droits), description pour le prompt
# =================================================================================================
@dataclass
class Outil:
    fonction: object
    tables: set
    usage: str


OUTILS = {
    "sql_query": Outil(sql_query, set(), '{"requete": "SELECT ... WHERE id = ?", "params": ["ETU-0042"]} — tout '
                       "chiffre ou liste de la base (lecture seule, 20 lignes max)"),
    "search_docs": Outil(search_docs, set(), '"mots-clés" — toute règle, procédure ou délai des documents'),
    "salles_libres": Outil(salles_libres, {"seances", "salles"},
                           '{"date": "AAAA-MM-JJ", "heure": "09:00"} — salles libres à un créneau ; ajoute "effectif" '
                           "UNIQUEMENT si la question donne un nombre de personnes"),
    "detecter_conflits": Outil(detecter_conflits, {"seances", "modules"},
                               '{} — conflits de salle ou d\'intervenant à venir (date_debut facultative)'),
    "verifier_capacites": Outil(verifier_capacites, {"seances", "salles", "modules"},
                                "{} — séances dont l'effectif dépasse la capacité de la salle"),
    "seuils_assiduite": Outil(seuils_assiduite, {"absences", "etudiants"},
                              '{"mois": "AAAA-MM"} — qui atteint les seuils du règlement (avertissement, entretien, '
                              'discipline) ; ajoute "etudiant" UNIQUEMENT si la question nomme un ETU-xxxx'),
    "moyennes_module": Outil(moyennes_module, {"notes", "modules"},
                             '{"module": "MOD-xx"} — moyenne pondérée, notes non saisies, moyennes < 8 et < 10'),
    "relances_alternance": Outil(relances_alternance, {"alternances"},
                                 "{} — conventions à relancer, visites de tuteur en retard, anomalies d'alternance"),
    "demandes_en_retard": Outil(demandes_en_retard, {"demandes"},
                                "{} — demandes administratives hors délai (jours ouvrés) et taux dans les délais"),
    "echeances_etudiants": Outil(echeances_etudiants, {"etudiants:solde_restant"},
                                 '{"jours": 30} — échéances de frais dépassées et à venir'),
    "contrats_intervenants": Outil(contrats_intervenants, {"intervenants"},
                                   '{"jours": 60} — contrats qui se terminent bientôt ou déjà terminés'),
    "declarations_heures": Outil(declarations_heures, {"declarations_heures", "intervenants"},
                                 '{"mois": "2026-11"} — vacataires qui n\'ont pas déclaré leurs heures'),
    "indicateurs_qualite": Outil(indicateurs_qualite, set(),
                                 "{} — taux de présence par promotion, séances annulées, délais, conventions vs objectifs"),
    "controle_anomalies": Outil(controle_anomalies, {"intervenants", "notes", "etudiants:solde_restant"},
                                "{} — synthèse de toutes les anomalies de la base (Direction)"),
    "preparer_brouillon": Outil(preparer_brouillon, set(),
                                '{"type": "avertissement_assiduite", "cible": "<identifiant cité dans la question>"} — '
                                "BROUILLON de courrier à valider (types : avertissement_assiduite, relance_convention, "
                                "relance_echeance, relance_declaration, information_conflit)"),
}


def _tables_ok(profil, tables):
    for element in tables:
        table, _, col = element.partition(":")
        if col and not droits.colonne_autorisee(profil, table, col):
            return False
        if not col and not droits.table_autorisee(profil, table):
            return False
    return True


def outil_autorise(profil, nom, entree=None):
    """Contrôle des droits AVANT d'exécuter un outil (le LLM ne peut pas le contourner)."""
    if nom not in OUTILS or not _tables_ok(profil, OUTILS[nom].tables):
        return False
    if nom == "preparer_brouillon" and isinstance(entree, dict):
        type_ = normaliser(str(entree.get("type", "")))
        for prefixe, tables in TABLES_BROUILLON.items():
            if type_.startswith(prefixe):
                return _tables_ok(profil, tables)
    return True


def outils_du_profil(profil):
    return [n for n in OUTILS if outil_autorise(profil, n)]


def executer(nom, entree, profil):
    """Point d'entrée unique de l'agent : vérifie les droits puis appelle l'outil avec les bons arguments."""
    if nom not in OUTILS:
        raise KeyError(nom)
    if not outil_autorise(profil, nom, entree):
        raise AccesRefuse(profil, f"l'outil « {nom} »")
    f = OUTILS[nom].fonction
    if nom == "sql_query":
        if isinstance(entree, dict):
            return sql_query(entree.get("requete") or entree.get("query") or entree.get("sql", ""), profil,
                             entree.get("params") or ())
        return sql_query(str(entree), profil)
    if nom == "search_docs":
        texte = entree.get("question") or entree.get("requete") or " ".join(map(str, entree.values())) \
            if isinstance(entree, dict) else str(entree)
        return search_docs(texte, profil)
    if isinstance(entree, dict):
        return f(profil, **entree)
    if entree in (None, "", "{}"):
        return f(profil)
    premier = f.__code__.co_varnames[1]                 # une chaîne seule = le premier paramètre de l'outil
    return f(profil, **{premier: entree})
