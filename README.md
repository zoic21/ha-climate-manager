# Climate Manager

Climate Manager programme le chauffage pièce par pièce dans Home Assistant. Chaque pièce garde son thermostat `climate` et dispose de ses propres profils, plannings et règles. Le panneau explique la consigne choisie et permet de la comparer à celle que le thermostat annonce.

**Arrêtez l’ancien automatisme avant de cliquer sur Enregistrer.** Une pièce ajoutée ou réaffectée démarre en Auto et peut recevoir immédiatement une consigne si le pilotage global est actif.

[Plannings et règles](docs/plannings.md) · [Sauvegarde YAML](#sauvegarde-yaml) · [API du panneau](docs/api.md) · [Cahier des charges et jalons](docs/cahier-des-charges.md)

## Installation

Climate Manager prend en charge uniquement la dernière version stable de Home Assistant, actuellement **2026.12.3**. Le panneau utilise les composants fournis par cette version de Home Assistant.

Prévoir un compte administrateur pour l’installation et la configuration, ainsi qu’un thermostat de chauffage en degrés Celsius. La V1 commande exclusivement le chauffage. Enregistrer un appareil réversible peut le démarrer en mode chaud, même s’il est à l’arrêt. Le thermostat doit accepter une consigne simple en mode `heat`, et le mode `off` pour couper le chauffage sur ouverture. Vérifier ses températures minimale et maximale et le pas de réglage. Une cible incompatible est signalée sans arrondi automatique.

### Depuis HACS

Pour une version disponible sur la branche principale ou publiée sur GitHub, ouvrir **HACS → ⋮ → Dépôts personnalisés**. Ajouter `https://github.com/zoic21/ha-climate-manager` avec le type **Intégration**, puis rechercher et télécharger **Climate Manager**. Voir aussi la [procédure HACS](https://www.hacs.xyz/docs/faq/custom_repositories/).

### Installation manuelle

Pour essayer une branche de développement, télécharger le code de cette branche. Copier le dossier complet `custom_components/climate_manager` dans le répertoire `custom_components` de la configuration Home Assistant. Le manifeste doit se trouver dans `custom_components/climate_manager/manifest.json`, à partir du dossier qui contient `configuration.yaml`.

### Après une mise à jour

Redémarrer Home Assistant, puis rouvrir **Climate Manager**. L’adresse des scripts du panneau change avec la version de l’intégration ou le contenu de l’un des scripts. Ce mécanisme fonctionne aussi avec la branche `main`. Si un onglet est resté ouvert pendant le redémarrage, actualiser la page pour récupérer la nouvelle déclaration du panneau.

### Tester la 1.6.0-dev.4

Depuis la 1.5.0, les profils et l’apprentissage existants sont conservés. Après le redémarrage, choisissez le capteur de rayonnement solaire dans **Configuration → Apprentissage thermique**. Pour adapter la consigne d’un profil, modifiez sa [tolérance](#adapter-un-profil-au-froid-et-au-soleil). Les deux options sont indépendantes.

### Passer à la version 1.5.0

**Depuis la 1.3.0 ou une préversion 1.4.0 ou 1.5.0**, installez directement la 1.5.0. Au premier démarrage du nouveau modèle thermique, Climate Manager complète les mesures existantes avec les données disponibles dans l’historique de Home Assistant, sur 14 jours au maximum. Conservez l’apprentissage de vos pièces.

**Depuis la 1.2.x**, passez d’abord à la 1.3.0 en suivant les étapes ci-dessous.

### Passer à la version 1.3.0

**Depuis la 1.2.x, la mise à jour nécessite une étape intermédiaire.** Faites une sauvegarde complète de Home Assistant, installez la [1.3.0-dev.2](https://github.com/zoic21/ha-climate-manager/releases/tag/1.3.0-dev.2) et redémarrez Home Assistant. Vérifiez les règles créées dans **Configuration → Règles communes** avant d’installer la 1.3.0. La version stable ne lit pas directement le stockage de la 1.2 ni ses exports YAML v3.

**Depuis une préversion 1.3.0**, installez directement la 1.3.0. Après l’installation, redémarrez Home Assistant, actualisez le panneau et faites un nouvel export YAML.

### Changements selon la préversion installée

Au premier redémarrage depuis la 1.3.0-dev.2, Climate Manager conserve une copie du fichier de pilotage dans `.storage/climate_manager.<identifiant>.v5.bak`. Le réglage de reprise Auto des règles communes disparaît. Chaque pièce suit par défaut le prochain changement de consigne automatique. Une pièce déjà en Manuel garde sa dérogation et prend comme référence la première consigne automatique connue.

Lors de la mise à jour depuis la 1.3.0-dev.3, le premier redémarrage conserve le fichier d’origine avec le suffixe `.v6.bak`. Les profils, les créneaux et les règles existants sont conservés. Le profil de repli disparaît. Pour retrouver une baisse automatique à la fin d’un créneau, programmez la température souhaitée sur la plage suivante.

Lors de la mise à jour depuis les versions 1.3.0-dev.4 à 1.3.0-dev.8, Climate Manager conserve une copie du fichier initial avec le suffixe `.v7.bak`. Les règles avec un retour programmé reçoivent une condition **Avant la date de retour** modifiable dans l’éditeur Home Assistant. Elle utilise la même entité et devient fausse si la date est passée ou indisponible. Home Assistant la réévalue à la minute et quand l’entité change.

L’ancienne avance fixe par pièce disparaît. Depuis la **1.3.0-dev.15**, le [mode vacances](#mode-vacances) permet de programmer la reprise du planning. Les règles existantes restent inchangées.

À partir de la **1.3.0-dev.11**, chaque règle s’applique immédiatement. L’ancien réglage **Arrêter après** devient la **Durée minimale** comptée depuis le début de la règle. L’ancien délai **Appliquer après** est supprimé. S’il était le seul délai configuré, la durée minimale vaut 0 min. Vérifiez les règles qui filtraient des déclenchements brefs. Depuis la dev.9 ou la dev.10, la copie d’origine porte le suffixe `.v8.bak`.

### Ajouter l’intégration

1. Redémarrer Home Assistant, puis actualiser le navigateur.
2. Ouvrir **Paramètres → Appareils et services → Ajouter une intégration** et chercher **Climate Manager**.
3. Ajouter une seule fois l’intégration pour toute la maison. Ouvrir **Climate Manager** dans la barre latérale avec un compte administrateur.

## Accès au panneau

Climate Manager suit le thème clair ou sombre de Home Assistant. Les commandes et les sélections utilisent l’orange du panneau. Les profils, les courbes et les alertes gardent leurs couleurs pour rester identifiables.

Avec le thème Signature, le panneau reprend les angles, la bordure et l’ombre des cartes (`--signature-card-border-radius`, `--signature-card-border-color`, `--signature-card-box-shadow`), les angles des icônes et des boutons **−** et **+** (`--signature-icon-border-radius`) et la taille des noms de pièces dans les listes et les tuiles (`--signature-name-font-size`). Ces réglages sont facultatifs.

Les autres utilisateurs de Home Assistant ouvrent directement la **Vue d’ensemble**. Ils voient les pièces dont ils peuvent lire le thermostat, les mesures disponibles, la frise du jour et le prochain changement. Les boutons **−** et **+** et l’interrupteur **Auto / Manuel** restent disponibles si le compte peut piloter le thermostat et l’interrupteur de suivi de la pièce. Un compte en lecture seule peut consulter les valeurs.

Tous les comptes, y compris ceux en lecture seule, ont accès à **Analyse** pour les pièces autorisées. Les courbes et les explications des décisions utilisent les entités lisibles dans Home Assistant. La consultation de l’apprentissage nécessite aussi l’accès aux sondes et aux contacts utilisés par le modèle.

Pour les comptes non administrateurs, la flèche en haut à gauche de **Vue d’ensemble** et d’**Analyse** permet de revenir à la page précédente de Home Assistant. Les administrateurs conservent le menu habituel.

Les onglets **Pièces** et **Configuration**, le détail des conditions des règles, les opérations sur le fichier YAML et les boutons **Recalculer** et **Réinitialiser** restent réservés aux administrateurs.

## Configurer une première pièce

Pour restaurer un fichier existant, suivre la procédure de [sauvegarde YAML](#sauvegarde-yaml). Pour démarrer, essayer une pièce simple.

1. Choisir les profils et les horaires souhaités pour la première pièce. Aucune entité de mode maison n’est nécessaire.
2. Dans **Pièces**, choisir **Ajouter une pièce**, saisir son nom et sélectionner le thermostat. Fermer le volet. Dans **Ouvertures**, ajouter les éventuels contacts de fenêtre et régler le délai.
3. Dans **Profils**, ouvrir **Confort**, régler la consigne à 20,5 °C et fermer le volet. Faire de même pour **Éco** à 18 °C. Juste en dessous, dans **Planning**, choisir un jour puis **Ajouter un créneau**. Si les jours sont regroupés, toucher **Voir les 7 jours** pour ne modifier qu’un jour. Saisir `07:00` et `09:00`, choisir Confort, puis toucher **Enregistrer** dans le volet.
4. Dans **Vue d’ensemble**, sans règle active et fenêtres fermées, vérifier la consigne calculée. À 7 h, le thermostat reçoit 20,5 °C. À 9 h, il conserve cette consigne si la plage suivante est libre. Pour passer à 18 °C à 9 h, créer un créneau **Éco** à partir de cette heure.
5. Contrôler une ouverture et une fermeture après le délai configuré. Dans **Analyse**, comparer les cibles calculées et les consignes signalées par le thermostat.

### Modifier une pièce

**Pièces** s’ouvre sur **Plannings** pour comparer les journées. Choisir **Profils** pour comparer les consignes. Pour ajouter une pièce, utiliser **+** en haut de l’une de ces deux vues. Depuis l’accueil, toucher le nom de la pièce puis la roue dentée **Réglages et planning**.

Dans **Pièces → Profils**, le bandeau permet de passer des tuiles aux réglages groupés.

- **Tous** affiche une tuile par pièce. Toucher le nom pour ouvrir la fiche complète ou une température pour régler uniquement cette consigne. Après modification, toucher **Enregistrer**.
- Choisir un profil, par exemple **Nuit**, pour regrouper les pièces par température et par tolérance. Seules les pièces ayant un profil de ce nom apparaissent. Toucher une pièce pour modifier sa consigne seule, ou le crayon du groupe pour en modifier plusieurs. Décocher les pièces à exclure, vérifier les températures avant et après, puis toucher **Enregistrer**.

Les consignes modifiées restent dans le brouillon jusqu’au clic sur **Enregistrer**. Les autres profils, les icônes, les couleurs et les horaires sont conservés.

Pour consulter l’apprentissage et les prévisions de chauffe, ouvrir **Analyse** puis choisir la pièce.

**Pilotage**, **Mesures**, **Ouvertures**, les profils, les règles et les créneaux de planning s’ouvrent dans un volet à droite, par-dessus la page. La partie visible de la page reste accessible.

Dans **Pièces** et **Configuration**, **Enregistrer** en bas à droite du volet applique directement les réglages dans Home Assistant et ferme le volet. Aucune seconde validation sur la fiche n’est nécessaire. Si un brouillon existe déjà, un rappel indique que les modifications en attente seront enregistrées avec celles du volet, y compris dans les autres onglets. En cas d’échec, la saisie reste ouverte.

Sur ordinateur, un trait apparaît au survol du bord gauche du volet. Le faire glisser pour ajuster la largeur ou le sélectionner avec **Tab** et utiliser les flèches **←** et **→**. Un double-clic rétablit la largeur initiale. Sur mobile, ajuster la hauteur du volet en faisant glisser sa poignée. Les profils et le pilotage s’ouvrent directement en grand.

Dans la fiche, sélectionner le nom de la pièce pour en changer. Modifier son nom ou son thermostat dans **Pilotage**. Le menu **⋮** permet de supprimer la pièce. Utiliser **+** à côté de **Profils** pour créer un profil. Dans la carte **Règles**, toucher **+** pour ajouter une règle ou sélectionner une ligne pour modifier ses conditions. Déplier **Consigne** pour choisir un profil ou une température fixe. Le menu **⋮** à côté de **Conditions** donne accès au planning de la pièce et à l’éditeur JSON.

Chaque nouvelle pièce propose **Confort** et **Éco**. Créez librement d’autres profils. Sur ordinateur, survolez la tuile d’un profil pour voir où il est utilisé.

Toucher la tuile du profil pour modifier la consigne par pas de 0,5 °C ou renommer le profil. Un renommage conserve les créneaux, les règles, le forçage et l’identifiant de l’entité de température. Pour retirer un profil, remplacer ses références dans les plannings et les règles communes ou locales, puis choisir **⋮ → Supprimer** en haut à droite du volet. La suppression reste dans le brouillon jusqu’au prochain enregistrement.

Conservez au moins un profil par pièce. Sur une **plage libre**, en l’absence de règle applicable ou de forçage, Climate Manager laisse le thermostat en l’état. La tuile reste en Auto et affiche **Consigne inchangée** avec la valeur relevée sur la vanne.

Dans la fiche de la pièce, choisir une icône et une couleur pour chaque profil. Lors de la création, Climate Manager propose une apparence en fonction du nom saisi et utilise l’orange si le nom n’a pas de couleur prédéfinie. Pour changer la couleur, utiliser la palette de Home Assistant ou saisir un code hexadécimal. Renommer un profil ou modifier sa température conserve son apparence. Ces choix sont propres à la pièce et figurent dans l’export YAML.

Si huit pièces ont un profil « Éco », toucher **Appliquer aux 7 autres pièces**, puis **Enregistrer**. La copie concerne uniquement l’icône et la couleur. Chaque pièce garde sa consigne. Les majuscules sont ignorées et les accents comptent. La copie est ponctuelle et ne crée aucun profil manquant.

La vue d’ensemble, la fiche et le planning utilisent la couleur du profil. Les consignes fixes du planning gardent une couleur liée à leur température. Les hachures repèrent les périodes hors créneau.

Pour préparer plusieurs changements dans le brouillon, fermez chaque volet avec la croix, la touche **Échap** ou un glissement vers le bas sur mobile. En cas d’erreur, corrigez la saisie ou choisissez **Abandonner la saisie** pour conserver le reste du brouillon. La fiche de la pièce signale les modifications non enregistrées. Changer d’onglet conserve le brouillon. Les commandes de l’accueil sont alors désactivées. **Reprendre** permet de retrouver les modifications. En cas de conflit avec une autre modification, **Recharger** propose d’abandonner le brouillon pour récupérer la configuration à jour.

Le bouton flottant **Enregistrer** apparaît en bas à droite dans les onglets modifiés. Il applique le même brouillon que le bouton des volets. Après l’enregistrement, **Pièces** et **Configuration** restent ouverts à la même position. Pour abandonner tout le brouillon, choisir **⋮ → Annuler les modifications** dans la fiche.

Après l’enregistrement, vérifier que l’interrupteur **Auto** est activé et contrôler la consigne relevée sur le thermostat.

### Règles communes

Dans **Configuration → Règles communes**, touchez **+**. Donnez un nom à la règle puis choisissez ses conditions dans l’éditeur Home Assistant. Par exemple, utilisez l’état d’une alarme, d’un calendrier ou d’un assistant de présence.

Dans **Pièces et consignes**, choisissez un **Profil commun**. Chaque pièce garde la température de son profil. Si le profil manque, la pièce apparaît dans **Exceptions** et vous pouvez enregistrer. Pour cette pièce, Climate Manager passe à la règle suivante ou au planning. Si vous créez le profil manquant dans la pièce, elle rejoint le groupe à l’enregistrement.

**Ajouter une exception** permet de choisir un autre profil, une température fixe, **Planning sans anticipation** ou **Ne pas appliquer**. Ces choix restent en place quand le profil commun change. Touchez une exception puis choisissez **Profil commun** pour la retirer. Une pièce ajoutée plus tard reste exclue jusqu’à ce que vous l’incluiez.

Si **Vacances** et **Absent** sont deux règles communes, la seconde reprend la main dès que la première se termine et que la maison est toujours absente. Pour reprendre le planning avant l’arrivée, utilisez le mode vacances.

Le menu **⋮** donne accès à la suppression d’une règle existante. **Enregistrer** applique les modifications. Consultez les [exemples de règles communes](docs/plannings.md#règles-communes-à-plusieurs-pièces).

### Mode vacances

Dans **Configuration → Configurer le mode vacances**, choisissez un assistant `input_datetime` avec date et heure. Ajoutez si besoin une condition Home Assistant, par exemple « Mode maison est Absent ». Sélectionnez le profil commun et les exceptions, puis cliquez sur **Enregistrer** dans le volet. Si vous utilisiez déjà une règle commune **Vacances**, désactivez-la pour éviter un doublon. Conservez la règle **Absent**.

Le mode démarre dès que le retour est dans le futur et que toutes les conditions sont remplies. Sans condition, la date future suffit. Les pièces exclues ou sans le profil demandé conservent leurs règles habituelles.

- **Automatique** vise la consigne du planning à l’arrivée. Chaque pièce utilise son apprentissage avec un maximum de 4 h d’avance, indépendamment du réglage d’anticipation des créneaux. En l’absence d’estimation fiable, la pièce attend l’heure du retour.
- **Fixe** avance la consigne de 0 à 1 440 minutes. Pour retrouver à 18 h le confort prévu à cette heure, choisissez par exemple 120 min. La chauffe commence alors à 16 h, même si le planning indique Éco à 16 h.
- Si l’arrivée tombe sur une plage libre, aucune consigne n’est anticipée. L’exception **Planning sans anticipation** suit les créneaux pendant les vacances.

Dès l’heure prévue, le planning suit ses horaires habituels. Les règles communes restent suspendues pour les pièces concernées jusqu’à ce qu’une condition cesse d’être remplie, ou au plus tard 4 h après l’heure prévue. Un retour effectif plus tôt termine aussi les vacances. La fin du séjour est mémorisée au redémarrage. Pour le séjour suivant, programmez une nouvelle date.

Consultez [un exemple de retour à 18 h](docs/plannings.md#retour-de-vacances).

### Modifier une règle en YAML

Ouvrez une règle commune ou une règle de pièce, puis choisissez **⋮ → Modifier en YAML** en haut à droite du volet. Le texte reprend la règle entière, y compris les changements déjà saisis dans le formulaire. Vous pouvez aussi partir d’une nouvelle règle.

Choisissez **⋮ → Modifier visuellement** pour revenir au formulaire ou fermez le volet pour placer la règle dans le brouillon. En cas d’erreur, le texte reste ouvert pour correction. Seul **Enregistrer** applique le brouillon. Les commentaires et la mise en forme du YAML ne sont pas conservés.

### Activation et ordre des règles

Dans **Configuration → Règles communes** et **Pièces → Règles**, l’interrupteur à droite permet de désactiver ou de réactiver une règle. Une règle désactivée reste modifiable et conserve sa place dans la liste.

Faites glisser la poignée numérotée à gauche de la règle. Au clavier, sélectionnez la ligne et utilisez **Alt + ↑** ou **Alt + ↓**. Chaque liste se lit de haut en bas. Cliquez sur **Enregistrer** pour appliquer le nouvel ordre et les changements d’activation.

La **Durée minimale** se règle directement dans une règle commune ou de pièce, de 0 à 1 440 minutes. La règle démarre dès que ses conditions sont réunies. Avec une durée de 10 min, une condition vraie pendant 2 min maintient la règle pendant 10 min au total. Si elle reste vraie pendant 30 min, la règle se termine au bout de 30 min. À 0 min, valeur par défaut, la règle suit ses conditions immédiatement.

Dans **Donnée indisponible**, choisissez entre **Passer à la règle suivante** (par défaut) et **Suspendre l’envoi des consignes** jusqu’au retour de la donnée. Si une durée minimale est en cours, ce choix prend effet à son échéance. Une règle de priorité supérieure ou une fenêtre ouverte peut toujours interrompre le maintien.

### Comment la consigne est choisie

En Auto, une ouverture confirmée reste prioritaire. Après le maintien éventuel, une donnée obligatoire indisponible suspend aussi l’envoi du profil forcé. Lorsque les données le permettent, la première ligne applicable du tableau a la priorité. Un minimum relève une consigne plus basse. Sur une plage libre sans autre consigne, le minimum est comparé au réglage du thermostat.

| Priorité | Situation | Consigne |
|---|---|---|
| 1 | Ouverture confirmée | Chauffage coupé jusqu’à la fermeture confirmée. |
| 2 | Profil forcé | Profil sélectionné sur la pièce. |
| 3 | Règles de la pièce | La première règle applicable modifie le résultat de la règle commune ou du planning. |
| 4 | Mode vacances | Profil choisi pendant les vacances, puis reprise du planning pour les pièces concernées. |
| 5 | Règles communes | La première règle applicable à cette pièce modifie le planning. |
| 6 | Planning | Première variante applicable, sinon semaine standard. Sans créneau, le planning ne fournit aucune consigne. |

Les variantes et les règles utilisent l’éditeur et le moteur de conditions de Home Assistant. Dans une règle locale ou une variante, **Ajouter le planning de la pièce** permet de tester un créneau ou un profil sans créer d’entité supplémentaire.

Une règle de minimum à 19 °C relève une cible à 18 °C et laisse inchangée une cible à 20,5 °C. Pour limiter son action aux périodes de présence, ajouter une condition sur le mode de la maison.

Les créneaux suivent l’heure locale de Home Assistant. Pour couvrir la nuit, créer deux créneaux séparés à minuit. Choisir un profil pour propager ensuite les changements de sa température à tous les créneaux qui le référencent. Une température fixe reste indépendante. Consulter les [exemples de variantes et de règles](docs/plannings.md) pour gérer le télétravail, une absence ou un seuil d’humidité.

Dans le **Planning** d’une pièce, **Diviser** permet de choisir tout de suite la consigne de la seconde plage. Pour décaler la limite entre deux créneaux qui se touchent, ajuster la fin du premier et activer **Ajuster aussi le début du créneau suivant**. Avant une copie de semaine, la liste des profils à créer dans la pièce de destination apparaît si nécessaire.

### Adapter un profil au froid et au soleil

Dans **Pièces → Profils**, ouvrir une consigne et régler **Tolérance ±**. Pour un premier essai, choisir **20,5 °C ± 0,5 °C** sur le profil Confort du séjour. Avec une vanne au demi-degré, les consignes possibles sont 20, 20,5 et 21 °C. Une tolérance à zéro garde la consigne fixe. Tous les profils existants restent fixes tant que vous ne les modifiez pas.

Le profil démarre à sa température centrale. Climate Manager la relève quand le froid extérieur augmente les pertes de cette pièce et la baisse si les apports solaires appris sont plus importants. Les deux effets peuvent se compenser. Chaque effet demande une mesure récente et un apprentissage suffisant. Sans information exploitable, la consigne revient progressivement au centre. L’humidité n’intervient pas.

Le calcul se fait toutes les 5 minutes. Une tendance doit durer au moins 15 minutes. Un seul cran est autorisé à la fois, avec au moins 30 minutes entre deux corrections météo. Les changements de profil, les réglages manuels et les minimums applicables gardent la priorité. Si le pas de la vanne ne permet aucun ajustement dans la plage, la consigne reste fixe.

Depuis **Vue d’ensemble**, toucher le nom de la pièce. Sous la consigne, toucher la pastille du profil pour consulter l’origine de la consigne et la valeur relevée sur la vanne. En Auto, la jauge situe la consigne dans la plage du profil et indique le motif d’une correction. En Manuel, le volet indique le profil que l’Auto utiliserait à cet instant, si un profil s’applique. Sa plage reste informative. Par exemple, avec une plage de 20 à 21 °C, le réglage manuel peut atteindre 21,5 °C si la vanne le permet.

Pour modifier la plage, ouvrir la configuration des profils depuis **Pièces**, accessible aussi par la roue dentée du volet en Auto comme en Manuel. Régler **Tolérance ±** et toucher **Enregistrer** dans le volet. Cette modification concerne tous les créneaux et toutes les règles qui utilisent ce profil dans la pièce.

Dans **Analyse**, choisir la pièce puis ouvrir **Détail de la décision → Ajustement de la consigne**. Le dépliant montre l’effet du froid et du soleil sur une heure, même si la consigne ne change pas. Par exemple, avec +0,48 °C pour le froid et −0,30 °C pour le soleil, le bilan vaut +0,18 °C. Si la consigne est à la cible, ce bilan reste sous le seuil de 0,35 °C pour un pas de 0,5 °C. Si une correction est déjà en place, le moteur la déduit du bilan avant de comparer l’écart au seuil.

Les flèches permettent de relire les décisions de la journée. Les délais affichés correspondent au moment du calcul. Les anciennes décisions sans détail conservent leurs données d’origine. La plage limite la consigne envoyée à la vanne. Le soleil peut encore faire monter la température réelle au-dessus de cette plage.

### Après la mise en service

Dans **Vue d’ensemble**, les pièces s’affichent sur deux ou trois colonnes selon la largeur disponible. La consigne figure au centre de chaque tuile. Pour un profil adaptatif, les bornes du profil apparaissent sous les petits traits, même quand la pièce chauffe. Elles restent identiques quand la météo fait varier la consigne. En bas, le profil ou la règle active apparaît à gauche et la température mesurée à droite. Pour une règle à température fixe, la tuile affiche directement le nom de la règle.

Toucher le nom de la pièce ou le libellé en bas à gauche ouvre sa fiche. Sur grand écran, elle s’ouvre dans le même volet redimensionnable à droite que les réglages. Sur écran étroit, la fiche native de Home Assistant s’ouvre en bas de l’écran et se ferme en glissant vers le bas.

Dans la fiche, la température ambiante et l’humidité figurent sous le nom de la pièce. L’interrupteur permet de passer d’**Auto** à **Manuel**. Juste à sa droite, l’icône de graphique **Analyse** ouvre les courbes de la pièce, même sans frise. Pour les administrateurs, la roue dentée ouvre la fiche réunissant réglages et planning. L’onde orange sous la consigne indique que la pièce chauffe. Les éventuels messages d’erreur apparaissent au-dessus de la consigne.

À côté des mesures, toucher le bilan des ouvrants pour consulter chaque contact. Il indique le dernier état reçu de Home Assistant, même en mode manuel ou pendant le délai avant la suspension du chauffage. Un contact indisponible est signalé séparément. Le bilan apparaît si des contacts sont configurés et si le compte peut tous les lire.

Toucher la température ou l’humidité ouvre la fiche native Home Assistant du capteur qui fournit la mesure. Toucher la consigne ouvre la fiche du thermostat, en **Auto** comme en **Manuel**, sans modifier le réglage.

Dans **Réglages → Mesures**, choisir une ou plusieurs sondes de température et, si besoin, un capteur d’humidité. Toucher **Enregistrer** dans le volet. Sans sélection, la carte recherche un capteur unique du même type sur l’appareil du thermostat, puis utilise la mesure du thermostat si nécessaire. L’apprentissage sans sonde sélectionnée utilise la température du thermostat.

Avec des sondes de température sélectionnées, le capteur **Température ambiante** donne la moyenne des mesures valides, après conversion en °C. La carte, l’analyse, l’apprentissage et l’anticipation utilisent cette référence. Une sonde déjà configurée reste sélectionnée. L’ajout ou le retrait d’une sonde réinitialise l’apprentissage à l’enregistrement. Changer leur ordre ou activer la transmission conserve l’apprentissage.

L’**âge maximal** vaut 60 minutes par défaut. Choisir une durée supérieure à l’intervalle habituel entre deux remontées. Une température identique reçue à nouveau reste à jour. Une sonde indisponible, inconnue, invalide ou trop ancienne sort du calcul jusqu’à sa prochaine mesure valide. La fiche de la pièce indique à l’administrateur les sondes exclues et la raison. Sans mesure valide, le capteur devient indisponible et la carte affiche un tiret.

**Partager la température entre plusieurs vannes**

1. Dans l’intégration de chaque vanne, activer la source externe. Repérer l’entité `number` qui reçoit la température ambiante en °C. Pour une Sonoff TRV-ZBT sous ZHA, chercher **External temperature sensor value**. Écarter les réglages de consigne, de calibration ou de protection antigel.
2. Dans **Réglages → Mesures**, sélectionner les sondes puis activer **Transmettre la température aux vannes**. Cette option est désactivée par défaut. Choisir l’entrée de chaque vanne, puis toucher **Enregistrer** dans le volet.
3. Vérifier les valeurs reçues et le capteur **Défaut de mesure**. Par exemple, trois sondes à 19, 20 et 21 °C donnent 20 °C aux deux radiateurs. Quand la première expire, la moyenne passe à 20,5 °C.

Chaque vanne conserve sa régulation locale. Climate Manager arrondit la mesure au pas de chaque entrée et l’envoie à chaque changement utile, au démarrage, au retour de la vanne et toutes les 30 minutes. La transmission reste active en Manuel. Le pilotage global arrêté suspend les envois. Climate Manager ne modifie ni la source des vannes ni les consignes pour compenser la température.

Sans mesure valide, les envois et les rappels cessent. Le retour éventuel à une sonde interne dépend du firmware de chaque vanne. Dès qu’une mesure valide revient, Climate Manager la transmet même si sa valeur est inchangée. Un échec sur une vanne laisse les autres fonctionner et déclenche une nouvelle tentative après une minute.

Toucher l’icône de la pièce change son mode de pilotage. Le badge à gauche affiche des flèches vertes en **Auto** et une main ambrée en **Manuel**. En **Manuel**, le temps restant apparaît à côté du libellé si une durée est définie. Lorsque le planning détermine le profil, son heure de fin apparaît dans la fiche de la pièce et, sur grand écran, sur la tuile.

Dans la fiche, toucher le profil actif pour consulter l’origine de la consigne et la valeur relevée sur la vanne. La frise apparaît dès qu’un changement a été enregistré aujourd’hui ou qu’un changement est prévu. Sinon, la fiche affiche un résumé compact.

Le repère de la frise indique l’heure de Home Assistant, même en déplacement. Quand le profil et la consigne se poursuivent à l’identique, la période en cours reste d’un seul tenant.

- À gauche, **Historique** reprend la dernière consigne signalée par la vanne dans chaque minute. Le capteur **Origine de la consigne** permet de distinguer les profils, les règles, les passages en manuel et les écarts entre la demande et la valeur relevée. Les périodes sans données disponibles sont grisées. Vérifier que Home Assistant enregistre ce capteur et que le compte peut le lire.
- À droite, **Planning** indique les créneaux à venir en teinte plus claire. Les plages libres sont hachurées.

Toucher une période pour consulter ses horaires et sa consigne sans modifier le chauffage. Un deuxième appui ferme ce détail et réaffiche le prochain changement s’il y en a un. L’historique est chargé uniquement à l’ouverture de la fiche pour la pièce concernée.

En **Manuel**, la fiche indique **Planning en pause** et le temps restant si une durée est définie. Seule la partie à venir de la frise est atténuée. L’heure du prochain créneau reste indicative si le pilotage est manuel ou si une règle prend le dessus sur le planning.

Les boutons **−** et **+** règlent directement la consigne. Plusieurs appuis rapides envoient une seule consigne. Pour afficher la réglette, faire glisser la consigne horizontalement avec le doigt ou la souris. La valeur change à l’écran pendant le geste. Seule la valeur finale est envoyée au relâchement.

Les deux méthodes suivent le pas et les limites de l’appareil et évitent la valeur de reprise à 5 °C. En **Auto**, l’envoi d’une nouvelle consigne passe uniquement cette pièce en **Manuel**. Les profils et le planning restent inchangés. Revenir à la valeur de départ avant l’envoi conserve le mode en cours. Sans confirmation après 30 secondes, la carte affiche de nouveau la consigne relevée et signale le délai dépassé.

Si la consigne indiquée par le thermostat diffère de celle affichée en grand, la tuile signale l’écart. Le détail affiche le réglage de la vanne, par exemple **Vanne à 18,5 °C**. Toucher cette valeur ouvre la fiche du thermostat. L’indication disparaît dès que les deux consignes concordent. En cas de défaut, toucher le message au bas de la tuile pour lire l’explication complète.

L’icône de la pièce est gris bleuté au repos et grise si l’activité est inconnue. Pendant la chauffe ou le préchauffage, elle devient orange et les traits sous la consigne forment une onde de la même couleur. Les transitions respectent la préférence de réduction des animations de l’appareil.

Le passage en **Manuel** peut avoir lieu avant que Home Assistant signale un échec de l’appel au thermostat. La vanne peut encore répondre. Vérifiez le mode et la consigne relevée, puis sélectionnez **Auto** pour reprendre le suivi si nécessaire. Avec une durée indéfinie, la pièce peut rester en Manuel après cet échec.

### Durée d’une consigne manuelle

Dans **Pièces → Pilotage → Consigne manuelle**, choisissez quand la pièce revient en Auto. Le réglage s’applique aux boutons **−** et **+**, au glissement de la consigne, aux modifications sur le thermostat et au passage en Manuel par l’interrupteur.

- **Jusqu’au prochain changement de consigne automatique** (par défaut). Climate Manager compare la température prévue après application du planning, des règles communes, des règles locales et du profil forcé. Si la consigne passe de 19 à 21 °C, la pièce revient en Auto, même si vous aviez déjà réglé 21 °C à la main. Deux profils consécutifs à 19 °C laissent la pièce en Manuel. Une plage libre sans règle ne met pas fin au Manuel. La prochaine consigne automatique rétablit alors le suivi. Les avances thermiques temporaires et une donnée indisponible ne déclenchent pas à elles seules la reprise.
- **Pendant une durée définie**. Indiquez la durée en minutes. Chaque nouveau réglage manuel relance le décompte visible sur la tuile. Un redémarrage conserve le temps écoulé. À l’échéance, la pièce applique la consigne automatique du moment.
- **Jusqu’au retour en Auto**. La pièce reste en Manuel, même lors d’un départ en vacances.

En Manuel, la carte affiche la consigne relevée sur le thermostat. Le pilotage de la pièce est suspendu, y compris les commandes liées aux fenêtres. Réactivez **Auto** à tout moment pour reprendre le suivi. En chauffage, une consigne confirmée de **5 °C** reste réservée à cette reprise. Pour suspendre toutes les commandes, désactivez **Pilotage global**. Le thermostat peut garder la consigne déjà reçue.

### Démarrage et ouvrants

Climate Manager attend la fin du démarrage de Home Assistant, puis **60 secondes** avant d’envoyer des commandes automatiques. Le bandeau bleu de la **Vue d’ensemble** affiche le temps restant. Les réglages manuels restent disponibles. À la fin du décompte, chaque pièce est réévaluée avec les derniers états connus, par exemple celui de la prise du bureau. Modifier la configuration ou recharger l’intégration ne relance pas le décompte.

Climate Manager accepte immédiatement une première lecture « fermé ». Si une fenêtre s’ouvre, la tuile conserve la consigne pendant le délai réglé dans **Ouvertures**. Aucun ordre automatique ne part pendant cette vérification.

Au bas de la tuile, **Ouverte · 1:59** indique le temps restant avant la coupure. Après confirmation, cette ligne affiche **Fenêtre ouverte**. À la fermeture, **Fermée · 1:59** décompte le temps avant la reprise. Toucher cette ligne pour identifier l’ouvrant et consulter le détail de la consigne.

Avec un délai de deux minutes, refermer la fenêtre après une minute annule immédiatement son décompte. Si elle reste ouverte deux minutes, le chauffage se coupe. La reprise attend alors que tous les ouvrants concernés soient fermés de manière stable. Sur une plage libre sans autre consigne, le thermostat reste alors à l’arrêt jusqu’au prochain ordre. Chaque contact a son propre décompte. Une modification des réglages ne remet pas le délai à zéro.

Si un contact devient indisponible, la tuile signale le défaut et le pilotage est suspendu, sauf si une autre ouverture confirmée impose l’arrêt. Un contact déjà fermé qui revient fermé ne déclenche aucun nouveau délai. Si l’ouverture a été interrompue par une perte de signal, la fermeture doit être confirmée.

Au retour du thermostat, Climate Manager attend **30 secondes**, indépendamment des délais des ouvrants et du démarrage. Une pièce en Auto reste en Auto même si la vanne revient à l’arrêt ou avec une autre consigne. Le pilotage reprend selon le planning, les règles et les ouvrants du moment. Une dérogation manuelle conserve sa durée initiale. Un réglage explicite dans Home Assistant reste prioritaire pendant la stabilisation.

Quand plusieurs vannes doivent changer de consigne ensemble, Climate Manager envoie le premier ordre immédiatement. Il espace ensuite les envois automatiques entre vannes de **1 à 2 secondes** avec un délai aléatoire. Chaque pièce est réévaluée à son tour. Un réglage manuel dans Home Assistant garde la priorité.

Si le thermostat ne confirme pas la consigne, Climate Manager la renvoie **30 s, 90 s, 3 min, 5 min et 10 min** après le premier envoi à cette vanne, puis **toutes les 15 min**. L’espacement entre vannes s’applique aussi aux relances. L’alerte « Ordre non confirmé après 120 s » reste visible pendant les nouvelles tentatives. Si la vanne est déjà en mode chauffage, seule la température est renvoyée.

Une confirmation, une nouvelle cible, une plage libre sans consigne ou la suspension du pilotage annule les relances de l’ancienne consigne. Si une règle prend fin, Climate Manager reconnaît une réponse tardive pendant les 120 secondes suivant l’ordre initial ou une relance effectuée après l’alerte. Il rétablit alors la consigne courante si elle existe.

Si l’alerte persiste, vérifiez le mode du thermostat, le pilotage global, les contacts de fenêtre, l’origine de la cible et les erreurs affichées. Une confirmation indique que le thermostat a rapporté le réglage attendu. Seule la température mesurée permet d’observer le résultat dans la pièce.

## Appareils et entités Home Assistant

Dans **Paramètres → Appareils et services → Climate Manager**, l’appareil **Climate Manager** regroupe les commandes et les indicateurs de la maison. Chaque pièce a son propre appareil, par exemple **Climate Manager Bureau**. Le thermostat d’origine conserve la température mesurée, la consigne relevée et l’état de chauffe.

| Appareil global | Type | Rôle |
|---|---|---|
| Pilotage global | `switch` | Suspend ou reprend les commandes de toutes les pièces. L’arrêt annule les renvois en attente et laisse les thermostats à leur dernière consigne. |
| Pièces pilotées | `sensor` | Nombre de pièces en Auto, ou zéro lorsque le pilotage global est arrêté. |
| Pièces en manuel | `sensor` | Nombre de dérogations manuelles. |
| Pièces en erreur | `sensor` | Nombre de pièces en défaut. |
| Défaut de pilotage | `binary_sensor` | Actif dès qu’une pièce est en défaut. |
| Recalculer toutes les consignes | `button` | Réévalue les pièces en respectant les suspensions et les délais de confirmation. |

| Appareil de la pièce | Type | Rôle |
|---|---|---|
| Température ambiante | `sensor` | Moyenne des sondes sélectionnées en °C. Disponible si au moins une mesure est valide. |
| Défaut de mesure | `binary_sensor` | Attributs `excluded_sensors` et `valve_errors` par entité. Le code `error_code` vaut `no_valid_temperature` ou `temperature_sync_failed` en cas de défaut. |
| Consigne calculée | `sensor` | Cible en °C. Sans cible numérique, le capteur vaut `unknown`. |
| Profil actif | `sensor` | Clé stable du profil et nom dans l’attribut `profile_name`, `fixed` pour une valeur fixe ou `off` pour un arrêt sur ouverture. |
| Origine de la consigne | `sensor` | Origine de la décision et détails utilisés dans Analyse, dont `target`, `actual` et `error_code`. |
| Planning actif | `sensor` | Nom de la semaine retenue. |
| Prochaine consigne | `sensor` | Cible du prochain créneau en °C, avec sa clé dans `next_profile` et son nom dans `next_profile_name`. |
| Prochain changement | `sensor` | Date et heure de la prochaine transition du planning. |
| Confirmation en attente | `binary_sensor` | Ordre en attente du retour du thermostat. |
| Chauffe insuffisante | `binary_sensor` | Hausse anormalement faible pendant une chauffe confirmée. L’attribut `reason` vaut `slow` pendant l’alerte. |
| Défaut de pilotage | `binary_sensor` | Code stable dans `error_code` et message dans `error`. Les délais de stabilisation normaux ne déclenchent pas de défaut. |
| Suivi automatique | `switch` | Même commande Auto ou Manuel que dans la vue d’ensemble. |
| Profil forcé | `select` | Sélectionner un profil ou choisir **Auto** pour supprimer le forçage. |
| Température de chaque profil | `number` | Une entité par profil, de 10 à 25 °C par pas de 0,5 °C. La modification est enregistrée immédiatement. |
| Recalculer la consigne | `button` | Réévalue uniquement cette pièce. |

Le pilotage global et les profils forcés sont conservés au redémarrage. Le forçage reste en attente pendant une suspension globale ou une dérogation manuelle. Supprimer le profil ou changer le thermostat de la pièce efface son forçage. Les prochaines consignes décrivent le planning, avant les éventuelles dérogations.

### Surveiller une consigne non confirmée

Dans Alert Manager, créez une règle **Valeur actuelle** sur les capteurs **Origine de la consigne** des pièces concernées. L’attribut `error_code` vaut `command_unconfirmed` après 120 secondes sans confirmation et reste stable pendant les relances. Ajoutez 780 secondes de délai pour atteindre 15 minutes depuis le premier envoi. Chaque pièce a son propre décompte.

```yaml
name: Consigne non confirmée
enabled: true
entity_ids:
  - sensor.climate_manager_bureau_origine_de_la_consigne
source: value
attribute: error_code
operator: equals
value: command_unconfirmed
duration: 780
```

Adaptez les identifiants aux entités de votre installation. Sans défaut, `error_code` vaut `null`. Un thermostat indisponible renvoie `thermostat_unavailable` et ne déclenche pas cette règle. Consultez la [liste des codes](docs/api.md#codes-de-défaut).

### Comprendre une décision

Dans **Analyse → Toutes les pièces**, choisissez les **6 dernières heures**, les **24 dernières heures** ou les **7 derniers jours**. Plus les traits de l’onde sont hauts, plus il y a de pièces en chauffe simultanément. Faites glisser le curseur pour voir lesquelles chauffaient à cet instant. **Pic** sélectionne le premier instant où ce maximum a été atteint, même si la chauffe a été très brève. Touchez l’horloge à droite pour revenir à maintenant.

Chaque tuile conserve le temps de chauffe de la période sélectionnée. Le petit repère sur la frise suit le curseur de l’onde. L’orange indique la chauffe, le gris le repos et les hachures les périodes sans données. Le pourcentage exclut ces périodes. Si aucune durée n’est connue, un tiret remplace le total et le pourcentage. Le compteur **Apprentissage** ouvre la liste des pièces avec leur état et, le cas échéant, la raison d’une pause. Il reste accessible même quand toutes les pièces ont terminé leur apprentissage. Les colonnes **Chauffe** et **Refroidissement** indiquent séparément le niveau de confiance pour la montée et la baisse de température. Une, deux ou trois barres indiquent une confiance faible, moyenne ou élevée. Un tiret indique qu’aucune mesure n’est encore disponible pour ce mode. Une alerte de chauffe insuffisante reste visible sur la pièce concernée.

Sélectionner une pièce puis toucher la date pour ouvrir le calendrier de Home Assistant. Sur écran large, les flèches permettent aussi de changer de jour.

Le graphique, l’onde de chauffe et la frise des profils partagent le même axe horaire. La frise suit les décisions enregistrées, avec les couleurs et les icônes des profils. Toucher une heure du graphique ou un profil pour comprendre la consigne à cet instant. Toucher l’heure en haut du curseur pour revenir au dernier relevé. La durée de chauffe reste le cumul de la journée.

La carte sous le graphique explique la consigne à l’heure sélectionnée. Si une règle la modifie, la carte compare la consigne du planning et celle retenue. En cas de défaut, dépliez les **alertes de pilotage** sous le graphique et choisissez une heure pour retrouver la décision correspondante. Ces alertes restent accessibles avec ou sans la prévision. La prévision marquée **En direct** concerne toujours la situation actuelle.

Ouvrez **Détail de la décision** pour examiner le relevé sélectionné. Sur grand écran, le volet se superpose à droite du graphique. Vous pouvez ajuster sa largeur sans déplacer la page. Les flèches parcourent les décisions enregistrées de la journée, y compris celles qui ont la même heure et la même minute. Le curseur du graphique suit la sélection. Sur mobile, une frise dans le volet indique la position de la décision dans la journée.

Les administrateurs voient le détail des conditions des règles appliquées et peuvent déplier les autres règles pour savoir quelles conditions ont réussi, échoué ou été ignorées. Un groupe ET, OU ou NON affiche le résultat global renvoyé par Home Assistant.

La température mesurée apparaît en bleu. La consigne reste en pointillés orange, même en mode **Prévision**. En **Auto**, elle suit la consigne calculée par Climate Manager. En **Manuel**, sur une plage libre sans consigne ou quand le pilotage global est arrêté, elle suit la consigne relevée sur le thermostat. La température prévue par le planning reste indiquée dans le détail de la décision.

Touchez **Prévision** pour afficher la courbe violette et choisir **1 h**, **2 h** (par défaut) ou **4 h** au maximum entre deux calculs. Chaque changement de température de consigne interrompt la prévision et relance le décompte. Par exemple, avec **2 h**, une consigne modifiée à 8 h 30 donne un prochain départ à 10 h 30. Si elle change à 9 h 15, les départs passent à 9 h 15 puis 11 h 15.

À chaque départ, le modèle utilise le dernier relevé intérieur connu depuis 45 minutes au plus, l’état de chauffe et la température extérieure disponible. La température extérieure reste constante dans le calcul. Une fois la consigne atteinte, le thermostat maintient la température, mais le soleil peut encore réchauffer la pièce. Pour les jours passés, la simulation utilise les observations d’apprentissage encore conservées et datées au plus tard du départ. Des données manquantes peuvent laisser des blancs. La courbe du jour se complète au fil des relevés. Le graphique ne modifie ni le pilotage ni l’apprentissage.

Le bandeau indique l’**écart moyen** de la journée. Touchez-le pour voir le nombre de mesures comparées. Touchez la courbe pour comparer la température mesurée et la température prévue à un instant donné. **Prévoir jusqu’à** précise alors l’heure du calcul et le temps écoulé. La croix rétablit le résumé du jour.

La moyenne utilise la valeur absolue de chaque écart avant arrondi. À une échéance, le relevé compte une seule fois, face à la prévision qui se termine. Le nouveau départ ne crée donc aucun zéro artificiel.

Les traits orange et le cumul **Chauffe** correspondent aux périodes où le thermostat signale une chauffe ou un préchauffage (`hvac_action` à `heating` ou `preheating`). Les points gris indiquent le repos et les hachures une période sans données. La hauteur des traits est décorative. Leur espacement dépend de la largeur du graphique. Le cumul conserve les durées exactes, même pour les interruptions trop courtes pour être visibles. Toucher **Humidité** pour afficher sa courbe sous la température, avec sa propre échelle en pourcentage.

Avec des sondes sélectionnées, conserver **Température ambiante** dans Recorder pour afficher sa courbe. Sinon, les graphiques utilisent les capteurs détectés sur le même appareil. Sans capteur dédié, la température provient du thermostat et l’humidité de l’unique sonde d’humidité liée aux conditions de la pièce ou de `current_humidity`. Les séries indisponibles sont masquées. Touchez la valeur au-dessus du graphique pour masquer ou réafficher la courbe correspondante.

L’historique suit le fuseau, les exclusions et la durée de conservation de Home Assistant. Pour retrouver les décisions, conserver dans **Recorder** le capteur **Origine de la consigne**, le thermostat et les sondes utiles, avec **Historique** activé. Si la définition des règles ou des variantes a changé, le panneau conserve les informations enregistrées sans leur appliquer les nouvelles conditions.

### Apprentissage thermique par pièce

L’apprentissage fonctionne en arrière-plan, en Auto, avec la consigne confirmée, les ouvrants fermés et une mesure d’ambiance récente. Aucun cycle de test n’est lancé.

Dans **Analyse**, choisissez une pièce et la date du jour pour consulter l’heure estimée d’arrivée à la température cible et le niveau de confiance quand la prévision est disponible. Les barres à côté de **En direct** indiquent la confiance dans cette estimation. Touchez-les, survolez-les ou sélectionnez-les au clavier pour connaître la raison de ce niveau de confiance. Lorsque le thermostat signale encore une chauffe au-dessus de la consigne, la carte indique le dépassement. L’heure estimée de retour à la consigne peut apparaître après l’arrêt du chauffage.

Les trois tuiles de la carte **Apprentissage thermique** sont repliées par défaut. Touchez une tuile pour voir son détail. Un second appui le referme. Ouvrir une autre tuile referme la précédente. Un tiret indique une valeur encore inconnue.

- **Chauffe** donne la variation nette estimée en °C/h une fois le radiateur à pleine puissance. Par exemple, avec un apport de +0,77 °C/h et des pertes de −0,30 °C/h, la pièce gagne 0,47 °C/h dans ces conditions. Si les pertes dépassent l’apport, la valeur est négative. Sans données suffisantes pour séparer les deux, le modèle estime directement la vitesse nette à partir des cycles de chauffe.
- **Déperditions** indique les pertes à l’instant du relevé. À 20,5 °C dedans et 5,5 °C dehors, une perte de 0,20 °C/h pour 10 °C d’écart donne −0,30 °C/h. Si l’extérieur est plus chaud, le modèle limite ces pertes à zéro. Les baisses observées restent consultables lorsque la température extérieure manque.
- **Inertie** indique en minutes le temps nécessaire pour atteindre environ 63 % de la puissance en partant à froid. La courbe montre la montée en puissance. Les mesures après arrêt donnent séparément la hausse résiduelle médiane, la plus forte hausse, le délai du pic en cas de hausse et le dépassement médian de la consigne.

Les barres orange et bleues comparent les vitesses observées sur la même échelle en °C/h. Une chauffe qui traverse plusieurs tranches compte une seule fois dans le total.

Dans la liste, la pièce passe de **En attente** à **En cours** dès le premier cycle mesuré. **Terminé** indique au moins cinq montées indépendantes et une vitesse médiane positive. Les barres par tranche décrivent les observations. Une tranche manquante n’empêche pas la prévision.

**Confiance.** Climate Manager tient compte du nombre de mesures, de leur régularité et de l’écart entre les températures prévues et mesurées. Pour les petites variations, il estime le pas de la sonde à partir des températures observées. Cette correction s’applique aussi aux anciennes mesures exploitables. Elle ne modifie ni les températures ni les vitesses apprises.

Le score est calculé séparément pour le chauffage et le refroidissement. Au départ, la quantité de mesures vaut 40 points et leur régularité 60. À mesure que les prévisions sont vérifiées, la précision prend plus de poids. Quand chaque indicateur dispose de dix vérifications, les 100 points se répartissent ainsi.

| Critère | Points |
| --- | ---: |
| Nombre de mesures exploitables | 20 |
| Régularité des vitesses | 10 |
| Température à 30 minutes | 15 |
| Température à 60 minutes | 25 |
| Heure d’arrivée à la consigne | 30 |

Dans **Détail des prévisions**, une colonne indique le nombre de vérifications pour chaque écart médian. Chaque indicateur commence à compter à la cinquième vérification et atteint son poids complet à la dixième. Une même prévision suivie à 30 minutes, à 60 minutes et à l’arrivée ne compte qu’une fois par indicateur. Un changement de consigne interrompt le suivi. Quand des vérifications manquent, Climate Manager utilise les écarts en fin de chauffe ou en fin d’intervalle de refroidissement dans la limite des points encore disponibles.

La précision rapporte tous les points de l’indicateur jusqu’à 0,10 °C d’écart médian en température ou 10 minutes à l’arrivée. Ensuite, les points diminuent progressivement jusqu’à zéro à 0,35 °C ou 40 minutes. L’écart médian en fin de période garde un rôle particulier. Au-delà de 0,25 °C sur au moins cinq vérifications, la confiance reste faible, quel que soit le score.

Il faut cinq mesures exploitables et une vitesse médiane positive. La confiance devient moyenne à 50 points sur 100 et élevée à 90 points avec au moins dix mesures exploitables. Une confiance faible empêche un nouveau départ anticipé en chauffe ou un nouvel arrêt anticipé en refroidissement.

Ces vérifications fonctionnent en arrière-plan, même si l’anticipation est désactivée. Le graphique **Prévision** calcule séparément une moyenne sur la journée et la durée sélectionnée. Après une mise à jour, les vérifications déjà enregistrées sont réutilisées. Conservez l’apprentissage existant.

Si l’observation est suspendue, le motif reste visible sous le statut, même lorsque les trois sections sont repliées. Un changement de règle conserve le cycle en cours si la consigne confirmée et l’activité du thermostat sont restées identiques, avec des relevés valides et les ouvrants fermés.

**Pour obtenir une première vitesse**, le thermostat doit signaler une chauffe active (`hvac_action` à `heating` ou `preheating`). Une consigne fixe suffit. Le premier relevé qui confirme **une hausse de 0,5 °C ou 15 minutes de chauffe continue** déclenche le calcul. Par exemple, une hausse de 1 °C en 12 minutes donne **5 °C/h**. Une hausse de 0,2 °C en 15 minutes donne **0,8 °C/h**. La pièce peut encore être sous la consigne. Une sonde de pièce configurée remplace la mesure du thermostat. Si sa mesure initiale était déjà plus ancienne que la durée écoulée jusqu’au premier relevé de chauffe, le calcul repart de ce relevé frais.

| Mesure | Calcul |
| --- | --- |
| Chauffe | Chaque mesure couvre la période depuis la précédente jusqu’à une hausse de 0,5 °C ou 15 minutes. Le temps et la variation sont répartis entre les tranches de 0,5 °C d’écart consigne–pièce, au prorata des degrés traversés. Les stagnations et les baisses comptent aussi, sauf pendant un maintien confirmé. |
| Inertie au démarrage | Comparaison de la hausse sur la première fenêtre et sur le cycle entier, avec au moins trois cycles exploitables. |
| Après l’arrêt | Hausse et délai jusqu’au pic observé dans les 30 minutes après l’arrêt. Le dépassement suppose que la consigne soit restée identique au moment de l’arrêt. |
| Refroidissement | Après 30 minutes au repos, perte rapportée à la durée réelle sur des intervalles d’au moins une heure. Avec la sonde extérieure facultative, les mesures sont regroupées par tranche de 5 °C d’écart intérieur–extérieur positif. |

Chaque cycle fournit **une vitesse par tranche**, calculée sur son temps cumulé dans la tranche. Plusieurs relevés pendant une même chauffe affinent cette valeur. À l’arrêt, le dernier relevé complète un cycle déjà validé, même si le dernier intervalle est court. Les tableaux donnent la médiane des observations, avec un poids divisé par deux tous les 30 jours. Une hausse au repos est écartée du refroidissement. Elle peut toutefois servir à estimer l’apport du soleil.

**Apports solaires (facultatif).** Dans **Configuration → Apprentissage thermique → Rayonnement solaire**, choisissez un capteur de rayonnement instantané en **W/m²**. Un seul capteur suffit pour la maison. À l’enregistrement, Climate Manager relit automatiquement jusqu’à **14 jours** d’historique Home Assistant, sans réinitialiser les pièces. Conservez ce capteur dans Recorder.

Pour chaque pièce, le modèle compare les périodes ensoleillées sans chauffage au refroidissement nocturne. Il laisse passer 30 minutes après l’arrêt puis observe au moins une heure. Même une pièce qui refroidit peut profiter du soleil si elle perd moins de chaleur que prévu. La position du soleil est calculée à partir des coordonnées de Home Assistant. Pour une même direction, la correction demande au moins cinq observations cohérentes sur trois jours distincts et une estimation fiable du refroidissement.

Dans **Analyse → Apprentissage thermique → Chauffe**, la ligne **Apport solaire estimé** apparaît quand la correction est active. Elle intervient dans les prévisions et l’anticipation de la chauffe. Le calcul part du dernier rayonnement connu depuis 15 minutes au plus. Il tient compte de la course du soleil sur quatre heures au maximum et ne prévoit pas les passages nuageux. Sans mesure récente, le moteur conserve les pertes apprises à l’ombre et cesse d’ajouter de la chaleur solaire. Sans apprentissage suffisant, il conserve son calcul habituel. L’arrêt anticipé reste indépendant du rayonnement instantané.

**Maintien en température.** Si le thermostat chauffe toujours à consigne fixe, Climate Manager vérifie que tous les relevés restent à 0,2 °C ou moins de la cible pendant au moins 30 minutes. L’écart entre le minimum et le maximum doit rester inférieur ou égal à 0,1 °C. Une fois le maintien confirmé, le calcul retire la durée et les variations du plateau depuis son début. Par exemple, pour une consigne de 19 °C, une montée de 18,6 à 18,9 °C en 15 minutes conserve sa vitesse de **1,2 °C/h**, même si la pièce reste ensuite à 18,9 °C pendant deux heures.

Pendant le maintien, **Analyse** remplace la prévision par **Maintien en température**. La durée de chauffe affichée sur le graphique continue de suivre l’activité réelle du thermostat. Si la chauffe commence déjà près de la cible, la première mesure reste en attente tant qu’un maintien est possible. Un maintien seul ne crée aucun cycle. Une reprise sans arrêt de la vanne complète le même cycle.

**Prévision.** Le modèle de la pièce estime la puissance de chauffe en °C/h, le temps de montée en puissance des radiateurs et les pertes vers l’extérieur. Il simule la température minute par minute et réévalue le temps restant à chaque mesure. Une chauffe déjà en cours a une avance sur un radiateur froid. La température extérieure est supposée constante pendant la simulation.

La perte est estimée à partir d’au moins cinq mesures au repos avec un écart intérieur–extérieur d’au moins 2 °C. Si les températures extérieures observées pendant les chauffes sont assez variées, le modèle apprend aussi la variation de puissance du chauffage avec la température extérieure.

**Après une baisse de consigne**, si le thermostat est au repos et que la pièce est au-dessus de la cible, **Analyse** masque les conseils de chauffe et estime l’heure d’arrivée par refroidissement naturel. La date apparaît si l’arrivée est prévue un autre jour. Le calcul suppose une température extérieure constante et ne commande jamais la vanne.

Après un arrêt, le calcul tient compte de la hausse encore attendue avant le pic. Quand le début et la fin de la chauffe sont connus, Climate Manager cherche au moins cinq chauffes de durée comparable, entre la moitié et le double de cette durée. Il utilise alors leur hausse médiane et leur délai médian jusqu’au pic. Sinon, il garde les médianes de l’ensemble des arrêts mesurés. La pièce se refroidit ensuite de moins en moins vite à mesure que sa température approche celle de l’extérieur. Sans estimation des pertes ou sans température extérieure, la médiane des baisses observées donne une indication de confiance faible. Un apport de chaleur détecté au repos, une baisse impossible ou une température extérieure supérieure ou égale à la cible empêchent de donner une heure.

**Chauffe insuffisante.** Avec une référence fiable pour le prochain demi-degré, le contrôle attend la durée prévue plus 10 minutes, avec un minimum de 30 minutes. Une hausse inférieure à un tiers du demi-degré sur une mesure récente déclenche l’alerte. Une fois le contrôle lancé, passer juste sous 0,5 °C d’écart ne suffit pas à l’annuler. Dans la liste **Analyse**, un triangle orange signale l’alerte sans modifier le compteur d’apprentissage. L’alerte ne modifie aucune consigne.

**Historique local.** Chaque pièce conserve jusqu’à 120 observations par série. Lors de la première installation du modèle, Climate Manager relit automatiquement jusqu’à 14 jours dans Recorder. La reprise dépend des entités enregistrées et de la durée de conservation. Elle enrichit les chauffes retrouvées avec leur contexte extérieur et complète les mesures manquantes. Les anciennes mesures utilisables restent disponibles même si Recorder ne remonte pas assez loin. Une chauffe qui reprend dans les 45 minutes reste un seul cycle. La période sans observations est exclue du calcul.

**Diagnostic thermique.** Sur la fiche d’une pièce, touchez **Détails** en bas de la carte **Apprentissage thermique**. Depuis la liste des pièces, touchez l’icône d’information de la pièce. Le même volet s’ouvre à droite sur ordinateur et en bas sur mobile. Les cartes **Chauffage** et **Refroidissement** résument le niveau de confiance de chaque mode, son effet sur l’anticipation, la vitesse et le nombre de mesures retenues.

Sous les deux cartes, ouvrez **Comprendre les niveaux de confiance** pour voir la signification des barres, les conditions d’anticipation et le calcul du score en une seule fois.

Ouvrez **Détail des prévisions** pour comparer les écarts à 30 minutes, à 1 heure et à l’arrivée à la consigne. L’autre carte se réduit à son en-tête. Touchez ce dernier pour changer de mode ou refermez les détails pour retrouver les deux résumés. Dépliez **Score de confiance** pour comprendre le calcul et **Données techniques** pour consulter les mesures et le bilan du recalcul.

Le diagnostic indique aussi dans quel sens la prévision se trompe quand cette information est disponible. Un écart de −0,2 °C signifie que la température prévue était trop basse. Pour l’heure d’arrivée, +12 min signifie que la pièce a atteint sa consigne 12 minutes plus tôt que prévu. Les écarts absolus mesurent la précision et les écarts signés indiquent la tendance. Leurs médianes peuvent donc différer.

En refroidissement, le tableau compare les prévisions faites dans les 30 premières minutes après l’arrêt et celles faites après au moins 30 minutes sans chauffage. S’il manque l’heure de l’arrêt, le tableau attend 30 minutes d’observation continue. Une seconde prévision faite pendant le même arrêt sert uniquement à cette comparaison.

Le bilan du dernier recalcul distingue les observations retrouvées dans Recorder et celles effectivement recalculées. Il précise aussi combien ont été écartées pour chaque motif, par exemple si deux périodes se chevauchent ou si l’historique enregistré est plus complet. Par exemple, deux cycles recalculés peuvent compléter un apprentissage qui en contient déjà sept. Une prévision vérifiée suppose que le modèle disposait de suffisamment de mesures au début du cycle pour faire une prévision.

**Recalcul du chauffage et du refroidissement.** Dans **Analyse**, ouvrez **Apprentissage thermique** et choisissez **Tout recalculer** pour relire jusqu’à 14 jours en une seule passe pour toutes les pièces. Le volet affiche le nombre de pièces traitées et signale les éventuels échecs par nom. Pour une seule pièce, ouvrez son diagnostic thermique et choisissez **Recalculer** en bas à droite. Ces commandes sont réservées aux administrateurs. Conservez dans Recorder le thermostat, le capteur **Origine de la consigne**, les sondes d’ambiance, la température extérieure, le rayonnement solaire et les contacts éventuels.

La relecture suit l’ordre chronologique. Les mesures déjà enregistrées avant la période relue peuvent servir aux premières prévisions. Le recalcul reprend les cycles de chauffe terminés identifiables et écarte les maintiens seuls. Il tolère jusqu’à cinq minutes de décalage entre les débuts de chauffe ou entre les bornes des périodes de refroidissement. Il conserve les vérifications existantes pour une mesure inchangée. Il actualise aussi les intervalles complets de refroidissement et récupère les intervalles manquants sans compter deux fois une même période. Les périodes en cours, les correspondances ambiguës et le suivi de l’anticipation sont préservés. Avant de modifier une série existante, Climate Manager en garde une copie locale.

En bas à gauche du diagnostic, **Réinitialiser** demande confirmation avant d’effacer les apprentissages, leur copie locale et le suivi de l’anticipation de cette pièce uniquement. Cette action laisse Recorder intact et ne lance aucune relecture. Après une réinitialisation, **Recalculer** permet de récupérer les chauffes dont le démarrage et l’arrêt sont encore visibles dans Recorder ainsi que les mesures de refroidissement complètes.

### Baisse anticipée

Dans **Pièces → Pilotage**, **Baisse anticipée** est désactivée par défaut et indépendante de l’anticipation des hausses. Cette option avance uniquement la prochaine baisse du planning, de 30 minutes au maximum. La vanne reçoit directement la consigne du créneau suivant et conserve sa régulation.

Il faut au moins cinq arrêts mesurés, une estimation fiable des pertes sur au moins cinq mesures de refroidissement, une température extérieure disponible et une chauffe confirmée. Il doit manquer au plus 0,2 °C pour atteindre la consigne. Le calcul limite l’avance au délai médian du pic d’inertie et réserve une marge pour le refroidissement. La décision est réévaluée toutes les cinq minutes. Pendant une baisse anticipée, toute nouvelle mesure à plus de 0,2 °C sous la consigne initiale rétablit celle-ci sans attendre le prochain contrôle. Le mode Manuel, les règles, les ouvrants et les profils forcés restent prioritaires. Une règle commune active suspend la baisse anticipée.

### Anticipation de la chauffe

Dans **Pièces**, ouvrir la pièce puis **Pilotage → Anticipation de la chauffe**. Activer **Anticipation intelligente**, régler l’avance maximale et enregistrer. L’option est désactivée par défaut. La limite vaut 2 h par défaut et se règle de 30 min à 4 h par demi-heure.

Avec l’option active, l’heure d’une hausse au planning devient l’heure de confort souhaitée. Si la pièce met habituellement 45 min à atteindre 21 °C dans les conditions actuelles, Climate Manager demande 21 °C à 6 h 15 pour un créneau à 7 h. Le planning conserve ses heures et la vanne sa régulation.

- Le planning n’anticipe aucune hausse ou baisse entre un créneau et une plage sans consigne. Pour permettre une anticipation, prévoyez deux créneaux consécutifs.
- Pour les hausses et les baisses, une variante conditionnée par le planning standard est vérifiée à l’heure du changement. Les états futurs des capteurs externes restent inconnus.
- Le modèle simule la période sous la consigne actuelle puis cherche la dernière minute de départ compatible avec la température visée. Il faut au moins cinq montées indépendantes, une vitesse médiane positive et une confiance moyenne ou élevée en chauffe. Les estimations de plus de quatre heures restent indicatives. Si les données sont insuffisantes ou si la pièce est déjà à température, le planning conserve son horaire.
- Après trois anticipations confirmées à la même température, le modèle corrige progressivement l’estimation à partir des sept derniers résultats exploitables. Il compare le temps réellement écoulé depuis l’envoi à la durée brute prévue. Une avance limitée par le réglage de la pièce ne crée donc pas de retard artificiel à compenser. La correction est bornée à 30 minutes et ne réduit jamais la durée de plus de moitié.
- Pendant la période d’anticipation, le départ est réévalué toutes les cinq minutes et à l’heure calculée. Une fois la consigne envoyée, l’heure d’arrivée actualisée reste indicative. Une ouverture, une modification du planning, une règle, le Manuel ou un profil forcé restent prioritaires.
- Une règle commune active suspend l’anticipation des créneaux. Le nom du profil n’a aucun effet particulier.
- Dans **Analyse**, choisissez une pièce et ouvrez **Chauffe** pour consulter le prochain départ. Dépliez **Dernières anticipations** pour voir les six derniers envois anticipés. Le premier passage à la cible doit tenir cinq minutes. L’écart absolu médian porte sur les cibles atteintes. Le taux à ± 10 min compte aussi les échecs après quatre heures. Les interruptions sont exclues des deux calculs. La réinitialisation de la pièce efface aussi cet historique.

## Vérifier et remplacer des entités

Avec Alert Manager 2.19.0-dev.15 ou ultérieur, ouvrez **Cohérence** et lancez une analyse. Les résultats indiquent la pièce, le planning ou la règle concernés. La sonde extérieure et le mode vacances sont aussi couverts. Seules les références explicites des modèles sont repérées. Le planning interne est exclu.

Vérifiez les utilisations sélectionnées avant de confirmer le remplacement. Climate Manager applique les mêmes contrôles et la même sauvegarde que son panneau. Réaffecter un thermostat remet la pièce en Auto et peut envoyer une consigne immédiatement. Cette connexion est facultative.

## Sauvegarde YAML

L’export utilise le **format YAML version 7**. L’import convertit aussi les versions 4 à 6 avec les mêmes règles de migration qu’au redémarrage. Conservez un nouvel export après la mise à jour.

Dans **Configuration → Configuration YAML**, cliquer sur **Exporter YAML** pour télécharger `climate-manager.yaml`. Ce fichier contient la dernière configuration enregistrée de la maison et de **tous les thermostats**. Il inclut les identifiants des entités, les profils, les plannings et leurs variantes, les règles et leurs durées minimales, les contacts et leurs délais, la durée de maintien des consignes manuelles, le mode vacances et les réglages d’anticipation du planning. Les brouillons, l’état du pilotage global, les profils forcés, les dérogations en cours, les mesures et le journal des commandes restent hors du fichier.

1. Enregistrer les modifications en cours ou recharger la page pour les abandonner. Exporter la configuration actuelle pour pouvoir la rétablir.
2. Choisir **Importer YAML** puis sélectionner un fichier `.yaml` ou `.yml` de Climate Manager. Vérifier les entités, les pièces retirées et les thermostats associés dans l’aperçu.
3. Cliquer sur **Charger le brouillon**. Vérifier les réglages dans les différents onglets. Recharger la page avant l’enregistrement permet encore d’abandonner l’import.
4. Arrêter les éventuels anciens automatismes, puis cliquer sur **Enregistrer** pour **remplacer toute la configuration**. Les pièces absentes du fichier seront retirées.

Le chargement du brouillon ne déclenche aucune commande. À l’enregistrement, les nouvelles pièces démarrent en Auto. Les dérogations en cours restent associées au même identifiant et au même thermostat. Le nouveau réglage de durée s’applique dès l’enregistrement.

## Périmètre de la V1

Consulter une décision passée ne rejoue aucune règle et n’envoie aucune commande.

Lorsque les deux options d’anticipation sont désactivées, le planning indique l’heure d’application d’une consigne. La fin d’une règle applique la règle suivante ou le créneau en cours, sans anticipation de cette transition.

L’intégration s’utilise sans Signature Cards. Les cartes qui modifient encore les anciens assistants ne modifient pas le planning interne.

La version **1.3** introduit les règles communes. Les [jalons suivants](docs/cahier-des-charges.md#jalons-suivants) décrivent les évolutions envisagées.

## Vérifier le code

Dans un environnement virtuel Python 3.14 (au moins 3.14.2) sur Linux, depuis la racine du dépôt, exécuter les commandes suivantes.

```sh
python -m pip install -r requirements-test.txt
python -m playwright install --with-deps --only-shell chromium webkit
ruff check .
ruff format --check .
for file in custom_components/climate_manager/www/*.js; do node --check "$file"; done
python -m pytest -q -n 4 --maxschedchunk=1 --durations=10
```

La CI répartit les tests sur quatre processus. Pour les exécuter en série, utiliser `python -m pytest -q`.

Sur GitHub, l’image Docker officielle de Playwright fournit les navigateurs, leurs bibliothèques système et Node.js. Lors d’une mise à jour de Playwright, utiliser la même version dans `requirements-test.txt` et dans le nom de l’image de `.github/workflows/checks.yml`.

Le test d’intégration initialise Home Assistant Core dans un dossier temporaire avec une interface réseau locale simulée. Il vérifie le chargement du panneau, l’export et la restauration YAML de plusieurs pièces, les commandes WebSocket, les actions natives, la persistance et le retrait des appareils et des entités. Les tests de navigateur ouvrent le panneau dans le frontend de Home Assistant avec Chromium (375 et 1 280 px) et WebKit (390 et 1 440 px). Ils simulent un écran tactile en thème sombre sur mobile et utilisent la souris en thème clair sur ordinateur. Ils vérifient les sélecteurs, les règles, les créneaux, les chevauchements, la copie de journée, les variantes, les conflits de révision, le téléchargement et la réouverture du fichier YAML. Les équipements et le catalogue des services sont simulés. Les tests utilisent les commandes WebSocket de Climate Manager.

### Mesurer le coût des conditions

Exécuter `python -m pytest -qs tests/benchmark_conditions.py` dans le même environnement sur les deux versions à comparer. Utiliser sur chaque branche les données de test correspondant à sa version du format de configuration.

La mesure utilise le bus Home Assistant et sept pièces simulées. Elle donne la médiane de neuf séries pour un recalcul sans modification, un changement d’humidité local et une modification du seuil partagé par les sept pièces. Cette première mesure exclut le démarrage, le matériel et l’historisation. Une deuxième mesure suit les notifications et le délai entre deux passages dans la boucle de Home Assistant avec Recorder et le panneau, avec puis sans abonnement à l’historique. Utiliser aussi `python -m pytest -qs tests/test_analysis.py` pour mesurer le délai entre la sélection de la veille et l’apparition du graphique dans Chromium et WebKit. Les temps dépendent de la machine. Les tests fonctionnels contrôlent séparément le nombre de recalculs et la libération des abonnements.
