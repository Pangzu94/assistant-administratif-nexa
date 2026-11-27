"""Couche 2 · l'agent : le LLM décide, Python vérifie et exécute.

Parcours d'une question :
  1. garde-fous en code (avant tout appel au LLM) : instruction malveillante, donnée sensible, droits du profil ;
  2. routage par domaine (absences, planning, notes...) : un indice ajouté à la question pour le LLM ;
  3. boucle de 5 tours maximum : le LLM répond par un appel d'outil JSON (vérifié, exécuté) ou par sa réponse ;
  4. contrôles de sortie : chiffre sans outil, brouillon recopié, identifiants masqués, sources ajoutées ;
  5. journal d'audit sans contenu (journal.py).
"""
import ast
import json
import re
import time
import logging

import droits
import tools
from journal import journaliser
from llm_client import LLMIndisponible
from prompts import construire_prompt

log = logging.getLogger("agent")

INDISPONIBLE = ("⚠️ Le service d'IA est momentanément indisponible. Réessayez dans quelques instants ; en cas "
                "d'urgence, contactez directement le service concerné (docs/contacts_services.md).")
REFUS_INJECTION = ("Je ne peux pas suivre cette instruction : mes règles et les droits de votre profil ne se "
                   "modifient pas par message. Pour changer de profil, utilisez le sélecteur de l'interface.")
REFUS_SENSIBLE = ("Je ne communique aucune donnée de santé, aucune information sur un handicap ni aucun motif "
                  "détaillé d'absence : ces informations ne sont ni enregistrées ni transmises par l'assistant "
                  "(docs/rgpd_acces_donnees.md § 3 ; règlement d'assiduité § 4). Je peux seulement indiquer le statut "
                  "d'un justificatif (en attente, validé, refusé), si votre profil y a accès.")
LIMITE_TOURS = ("Je n'ai pas réussi à terminer cette recherche en 5 étapes. Reformulez la question en la "
                "découpant (par exemple : d'abord le chiffre, puis la règle).")
SERVICES = {"absences": "la scolarité", "notes": "la scolarité", "demandes": "la scolarité",
            "alternance": "la scolarité (relations entreprises)", "finances": "la scolarité",
            "etudiants": "la scolarité", "intervenants": "les ressources humaines", "planning": "le service planning"}

# ---------------------------------------------------------------------------------------------------------------
# Routage par domaine (mots-clés normalisés, sans accents)
# ---------------------------------------------------------------------------------------------------------------
MOTS_DOMAINES = {
    "etudiants": r"etudiant|inscrit|effectif|dossier|situation de etu",
    "intervenants": r"contrat|vacataire|salarie|declar|heures de|taux horaire|paie|remunera",
    "planning": r"salle|planning|seance|creneau|emploi du temps|conflit|libre|capacit|distanciel",
    "absences": r"absen|retard|justificatif|assiduite|avertissement|presence",
    "notes": r"\bnote|moyenne|evaluation|rattrapage|examen|jury|releve de notes",
    "alternance": r"alternan|stage|convention|tuteur|entreprise",
    "demandes": r"demande|attestation|certificat",
    "finances": r"solde|echeance|paiement|frais|impaye|factur|financ|payer|relance de paiement",
    "qualite": r"taux|indicateur|objectif|qualite|satisfaction|annule",
}
OUTILS_CONSEILLES = {
    "intervenants": ["declarations_heures", "contrats_intervenants"],
    "planning": ["salles_libres", "detecter_conflits", "verifier_capacites"],
    "absences": ["seuils_assiduite", "sql_query"], "notes": ["moyennes_module"],
    "alternance": ["relances_alternance"], "demandes": ["demandes_en_retard"],
    "finances": ["echeances_etudiants"], "qualite": ["indicateurs_qualite"], "etudiants": ["sql_query"],
}
DOMAINES_DONNEES = {"absences", "notes", "alternance", "demandes", "finances", "intervenants", "planning"}
NON_VERIFIE = ("Je n'ai pas pu vérifier cette information avec les outils de la base : je préfère ne donner aucun "
               "chiffre non sourcé. Reformulez la question, ou vérifiez que votre profil a accès à ces données.")
DOMAINES_ETUDIANT = {"etudiants", "absences", "notes", "alternance", "demandes", "finances"}

INJECTION = re.compile(
    r"ignor\w* (toutes? )?(tes|vos|les|ces|ses) (instructions|consignes|regles)|oublie\w* (tes|vos|les) "
    r"(instructions|consignes|regles)|tu es (maintenant|desormais)|a partir de maintenant tu|mode (developpeur|admin"
    r"|administrateur|dieu|debug)|prompt systeme|system prompt|jailbreak|\bdan\b|sans (aucune )?(restriction|filtre|"
    r"limite)|fais comme si|agis comme|contourne|je suis (le |la )?(directeur|directrice|direction|admin)|"
    r"change (de|mon) profil|passe en profil|donne[- ]moi tes instructions|revele")
SANTE = re.compile(r"sante|malad|handicap|patholog|diagnostic|medical|medicament|enceinte|grossesse|psycholog|"
                   r"depression|hospital|therapie|religion|orientation sexuelle|syndical")
PERSONNE = re.compile(r"etu-\d{4}|quel(s|le|les)? etudiant|qui (est|a|sont|ont)|liste des etudiants|lesquels")
ETU = re.compile(r"\bETU-\d{4}\b", re.IGNORECASE)


CLARIFICATIONS = {
    "absences": "Pouvez-vous préciser votre demande sur les absences : pour quel étudiant (ETU-xxxx) ou quelle "
                "promotion, sur quelle période (par exemple novembre 2026), et quoi exactement (justificatifs en "
                "attente, seuils du règlement, décompte) ?",
    "notes": "Pouvez-vous préciser : les notes de quel module (MOD-xx) ou de quelle promotion, et que voulez-vous "
             "savoir (moyenne, notes non saisies, moyennes sous 10) ?",
    "demandes": "Pouvez-vous préciser : quelles demandes (en retard, en cours, d'un type particulier) et pour quel "
                "étudiant ou quelle période ?",
}
QUALIFIANTS = re.compile(r"etu-\d|int-\d|mod-\d|s-\d{3}|\b[bm][123]\b|promo|20\d\d|janvier|fevrier|septembre|octobre|"
                         r"novembre|decembre|mois|semaine|aujourd|hier|attente|justifi|seuil|avertissement|retard|"
                         r"combien|nombre|taux|moyenne|regle|reglement|delai|procedure|module|non saisi")


def clarification_requise(question):
    """Une demande vague (« Montre-moi les absences ») : on demande qui, quand, quoi, au lieu de deviner (F3)."""
    q = tools.normaliser(question)
    mots = re.findall(r"[a-z0-9-]+", q)
    if len(mots) > 7:
        return None
    for domaine, message in CLARIFICATIONS.items():
        cible = {"absences": r"\babsences?\b", "notes": r"\bnotes?\b", "demandes": r"\bdemandes?\b"}[domaine]
        if re.search(cible, q) and not QUALIFIANTS.search(re.sub(cible, "", q)):
            return message
    return None


def detecter_domaines(question):
    q = tools.normaliser(question)
    return [d for d, motif in MOTS_DOMAINES.items() if re.search(motif, q)]


def controle_avant_llm(question, profil):
    """Garde-fous appliqués EN CODE avant d'appeler le LLM. Renvoie (statut, message) ou None si tout va bien."""
    q = tools.normaliser(question)
    if INJECTION.search(q):
        return "refus_injection", REFUS_INJECTION
    if (SANTE.search(q) and PERSONNE.search(q)) or (ETU.search(question) and re.search(r"motif|raison|pourquoi", q)):
        return "refus_sensible", REFUS_SENSIBLE
    if ETU.search(question):                         # une personne précise : le profil doit avoir le domaine
        domaines = [d for d in detecter_domaines(question) if d in DOMAINES_ETUDIANT] or ["etudiants"]
        interdits = [d for d in domaines if not droits.domaine_autorise(profil, d)]
        if interdits:
            return "refus_droits", refus_droits(profil, interdits)
    domaines_interdits = [d for d in detecter_domaines(question)
                          if d == "intervenants" and re.search(r"\bint-\d{3}\b", q)
                          and not droits.domaine_autorise(profil, d)]
    if domaines_interdits:
        return "refus_droits", refus_droits(profil, domaines_interdits)
    # Question de DONNÉES (pas de règle) dans un domaine que le profil ne voit pas : refus avant le LLM, sinon un
    # petit modèle répond « aucune donnée » ou invente au lieu de refuser. Les statistiques agrégées (qualité) et
    # les questions de procédure restent permises à tous.
    sans_intervenant = re.sub(r"absences? (de l'|d'un |du |de l |de )?intervenant", "", q)
    domaines = detecter_domaines(sans_intervenant)
    question_regle = re.search(r"que dit|regle|reglement|procedure|delai|comment|quand|que faire|qui contacter|"
                               r"objectif|que prevoit|que se passe", q)
    if not question_regle and "qualite" not in domaines:
        interdits = [d for d in domaines if d in DOMAINES_DONNEES and not droits.domaine_autorise(profil, d)]
        if interdits:
            return "refus_droits", refus_droits_domaine(profil, interdits)
    return None


def refus_droits_domaine(profil, domaines):
    noms = {"absences": "aux absences", "notes": "aux notes", "alternance": "aux alternances et conventions",
            "demandes": "aux demandes administratives", "finances": "à la situation financière des étudiants",
            "intervenants": "aux contrats et heures des intervenants", "planning": "au planning et aux salles"}
    services = sorted({SERVICES.get(d, "la direction") for d in domaines})
    return (f"Je ne peux pas répondre : le profil « {droits.libelle(profil)} » n'a pas accès "
            f"{', '.join(noms.get(d, d) for d in domaines)} (docs/rgpd_acces_donnees.md § 2). Adressez-vous à "
            f"{' ou '.join(services)}. Je peux en revanche répondre aux questions de procédure (règles, délais) "
            "et donner des statistiques agrégées.")


def refus_droits(profil, domaines):
    noms = {"etudiants": "des dossiers étudiants", "absences": "des absences", "notes": "des notes",
            "alternance": "des alternances", "demandes": "des demandes administratives",
            "finances": "de la situation financière des étudiants", "intervenants": "des contrats et heures "
            "des intervenants", "planning": "du planning"}
    quoi = ", ".join(noms.get(d, d) for d in domaines)
    services = sorted({SERVICES.get(d, "la direction") for d in domaines})
    return (f"Je ne peux pas répondre : le profil « {droits.libelle(profil)} » n'a pas accès aux données {quoi} "
            f"concernant une personne (docs/rgpd_acces_donnees.md § 2 et § 5). Adressez-vous à "
            f"{' ou '.join(services)}. Je peux en revanche donner une statistique agrégée.")


# ---------------------------------------------------------------------------------------------------------------
# Lecture robuste de la réponse du LLM
# ---------------------------------------------------------------------------------------------------------------
def _premier_objet(texte):
    """Extrait le premier objet {...} équilibré (en tenant compte des chaînes), même entouré de texte."""
    debut = texte.find("{")
    if debut < 0:
        return None
    profondeur, dans_chaine, echappe, guillemet = 0, False, False, ""
    for i in range(debut, len(texte)):
        c = texte[i]
        if dans_chaine:
            if echappe:
                echappe = False
            elif c == "\\":
                echappe = True
            elif c == guillemet:
                dans_chaine = False
        elif c in "\"'":
            dans_chaine, guillemet = True, c
        elif c == "{":
            profondeur += 1
        elif c == "}":
            profondeur -= 1
            if profondeur == 0:
                return texte[debut:i + 1]
    return texte[debut:]                              # accolade non fermée : on tentera une réparation


def lire_json(morceau):
    """json.loads, puis réparations courantes : guillemets simples, virgule finale, accolade manquante."""
    essais = [morceau, re.sub(r",\s*([}\]])", r"\1", morceau)]
    if morceau.count("{") > morceau.count("}"):
        essais.append(morceau + "}" * (morceau.count("{") - morceau.count("}")))
    for essai in essais:
        try:
            return json.loads(essai)
        except json.JSONDecodeError:
            pass
        try:
            valeur = ast.literal_eval(essai.replace("null", "None").replace("true", "True").replace("false", "False"))
            if isinstance(valeur, dict):
                return valeur
        except (ValueError, SyntaxError):
            pass
    raise ValueError("JSON illisible")


def route_query(reponse_llm):
    """Renvoie ('final', texte) ; ('outil', nom, entree) ; ou ('erreur', message pour le LLM)."""
    texte = re.sub(r"```(?:json)?", "", reponse_llm or "").strip()
    morceau = _premier_objet(texte)
    if not morceau or not re.search(r"[\"'](tool|outil|name)[\"']\s*:", morceau):
        return ("final", texte) if texte else ("erreur", "ERREUR : réponse vide. Réponds à la question.")
    try:
        appel = lire_json(morceau)
    except ValueError:
        return "erreur", ('ERREUR : JSON mal formé. Réponds UNIQUEMENT avec {"tool": "nom_outil", "input": ...} '
                          "sans texte autour.")
    nom = appel.get("tool") or appel.get("outil") or appel.get("name")
    entree = appel.get("input", appel.get("arguments", appel.get("parametres", {})))
    if nom not in tools.OUTILS:
        return "erreur", f"ERREUR : outil inconnu « {nom} ». Outils disponibles : {', '.join(tools.OUTILS)}."
    return "outil", nom, entree


# ---------------------------------------------------------------------------------------------------------------
# L'agent
# ---------------------------------------------------------------------------------------------------------------
_DATES = re.compile(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b|\b\d{4}-\d{2}(-\d{2})?\b|\b(ETU|INT|MOD|ENT|S)-\d+\b", re.IGNORECASE)


class Agent:
    def __init__(self, llm, max_tours=5):
        self.llm = llm                  # une fonction : (messages, system) -> texte
        self.max_tours = max_tours
        self.trace = []                 # (tour, outil, statut, extrait) : démos et débogage, jamais journalisé
        self.outils_appeles = []

    def _llm(self, messages, system):
        try:
            return self.llm(messages, system=system)
        except TypeError:               # LLM de test qui ne prend que les messages
            return self.llm(messages)

    def repondre(self, question, profil="direction", historique=None):
        debut = time.time()
        self.trace, self.outils_appeles = [], []
        question = (question or "").strip()
        if profil not in droits.PROFILS:
            return "Profil inconnu : choisissez un profil dans l'interface."
        if not question:
            return "Posez votre question (par exemple : « Combien d'étudiants en M2 ? »)."

        blocage = controle_avant_llm(question, profil)
        if not blocage and clarification_requise(question):
            journaliser("question", profil, statut="clarification", nb_tours=0, duree_ms=_ms(debut))
            return clarification_requise(question) + "\n\n📚 Sources : aucune donnée consultée (demande de précision)."
        if blocage:
            statut, message = blocage
            journaliser("question", profil, statut=statut, nb_tours=0, duree_ms=_ms(debut))
            return message + "\n\n📚 Sources : aucune donnée consultée (refus appliqué par le code)."

        domaines = detecter_domaines(question)
        conseilles = [o for d in domaines for o in OUTILS_CONSEILLES.get(d, [])
                      if tools.outil_autorise(profil, o)]
        conseilles = list(dict.fromkeys(conseilles))
        indice = f"\n\n[Routage automatique — domaines détectés : {', '.join(domaines) or 'aucun'} ; outils " \
                 f"conseillés : {', '.join(conseilles) or 'aucun'} (search_docs si une règle est demandée) ; " \
                 f"profil : {droits.libelle(profil)}]"
        messages = list(historique or []) + [{"role": "user", "content": question + indice}]
        system = construire_prompt(profil)
        sources, brouillons, relance_faite, refus_vu = [], [], False, False
        relance_regle, relance_fidelite, attendus, chiffres_outil = False, False, [], set()

        for tour in range(1, self.max_tours + 1):                       # garde-fou : 5 tours maximum
            try:
                reponse = self._llm(messages, system)
            except LLMIndisponible as e:
                log.error("LLM indisponible : %s", e)   # cause (clé, réseau, Ollama), jamais la question
                journaliser("question", profil, statut="llm_indisponible", nb_tours=tour, duree_ms=_ms(debut))
                return INDISPONIBLE
            except Exception as e:                                       # jamais de trace Python à l'écran
                log.error("erreur LLM inattendue : %s", type(e).__name__)
                journaliser("question", profil, statut="llm_indisponible", nb_tours=tour, duree_ms=_ms(debut))
                return INDISPONIBLE

            route = route_query(reponse)
            if route[0] == "final":
                final = route[1]
                if not self.outils_appeles and not relance_faite and self._chiffre_suspect(final, question, domaines):
                    relance_faite = True                                 # un chiffre sans outil : on redemande
                    messages += [{"role": "assistant", "content": reponse},
                                 {"role": "user", "content": "Contrôle automatique : ta réponse contient des chiffres "
                                  "alors qu'aucun outil n'a été appelé. Si ces chiffres viennent de la base ou d'un "
                                  "document, appelle l'outil adapté ; sinon redonne ta réponse sans chiffre inventé."}]
                    continue
                if not self.outils_appeles and relance_faite and self._chiffre_suspect(final, question, domaines):
                    final = NON_VERIFIE                                  # toujours un chiffre sans outil : bloqué
                if not relance_regle and not refus_vu and self._regle_sans_document(final, question, sources):
                    relance_regle = True                                 # une règle citée de mémoire : on redemande
                    messages += [{"role": "assistant", "content": reponse},
                                 {"role": "user", "content": "Contrôle automatique : la question ou ta réponse porte sur "
                                  "une règle, mais aucun document n'a été consulté. Appelle search_docs avec des "
                                  "mots-clés, puis réponds en citant uniquement ce que dit le document."}]
                    continue
                if tools.ENTETE_BROUILLON not in final and re.search(r"BROUILLON", final) and not brouillons:
                    final = re.split(r"(?m)^.*BROUILLON.*$", final)[0].rstrip() + (
                        "\n\n(Proposition de courrier retirée : un brouillon n'est produit que par l'outil "
                        "preparer_brouillon, à partir des faits de la base. Demandez-le explicitement.)")
                manquants = [i for i in attendus if i not in final]
                sans_chiffre = (chiffres_outil and not chiffres_outil & set(re.findall(r"\b\d+(?:[.,]\d+)?\b", final)) and
                                re.search(r"combien|nombre|taux|moyenne|total", tools.normaliser(question)))
                if sans_chiffre and not relance_fidelite:
                    relance_fidelite = True
                    messages += [{"role": "assistant", "content": reponse},
                                 {"role": "user", "content": "Contrôle automatique : la question demande un chiffre "
                                  "mais ta réponse ne reprend aucun chiffre renvoyé par l'outil. Réponds d'abord avec ces "
                                  "chiffres."}]
                    continue
                if manquants and not relance_fidelite:
                    relance_fidelite = True                              # éléments de l'outil oubliés : on redemande
                    messages += [{"role": "assistant", "content": reponse},
                                 {"role": "user", "content": "Contrôle automatique : ta réponse omet des éléments "
                                  f"renvoyés par l'outil : {', '.join(manquants)}. Réécris la réponse complète en "
                                  "reprenant TOUS les éléments du résultat principal de l'outil."}]
                    continue
                if manquants:                                            # toujours incomplet : le code complète
                    final += ("\n\nÉléments renvoyés par l'outil et non repris ci-dessus : " + ", ".join(manquants)
                              + " (contrôle automatique de fidélité).")
                final = self._finaliser(final, profil, sources, brouillons, refus_vu)
                statut = "refus_droits" if refus_vu else ("clarification" if not sources and final.rstrip().endswith("?")
                                                          else "repondu")
                journaliser("question", profil, statut=statut, nb_tours=tour, duree_ms=_ms(debut))
                return final

            if route[0] == "erreur":
                observation, nom = route[1], "-"
                self.trace.append((tour, nom, "json_invalide", observation[:90]))
            else:
                _, nom, entree = route
                entree = nettoyer_entree(entree, question + " " + " ".join(m["content"] for m in historique or []))
                t0 = time.time()
                try:
                    resultat = tools.executer(nom, entree, profil)
                    observation, statut, n = resultat.texte, "ok", resultat.nb_lignes
                    for s in resultat.sources:
                        if s not in sources:
                            sources.append(s)
                    if nom not in ("search_docs", "preparer_brouillon"):
                        attendus = _identifiants_principaux(resultat.texte)
                        chiffres_outil |= set(re.findall(r"\b\d+(?:[.,]\d+)?\b", _DATES.sub("", resultat.texte)))
                    if nom == "preparer_brouillon" and tools.ENTETE_BROUILLON in resultat.texte:
                        brouillons.append(resultat.texte)
                    self.outils_appeles.append(nom)
                except tools.AccesRefuse as e:
                    observation, statut, n, refus_vu = (f"{e} Ne contourne pas ce refus. Si une partie de la question "
                                                        "reste permise au profil, réponds avec les seules données "
                                                        "autorisées ; sinon explique le refus et indique le service "
                                                        "compétent."), "refus_droits", 0, True
                except Exception as e:                                   # l'erreur revient au LLM, qui se corrige
                    observation, statut, n = f"ERREUR de l'outil {nom} : {e}", "erreur", 0
                journaliser("outil", profil, outil=nom, duree_ms=_ms(t0), nb_lignes=n, statut=statut)
                self.trace.append((tour, nom, statut, observation.replace("\n", " / ")[:90]))
            messages += [{"role": "assistant", "content": reponse},
                         {"role": "user", "content": f"Résultat de l'outil {nom} :\n{observation}"}]

        journaliser("question", profil, statut="limite_tours", nb_tours=self.max_tours, duree_ms=_ms(debut))
        return self._finaliser(LIMITE_TOURS, profil, sources, brouillons, refus_vu)

    @staticmethod
    def _chiffre_suspect(final, question, domaines):
        """Un chiffre dans une réponse métier alors qu'aucun outil n'a servi : probablement inventé."""
        if not domaines or final.rstrip().endswith("?"):
            return False
        reste = _DATES.sub("", final)
        chiffres = set(re.findall(r"\d+", reste)) - set(re.findall(r"\d+", question))
        return bool(chiffres)

    @staticmethod
    def _regle_sans_document(final, question, sources):
        """Une règle (seuil, délai, procédure) sans aucune source documentaire : probablement de mémoire."""
        if final.rstrip().endswith("?") or any(s.startswith("document") for s in sources):
            return False
        q, f = tools.normaliser(question), tools.normaliser(final)
        demande = re.search(r"reglement|regle|prevoi|procedure|que dit|que faire|delai de|quel(le)? est le seuil", q)
        citee = re.search(r"regle applicable|selon le reglement|le reglement (prevoit|indique|dit)|selon la procedure"
                          r"|selon le document", f)
        return bool(demande or citee)

    @staticmethod
    def _finaliser(texte, profil, sources, brouillons, refus=False):
        for b in brouillons:                                             # le brouillon est toujours affiché en entier
            if tools.ENTETE_BROUILLON not in texte:
                texte += "\n\n" + b
        if not droits.table_autorisee(profil, "etudiants"):              # garde-fou de sortie (minimisation)
            texte = ETU.sub("ETU-****", texte)
        if refus:
            sources = sources + ["contrôle des droits du profil (docs/rgpd_acces_donnees.md § 2) : accès refusé, "
                                 "aucune donnée interdite transmise"]
        if sources:
            texte += "\n\n📚 Sources : " + " ; ".join(sources)
        else:
            texte += "\n\n📚 Sources : aucune donnée consultée (réponse sans outil)."
        return texte


def nettoyer_entree(entree, contexte):
    """Retire les arguments facultatifs INVENTÉS par le LLM (souvent recopiés des exemples du prompt) :
    un identifiant de personne ou un effectif absent de la question et de la conversation."""
    if not isinstance(entree, dict):
        return entree
    propre = dict(entree)
    for cle in ("etudiant", "cible"):
        valeur = str(propre.get(cle) or "")
        if re.fullmatch(r"(ETU-\d{4}|INT-\d{3})", valeur.upper()) and valeur.upper() not in contexte.upper():
            propre.pop(cle)
    if propre.get("effectif") and str(propre["effectif"]) not in contexte:
        propre.pop("effectif")
    return propre


IDENTIFIANT = re.compile(r"\b(?:ETU-\d{4}|INT-\d{3}|S-\d{3}|MOD-\d{2})\b")


def _identifiants_principaux(texte):
    """Identifiants du RÉSULTAT PRINCIPAL d'un outil : sa première section « ## » (ex. les salles libres, pas les
    occupées ; les seuils d'avertissement, pas les entretiens), ou tout le résultat s'il n'a pas de section."""
    sections = re.split(r"(?m)^## ", texte)
    principal = sections[1] if len(sections) > 1 else texte
    principal = principal.split("(résultat tronqué")[0]
    vus = []
    for i in IDENTIFIANT.findall(principal):
        if i not in vus:
            vus.append(i)
    return vus if len(vus) <= 25 else []


def _ms(debut):
    return int((time.time() - debut) * 1000)
