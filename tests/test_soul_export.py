# -*- coding: utf-8 -*-
"""Rendu du ``SOUL.md`` a Pulse (``soul_export.py``, docs/11 § 11 de l'app, #992).

S'executent SANS hermes installe : le HERMES_HOME est un dossier temporaire et
l'HTTP un faux. Ce qui est verifie :

  - lecture : absent ou vide => ``""``, plafond de 64 Kio en OCTETS UTF-8
    (jamais tronque), fichier non UTF-8 => ``unreadable`` ;
  - l'adaptateur : UNE reponse ``{ content }`` stricte, route ``/fail`` pour les
    echecs, repli vers un Pulse sans ``/fail`` (404), profil non servi ignore ;
  - le contenu (sentinelle) n'apparait dans AUCUN journal ;
  - capacite annoncee seulement dans Hermes.
"""

import asyncio
import importlib
import json
import logging
import sys
import types
from pathlib import Path

from test_adapter_dedup import _load_adapter_module

adapter_module = _load_adapter_module()
soul_export = importlib.import_module("pulse_chat_plugin_under_test.soul_export")

SENTINEL = "Tu es Vulcain — SENTINELLE-SOUL-7f3a"


def _home(tmp_path: Path, content=None) -> Path:
    home = tmp_path / "hermes"
    home.mkdir(parents=True, exist_ok=True)
    if content is not None:
        data = content if isinstance(content, bytes) else content.encode("utf-8")
        (home / "SOUL.md").write_bytes(data)
    return home


# ── Lecture ──────────────────────────────────────────────────────────────────


def test_soul_lu_tel_quel(tmp_path):
    read = soul_export.read_soul(_home(tmp_path, SENTINEL + "\n\nRègles…\n"))
    assert read == (None, SENTINEL + "\n\nRègles…\n")


def test_soul_absent_ou_vide_rend_une_chaine_vide(tmp_path):
    assert soul_export.read_soul(_home(tmp_path)) == (None, "")
    assert soul_export.read_soul(_home(tmp_path, "")) == (None, "")


def test_plafond_en_octets_utf8_jamais_tronque(tmp_path):
    # « é » = 2 octets : 32 768 caracteres font exactement 64 Kio.
    exact = "é" * (soul_export.MAX_SOUL_BYTES // 2)
    assert soul_export.read_soul(_home(tmp_path, exact)) == (None, exact)
    over = exact + "x"
    read = soul_export.read_soul(_home(tmp_path, over))
    assert read.code == "too_large"
    assert read.content == over  # entier, pour le repli : jamais coupe


def test_soul_non_utf8_est_illisible_jamais_repare(tmp_path):
    read = soul_export.read_soul(_home(tmp_path, b"\xff\xfe SOUL"))
    assert read == ("unreadable", None)


def test_soul_dossier_est_illisible(tmp_path):
    home = _home(tmp_path)
    (home / "SOUL.md").mkdir()
    assert soul_export.read_soul(home) == ("unreadable", None)


def test_soul_lien_casse_vaut_absent(tmp_path):
    home = _home(tmp_path)
    (home / "SOUL.md").symlink_to(home / "nulle-part.md")
    assert soul_export.read_soul(home) == (None, "")


def test_profil_sans_hermes_est_illisible_sans_lever(monkeypatch):
    monkeypatch.setitem(sys.modules, "hermes_constants", None)
    assert soul_export.read_profile_soul("bot") == ("unreadable", None)


def test_capacite_annoncee_seulement_dans_hermes(monkeypatch):
    monkeypatch.setitem(sys.modules, "hermes_constants", None)
    assert soul_export.soul_export_available() is False
    monkeypatch.setitem(sys.modules, "hermes_constants", types.ModuleType("hermes_constants"))
    assert soul_export.soul_export_available() is True


# ── Adaptateur ───────────────────────────────────────────────────────────────


class _Config:
    extra = {"url": "http://pulse-chat.test", "token": "token-test", "profile": "vulcain"}


def _adapter(monkeypatch, read, statuses=None):
    """Adaptateur dont la lecture et l'HTTP sont des faux. ``statuses`` :
    statut rendu par suffixe d'URL (``""`` ou ``"/fail"``), 200 par defaut."""
    adapter = adapter_module.PulseChatAdapter(_Config())
    posts = []
    statuses = statuses or {}

    def fake_http(method, url, *, body=None, headers=None, timeout=None):
        posts.append((method, url, json.loads(body.decode("utf-8")), dict(headers or {})))
        suffix = "/fail" if url.endswith("/fail") else ""
        return statuses.get(suffix, 200), {"ok": True}

    monkeypatch.setattr(soul_export, "read_profile_soul", lambda profile: read)
    adapter._http_detailed = fake_http
    return adapter, posts


def _run(adapter, frame):
    asyncio.run(adapter._handle_soul_export(frame))


FRAME = {"type": "soul.export", "profile": "vulcain", "requestId": "0b6c1b9e-req"}
URL = "http://pulse-chat.test/api/agent/soul-exports/0b6c1b9e-req"


def test_rend_le_contenu_une_seule_fois_corps_strict(monkeypatch, caplog):
    adapter, posts = _adapter(monkeypatch, soul_export.SoulRead(None, SENTINEL))
    with caplog.at_level(logging.DEBUG):
        _run(adapter, FRAME)
    assert posts == [("POST", URL, {"content": SENTINEL}, {"Content-Type": "application/json"})]
    assert SENTINEL not in caplog.text


def test_soul_absent_rend_une_chaine_vide(monkeypatch):
    adapter, posts = _adapter(monkeypatch, soul_export.SoulRead(None, ""))
    _run(adapter, FRAME)
    assert [p[2] for p in posts] == [{"content": ""}]


def test_trop_grand_declare_l_echec_sans_envoyer_le_contenu(monkeypatch, caplog):
    adapter, posts = _adapter(monkeypatch, soul_export.SoulRead("too_large", SENTINEL))
    with caplog.at_level(logging.DEBUG):
        _run(adapter, FRAME)
    assert [(p[1], p[2]) for p in posts] == [(URL + "/fail", {"code": "too_large"})]
    assert SENTINEL not in caplog.text


def test_trop_grand_vers_un_pulse_sans_route_fail_envoie_le_contenu_entier(monkeypatch, caplog):
    adapter, posts = _adapter(
        monkeypatch, soul_export.SoulRead("too_large", SENTINEL), {"/fail": 404, "": 413}
    )
    with caplog.at_level(logging.DEBUG):
        _run(adapter, FRAME)
    assert [(p[1], p[2]) for p in posts] == [
        (URL + "/fail", {"code": "too_large"}),
        (URL, {"content": SENTINEL}),
    ]
    assert SENTINEL not in caplog.text


def test_illisible_vers_un_pulse_sans_route_fail_n_envoie_rien_de_plus(monkeypatch):
    adapter, posts = _adapter(monkeypatch, soul_export.SoulRead("unreadable", None), {"/fail": 404})
    _run(adapter, FRAME)
    assert [(p[1], p[2]) for p in posts] == [(URL + "/fail", {"code": "unreadable"})]


def test_refus_definitif_jamais_retente(monkeypatch):
    adapter, posts = _adapter(monkeypatch, soul_export.SoulRead(None, SENTINEL), {"": 404})
    _run(adapter, FRAME)
    assert len(posts) == 1


def test_profil_non_servi_ignore(monkeypatch):
    adapter, posts = _adapter(monkeypatch, soul_export.SoulRead(None, SENTINEL))
    _run(adapter, dict(FRAME, profile="autre"))
    _run(adapter, dict(FRAME, profile=""))
    assert posts == []


def test_trame_sans_requete_ignoree(monkeypatch):
    adapter, posts = _adapter(monkeypatch, soul_export.SoulRead(None, SENTINEL))
    _run(adapter, {"type": "soul.export", "profile": "vulcain"})
    assert posts == []


def test_id_de_demande_echappe_dans_l_url(monkeypatch):
    adapter, posts = _adapter(monkeypatch, soul_export.SoulRead(None, "x"))
    _run(adapter, dict(FRAME, requestId="../../messages"))
    assert posts[0][1] == "http://pulse-chat.test/api/agent/soul-exports/..%2F..%2Fmessages"
