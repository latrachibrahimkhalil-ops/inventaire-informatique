# Inventaire informatique — version WEB (style GLPI)

Version web du programme d'inventaire du matériel informatique d'une
administration publique. Elle s'ouvre depuis **n'importe quel navigateur,
de n'importe où**, via un lien — et elle peut être hébergée
**gratuitement sur GitHub + Render**.

- **Python, bibliothèque standard uniquement** (`http.server`) :
  aucune dépendance à installer (`requirements.txt` est vide).
- Interface dans l'esprit de **GLPI** : en-tête bleu foncé, menu
  (Tableau de bord, Parc, Statistiques, Alertes garantie, Import/Export),
  cartes colorées, liste du parc avec recherche/filtres/tri, fiche matériel
  à onglets, historique d'affectation.
- **Protection par mot de passe** (voir plus bas).
- Base **SQLite** (même format que la version bureau).

## Lancer en local

```bash
python app.py
```

Puis ouvrir <http://localhost:8000>. La base `inventaire.db` est créée
automatiquement. Pour tester avec un mot de passe :

```bash
MOT_DE_PASSE=mon-mot-de-passe python app.py     # Linux / macOS
$env:MOT_DE_PASSE="mon-mot-de-passe"; python app.py   # Windows PowerShell
```

Sans `MOT_DE_PASSE`, l'accès est libre et un avertissement s'affiche —
pratique en local, **à ne pas laisser ainsi sur Internet**.

## Héberger gratuitement : GitHub → Render (pas à pas)

1. **Créez un dépôt GitHub** (par exemple `inventaire-informatique-web`),
   public ou privé, et poussez-y le contenu de ce dossier
   (`app.py`, `render.yaml`, `requirements.txt`, `README.md`…).
   Ne poussez **pas** de fichier `.db` (le `.gitignore` s'en charge).
2. Créez un compte gratuit sur **<https://render.com>** (connexion avec
   GitHub possible).
3. Dans Render : **New → Blueprint**, choisissez votre dépôt GitHub.
   Render lit `render.yaml` et crée le service web gratuit
   `inventaire-informatique`.
   *(Alternative sans Blueprint : New → Web Service → votre dépôt →
   Runtime Python, Build Command vide, Start Command `python app.py`,
   plan Free.)*
4. **Définissez le mot de passe** : dans le service Render,
   onglet **Environment**, ajoutez la variable **`MOT_DE_PASSE`**
   avec le mot de passe de votre choix. C'est lui qui protégera l'accès.
5. Cliquez sur **Deploy**. Après quelques minutes, Render vous donne une
   adresse du type `https://inventaire-informatique.onrender.com` :
   c'est votre lien, ouvrable de n'importe où. Connectez-vous avec le
   mot de passe, puis chargez les exemples fictifs (menu Import/Export)
   ou importez votre CSV pour démarrer.

À chaque modification poussée sur GitHub, Render redéploie automatiquement.

> 💤 **Plan gratuit Render** : le service s'endort après ~15 minutes sans
> visite ; la première ouverture suivante prend alors ~1 minute. C'est
> normal.

## ⚠ Limite importante : les données sur Render gratuit

Sur le plan gratuit de Render, **le disque est éphémère** : le fichier
SQLite `inventaire.db` est **perdu à chaque redéploiement et à chaque
redémarrage du service** (y compris après une mise en veille prolongée).
Concrètement :

- **Exportez régulièrement en CSV** (menu Import/Export → Exporter) et
  conservez le fichier : en cas de perte, réimportez-le en quelques clics.
- Pour des données **permanentes**, deux évolutions possibles :
  - un **disque persistant Render** (payant, quelques dollars/mois),
  - une **base externe gratuite** (par exemple Supabase/Postgres) —
    le programme devrait alors être adapté (non implémenté ici).

Pour un usage réel en administration, prévoyez donc l'export CSV de
sauvegarde dans votre routine (par exemple chaque vendredi).

## Variables d'environnement

| Variable | Rôle | Défaut |
|---|---|---|
| `MOT_DE_PASSE` (ou `ADMIN_PASSWORD`) | Mot de passe de connexion. Si absent : accès libre + avertissement. | — |
| `PORT` | Port d'écoute (fourni automatiquement par Render). | `8000` |
| `BASE_DONNEES` | Chemin du fichier SQLite. | `inventaire.db` à côté de `app.py` |
| `SECRET_KEY` | Clé de signature des sessions (optionnel). | dérivée du mot de passe |

Aucun mot de passe n'est écrit dans le code : il ne vit que dans les
variables d'environnement de l'hébergeur.

## Fonctions

- Tableau de bord à cartes colorées + répartitions par type/état/service
- Parc : recherche plein texte, filtres (type, état, service), tri par
  colonne, export CSV
- Fiche matériel à onglets (Matériel, Affectation, Achat & garantie,
  Historique), ajout/modification/suppression
- Affectation / restitution à un agent avec historique des mouvements
- Alertes de garantie (expirées ou sous 90 jours)
- Import CSV (séparateur `;` ou `,`) — modèle : `exemple_import.csv`
- Bouton « Charger des exemples fictifs » (8 matériels de mairie,
  identifiables « Exemple fictif »)

## Tests

```bash
python -m unittest discover -s tests -v
```

Les tests démarrent le vrai serveur sur un port libre et vérifient :
connexion avec/sans mot de passe, tableau de bord, chargement des
exemples, ajout + recherche + affectation/restitution, export CSV,
alertes, protection CSRF.
