#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Inventaire du matériel informatique — Administration publique
=============================================================
Programme complet de saisie et de gestion d'inventaire, en français,
utilisant uniquement la bibliothèque standard de Python.

- Version WEB (http.server) dans l esprit de GLPI
  (barre supérieure sombre, menu de navigation, liste du parc,
  fiche matériel à onglets, tableau de bord)
- Base de données SQLite (fichier inventaire.db, créé automatiquement)
- Aucune installation requise : Python 3.10 ou plus suffit.

Lancement :
    python app.py -> serveur web
"""

import argparse
import csv
import ipaddress
import os
import re
import shutil
import sqlite3
import sys
from datetime import date, datetime, timedelta

# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------

DOSSIER = os.path.dirname(os.path.abspath(__file__))
BASE_DEFAUT = os.path.join(DOSSIER, "inventaire.db")

TYPES_MATERIEL = [
    "PC fixe", "PC portable", "Serveur", "Switch", "Routeur",
    "Imprimante", "Écran", "Téléphone IP", "Onduleur", "Autre",
]

ETATS = ["En service", "En stock", "En réparation", "Hors service", "Réformé"]

# Champs du matériel : (nom_colonne, libellé français)
CHAMPS = [
    ("numero_inventaire", "Numéro d'inventaire"),
    ("type_materiel", "Type"),
    ("marque", "Marque"),
    ("modele", "Modèle"),
    ("numero_serie", "Numéro de série"),
    ("utilisateur", "Utilisateur / agent affecté"),
    ("service", "Service / direction"),
    ("localisation", "Bâtiment / bureau / localisation"),
    ("adresse_ip", "Adresse IP"),
    ("adresse_mac", "Adresse MAC"),
    ("systeme_exploitation", "Système d'exploitation"),
    ("date_acquisition", "Date d'acquisition (AAAA-MM-JJ)"),
    ("fournisseur", "Fournisseur"),
    ("marche_bon_commande", "Marché / bon de commande"),
    ("prix_achat", "Prix d'achat (€)"),
    ("date_fin_garantie", "Date de fin de garantie (AAAA-MM-JJ)"),
    ("etat", "État"),
    ("observations", "Observations"),
]
NOMS_CHAMPS = [c[0] for c in CHAMPS]


class ErreurValidation(Exception):
    """Erreur de saisie, avec un message clair en français."""


# ---------------------------------------------------------------------------
# Validation des saisies
# ---------------------------------------------------------------------------

def valider_date(valeur, libelle):
    """Vérifie qu'une date est au format AAAA-MM-JJ. Retourne la date ou None."""
    valeur = (valeur or "").strip()
    if not valeur:
        return None
    try:
        return datetime.strptime(valeur, "%Y-%m-%d").date()
    except ValueError:
        raise ErreurValidation(
            f"{libelle} : format invalide « {valeur} ». "
            "Utilisez le format AAAA-MM-JJ, par exemple 2026-01-15."
        )


def valider_ip(valeur):
    valeur = (valeur or "").strip()
    if not valeur:
        return ""
    try:
        ipaddress.ip_address(valeur)
    except ValueError:
        raise ErreurValidation(
            f"Adresse IP invalide : « {valeur} ». "
            "Exemple correct : 192.168.1.50"
        )
    return valeur


def normaliser_mac(valeur):
    """Normalise une adresse MAC au format AA:BB:CC:DD:EE:FF."""
    valeur = (valeur or "").strip()
    if not valeur:
        return ""
    hex_digits = re.sub(r"[:\-.\s]", "", valeur)
    if not re.fullmatch(r"[0-9A-Fa-f]{12}", hex_digits):
        raise ErreurValidation(
            f"Adresse MAC invalide : « {valeur} ». "
            "Exemple correct : AA:BB:CC:DD:EE:FF"
        )
    hex_digits = hex_digits.upper()
    return ":".join(hex_digits[i:i + 2] for i in range(0, 12, 2))


def valider_prix(valeur):
    """Accepte 1234.56, 1234,56 ou 1 234,56. Retourne un float ou None."""
    if valeur is None or valeur == "":
        return None
    if isinstance(valeur, (int, float)):
        prix = float(valeur)
    else:
        texte = str(valeur).strip().replace("€", "").replace(" ", "").replace(",", ".")
        if not texte:
            return None
        try:
            prix = float(texte)
        except ValueError:
            raise ErreurValidation(
                f"Prix d'achat invalide : « {valeur} ». Exemple correct : 899,99"
            )
    if prix < 0:
        raise ErreurValidation("Le prix d'achat ne peut pas être négatif.")
    return prix


def nettoyer_et_valider(donnees):
    """Nettoie et valide un dictionnaire de champs. Retourne le dict propre."""
    propre = {}
    for nom in NOMS_CHAMPS:
        valeur = donnees.get(nom, "")
        if isinstance(valeur, str):
            valeur = valeur.strip()
        propre[nom] = valeur

    if not propre["type_materiel"]:
        propre["type_materiel"] = "Autre"
    if propre["type_materiel"] not in TYPES_MATERIEL:
        raise ErreurValidation(
            f"Type inconnu : « {propre['type_materiel']} ». "
            f"Choix possibles : {', '.join(TYPES_MATERIEL)}."
        )
    if not propre["etat"]:
        propre["etat"] = "En stock"
    if propre["etat"] not in ETATS:
        raise ErreurValidation(
            f"État inconnu : « {propre['etat']} ». "
            f"Choix possibles : {', '.join(ETATS)}."
        )

    valider_date(propre["date_acquisition"], "Date d'acquisition")
    valider_date(propre["date_fin_garantie"], "Date de fin de garantie")
    if propre["date_acquisition"] and propre["date_fin_garantie"]:
        if propre["date_fin_garantie"] < propre["date_acquisition"]:
            raise ErreurValidation(
                "La date de fin de garantie est antérieure à la date d'acquisition."
            )

    propre["adresse_ip"] = valider_ip(propre["adresse_ip"])
    propre["adresse_mac"] = normaliser_mac(propre["adresse_mac"])
    propre["prix_achat"] = valider_prix(propre["prix_achat"])
    return propre


# ---------------------------------------------------------------------------
# Couche base de données (testable sans interface graphique)
# ---------------------------------------------------------------------------

class BaseInventaire:
    """Gestion de la base SQLite de l'inventaire."""

    def __init__(self, chemin=BASE_DEFAUT):
        self.chemin = chemin
        self.connexion = sqlite3.connect(chemin)
        self.connexion.row_factory = sqlite3.Row
        self.connexion.execute("PRAGMA foreign_keys = ON")
        self._creer_tables()

    def fermer(self):
        self.connexion.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.fermer()

    def _creer_tables(self):
        self.connexion.executescript(
            """
            CREATE TABLE IF NOT EXISTS materiels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                numero_inventaire TEXT NOT NULL UNIQUE,
                type_materiel TEXT NOT NULL DEFAULT 'Autre',
                marque TEXT DEFAULT '',
                modele TEXT DEFAULT '',
                numero_serie TEXT DEFAULT '',
                utilisateur TEXT DEFAULT '',
                service TEXT DEFAULT '',
                localisation TEXT DEFAULT '',
                adresse_ip TEXT DEFAULT '',
                adresse_mac TEXT DEFAULT '',
                systeme_exploitation TEXT DEFAULT '',
                date_acquisition TEXT DEFAULT '',
                fournisseur TEXT DEFAULT '',
                marche_bon_commande TEXT DEFAULT '',
                prix_achat REAL,
                date_fin_garantie TEXT DEFAULT '',
                etat TEXT NOT NULL DEFAULT 'En stock',
                observations TEXT DEFAULT '',
                date_creation TEXT DEFAULT '',
                date_modification TEXT DEFAULT ''
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_numero_serie_unique
                ON materiels(numero_serie) WHERE numero_serie <> '';
            CREATE TABLE IF NOT EXISTS historique (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                materiel_id INTEGER NOT NULL REFERENCES materiels(id) ON DELETE CASCADE,
                date_action TEXT NOT NULL,
                action TEXT NOT NULL,
                ancien_utilisateur TEXT DEFAULT '',
                nouvel_utilisateur TEXT DEFAULT '',
                commentaire TEXT DEFAULT ''
            );
            """
        )
        self.connexion.commit()

    # -- Numéro d'inventaire automatique -----------------------------------
    def generer_numero_inventaire(self, annee=None):
        """Génère un numéro du type INV-2026-0001, non encore utilisé."""
        annee = annee or date.today().year
        prefixe = f"INV-{annee}-"
        lignes = self.connexion.execute(
            "SELECT numero_inventaire FROM materiels WHERE numero_inventaire LIKE ?",
            (prefixe + "%",),
        ).fetchall()
        maxi = 0
        for ligne in lignes:
            suffixe = ligne[0][len(prefixe):]
            if suffixe.isdigit():
                maxi = max(maxi, int(suffixe))
        return f"{prefixe}{maxi + 1:04d}"

    # -- Historique ---------------------------------------------------------
    def _ajouter_historique(self, materiel_id, action, ancien="", nouveau="",
                            commentaire=""):
        self.connexion.execute(
            "INSERT INTO historique (materiel_id, date_action, action, "
            "ancien_utilisateur, nouvel_utilisateur, commentaire) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (materiel_id, datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
             action, ancien or "", nouveau or "", commentaire or ""),
        )

    def historique(self, materiel_id):
        lignes = self.connexion.execute(
            "SELECT * FROM historique WHERE materiel_id = ? ORDER BY id DESC",
            (materiel_id,),
        ).fetchall()
        return [dict(l) for l in lignes]

    # -- CRUD ---------------------------------------------------------------
    def ajouter(self, donnees):
        """Ajoute un matériel. Retourne son id. Lève ErreurValidation si souci."""
        propre = nettoyer_et_valider(donnees)
        if not propre["numero_inventaire"]:
            propre["numero_inventaire"] = self.generer_numero_inventaire()

        existe = self.connexion.execute(
            "SELECT id FROM materiels WHERE numero_inventaire = ?",
            (propre["numero_inventaire"],),
        ).fetchone()
        if existe:
            raise ErreurValidation(
                f"Le numéro d'inventaire « {propre['numero_inventaire']} » "
                "existe déjà."
            )
        if propre["numero_serie"]:
            existe = self.connexion.execute(
                "SELECT numero_inventaire FROM materiels WHERE numero_serie = ?",
                (propre["numero_serie"],),
            ).fetchone()
            if existe:
                raise ErreurValidation(
                    f"Le numéro de série « {propre['numero_serie']} » est déjà "
                    f"enregistré (matériel {existe[0]})."
                )

        maintenant = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        colonnes = ", ".join(NOMS_CHAMPS) + ", date_creation, date_modification"
        marqueurs = ", ".join("?" for _ in NOMS_CHAMPS) + ", ?, ?"
        valeurs = [propre[n] for n in NOMS_CHAMPS] + [maintenant, maintenant]
        curseur = self.connexion.execute(
            f"INSERT INTO materiels ({colonnes}) VALUES ({marqueurs})", valeurs
        )
        materiel_id = curseur.lastrowid
        self._ajouter_historique(
            materiel_id, "Création", nouveau=propre["utilisateur"],
            commentaire=f"Matériel {propre['numero_inventaire']} créé.",
        )
        self.connexion.commit()
        return materiel_id

    def modifier(self, materiel_id, donnees):
        actuel = self.obtenir(materiel_id)
        if actuel is None:
            raise ErreurValidation("Matériel introuvable.")
        propre = nettoyer_et_valider(donnees)
        if not propre["numero_inventaire"]:
            propre["numero_inventaire"] = actuel["numero_inventaire"]

        existe = self.connexion.execute(
            "SELECT id FROM materiels WHERE numero_inventaire = ? AND id <> ?",
            (propre["numero_inventaire"], materiel_id),
        ).fetchone()
        if existe:
            raise ErreurValidation(
                f"Le numéro d'inventaire « {propre['numero_inventaire']} » "
                "existe déjà."
            )
        if propre["numero_serie"]:
            existe = self.connexion.execute(
                "SELECT numero_inventaire FROM materiels "
                "WHERE numero_serie = ? AND id <> ?",
                (propre["numero_serie"], materiel_id),
            ).fetchone()
            if existe:
                raise ErreurValidation(
                    f"Le numéro de série « {propre['numero_serie']} » est déjà "
                    f"enregistré (matériel {existe[0]})."
                )

        affectations = ", ".join(f"{n} = ?" for n in NOMS_CHAMPS)
        valeurs = [propre[n] for n in NOMS_CHAMPS]
        valeurs.append(datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        valeurs.append(materiel_id)
        self.connexion.execute(
            f"UPDATE materiels SET {affectations}, date_modification = ? WHERE id = ?",
            valeurs,
        )
        if propre["utilisateur"] != (actuel["utilisateur"] or ""):
            action = "Affectation" if propre["utilisateur"] else "Restitution"
            self._ajouter_historique(
                materiel_id, action,
                ancien=actuel["utilisateur"], nouveau=propre["utilisateur"],
            )
        else:
            self._ajouter_historique(materiel_id, "Modification")
        self.connexion.commit()

    def supprimer(self, materiel_id):
        actuel = self.obtenir(materiel_id)
        if actuel is None:
            raise ErreurValidation("Matériel introuvable.")
        self.connexion.execute(
            "DELETE FROM historique WHERE materiel_id = ?", (materiel_id,)
        )
        self.connexion.execute("DELETE FROM materiels WHERE id = ?", (materiel_id,))
        self.connexion.commit()

    def obtenir(self, materiel_id):
        ligne = self.connexion.execute(
            "SELECT * FROM materiels WHERE id = ?", (materiel_id,)
        ).fetchone()
        return dict(ligne) if ligne else None

    def obtenir_par_numero(self, numero_inventaire):
        ligne = self.connexion.execute(
            "SELECT * FROM materiels WHERE numero_inventaire = ?",
            (numero_inventaire,),
        ).fetchone()
        return dict(ligne) if ligne else None

    # -- Affectation / restitution -------------------------------------------
    def affecter(self, materiel_id, utilisateur, commentaire=""):
        actuel = self.obtenir(materiel_id)
        if actuel is None:
            raise ErreurValidation("Matériel introuvable.")
        utilisateur = (utilisateur or "").strip()
        if not utilisateur:
            raise ErreurValidation("Indiquez le nom de l'agent à qui affecter le matériel.")
        donnees = {n: actuel[n] for n in NOMS_CHAMPS}
        donnees["utilisateur"] = utilisateur
        if actuel["etat"] == "En stock":
            donnees["etat"] = "En service"
        # modifier() écrit l'historique d'affectation ; on ajoute le commentaire
        self.modifier(materiel_id, donnees)
        if commentaire:
            self._ajouter_historique(
                materiel_id, "Commentaire",
                ancien=actuel["utilisateur"], nouveau=utilisateur,
                commentaire=commentaire,
            )
            self.connexion.commit()

    def restituer(self, materiel_id, commentaire=""):
        actuel = self.obtenir(materiel_id)
        if actuel is None:
            raise ErreurValidation("Matériel introuvable.")
        donnees = {n: actuel[n] for n in NOMS_CHAMPS}
        donnees["utilisateur"] = ""
        if actuel["etat"] == "En service":
            donnees["etat"] = "En stock"
        self.modifier(materiel_id, donnees)
        if commentaire:
            self._ajouter_historique(
                materiel_id, "Commentaire",
                ancien=actuel["utilisateur"], nouveau="",
                commentaire=commentaire,
            )
            self.connexion.commit()

    # -- Recherche ------------------------------------------------------------
    def rechercher(self, texte="", type_materiel="", etat="", service=""):
        """Recherche plein texte + filtres. Retourne une liste de dicts."""
        conditions, parametres = [], []
        texte = (texte or "").strip()
        if texte:
            motif = f"%{texte}%"
            champs_texte = [
                "numero_inventaire", "marque", "modele", "numero_serie",
                "utilisateur", "service", "localisation", "adresse_ip",
                "adresse_mac", "systeme_exploitation", "fournisseur",
                "marche_bon_commande", "observations",
            ]
            conditions.append(
                "(" + " OR ".join(f"{c} LIKE ?" for c in champs_texte) + ")"
            )
            parametres.extend([motif] * len(champs_texte))
        if type_materiel:
            conditions.append("type_materiel = ?")
            parametres.append(type_materiel)
        if etat:
            conditions.append("etat = ?")
            parametres.append(etat)
        if service:
            conditions.append("service = ?")
            parametres.append(service)
        sql = "SELECT * FROM materiels"
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        sql += " ORDER BY numero_inventaire"
        lignes = self.connexion.execute(sql, parametres).fetchall()
        return [dict(l) for l in lignes]

    def liste_services(self):
        lignes = self.connexion.execute(
            "SELECT DISTINCT service FROM materiels WHERE service <> '' "
            "ORDER BY service"
        ).fetchall()
        return [l[0] for l in lignes]

    def nombre_total(self):
        return self.connexion.execute(
            "SELECT COUNT(*) FROM materiels"
        ).fetchone()[0]

    # -- Statistiques ---------------------------------------------------------
    def statistiques(self):
        total = self.nombre_total()
        valeur = self.connexion.execute(
            "SELECT COALESCE(SUM(prix_achat), 0) FROM materiels"
        ).fetchone()[0]

        def par_colonne(colonne):
            lignes = self.connexion.execute(
                f"SELECT {colonne}, COUNT(*) FROM materiels "
                f"GROUP BY {colonne} ORDER BY COUNT(*) DESC"
            ).fetchall()
            return {(l[0] or "(non renseigné)"): l[1] for l in lignes}

        return {
            "total": total,
            "valeur_totale": float(valeur),
            "par_type": par_colonne("type_materiel"),
            "par_etat": par_colonne("etat"),
            "par_service": par_colonne("service"),
            "alertes_garantie": len(self.alertes_garantie()),
        }

    # -- Alertes garantie -----------------------------------------------------
    def alertes_garantie(self, jours=90, aujourd_hui=None):
        """Matériels dont la garantie est expirée ou expire sous `jours` jours."""
        aujourd_hui = aujourd_hui or date.today()
        limite = aujourd_hui + timedelta(days=jours)
        lignes = self.connexion.execute(
            "SELECT * FROM materiels WHERE date_fin_garantie <> '' "
            "AND date_fin_garantie <= ? AND etat <> 'Réformé' "
            "ORDER BY date_fin_garantie",
            (limite.isoformat(),),
        ).fetchall()
        resultat = []
        for ligne in lignes:
            materiel = dict(ligne)
            fin = valider_date(materiel["date_fin_garantie"], "Date de fin de garantie")
            materiel["jours_restants"] = (fin - aujourd_hui).days
            materiel["garantie_expiree"] = fin < aujourd_hui
            resultat.append(materiel)
        return resultat

    # -- Export / import CSV --------------------------------------------------
    def exporter_csv(self, chemin):
        """Export compatible Excel : point-virgule, encodage utf-8-sig."""
        materiels = self.rechercher()
        with open(chemin, "w", newline="", encoding="utf-8-sig") as fichier:
            redacteur = csv.writer(fichier, delimiter=";")
            redacteur.writerow(NOMS_CHAMPS)
            for materiel in materiels:
                redacteur.writerow([
                    "" if materiel[n] is None else materiel[n]
                    for n in NOMS_CHAMPS
                ])
        return len(materiels)

    def importer_csv(self, chemin):
        """
        Importe un CSV (séparateur ; ou , détecté automatiquement).
        Retourne (nombre_importes, liste_d_erreurs).
        Les lignes en erreur sont ignorées et signalées, sans tout bloquer.
        """
        with open(chemin, "r", newline="", encoding="utf-8-sig") as fichier:
            echantillon = fichier.read(4096)
            fichier.seek(0)
            separateur = ";" if echantillon.count(";") >= echantillon.count(",") else ","
            lecteur = csv.DictReader(fichier, delimiter=separateur)
            if lecteur.fieldnames is None:
                raise ErreurValidation("Le fichier CSV est vide ou sans en-tête.")
            entetes = [e.strip() for e in lecteur.fieldnames]
            inconnues = [e for e in entetes if e not in NOMS_CHAMPS]
            if inconnues:
                raise ErreurValidation(
                    "Colonnes inconnues dans le CSV : " + ", ".join(inconnues)
                    + ". Colonnes attendues : " + ", ".join(NOMS_CHAMPS) + "."
                )
            importes, erreurs = 0, []
            for numero_ligne, ligne in enumerate(lecteur, start=2):
                donnees = {n: (ligne.get(n) or "") for n in NOMS_CHAMPS}
                if not any(str(v).strip() for v in donnees.values()):
                    continue  # ligne vide
                try:
                    self.ajouter(donnees)
                    importes += 1
                except ErreurValidation as exc:
                    erreurs.append(f"Ligne {numero_ligne} : {exc}")
            return importes, erreurs

    # -- Sauvegarde ------------------------------------------------------------
    def sauvegarder(self, dossier=None):
        """Copie le fichier .db avec la date dans le nom. Retourne le chemin."""
        dossier = dossier or os.path.dirname(os.path.abspath(self.chemin))
        horodatage = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        destination = os.path.join(
            dossier, f"inventaire_sauvegarde_{horodatage}.db"
        )
        self.connexion.commit()
        shutil.copyfile(self.chemin, destination)
        return destination

    # -- Données d'exemple ------------------------------------------------------
    def charger_exemples(self):
        """Charge quelques matériels fictifs (mairie). Retourne le nombre ajouté."""
        exemples = [
            dict(type_materiel="PC fixe", marque="Dell", modele="OptiPlex 7010",
                 numero_serie="EXEMPLE-PC-001", utilisateur="Marie Dupont",
                 service="État civil", localisation="Mairie - Bureau 12",
                 adresse_ip="192.168.10.21", adresse_mac="AA:BB:CC:DD:EE:01",
                 systeme_exploitation="Windows 11 Pro",
                 date_acquisition="2024-03-15", fournisseur="Fournisseur Exemple",
                 marche_bon_commande="Marché 2024-07 / BC 2024-118",
                 prix_achat=749.00, date_fin_garantie="2027-03-15",
                 etat="En service", observations="Exemple fictif - à supprimer."),
            dict(type_materiel="PC portable", marque="HP", modele="ProBook 450",
                 numero_serie="EXEMPLE-PC-002", utilisateur="Karim Benali",
                 service="Direction des systèmes d'information",
                 localisation="Mairie - Bureau 3",
                 adresse_ip="192.168.10.22", adresse_mac="AA:BB:CC:DD:EE:02",
                 systeme_exploitation="Windows 11 Pro",
                 date_acquisition="2023-09-01", fournisseur="Fournisseur Exemple",
                 marche_bon_commande="Marché 2023-04 / BC 2023-090",
                 prix_achat=899.99, date_fin_garantie="2026-09-01",
                 etat="En service", observations="Exemple fictif - à supprimer."),
            dict(type_materiel="Serveur", marque="Dell", modele="PowerEdge R650",
                 numero_serie="EXEMPLE-SRV-001", utilisateur="",
                 service="Direction des systèmes d'information",
                 localisation="Salle serveur - Baie 1",
                 adresse_ip="192.168.10.10", adresse_mac="AA:BB:CC:DD:EE:10",
                 systeme_exploitation="Windows Server 2022",
                 date_acquisition="2022-06-20", fournisseur="Fournisseur Exemple",
                 marche_bon_commande="Marché 2022-02 / BC 2022-041",
                 prix_achat=6500.00, date_fin_garantie="2025-06-20",
                 etat="En service", observations="Exemple fictif - garantie expirée."),
            dict(type_materiel="Switch", marque="Cisco", modele="Catalyst 2960",
                 numero_serie="EXEMPLE-SW-001", utilisateur="",
                 service="Direction des systèmes d'information",
                 localisation="Salle serveur - Baie 1",
                 adresse_ip="192.168.10.2", adresse_mac="AA:BB:CC:DD:EE:20",
                 systeme_exploitation="IOS 15.2",
                 date_acquisition="2021-11-10", fournisseur="Fournisseur Exemple",
                 marche_bon_commande="BC 2021-233",
                 prix_achat=1200.00, date_fin_garantie="",
                 etat="En service", observations="Exemple fictif - à supprimer."),
            dict(type_materiel="Imprimante", marque="Canon", modele="imageRUNNER C3226i",
                 numero_serie="EXEMPLE-IMP-001", utilisateur="",
                 service="Accueil", localisation="Mairie - Rez-de-chaussée",
                 adresse_ip="192.168.10.30", adresse_mac="AA:BB:CC:DD:EE:30",
                 systeme_exploitation="",
                 date_acquisition="2024-01-22", fournisseur="Fournisseur Exemple",
                 marche_bon_commande="Marché photocopieurs 2024",
                 prix_achat=3200.00, date_fin_garantie="2027-01-22",
                 etat="En service", observations="Exemple fictif - à supprimer."),
            dict(type_materiel="Écran", marque="Iiyama", modele="ProLite 24 pouces",
                 numero_serie="EXEMPLE-ECR-001", utilisateur="",
                 service="Stock informatique", localisation="Réserve - Armoire B",
                 adresse_ip="", adresse_mac="", systeme_exploitation="",
                 date_acquisition="2025-02-05", fournisseur="Fournisseur Exemple",
                 marche_bon_commande="BC 2025-012",
                 prix_achat=159.00, date_fin_garantie="2028-02-05",
                 etat="En stock", observations="Exemple fictif - à supprimer."),
            dict(type_materiel="Téléphone IP", marque="Yealink", modele="T46U",
                 numero_serie="EXEMPLE-TEL-001", utilisateur="Sophie Martin",
                 service="Ressources humaines", localisation="Mairie - Bureau 8",
                 adresse_ip="192.168.10.45", adresse_mac="AA:BB:CC:DD:EE:45",
                 systeme_exploitation="",
                 date_acquisition="2024-05-14", fournisseur="Fournisseur Exemple",
                 marche_bon_commande="BC 2024-176",
                 prix_achat=189.00, date_fin_garantie="2026-05-14",
                 etat="En service", observations="Exemple fictif - à supprimer."),
            dict(type_materiel="Onduleur", marque="APC", modele="Smart-UPS 1500",
                 numero_serie="EXEMPLE-OND-001", utilisateur="",
                 service="Direction des systèmes d'information",
                 localisation="Salle serveur - Baie 2",
                 adresse_ip="192.168.10.5", adresse_mac="AA:BB:CC:DD:EE:50",
                 systeme_exploitation="",
                 date_acquisition="2020-08-30", fournisseur="Fournisseur Exemple",
                 marche_bon_commande="BC 2020-301",
                 prix_achat=980.00, date_fin_garantie="2023-08-30",
                 etat="En réparation",
                 observations="Exemple fictif - batteries à remplacer."),
        ]
        ajoutes = 0
        for exemple in exemples:
            try:
                self.ajouter(exemple)
                ajoutes += 1
            except ErreurValidation:
                pass  # déjà chargé
        return ajoutes


# ---------------------------------------------------------------------------
# Interface WEB (bibliothèque standard uniquement : http.server)
# ---------------------------------------------------------------------------
import hashlib
import hmac
import html
import io
import secrets
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

# Configuration par variables d'environnement (aucun secret en dur)
MOT_DE_PASSE = os.environ.get("MOT_DE_PASSE") or os.environ.get("ADMIN_PASSWORD") or ""
CHEMIN_BASE = os.environ.get("BASE_DONNEES") or os.path.join(DOSSIER, "inventaire.db")
_SECRET = os.environ.get("SECRET_KEY") or hashlib.sha256(
    ("inventaire-web:" + MOT_DE_PASSE).encode()).hexdigest()

COLONNES_LISTE = [
    ("numero_inventaire", "N° inventaire"), ("type_materiel", "Type"),
    ("marque", "Marque"), ("modele", "Modèle"), ("numero_serie", "N° de série"),
    ("utilisateur", "Utilisateur"), ("service", "Service"),
    ("localisation", "Localisation"), ("adresse_ip", "Adresse IP"),
    ("etat", "État"), ("date_fin_garantie", "Fin de garantie"),
]

CSS = """
*{box-sizing:border-box}body{margin:0;font-family:-apple-system,'Segoe UI',Roboto,Arial,sans-serif;background:#F1F1F1;color:#333}
a{color:#2F5D8A;text-decoration:none}a:hover{text-decoration:underline}
header{background:#1B2A4A;color:#fff;padding:12px 20px;display:flex;align-items:center;gap:16px;flex-wrap:wrap}
header .titre{font-size:20px;font-weight:700}header .sous{opacity:.75;font-size:13px}
header form{margin-left:auto;display:flex;gap:6px}header .compteurs{font-size:13px;opacity:.9}
nav{background:#24365E;padding:0 12px;display:flex;gap:2px;flex-wrap:wrap}
nav a{color:#DCE6F5;padding:11px 16px;font-size:14px}nav a:hover{background:#2F4A7A;text-decoration:none}
nav a.actif{background:#3A7BD5;color:#fff;font-weight:600}
main{max-width:1320px;margin:0 auto;padding:20px}
h1{font-size:24px;margin:4px 0 16px}.fil{color:#777;font-size:13px;margin-bottom:6px}
.cartes{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:14px;margin-bottom:20px}
.carte{background:#fff;border-radius:6px;padding:18px;box-shadow:0 1px 3px rgba(0,0,0,.12);border-top:5px solid #3A7BD5}
.carte .nombre{font-size:32px;font-weight:700}.carte .libelle{color:#666;font-size:14px}
.vert{border-color:#4CAF50}.gris{border-color:#9E9E9E}.orange{border-color:#FB8C00}
.rouge{border-color:#E53935}.violet{border-color:#8E24AA}
.panneaux{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:14px}
.panneau{background:#fff;border-radius:6px;padding:16px;box-shadow:0 1px 3px rgba(0,0,0,.12);margin-bottom:16px}
.panneau h2{font-size:16px;margin:0 0 12px;color:#1B2A4A}
.barre-fond{background:#E8EDF3;height:10px;border-radius:5px;overflow:hidden;margin:3px 0 9px}
.barre{background:#3A7BD5;height:100%}
table{width:100%;border-collapse:collapse;background:#fff;font-size:14px}
th{background:#2F5D8A;color:#fff;text-align:left;padding:9px 10px;white-space:nowrap}
th a{color:#fff}td{padding:8px 10px;border-bottom:1px solid #E3E3E3}
tr:nth-child(even) td{background:#F7F9FC}tr:hover td{background:#D6E4F5}
tr.expiree td{background:#FDECEA}tr.bientot td{background:#FFF4E0}
.defile{overflow-x:auto;box-shadow:0 1px 3px rgba(0,0,0,.12);border-radius:4px}
.btn{display:inline-block;background:#fff;border:1px solid #CCC;border-radius:4px;padding:8px 14px;
font-size:14px;cursor:pointer;color:#333}.btn:hover{background:#EEF3FA;text-decoration:none}
.btn-primaire{background:#3A7BD5;color:#fff;border-color:#3A7BD5;font-weight:600}
.btn-danger{color:#C62828}.outils{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px}
.outils .droite{margin-left:auto}
.criteres{background:#fff;border-radius:4px;padding:14px;margin-bottom:14px;box-shadow:0 1px 3px rgba(0,0,0,.1);
display:flex;gap:12px;flex-wrap:wrap;align-items:end}
label{font-size:13px;color:#555;display:block;margin-bottom:4px}
input,select,textarea{padding:8px;border:1px solid #BBB;border-radius:4px;font-size:14px;background:#fff}
header input{border:none}
.formulaire{background:#fff;border-radius:6px;box-shadow:0 1px 3px rgba(0,0,0,.12);overflow:hidden}
.bandeau{background:#1B2A4A;color:#fff;padding:14px 18px;font-size:17px;font-weight:600}
.onglets{display:flex;gap:2px;background:#E8EDF3;padding:8px 12px 0;flex-wrap:wrap}
.onglets button{border:1px solid #CCC;border-bottom:none;background:#DCE6F5;padding:8px 16px;
border-radius:5px 5px 0 0;cursor:pointer;font-size:14px}
.onglets button.actif{background:#fff;font-weight:600}
.section{padding:18px;display:none}.section.actif{display:block}
.grille{display:grid;grid-template-columns:230px 1fr;gap:10px 16px;align-items:center;max-width:820px}
.grille label{margin:0;text-align:right}textarea{width:100%}
.pied-form{padding:14px 18px;border-top:1px solid #E3E3E3;display:flex;gap:8px}
.message{background:#E8F5E9;border:1px solid #A5D6A7;padding:12px 16px;border-radius:4px;margin-bottom:14px}
.erreur{background:#FDECEA;border:1px solid #EF9A9A;padding:12px 16px;border-radius:4px;margin-bottom:14px}
.avertissement{background:#FFF8E1;border:1px solid #FFE082;padding:10px 16px;font-size:14px}
.connexion{max-width:400px;margin:70px auto;background:#fff;border-radius:6px;
box-shadow:0 2px 8px rgba(0,0,0,.18);overflow:hidden}
.connexion .corps{padding:22px}.connexion input{width:100%;margin-bottom:14px}
footer{text-align:center;color:#888;font-size:12px;padding:22px}
@media(max-width:700px){.grille{grid-template-columns:1fr}.grille label{text-align:left}}
"""

JS_ONGLETS = """<script>
document.querySelectorAll('.onglets button').forEach(function(b){
 b.addEventListener('click',function(){
  document.querySelectorAll('.onglets button').forEach(x=>x.classList.remove('actif'));
  document.querySelectorAll('.section').forEach(x=>x.classList.remove('actif'));
  b.classList.add('actif');document.getElementById(b.dataset.cible).classList.add('actif');
 });});
</script>"""


def e(valeur):
    return html.escape("" if valeur is None else str(valeur), quote=True)


def formater_prix(valeur):
    if valeur is None or valeur == "":
        return ""
    return f"{float(valeur):,.2f} €".replace(",", " ").replace(".", ",")


def _signer(valeur):
    return hmac.new(_SECRET.encode(), valeur.encode(), hashlib.sha256).hexdigest()


class Gestionnaire(BaseHTTPRequestHandler):
    server_version = "InventaireWeb/1.0"

    # -- utilitaires -----------------------------------------------------
    def log_message(self, format, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), format % args))

    def base(self):
        return BaseInventaire(CHEMIN_BASE)

    def cookies_recus(self):
        c = cookies.SimpleCookie()
        try:
            c.load(self.headers.get("Cookie", ""))
        except Exception:
            pass
        return {k: v.value for k, v in c.items()}

    def connecte(self):
        if not MOT_DE_PASSE:
            return True
        jeton = self.cookies_recus().get("session", "")
        if "." not in jeton:
            return False
        valeur, signature = jeton.rsplit(".", 1)
        return hmac.compare_digest(signature, _signer(valeur))

    def jeton_csrf(self):
        if not hasattr(self, "_csrf"):
            self._csrf = self.cookies_recus().get("csrf") or secrets.token_hex(16)
        return self._csrf

    def verifier_csrf(self, formulaire):
        attendu = self.cookies_recus().get("csrf", "")
        recu = formulaire.get("csrf", [""])[0]
        return bool(attendu) and hmac.compare_digest(attendu, recu)

    def repondre(self, contenu, code=200, type_contenu="text/html; charset=utf-8",
                 entetes=None):
        corps = contenu.encode("utf-8") if isinstance(contenu, str) else contenu
        self.send_response(code)
        self.send_header("Content-Type", type_contenu)
        self.send_header("Content-Length", str(len(corps)))
        self.send_header("X-Content-Type-Options", "nosniff")
        # Cookie CSRF (double soumission) posé s'il est absent
        if "csrf" not in self.cookies_recus():
            self.send_header("Set-Cookie",
                             f"csrf={self.jeton_csrf()}; Path=/; SameSite=Lax")
        for nom, valeur in (entetes or {}).items():
            self.send_header(nom, valeur)
        self.end_headers()
        self.wfile.write(corps)

    def rediriger(self, url, entetes=None):
        self.repondre("", code=303, entetes={"Location": url, **(entetes or {})})

    def lire_formulaire(self):
        longueur = int(self.headers.get("Content-Length") or 0)
        brut = self.rfile.read(longueur) if longueur else b""
        type_c = self.headers.get("Content-Type", "")
        if type_c.startswith("multipart/form-data"):
            return self._lire_multipart(brut, type_c)
        return parse_qs(brut.decode("utf-8", "replace")), {}

    def _lire_multipart(self, brut, type_c):
        """Analyse multipart minimale (champs + un fichier), sans dépendance."""
        formulaire, fichiers = {}, {}
        frontiere = type_c.split("boundary=")[-1].strip().strip('"')
        separateur = b"--" + frontiere.encode()
        for partie in brut.split(separateur):
            if b"\r\n\r\n" not in partie:
                continue
            entetes, contenu = partie.split(b"\r\n\r\n", 1)
            contenu = contenu.rstrip(b"\r\n")
            disposition = entetes.decode("utf-8", "replace")
            nom = re.search(r'name="([^"]+)"', disposition)
            if not nom:
                continue
            fichier = re.search(r'filename="([^"]*)"', disposition)
            if fichier and fichier.group(1):
                fichiers[nom.group(1)] = (fichier.group(1), contenu)
            else:
                formulaire[nom.group(1)] = [contenu.decode("utf-8", "replace")]
        return formulaire, fichiers

    # -- gabarit ----------------------------------------------------------
    def page(self, titre, contenu, actif="", message="", erreur=""):
        base = self.base()
        try:
            stats = base.statistiques()
        finally:
            base.fermer()
        liens = [("/", "🏠 Tableau de bord"), ("/parc", "🖥 Parc"),
                 ("/statistiques", "📊 Statistiques"),
                 ("/alertes", "⚠ Alertes garantie"),
                 ("/import-export", "⇅ Import / Export")]
        nav = "".join(
            f'<a href="{u}" class="{"actif" if u == actif else ""}">{e(t)}</a>'
            for u, t in liens)
        if MOT_DE_PASSE:
            nav += ('<form method="post" action="/deconnexion" style="margin-left:auto">'
                    f'<input type="hidden" name="csrf" value="{e(self.jeton_csrf())}">'
                    '<button class="btn" type="submit">Déconnexion</button></form>')
        avert = ("" if MOT_DE_PASSE else
                 '<div class="avertissement">⚠ Accès libre : aucun mot de passe '
                 "n'est défini (variable d'environnement MOT_DE_PASSE). "
                 "Définissez-en un avant d'exposer ce site sur Internet.</div>")
        flash = (f'<div class="message">{e(message)}</div>' if message else "")
        flash += (f'<div class="erreur">{e(erreur)}</div>' if erreur else "")
        return f"""<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(titre)} — Inventaire informatique</title><style>{CSS}</style></head><body>
<header><div><span class="titre">🖥 Inventaire informatique</span>
 <span class="sous">Administration publique</span></div>
<form method="get" action="/parc"><input name="q" placeholder="Recherche globale…">
<button class="btn btn-primaire" type="submit">🔍 Rechercher</button></form>
<span class="compteurs">{stats['total']} matériel(s) ·
⚠ {stats['alertes_garantie']} alerte(s) garantie</span></header>
<nav>{nav}</nav>{avert}<main>{flash}{contenu}</main>
<footer>Inventaire du matériel informatique — version web (style GLPI)</footer>
</body></html>"""

    # -- vues -------------------------------------------------------------
    def vue_tableau_bord(self, params):
        base = self.base()
        try:
            stats = base.statistiques()
        finally:
            base.fermer()
        par_etat = stats["par_etat"]
        expirees = 0
        base = self.base()
        try:
            expirees = sum(1 for a in base.alertes_garantie()
                           if a["garantie_expiree"])
        finally:
            base.fermer()
        cartes = [
            ("", stats["total"], "Total du parc"),
            ("vert", par_etat.get("En service", 0), "En service"),
            ("gris", par_etat.get("En stock", 0), "En stock"),
            ("orange", par_etat.get("En réparation", 0), "En réparation"),
            ("rouge", expirees, "Garanties expirées"),
            ("violet", formater_prix(stats["valeur_totale"]), "Valeur du parc"),
        ]
        html_cartes = "".join(
            f'<div class="carte {c}"><div class="nombre">{e(n)}</div>'
            f'<div class="libelle">{e(l)}</div></div>' for c, n, l in cartes)

        def panneau(titre, donnees):
            maxi = max(donnees.values(), default=1) or 1
            lignes = "".join(
                f"<div>{e(k)} — <strong>{v}</strong></div>"
                f'<div class="barre-fond"><div class="barre" '
                f'style="width:{round(v * 100 / maxi)}%"></div></div>'
                for k, v in donnees.items()) or "<p>Aucune donnée.</p>"
            return f'<div class="panneau"><h2>{e(titre)}</h2>{lignes}</div>'

        contenu = f"""<h1>Tableau de bord</h1><div class="cartes">{html_cartes}</div>
<div class="panneaux">{panneau("Par type", stats["par_type"])}
{panneau("Par état", stats["par_etat"])}
{panneau("Par service", stats["par_service"])}</div>
<p><a class="btn btn-primaire" href="/materiel/nouveau">+ Ajouter un matériel</a>
<a class="btn" href="/parc">Voir le parc</a></p>"""
        self.repondre(self.page("Tableau de bord", contenu, "/",
                                params.get("message", [""])[0]))

    def vue_parc(self, params):
        q = params.get("q", [""])[0]
        type_m = params.get("type", [""])[0]
        etat = params.get("etat", [""])[0]
        service = params.get("service", [""])[0]
        tri = params.get("tri", ["numero_inventaire"])[0]
        sens = params.get("sens", ["asc"])[0]
        if tri not in dict(COLONNES_LISTE):
            tri = "numero_inventaire"
        base = self.base()
        try:
            materiels = base.rechercher(q, type_m, etat, service)
            services = base.liste_services()
            total = base.nombre_total()
        finally:
            base.fermer()
        materiels.sort(key=lambda m: (m.get(tri) is None, str(m.get(tri) or "")),
                       reverse=(sens == "desc"))

        def options(valeurs, choisi):
            return "".join(
                f'<option value="{e(v)}"{" selected" if v == choisi else ""}>'
                f"{e(v) if v else 'Tous'}</option>" for v in [""] + valeurs)

        def lien_tri(colonne, libelle):
            nouveau_sens = "desc" if tri == colonne and sens == "asc" else "asc"
            fleche = " ▲" if tri == colonne and sens == "asc" else \
                     " ▼" if tri == colonne else ""
            qs = (f"q={quote(q)}&type={quote(type_m)}&etat={quote(etat)}"
                  f"&service={quote(service)}&tri={colonne}&sens={nouveau_sens}")
            return f'<a href="/parc?{qs}">{e(libelle)}{fleche}</a>'

        entetes = "".join(f"<th>{lien_tri(c, l)}</th>" for c, l in COLONNES_LISTE)
        lignes = ""
        for m in materiels:
            cellules = ""
            for colonne, _ in COLONNES_LISTE:
                valeur = e(m.get(colonne))
                if colonne == "numero_inventaire":
                    valeur = f'<a href="/materiel/{m["id"]}">{valeur}</a>'
                cellules += f"<td>{valeur}</td>"
            lignes += f"<tr>{cellules}</tr>"
        if not materiels:
            lignes = (f'<tr><td colspan="{len(COLONNES_LISTE)}">'
                      "Aucun matériel trouvé.</td></tr>")
        contenu = f"""<div class="fil">Parc › Matériels</div><h1>Parc informatique</h1>
<div class="outils"><a class="btn btn-primaire" href="/materiel/nouveau">+ Ajouter</a>
<a class="btn droite" href="/export.csv">⬇ Exporter CSV</a></div>
<form class="criteres" method="get" action="/parc">
<div><label>Rechercher</label><input name="q" value="{e(q)}"></div>
<div><label>Type</label><select name="type">{options(TYPES_MATERIEL, type_m)}</select></div>
<div><label>État</label><select name="etat">{options(ETATS, etat)}</select></div>
<div><label>Service</label><select name="service">{options(services, service)}</select></div>
<button class="btn btn-primaire" type="submit">🔍 Rechercher</button>
<a class="btn" href="/parc">Réinitialiser</a></form>
<div class="defile"><table><tr>{entetes}</tr>{lignes}</table></div>
<p>{len(materiels)} élément(s) — {total} au total dans l'inventaire</p>"""
        self.repondre(self.page("Parc", contenu, "/parc",
                                params.get("message", [""])[0]))

    def _champ(self, nom, libelle, valeur):
        if nom == "type_materiel":
            opts = "".join(f'<option{" selected" if v == valeur else ""}>{e(v)}</option>'
                           for v in TYPES_MATERIEL)
            return f'<label>{e(libelle)}</label><select name="{nom}">{opts}</select>'
        if nom == "etat":
            opts = "".join(f'<option{" selected" if v == valeur else ""}>{e(v)}</option>'
                           for v in ETATS)
            return f'<label>{e(libelle)}</label><select name="{nom}">{opts}</select>'
        if nom == "observations":
            return (f'<label>{e(libelle)}</label>'
                    f'<textarea name="{nom}" rows="3">{e(valeur)}</textarea>')
        type_input = "date" if nom.startswith("date_") else "text"
        aide = ' placeholder="Généré automatiquement si vide"' \
            if nom == "numero_inventaire" else ""
        return (f'<label>{e(libelle)}</label>'
                f'<input type="{type_input}" name="{nom}" value="{e(valeur)}"{aide}>')

    def vue_formulaire(self, materiel=None, erreur="", valeurs=None):
        modification = materiel is not None
        donnees = valeurs or (materiel or {})
        sections = [
            ("sec-materiel", "Matériel",
             ["numero_inventaire", "type_materiel", "marque", "modele",
              "numero_serie", "adresse_ip", "adresse_mac",
              "systeme_exploitation", "etat", "observations"]),
            ("sec-affectation", "Affectation",
             ["utilisateur", "service", "localisation"]),
            ("sec-achat", "Achat & garantie",
             ["date_acquisition", "fournisseur", "marche_bon_commande",
              "prix_achat", "date_fin_garantie"]),
        ]
        libelles = dict(CHAMPS)
        onglets, corps = "", ""
        for i, (id_sec, titre, champs) in enumerate(sections):
            actif = "actif" if i == 0 else ""
            onglets += (f'<button type="button" class="{actif}" '
                        f'data-cible="{id_sec}">{e(titre)}</button>')
            grille = "".join(self._champ(c, libelles[c], donnees.get(c, ""))
                             for c in champs)
            corps += (f'<div class="section {actif}" id="{id_sec}">'
                      f'<div class="grille">{grille}</div></div>')
        historique_html = ""
        if modification:
            base = self.base()
            try:
                historique = base.historique(materiel["id"])
            finally:
                base.fermer()
            lignes = "".join(
                f"<tr><td>{e(h['date_action'])}</td><td>{e(h['action'])}</td>"
                f"<td>{e(h['ancien_utilisateur'])}</td>"
                f"<td>{e(h['nouvel_utilisateur'])}</td>"
                f"<td>{e(h['commentaire'])}</td></tr>" for h in historique)
            onglets += ('<button type="button" data-cible="sec-historique">'
                        "Historique</button>")
            corps += f"""<div class="section" id="sec-historique"><div class="defile">
<table><tr><th>Date</th><th>Action</th><th>Ancien utilisateur</th>
<th>Nouvel utilisateur</th><th>Commentaire</th></tr>{lignes}</table></div></div>"""
        action = f"/materiel/{materiel['id']}" if modification else "/materiel"
        titre = (f"{materiel['numero_inventaire']} — {materiel['type_materiel']} "
                 f"({materiel['etat']})" if modification else "Nouveau matériel")
        contenu = f"""<div class="fil">Parc › Matériels › {e(titre)}</div>
<h1>{e(titre)}</h1>
<form class="formulaire" method="post" action="{action}">
<div class="bandeau">{e(titre)}</div>
<div class="onglets">{onglets}</div>{corps}
<div class="pied-form"><button class="btn btn-primaire" type="submit">✔ Enregistrer</button>
<a class="btn" href="/parc">Annuler</a></div>
<input type="hidden" name="csrf" value="{e(self.jeton_csrf())}"></form>
{JS_ONGLETS}"""
        if modification:
            contenu += self._actions_materiel(materiel)
        self.repondre(self.page(titre, contenu, "/parc", erreur=erreur))

    def _actions_materiel(self, materiel):
        csrf = e(self.jeton_csrf())
        mid = materiel["id"]
        return f"""<div class="panneau" style="margin-top:16px"><h2>Actions</h2>
<form method="post" action="/materiel/{mid}/affecter" style="display:flex;gap:8px;flex-wrap:wrap">
<input name="utilisateur" placeholder="Nom de l'agent" required>
<input name="commentaire" placeholder="Commentaire (optionnel)">
<input type="hidden" name="csrf" value="{csrf}">
<button class="btn" type="submit">👤 Affecter</button></form>
<form method="post" action="/materiel/{mid}/restituer" style="margin-top:10px;display:flex;gap:8px">
<input name="commentaire" placeholder="Commentaire (optionnel)">
<input type="hidden" name="csrf" value="{csrf}">
<button class="btn" type="submit">↩ Restituer (retour au stock)</button></form>
<form method="post" action="/materiel/{mid}/supprimer" style="margin-top:10px"
onsubmit="return confirm('Supprimer définitivement ce matériel ?')">
<input type="hidden" name="csrf" value="{csrf}">
<button class="btn btn-danger" type="submit">🗑 Supprimer</button></form></div>"""

    def vue_statistiques(self, params):
        base = self.base()
        try:
            stats = base.statistiques()
        finally:
            base.fermer()

        def tableau(titre, donnees):
            lignes = "".join(f"<tr><td>{e(k)}</td><td>{v}</td></tr>"
                             for k, v in donnees.items()) or \
                     '<tr><td colspan="2">Aucune donnée.</td></tr>'
            return (f'<div class="panneau"><h2>{e(titre)}</h2><table>'
                    f"<tr><th>Catégorie</th><th>Nombre</th></tr>{lignes}</table></div>")

        contenu = f"""<h1>Statistiques</h1>
<div class="cartes"><div class="carte"><div class="nombre">{stats['total']}</div>
<div class="libelle">Total du parc</div></div>
<div class="carte violet"><div class="nombre">{e(formater_prix(stats['valeur_totale']))}</div>
<div class="libelle">Valeur totale du parc</div></div>
<div class="carte rouge"><div class="nombre">{stats['alertes_garantie']}</div>
<div class="libelle">Alertes garantie (90 jours)</div></div></div>
<div class="panneaux">{tableau("Par type", stats["par_type"])}
{tableau("Par état", stats["par_etat"])}
{tableau("Par service", stats["par_service"])}</div>"""
        self.repondre(self.page("Statistiques", contenu, "/statistiques"))

    def vue_alertes(self, params):
        base = self.base()
        try:
            alertes = base.alertes_garantie()
        finally:
            base.fermer()
        lignes = ""
        for a in alertes:
            classe = "expiree" if a["garantie_expiree"] else "bientot"
            situation = (f"Expirée depuis {-a['jours_restants']} jour(s)"
                         if a["garantie_expiree"]
                         else f"Expire dans {a['jours_restants']} jour(s)")
            lignes += (f'<tr class="{classe}"><td>'
                       f'<a href="/materiel/{a["id"]}">{e(a["numero_inventaire"])}</a></td>'
                       f"<td>{e(a['type_materiel'])}</td><td>{e(a['marque'])} "
                       f"{e(a['modele'])}</td><td>{e(a['utilisateur'])}</td>"
                       f"<td>{e(a['service'])}</td><td>{e(a['date_fin_garantie'])}</td>"
                       f"<td>{e(situation)}</td></tr>")
        if not alertes:
            lignes = '<tr><td colspan="7">Aucune alerte de garantie. 🎉</td></tr>'
        contenu = f"""<h1>Alertes garantie</h1>
<p>Garanties expirées (rouge) ou expirant sous 90 jours (orange).</p>
<div class="defile"><table><tr><th>N° inventaire</th><th>Type</th><th>Matériel</th>
<th>Utilisateur</th><th>Service</th><th>Fin de garantie</th><th>Situation</th></tr>
{lignes}</table></div>"""
        self.repondre(self.page("Alertes garantie", contenu, "/alertes"))

    def vue_import_export(self, params):
        contenu = f"""<h1>Import / Export</h1>
<div class="panneaux">
<div class="panneau"><h2>Exporter</h2>
<p>Téléchargez tout l'inventaire en CSV (compatible Excel, point-virgule).</p>
<p><a class="btn btn-primaire" href="/export.csv">⬇ Exporter en CSV</a></p>
<p><strong>Important :</strong> sur l'hébergement gratuit, exportez régulièrement
pour garder une copie de vos données.</p></div>
<div class="panneau"><h2>Importer</h2>
<p>Fichier CSV avec en-tête (séparateur point-virgule ou virgule).</p>
<form method="post" action="/import" enctype="multipart/form-data">
<input type="file" name="fichier" accept=".csv" required>
<input type="hidden" name="csrf" value="{e(self.jeton_csrf())}">
<p><button class="btn btn-primaire" type="submit">⬆ Importer</button></p></form></div>
<div class="panneau"><h2>Données d'exemple</h2>
<p>Ajoute 8 matériels fictifs d'une mairie (identifiables « Exemple fictif »)
pour découvrir l'application.</p>
<form method="post" action="/exemples">
<input type="hidden" name="csrf" value="{e(self.jeton_csrf())}">
<button class="btn" type="submit">Charger des exemples fictifs</button></form></div>
</div>"""
        self.repondre(self.page("Import / Export", contenu, "/import-export",
                                params.get("message", [""])[0],
                                params.get("erreur", [""])[0]))

    def vue_connexion(self, erreur=""):
        contenu = f"""<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Connexion — Inventaire informatique</title><style>{CSS}</style></head><body>
<div class="connexion"><div class="bandeau">🖥 Inventaire informatique</div>
<div class="corps">{f'<div class="erreur">{e(erreur)}</div>' if erreur else ''}
<form method="post" action="/connexion">
<label>Mot de passe</label>
<input type="password" name="mot_de_passe" required autofocus>
<input type="hidden" name="csrf" value="{e(self.jeton_csrf())}">
<button class="btn btn-primaire" type="submit" style="width:100%">Se connecter</button>
</form></div></div></body></html>"""
        self.repondre(contenu, code=401 if erreur else 200)

    # -- routage ------------------------------------------------------------
    def do_GET(self):
        url = urlparse(self.path)
        chemin, params = url.path, parse_qs(url.query)
        if chemin == "/sante":
            return self.repondre("OK", type_contenu="text/plain; charset=utf-8")
        if not self.connecte():
            return self.vue_connexion()
        try:
            if chemin == "/":
                self.vue_tableau_bord(params)
            elif chemin == "/parc":
                self.vue_parc(params)
            elif chemin == "/statistiques":
                self.vue_statistiques(params)
            elif chemin == "/alertes":
                self.vue_alertes(params)
            elif chemin == "/import-export":
                self.vue_import_export(params)
            elif chemin == "/export.csv":
                self.exporter()
            elif chemin == "/materiel/nouveau":
                self.vue_formulaire()
            elif re.fullmatch(r"/materiel/\d+", chemin):
                base = self.base()
                try:
                    materiel = base.obtenir(int(chemin.split("/")[-1]))
                finally:
                    base.fermer()
                if materiel is None:
                    self.repondre(self.page("Introuvable",
                                            "<h1>Matériel introuvable</h1>"),
                                  code=404)
                else:
                    self.vue_formulaire(materiel)
            else:
                self.repondre(self.page("Introuvable", "<h1>Page introuvable</h1>"),
                              code=404)
        except Exception as exc:  # ne jamais planter le serveur
            self.repondre(self.page("Erreur", f"<h1>Erreur</h1><p>{e(exc)}</p>"),
                          code=500)

    def exporter(self):
        base = self.base()
        try:
            materiels = base.rechercher()
        finally:
            base.fermer()
        tampon = io.StringIO()
        redacteur = csv.writer(tampon, delimiter=";")
        redacteur.writerow(NOMS_CHAMPS)
        for m in materiels:
            redacteur.writerow(["" if m[n] is None else m[n] for n in NOMS_CHAMPS])
        nom = f"inventaire_{date.today().isoformat()}.csv"
        self.repondre(b"\xef\xbb\xbf" + tampon.getvalue().encode("utf-8"),
                      type_contenu="text/csv; charset=utf-8",
                      entetes={"Content-Disposition": f'attachment; filename="{nom}"'})

    def do_POST(self):
        chemin = urlparse(self.path).path
        formulaire, fichiers = self.lire_formulaire()
        if chemin == "/connexion":
            if not MOT_DE_PASSE:
                return self.rediriger("/")
            if not self.verifier_csrf(formulaire):
                return self.vue_connexion("Session expirée, réessayez.")
            propose = formulaire.get("mot_de_passe", [""])[0]
            if hmac.compare_digest(propose, MOT_DE_PASSE):
                valeur = secrets.token_hex(16)
                jeton = f"{valeur}.{_signer(valeur)}"
                securise = "; Secure" if self.headers.get(
                    "X-Forwarded-Proto") == "https" else ""
                return self.rediriger("/", {
                    "Set-Cookie": f"session={jeton}; Path=/; HttpOnly; "
                                  f"SameSite=Lax; Max-Age=604800{securise}"})
            return self.vue_connexion("Mot de passe incorrect.")
        if not self.connecte():
            return self.vue_connexion()
        if not self.verifier_csrf(formulaire):
            return self.repondre(self.page(
                "Erreur", "<h1>Erreur</h1><p>Jeton de sécurité invalide, "
                          "rechargez la page.</p>"), code=403)
        try:
            self._traiter_post(chemin, formulaire, fichiers)
        except ErreurValidation as exc:
            self.repondre(self.page("Erreur de saisie",
                                    f"<h1>Erreur de saisie</h1><p>{e(exc)}</p>"
                                    '<p><a href="/parc">Retour au parc</a></p>'),
                          code=400)
        except Exception as exc:
            self.repondre(self.page("Erreur", f"<h1>Erreur</h1><p>{e(exc)}</p>"),
                          code=500)

    def _traiter_post(self, chemin, formulaire, fichiers):
        def champ(nom):
            return formulaire.get(nom, [""])[0]

        if chemin == "/deconnexion":
            return self.rediriger("/", {
                "Set-Cookie": "session=; Path=/; HttpOnly; Max-Age=0"})
        if chemin == "/exemples":
            base = self.base()
            try:
                ajoutes = base.charger_exemples()
            finally:
                base.fermer()
            return self.rediriger("/parc?message=" + quote(
                f"{ajoutes} matériel(s) d'exemple fictif ajouté(s)."))
        if chemin == "/import":
            if "fichier" not in fichiers:
                raise ErreurValidation("Choisissez un fichier CSV à importer.")
            _, contenu = fichiers["fichier"]
            temporaire = os.path.join(DOSSIER, f".import_{secrets.token_hex(6)}.csv")
            try:
                with open(temporaire, "wb") as f:
                    f.write(contenu)
                base = self.base()
                try:
                    importes, erreurs = base.importer_csv(temporaire)
                finally:
                    base.fermer()
            finally:
                if os.path.exists(temporaire):
                    os.remove(temporaire)
            message = f"{importes} matériel(s) importé(s)."
            if erreurs:
                message += " Erreurs : " + " | ".join(erreurs[:10])
            return self.rediriger("/import-export?message=" + quote(message))
        if chemin == "/materiel":
            donnees = {n: champ(n) for n in NOMS_CHAMPS}
            base = self.base()
            try:
                materiel_id = base.ajouter(donnees)
            except ErreurValidation as exc:
                return self.vue_formulaire(erreur=str(exc), valeurs=donnees)
            finally:
                base.fermer()
            return self.rediriger(f"/materiel/{materiel_id}")
        correspondance = re.fullmatch(r"/materiel/(\d+)(?:/(affecter|restituer|supprimer))?",
                                      chemin)
        if correspondance:
            materiel_id = int(correspondance.group(1))
            action = correspondance.group(2)
            base = self.base()
            try:
                if action == "affecter":
                    base.affecter(materiel_id, champ("utilisateur"),
                                  champ("commentaire"))
                    return self.rediriger(f"/materiel/{materiel_id}")
                if action == "restituer":
                    base.restituer(materiel_id, champ("commentaire"))
                    return self.rediriger(f"/materiel/{materiel_id}")
                if action == "supprimer":
                    base.supprimer(materiel_id)
                    return self.rediriger("/parc?message=" + quote(
                        "Matériel supprimé."))
                donnees = {n: champ(n) for n in NOMS_CHAMPS}
                try:
                    base.modifier(materiel_id, donnees)
                except ErreurValidation as exc:
                    materiel = base.obtenir(materiel_id)
                    return self.vue_formulaire(materiel, erreur=str(exc),
                                               valeurs=donnees)
                return self.rediriger(f"/materiel/{materiel_id}")
            finally:
                base.fermer()
        self.repondre(self.page("Introuvable", "<h1>Page introuvable</h1>"), code=404)


def main():
    port = int(os.environ.get("PORT", "8000"))
    # Crée la base au démarrage si nécessaire
    BaseInventaire(CHEMIN_BASE).fermer()
    serveur = ThreadingHTTPServer(("0.0.0.0", port), Gestionnaire)
    print(f"Inventaire web démarré sur http://0.0.0.0:{port} "
          f"(base : {CHEMIN_BASE}, mot de passe : "
          f"{'défini' if MOT_DE_PASSE else 'NON défini — accès libre'})")
    try:
        serveur.serve_forever()
    except KeyboardInterrupt:
        print("\nArrêt du serveur.")


if __name__ == "__main__":
    main()
