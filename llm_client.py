"""Client LLM robuste : l'URL, le modèle et la clé viennent de l'environnement (.env en local, secrets de
l'hébergeur en ligne), jamais du code. Nouvelles tentatives avec attente exponentielle sur les erreurs temporaires."""
import os
import time
import logging
import requests

log = logging.getLogger("llm")
CODES_A_RETENTER = (429, 500, 502, 503, 504, 529)      # erreurs temporaires : on réessaie
ICI = os.path.dirname(os.path.abspath(__file__))


def charger_env(chemin=None):
    """Lit le premier fichier .env trouvé (dossier du projet, puis jusqu'à 3 dossiers parents) et remplit
    os.environ sans écraser les variables déjà définies (en ligne, ce sont les secrets de l'hébergeur).
    Chercher dans les parents permet de garder le .env HORS du dossier que l'on zippe."""
    candidats = [chemin] if chemin else [os.path.join(ICI, *([".."] * n), ".env") for n in range(4)]
    for fichier in candidats:
        if fichier and os.path.exists(fichier):
            for ligne in open(fichier, encoding="utf-8"):
                ligne = ligne.strip()
                if "=" in ligne and not ligne.startswith("#"):
                    cle, valeur = ligne.split("=", 1)
                    os.environ.setdefault(cle.strip(), valeur.strip().strip('"').strip("'"))
            return fichier
    return None


class LLMIndisponible(RuntimeError):
    """Le LLM n'a pas pu répondre (réseau, clé, quota) : l'interface affiche un message clair."""


LOCAL_URL = "http://localhost:11434/api/chat"        # Ollama, sur la machine : aucune donnée ne sort
LOCAL_MODELE = "qwen2.5:7b"


class LLMClient:
    """Trois formats : Claude (API Messages, par défaut), OpenAI (/chat/completions) et Ollama local (/api/chat).
    LLM_MODE=local : modèle open source sur la machine, sans clé (LLM_LOCAL_URL et LLM_LOCAL_MODEL facultatifs)."""

    def __init__(self, url=None, api_key=None, model=None, system="", max_retries=3, pause=1.0, timeout=None):
        charger_env()
        self.local = os.environ.get("LLM_MODE") == "local" and url is None
        if self.local:
            self.url = os.environ.get("LLM_LOCAL_URL", LOCAL_URL)
            self.model = model or os.environ.get("LLM_LOCAL_MODEL", LOCAL_MODELE)
            self.api_key = ""
        else:
            self.url = url or os.environ.get("LLM_URL", "https://api.anthropic.com/v1/messages")
            self.api_key = api_key or os.environ.get("LLM_API_KEY", "")
            self.model = model or os.environ.get("LLM_MODEL", "claude-haiku-5-5")
        self.system = system
        self.max_retries = max_retries
        self.pause = pause                          # attente de base, doublée à chaque échec
        self.timeout = timeout or (300 if self.local else 60)     # un modèle local est plus lent

    def chat(self, messages, system=None):
        """Envoie la liste de messages au LLM et renvoie le TEXTE de la réponse."""
        if not self.local and (not self.api_key or "REMPLACER" in self.api_key):
            raise LLMIndisponible("clé API absente : renseignez LLM_API_KEY (ou LLM_MODE=local / simule)")
        system = self.system if system is None else system
        derniere_erreur = None
        for essai in range(1, self.max_retries + 1):
            debut = time.time()
            try:
                if "/api/chat" in self.url:                         # format Ollama (modèle local)
                    corps = {"model": self.model, "stream": False,
                             "messages": [{"role": "system", "content": system}] + messages,
                             "options": {"temperature": 0, "num_ctx": 16384}}   # le prompt dépasse le contexte par défaut
                    r = requests.post(self.url, timeout=self.timeout, json=corps)
                    r.raise_for_status()
                    texte = r.json()["message"]["content"]
                    log.info("LLM local OK | essai %d | %.1f s | %d messages", essai, time.time() - debut, len(messages))
                    return texte
                if "/chat/completions" not in self.url:            # format Claude (API Messages)
                    headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"}
                    corps = {"model": self.model, "system": system, "messages": messages,
                             "max_tokens": 1500, "temperature": 0}
                else:                                               # format OpenAI (Chat Completions)
                    headers = {"Authorization": f"Bearer {self.api_key}"}
                    corps = {"model": self.model, "max_completion_tokens": 1500,
                             "messages": [{"role": "system", "content": system}] + messages}
                r = requests.post(self.url, timeout=self.timeout, headers=headers, json=corps)
                r.raise_for_status()
                donnees = r.json()
                if "/chat/completions" not in self.url:            # on garde les blocs texte (pas la réflexion)
                    texte = "".join(b.get("text", "") for b in donnees["content"] if b.get("type") == "text")
                else:
                    texte = donnees["choices"][0]["message"]["content"]
                # RGPD : on journalise la durée et le nombre de messages, jamais leur contenu
                log.info("LLM OK | essai %d | %.1f s | %d messages", essai, time.time() - debut, len(messages))
                return texte
            except requests.HTTPError as e:
                code = e.response.status_code
                if code not in CODES_A_RETENTER:                    # 400, 401, 404 : inutile de réessayer
                    try:
                        erreur = e.response.json()["error"]
                        detail = erreur["message"] if isinstance(erreur, dict) else str(erreur)   # Claude / Ollama
                    except Exception:
                        detail = "pas de détail"
                    if self.local and code == 404:
                        detail += f" — téléchargez le modèle : ollama pull {self.model}"
                    raise LLMIndisponible(f"Erreur HTTP {code} : {detail}") from e
                derniere_erreur = e
            except (requests.ConnectionError, requests.Timeout) as e:
                derniere_erreur = e
            except (KeyError, IndexError, ValueError) as e:        # réponse illisible
                derniere_erreur = e
            log.warning("LLM essai %d/%d échoué : %s", essai, self.max_retries, type(derniere_erreur).__name__)
            if essai < self.max_retries:
                time.sleep(self.pause * 2 ** (essai - 1))           # attente exponentielle : 1 s, 2 s, 4 s
        if self.local:
            raise LLMIndisponible(f"modèle local injoignable ({self.url}) : lancez Ollama (« ollama serve ») "
                                  f"et téléchargez le modèle (« ollama pull {self.model} »)") from derniere_erreur
        raise LLMIndisponible(f"API injoignable après {self.max_retries} essais") from derniere_erreur


def creer_llm():
    """Choisit le LLM selon LLM_MODE : 'simule' (règles, sans clé), 'local' (Ollama, sans clé),
    sinon le LLM distant de LLM_URL avec la clé LLM_API_KEY (configuration de correction)."""
    charger_env()
    mode = os.environ.get("LLM_MODE", "")
    cle = os.environ.get("LLM_API_KEY", "")
    if not mode and (not cle or "REMPLACER" in cle):
        # En ligne sans clé (hébergeur fraîchement déployé) : l'application reste utilisable avec le LLM simulé,
        # et le bandeau l'indique. Dès qu'une clé est saisie dans les secrets, le LLM distant est utilisé.
        log.warning("aucune clé API : repli sur le LLM simulé")
        os.environ["LLM_MODE"] = mode = "simule"
    if mode == "simule":
        from llm_simule import llm_simule
        return llm_simule
    return LLMClient().chat


def description_mode():
    mode = os.environ.get("LLM_MODE", "")
    if mode == "simule":
        return "LLM simulé (sans clé) : seules les questions types sont comprises"
    if mode == "local":
        return f"LLM local open source ({os.environ.get('LLM_LOCAL_MODEL', LOCAL_MODELE)} via Ollama, sur cette machine)"
    return os.environ.get("LLM_MODEL", "claude-haiku-5-5")
