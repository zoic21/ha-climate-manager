# Configurer des plannings et des règles

Le planning indique le profil ou la température à appliquer chaque jour. Une **variante** remplace toute la semaine sous certaines conditions. Une **règle** peut définir une consigne ou modifier celle du planning. Pour décaler les horaires pendant les congés, créer une variante. Pour imposer un minimum quand il fait humide, créer une règle.

## Construire la semaine

Dans **Pièces → Plannings**, sélectionner un jour pour comparer toutes les pièces sur le même axe de 0 à 24 h. Aujourd’hui, le repère suit l’heure de Home Assistant et chaque ligne reprend le planning actif de la pièce. Pour les autres jours ou en présence d’un brouillon, la vue affiche le planning standard. Les conditions des variantes sont évaluées en temps réel.

Les plages affichent le nom du profil et sa température, par exemple **Confort · 20,5°**. Quand la place manque, seule la température apparaît. Les plages les plus courtes gardent leur couleur. Sur ordinateur, survoler une plage pour lire ses horaires, son profil et sa température.

Sélectionner une ligne pour ouvrir la fiche de la pièce. La flèche de retour ramène à la comparaison sur le jour affiché. Depuis l’accueil, la roue dentée du thermostat ouvre cette même fiche sur le planning actif. Sélectionner la journée à modifier.

Dans la fiche, toucher un profil pour régler sa consigne. À la fermeture du volet, la semaine reflète le changement. Toucher une ligne de la semaine pour ouvrir le volet des créneaux. Un créneau qui couvre toute la journée s’ouvre directement.

**Regrouper les jours** réunit les jours consécutifs qui ont les mêmes horaires et les mêmes profils ou températures fixes. Sur écran étroit, ce regroupement est actif par défaut. Le volet indique les jours concernés. Une modification s’applique à tout le groupe. Pour modifier un seul jour, choisir **Voir les 7 jours** avant d’ouvrir le volet. Sur mobile, la commande s’affiche sous la forme **7 jours** ou d’une double flèche.

Les plages hachurées sont libres. Si aucune règle ni aucun profil forcé ne donne de consigne, Climate Manager laisse la vanne en l’état. Pour passer de Confort à Éco à 9 h, prévoir un créneau Éco dès 9 h. La protection des ouvrants reste active en Auto.

- Toucher une plage libre ou utiliser **Ajouter un créneau** pour proposer le premier intervalle libre. Ajuster les heures, choisir un profil ou une température fixe et fermer le volet. La fin peut être **24:00**. Pour couvrir la nuit, saisir `22:00` à `24:00` puis `00:00` à `06:00` le lendemain.
- Pour supprimer un créneau, l’ouvrir et choisir **⋮ → Supprimer**. Pour le **Diviser**, choisir l’heure de séparation et le profil ou la température fixe de la seconde plage. Celle-ci reprend par défaut la consigne du créneau initial.
- Pour décaler la limite commune de deux créneaux, ouvrir le premier, modifier **Fin** et activer **Ajuster aussi le début du créneau suivant**. On peut aussi modifier **Début** depuis le second et ajuster la fin du précédent. Vérifier les deux plages avant de fermer le volet. Cette option est disponible uniquement si les créneaux se touchent.
- **Copier la journée** remplace les créneaux des jours sélectionnés. Choisir les jours un par un ou utiliser **Lun. – ven.** ou **Week-end**, puis fermer le volet.
- Dans le menu **⋮**, **Reprendre une semaine** copie la semaine standard d’une autre pièce dans le planning sélectionné. La copie retrouve les profils par leur nom dans la pièce de destination et conserve leurs températures locales. Les créneaux à température fixe reprennent la valeur de la semaine source, même si la destination avait une autre température. Si des profils manquent, le volet les liste et bloque la copie. Créer ces profils dans la pièce de destination ou choisir une autre source.

Les copies sont indépendantes. **Enregistrer** dans un volet applique ses modifications et le reste du brouillon directement dans Home Assistant. Fermer avec la croix permet de préparer plusieurs modifications avant de les enregistrer ensemble. Jusque-là, la vue d’ensemble affiche les décisions de la dernière configuration enregistrée.

## Règles communes à plusieurs pièces

Dans **Configuration → Règles communes**, ajoutez une règle pour chaque situation utile. Le moteur ne réserve aucun état à la présence ou à l’absence. Voici un exemple avec un assistant de présence et un calendrier.

| Priorité | Conditions Home Assistant | Pièces et consignes |
|---|---|---|
| 1 · Séjour prolongé | Présence désactivée et calendrier de congés actif | Profil Vacances pour le séjour et les chambres |
| 2 · Maison vide | Présence désactivée | Éco dans toutes les pièces |
| 3 · Travail | Calendrier de télétravail actif | Confort dans le bureau |

Faites glisser les poignées numérotées pour classer les règles communes puis cliquez sur **Enregistrer**. Sans correspondance, le planning s’applique. Le bureau reprend ses horaires habituels dès la fin du télétravail. Une règle de séchage dans la salle d’eau peut relever la température même quand la maison est vide. Pour l’éviter, ajoutez une condition de présence à cette règle locale.

Dans **Pièces et consignes**, le sélecteur propose tous les profils disponibles dans au moins une pièce. Si vous choisissez **Nuit** et que le bureau ne possède pas ce profil, vous pouvez enregistrer. Le bureau ignore cette règle, consulte la suivante puis, à défaut, suit son planning avec l’anticipation habituelle. Créer le profil **Nuit** dans le bureau ou choisir un profil commun disponible l’inclut dans la règle.

Une exception explicite conserve son réglage quand le profil commun change. Choisissez **Ne pas appliquer** pour exclure durablement une pièce. Pour récupérer le réglage commun, ouvrez la pièce dans **Exceptions** et sélectionnez **Profil commun**. Une nouvelle pièce reste exclue jusqu’à son ajout explicite. Renommer un profil utilisé conserve sa consigne et son identifiant local. Le profil renommé apparaît alors comme une exception.

L’interrupteur à droite de chaque règle commune ou de pièce permet de la désactiver sans la supprimer. Cliquez sur **Enregistrer** pour appliquer le changement. Une règle désactivée conserve sa position et ses réglages. Elle ne surveille plus ses capteurs et le moteur l’ignore.

Dans **Donnée indisponible**, choisissez le comportement en cas de donnée manquante. **Passer à la règle suivante** est le choix par défaut. **Suspendre l’envoi des consignes** laisse le thermostat en l’état. Pour une règle active, ce choix prend effet au terme de la durée minimale. Une ouverture confirmée reste prioritaire en Auto.

Dans cet exemple, la fin des congés laisse la maison en mode **Éco** tant que la présence reste désactivée. Le passage d’une règle à l’autre ne déclenche aucune anticipation. Vous pouvez aussi utiliser deux états distincts d’un sélecteur Home Assistant, par exemple **Vacances** et **Absent**.

Réglez la durée des consignes manuelles dans **Pièces → Pilotage**. Par défaut, la fin d’une règle à 18 °C suivie d’un créneau à 18 °C conserve le Manuel. Un créneau à 20 °C rétablit l’Auto dès le changement.

## Retour de vacances

Pour préparer la maison avant votre arrivée, ouvrez **Configuration → Configurer le mode vacances**. Choisissez votre date de retour, ajoutez la condition « Mode maison est Absent » et sélectionnez le profil **Vacances**. Gardez cette condition dans le volet, sans y ajouter de test sur la date. Climate Manager suit déjà cette échéance.

Exemple pour une arrivée à 18 h avec 120 minutes d’avance fixe, une consigne de 21 °C à 18 h et de 19 °C à 20 h.

| Heure | Comportement du séjour |
|---|---|
| Avant 16 h | Le profil Vacances s’applique tant que la maison est absente. |
| 16 h | La pièce demande les 21 °C prévus à 18 h. |
| 18 h | Le planning reprend avec 21 °C même si la maison est encore absente. |
| 20 h | Le planning passe à 19 °C. |
| 22 h | Si la maison est encore absente, la règle Absent s’applique de nouveau. |

Si vous arrivez à 18 h 15, le passage en Présent rétablit immédiatement le fonctionnement habituel. Une nouvelle sortie le même soir peut alors déclencher la règle Absent.

En **Automatique**, une pièce qui nécessite 45 min de chauffe commence à 17 h 15. Une autre qui nécessite 1 h 30 commence à 16 h 30. La prévision tient compte du créneau à l’arrivée et des variantes selon les données disponibles au moment du calcul. Le moteur réévalue la prévision toutes les cinq minutes et au départ calculé.

## Saisir une condition

Les règles et les variantes utilisent directement l’éditeur de conditions des automatisations Home Assistant. Sélectionner **Ajouter une condition**, choisir le type puis renseigner les champs. Pour combiner plusieurs tests, utiliser les groupes ET, OU et NON. Sans groupe, tous les tests de la liste doivent réussir.

Dans une règle de pièce, le menu **⋮** à droite du titre **Conditions** regroupe **Ajouter le planning de la pièce** et **Éditeur JSON**. Dans une variante, ces actions restent sous les conditions.

Pour tester le planning interne, sélectionner **Ajouter le planning de la pièce** puis choisir un profil, **Créneau actif** ou **Plage libre**. Cette commande ajoute une condition d’état Home Assistant sur `schedule.internal`. Une variante teste la semaine standard. Une règle teste la semaine retenue après sélection de la variante. Le profil correspond au créneau avant l’application des règles communes et locales.

**Éditeur JSON** permet de coller les listes d’exemples ci-dessous. **Éditeur Home Assistant** revient à l’édition visuelle. Si une condition est refusée à l’enregistrement, la configuration en service reste active et le brouillon reste modifiable.

Une condition peut dépendre d’un état maintenu pendant une durée fixe, du soleil, d’une zone ou d’un modèle Jinja. Les conditions qui dépendent du déclencheur d’une automatisation ne sont pas utilisables ici. Pour un modèle, tester la disponibilité des mesures avant de les convertir. Un modèle qui remplace une sonde indisponible par zéro peut déclencher une règle à tort.

## Exemple de variante pour le télétravail

1. Dans la fiche de la pièce, sous **Planning**, sélectionner la semaine à utiliser comme point de départ. Ouvrir de nouveau le sélecteur qui affiche le nom du planning, choisir **Ajouter une variante** et lui donner le nom « Télétravail ».
2. Cliquer sur **Éditeur JSON**, puis coller la liste suivante en adaptant l’identifiant du sélecteur.
3. Fermer le volet pour créer la variante. Ajouter ou modifier un créneau Confort aux heures de travail, puis fermer le volet et enregistrer. Vérifier le changement de planning dans **Analyse**.

```json
[
  {"condition": "state", "entity_id": "input_boolean.teletravail", "state": "on"},
  {"condition": "time", "weekday": ["mon", "tue", "wed", "thu", "fri"]}
]
```

La première variante dont toutes les conditions sont réunies remplace la semaine standard. Sans variante active, la semaine standard reprend. Une plage vide dans la variante active reste libre, même si la semaine standard contient une plage Confort à cette heure.

## Exemple de minimum pendant le séchage

Dans la fiche de la pièce, toucher **+** à côté de **Règles** et nommer la règle « Séchage ». Dans **Conditions → ⋮ → Éditeur JSON**, saisir la liste suivante.

```json
[
  {"condition": "numeric_state", "entity_id": "sensor.atelier_humidite", "above": 65},
  {"condition": "state", "entity_id": "input_select.mode_maison", "state": "Présent"}
]
```

Déplier **Consigne**, choisir **Température fixe** à 19 °C et cocher **Utiliser comme minimum**. Avec 65 % d’humidité exactement, la règle reste inactive. Au-dessus de ce seuil en Présent, la règle relève une cible à 18 °C jusqu’à 19 °C et conserve une cible déjà à 20,5 °C.

Sur une plage libre sans autre consigne, le minimum de 19 °C relève une vanne réglée à 17 °C et laisse une vanne réglée à 21 °C en l’état. Si le planning demande explicitement 18 °C, la consigne retenue est 19 °C dans les deux cas.

Réglez **Durée minimale** sur 10 min. Si l’humidité dépasse 65 % à 8 h, la règle s’applique à 8 h. Si l’humidité repasse sous le seuil à 8 h 02, la règle reste active jusqu’à 8 h 10. Les variations pendant ce temps ne relancent pas le décompte. Si le seuil reste dépassé jusqu’à 8 h 30, la règle s’arrête à 8 h 30. Cette durée concerne la règle. Le thermostat peut cesser de chauffer dès que la consigne est atteinte.

Une donnée indisponible ne peut jamais activer la règle. Si elle survient pendant le maintien, le choix **Donnée indisponible** s’applique à l’échéance si la mesure manque toujours. Une ouverture confirmée ou une règle plus prioritaire dans la même liste interrompt le maintien. Renommer la pièce ou modifier une autre pièce conserve l’échéance si les paramètres de pilotage restent identiques. Après un redémarrage ou un rechargement, seules les règles dont les conditions sont réunies redémarrent avec leur durée complète.

S’il existe plusieurs règles, faites-les glisser dans la liste de la pièce puis cliquez sur **Enregistrer**. La règle en position 1 est évaluée en premier. La première règle applicable termine la recherche, même si son minimum est déjà atteint. Dans ce dernier cas, l’origine affichée reste celle de la consigne initiale. Vérifier les conditions de présence si la règle doit être inactive en cas d’absence.

## Dépendre du créneau courant

Pour remplacer un créneau Éco explicite lorsque le calendrier est actif, choisir la cible souhaitée dans le formulaire et renseigner ces conditions.

```json
[
  {"condition": "state", "entity_id": "calendar.conges", "state": "on"},
  {"condition": "state", "entity_id": "input_select.mode_maison", "state": "Présent"},
  {"condition": "state", "entity_id": "schedule.internal", "attribute": "target", "state": "idle"}
]
```

`schedule.internal` est une référence interne. Sur une plage libre, aucun profil n’est actif. Pour viser spécifiquement une période vide, tester `schedule.internal` à l’état `"off"` sans préciser d’attribut. Dans un groupe **OU**, ce test peut aussi être combiné avec un test de profil pour couvrir les périodes libres et les créneaux Éco.

La [référence des conditions](api.md#conditions-des-règles-et-variantes) détaille les combinaisons ET, OU, NON et les données indisponibles.
