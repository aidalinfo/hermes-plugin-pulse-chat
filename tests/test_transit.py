# -*- coding: utf-8 -*-
"""Transit ephemere vers un connecteur (``pulse_connector_transit``).

Ce qui est verifie ici, et chaque point est un mode d'echec MUET :

  - le secret n'est JAMAIS un argument de l'outil (seulement ``local_path``) :
    l'apercu des appels d'outils affiche dans le fil cite les arguments ;
  - le PUT vers le lien presigne ne porte NI le Bearer NI le jeton de session,
    et renvoie exactement le ``Content-Type`` signe par l'app ;
  - aucun succes n'est annonce sans 2xx du stockage, et aucun conseil de refus
    ne renvoie le modele vers le coffre.

Style du depot : ``asyncio.run`` plutot que pytest-asyncio.
"""

import asyncio
import http.server
import json
import sys
import threading
import types

import pytest

from transit import (
    MAX_TRANSIT_NAME_LENGTH,
    TRANSIT_DESCRIPTION,
    TRANSIT_SCHEMA,
    TRANSIT_TOOL_NAME,
    TransitError,
    build_transit_payload,
    error_code,
    normalize_transit_name,
    parse_transit_grant,
    transit_name_for,
    transit_refused,
    transit_result,
    transit_url,
)

from test_adapter_dedup import _load_adapter_module

adapter_module = _load_adapter_module()

REFERENCE = "transit:0123456789abcdef0123456789abcdef/acces.xlsx"


class TestPartiePure:
    def test_url_de_la_demande(self):
        assert transit_url("https://chat.test/") == "https://chat.test/api/agent/connectors/transit-url"
        assert transit_url("https://chat.test") == "https://chat.test/api/agent/connectors/transit-url"

    @pytest.mark.parametrize("name", ["acces.xlsx", "mots de passe.txt", "rapport-2026.pdf", "é.txt"])
    def test_un_nom_valide_passe_tel_quel(self, name):
        assert normalize_transit_name(name) == name

    @pytest.mark.parametrize(
        "name",
        ["", "   ", "a/b.txt", "a\\b.txt", "/etc/passwd", "..", ".", " acces.txt", "acces.txt ",
         "ac\x00ces.txt", "ac\nces.txt", "x" * (MAX_TRANSIT_NAME_LENGTH + 1), None, 42],
    )
    def test_un_nom_invalide_est_refuse_sans_etre_nettoye(self, name):
        with pytest.raises(TransitError) as err:
            normalize_transit_name(name)
        assert err.value.code == "transit_invalid_name"

    def test_nom_par_defaut_celui_du_fichier_local(self):
        assert transit_name_for("/opt/data/cache/scratch/acces.xlsx") == "acces.xlsx"
        assert transit_name_for("/tmp/x.bin", "  ") == "x.bin"
        assert transit_name_for("/tmp/x.bin", "client.xlsx") == "client.xlsx"
        with pytest.raises(TransitError):
            transit_name_for("/tmp/x.bin", "../client.xlsx")

    def test_payload(self):
        assert build_transit_payload("canal", "a.pdf", 12, "application/pdf") == {
            "channelSlug": "canal",
            "name": "a.pdf",
            "size": 12,
            "contentType": "application/pdf",
        }
        assert "contentType" not in build_transit_payload("canal", "a", 1, None)

    def test_reponse_complete(self):
        body = {"url": "https://s3.test/put?sig=x", "reference": REFERENCE,
                "contentType": "text/plain", "expiresAfterSeconds": 3600, "expiresIn": 900}
        assert parse_transit_grant(body) == ("https://s3.test/put?sig=x", "text/plain", REFERENCE, 3600)

    @pytest.mark.parametrize(
        "body",
        [None, [], {}, {"url": "https://s3.test/put"}, {"url": "", "reference": REFERENCE},
         {"url": "https://s3.test/put", "reference": "vault:acces.xlsx"}],
    )
    def test_une_reponse_incomplete_est_un_refus(self, body):
        with pytest.raises(TransitError):
            parse_transit_grant(body)

    def test_le_code_de_lapp_prime_sur_le_statut(self):
        body = {"statusMessage": "Nom refusé", "data": {"code": "transit_invalid_name"}}
        assert error_code(400, body) == ("transit_invalid_name", "HTTP 400 : Nom refusé")
        assert error_code(413, None)[0] == "transit_too_large"
        assert error_code(501, {})[0] == "transit_unavailable"
        assert error_code(0, None)[0] == "app_unavailable"
        assert error_code(403, {"data": {"code": "agent_credential_required"}})[0] == "agent_credential_required"

    def test_le_resultat_donne_la_reference_et_la_marche_a_suivre(self):
        out = json.loads(transit_result(REFERENCE, "acces.xlsx", 10, 3600))
        assert out["status"] == "uploaded"
        assert out["reference"] == REFERENCE
        assert "connector_files_write" in out["next"]
        assert "60 min" in out["next"]

    @pytest.mark.parametrize(
        "code",
        ["transit_invalid_name", "transit_invalid_size", "transit_too_large", "transit_unavailable",
         "channel_archived", "agent_credential_required", "upload_rejected", "not_sent",
         "app_unavailable", "local_file_forbidden", "code_inconnu"],
    )
    def test_aucun_conseil_ne_renvoie_vers_le_coffre(self, code):
        out = json.loads(transit_refused(code, "x"))
        assert out["status"] == "refused"
        assert "pulse_vault_write" not in out["next"]
        assert "vault:" not in out["next"]


class TestSchema:
    def test_nom_prefixe(self):
        assert TRANSIT_TOOL_NAME == "pulse_connector_transit"

    def test_le_secret_nest_jamais_un_argument(self):
        props = TRANSIT_SCHEMA["parameters"]["properties"]
        assert set(props) == {"local_path", "name"}
        assert TRANSIT_SCHEMA["parameters"]["required"] == ["local_path"]

    def test_la_description_interdit_le_coffre_pour_les_secrets(self):
        assert "mots de passe" in TRANSIT_DESCRIPTION
        assert "jamais pulse_vault_write" in TRANSIT_DESCRIPTION

    def test_la_description_du_coffre_renvoie_vers_le_transit(self):
        workspace = sys.modules["pulse_chat_plugin_under_test.workspace"]
        assert TRANSIT_TOOL_NAME in workspace.VAULT_WRITE_DESCRIPTION


def _serve(handler_cls):
    server = http.server.HTTPServer(("127.0.0.1", 0), handler_cls)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _run(coro):
    return json.loads(asyncio.run(coro))


class TestAdaptateur:
    """Un VRAI serveur HTTP joue l'app (POST) ET le stockage (PUT)."""

    def _start(self, *, post_status=200, put_status=200, post_body=None):
        seen = {"post": None, "put": None}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers["Content-Length"])
                seen["post"] = {
                    "path": self.path,
                    "json": json.loads(self.rfile.read(length)),
                    "auth": self.headers.get("Authorization"),
                }
                body = post_body
                if body is None:
                    port = self.server.server_port
                    body = {
                        "url": f"http://127.0.0.1:{port}/s3/put?X-Amz-Signature=abc",
                        "expiresIn": 900,
                        "reference": REFERENCE,
                        "contentType": "application/vnd.signe",
                        "expiresAfterSeconds": 3600,
                    }
                raw = json.dumps(body).encode()
                self.send_response(post_status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_PUT(self):
                length = int(self.headers["Content-Length"])
                seen["put"] = {
                    "path": self.path,
                    "body": self.rfile.read(length),
                    "length": length,
                    "chunked": self.headers.get("Transfer-Encoding"),
                    "auth": self.headers.get("Authorization"),
                    "session": self.headers.get("x-hermes-session"),
                    "ctype": self.headers.get("Content-Type"),
                }
                self.send_response(put_status)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *a):
                pass

        server = _serve(Handler)

        class Cfg:
            extra = {"url": f"http://127.0.0.1:{server.server_port}", "token": "tk"}

        adapter = adapter_module.PulseChatAdapter(Cfg())
        adapter._session_token = "sess-123"
        return server, adapter, seen

    def test_depot_complet_sans_nos_jetons_sur_le_lien_presigne(self, tmp_path):
        content = b"login;motdepasse\n" + bytes(range(256)) * 1024
        local = tmp_path / "acces.xlsx"
        local.write_bytes(content)
        server, adapter, seen = self._start()
        try:
            out = _run(adapter.tool_connector_transit("canal-client", {"local_path": str(local)}))
        finally:
            server.shutdown()
        assert out["status"] == "uploaded"
        assert out["reference"] == REFERENCE
        assert out["size"] == len(content)
        # POST a l'app : Bearer, canal de la session, taille exacte.
        assert seen["post"]["path"] == "/api/agent/connectors/transit-url"
        assert seen["post"]["auth"] == "Bearer tk"
        assert seen["post"]["json"]["channelSlug"] == "canal-client"
        assert seen["post"]["json"]["name"] == "acces.xlsx"
        assert seen["post"]["json"]["size"] == len(content)
        # PUT au stockage : octets intacts, type SIGNE, aucun de nos en-tetes.
        assert seen["put"]["path"].startswith("/s3/put?")
        assert seen["put"]["body"] == content
        assert seen["put"]["length"] == len(content)
        assert seen["put"]["chunked"] is None
        assert seen["put"]["ctype"] == "application/vnd.signe"
        assert seen["put"]["auth"] is None
        assert seen["put"]["session"] is None

    def test_nom_explicite(self, tmp_path):
        local = tmp_path / "tmp123.bin"
        local.write_bytes(b"x")
        server, adapter, seen = self._start()
        try:
            out = _run(adapter.tool_connector_transit("c", {"local_path": str(local), "name": "client.txt"}))
        finally:
            server.shutdown()
        assert out["status"] == "uploaded"
        assert seen["post"]["json"]["name"] == "client.txt"
        assert seen["post"]["json"]["contentType"] == "text/plain"

    def test_refus_du_stockage_nest_jamais_un_succes(self, tmp_path):
        local = tmp_path / "a.txt"
        local.write_bytes(b"x")
        server, adapter, _ = self._start(put_status=403)
        try:
            out = _run(adapter.tool_connector_transit("c", {"local_path": str(local)}))
        finally:
            server.shutdown()
        assert out["status"] == "refused"
        assert out["code"] == "upload_rejected"

    def test_refus_de_lapp_avec_son_code(self, tmp_path):
        local = tmp_path / "a.txt"
        local.write_bytes(b"x")
        server, adapter, seen = self._start(
            post_status=403,
            post_body={"statusMessage": "Secret d'agent requis", "data": {"code": "agent_credential_required"}},
        )
        try:
            out = _run(adapter.tool_connector_transit("c", {"local_path": str(local)}))
        finally:
            server.shutdown()
        assert out["code"] == "agent_credential_required"
        assert seen["put"] is None

    def test_nom_invalide_refuse_avant_tout_appel(self, tmp_path):
        local = tmp_path / "a.txt"
        local.write_bytes(b"x")
        adapter = adapter_module.PulseChatAdapter(types.SimpleNamespace(extra={"url": "http://x.test", "token": "t"}))
        calls = []
        adapter._http_detailed = lambda *a, **k: calls.append(a) or (200, {})
        out = _run(adapter.tool_connector_transit("c", {"local_path": str(local), "name": "../a.txt"}))
        assert out["code"] == "transit_invalid_name"
        assert calls == []

    def test_les_secrets_de_la_passerelle_ne_sortent_pas(self, tmp_path):
        secret = tmp_path / ".env"
        secret.write_text("PULSE_CHAT_TOKEN=x")
        adapter = adapter_module.PulseChatAdapter(types.SimpleNamespace(extra={"url": "http://x.test", "token": "t"}))
        out = _run(adapter.tool_connector_transit("c", {"local_path": str(secret)}))
        assert out["code"] == "local_file_forbidden"

    def test_local_path_obligatoire(self):
        adapter = adapter_module.PulseChatAdapter(types.SimpleNamespace(extra={"url": "http://x.test", "token": "t"}))
        out = _run(adapter.tool_connector_transit("c", {"content": "motdepasse"}))
        assert out["code"] == "invalid_request"


class TestEnregistrement:
    def test_outil_enregistre_et_nomme_par_le_platform_hint(self):
        tools, platform = {}, {}

        class Ctx:
            def register_platform(self, **kw):
                platform.update(kw)

            def register_tool(self, **kw):
                tools[kw["name"]] = kw
                return object()

            def register_skill(self, *a, **kw):
                pass

        adapter_module.register(Ctx())
        assert tools[TRANSIT_TOOL_NAME]["toolset"] == "pulse_chat"
        assert tools[TRANSIT_TOOL_NAME]["is_async"] is True
        assert TRANSIT_TOOL_NAME in platform["platform_hint"]

    def test_hors_conversation(self, monkeypatch):
        mod = types.ModuleType("gateway.session_context")
        mod.get_session_env = lambda name, default="": default
        monkeypatch.setitem(sys.modules, "gateway.session_context", mod)
        out = _run(adapter_module._pulse_connector_transit({"local_path": "/tmp/a"}))
        assert out["code"] == "no_channel"
        assert "pulse_vault_write" not in out["next"]
