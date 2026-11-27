"""Contexte conversationnel borné : l'API n'a pas de mémoire, c'est notre code qui garde l'historique.
On ne renvoie que les derniers échanges : moins de coût, moins de données personnelles qui circulent."""


class Conversation:
    def __init__(self, max_echanges=5):
        self.max_echanges = max_echanges        # un échange = une question + une réponse
        self.historique = []

    def ajouter(self, role, contenu):
        self.historique.append({"role": role, "content": contenu})
        self.historique = self.historique[-2 * self.max_echanges:]     # borne aussi la mémoire du serveur

    def ajouter_echange(self, question, reponse):
        self.ajouter("user", question)
        self.ajouter("assistant", reponse.split("\n\n📚 Sources")[0])  # l'historique garde la réponse sans sources

    def messages(self):
        """Les derniers échanges seulement, en commençant toujours par un message de l'utilisateur."""
        recents = self.historique[-2 * self.max_echanges:]
        while recents and recents[0]["role"] != "user":     # l'API exige de commencer par l'utilisateur
            recents = recents[1:]
        return list(recents)

    def reinitialiser(self):
        self.historique = []

    def __len__(self):
        return len(self.historique) // 2
