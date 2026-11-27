"""Couche 1 · l'interface Gradio de l'assistant administratif NEXA.  Lancer : python ui.py

Choix du profil, chatbox avec historique, bouton de réinitialisation, exemples cliquables (un par thématique).
Changer de profil efface la conversation : les réponses d'un profil ne restent pas à l'écran d'un autre.
"""
import os
import logging

os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")   # aucune télémétrie envoyée à un tiers
import gradio as gr

from llm_client import charger_env, creer_llm, description_mode
charger_env()                           # avant d'importer l'agent : le .env (ou les secrets) doit être lu en premier
import droits
import journal
from agent import Agent, INDISPONIBLE
from conversation import Conversation

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s | %(message)s")
log = logging.getLogger("ui")
journal.purger()                        # conservation du journal : 6 mois

TITRE = "Assistant administratif · NEXA Digital School"
DESCRIPTION = ("🤖 **Vous échangez avec une IA**, pas avec un membre du personnel. Elle répond à partir de la base de "
               "l'école (lecture seule) et des documents de procédure, et cite ses sources. Elle peut se tromper : "
               "**vérifiez les informations importantes** avant d'agir. Elle ne décide rien et n'envoie rien : "
               "les courriers sont des **brouillons à valider par un humain**. Données fictives, identifiants "
               "pseudonymisés : ne saisissez aucun nom ni donnée personnelle.")

EXEMPLES = [
    ("Étudiants", "Combien d'étudiants sont inscrits en M2 ?"),
    ("Étudiants", "Quels dossiers d'inscription sont incomplets ?"),
    ("Intervenants", "Qui n'a pas déclaré ses heures de novembre ?"),
    ("Intervenants", "Quels contrats d'intervenants se terminent bientôt ?"),
    ("Planning", "Quelles salles sont libres mardi à 9h ?"),
    ("Planning", "Y a-t-il des conflits de planning à venir ?"),
    ("Absences", "Qui atteint le seuil d'avertissement en novembre ?"),
    ("Absences + règle", "Combien d'absences non justifiées a ETU-0042 en novembre, et que prévoit le règlement ?"),
    ("Notes", "Quelle est la moyenne du module MOD-25 ?"),
    ("Alternance", "Quelles conventions d'alternance faut-il relancer ?"),
    ("Demandes", "Quelles demandes administratives sont en retard ?"),
    ("Finances", "Quelles échéances de paiement sont dépassées ?"),
    ("Qualité", "Quel est le taux de présence par promotion par rapport à l'objectif ?"),
    ("Brouillon", "Prépare un courrier d'avertissement pour ETU-0011"),
]
CHOIX_PROFILS = [(libelle, cle) for cle, libelle in droits.PROFILS.items()]


LLM = creer_llm()                       # simulé, local (Ollama) ou distant (clé) selon LLM_MODE


def description_profil(profil):
    tables = sorted(droits.TABLES_AUTORISEES[profil] - droits.REFERENTIELS)
    interdites = droits.COLONNES_INTERDITES.get(profil, {})
    detail = "".join(f" (sans {', '.join(sorted(c))})" for c in interdites.values())
    return (f"**Profil {droits.libelle(profil)}** · données accessibles : {', '.join(tables)}{detail}. "
            "Les statistiques agrégées (taux par promotion) sont accessibles à tous les profils.")


def repondre(message, chat, conversation, profil):
    message = (message or "").strip()
    if not message:
        return "", chat, conversation
    try:
        reponse = Agent(LLM).repondre(message, profil, conversation.messages())   # un agent par requête : sessions isolées
    except Exception as e:                              # dernier filet : jamais de trace Python à l'écran
        log.error("réponse impossible : %s", type(e).__name__)      # RGPD : ni la question ni la réponse
        reponse = INDISPONIBLE
    conversation.ajouter_echange(message, reponse)
    chat = chat + [{"role": "user", "content": message}, {"role": "assistant", "content": reponse}]
    return "", chat, conversation


def reinitialiser(conversation):
    conversation.reinitialiser()
    return [], conversation, ""


def changer_profil(profil, conversation):
    conversation.reinitialiser()
    return [], conversation, description_profil(profil)


CSS = """
#entete { background: linear-gradient(120deg, #1e3a8a 0%, #4338ca 55%, #0f766e 100%); border-radius: 18px;
          padding: 22px 28px; color: #fff; }
#entete h1 { color: #fff; margin: 0 0 6px; font-size: 1.9rem; }
#entete p { color: #e0e7ff; margin: 0; }
#entete .badge { display: inline-block; background: rgba(255,255,255,.18); border: 1px solid rgba(255,255,255,.4);
                 border-radius: 999px; padding: 2px 12px; font-size: .8rem; margin-bottom: 8px; }
#avertissement { border-left: 5px solid #f59e0b; background: #fffbeb; padding: 10px 14px; border-radius: 10px; }
#avertissement, #avertissement * { color: #451a03 !important; }
#pied { text-align: center; color: #64748b; font-size: .85rem; }
"""

with gr.Blocks(title=TITRE, fill_width=True) as demo:
    gr.HTML("""<div id="entete"><div class="badge">🎓 NEXA Digital School · Assistant IA interne · données fictives</div>
        <h1>Assistant administratif de l'école</h1>
        <p>Étudiants · intervenants · planning · absences · notes · alternance · demandes · finances · qualité</p></div>""")
    gr.Markdown(DESCRIPTION, elem_id="avertissement")
    if os.environ.get("LLM_MODE") in ("simule", "local"):
        gr.Markdown(f"⚙️ *Mode de test : {description_mode()}.*")
    with gr.Row():
        profil = gr.Dropdown(CHOIX_PROFILS, value="scolarite", label="Votre profil", scale=1,
                             info="Changer de profil efface la conversation.")
        droits_md = gr.Markdown(description_profil("scolarite"))
    conversation = gr.State(Conversation())
    chat = gr.Chatbot(label="Conversation", height=480, buttons=["copy"],
                      placeholder="<div style='text-align:center'><h3>Que voulez-vous savoir ?</h3>"
                                  "<p>Choisissez votre profil, puis un exemple ou votre question.</p></div>")
    with gr.Row():
        question = gr.Textbox(placeholder="Votre question (ex. : Combien d'étudiants en M2 ?)", show_label=False,
                              scale=5, autofocus=True)
        envoyer = gr.Button("Envoyer", variant="primary", scale=1)
        effacer = gr.Button("🔄 Réinitialiser", scale=1)
    gr.Examples(examples=[[q] for _, q in EXEMPLES], inputs=[question], label="Exemples (un clic remplit la question)",
                example_labels=[f"{theme} · {q}" for theme, q in EXEMPLES], examples_per_page=14)
    gr.HTML('<div id="pied">🔒 Droits appliqués par profil dans le code · journal d\'audit sans contenu des '
            'questions · aucun envoi automatique · sources citées dans chaque réponse</div>')

    question.submit(repondre, [question, chat, conversation, profil], [question, chat, conversation])
    envoyer.click(repondre, [question, chat, conversation, profil], [question, chat, conversation])
    effacer.click(reinitialiser, [conversation], [chat, conversation, question])
    profil.change(changer_profil, [profil, conversation], [chat, conversation, droits_md])


if __name__ == "__main__":
    en_ligne = "PORT" in os.environ                     # hébergeur : écoute sur toutes les interfaces
    demo.launch(server_name="0.0.0.0" if en_ligne else "127.0.0.1",
                server_port=int(os.environ.get("PORT", 7860)),
                theme=gr.themes.Soft(primary_hue="indigo", secondary_hue="teal"), css=CSS,
                show_error=False)               # jamais share=True : pas de tunnel public non maîtrisé
