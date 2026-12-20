# FacePhoto

Les photographes déposent leurs photos après un événement ; chaque participant retrouve les siennes avec un selfie.
Python + FastAPI + SQLite, détection **YuNet** et empreintes **SFace** (OpenCV, CPU seul, aucun GPU, aucune API externe).
~280 Mo de RAM en régime établi, pic ~390 Mo : tient dans une instance Render Starter (512 Mo).

## Déployer sur Render
1. Poussez ce dossier sur un dépôt GitHub.
2. Render > **New + > Blueprint** > choisissez le dépôt (`render.yaml` configure tout).
3. Renseignez `SIGNUP_KEY` (clé à fournir pour créer un compte photographe; laissez vide pour une inscription libre).
4. Ouvrez `https://<votre-service>.onrender.com/photographe`.

> Le plan **Starter + disque** est nécessaire : sur le plan gratuit le disque est éphémère (photos perdues à chaque redémarrage) et le service s'endort.
> Le service tourne volontairement en **un seul process** (limitation de débit en mémoire, file d'analyse unique).

## Utilisation
* **Photographe** `/photographe` : compte > événement (nom, date, code, durée de conservation) > glisser-déposer les photos
  (envoi par lots, doublons ignorés par SHA-256, visages détectés en arrière-plan) > partager le lien `/e/<slug>` et le code.
* **Participant** : code, consentement, 1 à 3 selfies (caméra ou fichier) > ses photos seulement, téléchargement unitaire ou ZIP pleine résolution.

## Protection des données
* Les selfies ne sont jamais écrits sur disque (JSON borné lu en mémoire, aucun fichier temporaire); seules des empreintes de 128 nombres issues des photos d'événement sont stockées.
* Pas de galerie publique : une recherche donne accès (cookie de session mémoire, 2 h) uniquement aux photos reconnues.
* 20 recherches / 10 min / IP, 10 codes erronés / 10 min / IP, 15 connexions / 10 min / IP.
* Signalement : la photo disparaît immédiatement des recherches ; le photographe la rétablit ou la supprime.
* Purge automatique à expiration (toutes les 15 min) : fichiers, photos, empreintes (`secure_delete` + vacuum SQLite).
* En-têtes CSP, cookies HttpOnly/SameSite, mots de passe scrypt, contrôle d'`Origin`.
* RGPD : les empreintes faciales sont des données biométriques. Le photographe (responsable de traitement) doit informer les personnes photographiées (affichage sur place) et le participant consent avant sa recherche.

## Réglages (variables d'environnement)
| Variable | Défaut | Rôle |
|---|---|---|
| `MATCH_THRESHOLD` | 0.38 | seuil de similarité (cosinus). Plus haut = moins de faux positifs, plus bas = moins de photos manquées |
| `SEARCH_LIMIT` / `SEARCH_WINDOW` | 20 / 600 | recherches par IP et fenêtre (s). Sur un Wi-Fi partagé par beaucoup de monde, augmentez-la |
| `DETECT_MAX_SIDE` | 1600 | résolution d'analyse (plus haut = petits visages de groupe mieux détectés, plus lent) |
| `MIN_FACE_PX` | 32 | plus petit visage indexé |
| `MAX_PHOTO_MB` | 40 | taille max par photo |
| `SIGNUP_KEY` | vide | clé d'inscription photographe |
| `DATA_DIR` | `./data` | base SQLite + photos |

Débit mesuré en local : ~2 photos 12 Mpx / seconde (1 cœur plein, groupes de 3 à 8 visages) ; comptez 2 à 4 fois plus lent sur 0,5 CPU. Formats : JPEG, PNG, WebP (pas HEIC : exportez en JPEG).

## Lancer en local
```bash
pip install -r requirements.txt && python scripts/fetch_models.py
uvicorn app.main:app --reload
```
