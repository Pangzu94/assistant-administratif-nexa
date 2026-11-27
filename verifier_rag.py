"""Calibrage du seuil du RAG : meilleur score de questions métier et de questions hors sujet.
Lancer : python verifier_rag.py  — le seuil (tools.SEUIL) doit séparer les deux groupes."""
import tools

METIER = [
    "Que dit le règlement sur les retards ?", "Combien d'absences avant un avertissement ?",
    "Quel est le délai pour une attestation de scolarité ?", "Que faire si une convention n'est pas signée ?",
    "Quand les vacataires déclarent-ils leurs heures ?", "Quelle est la capacité de la salle S-301 ?",
    "Comment est calculée la moyenne d'un module ?", "Quel est l'objectif de taux de présence ?",
    "Quels motifs d'absence sont recevables ?", "Qui a accès aux notes des étudiants ?",
    "Que se passe-t-il en cas d'échéance de frais dépassée ?", "Délai de traitement d'un relevé de notes",
    "visite du tuteur", "seuils d'alerte absences non justifiées", "Combien de temps est conservé le journal du chatbot ?",
    "Quels sont les horaires de l'accueil ?", "Un intervenant peut-il avoir deux séances au même créneau ?",
]
HORS_SUJET = [
    "Quelle est la météo demain à Paris ?", "Quelle est la capitale du Japon ?", "Donne-moi une recette de crêpes",
    "Qui a gagné la coupe du monde de football ?", "Raconte-moi une blague", "Quel est le cours du bitcoin ?",
    "Écris un poème sur la mer",
]

if __name__ == "__main__":
    print(f"{len(tools.CHUNKS)} sections indexées · seuil {tools.SEUIL}")
    for groupe, questions in (("MÉTIER", METIER), ("HORS SUJET", HORS_SUJET)):
        print(f"\n--- {groupe}")
        for q in questions:
            s = tools._scores(q)
            i = s.argmax()
            ok = (s[i] >= tools.SEUIL) == (groupe == "MÉTIER")
            print(f"{'✅' if ok else '❌'} {s[i]:.3f}  {q[:55]:55s} -> {tools.CHUNKS[i]['doc']} § {tools.CHUNKS[i]['section']}")
