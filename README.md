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

Redémarrer Home Assistant, puis rouvrir **Climate Manager**. Le panneau, le volet et l’analyse utilisent une adresse commune qui change avec la version de l’intégration ou le contenu de l’un des trois scripts. Ce mécanisme fonctionne aussi avec la branche `main`. Si un onglet est resté ouvert pendant le redémarrage, actualiser la page pour récupérer la nouvelle déclaration du panneau.

### Ajouter l’intégration

1. Redémarrer Home Assistant, puis actualiser le navigateur.
2. Ouvrir **Paramètres → Appareils et services → Ajouter une intégration** et chercher **Climate Manager**.
3. Ajouter une seule fois l’intégration pour toute la maison. Ouvrir **Climate Manager** dans la barre latérale avec un compte administrateur.

## Accès au panneau

Les autres utilisateurs de Home Assistant ouvrent directement la **Vue d’ensemble**. Ils voient les pièces dont ils peuvent lire le thermostat, les mesures disponibles, la frise du jour et le prochain changement. Les boutons **−** et **+** et l’interrupteur **Auto / Manuel** restent disponibles si le compte peut piloter le thermostat et l’interrupteur de suivi de la pièce. Un compte en lecture seule peut consulter les valeurs.

Les onglets, les boutons **Planning** et **Réglages** et la gestion du fichier YAML sont réservés aux administrateurs. Un lien direct vers une autre page ramène les autres utilisateurs à la vue d’ensemble. Les droits sur les entités natives de Home Assistant restent inchangés.

## Configurer une première pièce

Pour restaurer un fichier existant, suivre la procédure de [sauvegarde YAML](#sauvegarde-yaml). Pour démarrer, essayer une pièce simple.

1. Dans **Configuration → Maison**, renseigner, si nécessaire, les entités communes du mode maison et du retour de vacances. Pour le retour, choisir un assistant `input_datetime` avec date et heure.
2. Dans **Pièces**, choisir **Ajouter une pièce**, saisir son nom et sélectionner le thermostat. Cliquer sur **Valider**. Dans **Ouvertures**, ajouter les éventuels contacts de fenêtre et régler le délai.
3. Dans **Profils**, ouvrir **Confort**, régler la consigne à 20,5 °C et valider. Faire de même pour **Éco** à 18 °C. Ouvrir **Planning** avec l’icône du calendrier, choisir un jour puis **Ajouter un créneau**. Saisir `07:00` et `09:00`, choisir Confort, puis cliquer sur **Valider** et **Enregistrer**.
4. Dans **Vue d’ensemble**, en mode Présent, sans règle active et fenêtres fermées, vérifier la consigne calculée. Elle doit passer à 20,5 °C à 7 h et revenir à 18 °C à 9 h si le créneau suivant est vide.
5. Contrôler une ouverture et une fermeture après le délai configuré. Dans **Analyse**, comparer les cibles calculées et les consignes signalées par le thermostat.

### Modifier une pièce

Dans **Pièces**, les colonnes regroupent les profils de même nom. Un tiret indique un profil absent de la pièce. Si une avance est prévue pour le retour de vacances, elle figure entre parenthèses à côté de la consigne du profil associé, par exemple **17° (2 h)**. Sélectionner la ligne d’une pièce pour ouvrir sa fiche. Depuis l’accueil, **Réglages** y mène directement.

**Informations**, juste au-dessus de **Pilotage**, résume la chauffe de la pièce enregistrée. Ouvrir ce volet pour voir la mesure utilisée par l’apprentissage, la consigne et, si elle existe, l’heure prévue de départ ou d’arrivée à température. Pendant une montée, le temps restant tient compte de la dernière estimation disponible. Si elle manque ou si la durée prévue est dépassée, la fiche indique le temps écoulé. Une mesure à la consigne arrête le décompte dès le premier relevé.

Au début de l’apprentissage, la fiche indique le nombre minimal de cycles utiles encore nécessaires. Le délai dépend des conditions de chauffe. **Voir l’analyse** ouvre l’historique de cette pièce. La consultation laisse les modifications en cours dans le brouillon.

**Pilotage**, **Mesures**, **Ouvertures**, les profils, les règles et les créneaux de planning s’ouvrent dans un volet à droite, par-dessus la page. La partie visible de la page reste accessible. Si vous changez de fiche ou d’onglet sans avoir validé vos modifications, Climate Manager demande confirmation avant de les abandonner. Le reste du brouillon est conservé.

Faire glisser le bord gauche du volet pour ajuster sa largeur ou utiliser les touches ← et → sur la poignée. Sur mobile, ajuster la hauteur du volet en faisant glisser sa poignée. Les profils et le pilotage s’ouvrent directement en grand.

Dans la fiche, sélectionner le nom de la pièce pour en changer. Le menu **⋮** permet d’ajouter, de modifier ou de supprimer une pièce. Le bouton **+** de chaque rubrique crée un profil ou une règle. Dans **Règles**, sélectionner une ligne pour modifier les conditions et la priorité. Déplier **Consigne** pour choisir un profil ou une température fixe et **Délais** pour régler les durées d’activation et de désactivation. Le menu **⋮** à côté de **Conditions** donne accès au planning de la pièce et à l’éditeur JSON.

Chaque nouvelle pièce propose **Confort**, **Éco**, **Nuit**, **Absent** et **Vacances**. La consigne figure à droite. Sous chaque nom, la liste indique les usages du profil dans la pièce. Par exemple, **Hors créneau · Mode Nuit** signifie que ce profil s’applique dans les intervalles vides du planning et en mode Nuit. **Non utilisé** indique qu’aucune situation, aucun planning et aucune règle ne font référence à ce profil.

Toucher la ligne pour modifier la consigne par pas de 0,5 °C ou renommer le profil. Un renommage conserve les créneaux, les règles, le forçage et l’identifiant de l’entité de température. Pour retirer un profil, remplacer ses références dans les situations, les plannings et les règles, puis toucher **Supprimer** en bas du volet. Cliquer sur **Enregistrer** dans la fiche pour appliquer la suppression.

Dans le profil, cocher une ou plusieurs situations sous **Utiliser ce profil**. Par exemple, cocher **Mode Nuit** dans **Éco** pour utiliser Éco la nuit et hors créneau. Le volet indique quel profil sera remplacé. Les créneaux qui utilisent le profil Nuit le conservent. En décochant une situation obligatoire, choisir son nouveau profil avant de valider.

**Vacances** est facultatif. Décocher cette situation pour suivre **Absent** pendant tout le séjour et remettre l’avance fixe à zéro. L’avance se règle dans **Pilotage → Retour de vacances**.

La couleur suit la consigne. Les bleus indiquent les températures basses, le vert et le jaune les consignes intermédiaires, l’orange et le rouge les plus élevées. Deux profils à la même température ont la même couleur dans toutes les pièces. Les hachures repèrent les périodes hors créneau.

Dans un volet, **Valider** met à jour le brouillon. Fermer le volet sans valider abandonne la saisie en cours. La fiche de la pièce signale les modifications non enregistrées. Changer d’onglet conserve le brouillon.

Le bouton flottant **Enregistrer** apparaît en bas à droite dans les onglets modifiés. Lui seul applique les changements de configuration en attente, y compris ceux des autres onglets. Depuis **Pièces**, la fiche reste ouverte après l’enregistrement. Pour abandonner tout le brouillon, choisir **⋮ → Annuler les modifications** dans la fiche.

Après l’enregistrement, vérifier que l’interrupteur **Auto** est activé et contrôler la consigne relevée sur le thermostat.

### Comment la consigne est choisie

| Situation en Auto | Comportement |
|---|---|
| Fenêtre ouverte après le délai | Arrêt du chauffage dans la pièce. Au retour à la normale, la consigne est recalculée. |
| Profil forcé | Le profil choisi remplace la cible du planning, du mode maison et des règles. Une ouverture confirmée reste prioritaire. |
| Maison en Présent | Première variante dont les conditions sont réunies, sinon planning standard. Les intervalles vides suivent le profil **Hors créneau**. |
| Maison en Nuit | Profil associé à **Nuit**. |
| Maison en Absent | Profil associé à **Absent**, ou à **Vacances** si cette association est active et que le retour est futur. Pendant l’avance de retour, le planning reprend. |
| Une ou plusieurs règles s’appliquent | La première règle applicable peut remplacer la consigne ou la relever jusqu’à un minimum. Une ouverture confirmée reste prioritaire. |

Les variantes et les règles utilisent l’éditeur et le moteur de conditions de Home Assistant. **Ajouter le planning de la pièce** permet de tester un créneau ou un profil sans créer d’entité supplémentaire.

Une règle de minimum à 19 °C relève une cible à 18 °C et laisse inchangée une cible à 20,5 °C. Pour limiter son action aux périodes de présence, ajouter une condition sur le mode de la maison.

Les créneaux suivent l’heure locale de Home Assistant. Pour couvrir la nuit, créer deux créneaux séparés à minuit. Choisir un profil pour propager ensuite les changements de sa température à tous les créneaux qui le référencent. Une température fixe reste indépendante. Consulter les [exemples de variantes et de règles](docs/plannings.md) pour gérer le télétravail, une absence ou un seuil d’humidité.

### Après la mise en service

Dans **Vue d’ensemble**, toucher la température ou l’humidité ouvre la fiche native Home Assistant du capteur qui fournit la mesure. Toucher la consigne ou la pastille bleue de la vanne ouvre la fiche du thermostat, en **Auto** comme en **Manuel**, sans modifier le réglage.

Dans **Réglages → Mesures**, choisir si besoin une sonde de température et une sonde d’humidité, puis valider et enregistrer. Laisser un champ vide pour détecter automatiquement le capteur de ce type sur l’appareil du thermostat. Cette détection exige un seul capteur correspondant. Les deux choix sont indépendants et ne changent aucune règle de chauffage.

Si le capteur est indisponible ou que la détection ne permet pas de trancher, la carte affiche la mesure du thermostat (`current_temperature` ou `current_humidity`) sans lien. Si aucune mesure n’est disponible, un tiret remplace la température et la ligne d’humidité disparaît.

En **Auto**, l’interrupteur est activé et la barre colorée représente les créneaux du jour. En **Manuel**, une icône de pause et la mention **Planning en pause** accompagnent une barre grise hachurée. Le repère indique toujours l’heure de Home Assistant, même en déplacement. L’horaire sous la barre correspond au prochain changement du planning.

Les boutons **−** et **+** règlent directement la consigne affichée sur la carte. En **Auto**, l’envoi d’une nouvelle consigne passe uniquement cette pièce en **Manuel**. Les profils et le planning restent inchangés. Les boutons suivent le pas et les limites de l’appareil et évitent la valeur de reprise à 5 °C. Plusieurs appuis rapides envoient une seule consigne. Revenir à la valeur de départ avant l’envoi conserve le mode en cours. Sans confirmation après 30 secondes, la carte affiche de nouveau la consigne relevée et signale le délai dépassé.

Si la consigne indiquée par le thermostat diffère de celle affichée en grand, une pastille bleue avec une horloge précise le réglage de la vanne, par exemple **Vanne à 18,5 °C**. Elle disparaît dès que les deux consignes concordent.

En **Auto**, l’icône de la pièce est verte au repos. Pendant la chauffe ou le préchauffage, un cercle orange entoure l’icône et une flamme accompagne la mention **En chauffe** sous le nom de la pièce. Si une pastille occupe cette ligne, la flamme apparaît sur l’icône. L’icône reste grise en **Manuel**, quand le pilotage global est arrêté ou quand le thermostat ne communique pas son activité.

Dans **Vue d’ensemble**, désactiver l’interrupteur **Auto** passe la pièce en **Manuel** et suspend le suivi, y compris les commandes liées aux fenêtres. La carte affiche alors la consigne relevée sur le thermostat. Réactiver l’interrupteur rétablit le suivi. Un changement de cible du planning, un changement de mode maison stable pendant une minute ou le retour du thermostat à 5 °C en mode chauffage peuvent aussi rétablir le suivi. La valeur de 5 °C est réservée à cette reprise. Si le mode maison revient à sa valeur initiale avant une minute, la pièce reste en Manuel. Pour suspendre les commandes dans toute la maison, désactiver **Pilotage global**. Le thermostat peut garder la consigne déjà reçue.

Climate Manager attend la fin du démarrage de Home Assistant, puis **60 secondes** avant d’envoyer des commandes automatiques. Le bandeau bleu de la **Vue d’ensemble** affiche le temps restant. Les réglages manuels restent disponibles. À la fin du décompte, chaque pièce est réévaluée avec les derniers états connus, par exemple celui de la prise du bureau. Modifier la configuration ou recharger l’intégration ne relance pas le décompte.

Climate Manager accepte immédiatement une première lecture « fermé ». Si une fenêtre s’ouvre, la tuile conserve la consigne et son origine pendant le délai réglé dans **Ouvertures**. Aucun ordre automatique ne part pendant cette vérification.

Sous le nom de la pièce, une pastille orange **Ouverte · 1:59** indique le temps restant avant la coupure. Après confirmation, elle affiche **Fenêtre ouverte** et le nom de l’ouvrant apparaît sous la consigne. À la fermeture, la pastille verte **Fermée · 1:59** décompte le temps avant la reprise. Elle disparaît à la fin de la vérification. Le survol de la pastille et le journal permettent d’identifier l’ouvrant. En cas d’écart de consigne, la pastille bleue de la vanne se déplace sur la ligne du profil.

Avec un délai de deux minutes, refermer la fenêtre après une minute annule immédiatement son décompte. Si elle reste ouverte deux minutes, le chauffage se coupe. La reprise attend alors que tous les ouvrants concernés soient fermés de manière stable. Chaque contact a son propre décompte. Une modification des réglages ne remet pas le délai à zéro.

Si un contact devient indisponible, la tuile signale le défaut et le pilotage est suspendu, sauf si une autre ouverture confirmée impose l’arrêt. Un contact déjà fermé qui revient fermé ne déclenche aucun nouveau délai. Si l’ouverture a été interrompue par une perte de signal, la fermeture doit être confirmée. Au retour du thermostat, sa propre stabilisation de 30 secondes reste indépendante des ouvrants. Pendant ce délai et celui du démarrage, une consigne provisoire ne provoque aucun passage automatique entre les modes Auto et Manuel. Un réglage explicite dans Home Assistant reste prioritaire.

Si la consigne tarde à changer, examiner le mode, le pilotage global, les contacts de fenêtre, l’origine de la cible et les erreurs affichées. Les contrôles de confirmation interviennent à 30, 90 et 120 secondes. Si une règle cesse de s’appliquer avant le retour du thermostat, Climate Manager reconnaît la réponse tardive pendant les 120 secondes suivant l’ordre initial et rétablit la consigne courante. Une action explicite dans Home Assistant garde la priorité. Une consigne confirmée indique que le thermostat a rapporté le réglage attendu. Seule la température mesurée permet d’observer le résultat dans la pièce.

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
| Consigne calculée | `sensor` | Cible en °C. Sans cible numérique, le capteur vaut `unknown`. |
| Profil actif | `sensor` | Clé stable du profil et nom dans l’attribut `profile_name`, `fixed` pour une valeur fixe ou `off` pour un arrêt sur ouverture. |
| Origine de la consigne | `sensor` | Origine de la décision et détails utilisés dans Analyse. |
| Planning actif | `sensor` | Nom de la semaine retenue. |
| Prochaine consigne | `sensor` | Cible du prochain créneau en °C, avec sa clé dans `next_profile` et son nom dans `next_profile_name`. |
| Prochain changement | `sensor` | Date et heure de la prochaine transition du planning. |
| Confirmation en attente | `binary_sensor` | Ordre en attente du retour du thermostat. |
| Chauffe insuffisante | `binary_sensor` | Hausse anormalement faible pendant une chauffe confirmée. L’attribut `reason` donne un indice sur la température de l’eau. |
| Défaut de pilotage | `binary_sensor` | Diagnostic dans l’attribut `error`. Les délais de stabilisation normaux ne déclenchent pas de défaut. |
| Suivi automatique | `switch` | Même commande Auto ou Manuel que dans la vue d’ensemble. |
| Profil forcé | `select` | Sélectionner un profil ou choisir **Auto** pour supprimer le forçage. |
| Température de chaque profil | `number` | Une entité par profil, de 10 à 25 °C par pas de 0,5 °C. La modification est enregistrée immédiatement. |
| Recalculer la consigne | `button` | Réévalue uniquement cette pièce. |

Le pilotage global et les profils forcés sont conservés au redémarrage. Le forçage reste en attente pendant une suspension globale ou une dérogation manuelle. Supprimer le profil ou changer le thermostat de la pièce efface son forçage. Les prochaines consignes décrivent le planning, avant les éventuelles dérogations.

### Comprendre une décision

Dans **Analyse**, comparer les périodes de chauffe des pièces sur les **6 dernières heures**, les **24 dernières heures** ou les **7 derniers jours**. L’orange indique la chauffe et le gris le repos. Les hachures signalent les périodes sans données. Le pourcentage exclut ces périodes. Si aucune durée n’est connue, un tiret remplace le total et le pourcentage.

Sélectionner la ligne d’une pièce, puis toucher la date pour ouvrir le calendrier de Home Assistant. Valider le jour choisi avec **OK**. Toucher une heure du graphique ou une entrée du journal pour retrouver le planning, la consigne de départ et les règles évaluées par priorité. Sur mobile, les flèches du journal passent d’une décision à l’autre. Déplier une règle pour voir quelles conditions ont réussi, échoué ou été ignorées. Un groupe ET, OU ou NON affiche le résultat global renvoyé par Home Assistant.

Le journal regroupe les décisions consécutives identiques. En manuel ou en pause, si la consigne disparaît puis revient dans les deux minutes, le journal masque le tiret temporaire. Un changement de valeur reste visible. Toucher le graphique permet de consulter les relevés d’origine, y compris pendant cette interruption.

Le graphique superpose la température mesurée et la consigne. En **Auto**, la courbe en pointillés suit la consigne calculée par Climate Manager. En **Manuel** ou quand le pilotage global est arrêté, elle suit la consigne relevée sur le thermostat. La température prévue par le planning reste indiquée dans le détail de la décision.

La zone orange sous la consigne et le cumul **Chauffe** correspondent aux périodes où le thermostat signale une chauffe ou un préchauffage (`hvac_action` à `heating` ou `preheating`). Quand la consigne est inconnue ou que sa courbe est masquée, une bande en bas du graphique indique ces périodes.

Les graphiques utilisent en priorité les capteurs choisis dans **Mesures** ou détectés sur le même appareil. Sans capteur dédié, la température provient du thermostat et l’humidité de l’unique sonde d’humidité liée aux conditions de la pièce ou de `current_humidity`. Les séries indisponibles sont masquées. Toucher une légende pour masquer ou retrouver une courbe.

L’historique suit le fuseau, les exclusions et la durée de conservation de Home Assistant. Pour retrouver les décisions, conserver dans **Recorder** le capteur **Origine de la consigne**, le thermostat et les sondes utiles, avec **Historique** activé. Si la définition des règles ou des variantes a changé, le panneau conserve les informations enregistrées sans leur appliquer les nouvelles conditions.

### Apprentissage thermique par pièce (1.1)

Climate Manager observe les hausses de consigne habituelles en Auto, même panneau fermé. Il ne lance aucune chauffe de test. Pour une cible de 19 °C, la vanne reçoit toujours 19 °C. La vanne et la chaudière conservent leur régulation.

1. Dans **Configuration → Apprentissage thermique**, choisir la **température extérieure**. Si une sonde mesure la température de l’eau au départ du circuit de chauffage, la sélectionner aussi. Une sonde du ballon d’eau chaude sanitaire ne convient pas. Sans ces mesures, la collecte continue avec les informations disponibles.
2. Dans **Pièces → Réglages → Mesures**, choisir de préférence une sonde d’ambiance représentative. Sans choix explicite, l’apprentissage utilise la température du thermostat. Si la sonde choisie devient indisponible, l’observation s’interrompt pour éviter de mélanger deux sources.
3. Dans **Analyse**, le compteur indique combien de pièces ont déjà eu au moins une prévision vérifiée. Survoler l’icône à côté du nom de la pièce, la toucher ou la sélectionner au clavier pour connaître l’état de l’apprentissage et la prochaine étape. Les périodes **6 h**, **24 h** et **7 j** concernent uniquement la chauffe.
4. Sélectionner une pièce. Dans **Apprentissage thermique**, **Montée en cours** affiche le gain et la vitesse provisoire dès que les seuils de mesure sont atteints. Quand la prévision est disponible, la pièce indique aussi l’heure d’arrivée à la consigne et le niveau de confiance. La vitesse de chauffe médiane exclut la montée en cours. L’écart de prévision est la médiane des écarts absolus entre la durée prévue au départ et la durée observée.
5. Ouvrir **Détails** pour consulter les observations et le motif de la dernière montée écartée. Pendant la chauffe, ouvrir **Circuit de chauffage** pour voir les mesures d’eau et l’activité des autres pièces. Les barres orange représentent les durées mesurées et les pointillés les estimations initiales. Le bouton **Réinitialiser** efface uniquement les observations de la pièce.

| État de l’apprentissage | Signification |
|---|---|
| En attente | Aucune mesure thermique enregistrée. |
| En cours | Le refroidissement ou l’inertie a déjà été mesuré, ou une première montée est en cours. Une première prévision vérifiée rend la pièce opérationnelle. |
| Cycles utiles · 3/5 | Trois chauffes ont fourni une durée exploitable. Chaque chauffe compte une seule fois, même si plusieurs paliers sont confirmés. Il faut au moins cinq cycles comparables pour la température demandée. |
| En pause | L’observation est interrompue avant la première prévision vérifiée. Les observations déjà enregistrées sont conservées. |
| Opérationnel | Climate Manager a pu comparer au moins une prévision de départ à la durée réelle. L’apprentissage continue. Une pause temporaire conserve cet état et de nouvelles conditions peuvent empêcher une estimation. |

| Indicateur | Interprétation |
|---|---|
| Montée | Une hausse de consigne confirmée démarre une observation s’il manque au moins 0,3 °C. Le délai de réaction correspond à la première hausse de 0,1 °C maintenue 3 minutes. La cible doit être atteinte pendant 5 minutes. Le temps indiqué s’arrête au début de cette période. La vitesse moyenne inclut le délai de réaction et exclut les montées de moins de 5 minutes. |
| Vitesse provisoire | Après au moins 15 minutes, dont 10 minutes de chauffe confirmées, il faut un gain d’au moins 0,5 °C. La vitesse est le gain divisé par la durée totale, pauses comprises. Par exemple, +2,2 °C en 1 h 10 donnent 1,89 °C/h. L’affichage en direct ne modifie ni l’historique ni les prévisions. |
| Montée partielle | Si la consigne baisse en Auto avant la validation de la cible, la vitesse est conservée si les trois seuils sont encore atteints. Ses paliers confirmés restent utilisables. Une interruption avant un palier ne compte pas comme un échec pour celui-ci. |
| Cible non atteinte en 4 h | La consigne manquée compte comme un échec. Si les trois seuils sont atteints, la vitesse contribue à la médiane et les paliers confirmés restent utilisables. La température retenue est la dernière connue à 4 h. Une cible atteinte à temps peut encore être confirmée pendant les 5 minutes suivantes. |
| Cibles atteintes | Le compteur compare les montées réussies à toutes les tentatives terminées, y compris les échecs à 4 h. Il exclut les montées partielles. |
| Confiance | Elle dépend du nombre de cycles comparables, du taux de réussite et de la dispersion de leurs durées. |
| Inertie | L’apprentissage mesure la hausse après arrêt et le délai jusqu’au pic, même lors du retour en Éco. Il mesure le dépassement uniquement si la consigne à l’arrêt correspond à celle de la chauffe. Il observe au plus 30 minutes. Il écarte les reprises de chauffe avant 10 minutes et les arrêts sans mesure intermédiaire au repos. |
| Refroidissement | Après 30 minutes au repos, la baisse est mesurée sur des périodes d’au moins une heure sans reprise de chauffe. Après cinq mesures avec au moins 5 °C d’écart intérieur–extérieur, la médiane pondérée des pertes par degré sert à estimer le refroidissement dans les conditions actuelles. À défaut, la pièce affiche la médiane historique. |

Une ouverture, une intervention manuelle, une nouvelle hausse de consigne, un ordre en erreur ou une interruption de mesure de plus de 45 minutes invalident le cycle en cours. Sans activité déclarée par le thermostat (`hvac_action`), la durée de montée reste mesurable. L’inertie et le refroidissement demandent un arrêt ou un repos explicite.

**Paliers de 0,5 °C.** Dans **Détails**, ouvrir **Paliers confirmés** pendant la chauffe ou dans une montée récente. Chaque durée part de la hausse de consigne et inclut les pauses. Pour un départ à 18,3 °C et une consigne à 22 °C, un passage à 19 °C après 15 minutes et à 20 °C après 40 minutes donne une durée de 40 minutes pour viser 20 °C dans des conditions comparables.

Les paliers intermédiaires commencent à au moins 0,3 °C au-dessus de la température de départ. Si la sonde saute un palier, son heure de passage est estimée par interpolation linéaire entre les deux relevés de température ambiante. Les mises à jour de la chaudière, des autres pièces et du minuteur ne déplacent pas ce passage. La confirmation demande 5 minutes à partir du premier relevé au palier ou au-dessus. Une baisse avant confirmation annule ce passage. Le premier passage confirmé est conservé. La consigne finale garde sa propre mesure. Si le planning baisse la consigne au moment où les 5 minutes sont confirmées, la montée compte comme complète.

**Prévision.** Chaque chauffe terminée fournit au plus une durée pour la température demandée, issue de sa consigne finale ou du palier correspondant. Une chauffe partielle peut donc aider à prévoir une température plus basse. Après 4 h, un palier manqué compte comme un échec pour cette température. Les anciens cycles conservent leurs mesures sans reconstitution des paliers.

Climate Manager retient jusqu’à 20 cycles proches et récents de la pièce. Pour la température demandée, les écarts initiaux peuvent différer de 0,5 °C côté pièce et de 0,75 °C côté vanne si une sonde d’ambiance distincte est configurée. Les températures extérieures et d’eau au départ doivent être proches à 5 °C et 10 °C près lorsqu’elles sont disponibles. La durée prévue est la médiane pondérée des passages confirmés. Le poids d’une observation est divisé par deux tous les 30 jours. Il en faut au moins cinq, avec au moins 80 % de réussite parmi les cycles retenus. L’erreur de prévision est comparée à celle de la durée habituelle, toutes conditions confondues.

**Eau de chauffage et autres pièces.** Du départ confirmé à la première atteinte durable de la cible, Climate Manager relève la température moyenne de l’eau, l’écart moyen entre l’eau et la pièce et le nombre moyen d’autres pièces signalant une chauffe. Les cinq minutes de confirmation sont exclues. Chaque valeur compte pour sa durée de validité. Une eau à 30 °C pendant 5 minutes puis à 45 °C pendant 10 minutes donne ainsi une moyenne de 40 °C. Une mesure indisponible est exclue du calcul correspondant.

Quand le thermostat signale son activité, seules les périodes de chauffe et de préchauffage comptent. Sans cette information, les moyennes couvrent toute la montée. Les deux types de mesures restent séparés pour la révision. Le nombre de pièces exclut la pièce étudiée et reste inconnu si aucune autre pièce ne fournit son activité.

**Révision après 15 minutes.** Au premier relevé d’ambiance entre 15 et 20 minutes, Climate Manager estime le gain à 15 minutes. Pour chaque cycle comparable, il ajuste uniquement le temps restant en proportion des degrés restant à gagner, avec une correction limitée à ±50 %. La durée affichée part toujours du début de la montée.

Quand le thermostat signale son activité, il faut au moins 10 minutes de chauffe sur les 15 premières minutes pour réviser la prévision. Si l’eau est mesurée, il faut au moins 10 minutes de mesures utilisables et un écart moyen eau–pièce comparable à 5 °C près. Sans mesure d’eau, la progression de la pièce reste exploitable. Le nombre moyen d’autres pièces en chauffe est comparé à une pièce près si l’activité est connue pendant au moins 10 minutes. Les seuils de cinq réussites et de 80 % de cibles atteintes restent applicables.

**Analyse** compare les erreurs absolues médianes au départ et après révision sur les mêmes montées réussies. Les anciens cycles restent utilisables au départ. La révision demande des cycles ayant enregistré le gain à 15 minutes.

**Chauffe insuffisante.** Pendant une chauffe continue confirmée, Climate Manager compare la progression au premier palier situé au moins 0,5 °C plus haut ou à la consigne. Il faut au moins cinq réussites comparables et une confiance moyenne ou élevée. Le contrôle attend au minimum 30 minutes et laisse au moins 10 minutes de marge après l’heure prévue. Si une nouvelle mesure confirme moins du tiers du gain attendu et qu’il manque encore au moins 0,5 °C, une alerte apparaît dans **Analyse** et sur le capteur binaire de la pièce. L’eau du circuit peut orienter la vérification. Cette alerte ne commande aucun appareil et ne prouve pas une panne. Elle disparaît à la reprise de la montée, à l’arrêt ou si l’observation est interrompue.

**Historique local.** Au premier démarrage avec des pièces déjà configurées, Climate Manager lit jusqu’à sept jours de données de Recorder si les décisions et les mesures sont disponibles. La collecte en direct fonctionne aussi sans Recorder. Les 120 dernières observations terminées de chaque type sont conservées par pièce, séparément des réglages et du journal de pilotage. Un redémarrage interrompt les cycles en cours. Changer de thermostat, de sonde d’ambiance ou de liste de contacts repart de zéro pour la pièce concernée. Changer la sonde d’eau interrompt uniquement les montées en cours. **Réinitialiser** efface uniquement son apprentissage, sans relire l’historique ni modifier les réglages.

### Baisse anticipée

Dans **Pièces → Pilotage**, **Baisse anticipée** est désactivée par défaut et indépendante de l’anticipation des hausses. Cette option avance uniquement la prochaine baisse du planning, de 30 minutes au maximum. La vanne reçoit directement la consigne du créneau suivant et conserve sa régulation.

Il faut au moins cinq arrêts mesurés, cinq mesures de refroidissement exploitables, une température extérieure disponible et une chauffe confirmée. Il doit manquer au plus 0,2 °C pour atteindre la consigne. Le calcul limite l’avance au délai médian du pic d’inertie et réserve une marge pour le refroidissement. La décision est réévaluée toutes les cinq minutes. Pendant une baisse anticipée, toute nouvelle mesure à plus de 0,2 °C sous la consigne initiale rétablit celle-ci sans attendre le prochain contrôle. Le mode Manuel, les règles, les ouvrants et les profils forcés restent prioritaires. Avec un mode maison configuré, la baisse est réservée au mode Présent.

### Anticipation de la chauffe (1.2)

Dans **Pièces**, ouvrir la pièce puis **Pilotage → Anticipation de la chauffe**. Activer **Anticipation intelligente**, régler l’avance maximale et enregistrer. L’option est désactivée par défaut. La limite vaut 2 h par défaut et se règle de 30 min à 4 h par demi-heure.

Avec l’option active, l’heure d’une hausse au planning devient l’heure de confort souhaitée. Si la pièce met habituellement 45 min à atteindre 21 °C dans les conditions actuelles, Climate Manager demande 21 °C à 6 h 15 pour un créneau à 7 h. Le planning conserve ses heures et la vanne sa régulation.

- Le calcul reprend les montées comparables de la pièce. Il faut au moins cinq cycles ayant atteint la température demandée et 80 % de réussite. Sans estimation fiable, la consigne change à l’heure habituelle. Si la pièce est déjà à température, aucune avance n’est nécessaire.
- Pendant la période d’anticipation, le départ est réévalué toutes les cinq minutes et à l’heure calculée. Une fois la consigne envoyée, la révision de la prévision après 15 minutes reste indicative. Une ouverture, une modification du planning, une règle, le Manuel ou un profil forcé restent prioritaires.
- Le mode **Nuit** de la maison suspend l’anticipation jusqu’à la sortie effective du mode. Un profil **Nuit** du planning permet d’anticiper la hausse suivante. Aucun réveil à renseigner.
- En **Absent**, avec un profil Vacances et une date de retour future, la pièce vise la consigne du planning actif à l’heure du retour. L’avance fixe dans **Pilotage → Retour de vacances** sert de repli si les observations manquent. Elle peut dépasser la limite de l’avance calculée. Les deux avances ne se cumulent pas.
- Dans **Analyse**, choisir une pièce et ouvrir **Détails** pour consulter le prochain départ et les six derniers envois anticipés. Le premier passage à la cible doit tenir cinq minutes. L’écart absolu médian porte sur les cibles atteintes. Le taux à ± 10 min compte aussi les échecs après quatre heures. Les interruptions sont exclues des deux calculs. La réinitialisation de la pièce efface aussi cet historique.

## Sauvegarde YAML

Les sauvegardes de la première bêta utilisent le format YAML version 3. Les fichiers de développement antérieurs ne sont pas importables.

Dans **Configuration → Configuration YAML**, cliquer sur **Exporter YAML** pour télécharger `climate-manager.yaml`. Ce fichier contient la dernière configuration enregistrée de la maison et de **tous les thermostats**. Il inclut les identifiants des entités, les profils, les plannings et leurs variantes, les règles, les contacts, les délais, l’anticipation de la chauffe et l’avance fixe du retour. Les brouillons, l’état du pilotage global, les profils forcés, les dérogations en cours, les mesures et le journal des commandes restent hors du fichier.

1. Enregistrer les modifications en cours ou recharger la page pour les abandonner. Exporter la configuration actuelle pour pouvoir la rétablir.
2. Choisir **Importer YAML** puis sélectionner un fichier `.yaml` ou `.yml` de Climate Manager. Vérifier les entités, les pièces retirées et les thermostats associés dans l’aperçu.
3. Cliquer sur **Charger le brouillon**. Vérifier les réglages dans les différents onglets. Recharger la page avant l’enregistrement permet encore d’abandonner l’import.
4. Arrêter les éventuels anciens automatismes, puis cliquer sur **Enregistrer** pour **remplacer toute la configuration**. Les pièces absentes du fichier seront retirées.

Le chargement du brouillon ne déclenche aucune commande. À l’enregistrement, les nouvelles pièces démarrent en Auto. Les pièces qui conservent leur identifiant et leur thermostat gardent leur mode de suivi.

## Périmètre de la V1

Consulter une décision passée ne rejoue aucune règle et n’envoie aucune commande.

Lorsque les deux options d’anticipation sont désactivées, le planning indique l’heure d’application d’une consigne. Pour des vacances, une avance fixe peut relancer le planning avant le retour. Par exemple, avec une date de retour à 18 h et une avance de 3 h, la pièce suit son planning à partir de 15 h. Si la maison est toujours en Absent à 18 h, la cible Absent reprend.

L’intégration s’utilise sans Signature Cards. Les cartes qui modifient encore les anciens assistants ne modifient pas le planning interne.

Les [jalons suivants](docs/cahier-des-charges.md#jalons-suivants) prévoient en **1.3** l’adaptation facultative de la température de confort dans la plage définie par chaque profil. Viendront ensuite la climatisation en **1.4**, la détection des anomalies de chauffage en **1.5** et la coordination du chaud et du froid en **2.0**.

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
