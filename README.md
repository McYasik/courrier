# Courrier

Lire, chercher et ranger ses mails exportés (.eml), en local, dans le navigateur.

- **Dossiers** : arbre de dossiers, liste avec recherche, filtres et tri, regroupement par
  conversation au choix, lecture d'un mail (mise en forme d'origine ou texte seul).
- **Conversations** : chaque échange lu du début à la fin, texte cité replié, tous les fichiers
  de l'échange en haut.
- **Pièces jointes** : tous les fichiers reçus et envoyés, filtrables par type et par dossier,
  à voir ou télécharger directement.
- Ranger : déplacer (bouton ou glisser-déposer sur un dossier), archiver, suivre, supprimer
  (corbeille), avec « Annuler » après chaque action. Créer, renommer, imbriquer des dossiers.

## Lancer

```bash
python3 -I courrier.py serve                 # http://127.0.0.1:8765/
python3 -I courrier.py import ~/Téléchargements/exports   # ou bouton « Importer »
python3 -I courrier.py moi vous@exemple.fr   # vos adresses, pour reconnaître vos envois
python3 -I courrier.py demo /tmp/courrier-demo && python3 -I courrier.py serve --store /tmp/courrier-demo
```

Python 3.10+ seul, sans dépendance. Le magasin est par défaut dans `~/Documents/Courrier`
(option `--store` ou variable `COURRIER_STORE`).

## Comment c'est rangé

- `eml/xx/<sha256>.eml` : chaque mail importé, tel quel, jamais modifié.
- `courrier.sqlite` : dossiers, conversations, suivi, index plein texte (FTS5).
- `config.json` : vos adresses.

Ranger un mail ne touche qu'à la base. L'import accepte un .eml, un zip d'export (avec ou sans
`manifest.json`) ou un dossier parcouru récursivement. Il ignore les doublons (Message-ID, à
défaut empreinte) : on peut relancer un import sans risque. Le dossier cible est deviné depuis
le nom de l'export (`reception`, `éléments envoyés`…), sinon un dossier du même nom est créé.

Les conversations sont reconstituées par les liens entre mails : Message-ID, References,
In-Reply-To, identifiant de conversation Outlook (manifeste d'export) et Thread-Index.

Supprimer met à la corbeille. Vider la corbeille retire les mails de la base et **déplace**
leurs .eml dans `~/A_supprimer/courrier_<date>/` : rien n'est effacé du disque.

## Sécurité

Les mails sont des données non fiables.

- Serveur sur 127.0.0.1 seulement. L'en-tête Host est contrôlé (DNS rebinding). Les écritures
  exigent l'en-tête `X-Courrier` et un corps JSON, ce qu'un site tiers ne peut pas envoyer.
- Corps HTML reconstruit sur liste blanche (ni script, ni formulaire, ni iframe), servi avec une
  CSP sans script et affiché dans un iframe `sandbox`. Images distantes bloquées par défaut
  (pixels de suivi), affichables à la demande.
- Pièces jointes : affichées dans le navigateur seulement pour les images, PDF et textes,
  sinon téléchargées. `nosniff` partout.
- L'interface n'insère jamais de contenu de mail en HTML : tout passe par `textContent`.
