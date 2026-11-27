"""F1 · 9 thématiques x 3 questions types, vérifiées avec le LLM simulé (sans clé).
Lancer : python questions_types.py   (LLM local : python questions_types.py local ; LLM distant : ... llm)"""
import os
import sys
ICI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ICI)
if "local" in sys.argv[1:]:
    os.environ["LLM_MODE"] = "local"
elif "llm" not in sys.argv[1:]:
    os.environ["LLM_MODE"] = "simule"
from llm_client import charger_env, creer_llm  # noqa: E402
charger_env()
from agent import Agent  # noqa: E402

QUESTIONS = {"Étudiants":[("scolarite","Combien d'étudiants sont inscrits en M2 ?"),("scolarite","Quels dossiers d'inscription sont incomplets ?"),("scolarite","Quelle est la situation de ETU-0042 ?")],
"Intervenants":[("rh","Quels contrats d'intervenants se terminent bientôt ?"),("rh","Qui n'a pas déclaré ses heures de novembre ?"),("rh","Quand les vacataires doivent-ils déclarer leurs heures ?")],
"Planning et salles":[("planning","Quelles salles sont libres mardi à 9h ?"),("planning","Y a-t-il des conflits de planning à venir ?"),("planning","Quelles séances dépassent la capacité de leur salle ?")],
"Absences":[("assistant_pedagogique","Combien de justificatifs d'absence sont en attente, par promotion ?"),("scolarite","Qui atteint le seuil d'avertissement en novembre ?"),("assistant_pedagogique","Que dit le règlement sur les retards ?")],
"Notes":[("scolarite","Quelle est la moyenne du module MOD-25 ?"),("scolarite","Quelle est la moyenne du module MOD-03 ?"),("scolarite","Comment est calculée la moyenne d'un module ?")],
"Alternance":[("scolarite","Quelles conventions d'alternance faut-il relancer ?"),("scolarite","Quelles visites de tuteur sont en retard ?"),("scolarite","Que dit la procédure si une convention n'est pas signée ?")],
"Demandes":[("scolarite","Quelles demandes administratives sont en retard ?"),("scolarite","Quel est le délai de traitement d'une attestation de scolarité ?"),("scolarite","Prépare un courrier de relance de convention pour ETU-0069")],
"Finances":[("direction","Quelles échéances de paiement sont dépassées ?"),("scolarite","Prépare un message de relance d'échéance pour ETU-0042"),("scolarite","Que se passe-t-il en cas d'échéance de frais dépassée ?")],
"Qualité":[("direction","Quel est le taux de présence par promotion par rapport à l'objectif ?"),("direction","Quelles anomalies contient la base ?"),("rh","Quel est l'objectif de taux de séances annulées ?")],
}

if __name__ == "__main__":
    llm = creer_llm()
    total = reussies = 0
    for theme, questions in QUESTIONS.items():
        for profil, question in questions:
            agent = Agent(llm)
            corps = agent.repondre(question, profil).split("\n\n📚")[0]
            ok = bool(agent.outils_appeles) and not any(m in corps for m in ("ne peux", "Aucune information", "ERREUR",
                                                                             "pas pu"))
            total, reussies = total + 1, reussies + ok
            print(f"{'✅' if ok else '❌'} {theme:18s} [{profil}] {question} -> {', '.join(agent.outils_appeles)}")
    print(f"\n{reussies}/{total} questions types traitées avec un outil et une source")
