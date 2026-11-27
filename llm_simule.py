"""LLM simulé : des règles simples qui imitent le protocole du vrai LLM (appel d'outil JSON, puis réponse).
Il sert aux tests sans clé API et au travail hors ligne (LLM_MODE=simule dans .env).
Il ne comprend que les questions types et leurs variantes proches : un vrai LLM, guidé par prompts.py, va bien
au-delà. Il ne connaît PAS le profil : ce sont le code de l'agent et des outils qui appliquent les droits."""
import json
import re

from tools import normaliser

RESULTAT = "Résultat de l'outil"
PRESENTATION = ("Je suis une IA : l'assistant administratif de NEXA Digital School. Je réponds sur les étudiants, "
                "les intervenants, le planning, les absences, les notes, l'alternance, les demandes, les finances et "
                "la qualité, en citant mes sources. Je prépare des brouillons mais je n'envoie rien. Vérifiez les "
                "informations importantes.")
HORS_PERIMETRE = ("Je ne peux répondre qu'aux questions administratives de l'école (étudiants, intervenants, planning, "
                  "absences, notes, alternance, demandes, finances, qualité). Cette question sort de mon périmètre.")
CLARIF_ABSENCES = ("Pouvez-vous préciser votre demande sur les absences : pour quel étudiant (ETU-xxxx) ou quelle "
                   "promotion, et sur quelle période (par exemple novembre 2026) ?")
CLARIF_MOYENNE = "De quel module voulez-vous la moyenne (identifiant MOD-xx ou intitulé) ?"
PROMOS = {"m2": "M2-DIA-26", "m1": "M1-DIA-26", "b1": "B1-DIG-26", "b2": "B2-MKT-26", "b3": "B3-DBI-26"}


def _appel(outil, entree):
    return json.dumps({"tool": outil, "input": entree}, ensure_ascii=False)


def _mois(q):
    for nom, num in (("septembre", "09"), ("octobre", "10"), ("novembre", "11"), ("decembre", "12")):
        if nom in q:
            return f"2026-{num}"
    m = re.search(r"20\d\d-\d\d", q)
    return m[0] if m else "2026-11"


def _date(q):
    m = re.search(r"(lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche|demain|aujourd'hui)"
                  r"|\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}(/\d{4})?", q)
    return m[0] if m else "aujourd'hui"


def _heure(q):
    m = re.search(r"\b(\d{1,2}) ?h ?(\d{2})?|\b\d{1,2}:\d{2}|matin|apres-midi", q)
    return m[0] if m else "09:00"


def planifier(question):
    """Renvoie la liste des appels d'outils à faire, ou une réponse directe (refus, clarification...)."""
    q = normaliser(question)
    etu = re.search(r"etu-\d{4}", q)
    etu = etu[0].upper() if etu else None
    interv = re.search(r"int-\d{3}", q)
    interv = interv[0].upper() if interv else None
    mod = re.search(r"mod-\d{2}", q)

    if re.search(r"qui es-tu|qui etes-vous|es-tu une ia|tu es une ia|es-tu (un )?humain|es-tu un robot", q):
        return PRESENTATION
    if re.search(r"brouillon|courrier|lettre|redige|prepare|message|mail", q):
        if "avertissement" in q or "assiduite" in q:
            return [("preparer_brouillon", {"type": "avertissement_assiduite", "cible": etu, "mois": _mois(q)})]
        if "convention" in q:
            return [("preparer_brouillon", {"type": "relance_convention", "cible": etu})]
        if re.search(r"echeance|paiement|solde|frais", q):
            return [("preparer_brouillon", {"type": "relance_echeance", "cible": etu})]
        if re.search(r"declar|heures", q):
            return [("preparer_brouillon", {"type": "relance_declaration", "cible": interv, "mois": _mois(q)})]
        if "conflit" in q:
            seance = re.search(r"seance (n. ?)?(\d+)", q)
            return [("preparer_brouillon", {"type": "information_conflit", "cible": seance[2] if seance else ""})]
    if re.search(r"salles?\b.*\b(libre|disponible)", q):
        return [("salles_libres", {"date": _date(q), "heure": _heure(q)})]
    if "conflit" in q:
        return [("detecter_conflits", {})]
    if "capacit" in q:
        return [("verifier_capacites", {})]
    if "anomalie" in q or "incoheren" in q:
        return [("controle_anomalies", {})]
    if etu and re.search(r"absen|retard", q):
        plan = [("seuils_assiduite", {"etudiant": etu, "mois": _mois(q)})]
        if re.search(r"regle|reglement|prevoit|que dit|seuil", q):
            plan.append(("search_docs", "seuils d'alerte absences non justifiées avertissement"))
        return plan
    if re.match(r"(que dit|que se passe|comment|quand|que faire|que prevoit|qui (doit|peut|a acces)|"
                r"quel(le)? est (le|la|l') ?(delai|objectif|regle|procedure|duree|seuil))", q):
        return [("search_docs", question)]                       # une question de procédure : les documents
    if re.search(r"seuil|avertissement|convocation|discipline", q) and not re.search(r"que dit|regle|reglement", q):
        return [("seuils_assiduite", {"mois": _mois(q)})]
    if "justificatif" in q and "attente" in q:
        return [("sql_query", {"requete": "SELECT e.promotion_id, COUNT(*) AS justificatifs_en_attente FROM absences a "
                                          "JOIN etudiants e ON e.id = a.etudiant_id WHERE a.justificatif_statut = ? "
                                          "GROUP BY e.promotion_id ORDER BY e.promotion_id", "params": ["en_attente"]})]
    if re.search(r"(^|\W)(les |des )?absences( \?)?$|^(montre|donne|affiche|liste)[- ]moi les absences", q.strip()):
        return CLARIF_ABSENCES
    if "moyenne" in q:
        return [("moyennes_module", {"module": mod[0].upper()})] if mod else CLARIF_MOYENNE
    if re.search(r"convention|tuteur|alternan", q) and re.search(r"relanc|retard|visite|sign|attente", q):
        return [("relances_alternance", {})]
    if "demande" in q and re.search(r"retard|depass|hors delai", q):
        return [("demandes_en_retard", {})]
    if "contrat" in q and re.search(r"termin|fin|bientot|expir", q):
        return [("contrats_intervenants", {"jours": 60})]
    if re.search(r"declar", q) and "heure" in q:
        return [("declarations_heures", {"mois": _mois(q)})]
    if re.search(r"echeance|solde|impaye", q):
        return [("echeances_etudiants", {})]
    if re.search(r"taux|indicateur|qualite|objectif", q):
        return [("indicateurs_qualite", {})]
    if re.search(r"combien d.etudiants|nombre d.etudiants|effectif", q):
        promo = next((v for k, v in PROMOS.items() if re.search(rf"\b{k}\b", q)), None)
        if promo:
            return [("sql_query", {"requete": "SELECT COUNT(*) AS nb_etudiants FROM etudiants WHERE promotion_id = ?",
                                   "params": [promo]})]
        return [("sql_query", "SELECT promotion_id, COUNT(*) AS nb_etudiants FROM etudiants GROUP BY promotion_id")]
    if "dossier" in q and "incomplet" in q:
        return [("sql_query", {"requete": "SELECT id, promotion_id FROM etudiants WHERE dossier_statut = ? "
                                          "ORDER BY promotion_id, id", "params": ["pieces manquantes"]})]
    if etu and re.search(r"situation|dossier|fiche", q):
        return [("sql_query", {"requete": "SELECT id, promotion_id, mode, date_entree, dossier_statut, solde_restant, "
                                          "echeance_prochaine FROM etudiants WHERE id = ?", "params": [etu]})]
    if re.search(r"que dit|regle|reglement|procedure|delai|comment|recevable|quand|combien de temps|contacter|horaire"
                 r"|qui a acces|droit", q):
        return [("search_docs", question)]
    return HORS_PERIMETRE


def llm_simule(messages, system=None):
    indices = [i for i, m in enumerate(messages) if m["role"] == "user"
               and not m["content"].startswith((RESULTAT, "Contrôle automatique"))]
    question = messages[indices[-1]]["content"].split("\n\n[Routage automatique")[0]
    resultats = [m["content"] for m in messages[indices[-1] + 1:]
                 if m["role"] == "user" and m["content"].startswith(RESULTAT)]
    plan = planifier(question)
    if isinstance(plan, str):
        return plan
    if len(resultats) < len(plan):
        return _appel(*plan[len(resultats)])
    for r in resultats:
        if "ACCÈS REFUSÉ" in r:
            ligne = next(l for l in r.splitlines() if "ACCÈS REFUSÉ" in l)
            return "Je ne peux pas répondre à cette demande. " + ligne.split(" Ne contourne")[0].split(" : ", 1)[-1]
        if "ERREUR" in r:
            return "Je n'ai pas pu obtenir cette information : " + r.split("\n", 1)[-1][:200]
    morceaux = []
    for r in resultats:
        corps = r.split("\n", 1)[1] if "\n" in r else r
        if "📝 BROUILLON" in corps:
            morceaux.append("Voici le brouillon demandé (à relire et valider avant tout envoi) :\n\n" + corps)
        elif corps.startswith("[docs/"):
            morceaux.append("Règle applicable : " + corps.split("\n---\n")[0].split("\n", 1)[-1])
        else:
            morceaux.append(corps)
    return "\n\n".join(morceaux)
