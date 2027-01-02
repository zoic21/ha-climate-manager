# API WebSocket de Climate Manager · version 9

Le panneau utilise la [connexion WebSocket de Home Assistant](https://developers.home-assistant.io/docs/api/websocket/). Les exemples utilisent `hass.callWS`, qui gère les identifiants de messages et renvoie le résultat de la commande.

## Droits d’accès

Les administrateurs disposent de toutes les opérations et reçoivent la configuration complète avec `get`, `mode` et `save`. Les exemples de configuration ci-dessous utilisent ce format. Les opérations `save`, `import`, `export`, `import_rule`, `export_rule`, `recalculate_learning`, `recalculate_all_learning` et `reset_learning` exigent une session administrateur.

Les opérations `learning` et `forecast` exigent le droit de lecture du thermostat, des sondes de température de la pièce, des contacts et des capteurs extérieurs configurés. Sous ces mêmes conditions, la carte de la pièce contient aussi `outdoor_temperature_sensor` et `solar_irradiance_sensor` quand ils sont configurés.

Pour un profil adaptatif, `status[room_id]` fournit la cible centrale `base_target` et la marge `tolerance` en °C. La plage du profil va de `base_target - tolerance` à `base_target + tolerance`. La consigne calculée reste `target`. Si une correction est appliquée, les comptes autorisés à consulter l’apprentissage reçoivent aussi son motif dans `correction_reason`.

Pour les autres comptes, `get`, `subscribe` et la réponse de `mode` contiennent uniquement `version`, `revision`, `startup_until`, `rooms` et `status`. Le serveur filtre les pièces selon le droit de lecture du thermostat et les sondes selon leurs propres droits. Chaque carte de `rooms` contient les informations nécessaires à l’affichage, dont `can_control` et, en Auto, la frise active `today` du jour local. Relire `get` au changement de jour. Ni `config` ni `analysis` ne sont transmis.

Les commandes `mode` et `manual_temperature` vérifient les droits de pilotage sur le thermostat et l’interrupteur de suivi automatique de la pièce. Une commande interdite renvoie `unauthorized`.

## Opérations

| Champ `type` | Paramètres supplémentaires | Effet |
|---|---|---|
| `climate_manager/get` | Aucun | Lire la vue d’ensemble ou, pour un administrateur, la configuration, la révision et les décisions. |
| `climate_manager/subscribe` | Aucun | Recevoir la révision et les décisions au chargement, puis à chaque notification. |
| `climate_manager/learning` | `room_id` (chaîne, facultatif), `compact` (booléen, facultatif) | Recevoir les statistiques thermiques par identifiant de pièce au chargement puis à chaque changement. |
| `climate_manager/forecast` | `room_id` (chaîne), `hours` (1, 2 ou 4), `origins` (1 à 128 départs) | Simuler la température minute par minute depuis chaque départ, en lecture seule. |
| `climate_manager/recalculate_learning` | `room_id` (chaîne), `revision` (entier) | Relire jusqu’à 14 jours pour cette pièce. Renvoie le nombre de cycles de chauffe recalculés (`recalculated`), de maintiens seuls écartés (`maintenance`) et de mesures de refroidissement recalculées (`cooling_recalculated`). Une seule relecture à la fois. |
| `climate_manager/recalculate_all_learning` | `revision` (entier) | Relire les mêmes 14 jours en une seule passe pour toutes les pièces. Renvoie un objet indexé par identifiant de pièce, avec les mêmes compteurs que `recalculate_learning`. Les pièces interrompues ou en échec sont absentes du résultat. Si aucune pièce ne peut être traitée, la commande renvoie une erreur. |
| `climate_manager/reset_learning` | `room_id` (chaîne), `revision` (entier) | Effacer les observations thermiques de cette pièce. La configuration, sa révision et Recorder restent inchangés. |
| `climate_manager/export` | Aucun | Renvoyer dans `yaml` toute la configuration enregistrée de la maison et des pièces. |
| `climate_manager/import` | `yaml` (chaîne UTF-8, 1 Mio au maximum) | Vérifier le fichier et renvoyer le brouillon complet `config` et la `revision` courante, sans écriture. |
| `climate_manager/export_rule` | `rule` (objet) | Renvoyer dans `yaml` une seule règle, même en cours de création, sans enveloppe de configuration. |
| `climate_manager/import_rule` | `yaml` (chaîne UTF-8, 1 Mio au maximum), `rooms` (pièces du brouillon), `room_id` (chaîne, facultatif) | Vérifier la règle avec les profils du brouillon et renvoyer `rule` sans écriture. Omettre `room_id` pour une règle commune. Pour une règle locale, fournir la pièce concernée et son identifiant. |
| `climate_manager/save` | `revision` (entier), `config` (objet complet) | Remplacer la configuration. Les pièces actives peuvent recevoir une nouvelle consigne. |
| `climate_manager/mode` | `room_id` (chaîne), `manual` (booléen), `revision` (entier facultatif) | Suspendre le suivi automatique avec `true`, ou reprendre avec `false`. Le pilotage global reste indépendant. |
| `climate_manager/manual_temperature` | `room_id` (chaîne), `revision` (entier), `temperature` (nombre en °C), `auto_target` (nombre en °C, en Auto uniquement) | Régler le thermostat et passer la pièce en Manuel sans modifier la configuration ni le mode de chauffage. |

### Lire les décisions

```js
const snapshot = await hass.callWS({ type: "climate_manager/get" });
if (snapshot.version !== 9) throw new Error("Version d’API inconnue");

for (const room of snapshot.config.rooms) {
  const decision = snapshot.status[room.id];
  console.log(room.name, decision?.enabled, decision?.source, decision?.target);
}
```

Le champ `version` décrit le contrat d’API. Le champ `revision` accompagne les éditions de la configuration. Conserver la révision reçue **au début de l’édition**. En cas de conflit, relire la configuration et proposer la fusion des changements. Un nouvel envoi automatique de l’ancien document avec la dernière révision écraserait les modifications concurrentes.

### Suivre les décisions

L’abonnement envoie les champs `revision` et `status`. Charger la configuration avec `get` et préserver le brouillon local quand la révision change. Le client se désabonne lorsqu’il quitte la vue.

Chaque notification contient le dernier état connu de toutes les pièces. Plusieurs décisions simultanées peuvent donc arriver dans un seul message. Si une écriture du journal se prolonge, Climate Manager publie les décisions déjà disponibles puis envoie un nouvel état dès que les suivantes sont prêtes. Les commandes des thermostats partent indépendamment de ces notifications.

```js
const stop = await hass.connection.subscribeMessage(
  ({ revision, status }) => console.log(revision, status),
  { type: "climate_manager/subscribe" }
);
// À la fermeture de la vue
await stop();
```

### Comparer les prévisions aux relevés

Le panneau détermine les départs à partir de l’historique de la journée. Chaque élément de `origins` contient `at` en **millisecondes Unix**, `air` et `target` en °C. Il peut inclure `outdoor` en °C, `irradiance` en W/m² (0 à 1 600, relevé de 15 minutes au plus connu au départ) et la durée en minutes de la chauffe déjà en cours (`elapsed`) ou du repos depuis son arrêt (`stopped`). Si le début de la chauffe précédente est connu, `heating_minutes` indique sa durée en minutes. Au moins cinq observations de durée comprise entre la moitié et le double de cette valeur permettent d’adapter la hausse résiduelle et le délai jusqu’au pic.

La réponse contient une courbe par départ, dans le même ordre. Une courbe donne `60 × hours + 1` températures en °C, du relevé initial à l’échéance incluse, ou `null` si les observations antérieures ne suffisent pas. Le panneau coupe la courbe au changement de consigne, à une perte de mesure ou à la fin de la période visible. Il compare le relevé à la prévision qui se termine avant de repartir de cette mesure.

### Suivre l’apprentissage thermique

L’abonnement `climate_manager/learning` est indépendant de `subscribe`. Un `room_id` limite le résultat à une pièce. L’objet est vide pour une pièce inconnue. Sans filtre, les clés sont les identifiants de toutes les pièces. Les températures sont en °C, les vitesses en °C/h, les durées en minutes et les dates en secondes Unix. Une valeur inconnue vaut `null`.

Par défaut, la réponse reste complète. Avec `compact: true`, la liste Analyse reçoit uniquement `loading`, `recalculating`, `learned`, `ready`, `count`, `pause_reason`, `cooling_down`, `external_gain`, `slow_heating`, `heating_confidence` et `cooling_confidence`. Leur sens est identique dans les deux formats.

| Champs par pièce | Signification |
| --- | --- |
| `loading`, `observing`, `activity_known` | Chargement initial de l’historique, observation autorisée, activité signalée par le thermostat. |
| `recalculating` | Recalcul du chauffage et du refroidissement en cours. Les mesures précédentes restent disponibles pendant la lecture. |
| `diagnostics.heating`, `diagnostics.cooling` | Confiance de chaque mode (`level`) et motif (`reason`), mesures enregistrées (`total`), exploitables (`usable`), date de la dernière mesure (`last`), nombre de vérifications en fin de période (`checked`, au plus 10), erreur médiane (`error` en °C), dispersion corrigée (`spread` en fraction) et score pondéré (`score` de 0 à 1 ou `null`, remplace `limit`). `heating.with_outdoor` indique si le modèle tient compte de l’extérieur. Quand la sonde extérieure est indisponible, `cooling.reason` indique `no_outdoor` et les statistiques historiques restent visibles. |
| `error_30`, `error_60`, `arrival_error` dans chaque diagnostic | Objets optionnels avec la médiane pondérée des erreurs absolues (`median`) et leur nombre (`count`, 1 à 10). Unités en °C à 30 et 60 minutes et en minutes pour l’arrivée à la consigne. |
| `bias`, `bias_count` | Écart signé médian pondéré (prévision moins mesure) et nombre de valeurs signées disponibles. Dans chaque indicateur, mêmes unités que `median`. À la racine de chaque diagnostic, ces valeurs portent sur la fin de période, en °C. Le sens peut manquer sur les anciennes mesures. |
| `diagnostics.cooling.phases` | Les clés facultatives `after_heat` et `steady` regroupent les mêmes indicateurs selon le départ de la prévision, moins de 30 minutes après un arrêt observé ou après au moins 30 minutes sans chauffe. Une vérification supplémentaire après stabilisation reste hors du score. |
| `diagnostics.last_recalculation` | Dernier recalcul manuel de la pièce, ou `null`. Contient `time`, les trois compteurs de `recalculate_learning`, les cycles retrouvés (`heating_found`, maintiens compris) et les intervalles de refroidissement retrouvés (`cooling_found`). Les compteurs de `heating_skipped` et `cooling_skipped` ne contiennent que les motifs rencontrés. Les clés sont `boundary` (période incomplète ou en cours), `live` (mesure en direct protégée), `overlap` (correspondance incertaine), `richer` (données enregistrées plus complètes) et `capacity` (limite de conservation). Chaque série est limitée à 120 observations. |
| `pause_reason` | Motif de la suspension en cours, sinon `null`. Pendant une pause, `observing` vaut `false`. La pause conserve les cycles mesurés et le statut d’apprentissage. |
| `count`, `speed`, `heating` | Nombre de cycles mesurés, vitesse médiane par cycle et tableau par écart consigne–pièce. Un cycle en cours compte dès sa première fenêtre exploitable. |
| `started`, `live_heat` | Début et progression de la montée en cours. L’objet contient `minutes`, `gain` et `speed`. Cette vitesse est la variation depuis le début divisée par le temps écoulé jusqu’au dernier relevé, disponible dès la première mesure validée (+0,5 °C ou 15 minutes de chauffe continue). |
| `holding` | Maintien confirmé après 30 minutes de chauffe à consigne fixe, avec un écart absolu à la cible de 0,2 °C au plus et une amplitude de 0,1 °C au plus. Pendant le maintien, `current` et `live_heat` valent `null`. La durée et les variations du maintien sont exclues des vitesses du cycle et des tranches. |
| `cooling_down` | Observation active, thermostat au repos et pièce au-dessus de la cible, sans apport de chaleur détecté. Permet de masquer les indications de chauffe même si `current` vaut `null`. |
| `current` | Durée en `minutes`, heure `arrival`, effectif `matches` et confiance `confidence` de la prévision de chauffe ou de refroidissement. |
| `reading` | Dernier relevé actif avec `air`, `outdoor`, `target`, `heating` et `time`. La température extérieure vaut `null` si elle manque. Le relevé entier vaut `null` pendant une suspension. |
| `model` | `power` en °C/h à la température extérieure de référence `reference` en °C. Sans référence, vitesse nette estimée. `loss` en h⁻¹, `weather_slope` en (°C/h)/°C et constante de temps `inertia` en minutes. `inertia_samples` compte les cycles exploitables. En dessous de trois, la valeur interne zéro signifie que l’inertie reste à déterminer. |
| `balance` | Vitesses en °C/h. `net` est la vitesse à pleine puissance, `power` l’apport brut du chauffage ajusté à la température extérieure, `solar` l’apport solaire estimé (présent uniquement si positif), `loss` la perte actuelle positive ou nulle et `loss_per_10` la perte pour 10 °C d’écart. Chaque donnée indisponible vaut `null`. |
| `heating_confidence`, `cooling_confidence` | Confiance en chauffe et au repos, indépendamment de la présence d’une heure estimée. Chaque valeur est `low`, `medium`, `high` ou `null` en l’absence de mesures pour ce mode. Sans température extérieure au dernier relevé, la chauffe utilise la vitesse nette et la confiance au repos est limitée à `low`. |
| `confidence_reason` | Motif d’une confiance faible pour la chauffe ou, pendant une baisse, le refroidissement. Valeurs possibles `few_samples`, `no_change`, `variable`, `accuracy`, `forecast_error` et `no_outdoor`. Sinon `null`. |
| `confidence_checks`, `confidence_error` | Nombre de vérifications en fin de période (0 à 10) et médiane pondérée de leurs erreurs absolues en °C pour le même mode que `confidence_reason`. L’écart reste `null` avant cinq comparaisons ou sans référence exploitable. |
| `learned` | Cinq montées indépendantes ou plus et vitesse nette médiane positive. |
| `ready` | Modèle de chauffe exploitable dans les conditions actuelles. Chaque départ vérifie aussi le délai et la possibilité d’atteindre la consigne. |
| `peaks`, `gain`, `max_gain`, `lag`, `overshoot` | Nombre d’arrêts mesurés, hausse médiane et maximale après arrêt, délai médian du pic et dépassement médian de consigne. |
| `rests`, `cooling`, `cooling_now`, `cooling_by_gap` | Nombre de mesures au repos, refroidissement médian global, valeur de la tranche actuelle et tableau par écart intérieur–extérieur. Une perte de chaleur a un signe positif. |
| `external_gain` | La dernière fenêtre au repos est en hausse et a été écartée. |
| `slow_heating` | `slow` pendant une chauffe insuffisante, sinon `null`. Même motif sur l’entité binaire. |
| `recent` | Les six derniers cycles mesurés au maximum, du plus ancien au plus récent. Chaque ligne donne `started`, la fin de la dernière fenêtre `time`, la durée retenue `minutes`, la variation `gain`, la vitesse `speed` et les vitesses par borne supérieure `rates`. |

Le bilan utilise la température extérieure du relevé et la même correction météo que la prévision, limitée à ±10 °C autour de la référence. La perte vaut `model.loss × max(0, air − outdoor)` dès cinq mesures exploitables au repos. L’interface l’affiche avec un signe négatif. Quand les composantes sont connues, `net = power + solar − loss`, avec zéro pour un apport solaire absent. Quand le modèle estime directement la vitesse nette, `power` vaut `null`. Il ajoute l’apport solaire éventuel sans déduire une deuxième fois les pertes.

Le modèle estime les pertes de nuit. Pour un intervalle sans chauffage de durée `h` en heures et une perte thermique de coefficient `k`, l’apport en °C/h vaut `k × [(T₀ − Text) − (T₀ − T₁) / (1 − exp(−k × h))]`. Sans données extérieures exploitables, le calcul compare les vitesses de refroidissement nocturne et diurne. Il divise chaque apport par le rayonnement moyen de l’intervalle (au moins 100 W/m²). Cette moyenne tient compte du temps écoulé entre les relevés solaires, même lorsque la sonde de pièce se met à jour moins souvent. Si le rayonnement devient indisponible, le modèle conserve les pertes apprises à l’ombre et projette un apport nul. Par secteur solaire de 60°, il retient la médiane si au moins 75 % des observations s’en écartent de 35 % au plus, avec au moins cinq observations sur trois jours. Les chauffes exposées à ces secteurs sont exclues de l’estimation de la puissance et de la chaleur résiduelle. L’apport projeté est limité à 1,5 °C/h et au plus fort rayonnement appris dans le secteur.

Chaque ligne de `heating` ou `cooling_by_gap` contient `gap` (borne supérieure incluse), `rate` (médiane pondérée), `count` et `confidence`. Le pas vaut 0,5 °C en chauffe et 5 °C au repos. Chaque cycle de chauffe fournit une observation par tranche traversée. Dans `heating`, `rises` compte les cycles avec une hausse sur cette tranche. Les stagnations et les baisses restent incluses dans `count`, la médiane et la dispersion. Une fenêtre au repos donne une observation de refroidissement. Les poids diminuent de moitié tous les 30 jours.

La confiance du modèle exige au moins cinq montées ou cinq mesures de refroidissement exploitables et une médiane positive. Pour chaque variation positive dans le sens attendu, le modèle déduit de l’écart absolu à la médiane une marge d’arrondi, sans descendre sous zéro. Si les deux températures sont compatibles avec un pas de 0,1 °C ou de 0,01 °C, la marge vaut la moitié du pas, convertie dans l’unité du modèle selon la durée, l’inertie et les pertes. Sans ces données, la marge est nulle. La dispersion est la médiane pondérée des écarts corrigés divisée par la médiane du modèle. Les tranches des graphiques conservent leur dispersion brute.

Chaque chauffe continue terminée de quatre heures au plus et chaque intervalle de refroidissement avec sonde extérieure comptent au maximum une fois. Le modèle du début de l’intervalle estime la variation sur sa durée effective, avant intégration du résultat dans l’apprentissage. La chauffe conserve séparément l’erreur avec correction extérieure (`forecast_error`) et sans correction (`net_error`). Le refroidissement utilise `forecast_error`. Les mesures sans prévision restent valides et ne comptent pas comme des erreurs nulles.

Les trois indicateurs utilisent la première prévision disponible pour la phase observée, à consigne constante. Les températures aux horizons fixes et l’instant du premier franchissement sont interpolés entre deux relevés consécutifs valides. Une interruption, un changement de sondes ou de consigne annule les vérifications restantes. Chaque médiane utilise au plus les dix dernières prévisions distinctes disponibles pour cet indicateur. Les compteurs ne s’additionnent pas. Si la sonde extérieure manque alors que la correction météo est normalement utilisée, le modèle de chauffe de secours utilise uniquement les erreurs de fin de chauffe sans correction.

| Composante | Valeur entre 0 et 1 | Poids initial | Poids à terme |
| --- | --- | ---: | ---: |
| Quantité | `min(1, usable / 10)` | 40 % | 20 % |
| Régularité | `max(0, 1 − spread / 0.50)` | 60 % | 10 % |
| Précision à 30 min | `max(0, 1 − max(0, error_30.median − 0.10) / 0.25)` | 0 % | 15 % |
| Précision à 60 min | Même formule avec `error_60.median` | 0 % | 25 % |
| Heure d’arrivée | `max(0, 1 − max(0, arrival_error.median − 10) / 30)` | 0 % | 30 % |

La progression de chaque indicateur vaut `p = max(0, (count − 4) / 6)`. Celle des vérifications en fin de période vaut `f = max(0, (checked − 4) / 6)`. Pour un indicateur de poids maximal `w`, la précision mesurée reçoit le poids `w × p`. Les vérifications en fin de période complètent ce poids à hauteur de `w × max(0, f − p)` avec la même formule de précision en °C. Ainsi, cinq cycles vérifiés à toutes les échéances mobilisent un sixième des 70 points disponibles. Les poids de quantité et de régularité évoluent linéairement entre les deux colonnes selon la part mobilisée de ces 70 points.

Le niveau passe à `medium` dès 0,50 et à `high` dès 0,90 avec au moins dix observations exploitables. Une erreur médiane en fin de période supérieure à 0,25 °C impose `low` avec le motif `forecast_error`. Sous 0,50, le motif vaut `variable` si même des prévisions parfaites ne suffiraient pas à atteindre 0,50 avec les vérifications disponibles, sinon `accuracy`. Seuls les niveaux `medium` et `high` permettent de démarrer une anticipation dans le mode concerné.

Au repos, le modèle estime la décroissance de l’écart intérieur–extérieur après le pic d’inertie. Sans coefficient de perte ou sans température extérieure, il utilise la médiane de refroidissement avec une confiance faible. Une cible inférieure ou égale à la température extérieure, une observation suspendue ou un apport détecté donne `current: null`.

### Suivre l’anticipation de la chauffe

Dans `climate_manager/learning`, le champ `preheat` est nul si la fonction est désactivée sans historique. Sinon, `plan` indique la prochaine hausse évaluée, `recent` regroupe jusqu’à six départs du plus récent au plus ancien et `total` compte les tentatives terminées hors interruptions. Sur les 120 derniers envois au maximum, `error` est l’écart absolu médian en minutes des cibles atteintes et `on_time` le pourcentage atteint à ± 10 min parmi les tentatives terminées.

Les dates `due` (objectif), `start` (départ prévu ou effectif), `sent` (envoi) et `arrival` (première atteinte confirmée) sont en secondes Unix. `target` est la consigne en °C et `minutes` indique la durée estimée avant limitation de l’avance. Le champ `baseline` conserve l’estimation brute en minutes avant correction. Les tentatives anciennes sans cette valeur restent visibles et sont exclues de la correction. Le plan peut être absent ou avoir un état `unavailable`, `warm`, `planned`, `ready` ou `active`. Chaque tentative a un résultat `running`, `reached`, `missed` ou `interrupted`. L’historique reste local et se réinitialise avec l’apprentissage de la pièce.

### Modifier une pièce

```js
const current = await hass.callWS({ type: "climate_manager/get" });
const config = structuredClone(current.config);
const room = config.rooms.find(item => item.id === "atelier");
if (!room) throw new Error("Pièce absente");
room.profiles.idle.temperature = 18; // Clé du profil Éco dans cet exemple
const updated = await hass.callWS({
  type: "climate_manager/save",
  revision: current.revision,
  config
});
```

`save` reçoit le document complet, y compris les autres pièces. Une pièce nouvelle ou réaffectée démarre en Auto. Si le pilotage global est actif, un ordre peut partir immédiatement. Les commandes `mode` et `save` renvoient le même format que `get`. Avec `mode`, envoyez la `revision` affichée pour empêcher une commande sur un thermostat réaffecté. Le serveur refuse une révision périmée. Les clients v9 qui omettent ce champ restent acceptés.

`manual_temperature` vérifie la révision, le pilotage global actif et la compatibilité de la consigne avec le thermostat en mode `heat`. En Manuel, omettre `auto_target`. En Auto, transmettre la consigne affichée dans `auto_target`. Utiliser `status[room_id].actual` si `source` vaut `gap`, sinon `status[room_id].target`. Si la cible a changé entre-temps ou si la température demandée est identique à cette cible, la commande est refusée. La valeur de reprise de 5 °C est réservée. La commande renvoie `null` après l’appel à `climate.set_temperature`. Attendre la mise à jour de `status[room_id].actual` pour confirmer la nouvelle consigne.

Un appel à `climate.set_temperature` peut déclencher le mode Manuel avant de renvoyer une erreur `service_failed`. Cette erreur laisse le résultat physique incertain. Relire `manual` et `actual`, surveiller un retour tardif et demander explicitement `mode` avec `manual: false` pour reprendre le suivi. En maintien indéfini, le mode Manuel peut persister après cette erreur.

En cas d’erreur `invalid_config`, lire le message et vérifier la configuration ou sa révision. Si l’intégration est indisponible (`not_loaded`), vérifier son chargement. Pour `operation_failed`, consulter les journaux Home Assistant et relire l’état avant toute nouvelle action.

### Versions et évolutions

L’API WebSocket (v9), le fichier YAML (v7) et le stockage local (v9) évoluent indépendamment. Au redémarrage, la conversion du stockage v5 à v8 conserve une copie du fichier initial avec le suffixe correspondant, par exemple `.v8.bak`. Elle retire `assignments`, `resume` et `advance`. Chaque ancien `return_entity` renseigné devient une condition Home Assistant de type `template` ajoutée en tête des conditions de la règle. Pour les deux types de règles, la valeur de `deactivation` devient `min_duration`. Le délai de démarrage `activation` est supprimé. Le journal des commandes reste local.

### Exporter et restaurer la configuration

Le fichier YAML contient deux clés obligatoires. La clé `version` vaut `7` et identifie le format du fichier. La clé `config` contient le même objet que dans `get`, avec toutes les pièces. Les clés en double, ancres et balises YAML sont refusées. La révision de l’installation, les décisions et le journal de pilotage restent locaux.

```js
const { yaml } = await hass.callWS({ type: "climate_manager/export" });
const draft = await hass.callWS({ type: "climate_manager/import", yaml });
```

L’import valide les réglages, les conditions locales et les règles communes actives. Les exports v4 à v6 suivent la même conversion que le stockage local. Les autres versions antérieures sont refusées. Le brouillon seul ne déclenche aucune commande. Présenter le résultat à l’utilisateur, notamment les pièces qui disparaîtront. Au clic sur **Enregistrer**, transmettre `draft.config` et `draft.revision` à `save`. Refuser une révision différente de celle affichée dans le panneau. Une liste `rooms: []` retire toutes les pièces à l’enregistrement.

## Exemple de configuration

```json
{
  "common_rules": [
    {
      "nom": "Séjour prolongé",
      "min_duration": 0,
      "conditions": [
        {"condition": "state", "entity_id": "input_boolean.presence", "state": "off"},
        {"condition": "state", "entity_id": "calendar.conges", "state": "on"}
      ],
      "targets": {"atelier": "vacances"}
    },
    {
      "nom": "Absence",
      "conditions": [{"condition": "state", "entity_id": "input_boolean.presence", "state": "off"}],
      "targets": {"atelier": "away"}
    }
  ],
  "outdoor_temperature_sensor": "sensor.temperature_exterieure",
  "rooms": [
    {
      "id": "atelier",
      "name": "Atelier",
      "climate": "climate.atelier",
      "contacts": ["binary_sensor.atelier_fenetre"],
      "delay": 2,
      "manual_duration": 60,
      "strategy": "heating",
      "profiles": {
        "home": {"name": "Confort", "temperature": 20.5, "tolerance": 0},
        "idle": {"name": "Éco", "temperature": 18, "tolerance": 0},
        "night": {"name": "Nuit", "temperature": 17, "tolerance": 0},
        "away": {"name": "Absent", "temperature": 16, "tolerance": 0},
        "vacances": {"name": "Vacances", "temperature": 15, "tolerance": 0},
        "Lecture": {"name": "Lecture", "temperature": 21, "tolerance": 0}
      },
      "plans": [
        {
          "name": "Standard",
          "conditions": [],
          "week": [
            [{"start": 420, "end": 540, "target": "home"}],
            [],
            [],
            [],
            [],
            [{"start": 600, "end": 720, "target": 19.5}],
            [{"start": 840, "end": 1080, "target": "idle"}]
          ]
        }
      ],
      "rules": [
        {
          "nom": "Séchage",
          "conditions": [
            {"condition": "numeric_state", "entity_id": "sensor.atelier_humidite", "above": 65}
          ],
          "temperature": 19,
          "minimum": true
        }
      ]
    }
  ]
}
```

- L’identifiant stable `id` relie une pièce à son état. Utiliser de 1 à 64 caractères parmi `a-z`, `0-9` et `_`. Garder un thermostat unique par pièce.
- Le champ commun facultatif `outdoor_temperature_sensor` accepte une entité `sensor.*` ou une chaîne vide. Sa modification seule ne relance aucun pilotage.
- Renseigner `temperature_sensor` pour une sonde ou `temperature_sensors` pour une liste de `sensor.*` distincts. Les deux formes sont exclusives. Le capteur d’humidité facultatif `humidity_sensor` doit être distinct. Sans sélection, la carte conserve la détection automatique sur l’appareil du thermostat.
- `temperature_max_age` indique l’âge maximal en minutes entières de 1 à 1 440, avec 60 par défaut. La moyenne des sondes valides sert à l’affichage, à l’apprentissage et à l’anticipation. Sans mesure valide, la température est indisponible.
- `send_temperature` vaut `false` par défaut. La valeur `true` nécessite au moins une sonde et une liste `temperature_outputs` non vide d’entrées externes `number.*` en °C. Chaque entrée active appartient à une seule pièce. Climate Manager appelle uniquement `number.set_value` pour ces transmissions.
- `delay` exprime le délai des contacts en minutes entières de 0 à 60.
- `manual_duration` est facultatif. La valeur `"next"` (par défaut) conserve le Manuel jusqu’au prochain changement de température automatique après arbitrage des règles et du profil forcé, avant les avances thermiques. La valeur `"indefinite"` attend une reprise explicite. Un entier strictement positif indique une durée en minutes depuis le dernier réglage manuel. Une modification de durée s’applique à la dérogation en cours.
- `prestop` est un booléen facultatif désactivé par défaut. Il autorise la baisse anticipée du planning de 30 minutes au maximum, indépendamment de `preheat`.
- Deux clés facultatives par pièce configurent l’anticipation de la chauffe. `preheat` est un booléen désactivé par défaut. `preheat_max` est une durée en heures, de 0,5 à 4 par demi-heure, avec 2 par défaut. Ces deux réglages concernent uniquement les créneaux du planning. En l’absence d’estimation fiable, la consigne change à l’heure prévue.
- Chaque pièce représente une zone. Le champ `strategy` est obligatoire. Seule la stratégie `heating` est disponible. La V1 refuse toute stratégie inconnue avant d’activer la pièce.
- Chaque pièce possède au moins un profil. Sa clé est stable. Les créneaux, les règles, les conditions sur `schedule.internal` et les forçages utilisent cette clé. Pour renommer un profil, changer uniquement `name`. Le nom est unique dans la pièce sans distinction de casse (1 à 100 caractères, sans espaces en début ou fin). Les clés `fixed`, `off`, `__proto__`, `prototype` et `constructor` sont réservées.
- En chauffage, `temperature` et `tolerance` sont des multiples de 0,5 °C. La tolérance est positive ou nulle et la plage entière `temperature ± tolerance` doit tenir entre 10 et 25 °C. Zéro désactive l’adaptation. L’entité `number` édite le centre, avec les mêmes limites réduites de la tolérance.
- Aucun nom de profil ou de mode n’est imposé. La clé `idle` de cet exemple ne donne aucun rôle particulier au profil Éco.
- `plans[0]` est la semaine de base. La première variante valide parmi les suivantes la remplace. Une semaine contient sept tableaux, du lundi au dimanche.
- Les limites de créneaux sont des minutes locales de 0 à 1 440. Trier les créneaux par début croissant, sans chevauchement. Le début est inclus et la fin exclue. Dans l’exemple, le lundi de 7 h à 9 h suit Confort. Le samedi de 10 h à midi vise 19,5 °C. Le dimanche de 14 h à 18 h suit un créneau Éco explicite. Les intervalles vides laissent la consigne du planning à `null`.
- Dans une règle locale, `profil` désigne une clé de profil. Pour une valeur fixe, utiliser `temperature` et omettre `profil`. Le champ facultatif `min_duration` fixe la durée minimale de la règle en minutes entières de 0 à 1 440 (0 par défaut). Avec `minimum: true`, la règle maintient toute consigne déjà supérieure.
- Les règles locales acceptent aussi les booléens `enabled` (vrai par défaut) et `required` (faux par défaut). Une règle désactivée conserve sa position sans créer d’abonnement. Si une condition est indisponible, `required: true` suspend l’envoi des consignes à la fin du maintien éventuel. Sinon, le moteur passe à la règle suivante.

## Mode vacances

Le champ facultatif `config.vacation` contient les réglages du mode vacances. Omettez ce champ pour retirer le mode.

```json
{
  "return_entity": "input_datetime.retour",
  "conditions": [{"condition": "state", "entity_id": "input_select.mode_maison", "state": "Absent"}],
  "advance": "auto",
  "targets": {"atelier": "vacances"}
}
```

`return_entity` désigne un `input_datetime` qui fournit la date et l’heure. Une date manquante ou invalide laisse les règles habituelles s’appliquer. La liste `conditions` peut être vide. `advance` accepte `"auto"` ou une avance fixe de 0 à 1 440 minutes entières. Les champs `targets` et `profile_group` suivent la convention des règles communes.

Une pièce ayant commencé ses vacances avant la date de retour reprend le planning à cette échéance. Ses règles communes restent suspendues jusqu’à la première condition fausse ou au plus tard 4 h après le retour prévu. L’état du séjour est conservé localement, en dehors de l’export YAML.

## Règles communes

La liste `common_rules` peut être vide. Chaque élément indique un `nom`, des `conditions` natives et un objet `targets`. Chaque clé de cet objet désigne une pièce par son identifiant. Sa valeur est l’identifiant local d’un profil, une température fixe ou `null` pour conserver le planning sans anticipation. L’absence de clé exclut la pièce. Les cibles sont vérifiées avant enregistrement.

Le champ facultatif `profile_group` mémorise le choix commun dans l’éditeur. Par exemple, `{"profile":"Nuit","rooms":["bureau","sejour"]}` indique les pièces qui suivent ce choix. Le champ `profile` contient le nom affiché du profil ou `null` pour le planning sans anticipation. Dans chaque pièce du groupe, `targets` doit contenir l’identifiant local correspondant au nom, sans distinction de casse. Si ce profil est absent, la pièce ne doit avoir aucune clé dans `targets`. Le moteur ignore alors cette règle pour cette pièce, y compris ses conditions et sa durée minimale. Les pièces hors du groupe gardent leurs propres cibles ou restent exclues. Les règles existantes sans `profile_group` conservent leurs cibles.

Pour chaque pièce, le moteur sélectionne la première règle commune applicable, puis la première règle locale applicable. L’ordre des tableaux `common_rules` et `rules` définit les priorités. Chaque liste a son propre décompte par pièce. Une règle plus prioritaire de la même liste interrompt le maintien en cours. Une règle commune active suspend l’anticipation des créneaux. En Auto, une ouverture confirmée reste prioritaire. Après tout maintien en cours, une donnée obligatoire manquante suspend aussi l’envoi du profil forcé. Celui-ci reste sélectionné et prime sur les règles lorsque le pilotage reprend.

| Option | Comportement |
|---|---|
| `enabled` | Vrai par défaut. Une règle désactivée peut être incomplète. Elle ne crée aucun abonnement. |
| `min_duration` | De 0 à 1 440 minutes entières (0 par défaut) à compter de la première activation, sans prolongation lors des réévaluations. |
| `minimum` | Faux par défaut. Relève une cible inférieure. Sans autre cible, conserve une consigne déjà supérieure sur le thermostat. Incompatible avec une cible nulle. |
| `required` | Faux par défaut. Si vrai, suspend la commande sur condition indisponible à la fin du maintien éventuel. |
| `origin` | Les règles issues de la migration gardent les valeurs historiques `night`, `away` ou `vacation` du capteur d’origine. Omettre ce champ pour une nouvelle règle. |

## Conditions des règles et variantes

Les conditions d’une liste se combinent avec ET. Les groupes `and`, `or` et `not` acceptent un tableau `conditions`. Un groupe `not` réussit quand aucune de ses conditions ne correspond. Une entité ou un attribut explicitement testé et indisponible rend la règle ou la variante inapplicable, y compris dans une négation. Pour une expression Jinja, le modèle détermine comment traiter les données manquantes.

| Type | Champs usuels |
|---|---|
| `state` | `entity_id`, `state`, éventuellement `attribute`. Pour plusieurs entités, utiliser `match` avec `all` ou `any`. Une durée fixe `for` est possible sur un état simple. |
| `numeric_state` | `entity_id`, éventuellement `attribute`, borne stricte `above` ou `below` ou les deux. Une borne peut référencer une entité numérique. |
| `time` | `after`, `before` au format `HH:MM` ou `HH:MM:SS`, et/ou `weekday` avec `mon`, `tue`, `wed`, `thu`, `fri`, `sat`, `sun`. |
| `template` | `value_template` en Jinja, sans variable de déclencheur. |
| `sun`, `zone` et conditions d’intégrations | Utiliser la configuration de l’éditeur Home Assistant. L’intégration concernée doit fournir le type demandé. |

Pour une règle dépendant du créneau courant, `schedule.internal` désigne le planning de la pièce à l’intérieur du moteur. Il ne faut créer aucune entité de ce nom dans Home Assistant. La condition ci-dessous ne vise que les créneaux Éco explicites. Sur une plage libre, le planning est à `off` et son attribut `target` est absent.

```json
{
  "nom": "Lecture le dimanche",
  "conditions": [
    {"condition": "time", "weekday": ["sun"], "after": "15:00", "before": "17:00"},
    {"condition": "state", "entity_id": "input_select.mode_maison", "state": "Présent"},
    {"condition": "state", "entity_id": "schedule.internal", "attribute": "target", "state": "idle"}
  ],
  "profil": "Lecture",
  "minimum": false
}
```

Les variantes lisent le créneau de la semaine standard. Les règles lisent celui de la semaine sélectionnée. L’état interne existe uniquement pendant les tests d’état et de seuil du planning. Il ne faut pas utiliser `states('schedule.internal')` dans un modèle Jinja. Les durées et les modèles sur cette référence virtuelle ne sont pas pris en charge.

Home Assistant valide et prépare les conditions sur une copie de la configuration. Les données stockées restent en JSON. Les conditions de type `trigger`, les groupes vides ou entièrement désactivés et les durées dynamiques sont refusés. Lors de l’import YAML, entourer les états textuels comme `"on"` et `"off"` de guillemets.

Le contrôleur regroupe les changements par pièce. Il surveille les entités référencées, les bornes horaires, les échéances des durées fixes et les événements solaires. Home Assistant suit les dépendances des modèles. Pour les conditions d’intégrations qui signalent que les événements seuls ne suffisent pas, un contrôle complémentaire à la minute concerne uniquement les pièces qui les utilisent.

## État d’une pièce

Les clés de `status` sont les identifiants des pièces. Prévoir un état absent ou partiel au démarrage et afficher les erreurs de l’API sans réessayer automatiquement une commande de pilotage.

| Champ | Sens |
|---|---|
| `plan`, `next` | Planning choisi et date du prochain changement de créneau au format ISO 8601, si elle existe. |
| `next_profile`, `next_profile_name`, `next_target` | Clé, nom et température au prochain changement du planning. Ces champs valent `null` à l’entrée dans une plage libre. Le mode, les contacts et les règles pourront modifier la décision à cette heure. |
| `strategy` | Stratégie de la zone, `heating` en V1. |
| `base_target`, `correction`, `correction_reason` | Consigne après règles ou forçage, écart signé `target − base_target` en °C et motif éventuel (« Froid extérieur » ou « Apport solaire »). Sans consigne numérique, ces champs valent `null`. |
| `tolerance` | Demi-largeur de la plage en °C, présente pour les profils à tolérance non nulle. |
| `paused_profile` | En Manuel, profil que l’Auto sélectionnerait actuellement, si un profil s’applique et que le pilotage global est actif. Contient `name`, `temperature`, `tolerance` et les éventuels `icon` et `color`. Information disponible aussi dans la vue d’ensemble non administrateur. Elle ne limite pas la consigne manuelle et ne remplace ni `profile` ni `target`. |
| `command` | Cible de la stratégie, par exemple `{"hvac_mode":"heat","temperature":21}` ou `{"hvac_mode":"off"}`. Vaut `null` en Manuel, en pause, sans cible ou pendant la vérification d’un ouvrant. Dans ce dernier cas, `target` reste renseigné. L’envoi dépend des contrôles du thermostat et de son état. |
| `source`, `profile`, `profile_name`, `rule` | Origine de la cible, clé et nom du profil, nom de la règle le cas échéant. Le nom vaut `null` sans profil. |
| `target`, `actual` | Consigne calculée et consigne rapportée par le thermostat. Une valeur peut être numérique, `"off"` ou `null`. |
| `manual`, `pending`, `error` | Dérogation manuelle, confirmation en attente, éventuel diagnostic. |
| `manual_until` | Échéance du maintien manuel en secondes Unix ou `null` en l’absence de décompte. Disponible aussi dans la vue d’ensemble non administrateur. |
| `enabled`, `forced` | État du pilotage global et clé du profil forcé dans cette pièce, ou `null` pour laisser le moteur choisir. |
| `fault` | Défaut de pilotage. Un délai de stabilisation peut renseigner `error` tout en laissant `fault` à `false`. |
| `error_code` | Code stable du défaut de la pièce ou `null` si `fault` vaut `false`. |
| `wait_reason` | Champ facultatif identifiant une attente liée au thermostat (`device`) ou aux ouvrants (`contact`). Les anciennes décisions restent lisibles. |
| `wait_until` | Échéance de la vérification en cours en Auto, en secondes Unix, ou `null`. Le panneau calcule localement le temps restant. Le contrôleur publie la nouvelle décision à l’échéance ou si la situation change. |
| `contact` | Libellé de l’ouverture ou de la fermeture en cours de vérification, ou de l’ouverture qui impose l’arrêt. Inclut le nom de l’ouvrant ou son identifiant à défaut. Vaut `null` en dehors de ces situations. Le capteur **Origine de la consigne** conserve ce libellé pour le journal. |
| `window` | Ouvrant concerné par `contact`, sous la forme `{"name":"Baie du séjour","open":true}`, ou `null`. Le booléen `open` indique l’état lu. Si `source` vaut `window`, l’ouverture est confirmée et un éventuel `wait_until` concerne la stabilisation du thermostat. |

Quand `source` vaut `gap`, la pièce reste en Auto sans ordre à envoyer. Les champs `command`, `target` et `profile` valent `null`. La consigne du thermostat reste dans `actual`.

Les autres origines possibles sont `schedule`, `common`, `night`, `away`, `vacation`, `return` (consigne anticipée du retour), `preheat` (chauffe anticipée), `prestop` (baisse anticipée, heure prévue dans `next`), `rule`, `forced`, `window`, `manual`, `disabled` et `pending`. Une écriture via une entité `number` modifie la révision de la configuration. Les commandes de suivi, de forçage et de pilotage global ne changent pas cette révision.

### Codes de défaut

Les capteurs **Origine de la consigne** et **Défaut de pilotage** de chaque pièce partagent l’attribut `error_code`. Pour les automatisations, utilisez ce code indépendamment du texte de `error`. Les anciens enregistrements peuvent ne pas contenir cet attribut.

| Code | Signification |
|---|---|
| `command_unconfirmed` | Le thermostat ne confirme pas l’ordre dans le délai prévu. Ce code reste prioritaire si une relance échoue. |
| `transmission_failed` | L’appel de commande a échoué avant l’expiration du délai de confirmation. |
| `thermostat_unavailable` | Thermostat ou consigne indisponible. |
| `contact_unavailable` | Contact d’ouverture indisponible. |
| `common_rule_unavailable`, `room_rule_unavailable` | Donnée obligatoire indisponible pour une règle commune ou une règle de pièce. |
| `incompatible_mode`, `unsupported_mode` | Mode actuel incompatible ou mode demandé non pris en charge. |
| `incompatible_unit` | Home Assistant doit utiliser les degrés Celsius. |
| `unsupported_setpoint`, `setpoint_out_of_range`, `incompatible_step` | Consigne simple non prise en charge, valeur hors limites ou pas incompatible. |
| `invalid_capabilities` | Caractéristiques du thermostat invalides. |
| `journal_unavailable` | Impossible de sauvegarder le journal des commandes. |

## Diagnostic et historique

Les réponses de `get`, `mode` et `save` ajoutent `analysis[room_id]`. Les champs `sensor` et `target_sensor` donnent les identifiants des capteurs **Origine de la consigne** et **Consigne calculée** dans le registre Home Assistant. Les champs `ambient_sensor` et `measurement_fault` correspondent à **Température ambiante** et **Défaut de mesure** pour les pièces avec sondes explicites. Chacun vaut `null` si le capteur correspondant est absent du registre. Pour les comptes non administrateurs, la carte expose `ambient_sensor` uniquement si le compte peut lire ce capteur et toutes ses sondes. Le champ `definition` identifie les règles et variantes de la pièce, `local_definition` permet de relire les décisions antérieures à la 1.3 et `entities` liste les dépendances des conditions. Le flux `climate_manager/subscribe` reste inchangé.

Pour un profil actif, l’adaptation estime le refroidissement supplémentaire sur une heure par rapport à 10 °C dehors. C’est une référence de confort choisie pour le calcul. Avec un coefficient de perte horaire `k` de confiance au moins moyenne, la correction vaut `max(0, 10 − T_ext) × (1 − exp(−k))`. La température extérieure suit une moyenne exponentielle de constante de temps 2 h. Une mesure de plus d’une heure est écartée. On retranche le gain estimé sur la même heure en comparant deux prévisions sans chauffe, avec et sans soleil, depuis la température centrale. Cette contribution exige un rayonnement de 15 minutes au plus et un apprentissage solaire validé. Chaque terme indisponible vaut zéro.

Le moteur examine la correction toutes les 5 minutes. Le pas est le plus petit multiple de 0,5 °C compatible avec le thermostat et la plage. La cible théorique doit franchir le milieu entre deux crans de 0,10 °C pendant au moins 15 minutes. Pour un pas de 0,5 °C, la montée demande donc +0,35 °C et le retour au centre +0,15 °C ou moins. Deux corrections sont espacées d’au moins 30 minutes. Les anticipations visent la consigne centrale du prochain profil. La référence de fin du mode manuel reste la consigne sans correction.

Le capteur conserve la stratégie, la consigne de base, la correction, son motif et la commande. Il porte un attribut `analysis` pour chaque décision publiée. `standard` et `slot` décrivent le créneau de la semaine standard et celui du planning retenu. `null` signifie hors créneau. `planned` donne la température prévue, `planned_name` le nom du profil au moment de la décision et `base` donne le couple origine et consigne après la règle commune et avant la règle locale, ou `null` si le calcul s’est interrompu plus tôt.

Depuis la 1.6.0-dev.4, `analysis.adjustment` décrit le dernier calcul du profil adaptatif. Le moteur compare la valeur absolue de `gap = net − previous` à `threshold`, avec `net = cold − solar`. Les valeurs sont exprimées en °C. `solar` est le gain positif que le panneau affiche en déduction. `previous` est la correction en vigueur **avant** ce calcul. `step` indique le pas commun au profil et à la vanne. L’arrondi des valeurs enregistrées intervient après la décision. Les mesures brutes restent hors de cet attribut.

`reason` indique le résultat du calcul (`below`, `applied`), une limite (`range`, `floor`, `valve`) ou un délai (`confirm`, `hold`). Pour un délai, `delay_minutes` et `wait_minutes` indiquent la durée totale et le temps restant au moment du calcul. Les champs facultatifs `cold_status` et `solar_status` indiquent une mesure indisponible (`missing`), un apprentissage insuffisant (`learning`) ou le chargement de l’historique (`loading`). En l’absence de calcul météo, seul le motif est enregistré (`limits`, `reset`, `waiting`, `lead` ou `minimum`). L’absence de `adjustment` sur une ancienne décision ne signifie pas que le bilan était nul.

Les listes `variants`, `common` et `rules` suivent l’ordre de priorité et s’arrêtent à la première correspondance ou à la suspension par une règle obligatoire. Les listes `common` et `rules` ne comprennent que les règles activées qui ciblent cette pièce. `common_name` indique le nom de la règle commune retenue.

Pour chaque entrée, `-1` indique une correspondance, `-2` une donnée manquante ou une erreur et `-3` l’absence de créneau explicite requis. Pendant la durée minimale, `-5` indique que la règle reste active malgré une condition non remplie et `-6` qu’elle reste active malgré une donnée indisponible. Un entier positif ou nul est l’indice de la première condition active ayant échoué, à partir de zéro. Les suivantes ne sont pas évaluées. Vérifier `definition` avant tout rapprochement avec la configuration courante. Les modèles et la configuration des conditions ne sont pas copiés dans les attributs.

Dans la vue d’ensemble d’**Analyse**, un seul abonnement `history/stream` couvre les thermostats enregistrés sur 6 h, 24 h ou 7 jours. Le panneau ne conserve que l’heure et l’état de chauffe pour calculer les durées. Il exclut les plages inconnues du dénominateur.

Le détail utilise `history/stream` sur un jour de la pièce sélectionnée avec `significant_changes_only: false` pour inclure les changements d’attributs. Il lit le capteur **Origine de la consigne**, le thermostat, une éventuelle sonde d’humidité et jusqu’à six références numériques des conditions. Les mesures et seuils affichés proviennent des dernières valeurs historisées à cet instant. Les résultats des tests proviennent directement du moteur de conditions. Le panneau se désabonne au changement de pièce, de journée ou d’onglet et à sa fermeture.
