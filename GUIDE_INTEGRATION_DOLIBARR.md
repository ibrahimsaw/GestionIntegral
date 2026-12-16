# GestionIntegral × Dolibarr 20.0.2
## Guide d'installation et dossier technique — phase 1 : clients et agences

### 1. Architecture constatée dans l'archive

- Django 5.2.13 dans `requirements.txt` ; projet `geoad`, base SQLite configurable via `DATABASE_PATH`.
- `campaigns.Client` représente à la fois les clients et les agences (`type_entite`); `reference` est unique et générée par le modèle (CLI/AGE). Campagnes, contrats, réservations et exploitations utilisent des relations vers ce compte.
- L'agence d'une campagne est distincte de son client; le type d'un compte ne doit pas être changé automatiquement.
- Le compte spécial CLI-INTEGRAL représente la régie elle-même. Il est exclu du rapprochement.
- `accounts.User` utilise les rôles admin/staff/technicien/client, indépendants de l'attribut Django is_staff. Le menu Administration de `templates/base.html` utilise `user.is_admin`.
- `accounts/signals.py` synchronise les clients et les utilisateurs, et crée actuellement un utilisateur avec le mot de passe fixe 0000 s'il n'existe pas. Pour les opérations Dolibarr, un contexte local neutralise ce signal : aucune création ni modification d'identifiants de portail. Le comportement historique hors intégration est inchangé ; auditer et sécuriser les comptes historiques séparément.
- Le compose existant transmet `.env` au service web, monte la base dans /app/data, et exécute les migrations au démarrage. Aucun changement à Docker, Nginx ou au serveur Dolibarr.

### 2. Périmètre et choix

Une application Django indépendante `integrations`, accessible aux administrateurs / superutilisateurs à `/gestion/integrations/dolibarr/`.
Dolibarr est consulté seulement en GET (HTTPS). La première phase propose des mutations locales explicites, aucun POST/PUT/DELETE vers Dolibarr et aucune synchronisation planifiée.

| Donnée | Dolibarr | GestionIntegral |
|---|---|---|
| Identité technique | id | integrations.ClientDolibarr.dolibarr_id |
| Code commercial | code_client | ClientDolibarr.code_client |
| Référence locale | — | Client.reference CLI/AGE, conservée |
| Raison sociale | name (ou nom) | Client.nom (import uniquement) |
| Téléphone | phone | Client.telephone |
| E-mail | email | Client.email |
| Adresse | address + zip + town | Client.adresse |
| Statut | status / statut | Import autorisé uniquement si actif; statut local existant préservé |
| Catégorie | client (1/3) | Client.type_entite choisi par administrateur |

Le modèle ClientDolibarr lie un seul compte local à un seul identifiant distant pour une source. La source dérive du serveur HTTPS et de DOLIBARR_INSTANCE. Un changement de clé ne change pas cet identifiant. Le changement de serveur ou d'instance nécessite une revue préalable des liaisons. Ne réutilisez pas le même identifiant d'instance lorsqu'une base Dolibarr différente remplace l'ancienne derrière la même URL.

### 3. Installation locale (Windows / Git Bash)

1. Sauvegarder les données existantes et créer une branche Git. Ne jamais écraser la base, les médias ou le vrai fichier .env. Le ZIP fourni contient seulement les fichiers ajoutés ou modifiés, pas un projet complet.

```bash
cd ~/Documents/geoad/GestionIntegral
git status
git switch -c integration-dolibarr
```

2. Décompresser le ZIP dans un dossier séparé, consulter ce guide, puis appliquer le patch inclus depuis la racine du projet correspondant à l'archive source :

```bash
git apply --check /chemin/vers/integration_dolibarr.patch
git apply /chemin/vers/integration_dolibarr.patch
git diff --stat
git status
```

Alternative (ne pas cumuler les deux méthodes) : copier le contenu de `fichiers_modifies/` à la racine du projet en respectant les sous-dossiers. Si votre code local est plus récent que l'archive, analyser les conflits avant de fusionner. Ne pas écraser les modifications locales.

3. Activer le venv existant, installer les dépendances et lancer les migrations sur une **copie de la base**, jamais d'emblée en production. L'environnement doit avoir DJANGO_SECRET_KEY configuré, comme avant.

```bash
source venv/Scripts/activate
python -m pip install -r requirements.txt
python manage.py showmigrations integrations
python manage.py migrate --plan
python manage.py migrate
python manage.py check
python manage.py test integrations
python manage.py runserver 127.0.0.1:8080
```

Sur une base entièrement neuve, le projet d'origine possède des choix de modèles dynamiques qui consultent inventory_formatsupport durant les contrôles, avant sa création. Si migrate échoue précisément avec cette erreur lors des checks initiaux, utiliser `python manage.py migrate --skip-checks` une seule fois sur la base de test, puis `python manage.py check`. Ne pas utiliser ce contournement pour d'autres erreurs.

Une autre divergence préexistante est détectable par makemigrations: le champ Campagne.type_support a des choices dynamiques qui diffèrent de l'état de la dernière migration. L'intégration ne modifie pas ce champ et ne fournit pas cette migration hors périmètre. Ne pas lancer makemigrations global sans examiner les résultats. La migration integrations/0001_initial.py dépend de campaigns/0079_demandevisuel (dernière migration de l'archive).

### 4. Configuration Dolibarr

Dans un environnement de validation, activer le module Web Services API REST (Configuration > Modules/Applications). Créer un utilisateur API interne dédié et lui accorder uniquement les droits de lecture des tiers requis, ainsi que la visibilité sur les clients pertinents. Générer sa clé dans sa fiche utilisateur. Ne pas lui accorder administration, création de factures ou droits d'écriture. Les intitulés et droits exacts dépendent des modules locaux.

Explorer : https://integral.regies.tech/api/index.php/explorer
Vérifier dans l'explorateur de **votre instance 20.0.2** que GET /thirdparties accepte mode=1, limit=50, page=0, et GET /thirdparties/{id} retourne les champs de la table ci-dessus. Ne pas exécuter les actions d'écriture de l'explorateur. Cette livraison ne s'est jamais connectée à ce serveur.

Ajouter dans le vrai `.env` existant (sans le remplacer) :

```dotenv
DOLIBARR_ENABLED=True
DOLIBARR_URL=https://integral.regies.tech
DOLIBARR_API_KEY=COLLER_LA_CLE_ICI
DOLIBARR_INSTANCE=integral
```

Remplacer seulement le placeholder par la clé, ne jamais la publier, l'envoyer en chat ni la commiter. URL racine sans /api/index.php, HTTPS obligatoire. Le serveur et la clé sont fixés par l'opérateur, pas par un formulaire web. Aucune redirection HTTP autorisée, vérification TLS activée, délai connexion 5 s / lecture 15 s. En production DEBUG=False. Protéger l'accès au .env et les sauvegardes, restreindre la visibilité de l'utilisateur API, renouveler la clé en cas de fuite. Pour une installation multi-entité, cette V1 utilise uniquement l'entité par défaut de l'utilisateur API; consacrer un utilisateur à la bonne entité.

Relancer Django après modification .env. Pour tester sans mutation :

```bash
python manage.py dolibarr_check
```

Connectez-vous comme administrateur et ouvrez Administration > Intégration Dolibarr. Le bouton Tester la connexion valide uniquement la lecture de la première page. Il ne valide pas les factures, ni les permissions d'écriture, ni la complétude des tiers.

### 5. Rapprochement

1. Consulter les clients Dolibarr (50 par page). Les prospects et fournisseurs non-clients ne sont pas importés. Une fiche client également fournisseur reste éligible.
2. Examiner les comptes suggérés. La comparaison utilise le nom normalisé (accents, espaces, ponctuation), le nom proche, l'e-mail, le numéro (format BF 00226/+226 ou 8 chiffres) et éventuellement le code. Les correspondances sont des indices, pas une preuve d'identité.
3. Choisir un compte local existant, ou rechercher par nom/code/e-mail/téléphone si nécessaire. Confirmer explicitement. Aucun champ du compte local n'est écrasé par la liaison. Si le compte est déjà lié, l'action est refusée.
4. Pour un véritable nouveau compte, choisir Client ou Agence et confirmer. Un compte similaire bloque l'import ; résoudre les éventuels faux positifs manuellement avant toute création (pas d'option de contournement automatique).
5. Si le nom dépasse les limites du modèle, si l'e-mail/téléphone est absent ou invalide, corriger dans Dolibarr ou créer/vérifier le compte par le processus interne sécurisé puis le rapprocher. Aucun contact fictif n'est généré. Attention : l'ancien formulaire local conserve son mécanisme historique de création de compte utilisateur; sécuriser ce processus.
6. Une fois lié, il est possible de compléter uniquement les coordonnées locales vides. Les champs existants, le type, les références, le statut, les comptes du portail et les campagnes ne changent pas. Les valeurs non vides mais différentes restent à corriger manuellement si souhaité.

Actions protégées par rôle admin, méthode POST, CSRF, token signé de l'aperçu (15 min, lié à l'utilisateur et à la source); le tiers est relu à la confirmation. Les opérations locales utilisent une transaction et un verrou d'écriture adapté à SQLite. Les contraintes SQL empêchent deux liaisons du même tiers et deux liaisons du même compte. Le rapprochement est revérifié sur la base locale au moment d'importer. La similarité n'est cependant pas une garantie contre toutes les variantes de noms ou créations manuelles en dehors de ce module : éviter les saisies concurrentes pendant la reprise initiale. Aucun dédoublonnage destructif.
Le compte lié est protégé contre la suppression; il n'existe pas de bouton de déliaison dans cette version. Ne jamais supprimer la table des liaisons pour corriger une association. En cas d'erreur, faire vérifier la liaison en maintenance par un développeur, sauvegarder et tracer la correction. Une suppression forcée du client ne doit pas supprimer préalablement ses campagnes.

### 6. Journal et diagnostic

Le tableau de bord affiche les 30 dernières opérations (test, import, liaison, complément). Aucune clé API ni réponse brute n'est enregistrée. Les opérations de consultation ne sont pas systématiquement journalisées; un conflit de base de données est présenté à l'utilisateur sans relance automatique. Les changements de Client restent aussi couverts par le journal d'audit existant.

| Symptôme | Action |
|---|---|
| Désactivé | vérifier DOLIBARR_ENABLED puis relancer |
| HTTP 401/403 | vérifier clé et droits de lecture |
| HTTP 404 | vérifier URL, module REST et endpoint dans l'explorateur |
| HTTP 3xx | vérifier URL HTTPS canonique ; aucune redirection n'est suivie |
| HTTP 5xx / réseau / TLS | vérifier proxy, certificat et accès réseau du conteneur |
| Base occupée / conflit | recharger la fiche avant de réessayer |
| Compte similaire | rapprocher manuellement ; ne pas forcer l'import |
| Migration manquante | python manage.py migrate integrations (après sauvegarde et vérification du plan) |

### 7. Déploiement futur Docker (non exécuté)

Après recette locale sur une base de validation et sauvegarde SQLite cohérente (service arrêté ou API de backup SQLite), des médias et du .env, examiner la branche. Utiliser un environnement de recette séparé avant tout déploiement. Le service s'appelle web dans le compose de l'archive. Si vous décidez ultérieurement de le déployer :

```bash
docker compose build web
docker compose run --rm web python manage.py migrate --plan
# seulement après validation du plan et sauvegarde
docker compose up -d web
docker compose logs --tail=100 web
docker compose exec web python manage.py check
docker compose exec web python manage.py dolibarr_check
```

Le compose actuel applique les migrations au démarrage. Ne pas utiliser down -v ni supprimer les volumes. Aucun accès à la base MariaDB Dolibarr n'est nécessaire. Ne jamais lancer ces commandes côté production avant approbation et recette. Le premier test doit être effectué avec un utilisateur API en lecture seule.

Réversibilité : mettre DOLIBARR_ENABLED=False et redémarrer; les liens et journaux restent stockés mais aucune lecture API n'est possible. Pour retirer le code, restaurer la version Git précédente après sauvegarde et revue ; laisser les tables en place pour conserver l'historique. Ne pas exécuter migrate integrations zero sur des données utiles : cela supprime liens et journal et ne retire pas les comptes locaux importés. Les imports réalisés restent des clients à part entière.

### 8. Évolutions envisagées (non implémentées)

- Fournisseurs / confrères : décider quel tiers Dolibarr représente chaque confrère (un contact et une société peuvent être différents).
- Devis : définir avec le service commercial la correspondance campagne/exploitation/lignes de prestations, TVA, unité de prix, périodes et quantités. GestionIntegral calcule des montants par faces, formats, écrans et confrères; ne pas convertir automatiquement sans valider ces règles.
- Factures et paiements : conserver Dolibarr comme maître comptable; d'abord affichage en lecture seule. Ne pas générer de facture définitive automatiquement. Lier les documents par identifiants stables, gestion de l'idempotence et journal d'écritures avant toute future activation.
- Synchronisation planifiée, traitements en lot et actualisation ciblée : après reprise des clients et validation métier. Ne pas déduire suppression ou désactivation d'un client de l'absence dans une page API.

### 9. Sources et vérification

Documentation officielle REST : https://wiki.dolibarr.org/index.php/Module_Web_Services_API_REST_(developer)
Explorateur et sécurité : https://github.com/Dolibarr/dolibarr/blob/develop/htdocs/api/README.md
Documentation du code source de la branche 20 : https://doxygen.dolibarr.org/dolibarr_20.0/build/html/

Les paramètres REST ont été préparés à partir des conventions documentées. Le fichier source taggé exactement 20.0.2 n'était pas accessible via la recherche, et la réponse réelle de l'ERP n'a pas été vérifiée. La recette sur une instance de validation est nécessaire. Le code ne contient aucune clé ou donnée de production.
