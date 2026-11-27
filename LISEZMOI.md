# Assistant administratif de l'école · NEXA Digital School

**🌐 Application en ligne : https://assistant-nexa.onrender.com** ← *à remplacer par l'adresse réelle après le déploiement (voir § 4)*
**Dépôt GitHub (facultatif) : _à compléter_**
**Équipe : Gwanael PANG, Moufdi BELBOUAB** · M2 Data & IA · BC3 · projet « Création d'un chatbot »

Assistant IA (chatbot agentique) pour le personnel d'une école : il répond en langage naturel à des questions
chiffrées (base SQLite en lecture seule) et de procédure (documents, RAG avec seuil), sur **9 thématiques**,
en respectant les **droits de 5 profils** appliqués dans le code. Il cite ses sources, annonce qu'il est une IA,
sait refuser, et ne fait que préparer des **brouillons à valider par un humain** : il n'envoie rien.
Toutes les données sont **fictives** (identifiants ETU-0001, INT-001).

## 1. Lancer en 5 minutes (Windows, macOS, Linux · Python 3.10 à 3.12)

```bash
cd NOMS_Projet_Assistant
python -m venv .venv
# Windows : .venv\Scripts\activate      macOS / Linux : source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # Windows : copy .env.example .env   puis mettez votre clé dans LLM_API_KEY
python test_projet.py         # 29 tests, aucun besoin de clé
python ui.py                  # puis ouvrir http://127.0.0.1:7860
```

**Pour la correction** : mettez la clé dans `LLM_API_KEY` et laissez `LLM_MODE` commenté (Claude, `claude-haiku-5-5`).
Le `.env` peut aussi être placé dans un dossier parent : il reste ainsi hors du dossier que l'on zippe.

## 1 bis. Tester sans clé API

| Mode (`.env`) | Ce que c'est | Installation |
|---|---|---|
| `LLM_MODE=local` | Un vrai LLM open source (**Qwen 2.5 7B**) qui tourne sur votre machine via **Ollama**. Il comprend des questions libres, sans clé et sans que rien ne sorte de la machine. | Une fois : voir ci-dessous (≈ 5 Go, 8 Go de RAM minimum) |
| `LLM_MODE=simule` | Un faux LLM à base de règles, utilisé par les tests. Il ne comprend que les questions types. | Aucune |

Installer le LLM local (une seule fois) :
```bash
# macOS : brew install ollama        Windows / Linux : https://ollama.com/download
ollama serve                         # laisser tourner (sur macOS l'application Ollama le fait toute seule)
ollama pull qwen2.5:7b               # télécharge le modèle (≈ 4,7 Go)
```
Puis `LLM_MODE=local` dans `.env` et `python ui.py`. Une réponse prend de quelques secondes à une minute
selon la machine. Un autre modèle Ollama peut être choisi avec `LLM_LOCAL_MODEL` (ex. `qwen2.5:3b`, plus léger).
`python recette.py local` refait le jeu de recette avec ce modèle.

## 2. Ce que l'on peut demander (9 thématiques)

| Thématique | Exemples | Outils |
|---|---|---|
| Étudiants | Combien d'étudiants en M2 ? · Dossiers incomplets ? · Situation de ETU-0042 ? | `sql_query` |
| Intervenants | Contrats qui se terminent bientôt ? · Qui n'a pas déclaré ses heures de novembre ? | `contrats_intervenants`, `declarations_heures` |
| Planning et salles | Salles libres mardi à 9 h ? · Conflits à venir ? · Capacités dépassées ? | `salles_libres`, `detecter_conflits`, `verifier_capacites` |
| Absences et retards | Justificatifs en attente ? · Seuil d'avertissement ? · Que dit le règlement ? | `seuils_assiduite`, `search_docs` |
| Notes et évaluations | Moyenne de MOD-25 ? · Notes non saisies ? · Calcul de la moyenne ? | `moyennes_module` |
| Alternance et stages | Conventions à relancer ? · Visites de tuteur en retard ? | `relances_alternance` |
| Demandes administratives | Demandes en retard ? · Délai d'une attestation ? | `demandes_en_retard` |
| Finances des étudiants | Échéances dépassées ? · Brouillon de relance | `echeances_etudiants` |
| Qualité et indicateurs | Taux de présence vs objectif ? · Anomalies de la base ? | `indicateurs_qualite`, `controle_anomalies` |

Plus : `preparer_brouillon` (avertissement, relance de convention, d'échéance, de déclaration, information de conflit).

## 3. Fichiers

| Fichier | Rôle |
|---|---|
| `ui.py` | Couche 1 · interface Gradio (profil, chatbox, historique, réinitialisation, 14 exemples) |
| `agent.py` | Couche 2 · garde-fous en code, routage par domaine, boucle de 5 tours, JSON robuste, sources |
| `tools.py` | Couche 3 · SQL lecture seule + droits (authorizer SQLite), RAG TF-IDF avec seuil, calculs, brouillons |
| `droits.py` | Matrice d'accès des 5 profils (traduction de `docs/rgpd_acces_donnees.md`) |
| `prompts.py` | System prompt en 5 sections (rôle, outils, données, règles, format), construit par profil |
| `llm_client.py` | Appel du LLM (Claude, OpenAI ou local Ollama), nouvelles tentatives (1 s, 2 s, 4 s), erreurs claires |
| `conversation.py` | Historique borné (5 échanges) |
| `journal.py` | Journal d'audit sans contenu (profil, outil, durée, lignes, statut), purge à 6 mois |
| `llm_simule.py` | Faux LLM pour les tests et le travail sans clé |
| `test_projet.py` | 29 tests (dont 13 avec faux LLM et 5 sur les droits) |
| `recette.py` | Jeu de recette : 15 questions + 6 complémentaires, réponses attendues calculées dans la base |
| `questions_types.py` | 9 thématiques × 3 questions types |
| `verifier_rag.py` | Calibrage du seuil du RAG |
| `console.py` | Version console (affiche les outils appelés) |
| `make_zip.py` | Fabrique le zip à rendre, sans `.env`, `.venv`, `__pycache__` |
| `creer_base_nexa.py`, `nexa.db`, `docs/` | Kit enrichi : table `objectifs_qualite`, documents `finances_etudiants.md` et `guide_assistant.md` |
| `render.yaml`, `.python-version` | Déploiement gratuit sur Render |
| `DOSSIER_PROJET.pdf` | Le dossier de projet |

## 4. Mise en ligne gratuite (Render · Hugging Face Spaces est exclu)

1. Poussez ce dossier sur un dépôt GitHub (le `.gitignore` exclut `.env`, `.venv`, `__pycache__`, `journal/`).
2. Sur [render.com](https://render.com) : **New + → Blueprint** et choisissez le dépôt (le fichier `render.yaml`
   est lu automatiquement). Sinon : **New + → Web Service**, build `pip install -r requirements.txt`,
   start `python ui.py`, offre **Free**.
3. Dans **Environment**, saisissez la valeur secrète `LLM_API_KEY` (jamais dans le code ni dans le zip).
   Sans clé, ajoutez `LLM_MODE=simule`.
4. L'application écoute sur le port fourni par Render (`PORT`). Recopiez l'adresse `https://….onrender.com`
   en haut de ce fichier et dans le dossier.

L'offre gratuite met le service en veille après 15 minutes sans visite : le premier chargement prend
environ 1 minute. Ouvrez l'adresse quelques minutes avant la correction.

## 5. Rendre le projet

```bash
python make_zip.py     # crée ../NOMS_Projet_Assistant.zip et vérifie : ni .env, ni .venv, ni __pycache__, ni clé
```
Renommez d'abord le dossier avec les noms de l'équipe (ex. `DUPONT_MARTIN_Projet_Assistant`).
