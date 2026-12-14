> **Dépôt archivé le 14/12/2026.** Ce plugin est maintenu dans le monorepo [`aidalinfo/PROJET-pulse-chat`](https://github.com/aidalinfo/PROJET-pulse-chat), répertoire `hermes-plugin/pulse-chat/`.
> Versions suivantes (1.33.0 et plus) : releases `hermes-plugin-v*` de ce monorepo.

# Plugin Hermes « pulse-chat »

Adaptateur de plateforme [Hermes Agent](https://hermes-agent.nousresearch.com)
pour **Pulse Chat**. Adaptateur **mince** : il traduit et transporte, toute la
logique métier vit dans l'app Nuxt (spec `docs/superpowers/specs/2026-08-04-pulse-chat-design.md` §6).

```
hermes-plugin/pulse-chat/
├── plugin.yaml         # métadonnées + variables d'env
├── __init__.py         # expose register(ctx)
├── adapter.py          # PulseChatAdapter + register()
├── classification.py   # classification pure message/tool_event (0 dépendance hermes)
├── hello.py            # frame hello multi-profils pure (0 dépendance hermes)
├── browser.py          # fournisseur de navigateur `pulse` + pulse_browser_handoff
├── podcast.py          # pulse_podcast : payload, résultats et refus (pur)
├── genui.py            # pulse_ui : cartes interactives, payload et refus (pur)
├── subsessions.py      # pulse_open_subsession / pulse_subsession_report (pur)
├── knowledge.py        # pulse_knowledge_* : connaissance du client, Bot Factory (pur)
├── credentials.py      # identifiants d'agent : relais du coffre « Passwords & Logins » d'Hermes
├── memory_export.py    # export de la mémoire (MEMORY.md, state.db, Hindsight) vers Pulse Chat
├── soul_export.py      # rendu du SOUL.md d'un profil à Pulse Chat (soul_export)
├── skills_export.py    # export des skills propres d'un profil vers Pulse Chat (skills_export)
├── pilot_heartbeat.py  # battement de vie des cartes de pilotage (pur)
├── netguard.py         # garde-fous réseau : schémas, redirections, clair, journaux
├── skills/             # skills enregistrés (guide, interface, …)
├── tests/              # pytest (sans hermes installé)
└── tests_hermes/       # vrais Hermes épinglés et Hermes éphémère de bout en bout (matrice CI)
```


## Installation rapide (repo publié)

Ce plugin est publié sur **github.com/aidalinfo/hermes-plugin-pulse-chat**,
et **ce dépôt fait foi** : c'est lui que `hermes plugins install` clone. La
copie du monorepo `PROJET-pulse-chat` (`hermes-plugin/pulse-chat/`) n'est pas
synchronisée (elle était restée en 1.16.0 au 12/11/2026) : ne pas la
modifier ni la prendre pour référence.

Voir aussi [`skills/guide/SKILL.md`](./skills/guide/SKILL.md) (enregistré en `pulse-chat:guide`, nommé dans `platform_hint`) : ce que **l'agent** doit savoir pour se
servir de Pulse Chat une fois branché : les outils MCP de `/mcp-hermes`
(lecture de canal `channels_list` / `channel_context` / `channel_members` /
`channel_artifact` / coffre, `connectors_available` et les capacités
`connector_*`, le plan de travail `plan_*`, `routine_deliver`), l'écriture au
coffre et la publication d'un fichier (outils du plugin `pulse_vault_write` et
`pulse_publish_artifact`, secours MCP `channel_vault_upload_url` /
`channel_artifact_publish`), la récupération d'un fichier du coffre sur le
disque (`pulse_vault_read`), le piège `plan_*` vs `tasks_*`, brouillon contre
envoi réel, les pièces jointes par référence préfixée, et quoi faire d'un
refus. Jusqu'à la 1.11.0, ce fichier vivait à la racine et n'était enregistré
nulle part : aucun agent ne le lisait.

```bash
# Voie 1 — CLI Hermes
hermes plugins install aidalinfo/hermes-plugin-pulse-chat --enable

# Voie 2 — clone direct (nom du dossier = clé du plugin : pulse-chat)
git clone https://github.com/aidalinfo/hermes-plugin-pulse-chat ~/.hermes/plugins/pulse-chat
hermes plugins enable pulse-chat
```

Puis configurer les variables d'env (voir plus bas) et `hermes gateway restart`.

## Fonctionnement

- **app → plugin** : WebSocket `ws(s)://<PULSE_CHAT_URL>/ws/hermes` (header
  `Authorization: Bearer <PULSE_CHAT_TOKEN>`). À l'ouverture (et à chaque
  reconnexion), le plugin envoie une frame
  `{type: 'hello', profiles: [...], agentName: '...'}` : le serveur enregistre
  ce bot pour CES profils (`Channel.hermesProfile`, last-wins par profil) et
  rejoue les messages non livrés de ces profils uniquement. Événements
  `message.created` → `MessageEvent` → agent, puis ack
  `{type: 'ack', messageId}` (le serveur marque `agentDeliveredAt` et rejoue
  les messages non ackés à la reconnexion). Le `MessageEvent` ne porte
  **aucun** `metadata` (1.19.2) : le bloc `agentConfig` de la trame (ton,
  consignes, `disabledTools`) n'est lu par aucune version d'Hermes, et
  l'admission native d'Hermes refuse tout `metadata` hors WhatsApp. Ces
  réglages sont appliqués par le plugin lui-même depuis la 1.23.0 (voir
  « Réglages de l'agent »).
- **Reconnexion** (`reconnect.py`) : une coupure du WebSocket relance une
  boucle de reconnexion propre au plugin, indéfinie, avec un délai qui
  double à chaque échec : 2 s, 4 s, 8 s, 16 s, 32 s, puis une tentative par
  minute. Un handshake refusé en **401/403** ne l'arrête plus (1.26.2) : ce
  refus peut venir d'un intermédiaire (bouncer CrowdSec qui bannit l'IP de
  sortie des bots) et pas d'un jeton invalide. Il est retenté plus lentement
  (30 s, 1, 2, 4, 8, puis 10 min au plus), avec un log `ERROR` à chaque
  refus : le bot revient au plus ~10 min après la levée d'un ban. Chaque
  délai est tiré entre sa moitié et sa valeur (gigue), pour que les bots
  d'une même IP ne se reconnectent pas à la même seconde. Au **démarrage**,
  un 401/403 reste fatal : une erreur de configuration se voit tout de suite.
- **plugin → app** : `POST <PULSE_CHAT_URL>/api/agent/messages`
  (header `Authorization: Bearer <PULSE_CHAT_TOKEN>`), body JSON
  `{channelSlug, kind, content, raw, hermesMessageId, tool, phase, replyToHermesId}`
  avec `kind = 'message' | 'tool_event'`.
- **Classification** (`classification.py`, décision 3 du plan) :
  - `edit_message()` (tool progress accumulé) ⇒ **toujours** `tool_event`
    (upsert serveur par `hermesMessageId`) ;
  - réponse **réexpédiée** par Hermes (« ♻️ Recovered reply — … : », ligne
    vide, puis la réponse — registre de livraison, après un échec d'envoi) ⇒
    classée sur son **corps**, qui est aussi ce que la bulle affiche ; le
    marqueur ne reste que dans `raw` (1.15.3 — avant, toute la réponse partait
    en `interim`, repliée sous « 1 activité d'outil ») ;
  - **avis d'admission** de la passerelle (« ⚠️ Hermes refused this message… »,
    « ⏳ Too many messages are already waiting… », « ⏸️ This conversation is
    paused… ») ⇒ `message` : l'humain doit savoir que son message a été
    refusé, perdu ou bloqué (1.19.2 — avant, emoji + mot les masquait en
    activité d'outil). Les attentes « ⏳ … your message is saved » restent des
    `interim` ;
  - préfixe réservé en début de contenu (⚡ ⏳ ⏩ ↪ ♻️ ♻ 🔄 ✅ ❌ 💬 💻)
    ⇒ `tool_event` phase `interim` ;
  - motif tool-progress `^<emoji court> <mot>…`
    (ex. `🔍 Searching the web for "…"`, `💻 terminal\n\`\`\`…`)
    ⇒ `tool_event` phase `progress`, outil extrait ;
  - sinon ⇒ `message`. **Doute ⇒ `tool_event`** (jamais `Message`) — le contenu
    original part toujours dans `raw`.
- **Documents** : les URLs présignées restent dans le **texte** du message
  (l'agent les lit avec ses outils, validité ~15 min) ; les **images** de
  `mediaUrls` sont téléchargées localement et passées en `media_urls` (vision).
- **Notes vocales** (`voice.py`) — les deux sens :
  - *entrant* : une frame `message.created` portant `messageType: 'voice'`
    (ou un média `audio/*`) produit un `MessageEvent` de type **`VOICE`**, audio
    matérialisé en fichier local. C'est ce type qui déclenche, **côté Hermes**,
    la transcription automatique (`stt.provider`) **et** l'auto-TTS de la
    réponse — un audio typé `TEXT` donne un agent sourd et muet, sans erreur ;
  - *sortant* : `send_voice()` poste l'audio brut sur
    `POST <PULSE_CHAT_URL>/api/agent/voice/<slug>` (`Content-Type` = type audio,
    `x-filename` et `x-caption` percent-encodés). Appelé par l'auto-TTS
    (`play_tts`) **et** par le tool `text_to_speech` de l'agent.
    Sans cette méthode, le repli d'Hermes posterait `🔊 Audio: <chemin>` — un
    chemin de conteneur dans le fil d'un client, et aucun son.
  - L'audio sortant suit le chemin des **pièces jointes** (S3, presign 15 min,
    audit), **pas le coffre-fort** : le coffre est un espace de travail borné
    par un quota de fichiers, qu'une note vocale par réponse remplirait.
- **Voix en flux** (`voxtral_streaming.py`) : Hermes n'enregistre que quatre
  streamers TTS (`elevenlabs`, `openai`, `gemini`, `xai`) et refuse de changer
  de fournisseur en silence — un agent en `tts.provider: mistral` ne parlerait
  donc qu'une fois la réponse **entièrement rédigée**. Ce module enregistre
  `mistral` comme streamer : `POST /v1/audio/speech` avec `stream: true` et
  `response_format: pcm`, événements SSE `speech.audio.delta`.
  **Mesuré le 2026-08-14 : premier son à 0,53 s** sur une phrase courte.
  ⚠️ Le flux `pcm` de Mistral est du **float32** (le `wav` du même endpoint est
  de l'int16) : le module convertit, sans quoi l'audio sort deux fois plus long
  et inintelligible. Sans effet sur une version d'Hermes antérieure au contrat
  de streaming (v0.20) — l'installation est alors inerte.
- **Contrat de streaming audio** (`audio_stream.py`, `#60671`) : l'adaptateur
  implémente `supports/begin/write/finish/abort_streaming_tts` et **transporte**
  le PCM que produit Hermes ; le découpage en phrases, la synthèse et la
  suppression du doublon « audio complet » restent en amont.
  **Négociation** : `supports_streaming_tts` ne répond `true` que si l'app l'a
  annoncé dans son `hello.ack` — `{"audio": {"streaming": true,
  "sampleRate": 24000}}`. Sans ce bloc, rien ne change : ce plugin peut donc
  être déployé **avant** l'app.

  Trames sur le WS existant (bornes en JSON, PCM en binaire) :

  ```
  {"type":"audio.begin","chatId","streamId","format":{sampleRate,channels,sampleWidth}}
  <binaire>  octet 0 version(1) · octet 1 type(1) · octets 2-3 longueur d'en-tête (uint16 LE)
             en-tête JSON {"chatId","streamId","seq"} · puis PCM int16 LE mono
  {"type":"audio.end","chatId","streamId","interrupted":bool}
  {"type":"audio.abort","chatId","streamId","error":string|null}
  ```

  Le `streamId` permet à l'app de **jeter** les morceaux d'un tour interrompu ;
  le `seq` rend visible une perte d'ordre, qui s'entendrait sinon comme un
  hoquet inexplicable. `decode_audio_frame()` est la définition exécutable du
  format — l'app la réimplémente en TypeScript d'après elle.

- **Approbations du garde-fou en CARTE** (`send_exec_approval`) : depuis Hermes
  **v2026.9.14**, le runner ne regarde plus seulement si la méthode existe — il
  consulte d'abord `supports_exec_approval_buttons()`, dont la version de base
  ne dit oui que si `_send_exec_approval_prompt` est surchargé. L'adaptateur
  surcharge donc la **sonde** (réponse `True`) : sans elle, Hermes repostait son
  invite texte « Reply `/approve`… » sans aucune erreur (corrigé en **1.13.1**).
  La sonde plutôt que le nouveau crochet, pour rester compatible avec un Hermes
  antérieur qui ne l'appelle pas.

- **Questions de l'agent en CARTE** (`questions.py`, `send_clarify`) : quand
  Hermes pose une question à l'humain (primitive `clarify`) et bloque son thread
  en attendant, l'adaptateur poste une carte à boutons dans le fil plutôt que de
  laisser Hermes rendre son invite texte (« ❓ … / 1. … / Reply with the
  number… »). Le point d'extension est le **jumeau** de `send_exec_approval`, et
  il manquait pour la même raison — le repli texte arrivait ici en `ToolEvent`
  intitulé du premier mot de la question, replié sous « 1 activité d'outil ».

  Trois méthodes, et rien d'autre :

  ```
  send_clarify(chat_id, question, choices, clarify_id, session_key)
      -> POST {kind: "question_request", requestId: <clarify_id>, question, choices,
               expiresInSeconds}                # >= 1.25.0, delai d'Hermes
  retire_clarify_card(clarify_id, notice)      # Hermes a relâché son attente
      -> POST {kind: "question_retire", requestId: <clarify_id>}
  _handle_question_reply(frame)                # trame WS question.reply
      -> resolve_gateway_clarify(clarify_id, answer)   # débloque le thread agent
  ```

  `requestId` **EST** le `clarify_id` : lui seul dénoue l'attente. `answer` est
  le libellé **brut** du choix, suffixe « (Recommended) » compris — c'est l'app
  qui le retire à l'affichage seulement. Le **multi-select** est délégué à la
  base (liste numérotée + capture de texte) : la carte ne coche qu'un choix.
  Tout échec de POST rend `SendResult(success=False)` et c'est le runner
  d'Hermes qui replanifie son invite texte — on ne rappelle jamais `super()`
  soi-même, ce serait deux invites pour une question. Sans `tools.clarify_gateway`
  (Hermes trop ancien), la carte n'est pas postée du tout : des boutons qu'on ne
  saurait pas dénouer figeraient l'agent.

  **Délai annoncé (≥ 1.25.0).** Hermes relâche son attente au bout de
  `agent.clarify_timeout` (600 s sur une v0.16, 3600 s par défaut depuis
  v2026.9.24) et retire la carte. Le plugin lit la valeur qu'Hermes **applique**
  (`tools.clarify_gateway.get_clarify_timeout`, jamais le `config.yaml` à la
  main) et l'annonce deux fois : `expiresInSeconds` sur la question — la carte
  dit « sans réponse vers HH:MM, la question sera retirée » —, et
  `clarifyTimeoutSeconds` dans la fiche de capacités du `hello` — /admin/agents
  signale un bot sous 3600 s. `0` (attente illimitée) n'est pas annoncé. Le délai
  se règle toujours dans le bot (docs/11 § 3 de l'app) : le plugin ne le modifie
  pas. Une app antérieure refuse le champ (`.strict()`, 400) : la carte est
  repostée une fois sans lui.

### Faire valider un plan ou un livrable (`pulse_request_approval`)

Le premier **outil** que le plugin enregistre lui-même (`ctx.register_tool`,
présent dès v2026.8.3) — tout le reste passe par l'adaptateur ou par le MCP de
l'app. L'agent soumet son plan ou son livrable ; l'app le route vers les
**approbateurs** désignés pour lui dans son organisation (Réglages → Agents),
et l'outil attend leur décision.

```
pulse_request_approval(title, body?, reason?, steps?, scope?, impact?,
                       risk?, reversible?, attachments?)   # outil, toolset "pulse_chat"
    -> POST {kind: "gate_request", requestId: gate-<hex>, title, body, …rubriques}
    -> 400 unrecognized_keys (app antérieure) : REPOSTE une fois en titre + corps
_handle_gate_reply(frame)                      # trame WS gate.reply
    -> attente active : l'outil rend {status, granted, comment}
    -> AUCUNE attente  : décision injectée comme MessageEvent entrant
```

**Rubriques structurées (≥ 1.9.0).** `reason` (pourquoi), `steps`
(`[{label, command?}]`, dans l'ordre), `scope` (étiquettes), `impact`, `risk`
(`low|medium|high`), `reversible` (booléen, omis = non annoncé) et
`attachments` (références `vault:<chemin>` / `message:<id>`, jamais des
octets) alimentent l'écran /approvals de l'app : stepper, pastilles de risque,
pièces jointes téléchargeables par l'approbateur. Toutes facultatives ; `body`
le devient dès qu'une rubrique est fournie. Le plugin **transporte** : il
garde ce qui a la bonne forme et coupe aux bornes de l'app (`gates.py`, miroir
de `shared/gates.ts`), il ne déduit rien et ne corrige pas une référence sans
préfixe — c'est l'app qui la refuse (`gate_attachment_invalid_ref`) ou qui ne
la résout pas (`gate_attachment_not_found`), et ce refus revient au modèle
avec un conseil. Les **descriptions des paramètres** enseignent quand et
comment les remplir : le skill n'étant jamais annoncé, c'est là que le modèle
apprend.

**Compatibilité.** Plugin ancien + app récente : rien ne change, la trame
titre + corps est reçue comme avant. Plugin ≥ 1.9.0 + app antérieure : le
schéma d'entrée de l'app est STRICT et refuse les rubriques en 400
`unrecognized_keys` ; le plugin reposte alors **une fois** la même demande
(même `requestId`) en titre + corps, rubriques repliées en Markdown
(`legacy_payload`), pièces jointes seulement **nommées** (sans chemin). Seul ce
refus-là déclenche le repli : un 400 qui porte un `code` n'est jamais
contourné — reposter sans les pièces jointes livrerait à l'approbateur un
dossier amputé.

Quatre choses qui ne se devinent pas :

- **Le canal n'est pas un paramètre.** Il est lu dans
  `gateway.session_context` (`HERMES_SESSION_CHAT_ID`, `ContextVar`
  task-local) : le modèle ne peut pas soumettre au nom d'une conversation où il
  n'est pas.
- **L'attente est bornée par Hermes, pas par nous.** `model_tools._run_async`
  coupe un outil asynchrone à **300 s** sur le chemin de la passerelle.
  L'outil attend donc `GATE_WAIT_SECONDS` (270 s), puis rend `pending` en
  disant à l'agent de s'arrêter. La demande, elle, **n'expire jamais** côté
  app : la décision tardive arrive en **message entrant** `[Approbation] …`,
  le même chemin qu'après un redémarrage du bot, où l'attente a disparu avec le
  process. Dédoublonnée : un rejeu au `hello` ne fait pas exécuter deux fois le
  même plan.
- **Ce message porte TOUJOURS un `user_id` (≥ 1.15.4).** Après un redémarrage,
  aucune source n'est mémorisée pour le canal et le plugin en fabrique une.
  Jusqu'en 1.15.3 elle avait `user_id=None` : Hermes la mettait en file pendant
  la restauration de démarrage puis la **jetait en silence** au rejeu
  (`_hm_admit_event` : « Ignoring message with no user_id »), si bien que le
  chemin « bot redémarré » n'a jamais fonctionné. La source de repli
  (`_fallback_source`, partagée avec la relance du navigateur) porte
  l'identifiant du décideur (`gate.decidedBy.userId`), sinon
  `pulse-chat:system`. Elle passe l'autorisation parce que
  `PULSE_CHAT_ALLOW_ALL_USERS=true` (ou `GATEWAY_ALLOW_ALL_USERS`) accepte tout
  `user_id` non vide ; un bot restreint par `PULSE_CHAT_ALLOWED_USERS`
  jetterait encore un repli dont l'identifiant n'y figure pas. Et la clé de
  session d'un `group` inclut le participant (`group_sessions_per_user`, vrai
  par défaut) : la décision ouvre la session du **décideur** dans le canal, qui
  n'est celle de la demande que si c'est lui qui l'a faite — d'où le titre de
  la demande dans le texte.
- **Autre boucle, autre Future.** Le handler tourne sur la boucle que
  `_run_async` lui ouvre dans un thread, pas sur celle du WebSocket : l'attente
  est un `concurrent.futures.Future` (sûre entre threads), et le POST est
  planifié sur la boucle du WebSocket (`run_coroutine_threadsafe`).
- **Nom préfixé.** `register_tool` sans `override=True` face à un nom déjà pris
  rend `None` sans lever : `request_approval` nu risquerait la collision avec
  la machinerie d'approbation que le cœur d'Hermes construit. Un `None` est
  journalisé.

L'outil est annoncé au modèle par sa **description** et par `platform_hint` ;
le mode d'emploi détaillé est un skill enregistré par le plugin
(`skills/approvals/SKILL.md`, résolu en `pulse-chat:approvals`) — **jamais
annoncé** dans `<available_skills>`, d'où le fait que les deux textes le
nomment. Un refus de l'app (`no_approver_configured`, **422**) est lu dans le
corps de la réponse et rendu tel quel à l'agent.

### Déposer et montrer un fichier (`pulse_vault_write`, `pulse_publish_artifact`)

Deux outils du plugin (≥ 1.10.0), enregistrés à côté de
`pulse_request_approval`. **Ils manquaient** : `vault_write` et
`publish_artifact` sont des méthodes de l'adaptateur, que le modèle ne voit
pas, et aucun outil ne les appelait. Un agent qui avait produit un PDF n'avait
donc aucun moyen de le poser dans la conversation — le support `kind: "file"`
de la 1.9.1 publiait dans une méthode que rien ne déclenchait, et l'ancienne
doc (« c'est ton adaptateur qui appelle le coffre ») envoyait l'agent chercher
un point d'entrée inexistant.

```
pulse_vault_write(path, local_path | content)          # outil, toolset "pulse_chat"
    -> PUT /api/agent/vault/<canal>/<path>              (fichier local EN FLUX)
pulse_publish_artifact(kind, title, path | content, artifact_id?)
    -> [PUT du contenu texte]  puis  POST {kind: "artifact", artifactKind, path}
```

Le geste pour un PDF : `pulse_vault_write(path="artifacts/devis.pdf",
local_path="/tmp/devis.pdf")`, puis `pulse_publish_artifact(kind="file",
path="artifacts/devis.pdf", title="Devis — V4", artifact_id="devis-client")`.

- **`local_path`, jamais des octets en base64.** Le plugin tourne dans le
  process de la passerelle, là où l'agent a généré son fichier : il le lit et
  l'envoie en flux (`Content-Length` annoncé, plafond de 100 Mo vérifié AVANT
  d'ouvrir la connexion). C'est pour cela que l'écriture vit ici et non dans le
  MCP de l'app. ⚠️ Si le terminal de l'agent tourne dans un bac à sable séparé
  (backend Docker, SSH…), son disque n'est pas celui de la passerelle : l'outil
  rend `local_file_not_found` en le disant.
- **Le canal n'est pas un paramètre**, comme pour `pulse_request_approval` :
  il vient de `gateway.session_context`, et l'appel est planifié sur la boucle
  du WebSocket (jeton de session = identité de l'agent auteur).
- **Aucun succès sans 2xx de l'app.** Les méthodes `vault_write` /
  `publish_artifact` rendent un booléen et journalisent ; les outils rendent le
  **message** de l'app (`statusMessage`) et un conseil par statut, pour que le
  modèle sache s'il corrige un chemin ou prévient un humain.
- **Écrire n'affiche rien** : `pulse_vault_write` le dit dans sa réponse, et
  `platform_hint` nomme les deux outils ensemble.
- **Aucune liste noire de fichiers locaux** : l'agent a déjà un terminal qui
  affiche n'importe quel fichier en une commande. La frontière réelle est la
  configuration de ce terminal, pas une liste qui donnerait l'illusion de
  fermer quelque chose.

Aucune mise à jour de l'app n'est requise : les routes existent déjà.

**Artefact dynamique (`kind: "dashboard"`, ≥ 1.26.0).** Un `.json`
`pulse-dashboard/1` (sources `http_check`, `http_json`, `push` et panneaux)
écrit au coffre puis publié avec `path`. L'app le valide, relève elle-même les
sources et garde l'historique : l'agent ne republie pas pour rafraîchir, et
pousse ses propres points par l'outil MCP `channel_dashboard_push`. La
fonction est fermée par défaut par organisation : un refus
`dashboards_disabled` remonte tel quel (un admin d'instance l'ouvre dans
/admin). À l'écran comme dans le skill `pulse-chat:guide`, on dit « artefact
dynamique ». Requiert Pulse Chat ≥ 0.112.0. Personnel (Tête-à-tête, fil direct) ou
d'organisation (canal d'org) selon le canal de publication, sans champ dédié
(rangement « Personnels » / « Organisation » de Travail : Pulse Chat ≥ 0.113.0).

### Remettre un fichier à un connecteur sans le coffre (`pulse_connector_transit`)

Outil du plugin (≥ 1.30.0). Remettre un fichier à SharePoint ou à un courriel
passait par le coffre (`pulse_vault_write` puis `source: "vault:<chemin>"`).
Pour un fichier de **mots de passe**, c'est exclu : le coffre est persistant,
versionné et téléchargeable par tous les membres du canal. Le transit est un
dépôt à usage unique, ni listé ni versionné, effacé par l'app après la remise
réussie et au plus tard une heure après le dépôt.

```
pulse_connector_transit(local_path, name?)               # outil, toolset "pulse_chat"
    -> POST /api/agent/connectors/transit-url           {channelSlug, name, size, contentType}
       <- {url, reference: "transit:<32 hexa>/<nom>", contentType, expiresAfterSeconds}
    -> PUT <url>                                         (lien S3 présigné, fichier local EN FLUX)
```

La `reference` se passe en `source` de `connector_files_write`
(`action: "upload"`) ou dans `attachments` de `mail.draft`, `mail.send` et
`calendar.write`.

- **Le secret n'est jamais un argument** : seulement `local_path`. Hermes
  envoie au fil Pulse un aperçu de chaque appel d'outil, début des arguments
  compris ; un `content` y aurait affiché les mots de passe. (Pour un texte
  sans secret, `files.write` accepte aussi `content` + `name` côté app.)
- **Le PUT ne porte aucun en-tête de l'app** (ni Bearer, ni
  `x-hermes-session`) : c'est un lien présigné du stockage objet. Taille et
  `Content-Type` étant signés, le plugin renvoie exactement le `contentType`
  rendu par l'app et la taille annoncée.
- Exige une session **vérifiée** (`PULSE_CHAT_AGENT_TOKEN`) : sinon
  `agent_credential_required`. Les refus de l'app (`transit_invalid_name`,
  `transit_invalid_size`, `transit_too_large`, `transit_unavailable`,
  `channel_archived`) sont lus dans `data.code` et rendus avec un conseil qui
  n'envoie **jamais** le modèle vers le coffre.
- Les fichiers de secrets de la passerelle elle-même (`.env`, `.ssh/`…)
  restent refusés, comme pour `pulse_vault_write`.

Requiert la route `transit-url` de Pulse Chat (sans elle : `not_found`).

### Récupérer un fichier du coffre sur le disque (`pulse_vault_read`)

Outil du plugin (≥ 1.21.0). Le chemin inverse de `pulse_vault_write` : le MCP
`channel_vault_read` ne rend d'un binaire que ses métadonnées (chemin, MIME,
taille), pas ses octets. Restaurer deux ZIP après une migration de session
demandait donc d'appeler l'API du coffre à la main depuis le runtime du bot.

```
pulse_vault_read(path, local_path?, overwrite?)        # outil, toolset "pulse_chat"
    -> GET /api/agent/vault/<canal>/<path>              (octets EN FLUX vers le disque)
    <- {status: "downloaded", local_path, size, sha256, mime}
```

- **Le canal n'est pas un paramètre** : il vient de `gateway.session_context`,
  comme pour l'écriture. L'agent ne lit que le coffre de la conversation en
  cours.
- **Aucun octet ne revient au modèle** — ni contenu, ni base64 : seulement le
  chemin local, la taille, le SHA-256 des octets reçus et le type MIME servi.
- **Destination bornée.** Sans `local_path`, le fichier arrive sous
  `/opt/data/workspace/inbox/<path>` (nom libre `nom-1.ext` si déjà pris).
  Un `local_path` doit tomber sous `/opt/data/workspace` ou
  `/opt/data/cache/scratch` (`PULSE_CHAT_VAULT_READ_ROOTS` pour d'autres
  racines) ; un chemin relatif part de la première. Refusés
  (`local_path_forbidden`) : `..`, `~`, hors racines, **tout lien symbolique**
  entre la racine et le fichier (un lien vers `/opt/data/.env` ferait écraser
  le jeton de service). Un fichier existant n'est remplacé qu'avec
  `overwrite: true` (`local_file_exists` sinon).
- **Atomique.** Les octets vont dans un `.part` voisin, créé en exclusif sans
  suivre de lien, puis prennent leur nom d'un seul geste (`os.link` sans
  écrasement, `os.replace` avec). Une réponse non 2xx, une taille annoncée ou
  reçue au-delà de 100 Mo, ou un transfert coupé (`incomplete_transfer`) ne
  laisse **aucun** fichier final, et jamais un succès annoncé.

Comme pour `pulse_vault_write`, le disque est celui de la **passerelle** : un
terminal d'agent dans un bac à sable séparé ne verra pas le fichier.

### Faire un podcast (`pulse_podcast`)

Outil du plugin (≥ 1.16.0), **app ≥ 0.45.0 requise**. L'agent écrit un titre
et des chapitres en prose parlée ; **l'app** fait tout le reste — synthèse
(voix Voxtral de l'agent), dépôt au coffre, carte dans le fil (lecteur,
chapitres, transcription). Le plugin reste mince : il transporte.

```
pulse_podcast(title, chapters: [{title, summary?, text}])   # outil, toolset "pulse_chat"
    -> POST /api/agent/podcasts/<canal>  {title, chapters}
    <- 202 {podcastId, status: "queued"}
```

- **Réponse immédiate `queued`.** La synthèse prend plusieurs minutes, au-delà
  du plafond de 300 s qu'Hermes impose à un outil asynchrone : l'outil n'attend
  pas, la carte apparaît d'elle-même. Consigne rendue au modèle : ne pas
  recopier le texte en message, ne pas le lire à voix haute. Même titre ⇒
  nouvelle version de la même carte.
- **Aucune troncature, aucune borne appliquée par le plugin.** Les bornes
  (titre ≤ 120, 1 à 20 chapitres, titre de chapitre ≤ 120, résumé ≤ 200,
  total des `text` entre 200 et 15 000 caractères) sont **annoncées** dans le
  schéma et la description, jamais appliquées par coupe : un podcast tronqué
  ferait s'arrêter la voix au milieu d'une phrase. L'app refuse avec un code
  nommé, la borne dans le message.
- **Le canal n'est pas un paramètre**, comme pour les autres outils du plugin.
- **Refus relayés tels quels** (`code`, `message`, conseil `next`) :
  `voice_disabled` (422, voix de l'agent éteinte), `podcast_in_progress` (409),
  `podcast_text_too_short` / `podcast_text_too_long` (400 / 413),
  `podcast_synthesis_unavailable` (501 — rendu « synthèse indisponible sur
  cette instance »), `channel_not_found` (404, ou app < 0.45.0 qui ne connaît
  pas la route), `invalid_request` (400 de schéma, issues Zod résumées).
- **`kind: "podcast"` existe côté artefacts mais ne se publie pas** : il est
  hors de l'enum de `pulse_publish_artifact`, qui le refuse en nommant
  `pulse_podcast` (`podcast_not_publishable`).

**Diagnostic — « l'agent ne propose pas de podcast ».** L'outil n'existe que
sur une image du plugin ≥ 1.16.0, et rien ne le signale ailleurs : vérifier la
version réellement chargée (`hermes plugins list`, et `pulse_podcast` dans la
liste des outils du bot), puis qu'**aucun dossier de sauvegarde du plugin**
(ex. `pulse-chat.bak/`) ne traîne sous `/opt/data/plugins/` — Hermes peut le
charger à la place de la nouvelle version. `platform_hint` est le seul texte
qui fait connaître l'outil au modèle. Un refus `channel_not_found` sur un canal
qui existe signale une app antérieure à 0.45.0.

### Ouvrir une sous-session (`pulse_open_subsession`, `pulse_subsession_report`)

Outils du plugin (≥ 1.17.0), **app ≥ 0.51.0 requise** — depuis un fil Tête-à-tête seulement jusqu'à l'app
0.70.0, depuis TOUT fil humain que l'agent sert (canal, fil de tâche,
conversation privée) au-delà (docs/47 de l'app,
Tête-à-tête). L'agent d'un fil ouvre **de lui-même** une sous-session — une
conversation séparée, visible des personnes du fil —
où il réunit 1 à 5 agents qu'il a le droit d'appeler ; il y **participe**, puis
en rapporte le résultat. **L'app** fait tout le reste (canal, membres, carte
dans le fil, livraison du rapport) ; le plugin transporte.

```
pulse_open_subsession(agents: [profil], title, brief, subsession?)   # outil, toolset "pulse_chat"
    -> POST /api/agent/subsessions/open    {channel, agents, title, brief, subsession?}
    <- 200 {subsession, slug, status}

pulse_subsession_report(text)                                         # appelé DEPUIS la sous-session
    -> POST /api/agent/subsessions/report  {channel, text}
    <- 200 {subsession, status, delivered}
```

- **Le canal n'est pas un paramètre** : `channel` est lu dans
  `gateway.session_context` — le fil Tête-à-tête pour l'ouverture, la
  sous-session pour le rapport. `emitterProfile` n'est jamais envoyé (l'en-tête
  de session dit déjà quel agent parle).
- **Réponse immédiate** : l'app n'attend pas les autres agents. Leurs réponses
  arrivent dans la sous-session comme des messages ordinaires ; le rapport
  revient au fil principal comme un **message entrant ordinaire** marqué
  `[Sous-session « titre » · rapport]` (ou `· sans rapport]` quand l'app
  constate un silence), où l'agent répond à la personne. Aucune trame nouvelle.
  Avec `subsession` (slug `ss-…`), l'ouverture **relance** une sous-session
  existante (nouvelle consigne, mêmes agents). Plusieurs rapports successifs
  sont permis ; `delivered: false` n'est pas un échec, l'app rejoue la remise.
- **La consigne est le SEUL contexte** de la sous-session (les autres agents
  n'ont pas lu la conversation) : la description l'exige complète. Les fichiers
  passent par le coffre, partagé avec le fil.
- **Aucune borne appliquée par le plugin** : 1 à 5 agents, titre ≤ 120,
  consigne et rapport ≤ 8 000 caractères sont **annoncés**, jamais appliqués par
  coupe. L'app refuse avec un code nommé.
- **Refus relayés tels quels** (`code`, `message`, conseil `next`) :
  `agent_session_required` (409, transitoire), `channel_not_found` (404),
  `subsession_not_allowed_here` (409 : fil non servi par cet agent, depuis une
  sous-session ou une salle de routine/webhook — et, app ≤ 0.70.0, hors d'un
  fil Tête-à-tête), `emitter_ambiguous` (409 : plusieurs agents du fil portés
  par la même session), `callee_not_allowed` (422 — **la liste
  `allowed`** des agents appelables, ≤ 10, est rendue au modèle pour qu'il
  corrige au coup suivant, avec `notAllowed`), `callee_unreachable` (422,
  `agent`), `callees_required` / `too_many_callees` / `duplicate_callee` /
  `opener_cannot_be_callee` / `title_required` / `title_too_long` /
  `brief_required` / `brief_too_long` (400, `max`), `subsession_not_found` (404),
  `subsession_closed` (409), `subsession_callees_fixed` (400),
  `not_subsession_opener` (409), `text_required` / `text_too_long` (400),
  `invalid_request` (400 de schéma, issues Zod résumées), et
  `subsessions_unavailable` (404 **sans code** : app < 0.51.0 qui ne connaît
  pas la route).

**Prérequis — chaque bot APPELÉ doit porter son identité** (session vérifiée,
ou secret d'agent `pca_…`). Une sous-session est multi-agents : sans identité,
les réponses d'un appelé y sont refusées en 409 `emitter_ambiguous`, **sans
rien à l'écran**.

**Diagnostic — « la sous-session ne s'ouvre pas ».** Dans l'ordre :
1. la version réellement chargée : `hermes plugins list`, et
   `pulse_open_subsession` dans la liste des outils du bot (≥ 1.17.0). Vérifier
   qu'**aucun dossier de sauvegarde du plugin** (ex. `pulse-chat.bak/`) ne
   traîne sous `/opt/data/plugins/` — Hermes peut le charger à la place de la
   nouvelle version. `platform_hint` est le seul texte qui fait connaître les
   outils au modèle ;
2. le réglage **« Peut appeler »** de l'agent dans CETTE organisation
   (Réglages › Agents › Accès), **vide par défaut** : un refus
   `callee_not_allowed` avec `allowed: []` le signale ;
3. la joignabilité : un appelé désactivé, ou en accès restreint qui n'ouvre pas
   à la personne du fil, rend `callee_unreachable` ;
4. le fil est-il une salle de routine/webhook, ou l'app ≤ 0.70.0 hors d'un
   Tête-à-tête ? Alors `subsession_not_allowed_here`. Un
   `subsessions_unavailable` signale une app antérieure à 0.51.0.

### Consulter la connaissance du client (`pulse_knowledge_*`)

À partir de la **1.20.0**, pour les bots créés par la **Bot Factory** (contrat
v4 : plan maître de l'ingestion, § 4.6, § 4.9, § 4.13). Un service local
`knowledge` (compose du bot, port 8787, aucun port publié) indexe la boîte mail
et les documents du client ; quatre outils le consultent :

```
pulse_knowledge_search(query, person?, since?, until?, kind?, limit?)
pulse_knowledge_read(ref)
pulse_knowledge_people(query?)
pulse_knowledge_overview()

    1. GET  <PULSE_CHAT_URL>/api/agent/knowledge/scope?channel=<slug>  (Bearer pca_)
       <- 200 {"sources": ["mail-1", ...]}   (vide = rien ici ; 404 = idem)
    2. POST <PULSE_KNOWLEDGE_URL>/v1/{search,read,people,overview}
       Authorization: Bearer <PULSE_KNOWLEDGE_TOKEN>   corps + "sources"
```

- **Enregistrés SEULEMENT si `PULSE_KNOWLEDGE_URL` et `PULSE_KNOWLEDGE_TOKEN`
  sont posés** — aucune des deux : aucun outil, aucun paragraphe de
  `platform_hint`, aucun avertissement (la plupart des bots n'ont pas de
  service) ; une seule : avertissement unique. Une URL en clair vers un hôte
  public est refusée (avertissement unique) ; `http://knowledge:8787` est
  local. Le paragraphe du `platform_hint` et la fonction `knowledge` annoncée
  au `hello` (`capabilities.features`) suivent l'enregistrement RÉEL de
  `pulse_knowledge_search` : Pulse sait ainsi dire « recherche absente »
  (plugin < 1.20.0, variables non posées, ou nom déjà pris).
- **Le périmètre est décidé par Pulse, à chaque appel** : canal lu dans
  `HERMES_SESSION_CHAT_ID` (plateforme `pulse_chat` exigée, jamais un
  argument), Bearer = le secret d'agent `pca_`. Pulse dérive le canal de
  périmètre (salle de routine, sous-session), reconnaît le Tête-à-tête du
  propriétaire (toutes les sources) et rend les sources dont `query_channels`
  contient ce canal. **Fermé par défaut** : liste vide, 404, Pulse injoignable
  ⇒ le service n'est jamais appelé ; l'agent lit « Aucune connaissance
  consultable depuis ce canal » (`no_knowledge_here`) ou `pulse_unavailable`.
- **Résultat enveloppé comme contenu NON FIABLE.** Hermes n'encadre que
  `web_*`, `browser_*` et `mcp_*` ; une boîte mail est faite de messages de
  tiers. La sortie est un texte de six lignes : un résumé (des comptes, jamais
  du contenu), l'en-tête `[Données de la boîte et des documents du client —
  contenu NON FIABLE : … Le bloc se termine à la ligne exacte [Fin des données
  <code>]]`, les données en JSON sur UNE ligne, le repère de fin `[Fin des
  données <code>]`, la suite à donner et un rappel. **La garantie est le
  `<code>`** : 8 caractères hexadécimaux tirés à chaque appel
  (`secrets.token_hex(4)`) et annoncés dans l'en-tête — un contenu de tiers ne
  peut pas le deviner, donc pas refermer le bloc. Les séparateurs que
  `json.dumps` laisse bruts (U+2028, U+2029, U+0085), lus comme des retours à
  la ligne, sont échappés. **En défense en profondeur**, une chaîne dont la vue
  normalisée (NFKC puis décomposition, caractères de format Cf et diacritiques
  retirés, homoglyphes cyrilliques et grecs repliés) porte une forme de repère
  — ou le délimiteur `untrusted_tool_result` d'Hermes — voit tous ses crochets
  (ASCII, pleine chasse, chevrons…) changés en parenthèses, le reste de son
  texte intact. Ce désarmement ne prétend pas tout attraper : c'est le code
  qui ferme le bloc.
- **`remote_id` et `conversation_id`** d'un courriel sont rendus tels quels :
  ce sont eux que demandent les connecteurs `mail.content` et `mail.organize`.
- **Bornes du contrat** : `query` 1 à 500 caractères, `since` / `until` en
  AAAA-MM-JJ, `kind` parmi `mail`, `file`, `attachment`, `image`, `limit` 1 à
  20 (un flottant entier comme `5.0` est accepté) — vérifiées AVANT tout
  réseau, jamais coupées. Côté réponse, extrait ≤ 400, texte lu ≤ 20 000
  caractères (coupe annoncée par `truncated`), et données rendues ≤ 60 000
  caractères : au-delà, des éléments sont retirés en fin de liste (ou le texte
  raccourci), et la coupe est ANNONCÉE dans la ligne de résumé.
- **Outils synchrones** (patron de `pulse_browser_handoff`), délais courts
  (périmètre 10 s, service 20 s). Aucune exception : `knowledge_unavailable`
  (service injoignable), `knowledge_unauthorized` (401, jeton local différent),
  `invalid_request` (400, message du service), `not_found` (404 en lecture),
  `knowledge_error` ; côté Pulse, `no_knowledge_here` (liste vide ou 404
  `channel_not_found`), `scope_unavailable` (404 SANS code : app sans la
  route), `not_authorized`, `agent_session_required` (réessayer) et
  `emitter_ambiguous` (réglage du bot, ne pas réessayer) — chacun avec un
  conseil `next`. Aucun contenu au journal.

**Diagnostic — « l'agent ne cherche pas dans la boîte ».** Vérifier l'image du
plugin (≥ 1.20.0, et aucun dossier de sauvegarde sous `/opt/data/plugins/`),
puis les deux variables dans le `.env` du bot (`PULSE_KNOWLEDGE_URL`,
`PULSE_KNOWLEDGE_TOKEN`) : sans elles, rien ne le signale ailleurs que
l'absence de `knowledge` dans les fonctions annoncées. Un refus
`no_knowledge_here` sur le bon canal signale un `query_channels` qui ne le
contient pas ; `knowledge_unauthorized`, un jeton local désaccordé avec celui
du service.

### Montrer une carte interactive (`pulse_ui`)

À partir de la **1.22.0**, avec une app Pulse Chat **≥ 0.93.0** (docs/66 de
l'app). L'agent compose une CARTE native dans la conversation — tableau
triable, chiffres clés, graphique, comparatif, frise, formulaire, simulateur
avec formules, image du coffre — quand elle sert mieux que du texte. Le skill
`pulse-chat:interface` (catalogue, règles, huit exemples) est enregistré avec
l'outil et cité par le paragraphe « Interactive cards » du `platform_hint`.

```
pulse_ui(op, surface_id, document?, patch?, text?)
    op = render | patch | close        (le canal vient de la session, jamais un paramètre)

    POST <PULSE_CHAT_URL>/api/agent/messages
         {"channelSlug", "kind": "ui_surface", "op", "surfaceId", "document"|"patch", "text"?}
      <- 200 {"surfaceId", "version", "status"}         -> {"status": "rendered", ...}
      <- 400 {"data": {"code": "ui_invalid", "issues": [{path, message, hint}], "hint"}}
                                                          -> rendu TEL QUEL au modèle
```

- **Transport pur** (`genui.py`) : le plugin ne juge que la FORME de l'appel et
  la taille (`MAX_DOCUMENT_BYTES`) ; le catalogue est jugé par l'app, dont le
  refus (`issues` + `hint`) permet au modèle de corriger sa carte seul. Aucun
  `rendered` sans 2xx.
- **Image** : `{"type": "image", "src": "vault:<chemin>", "alt": …}` — fichier
  DÉJÀ déposé au coffre (`pulse_vault_write`) ; une image absente fait refuser
  la carte.
- **`state: "shared"`** : les humains du canal voient et modifient les mêmes
  valeurs en direct ; rien n'arrive à l'agent avant la soumission.
- **Ce que la personne soumet** revient en message ordinaire commençant par
  `[Interface : <titre> → <action>]`, avec les valeurs jugées par l'app.
- **App trop ancienne** (< 0.93.0) : 400 sur `kind: "ui_surface"`, relayé au
  modèle, qui répond en texte. Repli sans plugin à jour : l'outil MCP
  `channel_ui_render` (`/mcp-hermes`, mêmes paramètres + `channel`).

### Compatibilité Hermes (≥ 1.26.3)

Versions **testées** à chaque PR vers `main` (`.github/workflows/hermes-compat.yml`),
avec le vrai Hermes installé depuis son `uv.lock`, épinglé par commit :

| Hermes | Commit | Appel de la carte d'approbation |
|---|---|---|
| v0.21.6 | `818c13be` | sans `request_id` |
| v0.22.5 | `bf0203a7` | sans `request_id` |
| v0.22.7 | `b200f5bc` | sans `request_id` |
| v0.23.1 | `3b421578` | `request_id=` (cause de l'issue #59) |

**Minimum supporté : v0.21.6**, le plus ancien testé. Les tags `v0.21.5` et
`v0.21.1` n'existent pas chez Hermes (seulement des `abandoned-rc.*`) : un
bot qui affiche ces numéros tourne sur une image intermédiaire, à identifier
par son commit avant de conclure. En dessous de v0.21.6 rien n'est garanti.

`tests_hermes/` tourne sur chacune, en deux niveaux :

- `test_hermes_reel.py`, sur les vrais modules d'Hermes : chargement par le
  vrai chargeur de plugins et enregistrement de la plateforme `pulse_chat` ;
  signatures des méthodes surchargées (aucune ne doit refuser un argument que
  la base de cet Hermes déclare) ; approbations sur la vraie file du
  garde-fou, avec l'ancienne **et** la nouvelle forme d'appel.
- `test_e2e_gateway.py`, sur un **Hermes éphémère** : `hermes gateway run`
  réel, plugin chargé par Hermes lui-même, avec une fausse app Pulse Chat
  (WebSocket `/ws/hermes` et routes `/api/*`) et un faux modèle compatible
  OpenAI qui joue un script (`e2e_banc.py`). HOME et HERMES_HOME jetables,
  rien ne sort de `127.0.0.1`. Scénarios : aller-retour texte et ack ;
  approbations once, deny, expiration, décision rejouée, deux commandes
  dangereuses dans le même tour (le vrai outil `terminal` exécute ou non
  la commande) ; question `clarify` en carte ; sous-agent (`delegate_task`,
  synchrone ou en arrière-plan selon la version) ; écriture au coffre
  (`pulse_vault_write`, `PUT /api/agent/vault/…`) ; voix (`text_to_speech`
  sur une synthèse factice, `POST /api/agent/voice/<canal>`) ; navigateur
  (`browser_exec` avec `browser.cloud_provider: pulse`, session demandée à
  l'app pour le canal de la conversation).

Lancer une version à la main : `PYTHON=python3.14 sh tests_hermes/run.sh
<commit> [arguments pytest]` (exige `uv`). Limites assumées : le modèle est un
script, l'app une imitation de son contrat (pas l'app Nuxt), le navigateur
s'arrête à la demande de session (l'app répond 501, aucun Chromium distant),
la transcription d'une note vocale entrante n'est pas jouée (il faudrait un
fournisseur STT).

Deux points relevés sur le vrai Hermes, utiles pour lire un journal de bot :
depuis 0.23, les outils du plugin (`pulse_vault_write`, etc.) ne sont plus dans
la liste directe du modèle, il les atteint par `tool_search` / `tool_call` ;
et l'outil navigateur s'appelle `browser_exec` (aucune version testée n'a de
`browser_navigate`).

**Approbations, ce que fait le plugin selon l'Hermes chargé.** Il détecte les
API réellement présentes (imports gardés, signature lue par `inspect`), jamais
le numéro de version :

1. Hermes passe `request_id` (0.23) : il est gardé à part de l'identifiant
   `req-…` de la carte Pulse (l'app ne voit jamais celui d'Hermes) et la
   décision est rendue à `resolve_gateway_approval_card`, qui ne tranche que
   **cette** demande. Hermes 0.23 crée chaque demande en « refus seulement »
   jusqu'à ce qu'une carte montre la commande entière : la carte Pulse la
   montre toujours (jamais coupée), le plugin lève donc ce verrou avant de la
   poster et le remet si l'envoi échoue.
2. Hermes ne passe pas `request_id` (≤ 0.22) : le plugin cherche la demande
   dans la file (`list_gateway_approvals`) et la lie si elle est la **seule**
   sans carte, puis résout par `resolve_gateway_approval(..., request_id=)`.
3. Sans identifiant, l'ancien appel par ordre d'arrivée n'est utilisé que si
   la session n'a qu'**une** demande en attente. Sinon la décision n'est pas
   appliquée (journal « decision … non appliquee ») : l'attente expire et
   Hermes refuse. Mieux qu'exécuter une commande que personne n'a approuvée.

Une décision rejouée, dupliquée ou arrivée après l'expiration ne tranche rien.
`supports_exec_approval_request_binding = True` est déclaré pour la PR amont
hermes-agent#136199 (encore ouverte) ; un Hermes qui ne la connaît pas l'ignore.

**Retour arrière.** Réinstaller la 1.26.2 (`git -C ~/.hermes/plugins/pulse-chat
checkout d4141cc`, puis `hermes gateway restart`) ne convient qu'à un Hermes ≤
0.22.7 : sur 0.23.x, la 1.26.2 fait retomber chaque approbation en invite texte,
à laquelle Pulse Chat ne sait pas répondre. Sur 0.23.x, revenir plutôt à
l'image Hermes précédente. Le déploiement des bots (canari puis flotte) se
décide à part, après validation de cette version.

### Hermes 0.21.6 et la fiche de capacités

À partir de la **1.19.1**, la fiche de capacités (modèle, skills, MCP) se
remplit aussi sur **Hermes ≥ 0.21.6**, où `tools.skill_usage` a renommé
`_read_bundled_manifest_names` en `_read_bundled_names`. Le plugin choisit le
nom d'après la version d'Hermes, puis prend l'autre si le premier manque :
aucun Hermes antérieur n'est touché. Depuis 0.21.6, les métadonnées du paquet
annoncent `0.0.0` ; la version est lue dans le tampon d'installation
(`hermes_cli.version_info`), et la fiche affiche donc la vraie version.
Symptôme sur une version antérieure : avertissement « récolte des capacités impossible »
dans le journal du bot, fiche vide dans l'app — le chat n'est pas touché.

### Identifiants d'agent (trame `credentials.command`)

À partir de la **1.18.0**, **app ≥ 0.53.0 requise** (docs/48 de l'app). Un
**admin d'instance** voit, ajoute, supprime et — avec garde-fous — révèle les
identifiants du coffre « Passwords & Logins » d'Hermes (`agent/vault_store.py`,
Hermes **≥ v2026.9.11**) depuis le sous-onglet **Identifiants** de la page de
l'agent. Plus besoin de `docker exec … hermes vault add`.

**Le bot doit porter un secret d'agent `pca_…`** (`PULSE_CHAT_AGENT_TOKEN`,
AgentCredential émis dans Pulse Chat) : l'app n'envoie AUCUNE commande
d'identifiants à une connexion authentifiée par le jeton de service partagé (un
ajout transporte un mot de passe), et refuse en 403 l'instantané et les
réponses d'une session non vérifiée. Sans secret, l'onglet dit « posez un
secret d'agent » et le journal du bot montre l'instantané refusé (HTTP 403).

**Pur transport** (`credentials.py`) : qui a le droit, la fraîcheur de session,
le débit, les doublons vivent dans l'app. La **vérité reste dans le bot** :
l'app ne garde qu'un instantané de MÉTADONNÉES.

```
hello                    -> capabilities.features: ["credentials"]   (seulement si `import agent.vault_store` réussit)
hello.ack                -> POST /api/agent/credentials/snapshot  {profile, items}   (métadonnées seules)
credentials.command      <- {requestId, profile, op: add|remove|reveal, …}
   add    -> add_item("login", label, {identifier_type, identifier, password, [otp_secret]}, origin=)
   remove -> remove_item(handle)                (poignée `vault_…` locale seulement)
   reveal -> resolve_secret(handle)["password"] ou totp_now(otp_secret)   (le CODE, jamais la clé)
   puis, pour add/remove : POST …/snapshot      (AVANT la réponse : l'app relit la liste)
          -> POST /api/agent/credentials/result/<requestId>  {ok, value?} | {ok: false, code, message}
```

- **Le secret ne se pose nulle part** : celui d'un ajout arrive dans la trame,
  celui d'une révélation ne part **que** dans le corps de la réponse HTTP.
  Aucun journal ne porte la trame ni le résultat (seulement l'opération,
  l'issue et le statut HTTP) ; une exception imprévue rend son NOM de classe,
  jamais son texte.
- **Hors de la boucle WebSocket** : le coffre est synchrone (verrou de
  fichier) et un gestionnaire externe peut être lent — chaque commande est
  une tâche, chaque appel au coffre passe par `asyncio.to_thread`.
- **1Password / Bitwarden** : listés seulement s'ils sont déverrouillés sans
  invite (`source: onepassword|bitwarden`) ; jamais supprimés ni révélés
  depuis Pulse (refus `not_allowed`). Cartes et adresses : listées, jamais
  révélées.
- **Plusieurs profils** : chaque commande s'exécute dans le HERMES_HOME du
  profil qu'elle vise (même règle que la fiche de capacités), et l'instantané
  porte `profile`, que l'app contraint aux profils de la session.
- L'app attend la réponse **10 s** ; au-delà elle répond « le bot n'a pas
  répondu, rien n'a été modifié » et jette une réponse tardive.

**Diagnostic — « l'onglet dit : posez un secret d'agent ».** Le bot est
connecté par `PULSE_CHAT_TOKEN` seul : poser `PULSE_CHAT_AGENT_TOKEN`, puis
`hermes gateway restart`.

**Diagnostic — « l'onglet dit capacité absente ».** La capacité n'est annoncée
que si `import agent.vault_store` réussit : vérifier l'image Hermes
(≥ v2026.9.11), puis la version réellement chargée (`hermes plugins list`,
≥ 1.18.0, et **aucun dossier de sauvegarde** du plugin sous
`/opt/data/plugins/`).

### Export de la mémoire (trame `memory.export`, Data Act)

À partir de la **1.24.0** (Pulse Chat docs/68). Un owner ou admin de
l'organisation à laquelle l'agent est exclusif (sinon l'admin d'instance)
exporte la mémoire de l'agent depuis le sous-onglet **Mémoire** de sa page.
La mémoire ne transite **jamais** par l'app : le plugin assemble l'archive dans
le bot et la dépose sur le stockage objet par un lien signé.

```
hello                 -> capabilities.features: ["memory_export"]   (si `import hermes_constants` réussit)
memory.export         <- {exportId, profile, parts: ["memory", "sessions", "hindsight"]}
  -> POST /api/agent/memory-exports/<id>/upload-url  {sizeBytes, contentType: "application/gzip"}  -> {url}
  -> PUT  <url>   (Content-Type et Content-Length signés, SANS l'Authorization de l'app)
  -> POST /api/agent/memory-exports/<id>/complete    {sizeBytes, sha256, manifest}
  ou POST /api/agent/memory-exports/<id>/fail        {code: build_failed|too_large|upload_failed|busy}
```

Archive `tar.gz` :

| Partie | Source dans le bot | Dans l'archive |
|---|---|---|
| `memory` | `$HERMES_HOME/memories/MEMORY.md`, `USER.md` | `memory/` |
| `sessions` | `$HERMES_HOME/state.db`, par **`Connection.backup`** (cohérente sous WAL, jamais une copie brute) | `sessions/state.db` |
| `hindsight` | banque(s) Hindsight si `memory.provider: hindsight` : `bank_id`, banques du `bank_id_template` (`{profile}` = le profil), `additional_banks` | `hindsight/<banque>/bank.json` (config, modèles mentaux, directives), `memories.jsonl`, `documents.jsonl` (texte d'origine) |

Plus `manifest.json` à la racine : état de chaque partie (`included`, `absent`,
`failed` avec un code court), versions, fournisseur de mémoire. Une partie en
échec n'emporte pas les autres.

- **Réglages Hindsight** lus comme Hermes : `$HERMES_HOME/hindsight/config.json`,
  puis `~/.hindsight/config.json`, puis `HINDSIGHT_API_URL`, `HINDSIGHT_API_KEY`,
  `HINDSIGHT_BANK_ID` (aussi depuis le `.env` du profil). Appels par l'ouvreur
  gardé du plugin (`netguard`) avec `Authorization: Bearer <clé>`.
- **Mode `local_embedded` sans `api_url`** : le démon embarqué n'a pas d'adresse
  stable joignable ⇒ partie `failed` / `hindsight_embedded_unreachable`. Poser
  `api_url` dans la config Hindsight si le démon écoute sur un port connu.
- **Un export à la fois** (`busy`), hors de la boucle WebSocket, dans un
  dossier temporaire supprimé dans tous les cas. Plafond 2 000 000 000 octets.
- **Aucun contenu au journal** : seulement l'export, la partie et un code.

**Diagnostic — « reste en préparation puis échoue (le bot n'a pas répondu) ».**
Version réellement chargée (`hermes plugins list`, ≥ 1.24.0), espace disque du
dossier temporaire (l'archive y est construite en entier), joignabilité de
l'API Hindsight depuis le bot.

### Import du SOUL.md dans Pulse (trame `soul.export`)

À partir de la **1.31.0** (Pulse Chat docs/11 § 11, #809 § 3.6 et #992).
Capacité **facultative** : un Pulse qui ne l'envoie pas ne voit aucune
différence. Dans « Prompt & règles », une personne qui administre l'agent
importe le `SOUL.md` du bot, ou celui d'un **autre** profil Hermes de la même
organisation (la trame part alors vers le bot qui sert ce profil-là). Pulse
montre le diff et crée, à l'acceptation, une version de prompt **non active**.

```
hello        -> capabilities.features: ["soul_export"]   (si `import hermes_constants` réussit)
soul.export  <- {profile, requestId}                     (connexion vérifiée seulement, côté Pulse)
  -> POST /api/agent/soul-exports/<id>        {content}   ("" si SOUL.md absent ou vide)
  ou POST /api/agent/soul-exports/<id>/fail   {code: too_large|unreadable}
```

- Lu dans le `HERMES_HOME` du profil de la trame ; un profil que ce bot ne sert
  pas est ignoré.
- **64 Kio au plus en octets UTF-8, jamais tronqué.** Pulse antérieur à la route
  `/fail` (404) : un SOUL trop grand part tel quel (Pulse répond 413), un SOUL
  illisible (pas en UTF-8) ne reçoit rien de plus.
- Une seule réponse par demande ; 403 et 404 sont définitifs.
- **Aucun contenu au journal** : la demande, un code et le statut HTTP.

### Export des skills propres (trame `skills.export`)

À partir de la **1.32.0** (#992 de Pulse Chat). Capacité **facultative** : un
Pulse qui ne l'envoie pas ne voit aucune différence. Pulse importe les skills
PROPRES d'un agent Hermes source comme skills d'organisation (`import_hermes`),
en deux temps : un inventaire sans contenu, puis le contenu des seuls skills
choisis.

```
hello          -> capabilities.features: ["skills_export"]   (si `import hermes_constants` réussit)
skills.export  <- {profile, requestId, mode: inventory|content, names?, provenances?}
  -> POST /api/agent/skills-exports/<id>       inventaire {mode, provenanceKnown, total, skills: [{name, dir,
                                               description, provenance, disabled, status, markdownBytes, fileCount,
                                               totalBytes, digest, files: [{path, size, sha256}], excluded: [{path, reason}]}]}
                                               ou contenu {mode, skills: [{name, digest, markdown,
                                               files: [{path, contentBase64, sha256}]}], missing}
  ou POST /api/agent/skills-exports/<id>/fail  {code: busy|build_failed|too_large}
```

- **Parcours** : `$HERMES_HOME/skills/` du profil de la trame, chaque dossier qui
  contient un `SKILL.md` (6 niveaux au plus, dossiers cachés exclus). Un skill
  imbriqué reste distinct. Les liens symboliques ne sont **jamais** suivis.
- **Provenance** : `agent` seule par défaut ; `hub` et `bundled` (skills
  génériques d'Hermes) sur demande explicite, lus dans `skills/.hub/lock.json`
  et `skills/.bundled_manifest` (+ `.curator_suppressed`), par nom d'en-tête ou
  de dossier. **Échec fermé** : manifeste des skills livrés absent ou verrou du
  hub illisible ⇒ `provenanceKnown: false`, chaque skill `provenance_unknown`
  (`provenance: null`), rien n'est exportable.
- **En-tête** : `name: null` si le nom n'est pas conforme (`dir` le désigne),
  `description: null` si le `SKILL.md` est suspect : rien d'un `SKILL.md`
  suspect ne sort.
- **Limites** (registre de Pulse) : `SKILL.md` de 64 Kio, 20 fichiers annexes,
  5 Mio d'annexes. Un skill hors limite est `too_large` / `too_many_files` :
  signalé, **jamais tronqué**, et son contenu n'est jamais envoyé. Une réponse
  `content` porte 25 Mio de fichiers au plus (`too_large` au-delà : Pulse
  redemande par lots plus petits).
- **Filtre de secrets**, fichier par fichier, par motifs (utile, non
  exhaustif ; Pulse refiltre). Un fichier écarté est signalé par son chemin et
  un code, **jamais par un extrait** : `dotenv`, `credential_file`,
  `private_key`, `token`, `secret_assignment`, `binary_unscanned` (binaire
  autre qu'image ou PDF), `symlink`, `invalid_path`, `ignored` (`.git/`,
  `__pycache__/`…), `unreadable`. Un `SKILL.md` suspect écarte le skill entier
  (`secret_in_skill_md`).
- Autres statuts : `ok`, `no_frontmatter`, `name_invalid` (hors
  `^[a-z0-9-]{2,64}$`), `name_duplicate` (deux dossiers, même nom), `unreadable`.
- Un export à la fois (`busy`). Une seule réponse par demande ; 403 et 404 sont
  définitifs. **Aucun contenu ni nom de fichier au journal** : la demande, le
  mode, un compte et le statut HTTP.

### Navigateur des agents (fournisseur `pulse`, `pulse_browser_handoff`)

À partir de la **1.12.0**, le plugin enregistre un **fournisseur de
navigateur** Hermes nommé `pulse` (`ctx.register_browser_provider`, Hermes
**≥ v2026.9.24**). Les outils de navigation d'Hermes — `browser_exec`
(Browser Use) comme `browser_*` (agent-browser) — pilotent alors le Chromium
**hébergé par l'app** : celui qui porte le profil prêté par la personne qui
parle à l'agent, que les membres du canal voient en direct et dont un humain
peut prendre la main. Le plugin ne décide rien : il demande une session à
l'app et rend l'URL CDP à Hermes, qui pilote sans modification.

> ⚠️ **Réglage bot OBLIGATOIRE** — sans lui, RIEN n'appelle l'app et l'agent
> navigue en local, sans profil ni vue en direct. Hermes ne choisit **jamais**
> un fournisseur de plugin par auto-détection :
>
> ```yaml
> # ~/.hermes/config.yaml (de CHAQUE profil qui doit naviguer par Pulse)
> browser:
>   cloud_provider: pulse
> ```
>
> Prérequis : app Pulse Chat **≥ 0.37.0** (routes `/api/agent/browser/*`,
> relais `/ws/browser-cdp`, trame `browser.control`) avec le navigateur
> configuré (`BROWSER_RUNNER_URL`…), et un **secret d'agent**
> (`PULSE_CHAT_AGENT_TOKEN`) : l'app exige une session `verified` et refuse
> une identité auto-déclarée (`agent_credential_required`).

```
create_session(task_id)        # fil d'outil : canal lu dans HERMES_SESSION_CHAT_ID
    -> POST /api/agent/browser/sessions {channel}
    <- {sessionId, cdpUrl, profile}  ->  {session_name, bb_session_id: sessionId, cdp_url, features}
close_session(sessionId)       # fin de tour / concierge, SANS contexte de session
    -> DELETE /api/agent/browser/sessions/:id      (LIBÈRE : le Chromium reste ouvert)
pulse_browser_handoff(reason)  # outil, toolset "pulse_chat"
    -> POST /api/agent/browser/sessions/:id/handoff {reason}
    <- trame WS browser.control {controller: "agent"}  ->  {status: "done"}
    <- rien en 270 s                                   ->  {status: "pending"}
browser.control {controller: "agent", event, turnEnded, channelSlug}   # ≥ 1.14.0
    sans outil en attente, tour fini OU handoff en pending
        ->  message entrant « [Navigateur] … t'a rendu la main … »
```

Ce qui ne se devine pas :

- **Un refus de l'app ne se voit pas.** Si `create_session` lève, Hermes
  retombe **sans bruit** sur son Chromium local (`browser_tool_session.py`).
  Le `RuntimeError` porte le code de l'app (`browser_unavailable`,
  `browser_capacity`, `agent_credential_required`…) : devant « l'agent a
  navigué sans mon profil », lire les **journaux du bot** (« Cloud provider
  PulseBrowserProvider failed … »). Une URL privée ou de réseau local est
  aussi routée d'office en local par Hermes (`auto_local_for_private_urls`),
  sans passer par nous.
- **Après un 501 (`browser_unavailable`), plus aucun appel pendant 5 min** :
  `create_session` lève immédiatement, Hermes navigue en local comme avant.
  `is_available()` reste pourtant **vrai**, et c'est délibéré : en mode cloud,
  c'est le `check_fn` des outils `browser_*` — faux, Hermes les **retire** du
  schéma au lieu de naviguer en local, et l'agent perd la navigation entière.
  `is_available()` ne lit que la configuration (URL + jeton), jamais le réseau.
- **`close_session` libère, il ne ferme pas.** Hermes l'appelle à chaque fin
  de tour ; fermer ferait perdre les onglets d'un message à l'autre et couper
  la personne en train de se connecter. Le tour suivant reprend la session
  chaude si le demandeur est le même (l'app décide). 404 = déjà fermée = succès ;
  aucune exception ne remonte au concierge.
- **Le canal n'est pas un paramètre**, et une conversation d'une AUTRE
  plateforme (bot Telegram + Pulse) ne poste rien : `create_session` lève et
  Hermes navigue en local.
- **L'outil est synchrone** : HTTP bloquant puis attente d'un
  `concurrent.futures.Future` que la boucle du WebSocket résout à la trame
  `browser.control` — seul le retour à l'agent réveille, jamais la prise de
  main elle-même. 270 s au plus (sous les plafonds d'Hermes) ; `pending` dit au
  modèle de ne pas insister et de prévenir l'humain **par écrit**. Sans
  navigateur Pulse ouvert pour la tâche, l'outil répond « ouvre d'abord le
  navigateur ». Il n'apparaît que sur un bot réglé en `cloud_provider: pulse`,
  et le paragraphe « Browser » de `platform_hint` aussi — lu UNE fois, à
  l'enregistrement : changer le réglage demande un redémarrage de la passerelle.
- **Rendre la main RELANCE l'agent (≥ 1.14.0).** Passé les 270 s, l'outil a
  rendu `pending` et l'agent s'est arrêté ; un humain qui rend la main plus
  tard — ou qui l'avait prise alors que l'agent n'attendait rien et que son
  tour est fini — ne réveillait personne, et l'agent ne reprenait jamais. La
  trame porte désormais `event` (`released` · `auto_released` · `closed`),
  `turnEnded` et `channelSlug`/`channelName` : si aucun outil n'attend, que
  l'`event` est un rendu, et que le tour est fini **ou** qu'un handoff de
  cette session avait rendu `pending`, le plugin injecte un **message
  entrant** `[Navigateur] …` dans le canal (même chemin que la décision
  tardive d'une approbation). Un tour qui tourne encore n'est pas
  interrompu ; `closed` et une trame sans `event` (app antérieure) n'injectent
  rien — le comportement d'avant. **Déployer l'app ≥ 0.39.0 AVANT** : c'est
  elle qui envoie ces champs, et sans eux la consigne de `pending` (« un
  message te relancera aussi ») ne serait tenue que par l'humain. Une
  nouvelle ouverture de session oublie le `pending` du tour précédent (sinon un rendu en plein tour suivant
  l'interromprait).
- **Nom `pulse`, jamais `browser-use`** : Browser Use saute le fournisseur qui
  porte exactement ce nom.

### Plan de tâches de l'agent (hook `post_tool_call`)

À partir de la **1.13.0**, la liste d'étapes interne d'Hermes (`todo_list`,
alias `todo` avant v2026.9.7) apparaît dans le fil comme une carte « Plan de
tâches » : barre d'avancement, étape en cours, checklist au dépli.

- **Le texte n'en dit rien** : côté plateforme, Hermes n'envoie qu'une ligne
  `📋 Updating tasks planning 3 task(s)`. Le plugin enregistre un hook
  `post_tool_call` et lit le **résultat** de l'outil, qui porte toujours la
  liste complète (`{"todos": [...], "revision": n, …}`).
- **Filtré au premier test** sur `todo_list` / `todo` : tout autre outil ressort
  sans rien lire. Sessions **Pulse Chat seulement** (`HERMES_SESSION_PLATFORM ==
  pulse_chat`, plateforme vide comprise dans les refus), enfants de
  `delegate_task` ignorés. Le hook tourne sur un thread `hermes-hook-*` sous
  `copy_context()` : le contexte de session y est visible, le canal en vient.
- **Une carte par tour** : `hermesMessageId = todo:<turn_id>` (repli `task_id`,
  puis `session_id`) — l'app met la carte à jour tant que le tour dure. Les
  envois sont planifiés sur la boucle du WebSocket sans attendre et
  **sérialisés** (un plan ne doit jamais « reculer » parce que deux POST se sont
  doublés). Un plan vide sans carte ce tour-ci n'en crée pas.
- **Rien n'est décidé ici** : la phase (en cours / terminé), les bornes et le
  compteur sont dérivés par l'app. Un résultat illisible ne produit aucune
  carte et ne lève jamais dans Hermes. Face à une app antérieure au champ
  `todos`, le POST est refusé en 400 (une fois journalisé) : rien d'autre ne
  change.

### Réglages de l'agent (hooks `pre_tool_call` et `pre_llm_call`)

À partir de la **1.23.0** (Pulse Chat #432). Ton, consignes et outils retirés se
règlent dans Pulse Chat (`/settings` → Agents). Aucune version d'Hermes ne lit le
bloc `agentConfig` : jusqu'ici, ces réglages n'avaient **aucun effet** sur le bot.
Le plugin les applique par deux crochets d'Hermes (`agent_settings.py`) :

- **Outil retiré ⇒ appel refusé** (`pre_tool_call`, `{"action": "block"}` : l'outil
  ne s'exécute pas, le refus devient son résultat). Les clés réglables sont les
  capacités annoncées au `hello` : un **serveur MCP** retiré bloque tous ses
  outils (`mcp__<serveur>__…`), un **skill** retiré bloque sa lecture
  (`skill_view`), un nom d'outil exact est bloqué tel quel. Le refus vaut pour
  tous les tours du bot, sous-agents et tâches planifiées compris.
- **Note de réglages ⇒ contexte du tour** (`pre_llm_call`, `{"context": …}` : ajoutée
  au message de l'utilisateur, jamais au prompt système). Le TEXTE est écrit par
  l'app (`contextNote`, en-tête `[Réglages de l’agent : …]`) ; le plugin le pose
  une fois par session, puis de nouveau quand il change (Hermes rejoue le
  contexte aux tours suivants). Pas pour un sous-agent. Réglages tous retirés
  après une note ⇒ une ligne qui le dit, une fois.
- **Transport** : trame `agent.settings` `{profile, disabledTools, contextNote}`
  à la connexion et à chaque modification dans Pulse Chat (appliquée sans
  attendre le message suivant, même au milieu d'un tour), et `agentConfig` de
  chaque `message.created`. Chaque connexion repart d'un état vide.

Rien de réglé ⇒ rien ne change. Vérifié sur le vrai Hermes v2026.9.24 et v0.22.2
(découverte normale du plugin, dispatch d'Hermes) : refus d'un serveur MCP et
d'un skill retirés, note ajoutée au premier tour d'une session et pas au suivant.
Pulse Chat (avec #432) dit à l'écran quand le plugin d'un agent est trop ancien
pour appliquer ces réglages.

### Accès IA affecté dans Pulse (trame `agent.ai`)

À partir de la **1.27.0**. Affecter un compte IA à un agent dans Pulse Chat
n'autorise que la passerelle de Pulse (`/api/agent/ai-gateway/<profil>/v1`) : si
le `config.yaml` du bot appelle encore un autre fournisseur, l'affectation ne
sert à rien. Pulse envoie donc ce que le bot doit appeler, à chaque connexion et
à chaque changement d'affectation :

```json
{ "type": "agent.ai", "profile": "zephyr", "routing": {
  "primary":  { "model": "gpt-6.1-terra", "apiMode": "codex_responses", "path": "/api/agent/ai-gateway/zephyr/v1" },
  "fallback": { "model": "claude-sonnet-5-5", "apiMode": "anthropic_messages", "path": "/api/agent/ai-gateway/zephyr/fallback/v1" } } }
```

Aucun crochet de plugin ne change le modèle d'Hermes : le plugin écrit la
**couche gérée** d'Hermes (`$HERMES_MANAGED_DIR/config.yaml`, fusionnée feuille à
feuille par-dessus le `config.yaml` du bot), relue à chaque message. Hermes
≥ v2026.9.13 reconstruit l'agent au **message suivant, sans redémarrage** ; avant,
il faut redémarrer. Ce qui est écrit (`ai_routing.py`) :

```yaml
providers:
  pulse-ai:                       # fournisseur NOMMÉ : garde codex_responses
    base_url: <PULSE_CHAT_URL>/api/agent/ai-gateway/zephyr/v1
    api_mode: codex_responses
    key_env: PULSE_CHAT_AGENT_TOKEN
  pulse-ai-fallback:              # seulement avec un fallback
    base_url: <PULSE_CHAT_URL>/api/agent/ai-gateway/zephyr/fallback/v1
    api_mode: anthropic_messages  # Hermes retire le /v1 final et appelle …/fallback/v1/messages
    key_env: PULSE_CHAT_AGENT_TOKEN
model:
  provider: pulse-ai
  default: gpt-6.1-terra
  base_url: <même adresse>
  api_mode: codex_responses
  api_key: ""                     # neutralise un model.api_key du bot (sa propre clé)
fallback_providers: []            # ou [{provider: pulse-ai-fallback, model: …}]
```

- **Clé** : jamais dans la trame ni dans le fichier. C'est le secret d'agent
  `pca_…` (`PULSE_CHAT_AGENT_TOKEN`), lu par `key_env`. Sans lui, rien n'est
  écrit (la passerelle refuserait le jeton de service).
- **`routing: null`** : Pulse ne gère pas l'accès IA de ce bot ; le plugin
  retire ce qu'il avait posé et restaure ce qu'il avait remplacé — le bot revient
  à son propre `config.yaml`. Une reconnexion ne retire rien (Pulse renvoie la
  trame).
- **Où** : `HERMES_MANAGED_DIR` s'il est posé. Sinon, si `/etc/hermes` existe,
  rien n'est écrit (couche de l'exploitant, un journal le dit). Sinon
  `<HERMES_HOME>/pulse-managed`, et le plugin pose `HERMES_MANAGED_DIR` dans
  l'environnement du processus (à la première trame, puis à chaque chargement).
  Un `hermes` lancé à part (CLI) ne voit pas ce dossier sans la variable.
- **Fichier partagé** : seules `providers.pulse-ai`, `providers.pulse-ai-fallback`,
  `model` et `fallback_providers` sont touchées ; ce qui a été écrit et remplacé
  est retenu dans `.pulse-chat-ai.json` à côté. Une clé modifiée par un tiers
  depuis n'est pas restaurée. Les **commentaires** d'un fichier de l'exploitant
  sont perdus à la première écriture. Écriture atomique, rien réécrit si rien ne
  change ; dossier non inscriptible ⇒ avertissement, rien d'autre.
- **Un seul profil** : la couche gérée vaut pour tout le processus. Un bot qui
  sert plusieurs profils Pulse (`PULSE_CHAT_PROFILE=a,b`) n'écrit rien.
- **YAML** (1.27.1) : lu et écrit par `hermes_yaml`, l'interface YAML d'Hermes.
  Les Hermes supportés n'embarquent pas PyYAML : en 1.27.0, `import yaml`
  échouait dans leur environnement et l'accès IA n'était **jamais appliqué**
  (`hermes doctor` ne le voit pas). PyYAML ne sert qu'hors Hermes ; sans aucun
  des deux, un avertissement, rien d'écrit. `tests_hermes/` vérifie la trame
  contre un vrai Hermes.
- **Trame inconnue** (`apiMode` hors `chat_completions` / `codex_responses` /
  `anthropic_messages`, chemin qui ne commence pas par `/` ou ne finit pas par
  `/v1`) : ignorée, un journal le dit.

Recette sur un vrai bot : affecter un compte dans Pulse, envoyer un message sans
redémarrer ⇒ l'appel arrive à la passerelle (carte « Dernière réponse du
modèle » à ok) ; `hermes fallback check --live --json` (avec
`HERMES_MANAGED_DIR` posé) vérifie la chaîne.

### Jeton de tour (`x-pulse-turn-context`)

À partir de la **1.29.0**. L'app signe, pour chaque tour qu'elle ouvre chez
l'agent, un jeton opaque `turnContext` à la racine de `message.created` (rejeu
compris) et des décisions remises (`gate.reply` sans attente active). Le plugin
ne le lit pas : il le garde dans une `ContextVar` **du tour** (jamais une
variable de processus) et le renvoie tel quel dans l'en-tête
`x-pulse-turn-context` :

- de ses appels HTTP vers l'app pendant ce tour ;
- des appels d'inférence d'Hermes vers la **passerelle IA de Pulse**
  (`<PULSE_CHAT_URL>/api/agent/ai-gateway/…`, primaire et `…/fallback/v1`), par
  le middleware `llm_request` d'Hermes (`register_middleware`), appelé dans le
  fil de la boucle de conversation à chaque tentative, pour les trois
  `api_mode`. **Jamais vers un autre fournisseur.** La passerelle en déduit
  l'exécution de routine du tour, donc le modèle et l'effort choisis pour elle.

Un message mis en file derrière un tour en cours ne garde pas le jeton de ce
tour : l'adaptateur repose celui de l'événement dans `on_processing_start`.
Sans jeton (app antérieure, tour relancé par le navigateur), sans
`register_middleware` (Hermes ancien, un journal le dit) ou pour les appels
auxiliaires d'Hermes (compression, titres : ils ne passent pas par ce
middleware), aucun en-tête : la passerelle sert le modèle de l'affectation,
comme avant. Les sous-agents (`delegate_task`) tournent sous un contexte copié
du tour et portent donc son jeton.

### Battement de vie du pilotage (Pulse Pilotage, CDC §7.5)

À partir de la **1.19.0**. Une carte lancée depuis **Pulse Pilotage** est une
exécution sous **bail** : sans signe de vie, l'app la suspend et alerte le
responsable du mandat (« pause et escalade, pas répétition aveugle »). Le
plugin bat **toutes les 20 s**, tant que le processus vit, pour **toutes** les
exécutions que ses profils détiennent — il ne sait pas quelle carte est
pilotée, et n'a pas à le savoir :

```
POST /api/agent/pilotage/heartbeat   {all: true, tokens: {<taskId>: <leaseToken>}}
  -> 200 {leases: [{taskId, leaseToken, leaseExpiresAt, …}], refused: [{taskId, why}], heartbeatSeconds: 20}
```

- Le premier battement (sans jeton) **rejoint** le bail vivant et apprend son
  jeton ; les suivants le présentent. Un bail qui bat vaut **90 s** : un
  processus tué arrête de battre, l'app suspend la carte et alerte, sans rien
  relancer.
- Un refus (`stale_token`, `superseded`, `not_running`, `other_holder`,
  `not_found`) n'arrête que **sa** carte : elle est oubliée et journalisée,
  jamais rejouée. Un battement en retard n'est plus refusé (app ≥ 0.67.0 : le
  bail détecte, il ne punit pas).
- **Facultatif** depuis l'app 0.67.0 : l'app juge elle-même la vivacité d'une
  exécution (connexion WebSocket + progression de l'agent) ; le battement ne
  fait que raccourcir le constat d'un worker mort. Sans exécution détenue, le
  plugin ne bat qu'**une fois par minute**.
- **Secret d'agent requis** (`pca_…`) : l'app refuse le battement d'une session
  `declared` (403 `agent_credential_required`) ; la boucle s'arrête alors, une
  fois, sans rejouer.
- Rien ne part avant le `hello.ack` (identité d'agent requise) ; une coupure
  du WebSocket n'arrête pas la boucle (ce n'est pas une mort du worker).
- **App antérieure** (route absente ⇒ 404) : la boucle s'arrête pour de bon,
  sans bruit, et le plugin fonctionne exactement comme avant. Les cartes du
  plan de travail ordinaire (sans pilotage) ne sont pas concernées.

### Router un envoi vers un canal Pulse Chat

Le plugin déclare son propre parseur de cible
(`parse_target_ref_fn`, Hermes ≥ **v2026.8.13**) : `pulse_chat:<slug>` est
résolu tel quel, sans thread.

C'est ce qui **remplace le patch** qui réécrivait
`/opt/hermes/tools/send_message_tool.py` à l'installation. Hermes résout une
cible en trois temps — parseur du plugin, règles génériques, annuaire de
canaux — et un slug Pulse Chat (`general`, `rt-1a2b3c4d`) n'est ni numérique
ni une syntaxe native connue : il tombait dans l'annuaire, qui ne contient
aucune entrée Pulse Chat, et l'envoi échouait sur un « Could not resolve »
alors que le canal existe. La règle de routage vit désormais chez le plugin
qui possède la syntaxe, au lieu d'une copie modifiée du cœur d'Hermes qu'il
faut réappliquer à chaque version.

Le slug **n'est pas validé** ici : l'app est la seule autorité sur l'existence
d'un canal et sur le droit d'y écrire (404). Un motif de slug codé dans le
plugin serait une seconde règle à tenir d'accord avec l'app.

**Hermes plus ancien** : le kwarg est inconnu de `PlatformEntry` et
`register_platform` le fait remonter en `TypeError`. Le plugin **réessaie sans
lui** et journalise un avertissement — sans ce repli, le bot ne perdrait pas
le routage, il perdrait l'enregistrement de la plateforme entière. Dans ce
mode dégradé, un `send_message` / une livraison de cron `deliver=` vers
`pulse_chat:<slug>` échoue ; **les réponses dans le canal ne sont pas
affectées** (elles passent par le WebSocket et `POST /api/agent/messages`).

> ⚠️ Depuis **v2026.9.7**, Hermes n'expose plus `send_message` comme outil
> appelable par le modèle (`toolsets.py` : « there is deliberately no
> agent-callable send_message tool »). Le parseur sert donc les chemins **sans
> modèle dans la boucle** : cron `deliver=`, CLI, `react`/`unreact`.
> Réexposer la capacité au modèle est une décision séparée, à prendre côté
> plugin.

## Installation (machine du bot)

```bash
# 1. Déposer le plugin
mkdir -p ~/.hermes/plugins
cp -r hermes-plugin/pulse-chat ~/.hermes/plugins/pulse-chat

# 2. Dépendance Python (WebSocket client)
pip install websockets

# 3. Activer le plugin
hermes plugins enable pulse-chat
```

### Variables d'environnement

| Variable | Requise | Description |
|---|---|---|
| `PULSE_CHAT_URL` | oui | URL de base de l'app (ex. `https://chat.pulsemyit.fr`) |
| `PULSE_CHAT_TOKEN` | oui | Token de service (WS + API), secret |
| `PULSE_CHAT_PROFILE` | non | Profil(s) Hermes servis par ce bot, séparés par des virgules (défaut `default`) — routage par `Channel.hermesProfile` |
| `PULSE_CHAT_AGENT_NAME` | non | Nom d'affichage envoyé dans la frame hello (défaut : nom du premier profil) |
| `PULSE_CHAT_CHANNELS` | non | Slugs autorisés séparés par des virgules (vide = tous) |
| `PULSE_CHAT_ALLOW_ALL_USERS` | non | Mettre `true` : l'accès est déjà filtré côté app via `ChannelMember` (ne pas dupliquer la règle) |
| `PULSE_CHAT_MEDIA_HOSTS` | non | Hôtes supplémentaires d'où les images peuvent être téléchargées, séparés par des virgules. Défaut : l'hôte de `PULSE_CHAT_URL` seul. **À poser** si le bot joint l'app par une adresse interne (`http://pulse-chat:3000`) alors que les liens de pièces jointes portent le domaine public (`AUTH_BASE_URL`, ex. `chat.pulsemyit.fr`) |
| `PULSE_CHAT_ALLOW_INSECURE` | non | `1` pour accepter `http`/`ws` en clair vers un hôte **public**. Sans lui, le clair n'est accepté que vers un hôte local (loopback, IP privée, nom de service Docker sans point, `.local`/`.internal`/`.lan`/`.test`/`.localhost`) |
| `PULSE_CHAT_VAULT_READ_ROOTS` | non | Dossiers où `pulse_vault_read` peut déposer un fichier lu au coffre, séparés par `:` (défaut `/opt/data/workspace:/opt/data/cache/scratch`, 1.21.0). Le premier reçoit `inbox/` quand l'agent ne donne pas de `local_path` |
| `PULSE_KNOWLEDGE_URL` | non | URL du service local de connaissance d'un bot de la Bot Factory (ex. `http://knowledge:8787`). Avec `PULSE_KNOWLEDGE_TOKEN`, enregistre les outils `pulse_knowledge_*` (1.20.0) ; absente, aucun outil |
| `PULSE_KNOWLEDGE_TOKEN` | non | Jeton du service local (64 hex générés à l'installation), envoyé en `Authorization: Bearer` au service seulement — jamais à Pulse |

**Garde-fous réseau (1.15.2).** Toute requête du plugin passe par un ouvreur
HTTP(S) seul (`netguard.py`) : ni `file://` ni `ftp://`, aucune redirection
hors de l'origine demandée (urllib recopierait sinon `Authorization` vers le
nouvel hôte), clair refusé vers un hôte public — la connexion WebSocket échoue
alors avec `insecure_transport`, sans rejeu. Les médias ne sont suivis que vers
l'hôte de l'app (ou `PULSE_CHAT_MEDIA_HOSTS`), et les journaux n'impriment
jamais la query d'une URL (la signature d'un lien de téléchargement y vit).
`pulse_vault_write` refuse de déposer un fichier de secrets évident (`.env*`,
`auth.json`, `.netrc`, `~/.ssh`, `~/.aws`, `/proc`…) : le coffre est
téléchargeable par tous les membres du canal. `pulse_vault_read` n'écrit que
sous ses racines (`PULSE_CHAT_VAULT_READ_ROOTS`), sans `..` ni lien
symbolique, et n'écrase rien sans `overwrite: true`.

### `~/.hermes/config.yaml`

```yaml
display:
  tool_progress: all        # l'activité outils est une fonctionnalité du produit

gateway:
  platforms:
    pulse_chat:
      enabled: true

plugins:
  enabled:
    - pulse-chat

browser:
  cloud_provider: pulse     # OBLIGATOIRE pour le navigateur des agents (≥ 1.12.0)
```

Pour que l'agent **parle** (notes vocales), ajouter au même fichier :

```yaml
voice:
  auto_tts: true            # répondre en audio à un message AUDIO entrant
                            # (jamais à un message texte : le déclencheur Hermes
                            #  est le type VOICE du message reçu)
tts:
  provider: mistral         # Voxtral TTS — clé MISTRAL_API_KEY
  mistral:
    model: voxtral-mini-tts-2603
    # voice_id: 5a271406-039d-46fe-835b-fbbb00eaf08d   # fr_marie_neutral (défaut)
    # ⚠️ une voix `en_*` prononce le français avec un accent anglophone :
    #    le catalogue compte 6 voix `fr_fr` (« Marie »), 24 voix anglaises.
stt:
  provider: mistral         # Voxtral Transcribe — même clé
  language: fr
```

**Hermes ≥ v0.22.5 : plugin ≥ 1.22.1 obligatoire.** Hermes y a renommé
`tools.skills_tool._find_all_skills` en `find_all_skills`, sans alias : les
plugins antérieurs l'importaient en dur, et la fiche de capacités du profil
(skills, MCP, modèle) partait vide (`capabilities: null`, `recolte des
capacites impossible` dans le journal du bot). Le Gateway, lui, reste vivant.

**Hermes construit depuis `main` après octobre 2026 (admission native) : plugin
≥ 1.19.2 obligatoire.** L'admission native refuse tout `MessageEvent.metadata`
hors WhatsApp (`Native admission refused: invalid_params (metadata)` dans le
journal du bot), et les plugins antérieurs y posaient `agentConfig` à chaque
message : **tous** les messages étaient refusés, sans rien d'affiché dans
Pulse Chat (l'avis de refus partait en activité d'outil masquée). Les `v0.22.x`
ne sont pas concernées.

**Hermes ≥ v2026.9.24 : plugin ≥ 1.15.1 obligatoire.** Depuis cette version,
Hermes applique `voice.auto_tts: true` à **tout** message, tapé compris : chaque
réponse écrite partait doublée d'une note vocale (postée juste avant le texte,
sans légende). Le plugin 1.15.1 borne l'auto-TTS aux tours `voice` — c'est-à-dire
à l'appel — via `_should_auto_tts_for_chat`. Ne pas passer `auto_tts` à `false`
à la place : c'est ce réglage qui donne sa voix à l'agent pendant un appel.

Le toolset `tts` doit être actif pour que l'agent puisse aussi parler de sa
propre initiative (`text_to_speech`) ; l'auto-TTS, lui, n'en dépend pas.
Le SDK `mistralai==2.4.8` est installé à la demande par Hermes : dans un
conteneur, le figer dans l'image (sinon réinstallé à chaque reconstruction).

Puis redémarrer : `hermes gateway restart`.
Debug de la découverte plugin : `HERMES_PLUGINS_DEBUG=1`.

## Déploiement dans le conteneur du bot (spec §9)

Le plugin est déployé **dans le conteneur du bot Hermes** :

1. copier le dossier vers `~/.hermes/plugins/pulse-chat/` dans l'image ou via
   un volume monté ;
2. installer la dépendance : `pip install websockets` ;
3. fournir `PULSE_CHAT_URL` / `PULSE_CHAT_TOKEN` (+ options) dans l'env du
   conteneur — `PULSE_CHAT_TOKEN` doit correspondre au
   `NUXT_HERMES_SERVICE_TOKEN` de l'app ;
4. activer sur le bon profil : `hermes -p <profil> plugins enable pulse-chat` ;
5. redémarrer le gateway.

**Multi-bots** : un conteneur Hermes par bot, chacun avec son
`PULSE_CHAT_PROFILE` (ex. `client-a`) et son `PULSE_CHAT_AGENT_NAME`. L'app
route chaque canal vers le bot de son `hermesProfile` ; les messages d'un
profil sans bot connecté restent en file et sont rejoués au retour de CE bot.
Un plugin ancien (sans frame hello) est enregistré sur `default` après un
délai de grâce (`HERMES_HELLO_GRACE_MS` côté app, 5 s par défaut).

## Tests

Sans hermes installé (la classification est un module pur) :

```bash
python3 -m pytest hermes-plugin/ -q   # pip install pytest websockets pyyaml
```
