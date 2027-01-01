# Climate Manager · Cahier des charges et jalons

## Objectif et limites

Une famille règle ses pièces depuis Home Assistant, sans automatisation de chauffage ni assistant Texte ou Planning à maintenir par pièce. Le composant local conserve les thermostats physiques et leur régulation. Il arbitre une consigne en degrés Celsius ou un arrêt. Chaque décision doit être explicable et réversible. L’intégration fonctionne sans Signature Cards et sans service distant supplémentaire.

La V1 gère les dérogations et dispose de son propre planning hebdomadaire. La première livraison ne modifie aucun autre dépôt ni aucune installation. Les futures cartes pourront utiliser la même API que le panneau. Le réglage automatique dans une plage, la prévision et les économies d’énergie restent à évaluer dans les versions suivantes.

## Parcours et critères de recette V1

### J1 · Installation et configuration

- Composant personnalisé installable manuellement ou via un dépôt HACS personnalisé. Une entrée unique configurée dans Home Assistant et un panneau administrateur en français.
- Règles communes facultatives avec conditions Home Assistant et cibles par pièce. Une pièce possède un identifiant stable, un nom, un thermostat unique, des contacts et un délai d’ouverture (deux minutes par défaut).
- Stockage local et sauvegardes YAML versionnés séparément. Convertir les stockages v5 à v8 au redémarrage et accepter les exports YAML v4 à v7. Refuser les références incohérentes, doublons et écritures concurrentes. Un redémarrage conserve le paramétrage et les dérogations. Un déchargement libère les écoutes et minuteries.

### J2 · Profils et planning interne

- Chaque zone utilise la stratégie chauffage en V1. Proposer Confort et Éco à la création. Tous les profils sont libres et identifiés par une clé stable. Conserver au moins un profil par pièce. Accepter des températures fixes. Chaque profil conserve une température de 10 à 25 °C par demi-degré et une tolérance nulle en V1.
- Semaines par pièce, heure locale HA, début inclus, fin exclue, sans chevauchement. Sur une plage libre, laisser la vanne en l’état sans règle applicable ni forçage, sous réserve de la protection des ouvrants. Gérer minuit et le changement de semaine. Présenter le prochain changement. Éditer, diviser, copier et supprimer les plages. Copier un jour ou une semaine entre pièces sans modifier la source.
- Un planning de base et des variantes conditionnelles prioritaires. Un profil désigne une consigne et non une température dupliquée. En V1, l’heure correspond au début d’application. Le calcul d’une heure de démarrage anticipée relève de la V1.2.

### J3 · Décisions et règles

- En Auto, une ouverture confirmée impose l’arrêt. À la fermeture stable, recalculer la consigne. Suspendre les commandes si une donnée indispensable manque. Préserver la priorité d’une autre ouverture déjà confirmée.
- Partir du planning actif, appliquer la première règle commune qui cible la pièce puis la première règle locale applicable. Une règle commune active suspend l’anticipation du planning.
- Afficher l’interrupteur de chaque règle en fin de ligne et appliquer son état à l’enregistrement. Ignorer les règles désactivées sans perdre leur ordre ni leurs réglages. Afficher la durée minimale directement dans chaque règle. Appliquer la règle immédiatement et compter la durée depuis son activation. Conserver le choix du comportement en cas de donnée manquante.
- La première règle applicable dans chaque liste peut imposer une consigne ou un minimum. Réordonner les règles communes et locales par glisser-déposer ou au clavier. Conditions sur états, attributs, seuils stricts, heures, jours et groupes ET, OU, NON. Une règle de minimum déjà atteint conserve l’origine initiale. Un capteur manquant ne doit pas déclencher une règle par erreur.
- Recette sur sept zones types, dont quatre ouvrants dans une pièce, un seuil de séchage partagé par deux pièces, une prise, le calendrier scolaire et une condition sur le profil du planning interne.

### J4 · Pilotage et dérogations

- Enregistrer le brouillon en un clic. Signaler dans la fiche de la pièce que le pilotage peut démarrer dès l’enregistrement. Le pilotage global suspend les commandes et les renvois dans toutes les pièces. Un profil forcé reste soumis au contrôle des ouvertures.
- Ne pas renvoyer une consigne conforme. Espacer les envois automatiques aux différentes vannes par un délai aléatoire de 1 à 2 secondes. Réévaluer la pièce avant chaque envoi. Une action utilisateur explicite garde la priorité. Vérifier les capacités du thermostat et mémoriser l’intention avant l’envoi.
- Relancer à 30 s et 90 s puis signaler l’absence de confirmation à 120 s. Maintenir le défaut et relancer à 3, 5 et 10 min après le premier envoi, puis toutes les 15 min. Ne pas rattraper en rafale les tentatives manquées. Conserver la dernière relance au redémarrage. Si une règle prend fin, reconnaître les réponses tardives pendant 120 s après l’ordre initial ou une relance postérieure à l’alerte et rétablir la cible courante. Maintenir la réévaluation périodique à 30 minutes.
- Un réglage utilisateur suspend l’automatisme, y compris pendant une confirmation. Par pièce, maintenir la dérogation jusqu’au prochain changement de température automatique (par défaut), pendant un nombre de minutes ou jusqu’à la reprise explicite. Appliquer le même critère au planning et aux deux types de règles. Ignorer les changements de profil à température identique. Un nouveau réglage relance la durée, un redémarrage conserve l’échéance. Afficher le décompte sur la tuile. Conserver la reprise explicite par Auto ou 5 °C en chauffage et traiter les indisponibilités.
- Traiter les événements et les échéances utiles, sans boucle rapide ni requête réseau périodique. Aucune commande après déchargement. Comparer les ordres dans les cas de réponse tardive, d’erreur et de redémarrage.

### J5 · Sauvegarde et interface

- Exporter les réglages communs et toutes les pièces dans un seul fichier YAML. Vérifier le document entier à l’import et signaler les pièces retirées. Charger un brouillon avant le remplacement explicite de la configuration.
- Panneau autonome avec vue d’ensemble, pièces, plannings, analyse des décisions et configuration. Colorer les consignes selon une échelle commune par stratégie. Renforcer le rouge quand la consigne de chauffage monte et le bleu quand la consigne de climatisation baisse en 1.4. Par pièce, exposer au minimum l’état, le profil ou la cible fixe, l’origine, la cible calculée, le mode et la confirmation. Exposer un appareil global et un appareil par pièce. Permettre Auto, Manuel, le forçage de profil, le réglage de chaque température et le recalcul.
- Comme dans Alert Manager, afficher un trait le long du bord gauche des volets latéraux au survol, au focus clavier et pendant le glissement. Suivre le pointeur sans délai. Ajuster la largeur par pas de 16 px avec les flèches et rétablir les 560 px par double-clic, dans la limite de la place disponible. Conserver le volet inférieur de Home Assistant sur mobile.
- Publier un contrat d’API versionné pour la lecture et l’édition. L’adaptation du dépôt Signature Cards est une livraison distincte.

### J6 · Validation de la V1

Tests du moteur et de ses transitions, import représentatif, interface sur mobile et ordinateur, démarrage et arrêt sous HA si disponible, revue indépendante puis relecture finale. Documenter les tests exécutés et les limites. Avant déploiement général, valider une zone pilote avec son thermostat réel et son retour d’état. La publication stable est une décision distincte.

## Architecture de pilotage

Le planificateur sélectionne le créneau, puis les règles communes et locales applicables. Une ouverture confirmée reste prioritaire en Auto. La stratégie de la zone produit une décision qui distingue le profil, l’origine, la consigne de base, la correction et sa justification, puis la commande complète. Le contrôleur vérifie les capacités de l’appareil, journalise la commande et la compare au retour d’état. L’API et l’historique partagent la même décision.

## Jalons suivants

| Version | Livraison | Critère de passage |
|---|---|---|
| 1.1 | Vue d’ensemble pour les non-administrateurs et apprentissage thermique local par pièce. | Vérifier les droits et l’absence d’effet de l’apprentissage sur les commandes. Signaler les données insuffisantes, mesurer l’erreur sur des périodes ultérieures et permettre une réinitialisation par pièce. |
| 1.2 | Anticipation de la chauffe pour les créneaux du planning à partir des durées apprises en 1.1. Les prévisions météo restent facultatives. | Comparer l’heure de confort prévue et l’heure réellement atteinte, limiter l’avance et conserver le mode à heure fixe. |
| 1.3 | Règles communes et profils libres. | Conserver les profils, les créneaux et les règles des versions 1.3.0-dev.2 à 1.3.0-dev.8 au redémarrage. Vérifier les priorités, la reprise Auto et la conversion des dates en conditions natives. |
| 1.4 | Climatisation par zone avec le mode `cool` et les réglages facultatifs de ventilation et d’oscillation par profil. | Tester les seuils inversés, la cible Arrêt, les équipements aux capacités limitées et la reprise après ouverture. |
| 1.5 | Détection des anomalies de chauffage par zone à partir de la demande, de la réponse thermique observée et de l’apprentissage de la 1.1. | Détecter un défaut persistant sans fausse alerte lors des ouvertures, des changements de consigne, des arrêts volontaires ou des données insuffisantes. Exposer un diagnostic exploitable dans Home Assistant et vérifier son retour à la normale. |
| 2.0 | Coordination du chauffage et de la climatisation entre zones et analyse de la consommation | Éviter les demandes simultanées de chaud et de froid pour un même espace. Comparer confort, cycles et énergie mesurée à météo comparable, permettre la désactivation par zone. |

Les exceptions datées et le raccordement des cartes seront évalués séparément de la reprise du planning hebdomadaire. Aucune version ne doit contourner les protections des équipements.

### 1.1 · Accès à la vue d’ensemble

- Ouvrir le panneau aux utilisateurs non administrateurs, sans onglets ni boutons **Planning** ou **Réglages**. Conserver les mesures et la frise du jour. Appliquer les droits Home Assistant pour afficher les pièces et autoriser **Auto / Manuel** et **− / +**.
- Vérifier les liens directs, l’absence de pièces, les comptes en lecture seule et les données transmises en temps réel. Réserver la configuration complète et les opérations YAML aux administrateurs.

### 1.1 · Apprentissage thermique par pièce

L’apprentissage observe les cycles habituels, même panneau fermé. Il ne lance aucune chauffe de test. Les observations restent locales à chaque pièce.

- En Auto, utiliser une mesure d’ambiance récente, la consigne confirmée et l’activité du thermostat. Suspendre l’observation en cas d’ouverture, d’intervention manuelle, de défaut ou de données manquantes.
- Mesurer la chauffe à consigne fixe ou relevée dès une hausse de 0,5 °C ou après 15 minutes de chauffe continue, y compris les plateaux et pertes. Répartir temps et gain par écart consigne–pièce de 0,5 °C. Compter une observation par cycle indépendant et par tranche, sans attendre la cible.
- Exclure le maintien près de la consigne dès 30 minutes de chauffe à consigne fixe avec un écart de 0,2 °C au plus et une amplitude maximale de 0,1 °C. Conserver la montée précédente et compter un seul cycle si la chauffe continue.
- Mesurer le pic après arrêt pendant 30 minutes puis le refroidissement sur au moins une heure. Regrouper les pertes par tranche de 5 °C d’écart intérieur–extérieur si la sonde extérieure est configurée. Écarter les hausses au repos.
- Donner davantage de poids aux mesures récentes, avec une demi-vie de 30 jours. Conserver 120 entrées au maximum par série et permettre la remise à zéro par pièce.
- Dans **Analyse**, afficher la progression, les vitesses observées par tranche et les effectifs. Garder le motif de suspension visible même si les sections sont repliées. Valider l’apprentissage après cinq montées indépendantes et une vitesse médiane positive. Recalculer l’arrivée à chaque relevé et signaler une chauffe anormalement lente si la référence est fiable.

### 1.2 · Anticipation de la chauffe

- Conserver par défaut l’application de la consigne à l’heure du créneau. Avec l’anticipation activée, cette heure devient l’heure de confort souhaitée. Pour atteindre 21 °C à 7 h avec une montée estimée à 45 minutes, demander 21 °C à 6 h 15.
- Estimer par pièce la puissance de chauffe, les pertes vers l’extérieur, la variation de puissance avec le froid et l’inertie à la mise en chauffe et à l’arrêt. Relire jusqu’à 14 jours de mesures lors de la mise à jour.
- Pour les hausses, simuler le maintien de la consigne actuelle puis la chauffe vers la suivante. Corriger les écarts de durée répétés et limiter l’avance. Si l’estimation manque de fiabilité, conserver l’horaire du planning.
- Proposer séparément une baisse anticipée facultative de 30 minutes maximum, limitée à la consigne suivante du planning, si les observations d’inertie et de refroidissement permettent de maintenir le confort.
- Respecter les ouvertures, les dérogations et les règles. Réévaluer le départ si le planning actif change. Conserver la consigne du créneau et laisser le thermostat réguler la chauffe.
- Une règle commune active suspend les anticipations du planning. Un profil de planning nommé Nuit n’a aucun effet particulier.
- Dans **Analyse**, indiquer l’heure visée, la durée estimée, l’heure d’envoi de la consigne et l’heure à laquelle la pièce a atteint la cible. Mesurer l’avance ou le retard et distinguer les montées interrompues des cibles non atteintes.

### Piste à planifier · Adaptation de la température de confort

- Proposer une plage de confort facultative par profil, par exemple de 20 à 21 °C. Étudier l’humidité relative de la pièce pour choisir une cible dans cette plage selon le ressenti. Conserver la consigne habituelle en l’absence de mesure exploitable.
- Tenir compte, selon les données disponibles, de la température extérieure, de la tendance intérieure, de l’ensoleillement, de l’orientation et des volets. Vérifier que les apports solaires ne sont pas comptés deux fois.
- Lisser les corrections, respecter les minimums des règles, les limites et le pas de l’appareil. Conserver la cible habituelle si les observations sont insuffisantes. Expliquer chaque adaptation dans **Analyse** avec la cible initiale, la correction et sa justification.
- Envoyer la température de confort réellement souhaitée. Pour une cible de 19 °C, transmettre 19 °C. Ne pas amplifier artificiellement l’écart vu par la vanne ni piloter ses cycles par hystérésis. L’anticipation des horaires relève de la 1.2.

### 1.4 · Climatisation

- En mode `cool`, traiter la régulation par seuils comme une option propre à la climatisation. Démarrer au seuil haut et arrêter au seuil bas. Pour une cible de 26 °C, une hystérésis de 0,5 °C et un décalage de −1 °C, démarrer à 26,5 °C, envoyer 25 °C au climatiseur et arrêter à 25,5 °C.
- Par profil, laisser la ventilation et l’oscillation inchangées ou choisir une valeur fixe parmi celles que l’appareil accepte. Envoyer uniquement les changements nécessaires.
- Réutiliser les plannings, les règles communes, les ouvertures temporisées et les dérogations. Permettre la cible **Arrêt** dans les profils et les règles. Utiliser les conditions Home Assistant existantes pour la canicule, la température extérieure ou le surplus solaire.
- Vérifier le comportement d’une zone couvrant plusieurs pièces, notamment la réévaluation après fermeture d’une fenêtre la nuit. Distinguer une commande infrarouge supposée reçue d’une activité mesurée.

### 1.5 · Détection des anomalies de chauffage

- Détecter une température durablement inférieure à la cible malgré une demande de chauffe, notamment si la température stagne, diminue ou progresse nettement moins vite que prévu. Réutiliser les vitesses de chauffe, le refroidissement et l’inertie observés en 1.1 lorsque les données sont suffisantes.
- Distinguer une commande non confirmée (diagnostic existant), une chauffe demandée mais non observée lorsque l’appareil expose son activité, et une réponse thermique insuffisante malgré la chauffe. Ne pas déduire une panne matérielle certaine à partir de la seule évolution de la température.
- Prévoir une durée de confirmation, des seuils configurables par zone et une hystérésis pour le retour à la normale. Suspendre l’évaluation si la chauffe n’est pas demandée, pendant une ouverture, après un changement de cible ou si les mesures nécessaires sont indisponibles. Signaler les données insuffisantes sans générer d’alerte de panne.
- Exposer l’anomalie par zone sous forme d’entité binaire Home Assistant et dans l’analyse de Climate Manager, avec la raison et les éléments observés. Permettre l’exploitation par Alert Manager ou les automatisations Home Assistant, sans modifier automatiquement la consigne ni forcer la chauffe.
- Valider les cas de chauffe normale, de chauffe anormalement lente, de radiateur ou chaudière qui ne chauffe plus, d’indisponibilité des mesures, de transition volontaire et de résolution spontanée.
