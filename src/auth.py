"""Gestion des utilisateurs et des sessions — ADDITIF, sans dépendance externe.

Source de vérité : `users.yaml` à la racine du projet (gitignoré).

Format attendu (voir users.yaml.example) :

    users:
      - login: jdupont
        prenom: Arona
        nom: BEN
        password: "secret"      # en clair à la saisie…
        role: admin             # admin | user
        sources:
          - path: C:\\Users\\jdupont\\Documents\\Projets
            name: "Mes projets"

Au premier chargement, tout mot de passe en clair est hashé (PBKDF2-SHA256)
et le fichier est réécrit avec `password_hash` à la place de `password` :
les mots de passe en clair ne restent jamais sur disque.

Si `users.yaml` n'existe pas → mode "solo" (pas d'authentification), l'app
fonctionne comme avant. C'est le comportement rétrocompatible.
"""
from __future__ import annotations

import hashlib
import os
import secrets
import time
from pathlib import Path
from typing import Dict, List, Optional

import yaml

ROOT = Path(__file__).resolve().parents[1]
USERS_FILE = ROOT / "users.yaml"

_PBKDF2_ITERATIONS = 200_000
_TOKEN_TTL_S = 12 * 3600  # 12 h

# token -> {login, expires}
_sessions: Dict[str, Dict] = {}
# login -> user dict (chargé depuis users.yaml)
_users: Dict[str, Dict] = {}


# ---------------------------------------------------------------------------
# Hash de mot de passe
# ---------------------------------------------------------------------------
def _hash_password(password: str, salt: Optional[bytes] = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return f"pbkdf2${_PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def _verify_password(password: str, stored: str) -> bool:
    try:
        _, iters, salt_hex, digest_hex = stored.split("$")
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iters)
        )
        return secrets.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


# ---------------------------------------------------------------------------
# Chargement / persistance de users.yaml
# ---------------------------------------------------------------------------
def load_users() -> Dict[str, Dict]:
    """Charge users.yaml. Hash les mots de passe en clair et réécrit le fichier."""
    global _users
    _users = {}
    if not USERS_FILE.exists():
        return _users

    raw = yaml.safe_load(USERS_FILE.read_text(encoding="utf-8")) or {}
    users: List[Dict] = raw.get("users") or []
    dirty = False

    for u in users:
        login = str(u.get("login", "")).strip().lower()
        if not login:
            continue
        # Hash des mots de passe laissés en clair
        if u.get("password"):
            u["password_hash"] = _hash_password(str(u.pop("password")))
            dirty = True
        u.setdefault("role", "user")
        u.setdefault("sources", [])
        _users[login] = u

    if dirty:
        USERS_FILE.write_text(
            yaml.safe_dump({"users": users}, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        print("✓ users.yaml : mots de passe hashés et fichier réécrit")

    print(f"✓ {len(_users)} utilisateur(s) chargé(s) depuis users.yaml")
    return _users


def save_users() -> None:
    """Persiste l'état courant (ex. après ajout d'un répertoire personnel)."""
    USERS_FILE.write_text(
        yaml.safe_dump({"users": list(_users.values())}, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )


def auth_enabled() -> bool:
    return bool(_users)


def get_user(login: str) -> Optional[Dict]:
    return _users.get((login or "").strip().lower())


def all_users() -> List[Dict]:
    return list(_users.values())


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------
def login(login_: str, password: str) -> Optional[str]:
    """Vérifie les identifiants. Retourne un token de session, ou None."""
    user = get_user(login_)
    if not user or not _verify_password(password, user.get("password_hash", "")):
        return None
    token = secrets.token_urlsafe(32)
    _sessions[token] = {"login": user["login"], "expires": time.time() + _TOKEN_TTL_S}
    return token


def logout(token: str) -> None:
    _sessions.pop(token, None)


def user_from_token(token: Optional[str]) -> Optional[Dict]:
    """Résout un token de session en utilisateur (None si invalide/expiré)."""
    if not token:
        return None
    sess = _sessions.get(token)
    if not sess:
        return None
    if sess["expires"] < time.time():
        _sessions.pop(token, None)
        return None
    return get_user(sess["login"])


def public_view(user: Dict) -> Dict:
    """Représentation d'un utilisateur sans données sensibles."""
    return {
        "login": user["login"],
        "prenom": user.get("prenom", ""),
        "nom": user.get("nom", ""),
        "role": user.get("role", "user"),
        "sources": user.get("sources", []),
    }
