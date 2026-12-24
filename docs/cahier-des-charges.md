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

- Chaque zone utilise la stratégie chauffage en V1. Profils Confort, Éco, Nuit, Absent et Vacances facultatif. Accepter des profils personnalisés, des températures fixes et une avance vacances de 0 à 24 h. Chaque profil conserve une température de 10 à 25 °C par demi-degré et une tolérance nulle en V1.
- Semaines par pièce, heure locale HA, début inclus, fin exclue, sans chevauchement. Hors créneau, appliquer Éco. Gérer minuit et le changement de semaine. Présenter le prochain changement. Éditer, diviser, copier et supprimer les plages. Copier un jour ou une semaine entre pièces sans modifier la source.
- Un planning de base et des variantes conditionnelles prioritaires. Un profil désigne une consigne et non une température dupliquée. En V1, l’heure correspond au début d’application. Le calcul d’une heure de démarrage anticipée relève de la V1.3.

### J3 · Décisions et règles

- En Auto, une ouverture confirmée impose l’arrêt. À la fermeture stable, recalculer la consigne. Suspendre les commandes si une donnée indispensable manque. Préserver la priorité d’une autre ouverture déjà confirmée.
- Base selon le mode maison. Nuit suit Nuit. Absent suit Absent ou Vacances si activé avec retour futur. Pendant l’avance, suivre le planning courant jusqu’au retour. En Présent, suivre la semaine active.
- Première règle applicable, dans l’ordre, avec remplacement ou minimum. Conditions sur états, attributs, seuils stricts, heures, jours et groupes ET, OU, NON. Une règle de minimum déjà atteint conserve l’origine initiale. Un capteur manquant ne doit pas déclencher une règle par erreur.
- Recette sur sept zones types, dont quatre ouvrants dans une pièce, un seuil de séchage partagé par deux pièces, une prise, le calendrier scolaire et une condition sur le profil du planning interne.

### J4 · Pilotage et dérogations

- Confirmer l’enregistrement avant le premier pilotage. Le pilotage global suspend les commandes et les renvois dans toutes les pièces. Un profil forcé reste soumis au contrôle des ouvertures.
- Ne pas renvoyer une consigne conforme. Si une règle temporaire prend fin avant confirmation, reconnaître son éventuel retour tardif jusqu’à l’échéance initiale et rétablir la cible courante. Une action utilisateur explicite garde la priorité. Vérifier les capacités du thermostat. Mémoriser l’intention avant l’envoi. Contrôler à 30, 90 et 120 secondes, renvoyer au plus à 30 et 90 s, sans décaler le terme sur un retour intermédiaire. Signaler l’absence de confirmation. Réévaluation périodique à 30 minutes.
- Un réglage utilisateur suspend l’automatisme, y compris pendant une confirmation. Reprise explicite, à 5 °C en chauffage, à un changement effectif de plage ou après un changement de mode maison stable une minute. Modifier un profil, une règle ou la date de retour ne lève pas le Manuel. Conserver une reprise demandée pendant une indisponibilité.
- Traiter les événements et les échéances utiles, sans boucle rapide ni requête réseau périodique. Aucune commande après déchargement. Comparer les ordres dans les cas de réponse tardive, d’erreur et de redémarrage.

### J5 · Sauvegarde et interface

- Exporter les réglages communs et toutes les pièces dans un seul fichier YAML. Vérifier le document entier à l’import et signaler les pièces retirées. Charger un brouillon avant le remplacement explicite de la configuration.
- Panneau autonome avec vue d’ensemble, pièces, plannings, analyse des décisions et configuration. Par pièce, exposer au minimum l’état, le profil ou la cible fixe, l’origine, la cible calculée, le mode et la confirmation. Exposer un appareil global et un appareil par pièce. Permettre Auto, Manuel, le forçage de profil, le réglage de chaque température et le recalcul.
- Publier un contrat d’API versionné pour la lecture et l’édition. L’adaptation du dépôt Signature Cards est une livraison distincte.

### J6 · Validation de la V1

Tests du moteur et de ses transitions, import représentatif, interface sur mobile et ordinateur, démarrage et arrêt sous HA si disponible, revue indépendante puis relecture finale. Documenter les tests exécutés et les limites. Avant déploiement général, valider une zone pilote avec son thermostat réel et son retour d’état. La publication stable est une décision distincte.

## Architecture de pilotage

Le planificateur sélectionne le créneau, le mode maison et la première règle applicable. Une ouverture confirmée reste prioritaire en Auto. La stratégie de la zone produit une décision qui distingue le profil, l’origine, la consigne de base, la correction et sa justification, puis la commande complète. Le contrôleur vérifie les capacités de l’appareil, journalise la commande et la compare au retour d’état. L’API et l’historique partagent la même décision.

## Jalons suivants

| Version | Livraison | Critère de passage |
|---|---|---|
| 1.1 | Plage par profil et correction bornée selon extérieur, soleil, orientation, volets, tendance et humidité | Tolérance nulle identique à la V1. Pas de cumul injustifié des effets solaires. Repli, lissage et pas matériel vérifiés par des tests. |
| 1.2 | Apprentissage local des vitesses de chauffe, pertes et inertie par pièce | Données insuffisantes signalées, apprentissage réinitialisable, erreurs comparées sur des périodes distinctes. |
| 1.3 | Heure de confort et anticipation du retour, prévisions facultatives | Comparer heure attendue et heure atteinte, borner l’avance et conserver le mode à heure fixe. |
| 1.4 | Climatisation par zone. Sonde d’ambiance indépendante, seuils de démarrage et de maintien selon la météo et la présence, ventilation et oscillation selon les capacités de l’appareil. | Tester une zone couvrant plusieurs pièces, les ouvertures temporisées, la canicule, le démarrage au passage en Nuit et les dérogations manuelles. Distinguer une commande infrarouge supposée reçue d’une activité mesurée. |
| 2.0 | Coordination du chauffage et de la climatisation entre zones et analyse de la consommation | Éviter les demandes simultanées de chaud et de froid pour un même espace. Comparer confort, cycles et énergie mesurée à météo comparable, permettre la désactivation par zone. |

Les exceptions datées et le raccordement des cartes seront évalués séparément de la reprise du planning hebdomadaire. Aucune version ne doit contourner les protections des équipements.
