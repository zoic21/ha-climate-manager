# Climate Manager

## 1.6.0-dev.4

Préversion du 2 janvier 2027 · Comprendre la consigne dans une plage

- Dans **Analyse → Détail de la décision**, ouvrez **Ajustement de la consigne** pour voir l’effet du froid et du soleil, même quand la consigne reste à la cible.
- Le dépliant indique le bilan sur une heure, la correction déjà appliquée, le seuil de changement et la raison du maintien ou du déplacement de la consigne. Il distingue les délais, les limites et les mesures manquantes.
- Les nouvelles décisions conservent le détail du calcul dans l’historique. Les anciennes restent consultables avec les informations enregistrées à l’époque.
- Dans le volet de la pièce, la pastille affiche le nom du profil et la jauge reste sans commentaire quand la consigne correspond à la cible.

Après la mise à jour, redémarrez Home Assistant et actualisez le panneau. Les réglages et l’apprentissage sont conservés.

## 1.6.0-dev.3

Préversion du 2 janvier 2027 · Profil et consigne dans le volet de la pièce

- Touchez la pastille centrée sous la consigne pour consulter son origine et la valeur relevée sur la vanne. Le nom de la règle apparaît sous celui du profil.
- En Auto, la jauge affiche les bornes du profil adaptatif et le motif de la correction. En Manuel, le profil en pause et sa plage restent visibles à titre indicatif.
- Les boutons **−** et **+** règlent la consigne manuelle de la pièce, même en dehors de la plage. Pour modifier la plage, ouvrez **Pièces → Profils** et réglez **Tolérance ±**. Le crayon a disparu du volet.

Après la mise à jour, redémarrez Home Assistant et actualisez le panneau. Les profils et l’apprentissage existants sont conservés.

## 1.6.0-dev.2

Préversion du 2 janvier 2027 · Plages de confort sur l’accueil

- Les tuiles des profils adaptatifs affichent les deux bornes sous l’onde de chauffe. Les consignes fixes et manuelles restent sans plage.
- Dans le volet d’une pièce, la jauge situe la consigne actuelle entre le minimum et le maximum. Le détail indique la correction liée au froid extérieur ou au soleil. L’onde orange signale la chauffe.
- Le nom du profil adaptatif conserve l’icône et la couleur choisies dans les réglages de la pièce.
- Le crayon ouvre deux roulettes **Cible** et **Marge** pour les administrateurs. Les bornes se mettent à jour avant l’enregistrement. Choisissez **Fixe** pour supprimer la marge.
- **Enregistrer** modifie le profil pour tous ses créneaux dans cette pièce. Les boutons **−** et **+** restent dédiés aux réglages manuels.

Après la mise à jour, redémarrez Home Assistant et actualisez le panneau. Les profils et l’apprentissage existants sont conservés.

## 1.6.0-dev.1

Préversion du 2 janvier 2027 · Soleil et plages de confort

- Dans **Configuration → Apprentissage thermique**, sélectionnez un capteur de **rayonnement solaire** en W/m². Climate Manager relit jusqu’à 14 jours d’historique et apprend séparément l’effet du soleil dans chaque pièce. Cet apport affine les prévisions et l’anticipation de la chauffe.
- Dans **Pièces → Profils**, essayez **20,5 °C ± 0,5 °C** sur le profil Confort. La consigne peut varier entre 20 et 21 °C selon la température extérieure et les apports solaires appris. Une tolérance à zéro conserve une consigne fixe.
- Les corrections météo demandent 15 minutes de tendance stable et sont espacées d’au moins 30 minutes. Elles respectent le pas du thermostat. Les commandes manuelles et les changements de profil gardent la priorité.
- Dans **Analyse → Détail de la décision**, retrouvez la plage du profil et le motif de la correction.

**Depuis la 1.5.0**, redémarrez Home Assistant puis actualisez le panneau. Les profils existants restent fixes. Gardez votre apprentissage et vérifiez que le capteur solaire est enregistré dans l’historique de Home Assistant.

## 1.5.0

Version stable du 2 janvier 2027

**Apprentissage thermique et anticipation**

- Le modèle apprend la vitesse de chauffe de chaque pièce, ses déperditions, l’inertie des radiateurs et la chaleur restituée après l’arrêt. Ces estimations affinent l’anticipation du planning et du retour de vacances.
- Dans **Analyse**, comparez les prévisions aux températures mesurées à 1 h, 2 h ou 4 h. Le diagnostic distingue la confiance en chauffage de la confiance en refroidissement.
- Ouvrez **Comprendre les niveaux de confiance** pour voir les conditions d’anticipation et le calcul du score en un seul geste. **Données techniques** affiche aussi toutes ses rubriques sans sous-menu.
- Les administrateurs peuvent recalculer l’apprentissage d’une pièce depuis son diagnostic ou utiliser **Tout recalculer** pour toutes les pièces.

**Sondes et vannes**

- Sélectionnez plusieurs sondes pour utiliser la moyenne des températures valides. Vous pouvez transmettre cette moyenne aux vannes compatibles dans **Réglages → Mesures**.
- Le capteur **Défaut de mesure** signale les sondes écartées et les échecs de transmission. Avec Alert Manager 2.19.0-dev.15 ou ultérieur, vous pouvez retrouver et remplacer les entités manquantes.

**Mise à jour**

- Depuis la 1.2.x, suivez d’abord les [étapes de migration vers la 1.3.0](https://github.com/zoic21/ha-climate-manager/releases/tag/1.3.0).
- Redémarrez Home Assistant et actualisez le panneau. Le nouveau modèle relit automatiquement jusqu’à 14 jours d’historique lors de sa première installation. Conservez l’apprentissage existant.
- Depuis la 1.5.0-dev.16, aucun recalcul n’est nécessaire.

## 1.5.0-dev.16

Préversion du 2 janvier 2027 · Diagnostic thermique

- Ouvrez **Données techniques** une seule fois pour voir toutes les rubriques disponibles. Les mesures après l’arrêt du chauffage, le sens des écarts et le bilan du recalcul n’ont plus de sous-menus.
- Le niveau de confiance reste lisible sur les deux cartes quand vous passez du chauffage au refroidissement ou inversement, y compris sur iPhone.
- Après la mise à jour, redémarrez Home Assistant et actualisez le panneau. Aucun recalcul de l’apprentissage n’est nécessaire.

## 1.5.0-dev.15

Préversion du 2 janvier 2027 · Diagnostic thermique par pièce

- Les cartes **Chauffage** et **Refroidissement** résument chacune le niveau de confiance, ce qu’il permet d’anticiper, la vitesse et le nombre de mesures retenues.
- **Détail des prévisions** affiche les écarts médians et le nombre de vérifications dans un tableau. L’autre carte se réduit à son titre et à son niveau de confiance.
- Dépliez **Score de confiance** pour comprendre le calcul ou **Données techniques** pour retrouver le sens des écarts, les mesures après l’arrêt et le bilan du recalcul.
- Après la mise à jour, redémarrez Home Assistant et actualisez le panneau. Aucun recalcul de l’apprentissage n’est nécessaire.

## 1.5.0-dev.14

Préversion du 2 janvier 2027 · Accès à l’analyse et actions du diagnostic thermique

- Sur le thermostat, l’icône **Analyse** ouvre les courbes de la pièce depuis le haut du volet, à droite de l’interrupteur **Auto / Manuel** et avant les réglages.
- Sur la page d’une pièce, la ligne **Détails** remplace les trois boutons de la carte **Apprentissage thermique** et ouvre le diagnostic.
- Les administrateurs retrouvent **Réinitialiser** à gauche et **Recalculer** à droite en bas du diagnostic de la pièce. La réinitialisation demande confirmation. Dans la liste des pièces, **Tout recalculer** reste visible en bas pendant le défilement.
- Après la mise à jour depuis la dev.12, redémarrez Home Assistant et actualisez le panneau. Aucun recalcul de l’apprentissage n’est nécessaire.

## 1.5.0-dev.12

Préversion du 2 janvier 2027 · Refroidissement après la chauffe et recalcul de toutes les pièces

- Le bouton **Tout recalculer** dans **Analyse → Apprentissage thermique** relit jusqu’à 14 jours pour toutes les pièces en une seule passe. Il indique le nombre de pièces traitées et signale les échecs éventuels.
- Pour estimer la chaleur encore diffusée après l’arrêt, le modèle utilise les chauffes de durée comparable dès que cinq observations sont disponibles.
- Le diagnostic précise si la température prévue est trop haute ou trop basse et si l’arrivée à la consigne est prévue trop tôt ou trop tard. Le tableau compare les prévisions faites juste après l’arrêt à celles faites après 30 minutes sans chauffe. Cette vérification supplémentaire ne change pas le poids du cycle dans le score.
- Après installation, redémarrez Home Assistant, actualisez le panneau et lancez **Tout recalculer** une fois. Conservez l’apprentissage existant. Les nouvelles indications dépendent de l’historique disponible.

## 1.5.0-dev.11

Préversion du 1er janvier 2027 · Confiance en chauffage et en refroidissement

- Les écarts à 30 minutes, à 60 minutes et à l’arrivée à la consigne comptent désormais dans le score. Après dix vérifications par indicateur, ils valent respectivement 15, 25 et 30 points. La quantité de mesures vaut alors 20 points et leur régularité 10.
- Le diagnostic distingue les vérifications manquantes, les écarts qui abaissent le score et le dépassement du seuil de 0,25 °C en fin de période. Chaque écart affiche son propre nombre de vérifications.
- Après la mise à jour, redémarrez Home Assistant et actualisez le panneau. Le score utilise les vérifications déjà enregistrées. Si les écarts apparaissaient dans le diagnostic, vous pouvez tester directement sans recalcul ni réinitialisation.

## 1.5.0-dev.10

Préversion du 1er janvier 2027 · Relecture du refroidissement en un seul passage

- Quand deux périodes voisines sont décalées, le recalcul récupère dès la première lecture la mesure manquante entre les deux. Une nouvelle lecture des mêmes données conserve le même historique.
- Cette préversion inclut le score progressif de confiance, les motifs des observations écartées et les écarts médians à 30 minutes, à 60 minutes et à l’arrivée à la consigne pour le chauffage et le refroidissement.
- Après la mise à jour, redémarrez Home Assistant et actualisez le panneau. Dans **Analyse**, choisissez **Recalculer** une fois par pièce puis ouvrez le diagnostic avec l’icône d’information. Inutile de réinitialiser l’apprentissage.

## 1.5.0-dev.9

Préversion du 1er janvier 2027 · Recalcul et précision des prévisions thermiques

- Le recalcul reprend les observations dans l’ordre chronologique. Il rapproche les périodes décalées de cinq minutes au maximum, protège les vérifications déjà acquises et indique pourquoi certaines observations sont écartées.
- En chauffage comme en refroidissement, le score donne progressivement plus de poids à la précision des prévisions, jusqu’à 70 % après dix vérifications. Au-delà de 0,25 °C d’erreur médiane, la confiance reste faible.
- Le diagnostic affiche les écarts médians à 30 et 60 minutes et l’écart en minutes sur l’heure d’arrivée à la consigne. Chaque indicateur précise le nombre de comparaisons disponibles.
- Pour tester, redémarrez Home Assistant après la mise à jour et actualisez le panneau. Le nouveau score s’applique aux données existantes. Dans **Analyse**, choisissez **Recalculer** une fois par pièce pour compléter les diagnostics avec les 14 derniers jours. Conservez l’apprentissage existant.

## 1.5.0-dev.8

Préversion du 1er janvier 2027 · Confiance progressive en chauffage et en refroidissement

- De la cinquième à la dixième prévision vérifiée, la précision prend progressivement plus de poids. Des prévisions fiables peuvent compenser des vitesses irrégulières, séparément pour le chauffage et le refroidissement.
- Le seuil de dispersion évolue progressivement autour de 0,10 °C d’erreur médiane. Au-delà de 0,25 °C, la confiance reste faible et bloque toute nouvelle anticipation pour le mode concerné.
- Dans **Analyse**, le diagnostic thermique et l’infobulle affichent l’erreur médiane avec jusqu’à quatre décimales pour distinguer les valeurs proches des seuils.
- Après la mise à jour, redémarrez Home Assistant et actualisez le panneau. Le calcul utilise directement les observations et les vérifications déjà enregistrées. Aucune réinitialisation ni relecture de l’historique n’est nécessaire.

## 1.5.0-dev.7

Préversion du 1er janvier 2027 · Diagnostic thermique et recalcul du refroidissement

- Dans **Analyse**, l’icône d’information de la liste des apprentissages et de la fiche de chaque pièce ouvre le diagnostic à droite sur ordinateur et en bas sur mobile.
- Les sections **Chauffage** et **Refroidissement** expliquent séparément une confiance faible. Elles détaillent les mesures exploitables, les prévisions vérifiées, l’erreur médiane et la dispersion corrigée dès que ces valeurs sont disponibles.
- **Recalculer** applique désormais aussi les mesures de refroidissement retrouvées dans les 14 derniers jours, sans compter deux fois une même période. Le bilan du dernier recalcul distingue les observations retrouvées de celles effectivement recalculées et reste disponible après redémarrage.
- Pour tester, redémarrez Home Assistant après la mise à jour, actualisez le panneau puis choisissez **Recalculer** une fois par pièce à vérifier. Conservez l’apprentissage existant.

## 1.5.0-dev.6

Préversion du 1er janvier 2027 · Confiance des prévisions de chauffe et de refroidissement

- Climate Manager tient compte de l’arrondi estimé des sondes pour évaluer la régularité des petites variations de température. Cette correction s’applique aussi aux mesures déjà enregistrées.
- Dès cinq prévisions vérifiées, la confiance tient compte de l’écart médian entre les températures prévues et mesurées. Le calcul retient jusqu’à dix comparaisons récentes par mode. Au-delà de 0,25 °C d’écart médian en chauffe, la confiance reste faible et aucun nouveau départ anticipé ne se déclenche.
- Dans **Analyse**, touchez ou survolez les barres à côté de **En direct** pour voir l’explication et, dès qu’ils sont disponibles, l’écart médian et le nombre de comparaisons. La liste des pièces distingue **Chauffe** et **Refroidissement**.
- Les alertes de pilotage se déplient sous le graphique, avec ou sans prévision. La consigne reste en pointillés orange dans les deux vues.
- Après installation, redémarrez Home Assistant et actualisez le panneau. Conservez l’apprentissage existant. Les nouvelles comparaisons se font automatiquement au fil des cycles.

## 1.5.0-dev.5

Préversion du 1er janvier 2027 · Prévisions et confiance par pièce

- Dans **Analyse → Prévision**, choisissez **1 h**, **2 h** ou **4 h**. Le bandeau affiche l’écart moyen de la journée. Touchez la courbe pour comparer une mesure à la prévision puis la croix pour retrouver la moyenne.
- Les alertes de pilotage sont regroupées sous le graphique en mode prévision. Choisissez une alerte pour retrouver la décision correspondante.
- La confiance apparaît sous l’heure d’arrivée prévue. Touchez-la pour lire l’explication. Elle est dépliée par défaut quand la confiance est faible.
- La liste **Apprentissage** reste accessible une fois toutes les pièces prêtes. Elle distingue la confiance en chauffe et au repos. Un tiret indique qu’il manque des mesures.
- Le pilotage et l’historique d’apprentissage sont conservés. Après installation, redémarrez Home Assistant et actualisez le panneau.

## 1.5.0-dev.4

Préversion du 1er janvier 2027 · Défilement et modification des réglages

- Dans **Analyse**, la page conserve sa position pendant les actualisations et les recalculs. En revenant sur la même pièce dans la même session Home Assistant, vous retrouvez la tuile ouverte et la durée de prévision choisie.
- Sur mobile, **Enregistrer** flotte au-dessus du contenu. La dernière ligne reste accessible en fin de liste.
- Fermez un volet avec la croix, la touche **Échap** ou un glissement vers le bas sur mobile pour mettre à jour le brouillon. **Enregistrer** applique les modifications. Pensez à enregistrer avant de quitter Climate Manager.
- En cas d’erreur, vous pouvez corriger la saisie ou choisir **Abandonner la saisie** sans perdre le reste du brouillon. Pour reprendre une semaine, choisissez explicitement la pièce source.
- Après installation, redémarrez Home Assistant et actualisez le panneau.

## 1.5.0-dev.3

Préversion du 1er janvier 2027 · Comprendre l’apprentissage thermique

- Dans **Analyse**, les trois tuiles sont repliées par défaut. Touchez une tuile pour l’ouvrir, puis touchez-la à nouveau pour la refermer. Une seule peut être ouverte à la fois.
- **Chauffe** indique la vitesse nette à pleine puissance. Le détail sépare l’apport du radiateur et les pertes quand le modèle le permet, puis présente les montées observées et les dernières anticipations.
- **Déperditions** affiche la perte estimée selon les températures intérieure et extérieure. Les barres bleues permettent de la comparer aux baisses mesurées sans chauffage.
- **Inertie** donne le temps nécessaire pour atteindre 63 % de la puissance à froid. La courbe de démarrage et les mesures après l’arrêt sont séparées.
- Un tiret signale une valeur inconnue. La carte précise pourquoi la confiance est faible. Le pilotage et l’historique d’apprentissage sont conservés.
- Après installation, redémarrez Home Assistant et actualisez le panneau.

## 1.5.0-dev.2

Préversion du 1er janvier 2027 · Comparer la prévision à la température mesurée

- Dans **Analyse**, ouvrez une pièce puis touchez **Prévision** pour superposer la courbe violette à la température mesurée. Choisissez un recalcul toutes les **1 h**, **2 h** (par défaut) ou **4 h**.
- Chaque changement de consigne relance la prévision depuis la température mesurée à cet instant. Entre deux changements, le modèle repart du dernier relevé connu à chaque échéance. Les cercles indiquent ces départs.
- Déplacez le curseur pour lire les températures, leur écart et l’heure du calcul. L’écart absolu moyen inclut la dernière mesure de chaque période avant le nouveau départ.
- Les prévisions passées sont reconstituées à partir de l’historique disponible au début de chaque période. La courbe peut être incomplète si des mesures manquent. Cette comparaison ne change ni l’apprentissage ni le pilotage.
- Après installation, redémarrez Home Assistant et actualisez le panneau. Conservez l’apprentissage existant.

## 1.5.0-dev.1

Préversion du 1er janvier 2027 · Apprentissage thermique et anticipation

- Le nouveau modèle estime par pièce la puissance de chauffe, les déperditions, l’inertie au démarrage et la chaleur restituée après l’arrêt. Avec la sonde extérieure, il apprend aussi comment la puissance varie selon le froid.
- Le planning et le retour automatique de vacances tiennent compte de l’évolution de la pièce avant le démarrage. Une correction progressive compense les avances ou retards qui se répètent pour une même consigne. Les limites d’avance et les priorités de pilotage restent en place.
- À la mise à jour, Climate Manager relit automatiquement jusqu’à 14 jours d’historique Home Assistant et complète les mesures locales. Les anciennes anticipations restent consultables. Aucun nouveau réglage à saisir.
- Dans **Analyse**, ouvrez **Chauffe** et **Inertie** pour suivre les paramètres appris. Les barres par tranche restent disponibles pour comparer les mesures.
- Après installation, redémarrez Home Assistant et actualisez le panneau. Laissez la relecture se terminer sans réinitialiser l’apprentissage.

## 1.4.0-dev.2

Préversion du 1er janvier 2027 · [Sondes externes et vannes](https://github.com/zoic21/ha-climate-manager/issues/11)

- Dans **Réglages → Mesures**, sélectionnez une ou plusieurs sondes par pièce. Climate Manager fait la moyenne des mesures valides. L’âge maximal est réglable, avec 60 minutes par défaut. La sonde existante reste sélectionnée.
- Activez la transmission si vos vannes disposent d’une entrée de température externe en °C. Choisissez la source externe dans l’intégration de chaque vanne puis renseignez ses entités `number`. L’option est désactivée par défaut.
- Les vannes reçoivent la mesure au pas accepté et un rappel toutes les 30 minutes. Sans mesure valide, les envois cessent. Ils reprennent dès le retour d’une sonde, même à température identique.
- Retrouvez la moyenne dans **Température ambiante** et les sondes exclues ou les vannes en échec dans **Défaut de mesure**. Les consignes et le mode Auto ou Manuel restent indépendants de la transmission.
- Après installation, redémarrez Home Assistant et actualisez le panneau. Depuis la 1.2.x, suivez d’abord [les étapes de migration de la version 1.3.0](https://github.com/zoic21/ha-climate-manager/releases/tag/1.3.0).

## 1.4.0-dev.1

Préversion du 1er janvier 2027.

- Avec Alert Manager 2.19.0-dev.15 ou ultérieur, retrouvez les entités manquantes dans vos pièces, règles, plannings et réglages de vacances. Vous pouvez aussi remplacer la sonde extérieure ou un contact d’ouverture.
- Vérifiez les utilisations cochées avant de confirmer. Une pièce réaffectée à un autre thermostat repasse en Auto et peut envoyer une consigne immédiatement.
- Les consignes restent alignées dans la vue des profils et dans la fiche de la pièce, même si le nom d’un profil occupe deux lignes.
- Depuis la 1.2.x, suivez d’abord [les étapes de migration de la version 1.3.0](https://github.com/zoic21/ha-climate-manager/releases/tag/1.3.0).

## 1.3.0

**Avant la mise à jour**

- **Depuis la 1.2.x**, faites une sauvegarde complète de Home Assistant. Installez d’abord la [1.3.0-dev.2](https://github.com/zoic21/ha-climate-manager/releases/tag/1.3.0-dev.2), puis redémarrez Home Assistant pour convertir les modes maison en règles communes. Vérifiez les règles dans **Configuration** avant d’installer la 1.3.0. La 1.3.0 ne lit pas directement le stockage de la 1.2 ni ses fichiers YAML v3.
- **Depuis une préversion 1.3.0**, passez directement à la version stable.
- Après installation, redémarrez Home Assistant, actualisez le panneau et conservez un nouvel export YAML. L’export utilise le format v7. L’import accepte les versions 4 à 7.

**Planning, règles et vacances**

- Créez des profils personnalisés et des règles communes à plusieurs pièces avec des exceptions. Les règles propres à chaque pièce restent prioritaires sur les règles communes.
- Les règles démarrent immédiatement et peuvent rester actives pendant une durée minimale. Vérifiez celles qui utilisaient un délai de déclenchement. Hors créneau, sans règle ni dérogation, Climate Manager laisse la vanne en l’état au lieu d’appliquer un profil de repli.
- Le mode vacances peut anticiper le retour automatiquement ou avec une avance fixe. Il permet de reprendre le planning même si la maison est encore en mode Absent.

**Utilisation quotidienne**

- L’accueil affiche la température mesurée en bas à droite. Touchez le nom d’une pièce pour retrouver l’humidité, les commandes et la frise du jour.
- Dans **Pièces**, comparez les plannings et ajustez les consignes par pièce ou par groupe. Dans **Analyse**, sélectionnez une heure sur le graphique pour comprendre la consigne appliquée.
- Les onglets, les cartes et les volets suivent le thème clair ou sombre de Home Assistant et les réglages du thème Signature. Les modifications conservent la position de défilement.
- Les envois aux vannes sont échelonnés. Une vanne qui se reconnecte en mode Auto retrouve la consigne du moment. L’attribut `error_code` signale une commande non confirmée avec la valeur `command_unconfirmed`.

## 1.3.0-dev.31

**L’orange de Climate Manager en thème clair et sombre**

- Les onglets actifs, les boutons, les champs sélectionnés et les bordures des volets reprennent l’orange de Climate Manager. La teinte s’adapte au thème sans modifier le reste de Home Assistant.
- Les profils sans couleur prédéfinie ou personnalisée et les règles à température fixe utilisent désormais l’orange par défaut sur l’accueil. Les couleurs choisies pour les profils et le bleu du refroidissement sont conservés.

## 1.3.0-dev.30

**Des tuiles plus aérées sur l’accueil**

- La consigne reste au centre. Le profil actif et la température mesurée partagent la dernière ligne, à gauche et à droite. Sur mobile, les tuiles mesurent 140 px de haut.
- Les règles à température fixe affichent directement leur nom sur la tuile, par exemple « Séchage du linge ». Le libellé complet et l’humidité restent disponibles dans la fiche de la pièce.
- Sur grand écran, l’heure de fin du profil reste visible sur la tuile. Sur mobile, touchez le nom de la pièce pour la consulter.
- Sur ordinateur, la touche Échap permet de fermer le volet même si la sonde sélectionnée au clavier devient indisponible.

## 1.3.0-dev.29

**Frise horaire et personnalisation des profils**

- Dans le détail d’une pièce, l’heure reste sur une seule ligne aux deux extrémités de la frise, même sur mobile.
- Pour créer ou modifier un profil, choisissez une couleur dans la palette de Home Assistant ou saisissez un code hexadécimal. Les couleurs existantes sont conservées.
- Sur mobile, le choix de la couleur se trouve sous celui de l’icône. L’aperçu en double a été retiré.

## 1.3.0-dev.28

**Un volet de décision sans décalage et un pilotage plus fiable**

- Dans **Analyse**, le volet **Détail de la décision** se superpose au graphique comme les autres volets. Vous pouvez ajuster sa largeur sans déplacer la page. Le texte `null` n’apparaît plus quand aucune autre règle n’est à afficher.
- Le déplacement du curseur conserve les courbes et l’onde de chauffe. La sélection au clavier garde le focus sur le profil. Le graphique reste utilisable pendant l’actualisation de l’historique.
- Le planning et l’anticipation de chauffe tiennent compte de l’heure supprimée au printemps et de l’heure répétée à l’automne.
- L’apprentissage thermique interrompt le cycle après plus de 45 minutes sans mesure de la sonde d’ambiance, même si la vanne continue de communiquer.
- Un horaire invalide fourni par Home Assistant ne bloque plus le calcul des prochaines échéances. La règle est réévaluée dès que l’horaire est corrigé.

## 1.3.0-dev.27

**Comprendre une décision directement depuis le graphique**

- Dans **Analyse**, touchez un instant du graphique ou un profil. La carte sous le graphique explique la consigne à cet instant. Si une règle la modifie, vous voyez la valeur prévue et celle retenue. Un triangle signale les défauts de pilotage sur la courbe.
- **Détail de la décision** remplace les deux raccourcis vers les règles et le journal. Les flèches du volet parcourent chaque décision enregistrée, même quand plusieurs se suivent dans la même minute. Le curseur du graphique suit la sélection.
- Sur la vue de toutes les pièces, touchez **Apprentissage** pour consulter les états. Le compteur disparaît quand toutes les pièces ont terminé leur apprentissage. Une chauffe insuffisante reste signalée sur la tuile concernée.
- Sur la fiche du jour, **En direct** distingue la prévision actuelle de la décision consultée dans le passé.

## 1.3.0-dev.26

**Régler les consignes par pièce ou par groupe**

- Dans **Pièces → Profils**, touchez une température pour la modifier ou le nom de la pièce pour ouvrir sa fiche. **Tous** affiche les tuiles avec les icônes et les couleurs personnalisées.
- Sélectionnez **Nuit** ou un autre profil pour regrouper les pièces par consigne. Le crayon ouvre un volet où vous pouvez exclure des pièces et vérifier chaque changement. **Appliquer** met à jour le brouillon. **Enregistrer** confirme les modifications.
- **Pièces** s’ouvre sur les plannings. La fiche de la pièce affiche directement ses règles. Les raccourcis en double ont été retirés.
- Le volet du thermostat regroupe les réglages et le planning et affiche l’état des ouvrants configurés.
- Dans **Analyse**, déplacez le curseur sur l’onde de chauffe pour retrouver les pièces qui chauffaient ensemble. La fiche d’une pièce présente les détails de l’apprentissage sous les trois indicateurs et l’heure d’arrivée à la consigne quand elle peut être estimée.

## 1.3.0-dev.25

**Les profils et le planning dans la même fiche**

- Dans **Pièces**, choisissez **Profils** ou **Plannings** pour comparer les pièces. Les deux vues ouvrent la même fiche. Les anciens liens vers les plannings restent utilisables.
- Touchez un profil pour modifier sa consigne, son icône ou sa couleur dans le volet. Après validation, les créneaux concernés affichent la nouvelle valeur. **Enregistrer** applique le brouillon de la pièce et du planning en une fois.
- Touchez une journée pour modifier ses créneaux. Les variantes et les copies de journée ou de semaine utilisent aussi le volet.
- Sur écran étroit, les jours consécutifs identiques sont regroupés. Le volet précise les jours que vous modifiez ensemble. Utilisez **Voir les 7 jours** pour modifier un seul jour.

## 1.3.0-dev.24

**Une chronologie pour comprendre le chauffage de chaque pièce**

- Dans **Analyse**, suivez la température, la consigne, les périodes de chauffe et les profils sur la même échelle de temps. Touchez **Humidité** pour afficher sa courbe séparément.
- Touchez le graphique ou un profil pour comprendre la consigne à cet instant. Le **Journal des décisions** regroupe les décisions identiques et permet de consulter chaque relevé. Les administrateurs peuvent ouvrir **Voir les règles** pour vérifier les conditions.
- Les vitesses de chauffe et de refroidissement et l’inertie se lisent sous le graphique. Chaque valeur donne accès à son détail.
- Sur ordinateur et tablette en mode large, la fiche du thermostat s’ouvre dans le volet latéral. La frise conserve l’historique même sans changement prévu et réunit les périodes identiques de part et d’autre de l’heure actuelle.

## 1.3.0-dev.23

**Copie de l’apparence des profils et retour dans Home Assistant**

- Dans **Pièces → Profils**, choisissez une icône et une couleur, puis touchez **Appliquer aux autres pièces**. Le bouton indique combien de pièces ont un profil du même nom. Chaque pièce garde sa consigne. Vous pouvez annuler la copie avant de toucher **Valider**, puis **Enregistrer**.
- Pour les comptes non administrateurs, la flèche de retour de Home Assistant est de nouveau disponible en haut à gauche de **Vue d’ensemble** et d’**Analyse**, y compris sur tablette.

## 1.3.0-dev.22

**La consigne relevée et le planning sur une même frise**

- Dans la fiche d’une pièce, consultez à gauche de l’heure actuelle les consignes que la vanne a signalées à Home Assistant. À droite, retrouvez les créneaux prévus. Les périodes sans historique sont grisées.
- Dans **Pièces → Profils**, personnalisez l’icône et la couleur de chaque profil. L’aperçu se met à jour pendant la saisie et vos choix restent associés au profil après un renommage.
- Sur l’accueil, les pièces au repos ont une icône gris bleuté et des traits plus discrets. Le mode **Manuel** apparaît en ambre avec le temps restant lorsqu’il est connu.
- La consigne réagit aux appuis sur **−** et **+**. L’onde accompagne en douceur le début et la fin de la chauffe. Les animations peuvent être réduites dans les réglages de l’appareil.

## 1.3.0-dev.21

**La journée du thermostat en un coup d’œil**

- Ouvrez une pièce pour retrouver la température et l’humidité sous son nom, le bouton **Auto / Manuel** en haut à droite et l’onde de chauffe sous la consigne.
- Si un changement est prévu, touchez un créneau de la journée pour consulter ses horaires, son profil et sa température. Touchez-le à nouveau pour revenir au prochain changement. Sinon, la fiche affiche un résumé compact.
- Touchez le profil actif pour voir l’origine de la consigne et la valeur relevée sur la vanne. En **Manuel**, la fiche indique **Planning en pause** et affiche le temps restant si une durée est définie.
- Si la vanne est hors ligne, la fiche affiche l’erreur et la consigne prévue lorsqu’elle est connue. Les boutons de réglage disparaissent jusqu’au retour de la vanne.

## 1.3.0-dev.20

**Une onde sous la consigne**

- Pendant la chauffe ou le préchauffage, les traits sous la consigne forment une onde orange. Elle remplace la flamme sur l’icône de la pièce.
- Faites glisser la consigne horizontalement pour déployer la réglette. La valeur s’affiche pendant le geste et seul le réglage final est envoyé au relâchement. Les boutons **−** et **+** restent compacts.
- Un appui court sur la consigne ouvre toujours la fiche du thermostat. Touchez le nom de la pièce ou le message d’erreur pour lire le détail dans Home Assistant.

## 1.3.0-dev.19

**Fiche de pièce native Home Assistant**

- Le détail d’une pièce utilise la même fenêtre que les fiches d’entité de Home Assistant. Elle apparaît en bas sur mobile, avec fermeture par glissement, et au centre sur grand écran.
- Les mesures et la consigne se mettent à jour sans rouvrir la fenêtre. Les commandes et les raccourcis **Réglages**, **Planning** et **Analyse** restent disponibles selon les droits du compte.

## 1.3.0-dev.18

**Profils en couleur et accès à Analyse**

- L’icône et le nom du profil en bas à gauche reprennent les couleurs de l’onglet **Pièces**. L’heure de fin reste neutre.
- Touchez le nom ou le bas d’une tuile, puis **Analyse**, pour ouvrir directement l’historique de la pièce.
- Les comptes non administrateurs, y compris en lecture seule, peuvent consulter l’onglet **Analyse** selon leurs droits Home Assistant. Les réglages, les plannings, le détail des règles et les actions de maintenance de l’apprentissage restent réservés aux administrateurs.

## 1.3.0-dev.17

**Un code stable pour les défauts de pilotage**

- Les capteurs **Origine de la consigne** et **Défaut de pilotage** de chaque pièce exposent l’attribut `error_code`. L’attribut `error` conserve le message lisible.
- Dans Alert Manager, comparez `error_code` à `command_unconfirmed` pour surveiller une consigne non confirmée. Le code reste identique pendant les relances et revient à `null` à la confirmation.
- Le défaut apparaît actuellement après 2 minutes. Un délai de 13 minutes dans Alert Manager déclenche donc l’alerte environ 15 minutes après l’ordre initial.

Redémarrez Home Assistant après la mise à jour. Les règles qui utilisent encore le texte du message restent compatibles.

## 1.3.0-dev.16

**Vue d’ensemble compacte**

- L’accueil affiche deux pièces par ligne sur mobile et trois sur grand écran. Température, humidité et boutons **−** et **+** restent directement accessibles.
- Touchez l’icône de la pièce pour changer de mode. Les flèches vertes indiquent **Auto**, la main jaune **Manuel**. La flamme apparaît à droite uniquement pendant la chauffe ou le préchauffage.
- L’heure de fin du créneau s’affiche à côté du profil quand elle est connue. Une alerte remplace cette ligne en cas de problème, sans agrandir la tuile.
- Touchez le nom ou la ligne du bas pour retrouver le nom complet, les détails du défaut, le planning du jour et les commandes de la pièce. Les administrateurs y retrouvent aussi **Réglages** et **Planning**.

## 1.3.0-dev.15

**Mode vacances et reprise du planning**

- Ouvrez **Configuration → Configurer le mode vacances**. Choisissez un assistant Home Assistant avec date et heure, les conditions facultatives, un profil commun et les exceptions par pièce.
- En **Automatique**, chaque pièce vise la température prévue à l’arrivée selon son apprentissage, avec un maximum de 4 h d’avance. Sans prévision fiable, la pièce attend l’heure du retour. En **Fixe**, choisissez l’avance en minutes.
- La règle **Absent** peut rester active. Les pièces concernées reprennent le planning et ignorent les règles communes jusqu’à la fin des conditions ou au plus tard 4 h après le retour prévu. Les ouvertures, les dérogations manuelles, les profils forcés et les règles locales gardent leur priorité.
- Un redémarrage conserve le retour en cours ou déjà terminé. Pour le prochain séjour, changez la date de retour.

Redémarrez Home Assistant après la mise à jour. Le nouveau mode est facultatif. Si une ancienne règle **Vacances** assure déjà ce rôle, désactivez-la en configurant le nouveau mode. Conservez votre règle **Absent**.

## 1.3.0-dev.14

**Envois échelonnés et relances des vannes**

- Lorsque plusieurs vannes doivent changer de consigne, la première reçoit son ordre immédiatement. Climate Manager attend ensuite entre 1 et 2 secondes, au hasard, entre deux vannes. Il vérifie à nouveau la consigne et le mode de la pièce avant chaque envoi.
- Si la vanne ne confirme pas, les relances ont lieu après 30 s, 90 s, 3 min, 5 min et 10 min, puis toutes les 15 min. L’alerte reste visible à partir de 120 s. Si la vanne est déjà en mode chauffage, les relances envoient uniquement la température.
- Une confirmation, un passage en Manuel ou la fin de la consigne annule les relances correspondantes. Un redémarrage conserve la dernière relance.

Redémarrez Home Assistant après la mise à jour. Aucun réglage supplémentaire n’est nécessaire.

## 1.3.0-dev.13

**Reprise automatique après une perte de liaison avec la vanne**

- Une pièce en Auto reste en Auto lorsque la vanne revient avec une autre consigne ou à l’arrêt. Après 30 secondes de stabilisation, Climate Manager réévalue le planning, les règles et les ouvrants. Il envoie la consigne du moment uniquement si nécessaire.
- Une dérogation manuelle suit toujours la durée choisie. Un réglage explicite dans Home Assistant pendant la reconnexion reste prioritaire.

Redémarrez Home Assistant après la mise à jour. Si une pièce est déjà passée en Manuel par erreur, réactivez **Auto** une fois pour reprendre le pilotage.

## 1.3.0-dev.12

**Ajuster le planning en moins d’étapes**

- Lors de la division d’un créneau, choisissez directement le profil ou la température de la seconde plage. La consigne actuelle est proposée par défaut.
- Pour décaler la limite entre deux créneaux contigus, indiquez une seule heure et vérifiez les deux plages avant de valider. Les périodes libres sont préservées.
- Avant de reprendre la semaine d’une autre pièce, consultez la liste complète des profils manquants dans la pièce de destination. La copie reste bloquée jusqu’à leur création.
- **Enregistrer** applique les modifications du planning à la pièce.

Le panneau protège mieux les brouillons et signale les échecs de commande du thermostat. Après un échec, vérifiez le mode et la consigne de la pièce. Les retours tardifs des thermostats sont mieux distingués des interventions manuelles.

**Mise à jour** — Redémarrez Home Assistant puis actualisez le panneau. Depuis la 1.2, installez d’abord la **1.3.0-dev.2** et redémarrez Home Assistant.

## 1.3.0-dev.11

- Un seul champ **Durée minimale** remplace les deux délais dans les règles communes et les règles de pièce. La règle démarre immédiatement. Avec 10 min de durée minimale, une condition vraie pendant 2 min garde la règle active 10 min au total. Une condition vraie pendant 30 min la garde active 30 min.
- Le décompte part de la première activation. Une fluctuation de la mesure ne le prolonge pas. Les règles plus prioritaires et les protections des ouvrants gardent la priorité. **Analyse** indique quand la durée minimale maintient une règle.
- **Migration automatique** — L’ancien délai **Arrêter après** devient la durée minimale. **Appliquer après** disparaît. Si seul ce délai était configuré, la durée minimale vaut 0 min. Vérifiez les règles qui utilisaient ce filtre. Les règles, leur ordre, les profils et les exceptions sont conservés. Depuis la dev.9 ou la dev.10, le fichier d’origine est sauvegardé avec le suffixe `.v8.bak`.
- En YAML, utilisez `min_duration` de 0 à 1 440 minutes entières. Les nouveaux exports utilisent le format v7. Les exports v4 à v6 restent importables. Le panneau utilise l’API v9.

**Mise à jour** — Redémarrez Home Assistant puis actualisez le panneau. Depuis la 1.2, installez d’abord la **1.3.0-dev.2** et redémarrez Home Assistant.

## 1.3.0-dev.10

- Dans une règle commune ou une règle de pièce, ouvrez le menu **⋮** en haut à droite puis choisissez **Modifier en YAML**. Vous pouvez éditer la règle entière, y compris les conditions, les consignes, les exceptions et les délais.
- **Modifier visuellement** ramène au formulaire. En cas d’erreur, l’éditeur conserve votre texte pour le corriger. **Valider** met à jour le brouillon et **Enregistrer** applique les modifications.
- Cette version conserve les règles et les réglages de la dev.9. Depuis la dev.8, les dates de retour existantes deviennent des conditions Home Assistant modifiables dans les deux éditeurs. L’anticipation reste réservée au planning.

**Mise à jour** — Redémarrez Home Assistant puis actualisez le panneau. Depuis la 1.2, installez d’abord la **1.3.0-dev.2** et redémarrez Home Assistant.

## 1.3.0-dev.9

- L’anticipation intelligente s’applique uniquement aux créneaux du planning. La date de retour et l’avance fixe par pièce disparaissent des réglages. Une règle commune active suspend l’anticipation. Les statistiques d’anticipation conservent les essais du planning et excluent les anciens retours de vacances. L’apprentissage thermique des pièces est conservé.
- Les règles existantes conservent leur priorité, leurs profils, leurs exceptions et leurs délais. Chaque date configurée devient une condition Home Assistant **Avant la date de retour**, modifiable dans la règle. Une date passée ou indisponible rend cette condition fausse. La vérification se fait à la minute et à chaque changement de l’entité. Le délai **Arrêter après** s’applique aussi à cette condition.
- Si les règles **Vacances** à 15 °C et **Absent** à 16 °C se suivent, la consigne passe directement à 16 °C à la fin des vacances si le mode **Absent** est toujours actif.
- Le stockage v8 conserve une sauvegarde de la configuration précédente (`.v7.bak` depuis la dev.8). Les exports YAML v4 et v5 restent importables. Les nouveaux exports utilisent le format v6 et le panneau utilise l’API v8.

**Mise à jour** — Redémarrez Home Assistant puis actualisez le panneau. Depuis la 1.2, installez d’abord la **1.3.0-dev.2** et redémarrez Home Assistant.

## 1.3.0-dev.8

- Dans **Analyse**, après une baisse de consigne, Climate Manager estime l’heure d’arrivée même si certaines tranches de refroidissement manquent. Il utilise la vitesse médiane de la pièce pour ces seules tranches et indique **Confiance faible**. Une vitesse mesurée à zéro ou une température extérieure supérieure ou égale à la cible empêchent toujours la prévision.
- Pendant le refroidissement, la fiche de la pièce et son infobulle masquent les conseils de chauffe sur les derniers 0,5 °C. Le pilotage et les mesures apprises restent inchangés.

**Mise à jour** — Redémarrez Home Assistant puis actualisez le panneau. Depuis la 1.2, installez d’abord la **1.3.0-dev.2** et redémarrez Home Assistant.

## 1.3.0-dev.7

- Dans **Règles communes → Retour programmé**, vous pouvez choisir la date de retour dès que la liste apparaît. **Appliquer** s’active dès le premier choix et prend bien en compte la nouvelle date si vous modifiez un retour existant.
- Un test de non-régression vérifie sur ordinateur et sur mobile qu’un choix pendant l’ouverture de la liste remplace bien l’ancienne date. La configuration reste inchangée jusqu’à l’enregistrement.

**Mise à jour** — Redémarrez Home Assistant puis actualisez le panneau. Depuis la 1.2, installez d’abord la **1.3.0-dev.2** et redémarrez Home Assistant.

## 1.3.0-dev.6

- Dans les règles communes et celles des pièces, **Délais** distingue **Appliquer après** et **Arrêter après**. Le résumé indique quand la règle commence et quand elle s’arrête.
- À 0 min, l’effet est immédiat. Un exemple montre comment ignorer les changements trop courts. Dès que vous réglez un délai, le volet explique ce qui se passe si la situation s’inverse pendant le décompte.
- Si un retour est programmé, le volet rappelle que le délai d’arrêt ne prolonge pas la règle au-delà de la date de retour.
- Les réglages existants et le fonctionnement du chauffage restent inchangés.

**Mise à jour** — Redémarrez Home Assistant puis actualisez le panneau. Depuis la 1.2, installez d’abord la **1.3.0-dev.2** et redémarrez Home Assistant.

## 1.3.0-dev.5

- Dans les règles communes et celles des pièces, **Délais** et **Donnée indisponible** ont chacun leur ligne. Le volet explique quand la règle s’active ou s’arrête et ce que fera le thermostat si une donnée manque. Les réglages existants sont conservés.
- Le premier changement d’interrupteur dans une pièce signale immédiatement les modifications non enregistrées et permet de les annuler.
- Une règle qui attend une donnée ne remet plus à zéro le délai d’activation d’une règle plus prioritaire. **Analyse** conserve le détail de cette attente.
- Sur une plage libre, la condition **Plage libre OU profil Éco** fonctionne dans les deux sens. Sans autre consigne, une règle de minimum à 19 °C laisse la vanne à 21 °C si elle est déjà réglée ainsi.
- Une réponse tardive de la vanne après une courte plage libre est reconnue pendant les 120 secondes suivant l’ordre initial. Les relances restent arrêtées pendant la plage libre.
- Pour un retour programmé, l’avance fixe ne met plus fin au mode Manuel quand l’apprentissage prévoit une chauffe plus tardive. Sans créneau à l’heure du retour, l’avance fixe rend la main au planning, même avec l’anticipation intelligente activée.

**Mise à jour** — Redémarrez Home Assistant puis actualisez le panneau. Depuis la 1.2, installez d’abord la **1.3.0-dev.2** et redémarrez Home Assistant.

## 1.3.0-dev.4

- Les plages libres n’imposent plus de profil. Sans règle applicable ni forçage, la vanne garde son réglage. Pour qu’elle passe en Éco à la fin d’un créneau, programmez un créneau Éco à sa suite. La protection des ouvrants reste active en Auto.
- Pour les règles communes et celles de chaque pièce, utilisez l’interrupteur en fin de ligne pour activer ou désactiver la règle. Elle reste modifiable et conserve sa place. Une règle désactivée ne surveille plus ses capteurs.
- Faites glisser la poignée numérotée pour réordonner les règles. L’ordre de la liste remplace le champ **Priorité**. Cliquez sur **Enregistrer** pour appliquer le nouvel ordre et les changements d’activation.
- Le menu **Options** disparaît. Dans **Délais et indisponibilité**, choisissez de passer à la règle suivante ou de suspendre l’envoi des consignes si une donnée manque.
- Dans une règle commune, choisissez **Conditions → ⋮ → Programmer un retour**. La date et l’heure apparaissent au-dessus des autres conditions. Touchez cette ligne pour modifier ou retirer le retour. Si la date est passée ou indisponible, le volet indique que la règle est ignorée.
- Le volet **Informations** disparaît des pièces. L’apprentissage reste accessible dans **Analyse**.
- Le journal des décisions réserve une place à l’heure et aux noms longs, y compris sur mobile.
- Dans **Analyse**, l’heure estimée d’atteinte de la consigne et le niveau de confiance apparaissent aussi pendant le refroidissement. La date est indiquée si l’arrivée est prévue un autre jour.
- La mise à jour conserve les profils, les règles, les plannings et l’apprentissage. Elle sauvegarde le stockage de la dev.3 dans un fichier `.v6.bak` avant conversion. L’API WebSocket passe en v7. L’export YAML passe en v5 et l’import accepte aussi la v4.

**Mise à jour** — Redémarrez Home Assistant puis actualisez le panneau. Si vous êtes encore en 1.2, installez d’abord la **1.3.0-dev.2** et redémarrez Home Assistant.

## 1.3.0-dev.3

- Dans **Règles communes → Pièces et consignes**, choisissez un profil commun et ne réglez que les exceptions. L’absence du profil dans une pièce est signalée sans bloquer l’enregistrement. La pièce passe à la règle suivante ou au planning.
- Dans **Pièces → Pilotage**, choisissez la durée d’une consigne manuelle. Par défaut, seul un changement de température automatique rétablit le suivi. Vous pouvez aussi fixer une durée en minutes ou conserver le Manuel jusqu’à une reprise explicite.
- La tuile affiche le temps restant. Un nouveau réglage relance le décompte et un redémarrage conserve l’échéance.
- Les règles communes perdent l’option de reprise Auto et la minute d’attente associée. Leurs délais configurés restent actifs. En cas de donnée manquante, les deux comportements possibles apparaissent directement dans **Options**.
- Au redémarrage, les pièces existantes utilisent la reprise au prochain changement de consigne. Les dérogations en cours, les règles et l’apprentissage sont conservés.
- Si Home Assistant recrée un thermostat, Climate Manager attend 30 secondes avant d’interpréter sa consigne. Une valeur provisoire de 5 °C ne met plus fin au mode Manuel.
- Un arrêt pendant l’écriture du journal ne comptabilise plus une commande qui n’a jamais été envoyée. Un fichier de pilotage contenant `null` est refusé pour éviter de repartir avec une configuration vide.
- **Analyse** tient compte des changements du planning même si un profil forcé maintient la même consigne.
- Les mises à jour locales ne sollicitent plus toutes les pièces. Les vitesses de chauffe sont réutilisées tant que les mesures restent identiques.

**Mise à jour** — Redémarrez Home Assistant puis actualisez le panneau. Le stockage de la **1.3.0-dev.2** est sauvegardé dans `.storage/climate_manager.<identifiant>.v5.bak` avant conversion. Si vous êtes encore en 1.2, installez d’abord la **1.3.0-dev.2** et redémarrez Home Assistant. Les conversions antérieures ont été retirées.

## 1.3.0-dev.2

- Dans **Analyse**, le message **Observation suspendue** et son motif restent visibles sous le statut, même lorsque les trois sections sont repliées.
- Une vitesse de chauffe de **0 °C/h** ne valide plus l’apprentissage. Il faut cinq montées distinctes dans les derniers 0,5 °C sous la consigne et une vitesse médiane positive sur cette tranche et sur l’ensemble des cycles.
- Les stagnations et les baisses restent dans l’historique et dans le calcul des vitesses. Elles ne comptent plus parmi les cinq montées nécessaires à l’anticipation pour chaque tranche traversée.

Redémarrez Home Assistant et actualisez le panneau. Le statut tient compte de l’historique existant sans recalcul manuel ni réinitialisation.

Si vous venez de la version 1.2, vérifiez les règles communes créées automatiquement dans **Configuration** et exportez votre configuration au nouveau format YAML v4.

## 1.3.0-dev.1

- Dans **Configuration → Règles communes**, choisissez vos conditions Home Assistant et les pièces concernées. Vous pouvez appliquer un profil à plusieurs pièces, choisir une température par pièce ou suivre le planning sans anticipation.
- Les règles de chaque pièce restent prioritaires sur les règles communes. **Analyse** indique comment la consigne passe du planning à la règle commune puis à la règle de la pièce.
- Dans **Options**, une règle commune peut reprendre le pilotage automatique après une minute de stabilité, suspendre les commandes si une donnée manque ou anticiper un retour programmé.
- Les nouvelles pièces démarrent avec **Confort** et **Éco**. Seul le profil hors créneau est obligatoire.

**Mise à jour depuis la 1.2** — Redémarrez Home Assistant puis actualisez le panneau. La configuration enregistrée est convertie automatiquement une seule fois. L’ancien fichier de pilotage est copié dans `.storage/climate_manager.<identifiant>.v4.bak`. Vérifiez les règles créées dans **Configuration**. Les associations sans mode configuré restent désactivées. Les réglages des pièces et l’historique thermique sont conservés.

**Sauvegardes** — L’import accepte uniquement le nouveau format YAML v4. Après le redémarrage, faites un nouvel export. L’API WebSocket passe en v6.

## 1.2.1

- À l’ouverture d’un volet, le bouton **Fermer** laisse le curseur dans le champ que vous venez de sélectionner. Vous pouvez saisir le nom d’un profil dès l’ouverture. Après **Valider**, le bouton **Enregistrer** apparaît si vous avez modifié le profil.

Après la mise à jour, redémarrez Home Assistant et actualisez le panneau.

## 1.2.0

- Dans **Analyse**, les boutons **Recalculer** et **Réinitialiser** restent visibles en bas de la carte **Apprentissage thermique**, même lorsque les trois sections sont repliées. Une confirmation reste nécessaire pour effacer les données d’une pièce.
- L’apprentissage distingue les montées en température du maintien près de la consigne. Il mesure la vitesse par tranche de 0,5 °C et affiche séparément la progression de l’apprentissage et la confiance dans la prévision.
- Dans **Pièces → Pilotage**, vous pouvez anticiper la chauffe pour atteindre la température souhaitée à l’heure prévue et avancer une baisse si l’inertie le permet. Les deux options sont désactivées par défaut. Sans estimation fiable, le planning conserve ses horaires.
- Le capteur **Chauffe insuffisante** signale les montées anormalement lentes. Les règles disposent de délais d’activation et de désactivation indépendants.
- Les volets latéraux reprennent la poignée et le redimensionnement d’Alert Manager.

Après la mise à jour, redémarrez Home Assistant et actualisez le panneau. **Aucune réinitialisation n’est nécessaire.** Climate Manager utilise jusqu’à sept jours d’historique de Recorder pour recalculer la chauffe si nécessaire. Si vous venez de la version 1.1, le réglage de la température d’eau est supprimé. La sonde extérieure reste facultative.

## 1.2.0-dev.20

- Au premier démarrage après la mise à jour, Climate Manager relit en arrière-plan les sept derniers jours de Recorder pour distinguer les montées en température du maintien dans les anciennes chauffes.
- Dans **Analyse**, ouvrez une pièce et dépliez **Chauffe**. Le bouton **Recalculer** relance la lecture pour cette pièce et indique combien de cycles ont été recalculés et combien de maintiens seuls ont été exclus.
- Les cycles hors période, incomplets ou en cours restent inchangés. Une copie de la série de chauffe est conservée avant remplacement. Le refroidissement, l’inertie et les protections de l’anticipation restent inchangés.

Redémarrez Home Assistant et actualisez le panneau. Le recalcul est automatique, sans réinitialisation.

## 1.2.0-dev.19

- Climate Manager distingue la montée en température du maintien près de la consigne. Après 30 minutes à consigne fixe, si les relevés restent à 0,2 °C ou moins de la cible et varient de 0,1 °C au maximum, le calcul retire le plateau depuis son début. La montée précédente reste acquise.
- **Analyse** et **Pièces → Informations** indiquent **Maintien en température** à la place du temps restant. Le maintien seul ne compte pas comme un cycle de chauffe. Loin de la consigne, les stagnations et les baisses continuent de compter.
- Les seuils de mesure des montées, les protections de l’anticipation et la détection de chauffe insuffisante restent inchangés.

Après la mise à jour, redémarrez Home Assistant et actualisez le panneau. Le calcul s’applique aux nouvelles mesures. Les cycles déjà enregistrés sont conservés sans recalcul.

## 1.2.0-dev.18

- **Analyse** et **Pièces** affichent **Apprentissage terminé** dès cinq cycles distincts dans la tranche de 0 à 0,5 °C sous la consigne. Une baisse de confiance ne fait plus reculer le compteur des pièces.
- La confiance reste propre à chaque prévision. Une estimation de confiance faible reste visible et ne déclenche aucune chauffe anticipée. Les critères de sécurité restent inchangés.

Après la mise à jour, redémarrez Home Assistant et actualisez le panneau. Les cycles déjà mesurés sont conservés.

## 1.2.0-dev.17

- Modifier une autre pièce conserve les délais des règles et les baisses anticipées en cours. Les anticipations tiennent compte de la variante applicable à l’heure prévue quand elle dépend du planning de la pièce.
- L’apprentissage écarte les hausses attribuées à une ancienne mesure de sonde. Une chauffe courte reste mesurable dès +0,5 °C. Une reprise après redémarrage ne multiplie plus le nombre de cycles mesurés.
- L’inertie reste mesurable quand la vanne confirme ensemble la baisse et l’arrêt. Une très faible hausse ne désactive plus trop tôt la détection de chauffe insuffisante. Si Recorder échoue, la relecture reprend au prochain chargement.
- **Analyse** charge un résumé allégé pour la liste, signale une chauffe insuffisante avec un triangle orange et réserve les prévisions à aujourd’hui.
- **Pièces** prévient avant la remise à zéro de l’apprentissage. Depuis l’accueil, **Reprendre** rouvre le brouillon. Les indicateurs Auto et Manuel suivent les changements externes. En cas de conflit, **Recharger** reste accessible sur mobile et ordinateur.

Après la mise à jour, redémarrez Home Assistant et actualisez le panneau. Les données existantes sont conservées.

## 1.2.0-dev.16

- Dans **Analyse → Apprentissage thermique**, les trois sections affichent leur nom et la valeur disponible sur une seule ligne. Les nombres de cycles et de mesures restent visibles par tranche dans les détails de chauffe et de refroidissement.
- La liste « Dernières chauffes » et la phrase « La prévision s’affine à chaque cycle » disparaissent. La vitesse du cycle en cours reste disponible dans **Pièces → Informations**.
- Les calculs et les données d’apprentissage sont conservés.

Après la mise à jour, redémarrez Home Assistant et actualisez le panneau.

## 1.2.0-dev.15

- Dans **Analyse**, la fiche de la pièce indique l’heure estimée d’arrivée à la température cible et le niveau de confiance quand la prévision est disponible.
- **Chauffe**, **Refroidissement** et **Inertie après arrêt** sont repliés à l’ouverture. Vous pouvez les déplier ensemble. Les vitesses par tranche utilisent la même échelle en orange et en bleu.
- Le bloc « En chauffe » disparaît du résumé. La vitesse du cycle en cours reste accessible dans **Chauffe → Dernières chauffes** dès la première mesure valide.
- Une pause de l’observation conserve le statut acquis. Dépliez une section pour en voir la raison. Lors d’un changement de mode maison, le cycle continue si la consigne et l’activité de chauffe restent identiques et que les relevés restent valides.

Après la mise à jour, redémarrez Home Assistant et actualisez le panneau. Aucune réinitialisation de l’apprentissage n’est nécessaire.

## 1.2.0-dev.14

- **Chauffes courtes**. La vitesse s’affiche et s’enregistre dès que la température augmente de **0,5 °C** ou après **15 minutes de chauffe continue**, au premier des deux seuils atteint. Par exemple, +1 °C en 12 minutes donne 5 °C/h.
- Une chauffe compte une seule fois par tranche, même si plusieurs mesures sont validées. Le dernier relevé à l’arrêt complète le cycle. La chaleur gagnée ensuite relève de l’inertie.
- Les données de la dev.13 sont conservées. Les nouveaux seuils s’appliquent aux prochaines chauffes. Aucune réinitialisation nécessaire.

## 1.2.0-dev.13

- **Analyse** affiche la vitesse dès qu’un relevé couvre 15 minutes de chauffe continue signalée par le thermostat. Une consigne fixe suffit, même si la pièce n’a pas encore atteint la cible.
- **Détails** présente la chauffe par écart de 0,5 °C entre consigne et pièce, et le refroidissement par écart de 5 °C entre intérieur et extérieur. Un cycle compte une fois par tranche. Les observations récentes ont plus de poids.
- La prévision additionne le temps nécessaire dans chaque tranche restante. L’anticipation automatique exige au moins cinq cycles concordants par tranche. La mesure continue au-delà de 4 h.
- La température d’eau et le nombre d’autres pièces en chauffe sont supprimés de l’apprentissage. La sonde extérieure reste facultative. Le panneau utilise l’API WebSocket v5.

Après installation, redémarrer Home Assistant et actualiser le panneau. **Aucune réinitialisation nécessaire.** Climate Manager conserve les arrêts et refroidissements compatibles et reconstruit les vitesses à partir des sept derniers jours d’historique disponibles dans Recorder.

## 1.2.0-dev.12

- **Analyse** indique l’heure prévue d’arrivée à la consigne, le niveau de confiance et le refroidissement estimé selon la température extérieure. Les prévisions donnent plus de poids aux cycles récents.
- Les paliers de **0,5 °C** suivent les relevés d’ambiance. Un contrôle tardif à 4 h conserve les paliers déjà validés. Une baisse de consigne à la fin des 5 minutes de confirmation conserve la montée complète.
- Après 15 minutes, la prévision tient compte du gain réel. Si le thermostat indique son activité, il faut au moins 10 minutes de chauffe confirmées pour réviser la durée.
- Le nouveau capteur binaire **Chauffe insuffisante** signale une montée anormalement lente par rapport aux chauffes comparables. L’alerte ne modifie aucune consigne.
- **Pièces → Pilotage → Baisse anticipée** peut avancer la prochaine baisse du planning de 30 minutes maximum si l’inertie le permet. L’option est désactivée par défaut. Si la pièce passe à plus de 0,2 °C sous la consigne initiale, celle-ci est rétablie dès la mesure.

Après la mise à jour, redémarrez Home Assistant et actualisez le panneau. **Conservez votre historique.** La révision à 15 minutes nécessite cinq nouvelles montées comparables avec un gain mesuré à ce stade.

## 1.2.0-dev.11

- Climate Manager apprend le temps nécessaire pour atteindre chaque palier de **0,5 °C**. Une chauffe qui visait 22 °C et s’est arrêtée à 20,5 °C peut aider à prévoir une prochaine montée à 20 °C. Chaque palier doit tenir 5 minutes.
- Une chauffe compte pour **un seul cycle**, quel que soit le nombre de paliers franchis. Il faut toujours cinq cycles comparables ayant atteint la température demandée et au moins 80 % de réussite pour prévoir une durée.
- Dans **Analyse → Détails → Paliers confirmés**, consultez les temps depuis le départ pendant la chauffe ou en ouvrant une montée récente. Le résumé affiche le gain et la vitesse provisoire dès que les mesures suffisent. Les lignes vides sont masquées.
- Si la consigne reste hors d’atteinte après 4 h, les mesures exploitables sont conservées. La consigne manquée reste comptée comme un échec.

Après la mise à jour, redémarrez Home Assistant et actualisez le panneau. **Gardez votre historique**. Les nouveaux cycles enregistreront les paliers. Les anciens temps de passage ne sont pas reconstitués.

## 1.2.0-dev.10

- Quand la consigne baisse en Auto, Climate Manager peut désormais mesurer la vitesse de chauffe même si la vanne a coupé tôt. Une montée partielle demande au moins 15 minutes au total, dont 10 minutes de chauffe confirmées, et une hausse d’au moins 0,5 °C.
- Dans **Analyse → Détails de l’apprentissage**, le motif de rejet distingue une montée trop courte d’un temps de chauffe insuffisant.
- Seules les montées complètes, avec 5 minutes à la cible ou au-dessus, comptent pour les prévisions.

Après la mise à jour, redémarrez Home Assistant et actualisez le panneau. Gardez votre historique. Les montées déjà écartées ne sont pas recalculées.

## 1.2.0-dev.9

- Dans **Pièces → Règles**, l’éditeur natif de Home Assistant reste visible. Le menu **⋮** à droite de **Conditions** donne accès au planning de la pièce et à l’éditeur JSON.
- **Consigne** et **Délais** affichent un résumé. Touchez une ligne pour la modifier. Les délais d’activation et de désactivation se règlent côte à côte.
- **Supprimer** et **Valider** restent accessibles en bas du volet. Utilisez ensuite **Enregistrer** sur la fiche de la pièce pour appliquer vos modifications.

Après la mise à jour, redémarrez Home Assistant et actualisez le panneau. Les règles existantes conservent leurs réglages.

## 1.2.0-dev.8

- Dans **Pièces → Règles**, réglez séparément les délais d’activation et de désactivation en minutes. Les deux valent 0 par défaut pour conserver le comportement actuel.
- Si une sonde devient indisponible, une règle déjà active reste en vigueur pendant le délai de désactivation. Si la mesure revient et satisfait la règle avant la fin du délai, la consigne est maintenue. Une fenêtre ouverte reste prioritaire.
- **Analyse** indique quand une règle attend son activation ou sa désactivation, ou reste active pendant une coupure. La chauffe anticipée respecte aussi ces délais.

Après la mise à jour, redémarrez Home Assistant et actualisez le panneau. Les réglages et l’apprentissage sont conservés.

## 1.2.0-dev.7

- L’apprentissage conserve la dernière consigne pendant la minute d’attente au changement de mode de la maison. Au passage de **Nuit** à **Présent**, la mesure de la montée démarre dès que le thermostat confirme la hausse de consigne.

Après la mise à jour, redémarrez Home Assistant. Gardez votre historique. Les montées manquées ne sont pas recalculées.

## 1.2.0-dev.6

- Dans **Analyse**, le compteur devient plus compact. Survolez ou touchez l’icône à côté de chaque pièce pour voir son état d’apprentissage. Le reste de la ligne ouvre la fiche.
- L’état **En cours** tient désormais compte des mesures de refroidissement et d’inertie. Un message court indique ce qu’il reste à apprendre.
- **Détails de l’apprentissage** affiche la date, l’heure et le motif de la dernière montée écartée, si ces informations sont disponibles.

Après la mise à jour, redémarrez Home Assistant et actualisez le panneau. Aucune réinitialisation de l’apprentissage n’est nécessaire.

## 1.2.0-dev.5

- Dans **Analyse**, le nombre de pièces opérationnelles apparaît en haut de la liste. Chaque pièce affiche son état d’apprentissage sous son nom, à côté de la frise de chauffe sur ordinateur et au-dessus sur mobile.
- **En cours · 3/5** indique trois montées réussies sur les cinq requises au minimum. L’état passe à **Opérationnel** dès qu’une première prévision a été comparée à la durée de chauffe réelle.
- Touchez une pièce pour retrouver ses cinq indicateurs, ses cycles et les détails de ses prévisions. Le choix de la période de chauffe ne modifie pas le suivi de l’apprentissage.

Après la mise à jour, redémarrez Home Assistant et actualisez le panneau. Les calculs et les données d’apprentissage restent inchangés.

## 1.2.0-dev.4

- Quand la consigne baisse en Auto avant que la pièce ait atteint sa cible, Climate Manager conserve la vitesse de montée si le thermostat a signalé au moins 20 minutes de chauffe et si la température a augmenté d’au moins 0,5 °C.
- Dans **Analyse → Détails de l’apprentissage**, les montées **Partielles** affichent les températures mesurées, la durée et la vitesse. Elles restent hors du calcul des prévisions et du taux de réussite.
- Le retour en Éco permet de mesurer l’inertie après l’arrêt du chauffage. La baisse de consigne ne crée plus de rupture dans le suivi de cet arrêt.

Après la mise à jour, redémarrez Home Assistant et actualisez le panneau. Gardez votre historique. Les montées déjà écartées ne sont pas recalculées.

## 1.2.0-dev.3

- Dans **Pièces**, chaque profil affiche ses usages sous son nom, y compris **Mode Nuit**, **Mode Absent** et **Mode Vacances**. La fiche distingue les **Créneaux du planning** du profil **Hors créneau**. Si un profil sert à plusieurs endroits, ses usages apparaissent ensemble.
- Dans **Modifier le profil**, **Supprimer** reste en bas à gauche, face à **Valider**. La suppression prend effet après **Enregistrer** sur la fiche de la pièce.

Après la mise à jour, redémarrez Home Assistant et actualisez le panneau.

## 1.2.0-dev.2

### Informations et réglages par pièce

- Dans **Pièces**, ouvrez une pièce puis **Informations**, au-dessus de **Pilotage**. Suivez l’apprentissage, le prochain départ anticipé et le temps estimé avant d’atteindre la consigne. Si la prévision manque ou si la durée prévue est dépassée, la fiche indique le temps écoulé depuis le début de la montée. **Voir l’analyse** ouvre l’historique de cette pièce.
- Les profils affichent leur consigne en lecture seule. Touchez une ligne pour régler la température et choisir les situations associées au profil. L’anticipation de la chauffe et le retour de vacances sont regroupés dans **Pilotage**.
- **Valider** met à jour le brouillon. Seul **Enregistrer** applique les modifications. La fiche de la pièce reste ouverte après l’enregistrement.

Après la mise à jour, redémarrez Home Assistant et actualisez le panneau.

## 1.2.0-dev.1

### Anticipation de la chauffe par pièce

- Dans **Pièces**, ouvrez une pièce puis **Anticipation de la chauffe**. Activez **Anticipation intelligente** et enregistrez. L’option est désactivée par défaut. L’avance maximale vaut 2 h et se règle de 30 min à 4 h.
- L’heure d’une hausse au planning devient l’heure de confort souhaitée. Pour atteindre 21 °C à 7 h avec une montée estimée à 45 min, Climate Manager demande 21 °C à 6 h 15. Il réévalue le départ toutes les cinq minutes dans la fenêtre d’anticipation. La vanne garde sa régulation.
- Les observations de la 1.1 sont conservées. Il faut au moins cinq montées réussies et 80 % de réussite dans des conditions comparables. Si les données manquent, le planning garde ses horaires et le retour de vacances conserve son avance fixe.
- Les ouvertures, les règles, le Manuel et les profils forcés restent prioritaires. Le mode maison **Nuit** suspend l’anticipation jusqu’à sa sortie. Un profil Nuit du planning permet d’anticiper la hausse suivante.
- Dans **Analyse → Détails de l’apprentissage**, consultez les départs, les durées estimées, les heures de confort visées et atteintes, l’écart médian et le taux de réussite à ± 10 min. Les montées interrompues restent distinctes des cibles non atteintes.

Après la mise à jour, redémarrez Home Assistant et actualisez le panneau. Pour un premier essai, activez l’option dans une seule pièce qui dispose déjà de plusieurs montées comparables.

## 1.1.1

- Au retour dans l’application mobile, si la connexion a été interrompue pendant le chargement du panneau, Climate Manager reprend automatiquement la lecture dès que Home Assistant est reconnecté. L’onglet **Analyse** conserve la période sélectionnée.
- Si le chargement échoue pour une autre raison, le message d’erreur et le bouton **Réessayer** restent visibles sous la barre d’état du téléphone.

Après la mise à jour, redémarrez Home Assistant et actualisez le panneau.

## 1.1.0

### Apprentissage thermique par pièce

- Dans **Analyse**, suivez le temps nécessaire pour atteindre la consigne, l’inertie après l’arrêt du chauffage et le refroidissement de chaque pièce. Ouvrez **Détails de l’apprentissage** pour comparer les durées prévues aux durées observées.
- Climate Manager apprend à partir des cycles de chauffe habituels. Les estimations restent indicatives et ne modifient ni les consignes ni les horaires.
- Dans **Configuration → Apprentissage thermique**, vous pouvez sélectionner la température extérieure et celle de l’eau au départ du circuit de chauffage. Si les mesures le permettent, Climate Manager affine son estimation après 15 minutes en tenant compte de la température de l’eau et des autres pièces en chauffe.
- Les observations restent locales. Au premier démarrage, Climate Manager peut reprendre jusqu’à sept jours d’historique de Home Assistant. Vous pouvez réinitialiser l’apprentissage d’une seule pièce sans changer ses réglages.

### Vue d’ensemble pour les non-administrateurs

- Chaque utilisateur voit les pièces auxquelles il a accès. Selon ses droits Home Assistant, il peut ajuster la consigne et passer d’**Auto** à **Manuel**. Les plannings et les réglages restent réservés aux administrateurs.
- La vue utilise le bouton de retour natif de Home Assistant. Sur tablette en paysage, les espacements s’adaptent à la hauteur disponible pour faciliter l’affichage de trois rangées sans réduire les boutons.

**Après la mise à jour**, redémarrez Home Assistant et actualisez le panneau. Les premières estimations demandent au moins cinq montées réussies dans des conditions comparables. Les observations des préversions 1.1 sont conservées.

## 1.1.0-dev.4

- Dans **Analyse**, les cinq indicateurs d’apprentissage restent visibles pour chaque pièce. Un tiret indique une donnée manquante. Les valeurs mesurées à zéro gardent leur unité.
- **Détails de l’apprentissage** affiche d’abord le nombre de montées, d’arrêts et de périodes de refroidissement. Les résultats sont regroupés par thème. Ouvrez une montée pour voir les températures, l’activité de chauffe et les prévisions associées.
- Les identifiants techniques des entités disparaissent de l’apprentissage et de la vérification de la consigne. La consigne relevée sur le thermostat reste visible.
- Pour les utilisateurs non administrateurs, la **Vue d’ensemble** utilise le bouton de retour natif de Home Assistant et réduit l’espace sous les cartes.

Les calculs, les observations enregistrées et le pilotage du chauffage restent inchangés. Après la mise à jour, redémarrez Home Assistant et actualisez le panneau.

## 1.1.0-dev.3

- Dans **Analyse**, la carte d’apprentissage affiche uniquement les indicateurs disponibles pour chaque pièce. Une mesure à zéro reste visible.
- **Détails de l’apprentissage** regroupe les statistiques techniques, les dernières montées en température, la comparaison des prévisions et la réinitialisation de la pièce.

Les calculs, les observations enregistrées et le pilotage du chauffage restent inchangés. Après la mise à jour, redémarrez Home Assistant et actualisez le panneau.

## 1.1.0-dev.2

- Dans **Analyse**, chaque montée indique la température moyenne et maximale de l’eau, l’écart moyen entre l’eau et la pièce, et le nombre moyen et maximal d’autres pièces en chauffe. Les moyennes tiennent compte de la durée de chaque mesure.
- Après 15 minutes, Climate Manager peut réviser la durée totale prévue grâce à l’écart eau–pièce et à l’activité des autres radiateurs. Il faut au moins 10 minutes de mesures d’eau exploitables et cinq montées réussies dans des conditions comparables.
- L’estimation initiale reste visible. Une comparaison des erreurs sur les mêmes cycles permet de juger l’apport de la révision. Les consignes et les horaires restent inchangés.

Après la mise à jour, redémarrez Home Assistant et actualisez le panneau. La sonde de départ d’eau reste facultative dans **Configuration → Apprentissage thermique**. Les cycles de la dev.1 sont conservés. Les nouvelles mesures s’ajoutent au fil des montées, sans remise à zéro.

## 1.1.0-dev.1

- Dans **Analyse**, chaque pièce apprend ses temps de montée en température, son refroidissement et son inertie. Les durées estimées sont comparées aux durées observées. Aucune commande de chauffage ne dépend de ces résultats.
- Dans **Configuration → Apprentissage thermique**, choisir une sonde extérieure et, si elle existe, une sonde de départ d’eau de chauffage. L’export YAML conserve les deux choix.
- Les observations restent locales. Une première lecture de **Recorder** peut reprendre jusqu’à sept jours d’historique. Chaque pièce dispose de sa propre remise à zéro.
- Les utilisateurs non administrateurs ont accès à la **Vue d’ensemble** sans onglets ni boutons **Planning** ou **Réglages**. Ils peuvent changer la consigne et basculer entre **Auto** et **Manuel** selon leurs droits Home Assistant.
- Les liens directs vers les pages réservées ramènent ces utilisateurs à l’aperçu. Le serveur limite les données aux cartes autorisées et réserve l’édition, l’import et l’export aux administrateurs.

Après la mise à jour, redémarrez Home Assistant et actualisez le panneau. Vérifiez la sonde d’ambiance de chaque pièce dans **Réglages → Mesures**. Les premières estimations demandent au moins cinq montées réussies dans des conditions comparables. Les vannes et la chaudière gardent leur régulation habituelle.

Avant de tester, exportez votre configuration actuelle. En cas de retour en 1.0.3, retirez les deux nouvelles sondes dans **Configuration** et enregistrez avant de réinstaller la stable.

## 1.0.3

- Dans **Vue d’ensemble**, toucher la température ou l’humidité ouvre la fiche native Home Assistant du capteur affiché. La consigne ouvre toujours le thermostat.
- Dans **Réglages → Mesures**, chaque pièce peut utiliser un capteur de température et un capteur d’humidité de votre choix. Ces deux champs sont facultatifs.
- Sans sélection, Climate Manager utilise le capteur du même appareil s’il est le seul de son type. À défaut, la valeur fournie par le thermostat reste visible sans lien.
- Ces réglages sont conservés dans les exports YAML et servent aussi dans **Analyse**. Ils ne changent pas le pilotage du chauffage.

## 1.0.2

- Dans **Vue d’ensemble**, toucher la température ou l’humidité ouvre l’historique de cette seule mesure. Le graphique affiche les dernières 24 h par défaut. Les périodes de 6 h et de 7 jours sont également disponibles.
- Toucher la consigne ouvre directement la fiche du thermostat, en Auto, en Manuel ou en pause.
- Les valeurs gardent leur couleur et ne sont plus soulignées au survol ou à l’appui.

## 1.0.1

- Dans **Vue d’ensemble**, toucher la température, l’humidité ou la consigne ouvre la fiche correspondante dans Home Assistant. L’humidité renvoie à la sonde qui fournit la mesure ou au thermostat si elle est intégrée.
- En **Auto**, la consigne ouvre le capteur **Consigne calculée**. En **Manuel** ou en pause, elle ouvre le thermostat. La pastille bleue de la vanne permet aussi de consulter sa fiche.
- Au survol des boutons **−** et **+**, seul le bleu ou le rouge du bouton change légèrement, sans halo autour.
- Quand le planning fixe la consigne, la carte affiche uniquement le profil, par exemple **Éco**. Les noms des règles restent visibles.

## 1.0.0

Première version stable de **Climate Manager** pour le chauffage dans Home Assistant. Chaque pièce conserve son thermostat et dispose de ses propres profils, plannings et règles.

### Au quotidien

- La vue d’ensemble affiche la consigne, la température mesurée, l’humidité disponible et le prochain changement. Une flamme indique la chauffe. Si le thermostat annonce une consigne différente, la pastille bleue précise sa valeur.
- Les boutons **−** et **+** permettent de prendre la main sur une pièce. L’interrupteur **Auto** réactive le suivi sans modifier le planning.
- Les variantes de planning, les règles et les modes de la maison permettent d’adapter les consignes. Le journal des décisions et les graphiques expliquent les changements à partir de l’historique de Home Assistant.

### Ouvertures et reprises

- Sous le nom de la pièce, une pastille affiche le délai avant la coupure puis, si elle a eu lieu, le délai avant la reprise. Refermer la fenêtre avant la coupure annule immédiatement le décompte. Un contact déjà fermé qui revient fermé après une indisponibilité ne déclenche aucun nouveau délai.
- Le pilotage automatique attend 60 secondes après le démarrage de Home Assistant. Une vanne qui redevient disponible bénéficie de 30 secondes de stabilisation. Les valeurs provisoires ne font plus basculer la pièce entre Auto et Manuel.
- Un bref aller-retour du mode maison conserve la dérogation manuelle. Une mise à jour de la vanne pendant l’enregistrement ne fait plus perdre une demande de reprise automatique.
- Les températures aberrantes sont écartées avant l’écriture du journal. Si une autre session réorganise les pièces, le panneau conserve la pièce sélectionnée.

### Installation et mise à jour

Home Assistant **2026.12.3** est la version minimale déclarée pour HACS. Cette version pilote le chauffage en degrés Celsius. Le thermostat doit accepter une consigne simple en mode `heat` et le mode `off` pour la coupure sur ouverture.

Depuis la **1.0.0-dev.10**, les réglages et le journal restent au même format. Après installation, redémarrez Home Assistant puis actualisez le panneau. Lors d’une première installation, désactivez l’ancien automatisme de chauffage avant d’enregistrer la pièce.

## 1.0.0-dev.10

### Accueil et réglages

- En **Auto**, utilisez **−** et **+** pour ajuster la température affichée. L’envoi de la nouvelle consigne passe uniquement cette pièce en **Manuel**. Le planning et les profils restent inchangés. Si vous revenez à la valeur de départ avant l’envoi, la pièce reste en Auto.
- Les tuiles affichent directement la température sans le libellé « Consigne ». Si le thermostat est indisponible, la tuile conserve l’alerte et masque « Relevée — ».
- **Enregistrer** apparaît uniquement dans les onglets modifiés. Changer d’onglet conserve le brouillon. Un seul clic applique toutes les modifications en attente, sans fenêtre de confirmation.

### Plannings et analyse

- Les créneaux affichent le profil et la température, par exemple **Confort · 20,5°**. Si la place manque, seule la température apparaît. Les plages les plus courtes gardent leur couleur.
- Le comparatif des plannings perd sa légende en bas à droite. La légende de la semaine reste disponible dans la fiche de chaque pièce.
- Dans **Analyse**, touchez la date pour ouvrir directement le calendrier de Home Assistant. Annuler conserve le graphique et la décision sélectionnée.

Après la mise à jour, redémarrez Home Assistant puis rouvrez le panneau Climate Manager.

## 1.0.0-dev.9

### Réglage manuel et suivi de la chauffe

- En **Manuel**, réglez la consigne de chauffage avec **−** et **+** depuis la vue d’ensemble. Plusieurs appuis rapides envoient une seule consigne au thermostat. Les profils et le planning restent inchangés.
- L’humidité s’affiche sous la température mesurée si le thermostat ou une sonde unique du même appareil fournit une valeur valide.
- En **Auto**, l’icône de la pièce est verte au repos et orange pendant la chauffe ou le préchauffage. Elle devient grise en manuel, quand le pilotage global est arrêté ou quand l’activité est inconnue.
- Dans **Analyse**, le graphique colore les périodes de chauffe sous la courbe de consigne. En manuel ou lorsque le pilotage global est arrêté, la courbe suit la consigne relevée sur le thermostat.

### Modification des réglages

- Le bouton flottant **Enregistrer** apparaît en bas à droite dès qu’une modification est en attente. Sur mobile, il reste au-dessus des onglets. La barre d’annulation disparaît.
- Les volets d’édition laissent le reste de la page accessible. Si vous changez de fiche avant de valider, une confirmation protège la saisie en cours.
- Climate Manager apparaît désormais dans la liste des intégrations de Home Assistant.

Après la mise à jour, redémarrez Home Assistant puis rouvrez le panneau Climate Manager.

## 1.0.0-dev.8

### Noms longs sur mobile

- Dans **Plannings**, **Pièces** et **Analyse**, les commandes passent à la ligne quand le nom de la pièce manque de place. Sur un écran de 402 px, « Chambre principale » reste sur une ligne au-dessus du sélecteur « Standard ».
- Sur l’accueil et dans les profils, l’interrupteur ou le réglage de température peut descendre sous un libellé long. Dans le comparatif des plannings, le nom de la variante s’affiche sous celui de la pièce.
- La graduation **24 h** reste dans la barre du planning du jour. Le libellé **Planning** tient dans la navigation des petits écrans.

Cette préversion inclut l’affichage **Planning en pause** de la dev.7. Après la mise à jour, redémarrez Home Assistant puis rouvrez le panneau.

## 1.0.0-dev.7

### Planning en pause

- En **Auto**, les cartes retrouvent un fond et une bordure neutres. L’interrupteur Home Assistant et les créneaux du planning conservent leurs couleurs.
- En **Manuel**, une icône de pause, la mention **Planning en pause** et une barre grise hachurée permettent de repérer les pièces qui ne suivent plus le planning. L’heure actuelle et le prochain changement prévu restent visibles.
- Quand le pilotage global est arrêté, la barre est également grisée. Les mentions **Pilotage global arrêté** et **Aucune commande** distinguent cet état du mode manuel d’une pièce.

Cette mise à jour concerne uniquement l’affichage. Les consignes, les règles de reprise automatique et les plannings sont inchangés.

## 1.0.0-dev.6

### Navigation sur mobile

Sur iPhone, la barre de titre réservait deux fois l’espace de la barre d’état. Le panneau laisse désormais la navigation native de Home Assistant gérer seule les marges de l’écran. Le titre retrouve sa place et les cinq onglets restent entièrement visibles au-dessus de la barre d’accueil.

Cette préversion reprend les améliorations de la dev.5. Après la mise à jour, redémarrez Home Assistant puis rouvrez le panneau dans l’application.

## 1.0.0-dev.5

### Comparer les pièces et suivre les décisions

- **Vue d’ensemble** — Les consignes, les mesures et les barres de planning restent alignées, même quand un nom occupe deux lignes. Une bordure, un fond teinté et un badge plein distinguent les pièces en Auto avec le pilotage actif.
- **Pièces** — L’avance du retour de vacances apparaît entre parenthèses à côté de la consigne concernée, par exemple **17° (2 h)**. Les titres « Chauffage par pièce » et « Profils par pièce » ont été retirés. Les sélecteurs laissent plus d’espace autour du texte au survol.
- **Plannings** — Ajoutez, modifiez ou divisez un créneau dans le même volet que les réglages des pièces. Sur ordinateur, le volet redimensionnable se superpose à droite sans décaler la page. Sur mobile, il s’ouvre depuis le bas.
- **Analyse** — Le graphique gagne en netteté et ses graduations sont plus lisibles. Le journal regroupe les décisions identiques. En manuel ou en pause, une consigne manquante qui revient dans les deux minutes ne crée plus de ligne intermédiaire. Les relevés d’origine restent accessibles sur le graphique.

La mise à jour conserve votre configuration et votre historique Home Assistant. Après l’installation, redémarrez Home Assistant puis actualisez les onglets restés ouverts.

## 1.0.0-dev.4

### Démarrage du chauffage et suivi des ouvertures

- **Démarrage** — Dès qu’un contact signale une fenêtre fermée pour la première fois, Climate Manager accepte cet état. Une fenêtre ouverte au démarrage et les ouvertures ou fermetures suivantes conservent le délai configuré.
- **Vue d’ensemble** — En Auto, une petite horloge indique le temps de vérification restant. Elle disparaît en Manuel et en pause. Le bandeau rouge est réservé aux défauts, comme un contact indisponible.
- **Analyse** — Le journal distingue désormais les temps de stabilisation des défauts de pilotage.
- **Mise à jour de l’interface** — Le panneau et ses modules changent d’adresse à chaque version pour éviter de réutiliser une ancienne interface en cache.

La mise à jour conserve votre configuration. Après l’installation, redémarrez Home Assistant puis actualisez les onglets restés ouverts.

## 1.0.0-dev.3

### Comparer les pièces avant d’ouvrir le détail

- **Accueil** — Les onglets rejoignent la barre native de Home Assistant. Les couleurs distinguent mieux les modes Auto et Manuel ainsi que les températures proches.
- **Pièces** — Comparez les consignes par profil et l’avance du retour de vacances. Touchez une pièce pour ouvrir sa fiche. Les réglages s’ouvrent dans un volet redimensionnable à droite sur ordinateur et depuis le bas sur mobile.
- **Plannings** — Choisissez un jour pour comparer les créneaux de toutes les pièces. Sélectionnez une ligne pour modifier les créneaux de cette pièce pour le jour affiché.
- **Analyse** — Comparez la durée et le pourcentage de chauffe sur 6 h, 24 h ou 7 jours. Les périodes sans données sont hachurées et exclues du calcul. Une ligne ouvre le graphique et le journal de la pièce. Les explications du pilotage manuel et du profil forcé sont réalignées.

Les boutons **Réglages** et **Planning** de l’accueil conservent leur accès direct. La mise à jour depuis `1.0.0-dev.2` conserve la configuration.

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
