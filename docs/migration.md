# Passer du blueprint Thermostat à Climate Manager

L’import crée une copie des réglages. Le blueprint et ses assistants restent disponibles pour comparer les décisions et revenir en arrière. Préparer d’abord **une pièce pilote**.

## 1. Rassembler les réglages

Sauvegarder la configuration de Home Assistant. Repérer l’automatisation de la pièce, son thermostat, le planning, les profils et les commandes de tableau de bord qui peuvent relancer l’automatisation.

Dans l’éditeur YAML, copier l’automatisation qui utilise le blueprint. Pour plusieurs pièces, copier une liste de ces automatisations. Inclure le bloc `use_blueprint` et ses entrées. Le fichier qui définit le blueprint lui-même ne contient pas les réglages de chaque pièce.

L’import reconnaît le chemin `loic/thermostat.yaml`. Le thermostat, le planning et le mode maison sont requis. Les assistants Planning doivent être accessibles à l’action `schedule.get_schedule`. Retirer les automatisations étrangères au chauffage, développer les ancres YAML et remplacer les références `!include` par les données utiles. Ne coller aucun secret. Entourer de guillemets les heures et les états textuels tels que `"on"` ou `"off"`.

Exemple à adapter avec les entités existantes sur l’installation.

```yaml
alias: Chauffage atelier
use_blueprint:
  path: loic/thermostat.yaml
  input:
    thermostat: climate.atelier
    schedule: schedule.atelier_chauffage
    profiles_entity: input_text.atelier_profils
    dernier_ordre: input_text.atelier_dernier_ordre
    mode_maison: input_select.mode_maison
    retour_vacances: input_datetime.retour_vacances
    capteurs_ouverture:
      - binary_sensor.atelier_fenetre
    delai_capteur_ouverture: 2
    temperature_home: 20.5
    temperature_idle: 18
    temperature_night: 17
    temperature_away: 16
    regles_piece:
      - nom: Atelier occupé
        conditions:
          - condition: state
            entity_id: binary_sensor.atelier_presence
            state: "on"
        profil: Confort
        minimum: false
```

## 2. Contrôler l’aperçu

1. Enregistrer ou annuler les modifications en cours. Dans **Climate Manager → Configuration → Import du blueprint Thermostat**, coller le YAML et cliquer sur **Prévisualiser**.
2. Examiner les avertissements, les températures et le nombre de créneaux, règles et contacts. Un assistant de profils illisible entraîne l’utilisation des températures de secours du blueprint. Une cible de créneau manquante, inconnue ou égale à 5 °C est convertie en Éco.
3. Choisir **Ajouter au brouillon**. Dans **Pièces** et **Plannings**, contrôler les détails ci-dessous. **Annuler** permet d’abandonner le brouillon. Une prévisualisation ou l’ajout au brouillon ne déclenche aucune commande.

L’import ajoute des pièces à la configuration enregistrée. Un thermostat déjà associé à une pièce provoque un refus. Pour corriger une pièce déjà importée, modifier directement ses réglages. Pour une nouvelle pièce, vérifier aussi que le mode maison et la date de retour sont identiques à ceux des pièces existantes. Sans clé `retour_vacances`, l’import utilise `input_datetime.maison_retour_vacances`.

| Ancien réglage | Vérification |
|---|---|
| Thermostat et contacts | Une seule pièce par thermostat. Vérifier tous les contacts et leur délai. |
| Températures YAML et assistant des profils | Comparer les valeurs effectives des profils, Vacances et l’avance de retour. |
| Planning Home Assistant | Comparer les sept jours, y compris les créneaux fixes, les périodes vides et minuit. |
| Règles de la pièce | Les conditions sur le planning de la pièce sont redirigées vers `schedule.internal`. Vérifier leur ordre, les minimums et les références aux plannings d’autres pièces, qui restent externes. |
| Mode maison et date de retour | Ces entités sont communes. Vérifier qu’elles conviennent à toutes les pièces. |
| Dernier ordre et dérogations | L’import ne reprend pas la mémoire de l’assistant `dernier_ordre`. Relever les dérogations en cours et vérifier le mode de la pièce avant la bascule. |

Enregistrer avec **Simulation · aucune commande** activée pour les pièces importées. L’ancien pilote reste responsable des commandes. Une modification ultérieure du planning ou des profils d’origine ne se répercute pas dans la copie.

## 3. Comparer les décisions

Observer au moins un changement de créneau et les situations réellement utilisées dans la pièce. Si les deux consignes divergent, vérifier d’abord l’origine de chaque décision. Une dérogation manuelle ou un ordre en attente de confirmation peut expliquer un écart.

- Vérifier le minimum d’une règle avec une cible de base inférieure, puis supérieure.
- Avec plusieurs fenêtres, vérifier que la fermeture d’une seule ne suffit pas à autoriser la reprise si une autre reste ouverte.
- Pour les vacances, contrôler l’heure de reprise du planning et le profil prévu à cette heure.

La comparaison porte sur les ordres attendus. Elle ne permet pas de déduire une économie d’énergie.

## 4. Confier une pièce à Climate Manager

1. Attendre la fin des ordres en cours. Noter la consigne réelle et le mode de la pièce.
2. Désactiver l’automatisation de cette pièce. Vérifier aussi les scripts, badges et programmes du constructeur capables de reprendre le contrôle.
3. Vérifier la cible prévue avant de désactiver **Simulation**. Enregistrer pour la seule pièce pilote. En Auto, un ordre peut partir immédiatement.
4. Contrôler le retour du thermostat et la prochaine transition. Essayer une dérogation puis une reprise Auto avant de migrer les autres pièces.

Garder le blueprint et les anciens assistants pendant cette phase. Le panneau Climate Manager devient l’éditeur de référence pour les pièces migrées.

## Retour arrière

La suppression de l’entrée Climate Manager dans Home Assistant efface sa configuration et la mémoire des commandes. Pour revenir temporairement au blueprint, conserver l’intégration installée.

1. Réactiver **Simulation** dans Climate Manager pour la pièce concernée, enregistrer et vérifier son état.
2. Reporter dans les anciens assistants les changements de planning ou de profil que vous souhaitez conserver.
3. Réactiver l’automatisation d’origine et demander sa reprise Auto si nécessaire. Vérifier le mode et la consigne réellement signalés par le thermostat, en particulier après un arrêt sur ouverture.

Une commande déjà reçue par le thermostat reste susceptible de produire son effet après la bascule.

## En cas de panne du stockage

Lors de la première activation, Climate Manager enregistre d’abord la pièce avec le pilotage suspendu. Il doit ensuite mémoriser l’ordre avant de le transmettre. Si cette écriture échoue, l’interface affiche une erreur de journal et la pièce reste en Manuel. Vérifier le disque, la consigne physique et les automatismes concurrents avant de réactiver l’interrupteur pour repasser en **Auto**.

Après une panne sur une pièce déjà active, le disque peut encore contenir la dernière décision écrite avec succès. Ne pas compter sur la persistance d’une dérogation si le stockage est en défaut. Vérifier les pièces concernées avant tout redémarrage.
