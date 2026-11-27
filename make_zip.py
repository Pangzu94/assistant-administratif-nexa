"""Fabrique le zip à rendre, SANS .env, .venv, __pycache__ ni journal, puis le vérifie.
Lancer : python make_zip.py   -> ../<NOM_DU_DOSSIER>.zip   (équivalent multiplateforme des commandes PowerShell
de l'énoncé). Renommez d'abord le dossier avec les noms de l'équipe : DUPONT_MARTIN_Projet_Assistant."""
import os
import re
import sys
import zipfile

ICI = os.path.dirname(os.path.abspath(__file__))
NOM = os.path.basename(ICI)
EXCLUS = {".env", ".venv", "venv", "__pycache__", "journal", ".gradio", ".DS_Store", ".git", ".pytest_cache"}
CLE = re.compile(rb"sk-ant-[A-Za-z0-9_-]{20,}")


def main():
    cible = os.path.join(os.path.dirname(ICI), f"{NOM}.zip")
    n = 0
    with zipfile.ZipFile(cible, "w", zipfile.ZIP_DEFLATED) as z:
        for racine, dossiers, fichiers in os.walk(ICI):
            dossiers[:] = sorted(d for d in dossiers if d not in EXCLUS)
            for f in sorted(fichiers):
                if f in EXCLUS or f.endswith((".zip", ".pyc")):
                    continue
                chemin = os.path.join(racine, f)
                if CLE.search(open(chemin, "rb").read()):
                    sys.exit(f"ARRÊT : une clé API a été trouvée dans {chemin}")
                z.write(chemin, os.path.join(NOM, os.path.relpath(chemin, ICI)))
                n += 1
    with zipfile.ZipFile(cible) as z:
        interdits = [x for x in z.namelist() if set(x.split("/")) & {".env", ".venv", "__pycache__"}]
    if interdits:
        sys.exit(f"ARRÊT : éléments interdits dans le zip : {interdits}")
    print(f"{cible} : {n} fichiers, ni .env, ni .venv, ni __pycache__, aucune clé API.")


if __name__ == "__main__":
    main()
