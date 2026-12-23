# Climate Manager · Cahier des charges et jalons

## Objectif et limites

Une famille règle ses pièces depuis Home Assistant, sans automatisation de chauffage ni assistant Texte ou Planning à maintenir par pièce. Le composant local conserve les thermostats physiques et leur régulation. Il arbitre une consigne en degrés Celsius ou un arrêt. Chaque décision doit être explicable et réversible. L’intégration fonctionne sans Signature Cards et sans service distant supplémentaire.

La V1 reprend le comportement du blueprint Thermostat, y compris les dérogations. Elle remplace la gestion hebdomadaire par son propre planning. La première livraison ne modifie aucun autre dépôt ni aucune installation. Les futures cartes pourront utiliser la même API que le panneau. Le réglage automatique dans une plage, la prévision et les économies d’énergie restent à évaluer dans les versions suivantes.

## Parcours et critères de recette V1

### J1 · Installation et configuration

- Composant personnalisé installable manuellement ou via un dépôt HACS personnalisé. Une entrée unique configurée dans Home Assistant et un panneau administrateur en français.
- Paramètres communs facultatifs pour le mode maison et la date de retour. Une pièce possède un identifiant stable, un nom, un thermostat unique, des contacts et un délai d’ouverture (deux minutes par défaut).
- Stockage local versionné. Refuser les références incohérentes, doublons et écritures concurrentes. Un redémarrage conserve le paramétrage et les dérogations. Un déchargement libère les écoutes et minuteries.

### J2 · Profils et planning interne

- Profils Confort, Éco, Nuit, Absent et Vacances facultatif. Accepter des profils personnalisés, des températures fixes et une avance vacances de 0 à 24 h. Les températures de profil vont de 10 à 25 °C par demi-degré.
- Semaines par pièce, heure locale HA, début inclus, fin exclue, sans chevauchement. Hors créneau, appliquer Éco. Gérer minuit et le changement de semaine. Présenter le prochain changement. Éditer, diviser, copier et supprimer les plages. Copier un jour ou une semaine entre pièces sans modifier la source.
- Un planning de base et des variantes conditionnelles prioritaires. Un profil désigne une consigne et non une température dupliquée. En V1, l’heure correspond au début d’application. Le calcul d’une heure de démarrage anticipée relève de la V1.3.

### J3 · Décisions et règles

- En Auto, une ouverture confirmée impose l’arrêt. À la fermeture stable, recalculer la consigne. Suspendre les commandes si une donnée indispensable manque. Préserver la priorité d’une autre ouverture déjà confirmée.
- Base selon le mode maison. Nuit suit Nuit. Absent suit Absent ou Vacances si activé avec retour futur. Pendant l’avance, suivre le planning courant jusqu’au retour. En Présent, suivre la semaine active.
- Première règle applicable, dans l’ordre, avec remplacement ou minimum. Conditions sur états, attributs, seuils stricts, heures, jours et groupes ET, OU, NON. Une règle de minimum déjà atteint conserve l’origine initiale. Un capteur manquant ne doit pas déclencher une règle par erreur.
- Recette sur sept zones types, dont quatre ouvrants dans une pièce, un seuil de séchage partagé par deux pièces, une prise, le calendrier scolaire et une condition sur le profil du planning interne.

### J4 · Pilotage et dérogations

- Simulation activée à la création et à l’import. Aucun appel de commande dans ce mode. Avant la bascule, arrêter l’ancien pilote de la pièce. Un seul émetteur par thermostat. Le retour en simulation annule les renvois.
- Ne pas renvoyer une consigne conforme. Vérifier les capacités du thermostat. Mémoriser l’intention avant l’envoi. Contrôler à 30, 90 et 120 secondes, renvoyer au plus à 30 et 90 s, sans décaler le terme sur un retour intermédiaire. Signaler l’absence de confirmation. Réévaluation périodique à 30 minutes.
- Un réglage utilisateur suspend l’automatisme, y compris pendant une confirmation. Reprise explicite, à 5 °C en chauffage, à un changement effectif de plage ou après un changement de mode maison stable une minute. Modifier un profil, une règle ou la date de retour ne lève pas le Manuel. Conserver une reprise demandée pendant une indisponibilité.
- Traiter les événements et les échéances utiles, sans boucle rapide ni requête réseau périodique. Aucune commande après déchargement. Comparer les ordres dans les cas de réponse tardive, d’erreur et de redémarrage.

### J5 · Migration et interface

- Lire les instances exportées du blueprint et récupérer les profils et semaines via HA. Présenter un aperçu avant enregistrement. Convertir les conditions liées à la cible du planning importé. Refuser explicitement ce qui ne peut être repris. Ne jamais modifier les sources.
- Panneau autonome avec vue d’ensemble, pièces, plannings, analyse des décisions et configuration. Par pièce, exposer au minimum l’état, le profil ou la cible fixe, l’origine, la cible calculée, le mode et la confirmation. Permettre Auto, Manuel et simulation.
- Publier un contrat d’API versionné pour la lecture et l’édition. L’adaptation du dépôt Signature Cards est une livraison distincte. Prévoir un retour au blueprint sans perte des assistants.

### J6 · Validation de la V1

Tests du moteur et de ses transitions, import représentatif, interface sur mobile et ordinateur, démarrage et arrêt sous HA si disponible, revue indépendante puis relecture finale. Documenter les tests exécutés et les limites. La simulation compare des décisions avec les consignes observées, elle ne mesure pas les économies. Avant déploiement général, valider une zone pilote avec son thermostat réel et son retour d’état. La publication stable est une décision distincte.

## Jalons suivants

| Version | Livraison | Critère de passage |
|---|---|---|
| 1.1 | Plage par profil et correction bornée selon extérieur, soleil, orientation, volets, tendance et humidité | Tolérance nulle identique à la V1. Pas de cumul injustifié des effets solaires. Repli, lissage et pas matériel vérifiés en simulation. |
| 1.2 | Apprentissage local des vitesses de chauffe, pertes et inertie par pièce | Données insuffisantes signalées, apprentissage réinitialisable, erreurs comparées sur des périodes distinctes. |
| 1.3 | Heure de confort et anticipation du retour, prévisions facultatives | Comparer heure attendue et heure atteinte, borner l’avance et conserver le mode à heure fixe. |
| 2.0 | Coordination des zones et analyse de la consommation | Comparer confort, cycles et énergie mesurée à météo comparable, permettre la désactivation par zone. |

Les exceptions datées et le raccordement des cartes seront évalués séparément de la reprise du planning hebdomadaire. Aucune version ne doit contourner les protections des équipements.
