# -*- coding: utf-8 -*-
"""Rendu du ``SOUL.md`` d'un profil a Pulse Chat (capacite ``soul_export``).

Contrat : docs/11 § 11 de l'app (#809 § 3.6) et #992 (import depuis un AUTRE
profil Hermes de la meme organisation). L'app envoie une trame
``{type: "soul.export", profile, requestId}`` ; le plugin lit le ``SOUL.md`` du
HERMES_HOME de ce profil et le rend UNE fois par
``POST /api/agent/soul-exports/:requestId`` ``{ content }``. L'app garde la
demande et le contenu dans un magasin ephemere (15 min, reserve au demandeur),
et rien n'est stocke avant qu'un humain l'accepte.

Echecs (route additive ``…/:requestId/fail`` ``{ code }``) :

  - ``too_large``  : plus de 64 Kio en octets UTF-8 — JAMAIS tronque ;
  - ``unreadable`` : fichier illisible ou pas en UTF-8 — jamais « repare ».

Un Pulse anterieur a cette route repond 404 : pour un SOUL trop grand, le plugin
envoie alors ``{ content }`` tel quel et l'app repond 413 ; pour un SOUL
illisible, il n'envoie rien de plus.

Invariant : le CONTENU n'apparait dans aucun journal ni message d'erreur.
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Iterator, NamedTuple, Optional

#: Cle annoncee dans ``capabilities.features`` du ``hello``.
SOUL_EXPORT_FEATURE = "soul_export"

#: Plafond du contenu, en OCTETS UTF-8 (``SOUL_EXPORT_MAX_BYTES`` de l'app).
MAX_SOUL_BYTES = 65_536

FAIL_TOO_LARGE = "too_large"
FAIL_UNREADABLE = "unreadable"

SOUL_FILENAME = "SOUL.md"


class SoulRead(NamedTuple):
    """Resultat de la lecture : ``code`` vaut ``None`` (succes) ou un code d'echec.

    ``content`` est rempli pour un succes, et pour ``too_large`` quand le texte
    est bien de l'UTF-8 (repli vers un Pulse sans route ``/fail``).
    """

    code: Optional[str]
    content: Optional[str]


def soul_export_available() -> bool:
    """Hermes est-il la ? Meme regle que ``memory_export`` : sans
    ``hermes_constants``, la capacite n'est PAS annoncee."""
    try:
        import hermes_constants  # noqa: F401
    except Exception:
        return False
    return True


def read_soul(home: Path) -> SoulRead:
    """Lit ``<home>/SOUL.md``. Absent ou vide => ``""`` (contrat de l'app).

    Ne leve jamais. Le texte entier est lu meme au-dela du plafond : le repli
    vers un Pulse sans route ``/fail`` l'envoie tel quel (l'app repond 413).
    """
    path = home / SOUL_FILENAME
    try:
        if not path.exists():
            return SoulRead(None, "")
        if not path.is_file():
            return SoulRead(FAIL_UNREADABLE, None)
        raw = path.read_bytes()
    except OSError:
        return SoulRead(FAIL_UNREADABLE, None)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return SoulRead(FAIL_UNREADABLE, None)
    if len(raw) > MAX_SOUL_BYTES:
        return SoulRead(FAIL_TOO_LARGE, text)
    return SoulRead(None, text)


@contextlib.contextmanager
def profile_home(profile: str) -> Iterator[Path]:
    """HERMES_HOME du profil — meme scope que la fiche de capacites."""
    from .capabilities import _profile_scope

    with _profile_scope(profile or ""):
        from hermes_constants import get_hermes_home

        yield Path(get_hermes_home())


def read_profile_soul(profile: str) -> SoulRead:
    """``read_soul`` dans le HERMES_HOME du profil. Ne leve jamais."""
    try:
        with profile_home(profile) as home:
            return read_soul(home)
    except Exception:
        return SoulRead(FAIL_UNREADABLE, None)
