# -*- coding: utf-8 -*-
"""Transit ephemere vers un connecteur — partie PURE (URL, nom, resultat).

Pourquoi ce module existe : remettre un fichier a SharePoint ou a un courriel
passait par le coffre (``pulse_vault_write`` puis ``source: "vault:<chemin>"``).
Pour un fichier de mots de passe, c'est inacceptable : le coffre est persistant,
versionne et telechargeable par TOUS les membres du canal — le secret y restait
en clair, archive compris. Le transit est un depot a usage unique :

    pulse_connector_transit(local_path, name?)
        -> POST /api/agent/connectors/transit-url
               {channelSlug, name, size, contentType}
           <- {url, reference: "transit:<32 hexa>/<nom>", contentType, ...}
        -> PUT <url>   (lien S3 presigne, octets EN FLUX)

``reference`` se passe en ``source`` de ``files.write`` (``action: "upload"``)
ou dans ``attachments`` d'un courriel. Le fichier n'est ni liste ni versionne ;
l'app l'efface apres la remise reussie, et au plus tard une heure apres le depot.

Deux choix qui ne se devinent pas :

- **Le secret n'est JAMAIS un argument.** L'outil ne prend qu'un chemin local :
  Hermes envoie au fil Pulse un apercu de chaque appel d'outil, debut des
  arguments compris — un ``content`` y aurait affiche les mots de passe.
- **Le PUT ne porte aucun en-tete de l'app.** L'URL est un lien presigne du
  stockage objet : le Bearer de service et le jeton de session n'ont rien a y
  faire. Taille et ``Content-Type`` sont SIGNES : on renvoie exactement ceux que
  le serveur a rendus.

Comme ``vault.py``, ce module ne fait pas d'I/O et n'importe aucun module
frere : il est testable seul. Le controle qui FAIT foi reste celui du serveur.
"""

import json
import os
from typing import Any, Dict, Optional, Tuple

TRANSIT_TOOL_NAME = "pulse_connector_transit"

#: Plafond du serveur (``transit_too_large``), verifie AVANT de demander le lien.
MAX_TRANSIT_FILE_BYTES = 100 * 1024 * 1024
MAX_TRANSIT_NAME_LENGTH = 255
REFERENCE_PREFIX = "transit:"

TRANSIT_DESCRIPTION = (
    "Remet un fichier de TON disque a un connecteur (OneDrive/SharePoint, piece "
    "jointe d'un courriel ou d'un evenement) SANS le deposer au coffre. A utiliser "
    "OBLIGATOIREMENT pour un fichier qui contient des secrets (mots de passe, cles, "
    "acces, identifiants) : le coffre est persistant, versionne et lisible par tous "
    "les membres du canal — jamais pulse_vault_write ni `vault:` pour ces fichiers. "
    "Ecris d'abord le fichier sur ton disque, puis donne son `local_path` (jamais "
    "son contenu en argument : les arguments des outils s'affichent dans le fil). "
    "Le resultat donne `reference` (`transit:...`), a passer en `source` de "
    "connector_files_write (`action: \"upload\"`) ou dans `attachments` de "
    "connector_mail_draft / connector_mail_send / connector_calendar_write. Usage "
    "UNIQUE, valable une heure, dans cette conversation ; le fichier n'est ni liste "
    "ni versionne et il est efface apres la remise. Pour un simple TEXTE vers "
    "SharePoint, connector_files_write accepte aussi `content` + `name` directement. "
    "Le canal est celui de la conversation en cours : tu ne le passes pas."
)

TRANSIT_SCHEMA: Dict[str, Any] = {
    "name": TRANSIT_TOOL_NAME,
    "description": TRANSIT_DESCRIPTION,
    "parameters": {
        "type": "object",
        "properties": {
            "local_path": {
                "type": "string",
                "description": (
                    "Chemin du fichier a remettre sur TON disque (absolu de "
                    "preference, ex. `/opt/data/cache/scratch/acces.xlsx`), "
                    "100 Mo au plus. Jamais le contenu lui-meme."
                ),
            },
            "name": {
                "type": "string",
                "maxLength": MAX_TRANSIT_NAME_LENGTH,
                "description": (
                    "Facultatif : nom du fichier chez le destinataire, extension "
                    "comprise, sans `/` ni `\\` (ex. `acces-client.xlsx`). Par "
                    "defaut : le nom du fichier local."
                ),
            },
        },
        "required": ["local_path"],
    },
}


class TransitError(ValueError):
    """Refus local, avant tout appel reseau. ``code`` est rendu au modele."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def transit_url(base_url: str) -> str:
    """URL de la demande de lien de transit."""
    return "%s/api/agent/connectors/transit-url" % base_url.rstrip("/")


def normalize_transit_name(raw: Any) -> str:
    """Valide un nom de fichier de transit et le renvoie tel quel.

    Refuse (plutot que de « nettoyer » en silence) ce que le serveur refuserait
    (``transit_invalid_name``) : un nom reecrit dans le dos de l'agent
    arriverait chez le destinataire sous un autre nom que celui annonce.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise TransitError("transit_invalid_name", "nom de fichier vide")
    if raw != raw.strip():
        raise TransitError("transit_invalid_name", "espaces en bordure du nom")
    if len(raw) > MAX_TRANSIT_NAME_LENGTH:
        raise TransitError("transit_invalid_name", "nom de fichier trop long")
    if "/" in raw or "\\" in raw:
        raise TransitError("transit_invalid_name", "un nom de fichier, pas un chemin (ni `/` ni `\\`)")
    if any(ord(char) < 32 or ord(char) == 127 for char in raw):
        raise TransitError("transit_invalid_name", "caractere de controle dans le nom")
    if raw in (".", ".."):
        raise TransitError("transit_invalid_name", "nom reserve")
    return raw


def transit_name_for(local_path: str, name: Any = None) -> str:
    """Nom donne, ou a defaut celui du fichier local — valide dans les deux cas."""
    if name is None or (isinstance(name, str) and not name.strip()):
        return normalize_transit_name(os.path.basename(local_path))
    return normalize_transit_name(name)


def build_transit_payload(
    channel_slug: str, name: str, size: int, content_type: Optional[str] = None
) -> Dict[str, Any]:
    """Corps du POST. ``contentType`` OMIS quand il est vide : le serveur choisit."""
    payload: Dict[str, Any] = {"channelSlug": channel_slug, "name": name, "size": int(size)}
    if content_type:
        payload["contentType"] = content_type
    return payload


def parse_transit_grant(body: Any) -> Tuple[str, str, str, Optional[int]]:
    """``(url, contentType, reference, expiresAfterSeconds)`` de la reponse.

    Une reponse 2xx incomplete est un REFUS : sans ``url`` on n'a rien a
    envoyer, et sans ``reference`` en ``transit:`` l'agent passerait au
    connecteur quelque chose qui ne designe pas le fichier depose.
    """
    if not isinstance(body, dict):
        raise TransitError("app_unavailable", "reponse de l'app illisible")
    url = body.get("url")
    content_type = body.get("contentType")
    reference = body.get("reference")
    if not isinstance(url, str) or not url:
        raise TransitError("app_unavailable", "l'app n'a pas rendu de lien de depot")
    if not isinstance(reference, str) or not reference.startswith(REFERENCE_PREFIX):
        raise TransitError("app_unavailable", "l'app n'a pas rendu de reference `transit:`")
    if not isinstance(content_type, str) or not content_type:
        content_type = "application/octet-stream"
    expires = body.get("expiresAfterSeconds")
    expires_after = expires if isinstance(expires, int) and not isinstance(expires, bool) else None
    return url, content_type, reference, expires_after


def error_code(status: int, body: Any) -> Tuple[str, str]:
    """``(code, message)`` d'un refus de l'app : ``data.code`` d'abord, sinon le statut.

    Les routes connecteur portent le motif dans ``data.code`` : « HTTP 400 »
    seul ne dirait pas au modele si c'est le nom ou la taille qu'il doit
    corriger.
    """
    code = None
    message = f"HTTP {status}" if status else "Pulse Chat n'a pas repondu"
    if isinstance(body, dict):
        data = body.get("data")
        if isinstance(data, dict) and isinstance(data.get("code"), str):
            code = data["code"]
        text = body.get("statusMessage") or body.get("message")
        if isinstance(text, str) and text.strip():
            message = f"HTTP {status} : {text.strip()}" if status else text.strip()
    if code is None:
        code = _STATUS_CODES.get(status) or ("app_unavailable" if status >= 500 or status == 0 else "not_sent")
    return code, message


def _dump(value: Dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False)


def transit_result(reference: str, name: str, size: int, expires_after: Optional[int]) -> str:
    delay = (
        f"{expires_after // 60} min" if isinstance(expires_after, int) and expires_after >= 60 else "une heure"
    )
    return _dump(
        {
            "status": "uploaded",
            "reference": reference,
            "name": name,
            "size": size,
            "expiresAfterSeconds": expires_after,
            "next": (
                f"Fichier depose en transit (rien au coffre). Passe `{reference}` en "
                "`source` de connector_files_write (`action: \"upload\"`), ou dans "
                "`attachments` de connector_mail_draft / connector_mail_send / "
                f"connector_calendar_write, dans les {delay} et dans CETTE conversation. "
                "Usage unique : la remise reussie l'efface. Ne recopie jamais le contenu "
                "du fichier dans la conversation."
            ),
        }
    )


def transit_refused(code: str, message: str) -> str:
    return _dump(
        {
            "status": "refused",
            "code": code,
            "message": message,
            "next": _ADVICE.get(code, _ADVICE["not_sent"]),
        }
    )


_STATUS_CODES = {
    400: "invalid_request",
    401: "not_authorized",
    403: "not_authorized",
    404: "not_found",
    409: "conflict",
    413: "transit_too_large",
    501: "transit_unavailable",
}

_ADVICE = {
    "transit_invalid_name": (
        "Le nom est refuse (voir `message`) : donne un simple nom de fichier, "
        "extension comprise, sans `/` ni `\\`, puis rappelle l'outil."
    ),
    "transit_invalid_size": (
        "La taille annoncee est refusee (fichier vide ?). Verifie le fichier local, "
        "puis rappelle l'outil."
    ),
    "transit_too_large": (
        "Le fichier depasse 100 Mo. Compresse-le ou decoupe-le, ou dis-le a l'humain."
    ),
    "transit_unavailable": (
        "Cette instance de Pulse Chat n'a pas de stockage de transit. N'utilise PAS "
        "le coffre a la place pour un fichier de secrets : dis a l'humain que la "
        "remise est impossible sur cette instance."
    ),
    "channel_archived": "La conversation est archivee : rien ne peut y etre remis. Dis-le a l'humain.",
    "agent_credential_required": (
        "Cette action exige un secret d'agent (AgentCredential). Le deploiement doit "
        "definir PULSE_CHAT_AGENT_TOKEN — ne pas reessayer ; dis-le a l'humain."
    ),
    "upload_rejected": (
        "Le stockage a refuse le depot (lien expire, ou fichier modifie pendant "
        "l'envoi). Rappelle l'outil une fois : il demande un lien neuf."
    ),
    "invalid_request": "Un parametre est invalide (voir `message`) : corrige-le et rappelle l'outil.",
    "local_file_not_found": (
        "Le fichier n'existe pas la ou la passerelle Pulse Chat le cherche. Verifie le "
        "chemin (absolu de preference). Si ton terminal tourne dans un bac a sable "
        "separe, son disque n'est pas celui de la passerelle : dis-le a l'humain."
    ),
    "local_file_invalid": "Donne le chemin d'un FICHIER, pas d'un dossier, puis rappelle l'outil.",
    "local_file_forbidden": (
        "Ce fichier porte les secrets de la PASSERELLE elle-meme (jetons, cles du bot) "
        "ou n'est pas un vrai fichier : il ne sort jamais, transit compris. Ne "
        "reessaie pas ; si un humain l'a demande, explique-lui pourquoi. Si c'est un "
        "fichier que TU as produit (nomme `credentials.json`, `.env`...), renomme-le "
        "(ex. `acces-client.json`) et rappelle l'outil."
    ),
    "not_found": (
        "Pulse Chat ne connait pas (encore) le transit, ou la conversation est "
        "introuvable. Ne reessaie pas et n'utilise PAS le coffre a la place pour un "
        "fichier de secrets : dis a l'humain que la remise est impossible pour l'instant."
    ),
    "file_too_large": "Le fichier depasse 100 Mo. Compresse-le ou decoupe-le, ou dis-le a l'humain.",
    "not_authorized": (
        "Ton agent n'est pas autorise a deposer pour ce canal. Dis-le a l'humain : "
        "un administrateur doit le rattacher au canal."
    ),
    "conflict": (
        "L'app refuse pour l'instant (ton identite d'agent n'est peut-etre pas encore "
        "etablie apres une reconnexion). Reessaie une fois dans quelques secondes ; "
        "sinon dis-le a l'humain."
    ),
    "no_channel": "Cet outil ne marche que dans une conversation Pulse Chat.",
    "not_connected": (
        "Pulse Chat est injoignable pour l'instant. Dis a l'humain que tu n'as pas pu "
        "remettre le fichier ; ne pretends pas l'avoir fait."
    ),
    "app_unavailable": (
        "L'app Pulse Chat a echoue. Reessaie une fois ; sinon dis a l'humain que le "
        "fichier n'a pas pu etre remis. Ne pretends pas l'avoir fait."
    ),
    "not_sent": (
        "Le depot n'a pas abouti. Dis-le a l'humain ; ne pretends pas avoir remis le "
        "fichier. N'utilise PAS le coffre a la place pour un fichier de secrets."
    ),
}
