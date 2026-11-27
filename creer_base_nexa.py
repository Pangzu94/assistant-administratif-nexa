"""creer_base_nexa.py : génère la base FICTIVE de l'école (même résultat à chaque exécution).

Aucune donnée réelle : les personnes sont des identifiants (ETU-0001, INT-001).
Les règles et les chiffres de cette base et des documents du dossier docs/ sont inventés pour l'exercice.
"""
import os
import random
import sqlite3
from datetime import date, timedelta

random.seed(2026)                                       # graine fixe : mêmes données à chaque exécution
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "nexa.db")
AUJOURDHUI = date(2026, 12, 7)                          # « date du jour » figée (lundi) : le LLM ne la connaît pas

if os.path.exists(DB):
    os.remove(DB)
con = sqlite3.connect(DB)
con.executescript("""
CREATE TABLE promotions (id TEXT PRIMARY KEY, intitule TEXT, niveau TEXT, date_debut TEXT, date_fin TEXT);
CREATE TABLE etudiants (id TEXT PRIMARY KEY, promotion_id TEXT REFERENCES promotions(id), mode TEXT,
                        date_entree TEXT, dossier_statut TEXT, solde_restant REAL, echeance_prochaine TEXT);
                        -- mode : initial / alternance ; echeance_prochaine NULL = frais soldés
CREATE TABLE intervenants (id TEXT PRIMARY KEY, statut TEXT, specialite TEXT, taux_horaire REAL,
                           date_debut_contrat TEXT, date_fin_contrat TEXT);
                           -- taux_horaire NULL = salarié ; date_fin_contrat NULL = contrat sans fin
CREATE TABLE modules (id TEXT PRIMARY KEY, intitule TEXT, promotion_id TEXT REFERENCES promotions(id),
                      volume_heures INTEGER, intervenant_id TEXT REFERENCES intervenants(id));
CREATE TABLE salles (id TEXT PRIMARY KEY, etage INTEGER, capacite INTEGER, equipement TEXT);
CREATE TABLE seances (id INTEGER PRIMARY KEY, module_id TEXT REFERENCES modules(id),
                      salle_id TEXT REFERENCES salles(id), date TEXT, heure_debut TEXT, heure_fin TEXT,
                      modalite TEXT, statut TEXT, motif_annulation TEXT);
                      -- salle_id NULL = distanciel ; statut : prevue / realisee / annulee
CREATE TABLE absences (id INTEGER PRIMARY KEY, etudiant_id TEXT REFERENCES etudiants(id),
                       seance_id INTEGER REFERENCES seances(id), type TEXT, minutes_retard INTEGER,
                       justificatif_statut TEXT, date_signalement TEXT);
                       -- type : absence / retard ; minutes_retard NULL pour une absence
CREATE TABLE notes (id INTEGER PRIMARY KEY, etudiant_id TEXT REFERENCES etudiants(id),
                    module_id TEXT REFERENCES modules(id), type_eval TEXT, note REAL, coefficient REAL, date_eval TEXT);
                    -- note NULL = pas encore saisie
CREATE TABLE entreprises (id TEXT PRIMARY KEY, secteur TEXT, ville TEXT);
CREATE TABLE alternances (id INTEGER PRIMARY KEY, etudiant_id TEXT REFERENCES etudiants(id),
                          entreprise_id TEXT REFERENCES entreprises(id), type TEXT, date_debut TEXT, date_fin TEXT,
                          convention_statut TEXT, visite_tuteur_date TEXT);
                          -- visite_tuteur_date NULL = visite pas encore faite
CREATE TABLE demandes (id INTEGER PRIMARY KEY, etudiant_id TEXT REFERENCES etudiants(id), type TEXT,
                       date_demande TEXT, statut TEXT, date_traitement TEXT);
                       -- date_traitement NULL = pas encore traitée
CREATE TABLE declarations_heures (id INTEGER PRIMARY KEY, intervenant_id TEXT REFERENCES intervenants(id),
                                  mois TEXT, heures_declarees REAL, statut TEXT);
                                  -- statut : a_declarer / declare / paye
""")

def d(x): return x.isoformat()

# --- promotions, salles ------------------------------------------------------------------------
promos = [("B1-DIG-26", "B1 Digital", "Bachelor 1", "2026-09-07", "2027-06-25"),
          ("B3-DBI-26", "B3 Data & Business Intelligence", "Bachelor 3", "2026-09-07", "2027-06-25"),
          ("M1-DIA-26", "M1 Data & IA", "Master 1", "2026-09-14", "2027-07-02"),
          ("M2-DIA-26", "M2 Data & IA", "Master 2", "2026-09-14", "2027-07-02"),
          ("B2-MKT-26", "B2 Marketing digital", "Bachelor 2", "2026-09-07", "2027-06-25")]
con.executemany("INSERT INTO promotions VALUES (?,?,?,?,?)", promos)
salles = [("S-101", 1, 30, "videoprojecteur"), ("S-102", 1, 30, "videoprojecteur"),
          ("S-201", 2, 24, "postes informatiques, videoprojecteur"), ("S-202", 2, 24, "postes informatiques, videoprojecteur"),
          ("S-301", 3, 40, "amphi, micro, videoprojecteur"), ("S-302", 3, 16, "salle de reunion, ecran")]
con.executemany("INSERT INTO salles VALUES (?,?,?,?)", salles)

# --- intervenants ------------------------------------------------------------------------------
specs = ["Python", "Power BI", "SQL", "Statistiques", "Machine learning", "IA generative", "Marketing", "Gestion de projet",
         "Web", "Droit du numerique", "Anglais", "Communication"]
interv = []
for i in range(1, 19):
    salarie = i <= 5
    debut = date(2022, 1, 1) + timedelta(days=random.randint(0, 1400))
    fin = None if salarie or random.random() < 0.35 else AUJOURDHUI + timedelta(days=random.randint(-40, 200))
    interv.append((f"INT-{i:03d}", "salarie" if salarie else "vacataire", specs[(i - 1) % len(specs)],
                   None if salarie else float(random.choice([35, 40, 45, 50, 55])), d(debut), d(fin) if fin else None))
con.executemany("INSERT INTO intervenants VALUES (?,?,?,?,?,?)", interv)

# --- modules -----------------------------------------------------------------------------------
catalogue = {"B1-DIG-26": ["Culture numerique", "Bureautique et outils collaboratifs", "Initiation Python", "Communication ecrite", "Anglais professionnel", "Web : HTML et CSS"],
             "B2-MKT-26": ["Strategie marketing", "Reseaux sociaux", "SEO et contenu", "Analyse de donnees marketing", "Anglais professionnel", "Gestion de projet digital"],
             "B3-DBI-26": ["Programmation en Python", "Power BI", "SQL et bases de donnees", "Statistiques appliquees", "Gestion de projet", "Droit du numerique"],
             "M1-DIA-26": ["Machine learning", "Statistiques et modele SARIMAX", "Python avance", "SQL avance", "Visualisation de donnees", "Ethique de l'IA"],
             "M2-DIA-26": ["IA agentique et RAG", "Projet : creation d'un chatbot", "Deep learning", "MLOps", "Gouvernance des donnees", "Management de projet data"]}
modules, mi = [], 1
for p, noms in catalogue.items():
    for n in noms:
        modules.append((f"MOD-{mi:02d}", n, p, random.choice([14, 21, 28, 35]), f"INT-{random.randint(1, 18):03d}"))
        mi += 1
con.executemany("INSERT INTO modules VALUES (?,?,?,?,?)", modules)
mod_par_promo = {p: [m for m in modules if m[2] == p] for p, *_ in promos}

# --- séances (planning sans conflit, puis 3 conflits injectés volontairement) -------------------
crenaux = [("09:00", "12:30"), ("13:30", "17:00")]
occ_salle, occ_int = set(), set()
seances, sid = [], 1
motifs = ["absence_intervenant", "salle_indisponible", "jour_ferie"]
lundi = date(2026, 9, 7)
for p, *_ in promos:
    jours_cours = random.choice([(0, 1, 3), (1, 2, 3), (0, 2, 4)])
    for semaine in range(0, 22):
        for j in jours_cours:
            jour = lundi + timedelta(weeks=semaine, days=j)
            if jour.month == 12 and jour.day >= 21 or (jour.month == 1 and jour.day <= 3):
                continue                                    # vacances de fin d'année
            for hd, hf in crenaux:
                random.shuffle(mod_par_promo[p])
                for m in mod_par_promo[p]:
                    if (m[4], d(jour), hd) in occ_int:
                        continue
                    distanciel = random.random() < 0.2
                    libres = [s for s in salles if (s[0], d(jour), hd) not in occ_salle]
                    if not distanciel and not libres:
                        continue
                    salle = None if distanciel else random.choice(libres)[0]
                    statut = "prevue" if jour >= AUJOURDHUI else ("annulee" if random.random() < 0.03 else "realisee")
                    motif = random.choice(motifs) if statut == "annulee" else None
                    seances.append((sid, m[0], salle, d(jour), hd, hf, "distanciel" if distanciel else "presentiel", statut, motif))
                    occ_int.add((m[4], d(jour), hd))
                    if salle:
                        occ_salle.add((salle, d(jour), hd))
                    sid += 1
                    break
con.executemany("INSERT INTO seances VALUES (?,?,?,?,?,?,?,?,?)", seances)

# conflits injectés (documentés dans la fiche intervenant) : 2 conflits de salle + 1 conflit d'intervenant
futures = [s for s in seances if s[7] == "prevue" and s[2] and s[6] == "presentiel"]
random.shuffle(futures)
mods = {m[0]: m for m in modules}
dates_prises = set()
nb_salle = 0
for s in futures:
    if s[3] in dates_prises:
        continue
    if nb_salle < 2:                                        # même salle, même créneau, autre module dont l'intervenant est libre
        candidats = [m for m in modules if m[0] != s[1] and (m[4], s[3], s[4]) not in occ_int]
        if not candidats:
            continue
        autre = random.choice(candidats)
        con.execute("INSERT INTO seances VALUES (?,?,?,?,?,?,?,?,?)", (sid, autre[0], s[2], s[3], s[4], s[5], "presentiel", "prevue", None)); sid += 1
        occ_int.add((autre[4], s[3], s[4])); nb_salle += 1; dates_prises.add(s[3])
    else:                                                   # même intervenant, même créneau, autre salle
        libres = [x[0] for x in salles if (x[0], s[3], s[4]) not in occ_salle]
        if not libres:
            continue
        mod_s = mods[s[1]]
        autre_mod = random.choice([m for m in modules if m[4] != mod_s[4]])
        con.execute("INSERT INTO modules VALUES (?,?,?,?,?)", ("MOD-99", "Atelier exceptionnel", autre_mod[2], 7, mod_s[4]))
        con.execute("INSERT INTO seances VALUES (?,?,?,?,?,?,?,?,?)", (sid, "MOD-99", libres[0], s[3], s[4], s[5], "presentiel", "prevue", None)); sid += 1
        break

# --- étudiants ---------------------------------------------------------------------------------
effectifs = {"B1-DIG-26": 34, "B2-MKT-26": 28, "B3-DBI-26": 32, "M1-DIA-26": 26, "M2-DIA-26": 24}
etudiants, n = [], 1
for p, eff in effectifs.items():
    for _ in range(eff):
        mode = "alternance" if p[0] in "BM" and p not in ("B1-DIG-26",) and random.random() < 0.55 else "initial"
        entree = date(2026, 9, 7) + timedelta(days=random.randint(0, 20))
        statut = random.choices(["complet", "pieces manquantes"], [0.88, 0.12])[0]
        solde = 0.0 if random.random() < 0.6 else float(random.choice([250, 500, 750, 1200, 2400]))
        ech = None if solde == 0 else d(AUJOURDHUI + timedelta(days=random.randint(-20, 60)))
        etudiants.append((f"ETU-{n:04d}", p, mode, d(entree), statut, solde, ech)); n += 1
con.executemany("INSERT INTO etudiants VALUES (?,?,?,?,?,?,?)", etudiants)
par_promo = {p: [e[0] for e in etudiants if e[1] == p] for p in effectifs}

# --- absences et retards (sur les séances réalisées) ---------------------------------------------
seance_promo = {s[0]: mods[s[1]][2] for s in seances}
aid, rows = 1, []
for s in seances:
    if s[7] != "realisee":
        continue
    for e in par_promo[seance_promo[s[0]]]:
        r = random.random()
        if r < 0.05:
            just = random.choices(["aucun", "en_attente", "valide", "refuse"], [0.35, 0.15, 0.42, 0.08])[0]
            rows.append((aid, e, s[0], "absence", None, just, s[3])); aid += 1
        elif r < 0.12:
            rows.append((aid, e, s[0], "retard", random.choice([5, 10, 15, 20, 30, 45]), "aucun", s[3])); aid += 1
con.executemany("INSERT INTO absences VALUES (?,?,?,?,?,?,?)", rows)

# --- notes ---------------------------------------------------------------------------------------
rows, nid = [], 1
for m in modules:
    if m[0] == "MOD-99":
        continue
    for e in par_promo[m[2]]:
        for typ, coef, dt in (("controle", 1.0, "2026-11-12"), ("projet", 2.0, "2026-12-03")):
            note = None if random.random() < 0.08 else round(min(20, max(0, random.gauss(12.5, 3.2))), 1)
            rows.append((nid, e, m[0], typ, note, coef, dt)); nid += 1
con.executemany("INSERT INTO notes VALUES (?,?,?,?,?,?,?)", rows)

# --- entreprises et alternances ------------------------------------------------------------------
secteurs = ["Banque", "Retail", "Sante (SI)", "Industrie", "Conseil", "Media", "Transport", "Energie"]
villes = ["Paris", "Lyon", "Lille", "Nantes", "Bordeaux", "Toulouse"]
con.executemany("INSERT INTO entreprises VALUES (?,?,?)", [(f"ENT-{i:02d}", random.choice(secteurs), random.choice(villes)) for i in range(1, 41)])
rows, aid2 = [], 1
for e in etudiants:
    if e[2] == "alternance" or (e[1] in ("B3-DBI-26", "M1-DIA-26") and random.random() < 0.3):
        typ = "alternance" if e[2] == "alternance" else "stage"
        debut = date(2026, 9, 1) + timedelta(days=random.randint(0, 60))
        fin = debut + timedelta(days=random.choice([180, 365, 730]) if typ == "alternance" else 120)
        conv = random.choices(["signee", "en_attente", "a_relancer"], [0.75, 0.15, 0.10])[0]
        visite = None if random.random() < 0.6 else d(debut + timedelta(days=random.randint(30, 90)))
        rows.append((aid2, e[0], f"ENT-{random.randint(1, 40):02d}", typ, d(debut), d(fin), conv, visite)); aid2 += 1
con.executemany("INSERT INTO alternances VALUES (?,?,?,?,?,?,?,?)", rows)

# --- demandes administratives --------------------------------------------------------------------
types = ["attestation_scolarite", "releve_notes", "certificat_assiduite", "changement_groupe", "convention_stage"]
rows = []
for i in range(1, 161):
    e = random.choice(etudiants)[0]
    dem = AUJOURDHUI - timedelta(days=random.randint(0, 45))
    traitee = random.random() < 0.7
    rows.append((i, e, random.choice(types), d(dem), "traitee" if traitee else "en_cours",
                 d(dem + timedelta(days=random.randint(1, 8))) if traitee else None))
con.executemany("INSERT INTO demandes VALUES (?,?,?,?,?,?)", rows)

# --- déclarations d'heures des intervenants ------------------------------------------------------
rows, hid = [], 1
for iv in interv:
    for mois, st in (("2026-09", "paye"), ("2026-10", "paye"), ("2026-11", random.choice(["declare", "a_declarer"]))):
        rows.append((hid, iv[0], mois, float(random.choice([7, 14, 21, 28, 35])), st)); hid += 1
con.executemany("INSERT INTO declarations_heures VALUES (?,?,?,?,?)", rows)

# --- AJOUT DE L'ÉQUIPE : objectifs qualité (table de référence, aucune donnée personnelle) -------
# Ajoutée APRÈS tous les tirages aléatoires : les 12 tables du kit restent identiques, ligne pour ligne.
# Elle reprend les cibles de docs/qualite_indicateurs.md pour que l'agent compare un chiffre à son objectif
# sans le recopier de mémoire.
con.executescript("""
CREATE TABLE objectifs_qualite (indicateur TEXT PRIMARY KEY, cible REAL, seuil_alerte REAL, sens TEXT,
                                unite TEXT, document TEXT);
                                -- sens : 'min' = la valeur doit rester AU-DESSUS de la cible ; 'max' = EN DESSOUS
""")
con.executemany("INSERT INTO objectifs_qualite VALUES (?,?,?,?,?,?)", [
    ("taux_presence", 90.0, 85.0, "min", "%", "qualite_indicateurs.md § 1"),
    ("satisfaction_module", 4.0, 3.5, "min", "/5", "qualite_indicateurs.md § 2"),
    ("demandes_dans_les_delais", 95.0, None, "min", "%", "qualite_indicateurs.md § 3"),
    ("taux_seances_annulees", 3.0, None, "max", "%", "qualite_indicateurs.md § 4"),
    ("conventions_signees", 100.0, None, "min", "%", "qualite_indicateurs.md § 5"),
])

con.commit()
for t in ["promotions", "etudiants", "intervenants", "modules", "salles", "seances", "absences", "notes",
          "entreprises", "alternances", "demandes", "declarations_heures", "objectifs_qualite"]:
    print(f"{t:22s}", con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
con.close()
