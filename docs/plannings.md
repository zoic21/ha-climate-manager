# Configurer des plannings et des règles

Le planning indique le profil ou la température à appliquer chaque jour. Une **variante** remplace toute la semaine sous certaines conditions. Une **règle** agit sur la consigne déjà choisie. Pour décaler les horaires pendant les congés, créer une variante. Pour imposer un minimum quand il fait humide, créer une règle.

## Construire la semaine

Dans **Plannings**, choisir une pièce, le planning et un jour de la semaine.

- **Ajouter un créneau** remplit le premier intervalle libre. Ajuster le début et la fin au format `HH:MM`. Pour une plage de 22 h à 6 h, saisir `22:00` à `24:00` puis `00:00` à `06:00` le lendemain.
- **Diviser** crée deux créneaux de même cible. Changer la limite commune ou la cible souhaitée. Garder les créneaux triés et sans chevauchement.
- **Copier la journée** remplace uniquement les jours cochés du planning sélectionné.
- **Reprendre sa semaine standard** copie les sept jours de la pièce source vers le planning sélectionné. Les températures suivent les profils de la pièce de destination. Si la source utilise un profil personnalisé, créer aussi ce profil dans la destination avant d’enregistrer.

Les copies restent indépendantes. Les modifications restent dans le brouillon jusqu’à **Enregistrer**. Pendant cette édition, la vue d’ensemble affiche les décisions de la dernière configuration enregistrée.

## Saisir une condition

Les règles et les variantes utilisent directement l’éditeur de conditions des automatisations Home Assistant. Sélectionner **Ajouter une condition**, choisir le type puis renseigner les champs. Pour combiner plusieurs tests, utiliser les groupes ET, OU et NON. Sans groupe, tous les tests de la liste doivent réussir.

Pour tester le planning interne, sélectionner **Ajouter le planning de la pièce** puis choisir un profil, **Créneau actif** ou **Hors créneau**. Cette commande ajoute une condition d’état Home Assistant sur `schedule.internal`. Une variante teste la semaine standard. Une règle teste la semaine retenue après sélection de la variante. Le profil correspond au créneau avant les éventuels changements liés au mode maison ou aux règles.

**Éditeur JSON** permet de coller les listes d’exemples ci-dessous. **Éditeur Home Assistant** revient à l’édition visuelle. Si une condition est refusée à l’enregistrement, la configuration en service reste active et le brouillon reste modifiable.

Une condition peut dépendre d’un état maintenu pendant une durée fixe, du soleil, d’une zone ou d’un modèle Jinja. Les conditions qui dépendent du déclencheur d’une automatisation ne sont pas utilisables ici. Pour un modèle, tester la disponibilité des mesures avant de les convertir. Un modèle qui remplace une sonde indisponible par zéro peut déclencher une règle à tort.

## Exemple de variante pour le télétravail

1. Dans **Plannings**, sélectionner la semaine à utiliser comme point de départ. Cliquer sur **Ajouter une variante** et lui donner le nom « Télétravail ».
2. Cliquer sur **Éditeur JSON**, puis coller la liste suivante en adaptant l’identifiant du sélecteur.
3. Ajouter un créneau Confort aux heures de travail, puis enregistrer. Laisser la simulation activée pour vérifier le changement de planning dans **Analyse**.

```json
[
  {"condition": "state", "entity_id": "input_boolean.teletravail", "state": "on"},
  {"condition": "time", "weekday": ["mon", "tue", "wed", "thu", "fri"]}
]
```

La première variante dont toutes les conditions sont réunies remplace la semaine standard. Sans variante active, la semaine standard reprend. Une plage vide dans la variante active suit Éco, même si la semaine standard contient une plage Confort à cette heure.

## Exemple de minimum pendant le séchage

Dans **Pièces**, utiliser le bouton **+** de **Règles** et nommer la règle « Séchage ». Dans **Éditeur JSON**, saisir la liste JSON suivante.

```json
[
  {"condition": "numeric_state", "entity_id": "sensor.atelier_humidite", "above": 65},
  {"condition": "state", "entity_id": "input_select.mode_maison", "state": "Présent"}
]
```

Choisir **Température fixe** à 19 °C et cocher **Utiliser comme minimum**. Avec 65 % d’humidité exactement, la règle reste inactive. Au-dessus de ce seuil en Présent, la règle relève une cible à 18 °C jusqu’à 19 °C et conserve une cible déjà à 20,5 °C.

S’il existe plusieurs règles, régler **Priorité** dans la fiche de la règle, puis valider. La règle en position 1 est évaluée en premier. La première règle applicable termine la recherche, même si son minimum est déjà atteint. Dans ce dernier cas, l’origine affichée reste celle de la consigne initiale. Vérifier les conditions de présence si la règle doit être inactive en Nuit, Absent ou Vacances.

## Dépendre du créneau courant

Pour remplacer un créneau Éco explicite lorsque le calendrier est actif, choisir la cible souhaitée dans le formulaire et renseigner ces conditions.

```json
[
  {"condition": "state", "entity_id": "calendar.conges", "state": "on"},
  {"condition": "state", "entity_id": "input_select.mode_maison", "state": "Présent"},
  {"condition": "state", "entity_id": "schedule.internal", "attribute": "target", "state": "idle"}
]
```

`schedule.internal` est une référence interne. En dehors des créneaux, la température de repli est celle d’Éco, mais aucun créneau Éco explicite n’est actif. Pour viser spécifiquement une période vide, tester `schedule.internal` à l’état `"off"` sans préciser d’attribut.

La [référence des conditions](api.md#conditions-des-règles-et-variantes) détaille les combinaisons ET, OU, NON et les données indisponibles.
