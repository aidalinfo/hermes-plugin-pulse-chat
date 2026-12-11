# -*- coding: utf-8 -*-
"""Export des skills propres d'un profil (``skills_export.py``, #992 de l'app).

S'executent SANS hermes installe : le dossier ``skills/`` est temporaire, les
listes du hub et des skills livres sont passees a la main, l'HTTP est un faux.
Ce qui est verifie :

  - provenance : ``agent`` seul par defaut, ``hub`` / ``bundled`` sur demande,
    ECHEC FERME si une liste manque ;
  - filtre de secrets : chaque motif ecarte le fichier, signale par chemin et
    code ; un ``SKILL.md`` suspect ecarte le skill ; les gabarits evidents
    passent ; le secret SENTINELLE n'apparait dans aucune sortie ni journal ;
  - limites du registre de Pulse, exactes a l'octet et au fichier pres :
    signalees, jamais tronquees, contenu jamais envoye ;
  - mode ``content`` : contenu fidele (base64 + sha256), ``missing``, budget
    de 25 Mio ; l'adaptateur : ``busy``, ``fail``, profil non servi.
"""

import asyncio
import base64
import hashlib
import importlib
import json
import logging
import sys
import types
from pathlib import Path

from test_adapter_dedup import _load_adapter_module

adapter_module = _load_adapter_module()
sx = importlib.import_module("pulse_chat_plugin_under_test.skills_export")

# Faux secrets construits a l'execution : jamais un jeton litteral dans le depot.
SENTINEL = "SENTINELLE" + "Q7w" * 4 + "9x8y7z6w"
GH_TOKEN = "gh" + "p_" + "A1b2C3d4" * 4
PRIVATE_KEY = "-----BEGIN " + "OPENSSH PRIVATE KEY-----\n" + SENTINEL + "\n-----END OPENSSH PRIVATE KEY-----\n"
AWS_KEY = "AK" + "IA" + "ABCDEFGHIJKLMNOP"


def _skill(root: Path, rel: str, name=None, description="Fait une chose utile.", body="Consigne.\n", files=None):
    directory = root / rel
    directory.mkdir(parents=True, exist_ok=True)
    name = name if name is not None else rel.rsplit("/", 1)[-1]
    header = "---\nname: %s\ndescription: %s\n---\n" % (name, description)
    (directory / "SKILL.md").write_text(header + body, encoding="utf-8")
    for path, content in (files or {}).items():
        target = directory / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")
    return directory


def _inventory(root, hub=(), bundled=(), provenances=("agent",), disabled=()):
    return sx.build_inventory(root, set(hub), set(bundled), set(disabled), list(provenances))


def _by_name(inventory):
    return {s["name"]: s for s in inventory["skills"]}


# ── Provenance ───────────────────────────────────────────────────────────────


def test_seuls_les_skills_propres_par_defaut(tmp_path):
    _skill(tmp_path, "devops/coolify-deploy")
    _skill(tmp_path, "mlops/axolotl")
    _skill(tmp_path, "creative/ascii-art")
    inv = _inventory(tmp_path, hub={"axolotl"}, bundled={"ascii-art"})
    assert inv["provenanceKnown"] is True
    assert list(_by_name(inv)) == ["coolify-deploy"]
    assert _by_name(inv)["coolify-deploy"]["provenance"] == "agent"
    assert _by_name(inv)["coolify-deploy"]["dir"] == "devops/coolify-deploy"


def test_hub_et_livres_seulement_sur_demande_explicite(tmp_path):
    _skill(tmp_path, "devops/coolify-deploy")
    _skill(tmp_path, "mlops/axolotl")
    _skill(tmp_path, "creative/ascii-art")
    inv = _inventory(tmp_path, hub={"axolotl"}, bundled={"ascii-art"}, provenances=("agent", "hub", "bundled"))
    assert {n: s["provenance"] for n, s in _by_name(inv).items()} == {
        "ascii-art": "bundled",
        "axolotl": "hub",
        "coolify-deploy": "agent",
    }


def test_provenance_par_nom_de_dossier_aussi(tmp_path):
    # Un skill du hub renomme dans son en-tete reste un skill du hub.
    _skill(tmp_path, "mlops/axolotl", name="mon-axolotl")
    assert _inventory(tmp_path, hub={"axolotl"})["skills"] == []


def test_provenance_inconnue_echec_ferme(tmp_path):
    _skill(tmp_path, "devops/coolify-deploy")
    for hub, bundled in ((None, set()), (set(), None)):
        inv = sx.build_inventory(tmp_path, hub, bundled, set(), ["agent"])
        assert inv["provenanceKnown"] is False
        assert [s["status"] for s in inv["skills"]] == ["provenance_unknown"]
        assert inv["skills"][0]["provenance"] is None
        body, code = sx.build_content(tmp_path, hub, bundled, set(), ["agent"], ["coolify-deploy"])
        assert code is None
        assert body == {"mode": "content", "skills": [], "missing": ["coolify-deploy"]}


def test_skill_desactive_liste_et_signale(tmp_path):
    _skill(tmp_path, "devops/coolify-deploy")
    inv = _inventory(tmp_path, disabled={"coolify-deploy"})
    assert _by_name(inv)["coolify-deploy"]["disabled"] is True
    assert _by_name(inv)["coolify-deploy"]["status"] == "ok"


def test_demandes_normalisees():
    assert sx.requested_provenances(None) == ["agent"]
    assert sx.requested_provenances(["hub", "inconnue"]) == ["hub"]
    assert sx.requested_provenances([]) == ["agent"]
    assert sx.requested_names(["ok-name", "ok-name", "Bad Name", 3, "../x"]) == ["ok-name"]
    assert len(sx.requested_names(["s-%d" % i for i in range(150)])) == 100


# ── Filtre de secrets ────────────────────────────────────────────────────────


SECRET_FILES = {
    ".env": "API=1\n",
    ".env.production": "X=1\n",
    "certs/client.pem": "rien\n",
    "keys/deploy.key": "rien\n",
    "id_ed25519": "rien\n",
    ".npmrc": "registry=x\n",
    "kubeconfig.yaml": "apiVersion: v1\n",
    "notes/cle.txt": PRIVATE_KEY,
    "scripts/push.sh": "curl -H 'x' https://api.github.com?t=%s\n" % GH_TOKEN,
    "scripts/aws.sh": "export K=%s\n" % AWS_KEY,
    "scripts/random.txt": "valeur: %s\n" % ("a1B2c3D4e5" * 4),
    "config/app.yaml": "password: Hunter2026!\n",
    "bin/outil": b"\x7fELF\x00\x01binaire",
}

EXPECTED_REASONS = {
    ".env": "dotenv",
    ".env.production": "dotenv",
    "certs/client.pem": "credential_file",
    "keys/deploy.key": "credential_file",
    "id_ed25519": "credential_file",
    ".npmrc": "credential_file",
    "kubeconfig.yaml": "credential_file",
    "notes/cle.txt": "private_key",
    "scripts/push.sh": "token",
    "scripts/aws.sh": "token",
    "scripts/random.txt": "token",
    "config/app.yaml": "secret_assignment",
    "bin/outil": "binary_unscanned",
}


def test_chaque_motif_ecarte_le_fichier_et_le_signale(tmp_path):
    files = dict(SECRET_FILES, **{"references/guide.md": "Lire la doc.\n", "img/schema.png": b"\x89PNG\r\n\x1a\n\x00\x00"})
    _skill(tmp_path, "devops/vault-ops", files=files)
    skill = _by_name(_inventory(tmp_path))["vault-ops"]
    assert skill["status"] == "ok"
    assert {e["path"]: e["reason"] for e in skill["excluded"]} == EXPECTED_REASONS
    assert [f["path"] for f in skill["files"]] == ["img/schema.png", "references/guide.md"]
    assert skill["fileCount"] == 2


def test_aucun_extrait_dans_les_sorties_ni_le_journal(tmp_path, caplog):
    _skill(tmp_path, "devops/vault-ops", files=dict(SECRET_FILES, **{"ok.md": "rien\n"}))
    with caplog.at_level(logging.DEBUG):
        inv = _inventory(tmp_path)
        body, _ = sx.build_content(tmp_path, set(), set(), set(), ["agent"], ["vault-ops"])
    dumped = json.dumps(inv) + json.dumps(body)
    for secret in (SENTINEL, GH_TOKEN, AWS_KEY, "Hunter2026!", "a1B2c3D4e5"):
        assert secret not in dumped
        assert secret not in caplog.text
    sent = [f["path"] for f in body["skills"][0]["files"]]
    assert sent == ["ok.md"]


def test_skill_md_suspect_ecarte_le_skill_entier(tmp_path):
    _skill(tmp_path, "devops/fuite", body="Utiliser le jeton %s pour pousser.\n" % GH_TOKEN, files={"ok.md": "x\n"})
    skill = _by_name(_inventory(tmp_path))["fuite"]
    assert skill["status"] == "secret_in_skill_md"
    body, _ = sx.build_content(tmp_path, set(), set(), set(), ["agent"], ["fuite"])
    assert body["skills"] == [] and body["missing"] == ["fuite"]
    assert GH_TOKEN not in json.dumps(skill) + json.dumps(body)


def test_gabarits_evidents_ne_sont_pas_des_secrets():
    for text in (
        "API_KEY=<votre-cle>\n",
        "token: ${GITHUB_TOKEN}\n",
        "password: changeme\n",
        "export SECRET=$SECRET_FROM_VAULT\n",
        "api_key = os.environ['PULSE_API_KEY']\n",
        "Authorization: Bearer $TOKEN\n",
        "password: your_password_here1\n",
        "Le token est lu depuis le coffre.\n",
        "image: ghcr.io/org/app:1.2.3\n",
    ):
        assert sx.secret_in_text(text) is None, text


def test_motifs_de_jetons_connus():
    tokens = [
        GH_TOKEN,
        "github" + "_pat_" + "11ABCDEFG0" * 3,
        "gl" + "pat-" + "abcdefghij1234567890",
        "sk-" + "ant-" + "api03-abcdefghij1234567890",
        "xo" + "xb-" + "1234567890-abcdefghij",
        "pc" + "a_" + "abcdefghij123456",
        "pt" + "k_" + "abcdefghij123456",
        "Bea" + "rer " + "abcdefghijklmnopqrstuvwxyz012345",
        "eyJ" + "hbGciOiJI" + ".eyJzdWIiOiIx" + ".SflKxwRJSMeKKF2QT4fw",
    ]
    for token in tokens:
        assert sx.secret_in_text("valeur %s fin\n" % token) == "token", token[:6]


# ── Limites (shared/agentSkills.ts de Pulse) ─────────────────────────────────


def test_vingt_fichiers_annexes_oui_vingt_et_un_non(tmp_path):
    _skill(tmp_path, "a/vingt", files={"f%02d.md" % i: "x\n" for i in range(20)})
    _skill(tmp_path, "a/vingt-et-un", files={"f%02d.md" % i: "x\n" for i in range(21)})
    # Un fichier ECARTE ne compte pas : le skill garde ses 20 fichiers.
    _skill(tmp_path, "a/vingt-plus-env", files=dict({"f%02d.md" % i: "x\n" for i in range(20)}, **{".env": "A=1\n"}))
    inv = _by_name(_inventory(tmp_path))
    assert inv["vingt"]["status"] == "ok"
    assert inv["vingt-et-un"]["status"] == "too_many_files"
    assert inv["vingt-et-un"]["fileCount"] == 21  # signale en entier, jamais tronque
    assert inv["vingt-plus-env"]["status"] == "ok"


def test_cinq_mio_d_annexes_a_l_octet_pres(tmp_path):
    limit = sx.MAX_TOTAL_BYTES
    _skill(tmp_path, "a/pile", files={"data/a.txt": "a" * (limit - 10), "data/b.txt": "b" * 10})
    _skill(tmp_path, "a/trop", files={"data/a.txt": "a" * (limit - 10), "data/b.txt": "b" * 11})
    inv = _by_name(_inventory(tmp_path))
    assert inv["pile"]["status"] == "ok" and inv["pile"]["totalBytes"] == limit
    assert inv["trop"]["status"] == "too_large" and inv["trop"]["totalBytes"] == limit + 1
    body, _ = sx.build_content(tmp_path, set(), set(), set(), ["agent"], ["pile", "trop"])
    assert [s["name"] for s in body["skills"]] == ["pile"]
    assert body["missing"] == ["trop"]
    sent = {f["path"]: base64.b64decode(f["contentBase64"]) for f in body["skills"][0]["files"]}
    assert len(sent["data/a.txt"]) == limit - 10  # jamais tronque


def test_un_fichier_geant_n_est_ni_lu_ni_envoye(tmp_path):
    _skill(tmp_path, "a/geant", files={"data/big.txt": "a" * (sx.MAX_TOTAL_BYTES + 1)})
    skill = _by_name(_inventory(tmp_path))["geant"]
    assert skill["status"] == "too_large"
    assert skill["files"] == [{"path": "data/big.txt", "size": sx.MAX_TOTAL_BYTES + 1, "sha256": None}]


def test_skill_md_de_64_kio_a_l_octet_pres(tmp_path):
    def write(name, total):
        header = "---\nname: %s\ndescription: d\n---\n" % name
        d = tmp_path / "a" / name
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(header + "m" * (total - len(header)), encoding="utf-8")

    write("md-ok", sx.MAX_MARKDOWN_BYTES)
    write("md-ko", sx.MAX_MARKDOWN_BYTES + 1)
    inv = _by_name(_inventory(tmp_path))
    assert inv["md-ok"]["markdownBytes"] == sx.MAX_MARKDOWN_BYTES
    assert inv["md-ok"]["status"] == "ok"
    assert inv["md-ko"]["markdownBytes"] == sx.MAX_MARKDOWN_BYTES + 1
    assert inv["md-ko"]["status"] == "too_large"


# ── En-tete, noms, parcours ──────────────────────────────────────────────────


def test_en_tete_nom_et_doublons(tmp_path):
    (tmp_path / "a" / "sans-entete").mkdir(parents=True)
    (tmp_path / "a" / "sans-entete" / "SKILL.md").write_text("# Pas d'en-tete\n", encoding="utf-8")
    _skill(tmp_path, "a/mauvais", name="Mauvais Nom")
    _skill(tmp_path, "a/double-1", name="double")
    _skill(tmp_path, "b/double-2", name="double")
    _skill(tmp_path, "a/plie", description=">\n  Premiere ligne\n  seconde ligne")
    statuses = sorted((s["dir"], s["status"]) for s in _inventory(tmp_path)["skills"])
    assert statuses == [
        ("a/double-1", "name_duplicate"),
        ("a/mauvais", "name_invalid"),
        ("a/plie", "ok"),
        ("a/sans-entete", "no_frontmatter"),
        ("b/double-2", "name_duplicate"),
    ]
    plie = _by_name(_inventory(tmp_path))["plie"]
    assert plie["description"] == "Premiere ligne seconde ligne"


def test_skill_md_non_utf8_illisible(tmp_path):
    d = tmp_path / "a" / "binaire"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_bytes(b"---\nname: binaire\n---\n\xff\xfe")
    assert [s["status"] for s in _inventory(tmp_path)["skills"]] == ["unreadable"]


def test_liens_symboliques_jamais_suivis(tmp_path):
    outside = tmp_path / "dehors"
    outside.mkdir()
    (outside / "secret.txt").write_text(SENTINEL, encoding="utf-8")
    root = tmp_path / "skills"
    d = _skill(root, "a/liens", files={"ok.md": "x\n"})
    (d / "vers-fichier.txt").symlink_to(outside / "secret.txt")
    (d / "vers-dossier").symlink_to(outside)
    (root / "lien-skill").symlink_to(d)
    inv = _inventory(root)
    assert [s["dir"] for s in inv["skills"]] == ["a/liens"]
    skill = inv["skills"][0]
    assert {e["path"]: e["reason"] for e in skill["excluded"]} == {
        "vers-dossier": "symlink",
        "vers-fichier.txt": "symlink",
    }
    body, _ = sx.build_content(root, set(), set(), set(), ["agent"], ["liens"])
    assert SENTINEL not in json.dumps(body)


def test_skill_imbrique_reste_distinct_et_dossiers_ignores(tmp_path):
    _skill(tmp_path, "a/parent", files={"ok.md": "x\n", ".git/config": "x", "__pycache__/m.pyc": b"\x00"})
    _skill(tmp_path, "a/parent/enfant", files={"e.md": "y\n"})
    inv = _by_name(_inventory(tmp_path))
    assert set(inv) == {"parent", "enfant"}
    assert [f["path"] for f in inv["parent"]["files"]] == ["ok.md"]
    assert {e["path"]: e["reason"] for e in inv["parent"]["excluded"]} == {".git/": "ignored", "__pycache__/": "ignored"}
    assert [f["path"] for f in inv["enfant"]["files"]] == ["e.md"]


def test_profondeur_bornee_et_dossiers_caches_ignores(tmp_path):
    _skill(tmp_path, "1/2/3/4/5/6/profond")
    _skill(tmp_path, "1/2/3/4/5/assez")
    _skill(tmp_path, ".hub/cache/cache-skill")
    assert set(_by_name(_inventory(tmp_path))) == {"assez"}


def test_racine_absente_inventaire_vide(tmp_path):
    inv = sx.build_inventory(tmp_path / "absent", set(), set(), set(), ["agent"])
    assert inv == {"mode": "inventory", "provenanceKnown": True, "total": 0, "skills": []}


# ── Contenu ──────────────────────────────────────────────────────────────────


def test_contenu_fidele_et_empreintes(tmp_path):
    files = {"scripts/run.sh": "#!/bin/sh\necho ok\n", "img/logo.png": b"\x89PNG\r\n\x1a\n\x00\x01\x02"}
    _skill(tmp_path, "devops/coolify-deploy", files=files)
    inv = _by_name(_inventory(tmp_path))["coolify-deploy"]
    body, code = sx.build_content(tmp_path, set(), set(), set(), ["agent"], ["coolify-deploy", "inconnu"])
    assert code is None
    assert body["missing"] == ["inconnu"]
    skill = body["skills"][0]
    assert skill["name"] == "coolify-deploy" and skill["digest"] == inv["digest"]
    assert skill["markdown"].startswith("---\nname: coolify-deploy\n")
    for f in skill["files"]:
        raw = base64.b64decode(f["contentBase64"])
        expected = files[f["path"]]
        assert raw == (expected if isinstance(expected, bytes) else expected.encode("utf-8"))
        assert f["sha256"] == hashlib.sha256(raw).hexdigest()
    assert "_content" not in json.dumps(body) and "_markdown" not in json.dumps(body)


def test_inventaire_sans_aucun_contenu(tmp_path):
    _skill(tmp_path, "devops/coolify-deploy", body="CONSIGNE-UNIQUE\n", files={"a.md": "CONTENU-ANNEXE\n"})
    dumped = json.dumps(_inventory(tmp_path))
    assert "CONSIGNE-UNIQUE" not in dumped and "CONTENU-ANNEXE" not in dumped


def test_budget_de_la_reponse_depasse_too_large(tmp_path, monkeypatch):
    monkeypatch.setattr(sx, "MAX_CONTENT_RESPONSE_BYTES", 200)
    _skill(tmp_path, "a/un", files={"a.md": "x" * 100})
    _skill(tmp_path, "a/deux", files={"a.md": "y" * 100})
    body, code = sx.build_content(tmp_path, set(), set(), set(), ["agent"], ["un"])
    assert code is None and [s["name"] for s in body["skills"]] == ["un"]
    body, code = sx.build_content(tmp_path, set(), set(), set(), ["agent"], ["un", "deux"])
    assert (body, code) == (None, "too_large")


def test_contenu_hors_provenance_demandee_manquant(tmp_path):
    _skill(tmp_path, "mlops/axolotl")
    body, _ = sx.build_content(tmp_path, {"axolotl"}, set(), set(), ["agent"], ["axolotl"])
    assert body["missing"] == ["axolotl"]
    body, _ = sx.build_content(tmp_path, {"axolotl"}, set(), set(), ["agent", "hub"], ["axolotl"])
    assert [s["name"] for s in body["skills"]] == ["axolotl"]


def test_capacite_annoncee_seulement_dans_hermes(monkeypatch):
    monkeypatch.setitem(sys.modules, "hermes_constants", None)
    assert sx.skills_export_available() is False
    monkeypatch.setitem(sys.modules, "hermes_constants", types.ModuleType("hermes_constants"))
    assert sx.skills_export_available() is True


# ── Adaptateur ───────────────────────────────────────────────────────────────


class _Config:
    extra = {"url": "http://pulse-chat.test", "token": "token-test", "profile": "vulcain"}


URL = "http://pulse-chat.test/api/agent/skills-exports/req-1"


def _adapter(monkeypatch, result=None, raises=None, statuses=None):
    adapter = adapter_module.PulseChatAdapter(_Config())
    posts, calls = [], []
    statuses = statuses or {}

    def fake_http(method, url, *, body=None, headers=None, timeout=None):
        posts.append((url, json.loads(body.decode("utf-8"))))
        return statuses.get(url, 200), {"ok": True}

    def fake_run(profile, mode, provenances, names):
        calls.append((profile, mode, provenances, names))
        if raises:
            raise raises
        return result

    monkeypatch.setattr(sx, "run_export", fake_run)
    adapter._http_detailed = fake_http
    return adapter, posts, calls


def _run(adapter, frame):
    asyncio.run(adapter._handle_skills_export(frame))


FRAME = {"type": "skills.export", "profile": "vulcain", "requestId": "req-1"}


def test_inventaire_rendu_une_fois(monkeypatch, caplog):
    body = {"mode": "inventory", "provenanceKnown": True, "total": 1, "skills": [{"name": SENTINEL.lower()}]}
    adapter, posts, calls = _adapter(monkeypatch, result=(body, None))
    with caplog.at_level(logging.DEBUG):
        _run(adapter, FRAME)
    assert calls == [("vulcain", "inventory", ["agent"], [])]
    assert posts == [(URL, body)]
    assert SENTINEL.lower() not in caplog.text
    assert adapter._skills_export_busy is False


def test_contenu_demande_transmet_noms_et_provenances(monkeypatch):
    adapter, posts, calls = _adapter(monkeypatch, result=({"mode": "content", "skills": [], "missing": []}, None))
    _run(adapter, dict(FRAME, mode="content", names=["a-b", "Bad"], provenances=["agent", "hub"]))
    assert calls == [("vulcain", "content", ["agent", "hub"], ["a-b"])]


def test_echec_declare_sur_la_route_fail(monkeypatch):
    adapter, posts, _ = _adapter(monkeypatch, result=(None, "too_large"))
    _run(adapter, dict(FRAME, mode="content", names=["a-b"]))
    assert posts == [(URL + "/fail", {"code": "too_large"})]


def test_assemblage_en_echec_build_failed_sans_contenu(monkeypatch, caplog):
    adapter, posts, _ = _adapter(monkeypatch, raises=RuntimeError(SENTINEL))
    with caplog.at_level(logging.DEBUG):
        _run(adapter, FRAME)
    assert posts == [(URL + "/fail", {"code": "build_failed"})]
    assert SENTINEL not in caplog.text
    assert adapter._skills_export_busy is False


def test_un_seul_export_a_la_fois(monkeypatch):
    adapter, posts, calls = _adapter(monkeypatch, result=({"mode": "inventory"}, None))
    adapter._skills_export_busy = True
    _run(adapter, FRAME)
    assert calls == []
    assert posts == [(URL + "/fail", {"code": "busy"})]


def test_route_fail_absente_tolere_404(monkeypatch):
    adapter, posts, _ = _adapter(monkeypatch, result=(None, "too_large"), statuses={URL + "/fail": 404})
    _run(adapter, FRAME)
    assert len(posts) == 1


def test_profil_non_servi_ou_trame_incomplete_ignores(monkeypatch):
    adapter, posts, calls = _adapter(monkeypatch, result=({"mode": "inventory"}, None))
    _run(adapter, dict(FRAME, profile="autre"))
    _run(adapter, {"type": "skills.export", "profile": "vulcain"})
    assert posts == [] and calls == []


# ── Durcissements (revue) ────────────────────────────────────────────────────


def test_en_tete_d_un_skill_md_suspect_ne_sort_pas(tmp_path):
    _skill(tmp_path, "a/desc", description="Pousse avec %s" % GH_TOKEN)
    _skill(tmp_path, "a/nom", name="Nom-%s" % SENTINEL)
    inv = _inventory(tmp_path)
    by_dir = {s["dir"]: s for s in inv["skills"]}
    assert by_dir["a/desc"]["status"] == "secret_in_skill_md"
    assert by_dir["a/desc"]["description"] is None
    assert by_dir["a/nom"]["status"] == "name_invalid"
    assert by_dir["a/nom"]["name"] is None
    dumped = json.dumps(inv)
    assert GH_TOKEN not in dumped and SENTINEL not in dumped


def test_toute_valeur_litterale_de_mot_de_passe_est_suspecte():
    for text in (
        "password: azertyuiop\n",
        "password=123456\n",
        "pwd: abc\n",
        "PASSWORD=P@ss$word2026\n",
        "mot de passe : Soleil2026\n",
        "api_key: abcdefghijklmnopqrstuvwxyz\n",
        "token abcdefghijklmnop1234\n",
    ):
        assert sx.secret_in_text(text) == "secret_assignment", text.split(":")[0][:8]


def test_fichiers_env_suffixes():
    for name in ("prod.env", "secrets.env", ".env", ".env.local", ".envrc"):
        assert sx.secret_in_name(name) == "dotenv", name
    assert sx.secret_in_name("environment.md") is None


def test_au_dela_d_une_limite_plus_rien_n_est_lu(tmp_path):
    files = {"f%02d.md" % i: "x\n" for i in range(21)}
    files["f99.md"] = "password: %s\n" % SENTINEL  # au-dela : compte, jamais lu
    _skill(tmp_path, "a/trop", files=files)
    skill = _by_name(_inventory(tmp_path))["trop"]
    assert skill["status"] == "too_many_files"
    assert skill["fileCount"] == 22
    assert skill["files"][-1] == {"path": "f99.md", "size": len(files["f99.md"]), "sha256": None}


# ── Provenance : fichiers d'Hermes, echec ferme ──────────────────────────────


def test_skills_livres_manifeste_absent_inconnu(tmp_path):
    assert sx.read_bundled_names(tmp_path) is None
    (tmp_path / ".bundled_manifest").write_text("ascii-art:abc\n\nplan:def\n", encoding="utf-8")
    assert sx.read_bundled_names(tmp_path) == {"ascii-art", "plan"}
    (tmp_path / ".curator_suppressed").write_text("# commentaire\nvieux-skill\n", encoding="utf-8")
    assert sx.read_bundled_names(tmp_path) == {"ascii-art", "plan", "vieux-skill"}


def test_skills_du_hub_verrou(tmp_path):
    assert sx.read_hub_names(tmp_path) == set()  # pas de verrou : aucun skill du hub
    (tmp_path / ".hub").mkdir()
    lock = tmp_path / ".hub" / "lock.json"
    lock.write_text("{pas du json", encoding="utf-8")
    assert sx.read_hub_names(tmp_path) is None
    lock.write_text(json.dumps({"installed": []}), encoding="utf-8")
    assert sx.read_hub_names(tmp_path) is None
    _skill(tmp_path, "mlops/axo-dir", name="axo-entete")
    lock.write_text(
        json.dumps({"installed": {
            "axolotl": {"install_path": "mlops/axo-dir"},
            "evade": {"install_path": "../../etc"},
        }}),
        encoding="utf-8",
    )
    assert sx.read_hub_names(tmp_path) == {"axolotl", "evade", "axo-dir", "axo-entete"}


def _fake_hermes(monkeypatch, home):
    module = types.ModuleType("hermes_constants")
    module.get_hermes_home = lambda: home
    monkeypatch.setitem(sys.modules, "hermes_constants", module)


def test_export_dans_hermes_sans_manifeste_rien_n_est_exportable(tmp_path, monkeypatch):
    home = tmp_path / "home"
    _skill(home / "skills", "creative/ascii-art")
    _fake_hermes(monkeypatch, home)
    body, code = sx.run_export("default", "inventory", ["agent"], [])
    assert code is None and body["provenanceKnown"] is False
    assert [s["status"] for s in body["skills"]] == ["provenance_unknown"]


def test_export_dans_hermes_classe_les_livres(tmp_path, monkeypatch):
    home = tmp_path / "home"
    _skill(home / "skills", "creative/ascii-art")
    _skill(home / "skills", "devops/coolify-deploy")
    (home / "skills" / ".bundled_manifest").write_text("ascii-art:abc\n", encoding="utf-8")
    _fake_hermes(monkeypatch, home)
    body, _ = sx.run_export("default", "inventory", ["agent"], [])
    assert body["provenanceKnown"] is True
    assert [s["name"] for s in body["skills"]] == ["coolify-deploy"]
    body, _ = sx.run_export("default", "content", ["agent", "bundled"], ["ascii-art"])
    assert [s["name"] for s in body["skills"]] == ["ascii-art"]
