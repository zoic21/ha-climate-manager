# Climate Manager · Cahier des charges et jalons

## Objectif et limites

Une famille règle ses pièces depuis Home Assistant, sans automatisation de chauffage ni assistant Texte ou Planning à maintenir par pièce. Le composant local conserve les thermostats physiques et leur régulation. Il arbitre une consigne en degrés Celsius ou un arrêt. Chaque décision doit être explicable et réversible. L’intégration fonctionne sans Signature Cards et sans service distant supplémentaire.

La V1 gère les dérogations et dispose de son propre planning hebdomadaire. La première livraison ne modifie aucun autre dépôt ni aucune installation. Les futures cartes pourront utiliser la même API que le panneau. Le réglage automatique dans une plage, la prévision et les économies d’énergie restent à évaluer dans les versions suivantes.

## Parcours et critères de recette V1

### J1 · Installation et configuration

- Composant personnalisé installable manuellement ou via un dépôt HACS personnalisé. Une entrée unique configurée dans Home Assistant et un panneau administrateur en français.
- Paramètres communs facultatifs pour le mode maison et la date de retour. Une pièce possède un identifiant stable, un nom, un thermostat unique, des contacts et un délai d’ouverture (deux minutes par défaut).
- Stockage local et sauvegardes YAML versionnés séparément. Prévoir des migrations successives à partir de la première bêta. Refuser les références incohérentes, doublons et écritures concurrentes. Un redémarrage conserve le paramétrage et les dérogations. Un déchargement libère les écoutes et minuteries.

### J2 · Profils et planning interne

- Chaque zone utilise la stratégie chauffage en V1. Proposer Confort, Éco, Nuit, Absent et Vacances à la création. Tous les profils sont libres et identifiés par une clé stable. Associer un profil par situation, avec partage possible et vacances facultatives. Accepter des températures fixes et une avance vacances de 0 à 24 h. Chaque profil conserve une température de 10 à 25 °C par demi-degré et une tolérance nulle en V1.
- Semaines par pièce, heure locale HA, début inclus, fin exclue, sans chevauchement. Hors créneau, appliquer le profil associé sans créer de créneau. Gérer minuit et le changement de semaine. Présenter le prochain changement. Éditer, diviser, copier et supprimer les plages. Copier un jour ou une semaine entre pièces sans modifier la source.
- Un planning de base et des variantes conditionnelles prioritaires. Un profil désigne une consigne et non une température dupliquée. En V1, l’heure correspond au début d’application. Le calcul d’une heure de démarrage anticipée relève de la V1.2.

### J3 · Décisions et règles

- En Auto, une ouverture confirmée impose l’arrêt. À la fermeture stable, recalculer la consigne. Suspendre les commandes si une donnée indispensable manque. Préserver la priorité d’une autre ouverture déjà confirmée.
- Base selon le mode maison. Appliquer les associations Nuit et Absent de la pièce. L’association Vacances prend le relais en absence avec retour futur si elle est activée. Pendant l’avance, suivre le planning courant jusqu’au retour. En Présent, suivre la semaine active.
- Première règle applicable, dans l’ordre, avec remplacement ou minimum. Conditions sur états, attributs, seuils stricts, heures, jours et groupes ET, OU, NON. Une règle de minimum déjà atteint conserve l’origine initiale. Un capteur manquant ne doit pas déclencher une règle par erreur.
- Recette sur sept zones types, dont quatre ouvrants dans une pièce, un seuil de séchage partagé par deux pièces, une prise, le calendrier scolaire et une condition sur le profil du planning interne.

### J4 · Pilotage et dérogations

- Enregistrer le brouillon en un clic. Signaler dans la fiche de la pièce que le pilotage peut démarrer dès l’enregistrement. Le pilotage global suspend les commandes et les renvois dans toutes les pièces. Un profil forcé reste soumis au contrôle des ouvertures.
- Ne pas renvoyer une consigne conforme. Si une règle temporaire prend fin avant confirmation, reconnaître son éventuel retour tardif jusqu’à l’échéance initiale et rétablir la cible courante. Une action utilisateur explicite garde la priorité. Vérifier les capacités du thermostat. Mémoriser l’intention avant l’envoi. Contrôler à 30, 90 et 120 secondes, renvoyer au plus à 30 et 90 s, sans décaler le terme sur un retour intermédiaire. Signaler l’absence de confirmation. Réévaluation périodique à 30 minutes.
- Un réglage utilisateur suspend l’automatisme, y compris pendant une confirmation. Reprise explicite, à 5 °C en chauffage, à un changement effectif de plage ou après un changement de mode maison stable une minute. Modifier un profil, une règle ou la date de retour ne lève pas le Manuel. Conserver une reprise demandée pendant une indisponibilité.
- Traiter les événements et les échéances utiles, sans boucle rapide ni requête réseau périodique. Aucune commande après déchargement. Comparer les ordres dans les cas de réponse tardive, d’erreur et de redémarrage.

### J5 · Sauvegarde et interface

- Exporter les réglages communs et toutes les pièces dans un seul fichier YAML. Vérifier le document entier à l’import et signaler les pièces retirées. Charger un brouillon avant le remplacement explicite de la configuration.
- Panneau autonome avec vue d’ensemble, pièces, plannings, analyse des décisions et configuration. Colorer les consignes selon une échelle commune par stratégie. Renforcer le rouge quand la consigne de chauffage monte et le bleu quand la consigne de climatisation baisse en 1.4. Par pièce, exposer au minimum l’état, le profil ou la cible fixe, l’origine, la cible calculée, le mode et la confirmation. Exposer un appareil global et un appareil par pièce. Permettre Auto, Manuel, le forçage de profil, le réglage de chaque température et le recalcul.
- Publier un contrat d’API versionné pour la lecture et l’édition. L’adaptation du dépôt Signature Cards est une livraison distincte.

### J6 · Validation de la V1

Tests du moteur et de ses transitions, import représentatif, interface sur mobile et ordinateur, démarrage et arrêt sous HA si disponible, revue indépendante puis relecture finale. Documenter les tests exécutés et les limites. Avant déploiement général, valider une zone pilote avec son thermostat réel et son retour d’état. La publication stable est une décision distincte.

## Architecture de pilotage

Le planificateur sélectionne le créneau, le mode maison et la première règle applicable. Une ouverture confirmée reste prioritaire en Auto. La stratégie de la zone produit une décision qui distingue le profil, l’origine, la consigne de base, la correction et sa justification, puis la commande complète. Le contrôleur vérifie les capacités de l’appareil, journalise la commande et la compare au retour d’état. L’API et l’historique partagent la même décision.

## Jalons suivants

| Version | Livraison | Critère de passage |
|---|---|---|
| 1.1 | Vue d’ensemble pour les non-administrateurs et apprentissage thermique local par pièce. | Vérifier les droits et l’absence d’effet de l’apprentissage sur les commandes. Signaler les données insuffisantes, mesurer l’erreur sur des périodes ultérieures et permettre une réinitialisation par pièce. |
| 1.2 | Anticipation de la chauffe pour les créneaux et le retour de vacances à partir des durées apprises en 1.1. Les prévisions météo restent facultatives. | Comparer l’heure de confort prévue et l’heure réellement atteinte, limiter l’avance et conserver le mode à heure fixe. |
| 1.3 | Adaptation facultative de la cible de confort dans la plage autorisée par chaque profil, à partir de l’apprentissage de la 1.1. | Respecter la tolérance, les règles et le pas de l’appareil. Retrouver le comportement de la 1.0 si la tolérance est nulle ou les données insuffisantes. |
| 1.4 | Climatisation par zone avec le mode `cool` et les réglages facultatifs de ventilation et d’oscillation par profil. | Tester les seuils inversés, la cible Arrêt, les équipements aux capacités limitées et la reprise après ouverture. |
| 1.5 | Détection des anomalies de chauffage par zone à partir de la demande, de la réponse thermique observée et de l’apprentissage de la 1.1. | Détecter un défaut persistant sans fausse alerte lors des ouvertures, des changements de consigne, des arrêts volontaires ou des données insuffisantes. Exposer un diagnostic exploitable dans Home Assistant et vérifier son retour à la normale. |
| 2.0 | Coordination du chauffage et de la climatisation entre zones et analyse de la consommation | Éviter les demandes simultanées de chaud et de froid pour un même espace. Comparer confort, cycles et énergie mesurée à météo comparable, permettre la désactivation par zone. |

Les exceptions datées et le raccordement des cartes seront évalués séparément de la reprise du planning hebdomadaire. Aucune version ne doit contourner les protections des équipements.

### 1.1 · Accès à la vue d’ensemble

- Ouvrir le panneau aux utilisateurs non administrateurs, sans onglets ni boutons **Planning** ou **Réglages**. Conserver les mesures et la frise du jour. Appliquer les droits Home Assistant pour afficher les pièces et autoriser **Auto / Manuel** et **− / +**.
- Vérifier les liens directs, l’absence de pièces, les comptes en lecture seule et les données transmises en temps réel. Réserver la configuration complète et les opérations YAML aux administrateurs.

### 1.1 · Apprentissage thermique par pièce

L’apprentissage observe les cycles habituels, même lorsque le panneau est fermé. Il ne lance aucune chauffe de test et ne change ni les consignes, ni les horaires, ni la gestion des ouvertures. La vanne et la chaudière conservent leur régulation native.

**Mesures et contexte**

- Utiliser une source de température stable par pièce. Privilégier la sonde d’ambiance choisie dans **Mesures**. À défaut, utiliser la mesure du thermostat et préciser son origine. Si la sonde choisie devient indisponible, interrompre l’observation en cours. Séparer les séries si la sonde ou le thermostat change.
- Conserver séparément la cible demandée, la consigne confirmée, la température vue par la vanne et celle de la pièce. L’écart vu par la vanne peut influencer la demande adressée à la chaudière. Lorsque les données existent, relever aussi la température extérieure et l’activité de chauffe signalée par les autres pièces.
- Distinguer le mode `heat` de l’activité déclarée par `hvac_action`. Une activité inconnue reste inconnue. On peut encore mesurer le délai entre une consigne confirmée et l’atteinte du confort, mais on ne peut pas situer précisément l’arrêt de la chauffe.

**Indicateurs à présenter dans Analyse**

| Indicateur | Mesure proposée |
|---|---|
| Montée en température | Après confirmation d’une hausse de consigne, mesurer le délai avant la première hausse durable, la vitesse de montée en °C/h et le temps pour atteindre durablement la cible. Compter aussi les épisodes complets où elle reste hors d’atteinte. |
| Refroidissement | Mesurer la baisse en °C/h au repos, après dissipation de la chaleur résiduelle. Comparer les périodes selon l’écart entre intérieur et extérieur quand il est connu. |
| Inertie | Après la fin de chauffe signalée, mesurer la hausse résiduelle et le temps jusqu’au pic avant toute nouvelle sollicitation. Distinguer la hausse après arrêt du dépassement de la cible. |

**Fiabilité et validation**

- Écarter les périodes perturbées par une ouverture, une intervention manuelle, une commande non confirmée ou un trou de mesure. Un changement de cible interrompt l’épisode précédent. Distinguer les épisodes interrompus des échecs à atteindre la cible.
- Comparer les épisodes de la même pièce dans des conditions proches, notamment les écarts initiaux à la cible côté pièce et côté vanne, ainsi que la température extérieure. Afficher la proportion de cibles atteintes, la durée médiane des réussites et la confiance fondée sur la dispersion des cycles comparables. Signaler les situations trop peu observées pour donner une estimation.
- Évaluer chaque estimation sur des épisodes plus récents que ceux utilisés pour la calculer. Comparer l’erreur absolue en minutes à celle d’une estimation simple fondée sur la durée médiane de la pièce. Conserver les résultats localement après redémarrage et proposer une remise à zéro par pièce.
- À événements identiques, vérifier que les commandes envoyées restent identiques avec ou sans apprentissage, y compris si l’historique est absent.

### 1.2 · Anticipation de la chauffe

- Conserver par défaut l’application de la consigne à l’heure du créneau. Avec l’anticipation activée, cette heure devient l’heure de confort souhaitée. Pour atteindre 21 °C à 7 h avec une montée estimée à 45 minutes, demander 21 °C à 6 h 15.
- Pour les hausses, anticiper la mise en chauffe sur demande. Estimer la durée par pièce à partir des montées comparables de la 1.1 et limiter l’avance. Si l’estimation manque de fiabilité, conserver l’horaire du planning. Pour le retour de vacances, garder l’avance fixe comme solution de repli, sans la cumuler avec l’avance calculée.
- Proposer séparément une baisse anticipée facultative de 30 minutes maximum, limitée à la consigne suivante du planning, si les observations d’inertie et de refroidissement permettent de maintenir le confort.
- Respecter les ouvertures, les dérogations, le mode maison et les règles. Réévaluer le départ si le planning actif ou la date de retour change. Conserver la consigne du créneau et laisser le thermostat réguler la chauffe.
- Tant que le mode maison **Nuit** est actif, suspendre toute anticipation. Recalculer la consigne à la sortie effective de ce mode, sans demander d’heure de réveil. Un simple profil **Nuit** dans le planning laisse possible l’anticipation du créneau suivant.
- Dans **Analyse**, indiquer l’heure visée, la durée estimée, l’heure d’envoi de la consigne et l’heure à laquelle la pièce a atteint la cible. Mesurer l’avance ou le retard et distinguer les montées interrompues des cibles non atteintes.

### 1.3 · Adaptation de la température de confort

- Autoriser une tolérance par profil, nulle par défaut. Utiliser les observations de la 1.1 et, selon les données disponibles, la température extérieure, la tendance intérieure, l’ensoleillement, l’orientation, les volets et l’humidité. Vérifier que les apports solaires ne sont pas comptés deux fois.
- Lisser les corrections, respecter les minimums des règles, les limites et le pas de l’appareil. Conserver la cible habituelle si les observations sont insuffisantes. Expliquer chaque adaptation dans **Analyse** avec la cible initiale, la correction et sa justification.
- Envoyer la température de confort réellement souhaitée. Pour une cible de 19 °C, transmettre 19 °C. Ne pas amplifier artificiellement l’écart vu par la vanne ni piloter ses cycles par hystérésis. L’anticipation des horaires relève de la 1.2.

### 1.4 · Climatisation

- En mode `cool`, traiter la régulation par seuils comme une option propre à la climatisation. Démarrer au seuil haut et arrêter au seuil bas. Pour une cible de 26 °C, une hystérésis de 0,5 °C et un décalage de −1 °C, démarrer à 26,5 °C, envoyer 25 °C au climatiseur et arrêter à 25,5 °C.
- Par profil, laisser la ventilation et l’oscillation inchangées ou choisir une valeur fixe parmi celles que l’appareil accepte. Envoyer uniquement les changements nécessaires.
- Réutiliser les plannings, les modes maison, les ouvertures temporisées et les dérogations. Permettre la cible **Arrêt** dans les profils et les règles. Utiliser les conditions Home Assistant existantes pour la canicule, la température extérieure ou le surplus solaire.
- Vérifier le comportement d’une zone couvrant plusieurs pièces, notamment la réévaluation après fermeture d’une fenêtre la nuit. Distinguer une commande infrarouge supposée reçue d’une activité mesurée.

### 1.5 · Détection des anomalies de chauffage

- Détecter une température durablement inférieure à la cible malgré une demande de chauffe, notamment si la température stagne, diminue ou progresse nettement moins vite que prévu. Réutiliser les vitesses de chauffe, le refroidissement et l’inertie observés en 1.1 lorsque les données sont suffisantes.
- Distinguer une commande non confirmée (diagnostic existant), une chauffe demandée mais non observée lorsque l’appareil expose son activité, et une réponse thermique insuffisante malgré la chauffe. Ne pas déduire une panne matérielle certaine à partir de la seule évolution de la température.
- Prévoir une durée de confirmation, des seuils configurables par zone et une hystérésis pour le retour à la normale. Suspendre l’évaluation si la chauffe n’est pas demandée, pendant une ouverture, après un changement de cible ou si les mesures nécessaires sont indisponibles. Signaler les données insuffisantes sans générer d’alerte de panne.
- Exposer l’anomalie par zone sous forme d’entité binaire Home Assistant et dans l’analyse de Climate Manager, avec la raison et les éléments observés. Permettre l’exploitation par Alert Manager ou les automatisations Home Assistant, sans modifier automatiquement la consigne ni forcer la chauffe.
- Valider les cas de chauffe normale, de chauffe anormalement lente, de radiateur ou chaudière qui ne chauffe plus, d’indisponibilité des mesures, de transition volontaire et de résolution spontanée.
