# -*- coding: utf-8 -*-
"""Export des skills PROPRES d'un profil Hermes vers Pulse Chat (``skills_export``).

Contrat : #992 de l'app (spec plugin validee, issuecomment-7614476113). Pulse
importe les skills d'un agent Hermes SOURCE comme skills d'organisation
(source ``import_hermes``). Deux temps, chacun une trame ``skills.export`` et
UNE reponse ``POST /api/agent/skills-exports/:requestId`` :

  - ``inventory`` : liste SANS contenu — nom, provenance, statut, tailles,
    empreinte par fichier, fichiers ecartes (chemin + code, jamais d'extrait) ;
  - ``content``   : contenu des seuls skills choisis (``names``), statut ``ok``
    uniquement, 25 Mio de fichiers bruts au plus par reponse.

Echecs : ``POST …/:requestId/fail`` ``{code: busy|build_failed|too_large}``.

Regles :

  - seuls les skills de provenance ``agent`` (propres au profil) par defaut ;
    ``hub`` et ``bundled`` (skills generiques d'Hermes) sur demande EXPLICITE ;
  - provenance en ECHEC FERME : si la liste des skills du hub ou des skills
    livres avec Hermes est introuvable, rien n'est exportable
    (``provenance_unknown``) — sinon un skill generique passerait pour propre ;
  - limites du registre de Pulse (``shared/agentSkills.ts``) : ``SKILL.md`` de
    64 Kio, 20 fichiers annexes, 5 Mio d'annexes. Un skill hors limite est
    SIGNALE, jamais tronque, et son contenu n'est jamais envoye ;
  - filtre de secrets, fichier par fichier : un fichier suspect est ECARTE et
    signale par son chemin et un code ; un ``SKILL.md`` suspect ecarte le skill
    entier. Filtre PAR MOTIFS : utile, non exhaustif ; Pulse refiltre ;
  - liens symboliques jamais suivis, chemins relatifs surs seulement ;
  - AUCUN contenu dans un journal ni dans un message d'erreur.

Fonctions SYNCHRONES (disque) : l'adaptateur les appelle par ``asyncio.to_thread``.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Set, Tuple

#: Cle annoncee dans ``capabilities.features`` du ``hello``.
SKILLS_EXPORT_FEATURE = "skills_export"

MODE_INVENTORY = "inventory"
MODE_CONTENT = "content"

PROVENANCES = ("agent", "hub", "bundled")
DEFAULT_PROVENANCES = ("agent",)

FAIL_BUSY = "busy"
FAIL_BUILD = "build_failed"
FAIL_TOO_LARGE = "too_large"

# Limites du registre de Pulse (``shared/agentSkills.ts``).
MAX_MARKDOWN_BYTES = 64 * 1024
MAX_FILES = 20  # fichiers EN PLUS du SKILL.md
MAX_TOTAL_BYTES = 5 * 1024 * 1024  # total des fichiers annexes
NAME_RE = re.compile(r"^[a-z0-9-]{2,64}$")

#: Plafond de fichiers BRUTS (SKILL.md compris) d'une reponse ``content``.
MAX_CONTENT_RESPONSE_BYTES = 25 * 1024 * 1024
#: Skills listes au plus dans un inventaire, noms demandes au plus.
MAX_INVENTORY_SKILLS = 200
MAX_NAMES = 100
#: Profondeur des dossiers de skills sous ``skills/``.
MAX_DEPTH = 6
#: Fichiers parcourus au plus dans UN skill (garde-fou contre un dossier
#: demesure : au-dela, le skill est ``too_many_files`` sans tout parcourir).
MAX_WALK_ENTRIES = 1000
#: Description renvoyee dans l'inventaire (affichage seulement).
MAX_DESCRIPTION_CHARS = 1024

SKILL_MARKDOWN = "SKILL.md"

# Statuts d'un skill (par priorite decroissante).
ST_OK = "ok"
ST_PROVENANCE_UNKNOWN = "provenance_unknown"
ST_UNREADABLE = "unreadable"
ST_NO_FRONTMATTER = "no_frontmatter"
ST_NAME_INVALID = "name_invalid"
ST_NAME_DUPLICATE = "name_duplicate"
ST_SECRET_IN_SKILL_MD = "secret_in_skill_md"
ST_TOO_LARGE = "too_large"
ST_TOO_MANY_FILES = "too_many_files"

# Codes d'un fichier ecarte.
EX_DOTENV = "dotenv"
EX_CREDENTIAL_FILE = "credential_file"
EX_PRIVATE_KEY = "private_key"
EX_TOKEN = "token"
EX_SECRET_ASSIGNMENT = "secret_assignment"
EX_BINARY = "binary_unscanned"
EX_SYMLINK = "symlink"
EX_INVALID_PATH = "invalid_path"
EX_IGNORED = "ignored"
EX_UNREADABLE = "unreadable"

_IGNORED_DIRS = {".git", "__pycache__", "node_modules", ".venv", ".mypy_cache", ".pytest_cache"}
_IGNORED_FILES = {".DS_Store", "Thumbs.db"}
_IGNORED_SUFFIXES = (".pyc", ".pyo")

#: Binaires acceptes sans lecture de texte (images, PDF).
_SAFE_BINARY_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".pdf"}

_CREDENTIAL_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".kdbx", ".jks", ".keystore", ".ppk"}
_CREDENTIAL_NAMES = {".npmrc", ".netrc", ".pypirc", ".pgpass", ".git-credentials", ".dockercfg"}
_CREDENTIAL_PREFIXES = ("id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "credentials", "kubeconfig", "service-account")

# ── Motifs de secrets (contenu) ──────────────────────────────────────────────

_PRIVATE_KEY_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")

#: Jetons a prefixe connu (au moins ``TOKEN_PREFIXES`` de Pulse,
#: ``shared/agentMcpServers.ts``), suivis d'une partie aleatoire.
_TOKEN_RES = [
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{16,}"),
    re.compile(r"\b[srp]k_(?:live|test)_[A-Za-z0-9]{16,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bxapp-[A-Za-z0-9-]{10,}"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"),
    re.compile(r"\bya29\.[0-9A-Za-z_-]{20,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    re.compile(r"\bpc[ar]_[A-Za-z0-9_-]{12,}"),
    re.compile(r"\bptk_[A-Za-z0-9_-]{12,}"),
    re.compile(r"\bhf_[A-Za-z0-9]{20,}"),
    re.compile(r"\bnpm_[A-Za-z0-9]{30,}"),
    re.compile(r"\b(?:Bearer|Basic)\s+[A-Za-z0-9._~+/-]{20,}=*"),
]

#: ``password = valeur`` : TOUTE valeur litterale est suspecte (motif
#: ``password`` de Pulse), sauf gabarit ou expression de code evidents.
_PASSWORD_RE = re.compile(
    r"(?i)(?:mot de passe|\b(?:password|passwd|pwd))\b[\"']?\s*[:=]\s*[\"']?([^\s\"'`,;]+)"
)
#: ``api_key`` / ``token`` / ``secret``… suivis (avec ou sans ``:``/``=``)
#: d'une valeur de 16 caracteres au moins (motif ``api_token`` de Pulse).
_KEY_RE = re.compile(
    r"(?i)\b(?:api[_-]?key|apikey|token|secret|bearer|access[_-]?key)\b[\"']?\s*[:=]?\s*[\"']?([A-Za-z0-9_\-.]{16,})"
)
_PLACEHOLDER_HINTS = ("xxx", "your", "changeme", "change_me", "example", "placeholder", "redacted", "dummy", "...", "***")
#: Expressions de code : la valeur est LUE ailleurs, elle n'est pas ecrite ici.
_CODE_HINTS = ("(", "[", "os.environ", "process.env", "getenv", "env.", "secrets.", "vault")
_EMPTY_VALUES = {"null", "none", "nil", "true", "false", "undefined", '""', "''"}

_TOKEN_CHARS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-+/=")


def _random_run(text: str) -> bool:
    """Meme regle que ``looksLikeSecretValue`` de Pulse : une suite d'au moins
    32 caracteres de jeton melant 8 lettres et 4 chiffres."""
    run = letters = digits = 0
    for c in text:
        if c in _TOKEN_CHARS:
            run += 1
            if c.isalpha():
                letters += 1
            elif c.isdigit():
                digits += 1
            if run >= 32 and letters >= 8 and digits >= 4:
                return True
        else:
            run = letters = digits = 0
    return False


def _is_placeholder(value: str) -> bool:
    low = value.lower()
    if value[:1] in "<${%[(":
        return True
    if low in _EMPTY_VALUES:
        return True
    return any(hint in low for hint in _PLACEHOLDER_HINTS + _CODE_HINTS)


def secret_in_text(text: str) -> Optional[str]:
    """Code du premier motif de secret reconnu dans ``text``, ou ``None``.

    Ne rend JAMAIS l'extrait : seul le code sort d'ici.
    """
    if _PRIVATE_KEY_RE.search(text):
        return EX_PRIVATE_KEY
    for regex in _TOKEN_RES:
        if regex.search(text):
            return EX_TOKEN
    if _random_run(text):
        return EX_TOKEN
    for regex in (_PASSWORD_RE, _KEY_RE):
        for match in regex.finditer(text):
            if not _is_placeholder(match.group(1)):
                return EX_SECRET_ASSIGNMENT
    return None


def secret_in_name(name: str) -> Optional[str]:
    """Code d'un NOM de fichier qui porte des secrets par nature, ou ``None``."""
    low = name.lower()
    if low in (".env", ".envrc") or low.startswith(".env.") or low.endswith(".env"):
        return EX_DOTENV
    if low in _CREDENTIAL_NAMES:
        return EX_CREDENTIAL_FILE
    if os.path.splitext(low)[1] in _CREDENTIAL_SUFFIXES:
        return EX_CREDENTIAL_FILE
    if low.startswith(_CREDENTIAL_PREFIXES):
        return EX_CREDENTIAL_FILE
    return None


def _looks_binary(raw: bytes) -> bool:
    if b"\x00" in raw[:8192]:
        return True
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False


def scan_file(name: str, raw: bytes) -> Optional[str]:
    """Code d'ecart d'un fichier annexe (nom puis contenu), ou ``None`` s'il part."""
    code = secret_in_name(name)
    if code:
        return code
    if _looks_binary(raw):
        if os.path.splitext(name.lower())[1] in _SAFE_BINARY_SUFFIXES:
            return None
        return EX_BINARY
    return secret_in_text(raw.decode("utf-8"))


# ── En-tete du SKILL.md ──────────────────────────────────────────────────────


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def read_frontmatter(markdown: str) -> Optional[Dict[str, Optional[str]]]:
    """``{name, description}`` de l'en-tete YAML minimal, ou ``None`` sans en-tete.

    Valeurs sur une ligne, ou scalaires ``>`` / ``|`` (lignes indentees qui
    suivent, jointes par un espace : affichage seulement)."""
    lines = markdown.split("\n")
    if not lines or lines[0].strip() != "---":
        return None
    found: Dict[str, Optional[str]] = {"name": None, "description": None}
    i = 1
    while i < len(lines) and i < 400:
        line = lines[i].rstrip("\r")
        if line.strip() == "---":
            return found
        if line[:1] not in (" ", "\t") and ":" in line:
            key, _, value = line.partition(":")
            key, value = key.strip(), value.strip()
            if value in (">", "|", ">-", "|-", ">+", "|+"):
                block: List[str] = []
                while i + 1 < len(lines) and lines[i + 1][:1] in (" ", "\t"):
                    i += 1
                    block.append(lines[i].strip())
                value = " ".join(b for b in block if b)
            if key in found:
                found[key] = _unquote(value)
        i += 1
    return None


# ── Chemins ──────────────────────────────────────────────────────────────────

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f\\]")
#: Code interne du parcours : trop d'entrees dans un skill (jamais rendu).
_TOO_MANY = "__too_many__"


def safe_relative(path: str) -> bool:
    """Chemin relatif POSIX sur : segments non vides, ni ``.`` ni ``..``, sans
    caractere de controle ni antislash, 512 caracteres au plus."""
    if not path or len(path) > 512 or path.startswith("/") or _CONTROL_RE.search(path):
        return False
    return all(seg not in ("", ".", "..") for seg in path.split("/"))


# ── Parcours ─────────────────────────────────────────────────────────────────


def find_skill_dirs(root: Path) -> List[Path]:
    """Dossiers qui contiennent un ``SKILL.md`` sous ``root``, 6 niveaux au plus,
    sans suivre de lien symbolique ni entrer dans un dossier cache ou ignore."""
    found: List[Path] = []
    if not root.is_dir() or root.is_symlink():
        return found

    def visit(directory: Path, depth: int) -> None:
        try:
            entries = sorted(os.scandir(directory), key=lambda e: e.name)
        except OSError:
            return
        if any(e.name == SKILL_MARKDOWN and e.is_file(follow_symlinks=False) for e in entries):
            found.append(directory)
        if depth >= MAX_DEPTH:
            return
        for entry in entries:
            if entry.name.startswith(".") or entry.name in _IGNORED_DIRS:
                continue
            if entry.is_dir(follow_symlinks=False):
                visit(Path(entry.path), depth + 1)

    visit(root, 0)
    return found


def _walk_skill(skill_dir: Path, nested: Set[Path]) -> Iterator[Tuple[str, Optional[os.DirEntry], Optional[str]]]:
    """``(chemin relatif, entree, code d'ecart)`` de chaque fichier du skill.

    Un sous-dossier qui est lui-meme un skill n'en fait pas partie. Un dossier
    ignore (``.git``…) ou un lien symbolique est rendu une fois, ecarte."""
    count = 0
    stack: List[Tuple[Path, str]] = [(skill_dir, "")]
    while stack:
        directory, prefix = stack.pop()
        try:
            entries = sorted(os.scandir(directory), key=lambda e: e.name)
        except OSError:
            yield (prefix.rstrip("/") or ".", None, EX_UNREADABLE)
            continue
        for entry in entries:
            count += 1
            if count > MAX_WALK_ENTRIES:
                yield ("", None, _TOO_MANY)
                return
            rel = prefix + entry.name
            if entry.is_symlink():
                yield (rel, None, EX_SYMLINK)
            elif entry.is_dir(follow_symlinks=False):
                if Path(entry.path) in nested:
                    continue
                if entry.name in _IGNORED_DIRS:
                    yield (rel + "/", None, EX_IGNORED)
                    continue
                stack.append((Path(entry.path), rel + "/"))
            elif entry.is_file(follow_symlinks=False):
                if entry.name in _IGNORED_FILES or entry.name.endswith(_IGNORED_SUFFIXES):
                    yield (rel, None, EX_IGNORED)
                elif not safe_relative(rel):
                    yield (rel if not _CONTROL_RE.search(rel) else "?", None, EX_INVALID_PATH)
                else:
                    yield (rel, entry, None)
            # autres types (socket, fifo, peripherique) : ignores sans bruit


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def skill_digest(files: Iterable[Mapping[str, Any]]) -> str:
    """Empreinte de comparaison du PLUGIN (pas celle de Pulse) : sha256 des
    lignes ``chemin\\0sha256\\n`` triees, ``SKILL.md`` compris."""
    h = hashlib.sha256()
    for item in sorted(files, key=lambda f: f["path"]):
        h.update(("%s\0%s\n" % (item["path"], item["sha256"])).encode("utf-8"))
    return h.hexdigest()


def scan_skill(skill_dir: Path, root: Path, nested: Set[Path], keep_bytes: bool = False) -> Dict[str, Any]:
    """Fiche d'un skill. Avec ``keep_bytes``, garde le contenu sous la cle
    privee ``_content`` (jamais dans une reponse d'inventaire)."""
    rel_dir = skill_dir.relative_to(root).as_posix()
    report: Dict[str, Any] = {
        "name": None,
        "dir": rel_dir if rel_dir != "." else "",
        "description": None,
        "status": ST_OK,
        "markdownBytes": 0,
        "fileCount": 0,
        "totalBytes": 0,
        "files": [],
        "excluded": [],
    }
    content: Dict[str, bytes] = {}
    md_path = skill_dir / SKILL_MARKDOWN
    try:
        md_raw = md_path.read_bytes()
        markdown = md_raw.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        report["status"] = ST_UNREADABLE
        return report
    report["markdownBytes"] = len(md_raw)
    md_sha = _sha256(md_raw)
    header = read_frontmatter(markdown)
    if header is None:
        report["status"] = ST_NO_FRONTMATTER
    else:
        name = (header.get("name") or "").strip()
        report["name"] = name or None
        description = header.get("description")
        report["description"] = description[:MAX_DESCRIPTION_CHARS] if description else None
        if not NAME_RE.match(name):
            report["status"] = ST_NAME_INVALID
            report["name"] = name
    md_secret = secret_in_text(markdown)
    if md_secret:
        # Rien de l'en-tete d'un SKILL.md suspect ne sort (le secret peut y etre).
        report["description"] = None
        if report["status"] == ST_OK:
            report["status"] = ST_SECRET_IN_SKILL_MD
    if report["status"] == ST_NAME_INVALID:
        report["name"] = None  # ``dir`` suffit a le designer

    files: List[Dict[str, Any]] = []
    excluded: List[Dict[str, str]] = []
    total = 0
    too_many_entries = False
    # Une limite franchie rend le skill non exportable : on ne lit plus rien,
    # on compte (``stat``) pour signaler les vraies tailles.
    over = len(md_raw) > MAX_MARKDOWN_BYTES
    for rel, entry, code in _walk_skill(skill_dir, nested):
        if code == _TOO_MANY:
            too_many_entries = True
            break
        if rel == SKILL_MARKDOWN:
            continue
        if code is not None:
            excluded.append({"path": rel, "reason": code})
            continue
        assert entry is not None
        name_code = secret_in_name(entry.name)
        if name_code:
            excluded.append({"path": rel, "reason": name_code})
            continue
        try:
            size = entry.stat(follow_symlinks=False).st_size
        except OSError:
            excluded.append({"path": rel, "reason": EX_UNREADABLE})
            continue
        if over or size > MAX_TOTAL_BYTES:
            # Hors limite quoi qu'il contienne : ni lu ni envoye, compte tel quel.
            files.append({"path": rel, "size": size, "sha256": None})
            total += size
            over = True
            continue
        try:
            raw = Path(entry.path).read_bytes()
        except OSError:
            excluded.append({"path": rel, "reason": EX_UNREADABLE})
            continue
        file_code = scan_file(entry.name, raw)
        if file_code:
            excluded.append({"path": rel, "reason": file_code})
            continue
        files.append({"path": rel, "size": len(raw), "sha256": _sha256(raw)})
        total += len(raw)
        if keep_bytes:
            content[rel] = raw
        if total > MAX_TOTAL_BYTES or len(files) > MAX_FILES:
            over = True

    files.sort(key=lambda f: f["path"])
    excluded.sort(key=lambda f: f["path"])
    report["files"] = files
    report["excluded"] = excluded
    report["fileCount"] = len(files)
    report["totalBytes"] = total
    report["digest"] = skill_digest(
        [{"path": SKILL_MARKDOWN, "sha256": md_sha}] + [f for f in files if f["sha256"]]
    )

    if report["status"] == ST_OK:
        if len(md_raw) > MAX_MARKDOWN_BYTES or total > MAX_TOTAL_BYTES:
            report["status"] = ST_TOO_LARGE
        elif too_many_entries or len(files) > MAX_FILES:
            report["status"] = ST_TOO_MANY_FILES
    if keep_bytes and report["status"] == ST_OK:
        report["_markdown"] = markdown
        report["_content"] = content
    return report


# ── Provenance ───────────────────────────────────────────────────────────────


def provenance_of(name: Optional[str], dir_name: str, hub: Set[str], bundled: Set[str]) -> str:
    """``hub`` > ``bundled`` > ``agent``, par nom d'en-tete OU nom de dossier :
    au moindre doute, le skill n'est pas « propre »."""
    keys = {k for k in (name, dir_name) if k}
    if keys & hub:
        return "hub"
    if keys & bundled:
        return "bundled"
    return "agent"


def requested_provenances(raw: Any) -> List[str]:
    """Provenances demandees, defaut ``["agent"]`` ; inconnues ignorees."""
    if not isinstance(raw, list):
        return list(DEFAULT_PROVENANCES)
    wanted = [p for p in PROVENANCES if p in raw]
    return wanted or list(DEFAULT_PROVENANCES)


def requested_names(raw: Any) -> List[str]:
    """Noms demandes en mode ``content`` : conformes, sans doublon, 100 au plus."""
    if not isinstance(raw, list):
        return []
    names: List[str] = []
    for value in raw:
        if isinstance(value, str) and NAME_RE.match(value) and value not in names:
            names.append(value)
    return names[:MAX_NAMES]


# ── Assemblage ───────────────────────────────────────────────────────────────


def _public(report: Mapping[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in report.items() if not k.startswith("_")}


def scan_skills(
    root: Path,
    hub: Optional[Set[str]],
    bundled: Optional[Set[str]],
    disabled: Set[str],
    provenances: List[str],
    keep_bytes: bool = False,
    only: Optional[Set[str]] = None,
) -> Tuple[bool, List[Dict[str, Any]]]:
    """``(provenanceKnown, fiches)`` des skills de ``root`` retenus.

    ``hub`` ou ``bundled`` a ``None`` = liste introuvable => echec ferme."""
    known = hub is not None and bundled is not None
    dirs = find_skill_dirs(root)
    nested = set(dirs)
    reports: List[Dict[str, Any]] = []
    for skill_dir in dirs:
        others = nested - {skill_dir}
        report = scan_skill(skill_dir, root, others)
        if only is not None:
            if report["name"] not in only:
                continue
            # Mode contenu : seuls les skills demandes sont relus EN MEMOIRE.
            if keep_bytes and report["status"] == ST_OK:
                report = scan_skill(skill_dir, root, others, keep_bytes=True)
        dir_name = skill_dir.name
        if not known:
            report["provenance"] = None
            report["status"] = ST_PROVENANCE_UNKNOWN
            report.pop("_markdown", None)
            report.pop("_content", None)
        else:
            report["provenance"] = provenance_of(report["name"], dir_name, hub or set(), bundled or set())
            if report["provenance"] not in provenances:
                continue
        report["disabled"] = bool({report["name"], dir_name} & disabled)
        reports.append(report)
    # Deux dossiers pour un meme nom : aucun des deux n'est exportable.
    seen: Dict[str, int] = {}
    for report in reports:
        if report["name"]:
            seen[report["name"]] = seen.get(report["name"], 0) + 1
    for report in reports:
        if report["name"] and seen[report["name"]] > 1 and report["status"] == ST_OK:
            report["status"] = ST_NAME_DUPLICATE
            report.pop("_markdown", None)
            report.pop("_content", None)
    reports.sort(key=lambda r: (r["name"] or "", r["dir"]))
    return known, reports


def build_inventory(
    root: Path, hub: Optional[Set[str]], bundled: Optional[Set[str]], disabled: Set[str], provenances: List[str]
) -> Dict[str, Any]:
    """Corps de la reponse ``inventory`` (aucun contenu)."""
    known, reports = scan_skills(root, hub, bundled, disabled, provenances)
    listed = [_public(r) for r in reports[:MAX_INVENTORY_SKILLS]]
    return {"mode": MODE_INVENTORY, "provenanceKnown": known, "total": len(reports), "skills": listed}


def build_content(
    root: Path,
    hub: Optional[Set[str]],
    bundled: Optional[Set[str]],
    disabled: Set[str],
    provenances: List[str],
    names: List[str],
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """``(corps, None)`` de la reponse ``content``, ou ``(None, code d'echec)``.

    Seuls les skills ``ok`` partent ; un nom absent, hors provenance ou plus
    ``ok`` revient dans ``missing``. Au-dela de 25 Mio : ``too_large``, Pulse
    redemande par lots plus petits. Rien n'est jamais tronque."""
    known, reports = scan_skills(root, hub, bundled, disabled, provenances, keep_bytes=True, only=set(names))
    if not known:
        return {"mode": MODE_CONTENT, "skills": [], "missing": list(names)}, None
    by_name = {r["name"]: r for r in reports if r["status"] == ST_OK and "_content" in r}
    skills: List[Dict[str, Any]] = []
    missing: List[str] = []
    budget = 0
    for name in names:
        report = by_name.get(name)
        if report is None:
            missing.append(name)
            continue
        budget += report["markdownBytes"] + report["totalBytes"]
        if budget > MAX_CONTENT_RESPONSE_BYTES:
            return None, FAIL_TOO_LARGE
        files = [
            {
                "path": f["path"],
                "contentBase64": base64.b64encode(report["_content"][f["path"]]).decode("ascii"),
                "sha256": f["sha256"],
            }
            for f in report["files"]
        ]
        skills.append({"name": name, "digest": report["digest"], "markdown": report["_markdown"], "files": files})
    return {"mode": MODE_CONTENT, "skills": skills, "missing": missing}, None


# ── Hermes ───────────────────────────────────────────────────────────────────


def skills_export_available() -> bool:
    """Hermes est-il la ? Meme regle que ``memory_export``."""
    try:
        import hermes_constants  # noqa: F401
    except Exception:
        return False
    return True


def _read_lines(path: Path) -> Optional[List[str]]:
    """Lignes non vides d'un petit fichier de metadonnees ; ``None`` si illisible."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return None
    return [line.strip() for line in text.splitlines() if line.strip()]


def read_bundled_names(root: Path) -> Optional[Set[str]]:
    """Skills LIVRES avec Hermes : ``skills/.bundled_manifest`` (``nom:empreinte``
    par ligne) plus ``.curator_suppressed`` (livres retires par le curateur),
    comme ``tools.skill_usage._read_bundled_names`` d'Hermes.

    ECHEC FERME : la fonction d'Hermes rend un ensemble VIDE quand le manifeste
    manque — un skill livre passerait alors pour « propre ». Ici, manifeste
    absent ou illisible => ``None`` (provenance inconnue)."""
    manifest = root / ".bundled_manifest"
    if not manifest.is_file():
        return None
    lines = _read_lines(manifest)
    if lines is None:
        return None
    names = {line.split(":", 1)[0].strip() for line in lines}
    suppressed = root / ".curator_suppressed"
    if suppressed.exists():
        extra = _read_lines(suppressed)
        if extra is None:
            return None
        names |= {line for line in extra if not line.startswith("#")}
    return {n for n in names if n}


def read_hub_names(root: Path) -> Optional[Set[str]]:
    """Skills installes depuis le hub : cles de ``skills/.hub/lock.json`` plus le
    nom (en-tete) et le dossier de chaque ``install_path``, comme
    ``tools.skill_usage._read_hub_installed_names`` d'Hermes.

    Pas de verrou = aucun skill du hub (ensemble vide, connu). Verrou present
    mais illisible ou mal forme => ``None`` (ECHEC FERME)."""
    lock = root / ".hub" / "lock.json"
    if not lock.exists():
        return set()
    try:
        data = json.loads(lock.read_text(encoding="utf-8-sig", errors="replace"))
    except (OSError, ValueError):
        return None
    installed = data.get("installed") if isinstance(data, dict) else None
    if installed is None:
        installed = {}
    if not isinstance(installed, dict):
        return None
    names = {str(k) for k in installed}
    real_root = root.resolve()
    for entry in installed.values():
        install_path = entry.get("install_path") if isinstance(entry, dict) else None
        if not isinstance(install_path, str) or not install_path.strip():
            continue
        try:
            resolved = (root / install_path).resolve()
            resolved.relative_to(real_root)
        except (OSError, ValueError):
            continue
        names.add(resolved.name)
        try:
            header = read_frontmatter((resolved / SKILL_MARKDOWN).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            header = None
        if header and header.get("name"):
            names.add(str(header["name"]).strip())
    return names


@contextlib.contextmanager
def hermes_skills_context(profile: str) -> Iterator[Tuple[Path, Optional[Set[str]], Optional[Set[str]], Set[str]]]:
    """``(racine des skills, hub, bundled, desactives)`` du profil.

    ``hub`` / ``bundled`` valent ``None`` si leur liste est introuvable (echec
    ferme de la provenance) ; les desactives sont au mieux (affichage)."""
    from .capabilities import _profile_scope

    with _profile_scope(profile or ""):
        from hermes_constants import get_hermes_home

        root = Path(get_hermes_home()) / "skills"
        disabled: Set[str] = set()
        try:
            try:
                from hermes_cli.config import load_config
            except ImportError:  # pragma: no cover - depend de la version d'Hermes
                from hermes_cli.skills_config import load_config  # type: ignore[no-redef]
            from hermes_cli.skills_config import get_disabled_skills

            disabled = set(get_disabled_skills(load_config() or {}) or [])
        except Exception:
            disabled = set()
        yield root, read_hub_names(root), read_bundled_names(root), disabled


def run_export(profile: str, mode: str, provenances: List[str], names: List[str]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Point d'entree de l'adaptateur (dans un fil). ``(corps, code d'echec)``."""
    with hermes_skills_context(profile) as (root, hub, bundled, disabled):
        if mode == MODE_CONTENT:
            return build_content(root, hub, bundled, disabled, provenances, names)
        return build_inventory(root, hub, bundled, disabled, provenances), None
