# 🚀 Déploiement de Migroo sur une machine distante (serveur)

Guide pas-à-pas pour installer et démarrer Migroo sur un serveur (Windows ou
Linux) afin que **plusieurs utilisateurs** y accèdent via leur navigateur.

## Architecture cible

```
 Utilisateurs (navigateurs)
        │  http://IP_SERVEUR:8000
 ┌──────▼───────────────────────── SERVEUR ────────────────────────┐
 │  run_api.py  (FastAPI + frontend JS)          port 8000          │
 │        │ http://localhost:6333                                   │
 │  Qdrant SERVEUR (Docker, volume nommé)        port 6333          │
 │  knowledge_base/  ← documents à indexer                          │
 └──────────────────────────────────────────────────────────────────┘
```

## Prérequis serveur

- Python 3.11+ (3.13 testé)
- Docker (Desktop sur Windows, Engine sur Linux)
- Accès réseau entrant sur le port **8000** (et 6333 UNIQUEMENT si besoin du
  dashboard Qdrant à distance — sinon le garder local)
- Clé API LLM (Groq : `GROQ_API_KEY`)

## Installation (une fois)

```powershell
# 1) Copier le projet sur le serveur (git clone ou copie du dossier)
cd C:\apps\migroo-local        # ou /opt/migroo-local sous Linux

# 2) Environnement virtuel + dépendances
python -m venv .myenv
.myenv\Scripts\activate         # Linux : source .myenv/bin/activate
pip install -r requirements.txt
# (optionnel, observabilité Phoenix)
# pip install -r requirements-observability.txt

# 3) Clé LLM : créer .env à la racine
#    GROQ_API_KEY=gsk_...

# 4) Lancer Qdrant serveur (volume Docker NOMMÉ — pas de bind-mount Windows,
#    sinon erreur "Permission denied" sur reset/suppression de collection)
docker volume create migroo_qdrant_data
docker run -d --name migroo-qdrant --restart unless-stopped `
  -p 6333:6333 -v migroo_qdrant_data:/qdrant/storage qdrant/qdrant

# 5) Vérifier config.yaml :
#    sources:    - path: ./knowledge_base   (chemin RELATIF, portable)
#    vector_store: url: "http://localhost:6333"   (mode serveur ACTIF)

# 6) Déposer les documents dans knowledge_base/ puis indexer
.myenv\Scripts\python.exe -m src.cli index --reset
```

## Démarrage du service

```powershell
# host 0.0.0.0 = accessible depuis le réseau (pas seulement localhost)
.myenv\Scripts\python.exe run_api.py --host 0.0.0.0 --port 8000
```

Les utilisateurs ouvrent : **http://IP_DU_SERVEUR:8000**

> Trouver l'IP du serveur : `ipconfig` (Windows) ou `ip a` (Linux).

## Pare-feu Windows (si les collègues ne peuvent pas se connecter)

```powershell
New-NetFirewallRule -DisplayName "Migroo API" -Direction Inbound `
  -Protocol TCP -LocalPort 8000 -Action Allow
```

## Démarrage automatique au boot (Windows)

Option simple — Planificateur de tâches :
```powershell
$action = New-ScheduledTaskAction -Execute "C:\apps\migroo-local\.myenv\Scripts\python.exe" `
  -Argument "run_api.py --host 0.0.0.0 --port 8000" -WorkingDirectory "C:\apps\migroo-local"
$trigger = New-ScheduledTaskTrigger -AtStartup
Register-ScheduledTask -TaskName "MigrooAPI" -Action $action -Trigger $trigger `
  -RunLevel Highest -User "SYSTEM"
```
(Le conteneur Qdrant redémarre seul grâce à `--restart unless-stopped`.)

## Mise à jour de la base de connaissances

```powershell
# 1) Déposer/retirer des fichiers dans knowledge_base/
# 2) Ré-indexer (--reset si des fichiers ont été supprimés/renommés)
.myenv\Scripts\python.exe -m src.cli index --reset
# L'API prend en compte la nouvelle base immédiatement (lecture serveur Qdrant).
```

## Vérifications rapides

| Vérifier | Commande / URL |
|---|---|
| Qdrant serveur | `http://localhost:6333/collections` (JSON) |
| Dashboard Qdrant | `http://localhost:6333/dashboard` |
| API prête | `http://IP_SERVEUR:8000/api/health` → `{"status":"ok","ready":true}` |
| Stats index | `http://IP_SERVEUR:8000/api/stats` |
| Frontend | `http://IP_SERVEUR:8000` |

## Dépannage

| Problème | Cause | Solution |
|---|---|---|
| `Storage folder ... already accessed` | Mode embedded + 2 process | Mode serveur actif (`url:` dans config.yaml) — c'est le but de ce guide |
| `Permission denied (os error 13)` au reset | Bind-mount d'un dossier Windows | Utiliser un **volume Docker nommé** (cf. installation) |
| 504 Gateway Timeout vers Qdrant | Proxy d'entreprise intercepte localhost | Déjà géré : `run_api.py` force `NO_PROXY=localhost` |
| Démarrage lent / bloqué | Check HuggingFace en ligne | Déjà géré : `HF_HUB_OFFLINE=1` dans `run_api.py` |
| Collègues : connexion refusée | Pare-feu / host 127.0.0.1 | Lancer avec `--host 0.0.0.0` + règle pare-feu port 8000 |

## Sécurité (recommandations minimales)

- Ne PAS exposer le port 6333 (Qdrant) hors du serveur : seuls 8000 doit l'être.
- `.env` (clé Groq) reste sur le serveur, jamais dans git.
- Pour un vrai déploiement Sonatel : ajouter une authentification (SSO/LDAP) devant
  l'API — à brancher comme middleware FastAPI, sans toucher au cœur.
- Rappel invariant produit : ce serveur héberge la base commune `knowledge_base/`.
  Les documents *personnels* des utilisateurs restent sur leurs PC (Migroo local).
