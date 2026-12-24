# Climate Manager

## 1.0.0-dev.2

### Nouvelle icône

<img src="https://raw.githubusercontent.com/zoic21/ha-climate-manager/1.0.0-dev.2/custom_components/climate_manager/brand/icon.png" width="64" height="64" alt="Flamme orange et flocon bleu">

Climate Manager fournit désormais sa propre icône à Home Assistant. La flamme et le flocon s’affichent sur fond clair ou sombre, en résolution standard et haute définition.

La mise à jour depuis `1.0.0-dev.1` conserve vos réglages. Le pilotage reste limité au chauffage.

[Voir la modification dans la PR #8](https://github.com/zoic21/ha-climate-manager/pull/8)

## 1.0.0-dev.1

Première préversion de Climate Manager pour tester le pilotage du chauffage pièce par pièce dans Home Assistant 2026.12.3.

### À tester

- Créez et renommez les profils de chaque pièce. Associez-les aux périodes hors créneau, à la nuit, aux absences et aux vacances.
- Programmez la semaine et ses variantes avec les conditions de Home Assistant. La couleur indique la température et les hachures repèrent les périodes hors créneau.
- Vérifiez les ouvertures de fenêtres, les dérogations manuelles, le forçage d’un profil et la reprise avant un retour de vacances.
- Consultez le détail des décisions dans l’onglet Analyse. Exportez et restaurez les réglages de la maison en YAML.

### Avant le premier essai

**Commencez par une seule pièce et désactivez son ancien automatisme avant de confirmer l’enregistrement.** La pièce démarre en Auto et peut recevoir immédiatement une consigne. Cette version pilote uniquement le chauffage. Un appareil réversible peut démarrer en mode chaud.

Version de développement sous licence MIT. Les formats de configuration peuvent encore évoluer sans migration.

[Installation et configuration](https://github.com/zoic21/ha-climate-manager/blob/1.0.0-dev.1/README.md) · [Signaler un problème](https://github.com/zoic21/ha-climate-manager/issues)
