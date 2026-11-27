"""Version console, pour tester l'agent sans interface et voir les outils appelés.
Lancer : python console.py [profil]   (profils : direction, scolarite, rh, planning, assistant_pedagogique)"""
import os
import sys
import logging

from llm_client import charger_env, creer_llm, description_mode
charger_env()
import droits
from agent import Agent
from conversation import Conversation

logging.basicConfig(level=logging.WARNING)
profil = sys.argv[1] if len(sys.argv) > 1 else "scolarite"
if profil not in droits.PROFILS:
    sys.exit(f"profil inconnu ; choisir parmi : {', '.join(droits.PROFILS)}")
llm = creer_llm()
print(f"LLM : {description_mode()}")

conversation = Conversation()
print(f"Assistant administratif NEXA — une IA — profil {droits.libelle(profil)} (tapez 'q' pour quitter)")
while True:
    question = input("\nVous : ").strip()
    if question.lower() in ("q", "quit", "exit", ""):
        break
    agent = Agent(llm)
    reponse = agent.repondre(question, profil, conversation.messages())
    conversation.ajouter_echange(question, reponse)
    for tour, outil, statut, extrait in agent.trace:
        print(f"   [tour {tour}] {outil} ({statut}) -> {extrait}")
    print("Assistant :", reponse)
