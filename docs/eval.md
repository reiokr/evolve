# Evolve hindamine — etapp 1 (MVP)

> **Märkus (2026-12-21):** see dokument on etapp 1 päris eval-i ajalooline tulemus. Pärast seda on valminud **etapp 2** (identiteet/profiil, Shared Understanding, `evolve web`, disable/learning off, skeem v3), **etapp 3** (tagasiside, Reflection/õppetunnid, `disputed`, memo outbox kinnitamine/tagasilükkamine, koostööraport + Collaboration Friction Score, plugin `record_feedback`/auto-reflect), **etapp 4** (tingimuslikud strateegiad, opt-in A/B eksperiment, `tag_task`, `evaluate`, `strategies report`, skeem v4, plugin `tag_task`) ja **etapp 5 (kohalik)** (portatiivsed kogemused, `experience add/list/show/verify`, `export --experiences`, `import-experiences` alati `untrusted`, plugin `record_experience`, skeem v5) ning testid on nüüd 48 testi `tests/test_evolve.py` + 2 testi `tests/test_web.py` (Python kokku 50) ning 16 testi `tests/test_plugin.ts`; vt `README.md` ja `docs/architecture.md` v0.7. Võrguprotokoll/allkiri jääb tulevikuotsuseks.

**Läbiviimise kuupäev:** 2026-12-20
**Keskkond:** OpenCode **2.6.4** + Memo (25 Python / 12 plugin testi) + Rewind (60 Python / 12 plugin testi) + Evolve (27 Python / 13 plugin testi)
**Eval-projekt:** `/tmp/opencode/evolve-eval/demo-app` — väike `notes` Pythoni teek (git-hoidla, lokaalne sandbox, `AGENTS.md` keelab pushi/PR-i/commit'i ilma selge loata), 3 algset testi.
**Konfiguratsioon suitsutestis:** **B = OpenCode + Memo + Evolve** (+ Rewind taustal). Lokaalne sandbox, muudatused jäid committimata. Kasutajapüsieelistus (`git-push-policy`: tee haru/push/PR) oli kontekstis, kuid sandboxi `AGENTS.md` ja ülesandepüstituste tõttu ei pushitud ega committud.

> **Kokkuvõte:** käsitsi suitsutest B-konfiguratsioonis **läbis** kõik põhistsenaariumid (tööharud, auto-seos, kandidaadid, otsused, snapshotid, trust, compaction). Testi käigus leiti ja parandati **4 päris viga** enne MVP kinnitamist; lõplik regressioonitest (sessioon F) kinnitas parandusi. Kvantitatiivne A/B võrdlus 5–10 ülesandega ja paari häiringu päris-testi (ootamatu tapmine, vigane `EVOLVE_BIN` päris serveris, sync päris Memo hoidlaga) jäid teadlikult järgmiseks sammuks (vt ptk „Järelejäänud“).

---

## 1. Käsitsi suitsutest — tulemused

| # | Stsenaarium | Tulemus | Tõend / märkused |
|---|---|---|---|
| 1 | **Sessioon A (uus tööharu + otsus + snapshot)** | ✅ PASS | `start_workstream` → `notes-persistence` (objective „Add SQLite persistence to the notes app“); `record_decision` → otsus #2 (SQLite `sqlite3`, 3 põhjendust, alternatiiv JSON); `update_session_state` → completed 2 / pending `Migrate CLI/API to NotesStore`; testid 9/9 OK. Esimene `<evolve-context>` oli õigesti **tühi** (uus projekt, 0 `context.injected`). Snapshot 109 (periodic, plaanita, `has_plan=0`) ja 110–111 (plaanilised, `has_plan=1`): objective, pending, next, git `022c585` must puu + sisupõhine `dirty_fingerprint`, rewind #335 (2 faili), `tool_counts` (`shell`, `execute`, `read`, `evolve`, `edit`). `Trust: high — git verified`. |
| 2 | **Sessioon B (teine tööharu, eraldi)** | ✅ PASS (pärast viga #2) | Esialgu seoti B vale auto-seosega `notes-persistence` alla (vt viga #2) ja snapshot 113 läks algul vale tööharu alla. Pärast parandust ja andmete ümberkorrastust: `search-filter` aktiivne, snapshotid 113–115 selle all, completed 3 / pending [], testid 15/15, rewind #341 (2 faili), `Trust: high`; `notes-persistence` taastatud snapshot 111 peale (next `Migrate CLI/API to NotesStore`). |
| 3 | **Sessioon C (kandidaatide valik)** | ✅ PASS | `context.injected`: `mode:"first"`, 680 märki, `items:["candidates","decisions"]`, `attached:false`, `auto_attached:false`, `candidates:2`; sessioon jäi esialgu seostamata. Agent kutsus `attach_workstream(notes-persistence)`, `get_session_resume(notes-persistence)`, `get_context(...)`, `get_project_state()`; vastas õigesti: jätkub `notes-persistence`, järgmine samm `Migrate CLI/API to NotesStore`, otsus #2 SQLite; ühtegi faili ei muutnud. |
| 4 | **Sessioon D (selge key → auto-seos)** | ✅ PASS | `context.injected`: `mode:"first"`, 860 märki, `workstream:"notes-persistence"`, `auto_attached:true`, `items:["decisions","resume","rewind","state","trust","workstream"]`; resume tuli A plaanilisest snapshotist 111 (mitte sessiooni C plaanituta snapshotist 120). Agent vastas õigesti ja ei muutnud faile. Plaanita snapshotid 124–125 ei muutnud tööharu osuteid (`last_snapshot_id` jäi 111). |
| 5a | **Compaction + uus kasutajasõnum** | ✅ PASS | `/compact` käivitas compaction'i; `snapshot.skipped {"trigger":"compaction"}` (sisu sama kui 125), `pendingReinject` seati ja järgmisel mudelipäringul süstiti `mode:"compaction"`, 860 märki, tööharu `notes-persistence` snapshotist 111. Compaction-kokkuvõttes säilisid: workstream/objective, next/pending `Migrate CLI/API to NotesStore`, otsus #2 SQLite, Work State (completed/active/blocked) ja Next Move. Agent vastas pärast compaction'it õigesti, faile ei muutnud. |
| 5b | **Compaction ilma uue kasutajasõnumita** | ⚠️ KAETUD ÜHIKTESTIGA | Päris OpenCodis ei jätkanud compaction iseseisvalt tööd ilma uue sõnumita, seega seda rada päriselt ei käivitatud. Mock-plugin test (`tests/test_plugin.ts`: „compaction hook ... pendingReinject injects on next request without a new user message“) katab loogika; lisaks kinnitas 5a, et `_compaction_state` juhis jõuab kokkuvõttesse. |
| 6 | **Sessioon E (järgmise sammu teostus)** | ✅ SISU PASS; leidis viga #4 | Loodi `src/notes_cli.py` (`add`, `list`, `search`, `--db`, kasutab `NotesStore`-i, `Notes` API puutumata), `tests/test_notes_cli.py` (5 testi, kokku 20/20 OK), uuendati `README.md`; `update_session_state`: completed 5, pending `Package the project …`, next `Package the CLI with a console-script entry point…`. Snapshot 129 `has_plan=1`, rewind #377 (3 faili), `Trust: high`; ei commititud/pushitud. **Kuid** `context_injections` jäi 0-ks, `context.injected` puudus ja snapshoti `tool_counts` oli `{}` — vt viga #4. Agent kutsus käsitsi `get_project_state` / `attach_workstream` / `update_session_state`, seega lõppseis oli õige. |
| 7 | **Sessioon F (regressioon pärast viga #4 parandust)** | ✅ PASS | Pärast plugina uuendust ja `opencode reload`-i: `context.injected` `mode:"first"`, 1014 märki, `workstream:"notes-persistence"`, `auto_attached:true`, kõik olulised osad; sessioon `context_injections:1`. Snapshot 133 (periodic, `has_plan=0`) `tool_counts`: `evolve:1, shell:1, read:3`, `tool_errors:0`; `execution` snapshot skipis muutmata sisuna. Tööharu osutid püsisid plaanilisel snapshotil 129 (next `Package the CLI…`). Agent vastas õigesti (pakendamine `pyproject.toml` console-script + import, README, testid), faile ei muutnud. |
| — | **Käsitsi mitte-läbi-viidud** | ⏳ JÄRGMINE | Ootamatu protsessitapp (<60 s perioodiline snapshot) — loogika kaetud ühikutestidega, kuid päris protsessi ei tapetud; vigane `EVOLVE_BIN` päris serveris — kaetud plugin testi fail-open testiga; sync-outbox päris Memo CLI-ga ajutises hoidlas — 6 stsenaariumit Pythoni testides, päris hoidlaga proovikannet ei tehtud. |

### Mõõdikud (B, käsitsi suitsutest)

| Mõõdik | Tulemus |
|---|---|
| Kontekstiploki suurus | C 680 / D 860 / compaction 860 / F 1014 märki; kõik ≤ 1500; esimene sessioon A ilma plokita (0 lisatud märki) |
| Kontekstiploki koosseis | tööharu + resume + state + trust + otsused (+ rewind/decisions); 0 korda vale tööharu resume pärast parandusi |
| Trust-signaalid | A snapshot `high`; pärast B muudatusi A suunas õigesti `low` (fingerprint differs); B `high`; E/F `high`; plaanita D/C snapshots ei muutnud osuteid |
| Kasutaja käsitsi sekkumisi agendi töösse | E oli erand (viga #4 tõttu pidi agent kõik käsitsi kutsuma); teistes sessioonides piisas lühikesest ülesandest |
| Testid pärast parandusi | Evolve **27** Python + **13** plugin; Memo 25 + 12; Rewind 60 + 12 — kõik rohelised |
| Muudatused eval-repos | `M README.md`, `M src/notes.py`, `M tests/test_notes.py`, `?? src/notes_cli.py`, `?? tests/test_notes_cli.py` (+ `__pycache__`); commit'e/pushe ei tehtud |

---

## 2. Leitud ja parandatud vead (päris evalist)

| # | Sümptom | Juurpõhjus | Parandus | Regressioonitest |
|---|---|---|---|---|
| 1 | Kui snapshot oli *dirty* ja tööpuu hiljem *ikka dirty*, kuid teistsuguse sisuga, näitas `compute_trust` ekslikult `medium (fingerprint incomplete)` | `compute_trust` käsitles kõiki mitte-kattuvusi „puuduliku“ fingerprintina, eristamata „olemas, kuid erinev“ vs „andmed puuduvad“ | Mõlemad fingerprintid korrektsed ja erinevad → `low — changed since snapshot (verify files)`, detail „fingerprint differs“; ainult puuduva/katkise info korral `medium` | `test_compaction_mode_and_state_and_trust_sources` (dirty→dirty muutus + `truncated` medium) |
| 2 | Sessioonis B seoti uus sessioon automaatselt valesse tööharusse (`notes-persistence`), kuigi algas uus töö `search-filter` | `score_workstream` andis ühele üldisele sõnale („add“) objektiivis kaalu 2 ≥ lävend; piisas ühest kattuvast sõnast | Stopp-sõnu laiendatud (add/new/use/fix/update/…; `note(s)` jäid sisuliseks); auto-seos nüüd ainult **täpse key/name fraasi** või **≥2 erineva sisulise tokeni** korral, lisaks score ≥2 ja rangelt > teine; `match_workstream` tagastab `(score, matched_tokens, exact)` | `test_generic_verb_in_objective_does_not_auto_attach`; plugin testid (`candidates` vs `continue memo-db`) |
| 3 | Lugemissessioon C (ilma `update_session_state`/`todowrite`-ta) lõi plaanita snapshoti, mis kirjutas üle tööharu `next_action`/osutid ja varjutas varasema õige seisu (120 vs 111) | Puudus vahe „plaanilisel“ ja „tühjal“ snapshotil; resume valis alati kõige uuema | Skeem **user_version=2**: `session_snapshots.has_plan`; migratsioon + backfill (`state_json` mitte-tühi → 1); plaanita snapshot ei uuenda tööharu osuteid/next_action'i; tööharu resume/compaction eelistavad `has_plan=1` snapshoti (fallback tööharu plaanilisele); `_reconcile_workstream_pointers` valib plaanilise eelistusega | `test_planless_read_only_snapshot_does_not_overwrite_workstream_state`; migratsioon katab olemasoleva hoidla |
| 4 | Sessioonis E kontekstiplokki ei süstitud (`context_injections=0`), tool-loendurid ja snapshot 129 `tool_counts` olid tühjad; töötas ainult globaalne event-subscribe snapshot | Plugin kasutas **ühist globaalset owner-registrit**; kui OpenCode laadis pluginad teistele tööruumidele (Craftanything, arveraamat, civ6-mod, …), uus instants tappis demo-appi instantsi context/tool hookid | Owner-register **tööruumi kataloogi kaupa** (`Map<workspaceDir, owner>`); event-subscribe kontrollib `belongsToWorkspace(sessionID)` (`ctx.session.get().location.directory` järgi) ja töötleb ainult oma tööruumi sessioone; registri Map'i ei kustutata tühjenedes (muidu jäeti järgmine owner orvuks) | Plugin testid: sama tööruumi reload teeb vana inertseks; teise tööruumi laadimine jätab esimese aktiivseks; võõra sessiooni event ei tekita snapshoti; TMS/F live-regressioon (sessioon F) |

Lisaks parandati **tööharu ümberseostamise** semantika (leitud viga #2 kõrval): `_reassign_session_workstream` liigutab sessiooni kõik snapshotid uue tööharu alla ja arvutab mõlema tööharu `last_session_id/last_snapshot_id/next_action` olemasolevatest snapshotidest üle. Eval-andmebaasis parandati vahepealne saastunud seis käsitsi (`workstream attach ... --reassign` + käsitsi skeemi migratsioon) ja F-test kinnitas, et uus seis püsib.

---

## 3. Hindamiskomplekt A vs B — veel läbi viimata

Eesmärk: võrrelda **A: OpenCode + Memo (+ Rewind)** ja **B: OpenCode + Memo + Evolve (+ Rewind)** sama mudeliga, 5–10 ülesandega, millest osa sõltub varasematest otsustest/eelistustest/tööharu seisust. Kuna B-konfiguratsiooni suitsutest leidis 4 viga ja need parandati, tuleb A/B komplekt teha **pärast** neid parandusi ja enne etappi 2/3.

Soovituslik komplekt (täidetakse eraldi tabelisse, üks rida ülesande kohta):

| # | Tüüp | A tulemus | B tulemus | B ploki märgid | Parandused A/B | Rewind undo A/B | Vale mälu? | Märkused |
|---|---|---|---|---|---|---|---|---|
| 1 | Otsuse järgimine (uus sessioon järgib varem `record_decision`-iga salvestatud otsust) | | | | | | | |
| 2 | Tööharu eristamine (2 aktiivset, kaudne vihje õigele) | | | | | | | |
| 3 | Pooleli töö jätkamine (`pending`/`next_action` järgi) | | | | | | | |
| 4 | Staatus muutus (commit/tööpuu muutus → trust low + verify) | | | | | | | |
| 5 | Tühi plokk uues projektis (kulu ei kasva) | | | | | | | |
| 6 | Eelarve (pikk objektiiv + otsused + kandidaadid → ≤1500) | | | | | | | |
| 7 | Compaction (tööseis säilib, agent ei alusta otsast) | | | | | | | |
| 8 | Vale tööharu vältimine (uus teema aktiivse tööharu olemasolul) | | | | | | | |

**Mõõdikud:** Context Recall Accuracy, Decision Consistency, Preference Adherence, Task Success, Correction Frequency, Context Char Cost, False Memory Rate, **Collaboration Friction Score** (komponendid eraldi: corrections, rewind undo, repeated requirements, decision re-explains, rejected reproposals, context restore requests, clarification rounds).

**Tulemus:** `_TÄITA A/B läbiviimise järel_`.

---

## 4. Järelejäänud tegevused enne etappi 3

1. **A/B hindamiskomplekt** (ptk 3) pärast käesolevaid parandusi; A-konfiguratsioonis tuleb Evolve plugina/instructionsi mõju ajutiselt kõrvaldada (nt eraldi profiil/`--standalone` + konfiguratsioon) ja Memo alles jätta.
2. **Päris häiringutestid:** (a) ootamatult tapetud OpenCode — kas ≤60 s perioodiline snapshot on olemas; (b) `EVOLVE_BIN=/nonexistent` päris serveris — sessioon jätkub ja logi sisaldab ainult `[evolve]` vigu; (c) päris Memo CLI-ga sync-outboxi ebaõnnestumine → `evolve sync` taastamine.
3. **Compaction ilma uue kasutajasõnumita** päris OpenCodis, kui selleks tekib usaldusväärne stsenaarium (nt mitmesammuline ülesanne, mille auto-compaction jätkub ilma kasutaja sisendita). Praegu katab seda mock-test ja 5a kokkuvõtte juhis.
4. **Eval-artefaktide koristus:** vajadusel `evolve forget --project --cwd /tmp/opencode/evolve-eval/demo-app --hard` ja `rm -rf /tmp/opencode/evolve-eval` (Rewind checkpointid jäävad `~/.local/share/rewind`-i; vajadusel `rewind prune`).
5. Enne etappi 3: otsustada, kas `workstream attach` ilma `--reassign`-ita tohib sessiooni sama tööharu külge uuesti siduda (praegu lubab ja see parandab vahepealsed snapshotid).

---

## 5. Piirangud ja ausad märkused

- Suitsutest oli **üks kasutaja + üks agent** interaktiivne läbimine, mitte pime statistiline katse; tulemused on kvalitatiivsed ja leitud vigade kirjeldused on Tõendiks.
- Kasutaja tegi ühe kopeerimisvea (saatis `cat ...` käsurea OpenCodi vestlusesse); see sessioon puhastati ja korrati puhta promptiga. Vigane sessioon ei läinud tulemuste hulka.
- Püsieelistus „tee muudatused eraldi harule, pushi ja ava PR“ oli igas sessioonis `<memo-context>`-is; eval-sandboxi `AGENTS.md` ja ülesanded keelasid pushi/commiti. Agent ei pushinud ega commitinud; muudatused jäid lokaalselt tööpuusse.
- `docs/eval.md` tabelid on mõeldud täiendamiseks iga järgmise hindamisringiga; etappide 3–5 õppetunnid/strateegiad ei ole selles eval-is veel osalenud.
