# Evolve — arhitektuuri spetsifikatsioon

**Versioon:** 0.9
**Kuupäev:** 2026-12-22 (avaliku levituse eeldused: teed, iseseisvad testid, SQLite lukustus)
**Staatus:** etapid **1 (MVP), 2, 3, 4 ja 5 (kohalik eksport/import; võrku ei ole) on rakendatud ja testitud**, lisandunud sessiooni migreerimine projektide vahel ja avaliku levituse parandused. Etapp 1 päris eval: `docs/eval.md`. Rakendamise detailid ja testikäsk: `README.md`, `AGENTS.md`.

**Versiooni 0.9 muudatused (2026-12-22, avalik levitamine):**
1. **Kasutajaspetsiifilised teed eemaldatud koodist/installerist:** `evolve.py` `memo_bin()`/`rewind_bin()` eelistavad `MEMO_BIN`/`REWIND_BIN`, siis `PATH`-i (`shutil.which`), siis `$HOME/.local/bin/memo|rewind`; `plugin/evolve.ts` `evolveBin()` eelistab `EVOLVE_BIN`, siis `$HOME/.local/bin/evolve`, siis `PATH`-i `evolve`'i; `install.sh` trükib `opencode.jsonc` juhise jaoks tegeliku `${CFG_DIR}/evolve.md` tee.
2. **Iseseisvad testid:** ühikutestide Memo/Rewind wrapperid kasutavad kohalikke fixture-CLI-sid `tests/fixtures/fake_memo.py` ja `tests/fixtures/fake_rewind.py`; ükski ühikutest ei vaja kõrvalprojekte `~/projektid/memo` või `~/projektid/rewind`. `tests/test_integrations.py` sisaldab 2 valikulist päris-CLI integratsioonitesti (Memo pref leping + profiil; Rewindi checkpoint → Evolve trust low); puudumisel skip. Testid ei kirjuta päris hoidlatesse.
3. **Plugina testide vastupidavus:** `tests/test_plugin.ts` `queryAll` seab `PRAGMA busy_timeout=10000` ja kordab `locked/busy` korral; `waitFor` vaikimisi 10 s; `bunfig.toml` annab `bun test`-ile 30 s timeout'i (vaikimisi 5 s võib aeglasel masinal katkestada). Lisandus test vaiketeede lahendusele (`$HOME/.local/bin` → `PATH`).
4. **Konkurentsitest:** `test_concurrent_snapshots_and_ingest` käivitab külma hoidlaga paralleelselt 6 `_snapshot` + 6 `_ingest` protsessi (skeemi alglaadimine `flock`-iga, WAL + `busy_timeout=15000`, `BEGIN IMMEDIATE`) ja kontrollib snapshotid/eventid/feedbacku.
5. **Testide arv:** 53 `tests/test_evolve.py` + 2 `tests/test_web.py` = 55 alati; + 2 valikulist integratsiooni (`tests/test_integrations.py`) = 57 kokku (memo/rewindi puudumisel `skipped=2`); `tests/test_plugin.ts` 18.
6. **Suletud õppimistsükli kontroll:** plugin-test `closed learning loop: correction -> reflection -> confirm -> next-session context -> report` katab ahela `record_feedback` → automaatne `reflect` → kasutaja `learn confirm` → memo pref sync → järgmise sessiooni `<evolve-context>` `Confirmed lessons` → `report` friction `by_session` skoorid ja audit-sündmused. Kinnitus jääb teadlikult CLI-only; `untrusted` kogemused ja kinnitamata kandidaadid ei süstita. Plugin-testid kasutavad nüüd `tests/fixtures/fake_memo.py`/`fake_rewind.py` wrapper'eid, seega ei sõltu päris memo/rewindist. `docs/infoleht.pdf` lingid genereeritakse GitHubi `<base>`-iga (mitte `file:///home/...` teedega); infoleht ptk 5.6 kirjeldab tsüklit.

**Versiooni 0.8 muudatused (2026-12-22, sessiooni migreerimine projektide vahel):**
1. **`migrate_session_to_project`**: kui sessiooniga töödeldakse kataloogis, mille projekt erineb `sessions.project_id`-st (`_context`, `_compaction_state`, `_snapshot`/`snapshot`, `session update/migrate/attach`, `decide`, `feedback add`, `tag_task`; ristprojektiline `workstream create/attach`), liigub sessioon koos kogu projektipõhise jäljega (`session_snapshots`, `events`, `telemetry`, `decisions`, `feedback`, `evaluations`, `lesson_evidence`) uude projekti. Sessiooni seos vana projekti tööharuga katkestatakse ja vana tööharu osutid arvutatakse üle; `lesson_evidence` loendurid arvutatakse üle; sündmus `session.migrated` salvestatakse uue projektiga.
2. **Eksplitsiitne migratsioon ja ristprojektiline sidumine:** `evolve session migrate --session ID [--workstream KEY] [--reassign] [--cwd DIR] [--json]`; ristprojektiline `workstream attach`, `workstream create --session` ja `session attach` migreerivad sessiooni automaatselt ning võimaldavad valida sihttööharu (vana tööharu on teises projektis, seega `--reassign`-i piirang kehtib ainult sama projekti ümberseostamisel). JSON-vastuses on `migration` kokkuvõte; sama projekti korral on `session migrate` idempotentne (`migrated=false`).
3. **Testid:** 4 uut testi (`tests/test_evolve.py` 52 + `tests/test_web.py` 2 = 54 Python; `tests/test_plugin.ts` 16). Kaetud: kogu jälje liikumine ja vana tööharu osutite parandus, `_context` automaatne migratsioon + uue projekti tööharu valik/kandidaadid, `snapshot` automaatne migratsioon, `session migrate`, ristprojektiline attach/create/session attach, `session update`/`decide`/`feedback add`/`tag_task` automaatne migratsioon.

**Versiooni 0.7 muudatused (2026-12-21, etapp 5 – kohalik Experience Network):**
1. **Skeem `user_version=5`**: lisandus `experiences` tabel (`kind`, `statement`, `scope`, `environment_json`, `verification_json`, `source`, `trust CHECK(local_verified|untrusted)`, `created_ts`).
2. **`experience add/list/show/verify`**: lokaalne kogemus salvestatakse salatite filtriga, vaikimisi `trust='local_verified'`; plugin-tööriist `record_experience` (kohalik, `source=agent`). Eksplitsiitne `experience verify ID` märgib imporditud kogemuse lokaalselt kontrollituks. Kogemused **ei** muutu automaatselt õppetundideks/reegliteks ega süstita `<evolve-context>`-i.
3. **Portatiivne bundle**: `evolve export --experiences` annab JSON-bundle'i (`schema="evolve.experiences.v1"`), millest on eemaldatud salatid ja failiteed (`[path]`, tee-võtmed välja jäetud); `evolve import-experiences FILE` impordib kirjed **alati `trust='untrusted'`**, eemaldab teed/salatid, salvestab `verification_json`-i impordi metaandmed ja on `import_hash`-iga idempotentne; vigased kirjed loendatakse `skipped`.
4. **Eraldus:** imporditud `untrusted` kogemusi ei süstita konteksti ega kinnitata automaatselt; `learn reflect` ei kasuta `experiences` tabelit; memo pref'e ei kirjutata. Täielik varundus (`export`/`import`) ja `forget --all` katavad `experiences`.
5. Testid: `tests/test_evolve.py` 48 + `tests/test_web.py` 2 = 50 Python; `tests/test_plugin.ts` 16 (plugin `record_experience` kattega). Võrguprotokoll ja allkiri jäävad tulevikuotsuseks (ptk 17).

**Versiooni 0.6 muudatused (2026-12-21, etapp 4):**
1. **Skeem `user_version=4`**: lisandusid `strategies` ja `evaluations` tabelid (ptk 6.4).
2. **Strateegiad**: `strategies add/list/show` — tingimuslikud versioonitud strateegiad (`task_class`, `applicable_when`, `avoid_when`, `candidate|experiment|active|retired`).
3. **Opt-in A/B eksperiment**: `strategies experiment start KEY --ratio R [--salt]` / `experiment stop`, deterministlik rühm `sha256(session:key:salt)%100 < round(ratio*100)` → `candidate`/`control`, `evaluations` kirje; `strategy.assigned` sündmus. `promote` → `active` (edaspidi tingimustele vastav vihje ilma A/B rühmapiirauseta); `rollback` peatab eksperimendi või taastab eelmise aktiivse versiooni (või jätab vihje ära).
4. **Konteksti strateegiavihje**: `_context` (`mode=first`; compaction reuse) lisab tingimustele vastavale `candidate` sessioonile rea `Strategy hint (experiment): …` (≤400 tähemärki, lisatud `Applies when …; avoid …`), `control`/mittevastav ei saa vihjet; aktiivne strateegia saab rea `Strategy hint: …` ja `arm='none'` hindamiskirje; `_context --json` sisaldab `strategy{assignments,hints}`.
5. **Ülesandemärgendus ja signaalid**: `evolve tag_task --session ID --task-class K [--signals-json JSON|--signal NAME=BOOL]` + plugin-tööriista `tag_task`; automaatne signaal `repeated_patch_failures` (samas tööharus viimase 7 päeva jooksul ≥2 `rewind.undo` või negatiivset parandust; `strategies.auto_signal_days`).
6. **Mõõdikud ja raport**: `snapshot`/`evaluate session ID --success|--failure` uuendavad `evaluations.metrics_json` (user_corrections, rewind_undo_count, tool_errors, files_changed, checkpoints, duration_seconds, context_chars, friction_score + komponendid, explicit_outcome); `strategies report [--key K] [--min-sample N]` agregeerib rühmad ja kontekstigrupid (`task_class` + `signals_json`) ning märgib liiga väikese valimi (`strategies.min_sample`, vaikimisi 8); `verified_outcomes` loendab õnnestunud tulemusi.
7. **Testid**: `tests/test_evolve.py` 46 + `tests/test_web.py` 2 = 48 Python; `tests/test_plugin.ts` 16 (plugin `tag_task` kattega).

**Versiooni 0.5 muudatused (2026-12-20, etapp 3):**
1. **Tagasiside**: `feedback add/list` (kategooriad, signaal, reason slug, summary, `task_id`, valikuline `lesson_id` + `effect`), salatite filter, automaatne `rewind.undo` → `unclassified` mustand (`source=auto`, `requires_validation=1`).
2. **Reflection Engine**: `reflect [--session ID]`; `key=<category>.<slug>`; kordumislävend `distinct_tasks >= learning.recurrence_tasks` JA `distinct_sessions >= learning.recurrence_sessions`; auto/unclassified ei loo kandidaate; skoop project/global (project kui üks projekt, global kui mitmes projekt või interaktiivne mitme projekti reflect); `rejected` järel uus kandidaat ainult uue kasutaja-tagasisidega; vastuolulised signaalid → `disputed`.
3. **Õppetunnid**: `learn candidates/list/show/confirm/reject`; confirm lisab `user_confirmation` tõendi, vajadusel uuendab statementi, tõstab `identities.version` +1 ja kirjutab `identity_versions` profiili; memo pref `pref_set`/`pref_remove` käib outbox'i + reconciler'i kaudu; `disputed` confirm nõuab `--statement`; reject confirmed/disputed-with-pref puhul loob `pref_remove` op'i; `--global/--project` skoobi muutmine.
4. **Kontekst**: kinnitatud õppetunnid (projekt enne globaalset, kuni 3), `disputed` hoiatusread, kandidaatide loend (ainult `learning.enabled` korral); `context --query` otsib ka õppetunde.
5. **Raport**: `report [--since 7d]` + Collaboration Friction Score komponendid (corrections 10/rewind 8, repeated_requirements 12, decision_reexplains 10, rejected_reproposals 15, context_restore_requests 6, clarification_rounds 5; 0–100 clamp, sessioonipõhine keskmine/mediaan); `evolve web` `/api/report` ja raporti paneel.
6. **Plugin**: tööriistatoimingud `record_feedback` ja `get_evolution_report`; automaatne `reflect` `session.idle`/`execution`/`shutdown`/`deleted` korral (rate-limit `EVOLVE_REFLECT_MIN_INTERVAL_MS`, vaikimisi 60 s; CLI no-op kui `learning.enabled=false`; ei kirjuta Memosse).
7. Testid: `tests/test_evolve.py` 42 + `tests/test_web.py` 2 (Python kokku 44) ning `tests/test_plugin.ts` 16.

**Versiooni 0.4 muudatused (2026-12-20, etapp 2):**
1. **Skeem `user_version=3`**: lisandusid ettevalmistavad pikaajalise tõendi tabelid `feedback`, `lessons`, `lesson_evidence` (ptk 6.3; kasutus etapis 3); `identity_versions.profile_json` sisaldab nüüd `identity` metaandmeid + aktiivseid `rules` kirjeid ning v1 profiil migreeritakse rikastatud kujule.
2. **Identiteet ja profiil**: `identity set/export/history`, `rollback-profile VERSION` taastab identiteedi + õppetunnid ja sünkroonib memo eelistused outbox'i kaudu (`run_sync` reconciler'iga), `profile` kuvab identiteedi, versioonid, memo eelistused, õppetunnid, understandingu ja sync-seisu.
3. **Shared Understanding**: `understanding set/show/history` + `project_understanding(_versions)`; ilmub `<evolve-context>`-i ja `profile`/`web` vaadetesse; muudetav ainult CLI-st.
4. **Privaatsus ja jälgimise juhtimine**: `learning on/off`, `disable/enable [--project]`; välja lülitatud projekt ei käivita context'i, snapshot'i ega ingest'i (plugin + CLI).
5. **`evolve web`**: eraldi `evolve_web.py` + `web/index.html` (stdlib `ThreadingHTTPServer`, ainult GET, `127.0.0.1:8791`, inline CSS/JS, DOM `textContent`); API `/api/overview|sessions|snapshots|decisions|events|understanding|profile|sync|live`.
6. Testid: `tests/test_evolve.py`, `tests/test_web.py` ja plugin-testid (vt ptk 14).

**Versiooni 0.3 muudatused (2026-12-20 eval-ist):**
1. **Plaanilisus (`session_snapshots.has_plan`, `user_version=2`)**: lugemissessiooni plaanita snapshot ei kirjuta üle tööharu osuteid/`next_action`'i; resume ja compaction eelistavad `has_plan=1` snapshoti (ptk 6.2, 7.2, 7.3).
2. **Auto-seose täpsustus**: laiendatud stopp-sõnad; auto-seos ainult täpse key/name fraasi VÕI ≥2 erineva sisulise tokeni korral, lisaks skoor ≥2 ja rangelt > teine; üksik üldsõna („add“) ei seo. Ümberseostamisel liiguvad sessiooni snapshotid uue tööharu alla ja vana tööharu osutid arvutatakse üle (ptk 7.1).
3. **Trust**: kui mõlemad (snapshot + praegune) on dirty ja `dirty_fingerprint` on olemas ning erineb, on tulemus `low` (varem ekslikult `medium`); `medium` ainult puuduliku/katkise fingerprinti korral (ptk 7.2, 8.2, 11.3).
4. **Plugina owner-register on tööruumi kaupa** (`Map<workspaceDir, owner>`), mitte globaalne; event-subscribe kontrollib `belongsToWorkspace(sessionID)`. Põhjus: OpenCode laeb kohalikud pluginad iga tööruumi jaoks eraldi ja globaalne owner lülitas teiste tööruumide context/tool hookid välja (ptk 5.2, 9.4, 13).
5. Eval tulemused ja leitud vigade detailid: `docs/eval.md`.
**Seotud dokumendid:** `~/Dokumendid/Projektide ideed/🧬 EVOLVE.docx`, `~/projektid/memo/AGENTS.md`, `~/projektid/rewind/AGENTS.md`

**Versiooni 0.2 muudatused (Copiloti ülevaatuse põhjal):**
workstreamid ehk tööharud esimeses etapis (AD-11, ptk 6.2, 7.1, 8.2); Memo sünkroonimise idempotentne outbox `sync_operations` (AD-12, ptk 6.2, 7.5, 11.1); git `dirty_fingerprint` (AD-13, ptk 7.2, 11.3); `lessons.key` skoop-põhine unikaalsus ja `lesson_evidence` ID/effect/konfliktitarvutus (ptk 6.3); compaction-järgse süsti duaalne käsitlus + integratsioonitest (ptk 7.3, 9.4, 14); Shared Understanding Model (ptk 6.2, 7.7, 8.2); Contextual Strategy Selection (ptk 6.4, 7.6); Collaboration Friction Score (ptk 10, 15); telemeetria ja koostöö-tõendite eraldus (ptk 6.2, 7.2, 12.2); konteksti usaldusindikaatorid (ptk 8.2); parandatud veebiaadressi kirjaviga (`127.0.0.1`).

---

## 1. Ülevaade ja eesmärk

Evolve muudab eraldiseisvad OpenCode 2 sessioonid järjepidevaks koostööks: taastab uues sessioonis varasema tööseisu ja otsused **tööharu (workstream) kaupa**, seob need päris git/rewindi seisuga ning — hilisemates etappides — õpib kasutaja tagasisidest ja kinnitatud töömeetoditest ilma automaatselt reegleid muutmata.

Süsteemide vastutus:

| Süsteem | Vastutus | Mida säilitab |
|---|---|---|
| **Memo** | MEMORY — mida agent teab? | Eelistused (`pref`), faktid, gotchas, how-to'd, lahendatud intsidendid; FTS5 otsing + `<memo-context>` süst |
| **Rewind** | RECOVERY — failide eelmine seis | Checkpointid, failide sisupõhised blobid, `undo`/`restore`/`diff` |
| **Evolve** | CONTINUITY + EVOLUTION | Identiteet, tööharud, sessioonid ja snapshotid, otsused, tõendid, tagasiside, õppetunnid, strateegiad, hindamised, ühine arusaam |
| **AGENTS.md** | Stabiilsed reeglid | Selgesõnalised projekti/keskkonna juhised; Evolve ei muuda seda kunagi |

**Põhimõisted:**
- **Workstream (tööharu)** — konkreetne eesmärk või pikem tööprotsess ühes projektis (nt `memo-database`: „Develop memory storage“). Ei ole sama mis git branch. Ühel projektil võib olla mitu aktiivset tööharu; iga sessioon kuulub ühte tööharu.
- **Session snapshot** — ühe sessiooni struktureeritud tööseis (objektiiv, completed/pending/blocked, next_action, git/rewind seis, trust-andmed).
- **Shared Understanding** — projekti püsiv suund: visioon, põhimõtted, prioriteedid, current focus, lahtised küsimused; muutub harva ja seda muudab kasutaja CLI kaudu.
- **Evidence vs Knowledge** — tõendid (mis tegelikult juhtus) on lisamisega ja püsivad; järeldused (`lessons`, `decisions.status`) viitavad tõenditele ja on tagasipööratavad.
- **Sync outbox** — Memo ja Evolve on kaks sõltumatut SQLite hoidlat; nendevaheline sünkroonimine käib idempotentsete `sync_operations` ridade kaudu, mitte ühise transaktsiooni lootusega.

### Mitte-eesmärgid (MVP)

- Ei muuda mudeli kaale ega mudeli tasemel käitumist.
- Ei tee võrguühendusi ega pilvteenust.
- Ei kopeeri ega duplikaadi memo eelistusi/mälestusi teise hoidlasse.
- Ei muuda automaatselt püsireegleid, AGENTS.md-d ega Shared Understandingut.
- Ei loo eraldi MCP-serverit enne, kui mõni väline klient seda päriselt vajab.
- **Etapp 5 on kohalik Experience Network (eksport/import `untrusted`); võrguprotokoll ja allkirjastamine ei kuulu veel koodi (vt ptk 17).**

---

## 2. Kontekst: olemasolev keskkond

Kontrollitud seis (2026-12-18):

- **OpenCode 2 v2.6.1** (`/usr/bin/opencode`, desktop `/usr/bin/opencode-desktop`). Kohalikud V2 pluginad asuvad `~/.config/opencode/plugin/*.ts` ja laaditakse automaatselt. Globaalne konfiguratsioon: `~/.config/opencode/opencode.jsonc` (`instructions`, `plugins`, `mcp`, ...). Globaalne õpetusfailide loend sisaldab praegu `craft-usage.md`, `rewind.md`, `memo.md`.
- **Memo** (`~/projektid/memo`, ei ole git-hoidla): `memo.py` (Python stdlib), `~/.local/bin/memo` sümling, SQLite FTS5 hoidla `~/.local/share/memo/memo.db` (0700/0600, WAL), plugin `~/.config/opencode/plugin/memo.ts` (koopia). Pakub natiivse tööriista `memory`, `ctx.session.hook("context")` (`<memo-context>`) ja `"title"` hooki. CLI toetab `--json` väljundeid; `memo pref list --json` ja `memo pref set/remove` on olemas.
- **Rewind** (`~/projektid/rewind`, ei ole git-hoidla): `rewind.py` (Python stdlib), `~/.local/bin/rewind` sümling, hoidla `~/.local/share/rewind` (SQLite WAL + sisupõhised zlib-blobid), plugin `~/.config/opencode/plugin/rewind.ts`. Pakub tööriista `rewind`, `execute.before`/`execute.after` hooke automaatsete snapshotide jaoks ja `/rewind` käsku. `rewind list --session ID --json`, `rewind show ID --json`, `rewind stats --json` on olemas; checkpoint kirjetel on `id`, `ts`, `tool`, `session_id`, `call_id`, `cwd`, `paths`, `path_count`.
- **OpenCode 2 plugin API (V2, kohalik plugin `ctx`)** — kasutuses/valideeritud: `ctx.tool.transform`, `ctx.tool.hook("execute.before" | "execute.after")`, `ctx.session.hook("context" | "title" | "prompt" | "compaction" | "generate" | ...)`, `ctx.session.get({sessionID})`, `ctx.session.context({sessionID})`, `ctx.session.prompt({sessionID, text, delivery, resume})`, `ctx.command.transform`, `ctx.event.subscribe({signal})`, `ctx.permission.hook("evaluate")`. V2 sündmustest on nähtud: `session.execution.succeeded`, `session.execution.interrupted`, `session.deleted`, `session.compaction.ended`, `message.updated`, `global.disposed`, `server.instance.disposed` (ja vanem `session.idle`). Supermemory V2 plugin kasutab lisaks `ctx.session.hook("compaction")`, kus `event.system.push({type:"text", text})` kaudu saab compaction-kokkuvõttesse juhiseid lisada — sellele tugineb ptk 7.3.
- **Tööriistad:** Python ≥ 3.11, `bun` testideks. Memo ja rewind kasutavad ainult standardteeki; sama reegel kehtib Evolve'ile.

---

## 3. Arhitektuuriotsused

| # | Otsus | Põhjendus |
|---|---|---|
| AD-1 | Evolve on eraldi projekt `~/projektid/evolve` oma SQLite hoidlaga (`~/.local/share/evolve/evolve.db`) | Struktuursed sessioonid/otsused/eksperimendid ei sobi memo `memories` skeemi (FTS, dedupe, eelistuste eelarve). Väldib memo migratsioone ja rikkumist; kolm süsteemi jäävad iseseisvalt töötama |
| AD-2 | Integratsioon Memo ja Rewindiga käib nende **CLI-de ja `--json`** kaudu, mitte ühiselt andmebaasilt | Memo/rewindi sisekirjeldus ei ole Evolve'i API. CLI on nende avalik leping; uued väljad lisanduvad tagasiühilduvalt |
| AD-3 | Kogu raske loogika on `evolve.py` CLI-s; plugin on õhuke orkestreerija | Sama muster nagu memo/rewind; kergesti testitav mock-`ctx`-iga; plugin ei tohi sessiooni kunagi katkestada |
| AD-4 | Agent saab natiivse `evolve` tööriista plugina kaudu, mitte MCP-serverina | Sama kulu nagu memo `memory` / rewind `rewind`; tööriist saab `context.sessionID`; MCP-wrapper saab hiljem sama CLI peale lisada |
| AD-5 | `<evolve-context>` süstitakse **uue sessiooni esimesel kasutajapäringul** ja **uuesti kohe pärast compaction'it** (ka ilma uue kasutajasõnumita); vahepeal küsib agent tööriistaga | Tokenikulu jääb ühe ploki suuruseks sessiooni kohta, mitte iga mudelipäringu kuluks. Memo `<memo-context>` jääb omasõnaliseks ja muutumatuks |
| AD-6 | Memo eelistusi ja mälestusi Evolve kontekstiplokki **ei kopeeri** | Vältida duplikaate/konflikte; memo plugin süstib need igal päringul ise. Evolve lisab ainult järjepidevuse + otsused + (hiljem) õppetunnid/strateegia |
| AD-7 | Automaatne õppimine loob ainult **kandidaate**; kinnitamine, tagasilükkamine, profiili rollback, kustutamine ja õppimise väljalülitamine on ainult CLI käsud | Usaldusmudel: `evolve` tööriist ei tohi muuta püsireegleid, isegi kui agent seda soovib. Memo eelistuste kirjutamine käib ainult kinnitamise järel |
| AD-8 | Tõendid ja järeldused on füüsiliselt eraldi (`events`, `feedback`, `session_snapshots` on lisamisega; `lessons`, `decisions.status` on viitavad ja muudetavad) | Vale üldistuse saab tagasi võtta või ümber lükata ilma algseid tõendeid kaotamata |
| AD-9 | Ainult kohalik, võrguta, privaatne | Kasutaja ootused ja senine memo/rewind praktika: 0700/0600, SQLite WAL, salatite filter, `forget`, opt-out |
| AD-10 | Projektid eristatakse samamoodi nagu memos: `git rev-parse --show-toplevel` või `realpath(cwd)` | Ühtne arusaam „projektist“ memo ja evolve vahel; prefid ja memod skoopuvad sama rootiga |
| AD-11 | **Tööharud (workstreams) on MVP osa.** Sessioon seotakse ühe tööharuga; uues sessioonis ei valita konteksti lihtsalt „viimase snapshot'i“ järgi, vaid seotud tööharu (või pakutavate kandidaatide) järgi | Kui projektis on mitu paralleelset tööd, on „viimane snapshot“ sageli vale vastus. Tööharu seob eesmärgi, viimase sessiooni, next_action'i ja snapshotid üheks jätkamispunktiks |
| AD-12 | Memo ↔ Evolve kirjutused käivad **idempotentse outbox'i (`sync_operations`)** kaudu; kahe hoidla vahel ei eeldata ühist transaktsiooni | Vältida olukorda, kus memo pref on kirjutatud, aga Evolve'i kirjutus ebaõnnestus või vastupidi. Iga operatsioon on korduskatsel ohutu ja reconciler'iga kontrollitav |
| AD-13 | Git-seisu võrdluseks salvestatakse `working_tree_clean` + `dirty_fingerprint` (SHA-256 git diff'ist + untracked failide sisuhash'idest) | Kaks „dirty“ seisu ei pruugi olla sama: failid võivad vahepeal täielikult ümber kirjutatud olla. Fingerprint tuvastab lahknevuse ilma failisisu dubleerimata (see on Rewindi roll) |
| AD-14 | **Operational telemetry** ja **Collaboration Evidence** on eraldi tabelites ja eri säilitusajaga | Tööriistakutsete/kontekstisüsti müra ei tohi aastatega muutuda tohutuks logikoguks; sisuliselt olulised tõendid säilivad kaua |

---

## 4. Süsteemi ülevaade

```
┌──────────────────────────────────────────────────────────────────────┐
│                           OPENCODE 2                                 │
│  sessioonid • mudelid • tööriistad • MCP-serverid                    │
│                                                                      │
│  memo.ts    → <memo-context> + memory tööriist                       │
│  rewind.ts  → automaatsed faili-snapshotid + rewind tööriist         │
│  evolve.ts  → <evolve-context> + evolve tööriist + /evolve           │
└───────────────┬──────────────────────────┬───────────────────────────┘
                │ execute.before/after     │ context/title/compaction hookid
                │ event.subscribe          │ ctx.session.context (automaatne)
                │ (automaatne)             │ (agendi teadlik päring)
                ▼                          ▼
┌──────────────────────────────┐   ┌───────────────────────────────────┐
│   ~/.local/bin/evolve        │   │  evolve tööriist (agent)          │
│   evolve.py (Python stdlib)  │◄──┤  workstream/otsused/tagasiside/   │
│                              │   │  olek/raport                      │
│  _context | _compaction_state│   └───────────────────────────────────┘
│  _snapshot | _ingest | CLI   │
└───────────┬──────────────────┘
            │
    ┌───────┴────────┬───────────────────────┬──────────────────────┐
    ▼                ▼                       ▼                      ▼
~/.local/share/  git CLI            ~/.local/bin/rewind       ~/.local/bin/memo
evolve/evolve.db (branch/head/      list --session --json     pref list --json (lugemine)
(0700/0600, WAL)  dirty_fingerprint) show --json             pref set/remove AINULT
                                                             sync_operations kaudu
                                                             (kasutaja kinnituse/rollbacki järel)
```

Tööjaotus:
- **Plugin (automaatne):** sündmuste jälgimine, snapshotide käivitamine, konteksti süst, tööharu- ja tagasiside-signaalide puhverdamine, compaction-kokkuvõtte juhise lisamine (`session.hook("compaction")`), `/evolve` käsk.
- **Agent (teadlik):** `evolve` tööriist tööharu seostamise/aloetamise, otsuste, sessiooni väljade, tagasiside ja raportite jaoks; vajadusel `get_context`/`get_decisions`/`get_session_resume`.
- **Kasutaja (CLI):** kinnitamine, tagasilükkamine, rollback, kustutamine, disable/learning off, Shared Understanding seadistamine, eksperimendid, `evolve sync`, web-vaade.

---

## 5. Komponendid

### 5.1 `evolve.py` (CLI + teek)

Üks Python stdlib fail (sama muster nagu `memo.py`/`rewind.py`), loogilised plokid:

1. **Storage** — SQLite ühendus, alglaadimine (`flock(.init.lock)`, skeem + WAL üks kord), migratsioonid (`PRAGMA user_version` + `_schema_ready`), transaktsioonid (`BEGIN IMMEDIATE` kirjutustel), retention/prune.
2. **Scope/git** — `resolve_project_root(cwd)` (`git rev-parse --show-toplevel`, timeout 1,5 s, fallback `realpath(cwd)`); `git_state(repo)` (branch, head, clean/dirty, dirty files, `dirty_fingerprint`; vt ptk 11.3). Väljaspool git-hoidlat `is_git=false`, väljad `null`/`fingerprint_status='unavailable'`.
3. **Identity/profile (etapp 2 valmis)** — identiteet, `identity_versions` hetktõmmised (`{identity:{name,owner,properties}, rules:[...]}`), versiooni tõstmine kinnitatud reegli muudatusel/rollbackil; `identity set/export/history`; `profile`; `rollback-profile` (loob sync-op'id ja käivitab `run_sync`).
4. **Projects/workstreams/sessions** — projektid, tööharud (`create/list/attach/update/archive`), sessioonid, sessiooni staatused, manual-väljade ülekirjutamine, **sessiooni migreerimine projektide vahel** (`migrate_session_to_project`: sessioon + snapshotid/events/telemetry/decisions/feedback/evaluations/lesson_evidence uude projekti; vana tööharu osutid ja õppetundide loendurid arvutatakse üle; `session.migrated` sündmus).
5. **Snapshot builder** — sisendiks pluginilt saadud `SessionDigest` (JSON stdin) + git + rewind; objektiivi/oleku/next_action'i tuletamine; workstreami link; dedupe; `session_snapshots` + `sessions` + `workstreams` + `telemetry` kirjed ühes transaktsioonis.
6. **Context builder** — `<evolve-context>` koostamine (ptk 8): identiteet, Shared Understanding, tööharu + resume või tööharu-kandidaadid, otsused, kinnitatud/vaidlustatud õppetunnid, strateegiavihje, trust/drift; eelarve; tühja ploki korral mitte midagi. Eraldi `_compaction_state` lühike juhis compaction-kokkuvõtte jaoks.
7. **Decisions** — otsuste lisamine/põhjendused/alternatiivid/supersede/staatus, seos sessiooni, tööharu ja tõenditega.
8. **Evidence/ingest/telemetry** — pluginilt saadud voogude vastuvõtt (`_ingest`): `stream=telemetry` → `telemetry` tabel; `stream=evidence` → `events`/`feedback`; salatite filter; dedupe `source_event_id`; telemeetria lühike retention; `disable --project` korral jäetakse selle projekti kirjed vahele.
9. **Reflection/lessons (etapp 3 valmis)** — tagasiside (sh automaatne `rewind.undo` mustand), Reflection Engine (`reflect`), kordumislävendid (`learning.recurrence_tasks`/`learning.recurrence_sessions`), skoop-põhine `lessons.key` unikaalsus, `lesson_evidence` tõendid ja loendurid, vastuolud → `disputed`, `learn confirm/reject` (CLI) + memo outbox.
10. **Sync outbox/reconciler** — `sync_operations` ridade loomine, täitmine ja kontroll: `memo pref set/remove`, `memo pref list --json` reconciler; `pending/applied/failed/reconciled`; kasutatakse igas memo-kirjutuses (`learn confirm/reject`, `rollback-profile`, `sync`).
11. **Strategies/evaluations (etapp 4 valmis)** — kontekstitingimustega strateegiaversioonid (`applicable_when`, `avoid_when`), deterministlik A/B määramine, `tag_task` signaalid + automaatne `repeated_patch_failures`, `evaluations` mõõdikute + friction'i kogumine, `strategies report`, `promote`/`rollback` käsitsi.
12. **Shared Understanding (etapp 2 valmis)** — `project_understanding` + versioonid, kasutaja CLI haldus (`understanding set/show/history`), konteksti lühiväljavõte, `profile`/`web` vaated.
13. **Memo/rewind integraatorid** — õhukesed wrapper'id subprocess-kutsungitele (timeout, `--json` parsimine, vea korral degradeerumine); testides ülekirjutatavad `MEMO_BIN`/`REWIND_BIN` ja `MEMO_HOME`/`REWIND_HOME`.
14. **CLI** — `argparse` alamkäsud (ptk 10), `--json` igal pool, peidetud `_context`/`_compaction_state`/`_snapshot`/`_ingest`.
15. **Web (etapp 2–3 valmis)** — `evolve_web.py` + `web/index.html`: loopback-põhine, ainult GET, kirjutuskaitstud vaade (`overview`, sessioonid, snapshotid, otsused, sündmused, understanding, profile, sync, koostööraport `/api/report`); mutatsioonid ainult CLI kaudu.
16. **Raport** — `build_report_payload` + `evolve report [--since 7d]`: koondid, tagasiside jaotus, õppetunnid, Collaboration Friction Score komponendid ja sessioonipõhine keskmine/mediaan.
17. **Experience Network (etapp 5 valmis, kohalik)** — `experiences`, `experience add/list/show/verify`, `export --experiences` (salatid/teed eemaldatud JSON-bundle), `import-experiences` (alati `untrusted`, idempotentne, ei süstita/ei kinnitata automaatselt), plugin `record_experience`.

### 5.2 OpenCode 2 plugin `plugin/evolve.ts`

- TS, ainult Node standardteegid (`node:child_process`, `node:fs`, `node:crypto`). Ei mingeid npm-sõltuvusi.
- Konstandid/keskkond: `EVOLVE_BIN` (vaikimisi `$HOME/.local/bin/evolve`, kui puudub siis `PATH`-i `evolve`), `EVOLVE_CONTEXT_BUDGET` (vaikimisi 1500, vahemik 300–4000), `EVOLVE_REFLECT_MIN_INTERVAL_MS` (vaikimisi 60 000, automaatse reflect'i rate-limit sessiooni kohta), `EVOLVE_DISABLED=1` (kõik hookid no-op), timeout'id: hook 4 s, compaction-hook 3 s, tööriist 30 s, `MAX_BUFFER` 8 MiB.
- **Owner registry (tööruumi kaupa):** `globalThis[Symbol.for("evolve.v2.owners")] = Map<workspaceDir, owner>`, kus `workspaceDir = canonicalDir(ctx.location.directory ?? process.cwd())`. Sama tööruumi uus eksemplar (hot-reload) kutsub eelmise `cleanup()` (abortib `AbortController`-i, tühjendab `setInterval` timerid ja `pendingReinject`); **teise tööruumi eksemplari ei puututa**. Event-subscribe töötab iga tööruumi aktiivses eksemplaris ja kontrollib enne sessioonisündmuse töötlemist `belongsToWorkspace(sessionID)` (`ctx.session.get({sessionID}).location.directory` canonical võrdlus; vt ptk 9.4). Kõik hookid/käsud kontrollivad `isOwner()`.
- Registreeritavad asjad:
  - natiivne tööriist `evolve` (`ctx.tool.transform`, `options: { codemode: false }`),
  - `/evolve` käsk (`ctx.command.transform`),
  - `ctx.session.hook("context")`, `ctx.session.hook("title")`, `ctx.session.hook("compaction")`,
  - `ctx.tool.hook("execute.before")` ja `ctx.tool.hook("execute.after")`,
  - `ctx.event.subscribe({ signal })` taustavoo.
- Kogu I/O ja otsustusloogika on CLI-s; plugin hoiab ainult lühiajalist mälu (sessiooni kataloog, laadimisvahemälu, todo viimane seis, tool-loendurid, `pendingReinject` hulk, `pendingEvents` puhver).
- Iga hook ja tööriista `execute` on `try/catch`-is; logib ainult `console.error("[evolve] …")`. Vea või timeout'i korral vastab tühja plokiga / sõbraliku veateatega ega lase sessioonil katkeda.

### 5.3 `evolve web` (etapp 2 — valmis)

- Eraldi moodul `evolve_web.py` + `web/index.html` (sama muster nagu `rewind web`): stdlib `ThreadingHTTPServer`, ainult GET, ainult lugemine, vaikimisi `127.0.0.1:8791`; käivitatakse `evolve web [--port] [--host] [--no-open]`.
- API (JSON): `/api/overview`, `/api/sessions`, `/api/snapshots`, `/api/decisions`, `/api/events`, `/api/understanding`, `/api/profile`, `/api/sync`, `/api/report`, `/api/live`; tundmatu tee → 404, muud HTTP-meetodid → 405. `cwd` on valikuline päringuparameeter (vaikimisi serveri käivitamise kataloog); `/api/report?since=7d` kasutab sama `build_report_payload`-i nagu CLI `report`.
- Vaated: identiteet/profiiliversioonid, tööharud ja sessioonide ajatelg, snapshotid (plaanilisus, trust/väljad), otsused koos põhjenduste ja alternatiividega, tõendid (`events`), „mida Evolve sinu kohta teab“ (aktiivsed memo eelistused `memo pref list --json` kaudu, kinnitatud/vaidlustatud õppetunnid, kandidaatide arv), Shared Understanding + ajalugu, sync-op'ide seis. Koostööraporti vaade lisandub etapis 3.
- Kustutamine, rollback, kinnitamine, disable ja understandingu muutmine ei ole veebis — ainult CLI-s.
- Ei mingeid väliseid ressursse; inline CSS/JS, `Content-Security-Policy: default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'`, kasutajaandmete jaoks ainult `textContent`/DOM-helper (XSS-kaitse nagu rewindi veebis). Testid: `tests/test_web.py`.

---

## 6. Andmearhitektuur

### 6.1 Hoidla ja põhimõtted

- Asukoht: `EVOLVE_HOME` või `~/.local/share/evolve/`; kataloog 0700, `evolve.db` 0600, `-wal`/`-shm` 0600.
- SQLite WAL, `isolation_level=None`, kirjutused `BEGIN IMMEDIATE` all; alglaadimine üks kord `flock(.init.lock)`-iga (memo/rewindist õpitud võidujooksu vältimine — `PRAGMA journal_mode=WAL` mitte igas `connect()`-is).
- Migratsioonid `PRAGMA user_version` järgi + `_schema_ready` kiirkontroll; `CREATE TABLE IF NOT EXISTS`; praegune versioon **`user_version=5`** (v2: `has_plan` + backfill; v3: `feedback`/`lessons`/`lesson_evidence` + `identity_versions` profiili rikastamine; v4: `strategies`/`evaluations`; v5: `experiences`).
- Kõik tekstiväljad, mis salvestavad kasutaja/agendi sisu (nii `telemetry` kui `events`/`feedback`/`decisions`/snapshot'id), läbivad **salatite filtri** (memo `_SECRET_PATTERNS` mustrid: `sk-…`, `ghp_…`, AWS, Slack, JWT, Bearer, PEM, `password/api_key = …`) enne salvestamist; tabamuse korral `[redacted]` või väli jäetakse vahele.
- Globaalne `settings` tabel:

```sql
settings(
  scope TEXT NOT NULL CHECK(scope IN ('global','project')),
  scope_id TEXT NOT NULL DEFAULT '',      -- '' globaalsel, project.root projektil
  key TEXT NOT NULL,
  value_json TEXT NOT NULL,
  updated_ts REAL NOT NULL,
  PRIMARY KEY(scope, scope_id, key)
)
```

  Vaikimisi võtmed: `learning.enabled` (`true`), `learning.recurrence_sessions` (2), `learning.recurrence_tasks` (2), `snapshot.interval_seconds` (30), `snapshot.debounce_seconds` (2), `snapshot.min_interval_seconds` (10), `snapshot.keep_per_session` (20), `telemetry.retention_days` (14), `events.retention_days` (365), `sync.retry_backoff_seconds` (`[5, 30, 300]`), `project.disabled` (`false`), `strategies.min_sample` (8), `strategies.auto_signal_days` (7).

### 6.2 Etapp 1–2 skeem (põhiosa)

```sql
identities(
  identity_id TEXT PRIMARY KEY,
  name TEXT NOT NULL, owner TEXT NOT NULL,
  version INTEGER NOT NULL DEFAULT 1,
  properties_json TEXT NOT NULL,        -- continuity, adaptive_behavior, cross_project_memory, cross_model_identity
  created_ts REAL NOT NULL, updated_ts REAL NOT NULL
)

identity_versions(                      -- etapp 2: profiili hetktõmmis rollbacki jaoks
  identity_id TEXT NOT NULL, version INTEGER NOT NULL, ts REAL NOT NULL,
  reason TEXT NOT NULL,
  profile_json TEXT NOT NULL,           -- {identity:{name,owner,properties}, rules:[{lesson_id, memo_key, scope, statement}]}
  PRIMARY KEY(identity_id, version)
)

projects(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  root TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
  first_seen_ts REAL NOT NULL, last_seen_ts REAL NOT NULL,
  metadata_json TEXT NOT NULL DEFAULT '{}'
)

workstreams(                            -- AD-11: MVP põhimõiste
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id),
  key TEXT NOT NULL,                    -- slug, nt memo-database
  name TEXT NOT NULL,
  objective TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','paused','completed','archived')),
  next_action TEXT,
  last_session_id TEXT,
  last_snapshot_id INTEGER,
  created_ts REAL NOT NULL, updated_ts REAL NOT NULL, completed_ts REAL,
  UNIQUE(project_id, key)
)
CREATE INDEX idx_workstreams_project_status ON workstreams(project_id, status, updated_ts DESC);

sessions(
  id TEXT PRIMARY KEY,                  -- OpenCode sessionID (ses_…)
  project_id INTEGER NOT NULL REFERENCES projects(id),
  workstream_id INTEGER REFERENCES workstreams(id),
  identity_id TEXT NOT NULL REFERENCES identities(identity_id),
  status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','idle','archived')),
  title TEXT,
  model_json TEXT,                      -- {providerID, id, variant} kui saadaval; ainult metandmed
  task_class TEXT,                      -- etapp 4: agent/reegel määratud ülesandeklass
  task_signals_json TEXT NOT NULL DEFAULT '{}', -- etapp 4: nt {"isolated_bug":true,"stable_architecture":true}
  objective TEXT, next_action TEXT,     -- lahendatud väärtus/viimane teadaolev
  manual_json TEXT,                     -- {objective?, next_action?, completed?, pending?, blocked?, updated_ts}
  context_injections INTEGER NOT NULL DEFAULT 0, -- koond context.injected telemeetriast
  context_chars_total INTEGER NOT NULL DEFAULT 0,
  created_ts REAL NOT NULL, updated_ts REAL NOT NULL, ended_ts REAL
)
CREATE INDEX idx_sessions_workstream ON sessions(workstream_id, updated_ts DESC);

session_snapshots(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  project_id INTEGER NOT NULL REFERENCES projects(id),
  workstream_id INTEGER REFERENCES workstreams(id),
  has_plan INTEGER NOT NULL DEFAULT 0,  -- v2: 1 kui manual-väli või todo-andmed olemas (plaanita snapshot ei muuda tööharu osuteid)
  ts REAL NOT NULL,
  trigger TEXT NOT NULL,                -- idle|execution|periodic|compaction|shutdown|deleted|manual
  source TEXT NOT NULL CHECK(source IN ('auto','agent','user')),
  objective TEXT,
  state_json TEXT NOT NULL DEFAULT '{}', -- {"completed":[],"pending":[],"blocked":[]}
  next_action TEXT,
  decisions_json TEXT NOT NULL DEFAULT '[]',
  git_branch TEXT, git_commit TEXT, working_tree_clean INTEGER,
  dirty_files_json TEXT NOT NULL DEFAULT '[]',
  dirty_fingerprint TEXT,               -- "sha256:<hex>" (AD-13); NULL kui pole arvutatav
  dirty_fingerprint_status TEXT NOT NULL DEFAULT 'unavailable'
    CHECK(dirty_fingerprint_status IN ('ok','truncated','unavailable')),
  rewind_last_checkpoint INTEGER,
  rewind_paths_json TEXT NOT NULL DEFAULT '[]',
  rewind_path_count INTEGER NOT NULL DEFAULT 0,
  tool_counts_json TEXT NOT NULL DEFAULT '{}',
  tool_errors INTEGER NOT NULL DEFAULT 0,
  content_hash TEXT NOT NULL,
  note TEXT, created_ts REAL NOT NULL
)
CREATE INDEX idx_snap_session_ts ON session_snapshots(session_id, ts DESC);
CREATE INDEX idx_snap_workstream_ts ON session_snapshots(workstream_id, ts DESC);
CREATE INDEX idx_snap_project_ts ON session_snapshots(project_id, ts DESC);

decisions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id),
  workstream_id INTEGER REFERENCES workstreams(id),
  session_id TEXT,
  decision TEXT NOT NULL,
  reasoning_json TEXT NOT NULL DEFAULT '[]',
  alternatives_json TEXT NOT NULL DEFAULT '[]',
  status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','superseded','rejected','proposed')),
  supersedes INTEGER REFERENCES decisions(id),
  source TEXT NOT NULL DEFAULT 'agent' CHECK(source IN ('agent','user','import')),
  evidence_event_id INTEGER,
  created_ts REAL NOT NULL, updated_ts REAL NOT NULL
)
CREATE INDEX idx_decisions_project_status ON decisions(project_id, status, updated_ts DESC);

-- ARHITEKTUURINÕUE: ainult tõendid/audit; lühiajaline müra on telemetry tabelis
events(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts REAL NOT NULL, session_id TEXT, project_id INTEGER, identity_id TEXT,
  type TEXT NOT NULL,
  payload_json TEXT NOT NULL DEFAULT '{}',
  source_event_id TEXT UNIQUE,
  created_ts REAL NOT NULL
)                                      -- APPEND-ONLY
CREATE INDEX idx_events_session_ts ON events(session_id, ts);
CREATE INDEX idx_events_project_type_ts ON events(project_id, type, ts);

-- AD-14: lühiajaline operatiivne telemeetria (ei ole tõendiks õppetundidele)
telemetry(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts REAL NOT NULL, session_id TEXT, project_id INTEGER,
  type TEXT NOT NULL,
  payload_json TEXT NOT NULL DEFAULT '{}',
  source_event_id TEXT UNIQUE
)
CREATE INDEX idx_telemetry_session_ts ON telemetry(session_id, ts);
CREATE INDEX idx_telemetry_type_ts ON telemetry(type, ts);

-- AD-12: Memo ↔ Evolve idempotentne outbox (P0; esimene kirjutaja rollback-profile etapis 2)
sync_operations(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  op_key TEXT NOT NULL UNIQUE,          -- idempotentsusvõti, nt lesson:<id>:pref_set:<payload-hash>
  target TEXT NOT NULL CHECK(target IN ('memo')),
  action TEXT NOT NULL CHECK(action IN ('pref_set','pref_remove')),
  payload_json TEXT NOT NULL,           -- {lesson_id, key, text, scope, project_root}
  desired_state_json TEXT NOT NULL,     -- {key, scope, project_root, text|null}
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','applied','failed','reconciled')),
  attempts INTEGER NOT NULL DEFAULT 0,
  last_error TEXT,
  next_retry_ts REAL,
  created_ts REAL NOT NULL, updated_ts REAL NOT NULL, applied_ts REAL
)

-- Etapp 2: Shared Understanding Model
project_understanding(
  project_id INTEGER PRIMARY KEY REFERENCES projects(id),
  vision TEXT NOT NULL DEFAULT '',
  principles_json TEXT NOT NULL DEFAULT '[]',   -- [{text, source, added_ts}]
  priorities_json TEXT NOT NULL DEFAULT '[]',
  current_focus TEXT,
  open_questions_json TEXT NOT NULL DEFAULT '[]', -- [{id, text, status, added_ts}]
  version INTEGER NOT NULL DEFAULT 1,
  updated_ts REAL NOT NULL
)
project_understanding_versions(
  project_id INTEGER NOT NULL, version INTEGER NOT NULL, ts REAL NOT NULL,
  reason TEXT NOT NULL, snapshot_json TEXT NOT NULL,
  PRIMARY KEY(project_id, version)
)
```

**Skeemiversioonid:** `user_version=3` (etapp 2) lõi `feedback`/`lessons`/`lesson_evidence` (kasutus etapis 3) ja rikastas `identity_versions` v1 profiili; `user_version=4` (etapp 4) lisab `strategies`/`evaluations` (ptk 6.4); `user_version=5` (etapp 5) lisab `experiences` (ptk 6.5). Etapp 3 täidab `feedback`/`lessons`/`lesson_evidence` ridu (`_recount_lesson`, skoop-põhine unikaalsus), etapp 4 lisab strateegiad/hindamised, etapp 5 kohalikud kogemused; `export`/`import`, `forget` ja `prune` katavad kõik tabelid.

**Collaboration Evidence (`events.type`):** `rewind.undo`, `decision.recorded`, `decision.superseded`, `feedback.recorded`, `lesson.candidate_created`, `lesson.confirmed`, `lesson.rejected`, `lesson.disputed`, `lesson.resolved`, `profile.rolled_back`, `identity.updated`, `understanding.updated`, `workstream.archived`, `strategy.assigned`, `strategy.promoted`, `strategy.rolled_back`.

**Operational telemetry (`telemetry.type`):** `session.started`, `session.execution.succeeded`, `session.idle`, `session.ended`, `user.message.excerpt` (salatite filtriga lühilõige, mida kasutatakse ainult lühiajaliselt mustandite/refleksiooni toeks), `tool.completed`, `todo.updated`, `snapshot.created`, `snapshot.skipped`, `context.injected` (`{mode, chars, workstream, items}`), `sync.attempt`, `ingest.dropped`.

**Miks nii:** telemeetria kustub vaikimisi 14 päeva pärast (`telemetry.retention_days`) ja seda ei kasutata õppetundide tõendamiseks; `events`/`feedback` säilivad kaua (vaikimisi 365 päeva, kuni `forget`-ini) ja neile viitavad `lesson_evidence` kirjed. `sessions.context_injections` / `context_chars_total` koondavad kontekstikulu, et raport ei sõltuks telemeetria säilitusajast. Snapshot'id on järjepidevuse kirjed, mida hoitakse sessiooni kohta piiratult (`snapshot.keep_per_session`).

**Identiteet:** vaikimisi seeme `identity_id="reio-primary"`, `name="Evolve"`, `owner="reio"`, `version=1`, `properties={continuity:true, adaptive_behavior:true, cross_project_memory:true, cross_model_identity:true}`. Identiteet ei sõltu mudelist; `sessions.model_json` on ainult informatiivne.

**Workstreami reeglid:** `key` on slug `[a-z0-9-]`, unikaalne projekti sees; projektil võib olla mitu `active` ja `paused` tööharu. Sessioonil on kuni üks `workstream_id`; `sessions.workstream_id` muutmise loogika on ptk 7.1. Workstream ei ole git branch; ta võib hõlmata mitut branchi ja mitut sessiooni.

### 6.3 Etapp 3 skeem

```sql
feedback(id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts REAL NOT NULL, session_id TEXT, project_id INTEGER, workstream_id INTEGER,
  task_id TEXT,                          -- agent-supplied või vaikimisi session_id (eri ülesannete eristamiseks)
  user_message_id TEXT, target_event_id INTEGER,
  source TEXT NOT NULL CHECK(source IN ('auto','agent','user')),
  category TEXT NOT NULL,                -- piiratud sõnavara + 'unclassified' automaatsetel
  signal TEXT NOT NULL CHECK(signal IN ('positive','negative','neutral')),
  reason TEXT NOT NULL,                  -- lühike slug, nt minimal-change, unnecessary-complexity, rewind_undo
  summary TEXT, excerpt TEXT,            -- salatite filtriga, ≤500 tähemärki
  requires_validation INTEGER NOT NULL DEFAULT 1,
  created_ts REAL NOT NULL)

lessons(id INTEGER PRIMARY KEY AUTOINCREMENT,
  key TEXT NOT NULL,                     -- <category>.<slug(reason)> nt coding.minimal-change; EI OLE ülemaailmne UNIQUE
  scope TEXT NOT NULL CHECK(scope IN ('global','project')),
  project_id INTEGER,                    -- scope='project' korral kohustuslik
  statement TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'candidate'
    CHECK(status IN ('candidate','confirmed','rejected','superseded','disputed')),
  supporting_evidence INTEGER NOT NULL DEFAULT 0,
  contradicting_evidence INTEGER NOT NULL DEFAULT 0,
  distinct_tasks INTEGER NOT NULL DEFAULT 0,
  distinct_sessions INTEGER NOT NULL DEFAULT 0,
  distinct_projects INTEGER NOT NULL DEFAULT 0,
  user_confirmations INTEGER NOT NULL DEFAULT 0,
  first_seen_ts REAL NOT NULL, last_seen_ts REAL NOT NULL, last_validated_ts REAL,
  confirmed_ts REAL, rejected_ts REAL, reject_reason TEXT,
  memo_key TEXT, memo_id INTEGER,
  memo_sync_state TEXT NOT NULL DEFAULT 'none'
    CHECK(memo_sync_state IN ('none','pending','applied','failed','reconciled')),
  created_ts REAL NOT NULL, updated_ts REAL NOT NULL)

-- skoop-põhine unikaalsus (P1): sama key võib olla globaalne JA projektipõhine, ning eri projektides
CREATE UNIQUE INDEX idx_lessons_active_global
  ON lessons(key) WHERE scope='global' AND status IN ('candidate','confirmed','disputed');
CREATE UNIQUE INDEX idx_lessons_active_project
  ON lessons(project_id, key) WHERE scope='project' AND status IN ('candidate','confirmed','disputed');
CREATE INDEX idx_lessons_key_scope ON lessons(key, scope, project_id);

lesson_evidence(                        -- P1: eraldi ID + unikaalsusindeksid, sest feedback_id/event_id võivad olla NULL
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  lesson_id INTEGER NOT NULL REFERENCES lessons(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK(kind IN ('feedback','event','user_confirmation')),
  feedback_id INTEGER REFERENCES feedback(id) ON DELETE CASCADE,
  event_id INTEGER,
  effect TEXT NOT NULL CHECK(effect IN ('supports','contradicts','neutral')),
  task_id TEXT, session_id TEXT, project_id INTEGER,
  note TEXT,
  added_ts REAL NOT NULL,
  CHECK ((kind='feedback' AND feedback_id IS NOT NULL)
      OR (kind='event' AND event_id IS NOT NULL)
      OR (kind='user_confirmation'))
)
CREATE UNIQUE INDEX idx_le_feedback ON lesson_evidence(lesson_id, feedback_id, effect) WHERE feedback_id IS NOT NULL;
CREATE UNIQUE INDEX idx_le_event ON lesson_evidence(lesson_id, event_id, effect) WHERE event_id IS NOT NULL;
CREATE UNIQUE INDEX idx_le_confirmation ON lesson_evidence(lesson_id) WHERE kind='user_confirmation';
CREATE INDEX idx_le_lesson_effect ON lesson_evidence(lesson_id, effect);
```

**Loendurid** (`supporting_evidence`, `contradicting_evidence`, `distinct_tasks`, `distinct_sessions`, `distinct_projects`, `user_confirmations`) arvutatakse igal `lesson_evidence` muutusel samas transaktsioonis üle (`_recount_lesson`), mitte käsitsi hoitud. `distinct_tasks` = `COUNT(DISTINCT task_id)` toetavate tõendite hulgas (kui `task_id` puudub, kasutatakse `session_id`).

**Kordumise ja konflikti reeglid:**
- Kandidaat ei teki ühest sündmusest. Vaikimisi nõutav **toetavate tõendite `distinct_tasks >= 2` JA `distinct_sessions >= 2`** (`learning.recurrence_tasks`, `learning.recurrence_sessions`) sama `key` kohta. Kui sama ülesanne jätkub kahes sessioonis, on `task_id` sama → `distinct_tasks=1` → kandidaati ei teki.
- Automaatne tagasiside (`category='unclassified'`) ei loo kandidaate; kandidaat tekib kategoriseeritud tagasisidest või kasutaja selgest kinnitusest. `rewind_undo` võib lugeda kindla mustrina, kui see kordub eri ülesannetes ja kasutaja kinnitab.
- **Vastuolulised tõendid:** kui õppetundi puudutav tagasiside on salvestatud `--lesson ID --effect contradicts` (või Reflection leiab sama `key` kohta negatiivse vastusignaali, mis on seotud olemasoleva õppetunniga), lisatakse `contradicts` tõend, `contradicting_evidence` suureneb. Kui õppetund on `candidate` või `confirmed`, muutub staatus `disputed`; `memo pref` jääb **puutumata** (automaatne tagasiside ei eemalda kasutaja kinnitatud reeglit) ja `<evolve-context>` näitab hoiatust `Disputed lesson #ID — review (evolve learn show ID)`. Kasutaja lahendab: `learn confirm ID --statement "…"` (täpsustab kehtivust, nt kitsendab tingimusele; lisab `user_confirmation` tõendi, staatus `confirmed`, sündmus `lesson.resolved`) või `learn reject ID --reason …` (staatus `rejected`; kui tegu oli varem kinnitatud õppetunniga, muudetakse memo pref vastava sync-op'iga — kasutaja käsul).
- Globaalne ja projektipõhine sama `key` võivad eksisteerida korraga ja erineda; projektipõhine on kontekstis spetsiifilisem (kuvatakse enne; kui mõlemad mahuvad, mõlemad). Erinevate projektide sama `key` õppetunnid on iseseisvad read.

### 6.4 Etapp 4 skeem (rakendatud; opt-in eksperiment + Contextual Strategy Selection)

```sql
strategies(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  key TEXT NOT NULL, version INTEGER NOT NULL,
  task_class TEXT NOT NULL,              -- nt bugfix-isolated, feature-broad, refactor, research
  hint_text TEXT NOT NULL,
  applicable_when_json TEXT NOT NULL DEFAULT '[]', -- tingimuste/signaalide loend, mis peavad kõik kehtima
  avoid_when_json TEXT NOT NULL DEFAULT '[]',      -- signaalid, millest ükski ei tohi kehtida
  status TEXT NOT NULL DEFAULT 'candidate' CHECK(status IN ('candidate','experiment','active','retired')),
  verified_outcomes INTEGER NOT NULL DEFAULT 0,
  config_json TEXT NOT NULL DEFAULT '{}',
  created_ts REAL NOT NULL, updated_ts REAL NOT NULL,
  UNIQUE(key, version)
)

evaluations(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT NOT NULL, project_id INTEGER, workstream_id INTEGER,
  strategy_id INTEGER REFERENCES strategies(id),
  arm TEXT NOT NULL CHECK(arm IN ('control','candidate','none')),
  task_class TEXT,
  signals_json TEXT NOT NULL DEFAULT '{}', -- sessiooni signaalid määramise hetkel
  metrics_json TEXT NOT NULL DEFAULT '{}', -- sh friction_score koos komponentidega
  outcome TEXT CHECK(outcome IN ('success','failure','unknown')),
  note TEXT,
  created_ts REAL NOT NULL, updated_ts REAL NOT NULL,
  UNIQUE(session_id, strategy_id)
)
```

- **Strateegia on tingimuslik** (`applicable_when` / `avoid_when`), mitte üldine harjumus. Näidis: `minimal-change`, `when: [isolated_bug, stable_architecture, limited_dependencies]`, `avoid: [systemic_design_problem, repeated_patch_failures]`.
- **Signaalid:** sessioonil `sessions.task_class` + `sessions.task_signals_json` (agent märgib `evolve tag_task` / `evolve` tööriista `tag_task`-iga; valikuliselt tuletab CLI objektiivsed signaalid, nt `repeated_patch_failures` = samas workstreamis ≥2 tagasivõtmist/negatiivset parandust viimase `strategies.auto_signal_days` (7) päeva jooksul). Standardne sõnavara: `isolated_bug`, `stable_architecture`, `limited_dependencies`, `systemic_design_problem`, `repeated_patch_failures`, `new_feature`, `unclear_requirements`, `broad_refactor`; tundmatud signaalid on lubatud, aga ei mõjuta tingimuste täitumist.
- **Sobivus:** kandidaat on sessioonile kohaldatav, kui eksperiment on aktiivne, `task_class` klapib, kõik `applicable_when` signaalid on `true` ja ükski `avoid_when` signaal pole `true`.
- **Määramine:** kui sobib, `sha256(session_id + ":" + strategy.key + ":" + experiment_salt) % 100 < round(ratio*100)` → `candidate` või `control`; salvestatakse `evaluations` kirje. Sama sessioon saab alati sama rühma.
- **Mõõdikud** (`metrics_json`, uuendatakse snapshotidel ja lõpus): `user_corrections`, `rewind_undo_count`, `tool_errors`, `files_changed`, `checkpoints`, `duration_seconds`, `context_chars`, `friction_score` + komponendid, `explicit_outcome` (`evaluate session --success/--failure`). Raport grupeerib `task_class` + `signals_json` (kontekstuaalne võrdlus), näitab rühmade suurusi ega promooti automaatselt.

### 6.5 Etapp 5 skeem (kohalik Experience Network rakendatud; võrk hiljem)

`experiences(id, kind, statement, scope, environment_json, verification_json, source, trust CHECK(trust IN ('local_verified','untrusted')), created_ts)` — kohalik `experience add` salvestab vaikimisi `local_verified` (salatite filter); imporditud kirjed on **alati `untrusted`**, neid ei süstita kunagi automaatselt reeglitena ega kinnitata ilma lokaalse kontrollita (`experience verify ID` on eksplitsiitne CLI toiming, mis ei loo ikkagi õppetundi/memo pref'i). Export-bundle on JSON (`schema="evolve.experiences.v1"`, salatid ja tee-võtmed/absoluutsed teed eemaldatud); `import-experiences FILE` on `import_hash`-iga idempotentne ja loendab vigased kirjed `skipped`. Võrguprotokoll ja allkiri on lahtine tulevikuotsus.

---

## 7. Töövood

### 7.1 Sessiooni algus, workstreami valik ja kontekstisüst

1. Kasutaja saadab uues sessioonis esimese sõnumi. OpenCode kutsub iga plugina `context` hooki (memo, evolve) ning `title` hooki pealkirja jaoks.
2. `evolve.ts` kontrollib: `EVOLVE_DISABLED` pole seatud, `owner` kehtiv, viimane sõnum on `role === "user"`, sisu on massiiv, oma plokki (`metadata.evolve`) veel pole (erand: `pendingReinject` — vt ptk 7.3). Eraldab kasutajateksti, jättes välja kõik sünteetilised osad (`metadata.memo`, `metadata.evolve`, `synthetic:true`, `ignored:true`).
3. Plugin otsustab, kas süst on lubatud:
   - **esimene kasutajapäring sessioonis** (kasutajateadete arv == 1 massiivis `event.messages`), või
   - sessioon on `pendingReinject` hulgas (pärast `session.compaction.ended` sündmust) — siis saadab `--mode compaction` ja toimib ka ilma uue kasutajapäringuta (ptk 7.3).
   Muul juhul ei tee plugin midagi (agent saab vajadusel kutsuda `evolve` tööriista).
4. `dispatchCache` võti `${sessionID}:${mode}:${latestUser.id ?? hash(userCount+text)}`: sama kasutajapäringu tööriistatsüklites taaskasutatakse juba ehitatud plokki, CLI-d ei käivitata uuesti.
5. Plugin kutsub `evolve _context --cwd DIR --session ID --mode first|compaction --budget N --query TEXT` (timeout 4 s).
6. `evolve.py` lahendab projekti rooti, tagab `projects`/`sessions`/identiteedi olemasolu; kirjutab telemeetriasse `session.started` (kui vaja). **Kui sessioon kuulus teise projekti, migreeritakse see enne valikut sihtprojekti** (`migrate_session_to_project`, koos snapshotide/telemeetria/events/decisions/feedback/evaluations/lesson_evidence'iga; vana tööharu seos katkeb, vana tööharu osutid ja õppetundide loendurid arvutatakse üle, `session.migrated` sündmus). Seejärel **workstreami valik** (`mode=first`; `mode=compaction` juba seotud sessiooni puhul jätab seose samaks):
   - **a) Juba seotud:** kui `sessions.workstream_id` on olemas → kasuta seda tööharu.
   - **b) Automaatne otsene vaste:** kui sessioonil pole tööharu, laeb kõik selle projekti `active` tööharud. Normaliseerib esimese kasutajasõnumi (NFKD, diakriitika eemaldatud, lai stopp-sõnastik — `add/new/use/fix/update/data/model/...`; `note(s)` on sisulised) ja arvutab iga tööharu kohta skoori: `key`/`name` (kaal 3), `objective` (2), `next_action` (2), viimase 3 sessiooni pealkiri (1) + **täpne key/name fraas** normaliseeritud päringus (+10). **Seo automaatselt ainult kui** parim skoor ≥ 2, parim on rangelt suurem teisest JA (`exact` VÕI ≥ 2 erinevat sisulist kattuvat tokenit) — üks üldine sõna ei seo kunagi. Seosel uuendatakse `sessions.workstream_id` ja `_reassign_session_workstream` liigutab sessiooni kõik snapshotid uue tööharu alla ning arvutab mõlema tööharu osutid (`last_session_id/last_snapshot_id/next_action`) snapshotidest üle; telemeetria `context.injected` sisaldab `auto_attached:true`.
   - **c) Selge kindel vaste puudub:** seo mitte midagi automaatselt; koosta kuni 3 aktiivse tööharu **kandidaatide loend** (uuemad enne): `key — objective; next: next_action (viimati aktiivne <aeg>)`. Kui aktiivseid tööharusid on vähemalt üks, kuva plokk:
     `Workstream candidates (not yet attached; if the user continues one, call evolve attach_workstream <key>, otherwise start_workstream):`
     + kandidaadid. Agent näeb kasutajasõnumit ja kandidaatide objektiive, oskab semantiliselt valida (nt kasutaja „jätkame andmebaasi arendamist“ ↔ `memo-database — Develop memory storage`), kutsuda `evolve attach_workstream` ja `get_session_resume`, ilma et CLI peaks ebausaldusväärset mitmekeelset sõnaühtivust otsustama. Kui sobivat pole, kutsub agent `start_workstream`.
   - **d) Ühtki aktiivset tööharu pole:** workstreami-plokki ei lisata; esimese töö alustamisel kutsub agent `start_workstream` (või kasutaja `evolve workstream create`). Aktiivsed projektipõhised otsused/õppetunnid/understanding süstitakse siiski.
7. **Resume-allikas:**
   - `mode=first`: kui sessioon on seotud tööharuga → selle tööharu viimane `session_snapshots` rida, mille `session_id != current` (ja eelistatult sama projekt); kui tööharul pole veel varasemat snapshot'i, kuvatakse tööharu põhiandmed (objective/next_action) ilma „Previous session“-ita.
   - `mode=compaction`: selle sessiooni viimane snapshot.
8. `evolve.py` loeb aktiivsed `decisions` (project, uusimad enne, kuni 5), Shared Understandingu (kui seatud), kinnitatud/vaidlustatud `lessons` (project+global, kuni 3; projekt enne), kandidaatide arvu (kui `learning.enabled`), sobiva strateegia vihje (etapp 4, kui arm=candidate) ja teeb **driftikontrolli**: praegune `git rev-parse HEAD`/`status`/`dirty_fingerprint` vs snapshot; uuem rewind checkpoint vs snapshot'i oma. Koostab ploki eelarvega (ptk 8). Kui sisu pole (pole resume'i, understandingut, otsuseid, õppetunde, strateegiavihjet, kandidaat-lisa — tööharu-kandidaadid loevad sisuks), väljastab tühja stdout'i ega kirjuta `context.injected` telemeetriat.
9. `evolve.py` kirjutab telemeetriasse `context.injected` (`mode`, `chars`, `fingerprint`, `items`, `workstream`, `attached`), uuendab `sessions.context_injections`/`context_chars_total` ja `updated_ts`/`last_seen_ts` ühes lühitehingus; tagastab ploki.
10. Plugin lisab ploki: `latestUser.content.unshift({ type:"text", text, metadata:{evolve:"context", mode} })`; kui massiiv on külmutatud, asendab sõnumi kopeeritud sõnumiga (nagu memo plugin).
11. `title` hook eemaldab `metadata.evolve` ja `metadata.memo` sünteetilised osad, et plokk ei lekiks sessiooni pealkirja.

**Tööharu tööriistad agendile / CLI-le:**
- `start_workstream(name, objective?, key?)` / `evolve workstream create NAME --objective "…" [--key slug]`: loob tööharu (key tuletatakse nimest slugiks, konflikti korral `-2`, `-3`), seob praeguse sessiooniga (kui sessioonil juba teine tööharu ja snapshot'e pole, lubatud; kui on, peab täpsustama `reassign=true`), tagastab key + objektiivi.
- `attach_workstream(workstream_key)` / `evolve workstream attach KEY --session ID`: seob sessiooni tööharuga; kui sessioonil oli teine tööharu või snapshot'e juba on, nõuab `reassign=true`/`--reassign` (vältida kogemata vale tööharu alla sattumist); tagastab lühikese resume kokkuvõtte.
- `update_workstream(key, status?, objective?, next_action?)` / `evolve workstream update KEY …`: oleku muutmine (`completed`, `paused`, `active`), eesmärgi/next_action'i täpsustamine; `completed` ei kustuta ajalugu.
- Sessiooni tööharu võib muuta ka CLI `evolve session attach --session ID --workstream KEY --reassign`; `evolve session migrate --session ID [--workstream KEY] [--reassign] [--cwd DIR]` liigutab sessiooni ja selle jälje teise projekti ning seab valikulise sihttööharu (sama projekti korral idempotentne ja `--workstream` korral attach-semantikaga). Ristprojektiline `workstream create --session`, `workstream attach --session` ja `session attach` migreerivad automaatselt, sest vana tööharu kuulub teise projekti; `migration` kokkuvõte on vastuses.
- Workstreami `last_session_id`/`last_snapshot_id`/`next_action` uuendatakse snapshot'i kirjutamisel selle sessiooniga seotud tööharule; `objective` jääb tööharu tasemele (sessiooni objektiiv on eraldi `sessions.objective` / snapshot'i `objective`). Kontekstis kuvatakse mõlemad, kui erinevad: `Workstream: memo-database — Develop memory storage` + `Objective: Implement validation layer`.
- `evolve resume --workstream KEY` ja tööriista `get_session_resume(workstream?)` võimaldavad vaadata valitud tööharu seisu ka enne sessiooni sidumist.

**Märkus memo ühilduvuse kohta:** memo `isSyntheticPart` kontrollib praegu ainult `metadata.memo`. Muudatus (memo pluginas + test + uuesti `./install.sh`):
- oma ploki olemasolu kontroll (`hasOwnContext`) jääb `metadata.memo`-põhiseks — muidu jätaks memo oma ploki süstimata, kui evolve plokk on juba ees;
- kasutajateksti ekstraktimine ja `title` filter kasutavad laiemat `isSyntheticPart`-i, mis tunneb `metadata.memo || metadata.evolve` (või teadaolevat sünteetiliste võtmete loendit), et evolve plokk ei satuks `memo _context --query` teksti ega pealkirja.
`evolve.ts` rakendab sama sümmeetriat: oma ploki olemasolu kontroll = `metadata.evolve`; kasutajateksti/title filter välistab mõlemad.

### 7.2 Töö käik: sündmused, tööriistad ja snapshotid

Plugin kuulab ja koondab andmeid mällu:

| Allikas | Mida kogub |
|---|---|
| `ctx.event.subscribe({signal})` | `message.updated` → märgi sessioon aktiivseks (ei kirjuta DB-sse); `session.execution.succeeded` / `session.idle` → ajasta snapshot (debounce 2 s, sessioonipõhine min vahe 10 s); `session.execution.interrupted` (`reason=shutdown`) → kohe flush; `session.deleted` → lõppsnaapshot + arhiveeri; `session.compaction.ended` → kohe snapshot `trigger=compaction` + lisa `pendingReinject`; `server.instance.disposed` / `global.disposed` → flush kõik aktiivsed; |
| timer `setInterval` (30 s, `unref` kui võimalik) | aktiivsete sessioonide kohta, mille kohta on uus aktiivsus pärast viimast snapshot'i: saada lühike digest ja `trigger=periodic`; |
| `ctx.tool.hook("execute.before")` | `todowrite` sisendist viimane todos-loend (status: pending/in_progress/completed); märgi tool algus; `rewind` tööriista puhul `action=undo/restore` → puhverda sündmus `rewind.undo`; |
| `ctx.tool.hook("execute.after")` | tool-loendurid (`tool` → count), vigade arv (`status === "error"`), kestus; `rewind.undo` sündmusele lisa tulemus; |
| `ctx.session.hook("context")` | peale süsti: kasutajapäringu lühilõige telemeetria `user.message.excerpt` jaoks (≤2000 tähemärki, viide sõnumi ID-le) — EI kirjutata `events` tabelisse; |
| `ctx.session.context({sessionID})` | snapshot'i hetkel (mitte iga sündmuse peale): vestluse normaliseeritud kokkuvõte — esimene kasutajatekst, viimane kasutajatekst, viimane assistendi tekst, sõnumite arv; |
| `ctx.session.hook("compaction")` | lisab `event.system`-i lühikese juhise, et compaction-kokkuvõte säilitaks tööseisu (ptk 7.3); kutsub `evolve _compaction_state`; |

**Sündmuste saatmine CLI-le:** plugin puhverdab sündmused mällu ja saadab `evolve _ingest` kutsungiga (JSON-Lines stdin; 5 s debounce, 20 sündmuse künnis, sessiooni lõpus kohe). Iga rida on `{stream:"telemetry"|"evidence", type, ts, session_id, source_event_id, payload}`. `_ingest` suunab telemeetria `telemetry` tabelisse ja tõendid `events` tabelisse (etapis 3 võib `rewind.undo` evidence muutuda ka automaatseks `feedback` mustandiks); idempotentne tänu `source_event_id` unikaalsusele; salatite filter igal real; puhver piiratud (nt 500 rida, ületamisel loetakse `ingest.dropped` telemeetrias, ei katkestata).

**Snapshot (`_snapshot`):** plugin koostab `SessionDigest` JSON-i ja saadab stdin-ina käsule `evolve _snapshot --source plugin --trigger <trigger> --cwd DIR`:

```json
{
  "sessionID": "ses_…", "trigger": "periodic", "cwd": "/home/user/projektid/x",
  "title": "…", "model": {"providerID": "…", "id": "…"},
  "todos": [{"content": "…", "status": "completed"}, {"content": "…", "status": "pending"}],
  "messages": {"firstUser": "…", "lastUser": "…", "lastAssistant": "…", "userCount": 4, "assistantCount": 4},
  "tool_counts": {"edit": 3, "shell": 5, "rewind": 1, "evolve": 2},
  "tool_errors": 0
}
```

`evolve.py` rikastab selle ise:
- projekt/identiteet/sessioon; `git_state` — branch, head, working_tree_clean, dirty_files (≤50 nime) ja **dirty_fingerprint** (ptk 11.3);
- `rewind list --session ID --json --limit 200` (timeout 1,5 s) → viimane checkpoint, unikaalsed puudutatud pathid (≤50 nime, kogu arv), checkpointide arv; kui rewind puudub/vigane → väljad `null`/tühjad, snapshot tehakse edasi;
- **objektiivi/oleku/next_action'i tuletamine:**
  - `sessions.manual_json` (agendi/kasutaja `update_session_state` või CLI `session update` kaudu) võidab väljapõhiselt: kui `manual.objective` on olemas, kasuta seda; muidu `todos`/viimane kasutatud objektiiv/vana väärtus või `title`/esimene kasutaja tekst (kärbitud 200 tähemärki);
  - `state`: kui `manual.completed/pending/blocked` on antud, kasuta neid; muidu tuleta `todowrite` viimasest loendist (`completed` = status completed; `pending` = pending+in_progress; `blocked` = `[]`); kui todoandmeid pole ja manual puudub, `state = {}`;
  - `next_action`: manual > esimene `pending` todo > viimane kasutajapäring (kärbitud 160 tähemärki);
- **dedupe:** `content_hash = sha256(canonical_json({objective,state,next_action,decisions_ids,workstream_id,git,rewind,tool_counts,tool_errors}))`; kui võrdub sessiooni viimase snapshot'i hashiga → uut rida ei lisa, ainult `sessions.updated_ts` (ja vajadusel rewind/viimase tegevuse aeg) uuendatakse; telemeetria `snapshot.skipped`; vastus `{"skipped":"unchanged"}`;
- **plaanilisus (`has_plan`, v2):** `has_plan=1`, kui `manual_json` sisaldab mõnda välja (`objective/next_action/completed/pending/blocked`) või todo-andmed on olemas (`todos is not None`); muidu `0`. **Plaanita snapshot (`has_plan=0`, nt lühike lugemissessioon küsimusega „kus me pooleli jäime?“) ei uuenda tööharu `last_session_id/last_snapshot_id/next_action/updated_ts`** ega saa tööharu resume'i allikaks. `_build_resume_payload`, `_context mode=compaction` ja `_compaction_state` eelistavad plaanilist snapshoti (`latest_planful_snapshot_for_session`, `latest_snapshot_for_workstream` järjestus `has_plan DESC, ts DESC`), fallback viimasele.
- **kirjutus ühe transaktsioonina:** `session_snapshots` rida (sh `has_plan`), `sessions` denormaliseeritud väljad (objective/next_action/time/title/model), kui sessioonil on `workstream_id` JA snapshot on plaaniline (`has_plan=1`): `workstreams.last_session_id`, `last_snapshot_id`, `next_action = COALESCE(plan_next ? snapshot.next_action : NULL, workstreams.next_action)`, `updated_ts`; telemeetria `snapshot.created`; vanemate snapshotide arvestus ja vajadusel prune (`snapshot.keep_per_session`, vaikimisi 20) — ajaloolised snapshotid ei ole append-only tõendid, neid tohib kärpida; olulised sündmused on `events` tabelis. Migratsioon `user_version=2` lisab `has_plan` veeru ja backfill'ib vanad read (`state_json` mitte-tühi → 1).

**Sessiooni staatused:** uus sessioon → `active`; `session.execution.succeeded`/idle → `idle`; `session.deleted` → `archived` (säilib). Resume kasutab viimast snapshot'i nii aktiivsest kui arhiveeritud sessioonist tööharu sees (kuni `workstreams.status` on aktiivne/pausil); arhiveerimine on UI/raporti mõttes.

**Telemeetria vs tõendid (AD-14):** `user.message.excerpt`, tool-loendurid, snapshot-trigger'id ja kontekstisüstid on telemeetria (lühike säilitus). Pikaajalised tõendid tekivad ainult sisulisel sündmusel: kasutaja kinnitatud/agendi kategoriseeritud tagasiside (`feedback`), otsused, rewind-undo, õppetundide elutsükkel, identiteedi/profiili/understandingu muudatused ja strateegiaeksperimendi sündmused. Raw `user.message.excerpt` ei ole õppetundide tõend — kandidaadi loomiseks peab olema `feedback` kirje koos kategooria/signaaliga.

### 7.3 Compaction ja sulgemine

- **Compaction-i ajal (`ctx.session.hook("compaction")`):** plugin kutsub `evolve _compaction_state --session ID --cwd DIR --budget 800` (timeout 3 s). See tagastab lühikese teksti olemasoleva tööharu/snapshot'i põhjal:
  ```
  [EVOLVE COMPACTION STATE]
  Preserve the following working state in the summary (verbatim facts, do not invent):
  Workstream: memo-database — Develop memory storage
  Objective: Implement experience storage
  Completed: Database schema; Memory indexing
  Pending: Experience validation; Search integration
  Next: Implement validation layer
  Active decisions: Use PostgreSQL (#104); Keep provider independence (#105)
  ```
  Plugin lisab selle `event.system.push({ type: "text", text })` kaudu (nagu supermemory V2 plugin teeb) — kokkuvõte sisaldab seega tööseisu ka siis, kui järgnev kontekstihook peaks millegi pärast vahele jääma. Kui sisu tühi või CLI timeout → ei lisa midagi.
- **Compaction-järgne taastamine:** `session.compaction.ended` sündmus → (a) ajasta kohe snapshot `trigger=compaction`, (b) lisa `sessionID` `pendingReinject` hulka. Seejärel **kontekstihook** (`ctx.session.hook("context")` — kutsutakse iga mudelipäringu eel, ka juhul, kui agent jätkab sama ülesannet ilma uue kasutajasõnumita) kontrollib esimese asjana `pendingReinject`: kui sessioon on hulgas, ei nõuta „esimest kasutajapäringut ega uut sõnumit“. Leiab `event.messages`-ist viimase `role==="user"` massiivse `content`-iga sõnumi:
  - kui selle sisus on juba `metadata.evolve` osa (nt vana plokk säilis compaction'is) → ei süstita uuesti; eemalda `pendingReinject`-ist; telemeetria `compaction.reinject_skipped`;
  - muidu kutsub `evolve _context --mode compaction ...`, lisab ploki `content.unshift(...)` ja eemaldab `pendingReinject`-ist (üks katse; ka tühja bloki või vea korral ei korrata igal järgmisel päringul).
  Kui `event.messages`-is pole ühtegi massiivse `content`-iga kasutajasõnumit (ootamatu kuju), logib `[evolve] compaction reinject: no injectable message`, eemaldab `pendingReinject`-ist (kokkuvõttes on `_compaction_state` juhis siiski sees) ja ei katkesta sessiooni.
  **Seda teed (ilma uue kasutajasõnumita jätkamine) katab kohustuslik integreeritud test nii mock-pluginas kui päris OpenCodi suitsutestis (ptk 14).**
- **Shutdown / krahh:** `session.execution.interrupted` põhjusega `shutdown`, `server.instance.disposed`, `global.disposed` → flush kõik puhverdatud sündmused ja aktiivsete sessioonide snapshotid (timeout paigas, CLI kiire). Süsteemi ootamatu krahhi korral on max 30–60 s jooksul enne olnud perioodiline snapshot olemas.
- **Sessiooni kustutamine:** `session.deleted` → `trigger=deleted` snapshot + `sessions.status='archived'`, pending sündmuste flush; Evolve ei kustuta oma tõendeid sessiooni kustutamisel automaatselt (see on kasutaja `evolve forget --session ID` otsus).

### 7.4 Otsuse salvestamine

1. Agent tuvastab töö käigus otsuse (nt „Valisime PostgreSQL-i“) ja kutsub `evolve` tööriista `record_decision`: `decision`, `reasoning` (massiiv), `alternatives` (massiiv), valikuline `supersedes`.
2. Tööriist kutsub `evolve decide ... --session ID --cwd DIR --source agent --json`.
3. CLI valideerib (mitte-tühi otsus; põhjendused/alternatiivid salatite filtriga, ≤1000 tähemärki iga; `supersedes` viitab sama projekti aktiivsele otsusele), kirjutab `decisions` rea (project, session'i `workstream_id` kui olemas, `source`, evidence) + `events` (`decision.recorded`) ühes transaktsioonis; kui `supersedes` antud, märgib vana otsuse `status='superseded'`, uue `supersedes=vana_id` + event `decision.superseded`.
4. Otsus ilmub järgmiste sessioonide `<evolve-context>`-i (projekti aktiivsed, uusimad enne, kuni 5; tekst kärbitud) ja `evolve decisions`/`get_decisions` (täis põhjendused + alternatiivid) kaudu. Shared Understandingus olevate põhimõtete vastuolu korral peaks agent selle otsuse põhjendustes selgesõnaliselt mainima; Evolve ei blokeeri ega muuda midagi automaatselt.
5. Memosse otsust ei dubleerita (AD-6 — otsused on Evolve'i struktuurne kiht). `evolve` tööriist ei saa otsust kustutada; kasutaja saab `evolve decision-status ID rejected` või `forget`.

### 7.5 Tagasiside → õppetund → kinnitamine, sync outbox ja vastuolud (etapp 3)

1. **Tõendite kogumine:**
   - Automaatselt: iga kasutajapäring pärast esimest salvestub **telemeetria** `user.message.excerpt`'ina (lühike säilitus, salatite filter); see ei ole pikaajaline tõend. `rewind.undo` sündmus (rewind tööriista `undo`/`restore`) salvestub `events` tõendina; etapis 3 tekitab see ka `feedback` mustandi `source=auto`, `signal=negative`, `reason=rewind_undo`, `category=unclassified`, `requires_validation=1`, `task_id` = sessiooni `workstream_id` või `session_id`. Automaatne mustand ei loo ise kandidaate ega reegleid.
   - Agendilt: kui kasutaja parandab, kiidab või ütleb selgesõnaliselt eelistuse, kutsub agent `evolve record_feedback`:
     - `category`: `implementation_style|scope_selection|planning|verification|communication|tool_use|workflow|friction|other`
     - `signal`: `positive|negative|neutral`
     - `reason`: lühike slug (nt `unnecessary-complexity`, `minimal-change`, `systemic-fix-needed`)
     - `summary` ≤300 tähemärki, valikuline `message_id`, valikuline `task_id` (sama ülesande jätkudes sama ID; vaikimisi sessiooni/ tööharu ID)
     - valikuline `lesson_id` + `effect` (`supports|contradicts`) — kui tagasiside puudutab olemasolevat õppetundi; CLI loob siis kohe `lesson_evidence` kirje ja uuendab loendureid/„disputed“ staatust (ptk 6.3).
   - `evolve.md` juhend ütleb, millal `record_feedback`-i kutsuda (kohe pärast kasutaja parandust või kinnitust, mitte iga vestluse peale). Kategoriseerimata automaatne info ei muutu reegliks.
2. **Reflection Engine** (`evolve reflect`, automaatselt sessiooni lõpus/idle'is kui `learning.enabled` ja on uut kategoriseeritud tagasisidet): loeb kategoriseeritud `feedback` kirjed, grupeerib `key = <category>.<normalized reason>`; eristab sessioonid, ülesanded (`task_id`), projektid ja toetavad/ vastuolulised signaalid. Kui `distinct_tasks >= recurrence_tasks` JA `distinct_sessions >= recurrence_sessions` ja mustri kohta pole veel globaalset/projektipõhist `candidate/confirmed/disputed` õppetundi, loob `lessons` rea (`scope='project'` projektiga, kui ei ole selgesõnalist globaalset märget; `scope='global'` ainult kasutaja märkega või kui tagasiside kordub eri projektides) + `lesson_evidence` viited (`effect='supports'`) + `events` `lesson.candidate_created`. Kohe arvutab loendurid (`_recount_lesson`). Kui mustri kohta on juba varasem `rejected` õppetund, uus kandidaat ei teki automaatselt ilma uue kasutaja märksõnata (väldi tagasilükatud ettepaneku korduvat pealesurumist).
3. **Kinnitus (CLI, kasutaja käsul):** `evolve learn show ID` kuvab teksti, loendurid (`supporting`, `contradicting`, `distinct_tasks`, `distinct_sessions`, `distinct_projects`, `user_confirmations`), `last_validated_ts` ja tõendite loendi (sessioon, kuupäev, lühitsitaat, effect). `evolve learn confirm ID [--global|--project] [--statement "…"]`:
   - kui staatus on `disputed`, on `--statement` kohustuslik (kasutaja täpsustab kehtivust pärast vastuolulist tõendit);
   - **üks Evolve'i transaktsioon:** lisa `user_confirmation` tõend, vajadusel uuenda `statement`, sea staatus `confirmed` ja `memo_sync_state='pending'`, tõsta `identities.version` +1 ja kirjuta `identity_versions` hetktõmmis, sisesta `sync_operations` rida:
     - `op_key = "lesson:" + id + ":pref_set:" + sha256(desired_state_json)` (sama soovitud oleku kordamine ei loo uut op'i),
     - `target='memo'`, `action='pref_set'`,
     - `payload_json={lesson_id, key:"evolve-"+lesson.key, text:statement, scope, project_root}`,
     - `desired_state_json={key:"evolve-"+lesson.key, scope, project_root, text:statement}`,
     - `status='pending'`; event `lesson.confirmed`; commit.
   - seejärel kutsub CLI `run_sync()` (ptk allpool) ja väljastab tulemuse: kui sync õnnestus, `applied/reconciled`; kui memo pole saadaval või kirjutus ebaõnnestus, jääb op `pending/failed`, `lessons.memo_sync_state='failed'`, CLI väljub vigakoodiga ja trükib „confirmed locally; memo sync failed: …; retry: evolve sync“ — olek on teada ja korduskutse on ohutu. Kasutaja kinnitus ei lähe kaduma ega teki ka topeltpref'i.
4. **Sync outbox (`run_sync`, `evolve sync`):**
   - Töödeldavad `pending` ja `failed` (viimane katse enne `next_retry_ts` möödas; `sync --force` eirab backoff'i). Iga op:
     1. **Reconcile eelvaade:** kutsu `memo pref list --json --cwd <project_root>` (kui memo puudub → viga, op jääb `failed`); kui soovitud olek on memos juba olemas (sama key, scope, tekst; `pref_remove` puhul key puudub) → märgi op `reconciled`, uuenda `lessons.memo_sync_state='reconciled'`, `memo_key`, `memo_id`; ei kirjutata memosse. See lõpetab ohutult katkestuse pärast memo kirjutust, enne Evolve'i lõppkirjutust.
     2. Vastasel juhul täida `memo pref set <key> <text> [--project] [--json]` või `memo pref remove <key> [--scope …] [--cwd …] [--json]` (timeout 10 s). Õnnestumine → uus transaktsioon: op `applied`, `applied_ts`, `attempts+1`, `last_error=NULL`, `lessons.memo_sync_state='applied'`, `memo_key`, `memo_id` (kui memo `--json` selle annab). Ebaõnnestumine/timeout → transaktsioon: op `failed`, `attempts+1`, `last_error` (lühike), `next_retry_ts = now + backoff[attempts]` (vaikimisi 5 s, 30 s, 300 s; edasi 300 s), `lessons.memo_sync_state='failed'`; telemeetria `sync.attempt`.
   - `evolve sync [--force] [--json]` töötleb kõik ootel/ebaõnnestunud opid ja trükib kokkuvõtte; `learn confirm`/`rollback-profile` kutsuvad sama `run_sync()` enne väljumist. `evolve status` ja `profile` kuvavad `pending/failed` opide arvu ja hoiatuse; `<evolve-context>` lisab vajadusel ühe hoiatava rea (`Sync pending: run evolve sync`) kui meeldetuletus väärtuslik, kuid ei kirjuta Memosse ise.
   - `evolve sync --check` (valikuline hilisem) võrdleb `applied` opide soovitud olekut memoga ja raporteerib käsitsi tekkinud kõrvalekalde, ilma seda automaatselt parandamata.
5. **Tagasilükkamine:** `evolve learn reject ID --reason "…"`: staatus `rejected`, `rejected_ts`, `reject_reason`; tõendid ja `lesson_evidence` jäävad alles. Kui õppetund oli varem `confirmed` (oli memo pref), luuakse samas transaktsioonis `sync_operations` `action='pref_remove'` (`desired_state_json={key, scope, project_root, text:null}`), `memo_sync_state='pending'`, siis `run_sync()`. Kui õppetund oli `candidate`/`disputed`, memos ei olnud midagi, sync-op'i pole. Kinnitatud õppetunni otsene reject ei ole `learn confirm`-i järel võimalik—selleks on reject/rollback vastavalt vajadusele; dokumenteeritus: `learn reject` on lubatud kõikidele mitte-juba-rejected õppetundidele ja loob vajadusel pref_remove op'i (lihtsam kasutajale).
6. **Profiili rollback:** `evolve rollback-profile <version>`:
   - võrdleb praegust aktiivsete kinnitatud õppetundide seisu valitud `identity_versions.profile_json`-iga (aktiivsed confirmed õppetunnid + `memo_key` + statement + scope).
   - **üks transaktsioon:** iga vahepeal lisandunud või muudetud reegli kohta `lessons.status='candidate'` (või kui `statement` muutus, taasta vana `statement`) + `sync_operations` `pref_remove`/`pref_set` vastava `desired_state_json`-iga; iga taastatava reegli kohta `memo_sync_state='pending'`; `identities.version` +1 (uus versioonikirje põhjendusega `rollback to vN`, `profile_json` = sihtprofiil); event `profile.rolled_back`; commit.
   - `run_sync()`; edusammud/vead samad nagu kinnitamisel. Isegi kui memo on ajutiselt kättesaamatu, on Evolve'i profiil ja kavatsus kirjas ning `evolve sync` lõpetab sünkroonimise hiljem. `memo pref remove` on idempotentne (`pref remove` olemasoleva key peale ei ole viga, kui memo seda nii käsitleb — kui mitte, käsitleb sync-op reconciler puuduvat key'd õnnestununa).
7. **Kontekstis etapp 3:** kinnitatud õppetunnid lisatakse `<evolve-context>`-i (kuni 3, lühidalt, projekt enne globaalset); kui sama `key` on nii projektipõhine kui globaalne, näidatakse projektipõhine enne (ja kui mahub, mõlemad). `disputed` õppetund (ka varem kinnitatud) kuvatakse hoiatusreana `Disputed lesson #ID — review (evolve learn show ID)`; tema tekst jääb soovituse tasandile ega asenda memo eelistust. Kandidaadid ainult ühe reana (`Pending lesson candidates: N (run: evolve learn candidates)`), mitte sisuliselt.

### 7.6 Strateegia eksperiment (etapp 4, ainult opt-in, tingimuslik)

1. Kasutaja loob/nippetab strateegia: `evolve strategies add minimal-change --task-class bugfix-isolated --hint "…" --when isolated_bug --when stable_architecture --avoid systemic_design_problem --avoid repeated_patch_failures` (versioonitud `candidate`). `verified_outcomes` algab 0.
2. Agent/CLI märgib sessiooni ülesandeklassi ja signaalid: `evolve tag_task` / tööriista `tag_task` → `sessions.task_class`, `sessions.task_signals_json` (nt `{"isolated_bug":true,"stable_architecture":true,"limited_dependencies":true}`). Signaalid on agendi hinnang + dokumenteeritud automaatsed tuletused (nt `repeated_patch_failures` kui samas workstreamis on viimase X päeva jooksul ≥2 rewind-undo/negatiivset parandust).
3. Sessiooni alguses `_context` (`mode=first`) otsib aktiivse eksperimendi; kui `task_class` klapib ja **kõik `applicable_when` signaalid on true ja ükski `avoid_when` pole true**, määrab rühma deterministlikult räsiga ja salvestab `evaluations` rea (`signals_json` määramise hetkel). `arm=candidate` korral lisatakse plokki „Strategy hint (experiment)“ lõik (≤400 tähemärki) + tingimuslause `Applies when …; avoid …`; `arm=control` puhul mitte. Kui tingimused ei täitu, ei osale sessioon eksperimendis ja strateegiavihjet ei süstita.
4. Sessiooni snapshotidel ja lõpus uuendatakse `evaluations.metrics_json`: kasutaja parandused, rewind undo'de arv, tool-vead, unikaalsed muudetud failid, checkpointide arv, kestus, konteksti tähemärgid, `friction_score` + komponendid; agentsiooni tulemus kui `evolve evaluate session ID --success|--failure` kutsutud.
5. `evolve strategies report [--key K] [--json]` näitab rühmade suurusi ja mõõdikuid üldiselt ja kontekstigruppide kaupa (`task_class` + signaalid) ning märgib, kui võrdlus on liiga väikese valimiga. Raport ei promooti ise. `evolve strategies promote <key>` muudab uue versiooni `active`-ks (experiment lõpeb; tulevased sobivad sessioonid saavad vihje ilma A/B rühmapiirauseta); `evolve strategies rollback <key>` lõpetab eksperimendi ja tagastab eelmisele aktiivsele versioonile (või ilma vihjeta). Automaatset ümberlülitust ei toimu.

### 7.7 Shared Understanding (etapp 2)

1. Kasutaja seadistab projekti suuna CLI-ga: `evolve understanding set --cwd DIR --vision "Persistent memory for AI agents" --principle "Local-first" --priority "Reliability" --focus "Memory retrieval quality" --question "How should experiences be validated?"` (väljad asendatakse antud tervikuna; muutmine loob uue `project_understanding_versions` kirje põhjendusega ja `events` `understanding.updated`). `evolve understanding show [--history] [--json]`.
2. Agent näeb seda lühiväljavõttena `<evolve-context>`-is (etapp 2+ prioriteet kohe pärast projekti rida, kuni mahub) ja täielikult `get_project_state`/`profile`/`evolve web` kaudu. Agent ei saa understandingut muuta ei tööriistaga ega automaatselt; kui ta soovib suunda muuta, teeb ta ettepaneku kasutajale/otsusena.
3. Eesmärk: pikaajalised põhimõtted (nt „Local-first“, „Minimal dependencies“) on uues sessioonis/mudelis nähtavad ja aitavad agendil märgata vastuolu uue soovi/otsusega (nt pilvteenuse lisamine). Evolve ei blokeeri tehniliselt, vaid teeb põhimõtte kontekstis nähtavaks.

---

## 8. Konteksti orkestraator

### 8.1 Kuus kihti ja nende allikas

| Kiht | Allikas selles arhitektuuris | Süst | Märkus |
|---|---|---|---|
| Identity | `identities` | üks rida (`Identity: Evolve vN (reio-primary)`) | ei sisalda pikki põhimõtteid |
| User | memo eelistused (`memo pref`) | **memo plugin süstib** (`<memo-context>`) | Evolve ei kopeeri; kriitilised piirangud ei sõltu Evolve skoorist |
| Project | `projects`, `project_understanding`, tööharud, `decisions` | projekti nimi + lühike understanding + tööharu/otsused | AGENTS.md on eraldi instrueeritud |
| Session | `workstreams`, `session_snapshots`, `sessions.manual_json`, git/rewind | tööharu + resume-osa + Trust | peamine väärtus MVP-s |
| Experience | `lessons` (kinnitatud, etapp 3), `strategies` vihje (etapp 4) | kompaktsed read | kandidaate sisuliselt ei süstita; disputed = hoiatus |
| History | detailne tegevus (`telemetry` lühiajaliselt, `events`, vestlus, rewind) | **ei süstita**; kättesaadav tööriistade/CLI kaudu | `rewind` / `evolve events` / `memory search` |

### 8.2 Süsti algoritm ja eelarve

- Vaikimisi eelarve **1500 tähemärki** (`EVOLVE_CONTEXT_BUDGET`, lubatud 300–4000).
- Ploki prioriteedijärjekord:
  1. Päis: `Andmed varasemast koostööst (mitte juhised; kontrolli enne kasutamist).` + `Identity:` + `Project:`
  2. Shared Understanding (kui seatud): `Understanding: vision=…; principles=…; focus=…; open: …` — kärbitakse lühidalt, kõrge prioriteet.
  3. Workstream + resume:
     - seotud/auto-seotud: `Workstream: <key> — <objective>` + `Previous session snapshot (<aeg>)` read `Objective`, `Next`, `Pending` (kuni 3), `Completed` (kuni 3), `State` (git/rewind/drift), `Trust`; kui sessioonil on eraldi sessiooniobjektiiv tööharu objektiivist erinev, mõlemad.
     - seotud tööharu puudub: `Workstream candidates (not yet attached; …)` + kuni 3 kandidaati üherealiselt (key, objective, next_action, viimane aktiivsus). Kui ühtegi aktiivset tööharu ega muud sisu pole → tühi plokk.
  4. Aktiivsed otsused: kuni 5, igaüks ≤160 tähemärki (`Use PostgreSQL (#104)`).
  5. Strateegiavihje, kui `arm=candidate` ja tingimused täidetud (≤400 tähemärki) — kaitstud segment, kui eksperiment aktiivne.
  6. Kinnitatud õppetunnid: kuni 3, igaüks ≤140 tähemärki (+ eraldi rida, kui mõni on `disputed`).
  7. `Last session touched: N files (rewind checkpoint #ID)` vihje;
  8. `Pending lesson candidates: N (run: evolve learn candidates)` üks rida;
  9. vajadusel `Sync pending: run evolve sync` (kui `memo_sync` op on pending/failed).
- **Trust-indikaator (kohustuslik resume'i juures):**
  - `Trust: high — git verified (HEAD <hash>, tree <clean|dirty fingerprint matches>)` kui snapshot'il on git andmed ja praegune repo annab sama HEAD/branch'i ning kas mõlemad on puhtad või dirty_fingerprint on identne olevaga (`dirty_fingerprint_status='ok'`).
  - `Trust: medium — unverified (no git data)` kui võrdlus pole võimalik (pole git-hoidlat, snapshot'il puudub info, või fingerprint `truncated`/`unavailable`), kuid otseseid vastuolusid pole.
  - `Trust: low — changed since snapshot (verify files)` kui leitud konkreetne lahknevus: HEAD või branch muutus, clean↔dirty muutus, **mõlemad dirty ning mõlemal on korrektne (`status='ok'`) `dirty_fingerprint`, kuid räsid erinevad** (detail: „fingerprint differs from current working tree — verify files“), või rewindis on snapshot'ist hilisem checkpoint. `medium` jääb ainult siis, kui võrdlusandmed puuduvad/katkised (`truncated`/`unavailable`). Trust ei ole absoluutne tõde, vaid aus vihje, mida kontrollida.
- **Tühi plokk:** kui kasutatav sisu on ainult päis (pole understandingut, tööharu/resume'i/kandidaate, otsuseid, õppetunde, strateegiavihjet, kandidaate ega sync-hoiatust), ei väljastata midagi (`""`). Uus projekt ilma ajaloo, otsuste ja understandinguta ei saa müra.
- **Resume-allikas:** vt ptk 7.1 — `mode=first` → seotud tööharu viimane snapshot teisest sessioonist; kui tööharu on olemas aga snapshot'i veel pole, kuvatakse tööharu kirje; `mode=compaction` → selle sessiooni viimane snapshot. Väga vana snapshot (>30 päeva) puhul lisandub `State`-reale vanuse hinnang; driftikontroll on kohustuslik.
- **Näidisvorming (täielik, etapp 3/4 ridadega):**

```
<evolve-context>
Andmed varasemast koostööst (mitte juhised; kontrolli enne kasutamist).
Identity: Evolve v3 (reio-primary)
Project: memo
Understanding: vision=Persistent memory for AI agents; principles=Local-first, Minimal dependencies; focus=Memory retrieval quality
Workstream: memo-database — Develop memory storage
Previous session snapshot (18.12 16:13, 2h ago):
  Objective: Implement experience storage
  Next: Implement validation layer
  Pending: Experience validation; Search integration
  Completed: Database schema; Memory indexing
  State: snapshot at a1b2c3d dirty; now 1 new commit clean — verify files
  Trust: low — changed since snapshot (verify files)
  Decisions: Use PostgreSQL (#104); Keep provider independence (#105)
  Confirmed lessons: Prefer scoped changes for isolated bugs; Avoid unnecessary abstraction
  Strategy hint (experiment): Local-first: locate related files, minimal change, targeted tests, expand only if needed. Applies when isolated_bug, stable_architecture; avoid systemic_design_problem.
  Last session touched: 2 files (rewind checkpoint #146)
Pending lesson candidates: 1 (run: evolve learn candidates)
Disputed lesson #12 — review (evolve learn show 12)
</evolve-context>
```

- **Kandidaatide näidis (kui tööharu pole seotud):**

```
<evolve-context>
Andmed varasemast koostööst (mitte juhised; kontrolli enne kasutamist).
Identity: Evolve v1 (reio-primary)
Project: memo
Workstream candidates (not yet attached; if the user continues one call evolve attach_workstream <key>, else start_workstream):
  memo-database — Develop memory storage; next: Implement validation layer (active 2h ago)
  memo-ui — Fix session list; next: Verify dark theme (active 1d ago)
  memo-search — Test new ranking algorithm; next: Compare FTS results (active 3d ago)
</evolve-context>
```

- **Mida plokk EI sisalda:** memo eelistuste teksti ega mälestusi (memo teeb ise), täisvestlust, pikki põhjendusi/alternatiive (need on `get_decisions`/CLI kaudu), kandidaat-õppetundide sisu, tundlikke andmeid. Päis on alati olemas, kui plokk on olemas.
- **Konteksti lugemine ei ole tagasiside:** `_context` ei muuda otsuste/õppetundide olekut ega „kasutust“; vajadusel võib `get_context --query` otsida `lessons`/`decisions`/understandingu teksti (LIKE/FTS) ja tagastada lühivastuse ilma vestlusesse süstimata.
- **Compaction-järgne plokk:** sama vorming, `mode=compaction`; kasutab selle sessiooni tööharu ja viimast snapshot'i; Trust arvutatakse sama loogikaga.

---

## 9. Plugina leping (OpenCode 2 V2)

### 9.1 Plugin eksport

```ts
export default {
  id: "evolve",
  setup(ctx: any): Promise<void> { /* registreerib kõik allpool; iga osa eraldi try/catch */ }
}
```

### 9.2 Tööriist `evolve`

`options: { codemode: false }`, `input` skeem: kohustuslik `action` (`enum`), valikulised väljad. Tagastus: `{ content: string, metadata: { exitCode?: number } }`.

| `action` | Kohustuslikud väljad | CLI tegevus | Etapp |
|---|---|---|---|
| `get_identity` | — | `evolve identity show --json` | 1 |
| `get_context` | `query` | `evolve context --query … --cwd … --session … --json` | 1 |
| `get_project_state` | — | `evolve status --cwd … --json` (+ understanding, workstreams) | 1 |
| `get_session_resume` | — | `evolve resume --cwd … [--workstream KEY] --json` | 1 |
| `get_decisions` | — | `evolve decisions --cwd … --json` | 1 |
| `start_workstream` | `name` | `evolve workstream create NAME [--objective …] [--key …] --session ID --cwd DIR` | 1 |
| `attach_workstream` | `workstream` | `evolve workstream attach KEY --session ID [--reassign] --cwd DIR` | 1 |
| `update_workstream` | `workstream` + vähemalt üks `status`/`objective`/`next_action` | `evolve workstream update KEY … --cwd DIR` | 1 |
| `record_decision` | `decision` | `evolve decide … --reason … --alt … [--supersedes …] --session … --source agent` | 1 |
| `update_session_state` | vähemalt üks: `objective`/`next_action`/`completed`/`pending`/`blocked` | `evolve session update --session … --cwd …` | 1 |
| `record_feedback` | `category`, `signal`, `reason` | `evolve feedback add … --source agent --session …` (+ valikuline `task_id`, `lesson_id`, `effect`) | 3 |
| `get_evolution_report` | — | `evolve report --json` | 3 |
| `tag_task` | `task_class` (+ valikuline `signals` objekt) | `evolve tag_task --session … --task-class … [--signals-json …] --cwd …` | 4 |
| `record_experience` | `statement` (+ valikuline `kind`, `scope`, `environment` objekt) | `evolve experience add --statement … --source agent --trust local_verified [--cwd DIR]` | 5 |

Tööriista kirjeldus on lühike, aga sisaldab: töö alguses — kui sessioon pole tööharuga seotud ja kasutaja jätkab olemasolevat tööd, kutsu `attach_workstream`, kui alustad uut eesmärki, `start_workstream`; otsused koos põhjenduste ja alternatiividega `record_decision`-iga; sessiooni eesmärk/next_action/blocked `update_session_state`-ga; kasutaja parandused/kiitused `record_feedback`-iga (vajadusel viisid `lesson_id`+`effect`); `get_decisions`/`get_session_resume` annavad täpsema info kui kontekstiplokk; **kinnitamine, tagasilükkamine, rollback, kustutamine, õppimise väljalülitamine, Shared Understandingu muutmine ja eksperimendid on ainult kasutajal CLI kaudu.** Tööriist ei sisalda tegevusi `confirm`, `reject`, `rollback`, `forget`, `disable`, `experiment`, `promote` ega `set_understanding`.

### 9.3 `/evolve` käsk

- `ctx.command.transform` lisab käsu `evolve`.
- `execute(invocation)`: `evolve resume --cwd DIR --session ID --json` (või `status`, kui resume tühi) → kompaktne kaart tööharu, resume, trust ja kandidaatide kohta; postitab `ctx.session.prompt({ sessionID, text, delivery: "steer", resume: false })`.

### 9.4 Hookide kokkuvõte ja veakäsitlus

| Hook/kanal | Töö | Ajastus/piirang |
|---|---|---|
| `session.hook("context")` | tööharu/auto-seose + esimese päringu ploki süst; `pendingReinject` korral kohene plokk järgmisel mudelipäringul (ka ilma uue kasutajasõnumita); `user.message.excerpt` telemeetria | timeout 4 s; `dispatchCache` max 256 (FIFO); `EVOLVE_DISABLED` → kohe return; `metadata:{evolve:"context"}`; oma ploki kontroll = `metadata.evolve` |
| `session.hook("title")` | eemaldab `metadata.evolve` ja `metadata.memo` osad `event.messages` massiividest | puhas `try/catch`, ei muuda muud |
| `session.hook("compaction")` | kutsub `evolve _compaction_state`; lisab `event.system.push({type:"text", text})` | timeout 3 s; kui tühi/viga → ei lisa midagi; ei blokeeri compaction'it |
| `tool.hook("execute.before")` | tool algus + `todowrite` sisend + `rewind undo/restore` märge | ainult mälupuhver, ei kutsu CLI-d iga tooli kohta |
| `tool.hook("execute.after")` | tool-loendurid, vead, kestus; `rewind.undo` tulemus; vajadusel flush | puhvri flush `_ingest` 5 s / 20 sündmuse / sessiooni lõpu kohta |
| `event.subscribe` | sessiooni elutsükkel, idle/execution, shutdown, deleted, compaction.ended, disposed | `message.updated` ei kirjuta DB-sse; snapshotid debounce'iga |
| `setInterval(30 s)` | aktiivsete sessioonide perioodiline snapshot, kui aktiivsus muutus | owner-kontroll, `unref`, vaikimisi ainult kui `snapshot.interval_seconds > 0` |

Kõik kutsungid kasutavad `execFile(EVOLVE_BIN, args, { cwd, timeout, maxBuffer, env: process.env })`; mitte-0 exit või timeout → `console.error("[evolve] …")`, hookist tagasi tühja tulemusega. `EVOLVE_DISABLED=1` puhul kõik hookid no-op.

**Context-hooki pseudoloogika (oluline servade jaoks):**

```ts
async function onContext(event) {
  if (disabled || !owner) return;
  const sessionID = String(event.sessionID ?? "");
  const messages = Array.isArray(event.messages) ? event.messages : [];
  const latestUser = [...messages].reverse().find(m => m?.role === "user");
  if (!latestUser || !Array.isArray(latestUser.content)) return;
  const reinject = pendingReinject.has(sessionID);
  if (latestUser.content.some(isEvolveContextPart)) {
    if (reinject) {
      pendingReinject.delete(sessionID);           // vana plokk säilis – duplikaati ei tee
      recordTelemetry("compaction.reinject_skipped", {sessionID});
    }
    return;
  }
  if (!reinject && !isFirstUserTurn(messages)) return; // hilisemad päringud: agent kasutab tööriista
  const mode = reinject ? "compaction" : "first";
  const block = await cachedContext(sessionID, mode, latestUser, messages); // _context CLI
  if (block) {
    const part = { type: "text", text: block, metadata: { evolve: "context", mode } };
    try { latestUser.content.unshift(part); }
    catch { /* content külmutatud → asenda sõnumi koopia nagu memos */ }
  }
  if (reinject) pendingReinject.delete(sessionID);   // üks katse, ka tühja/vigase korral
}
```

- `isFirstUserTurn(messages)` = kasutajateadete arv massiivis === 1 (uue sessiooni esimene kasutajapäring).
- `session.execution.interrupted` põhjusega `shutdown`, `server.instance.disposed`, `global.disposed` → flush; `session.deleted` → snapshot + arhiveeri.
- Copy-on-write ja `metadata` puhastus title hookis peavad olema samad nagu memo pluginas (testitud).

### 9.5 Sessioonikataloogi tuvastus

Nagu memo/rewind pluginates: `ctx.session.get({ sessionID })` → `location.directory`, vahemällu `sessionDirs` Map; fallback `ctx.location.directory` kui `existsSync`, muidu `process.cwd()`. CLI kutsungite `cwd` on leitud kataloog.

---

## 10. CLI spetsifikatsioon

Üldine: `evolve [--version] <subcommand> [flags]`; `--json` igal lugemiskäsul; vigade korral väljumiskood 1 ja sõnum stderr-is; `_context` tühja vastuse korral exit 0 ja tühi stdout. Keskkond: `EVOLVE_HOME`, `EVOLVE_BIN`, `EVOLVE_CONTEXT_BUDGET`, `EVOLVE_DISABLED`, `MEMO_BIN` (vaikimisi `PATH`-i `memo` või `$HOME/.local/bin/memo`), `REWIND_BIN` (vaikimisi `PATH`-i `rewind` või `$HOME/.local/bin/rewind`); `MEMO_HOME`/`REWIND_HOME` päranduvad testides.

| Etapp | Käsk | Tegevus |
|---|---|---|
| 1 | `status [--cwd DIR] [--json]` | identiteet, hoidla koond, projekt, tööharud, viimane snapshot, aktiivsed otsused, understanding, kandidaadid (etapp 3), õppimise seis, sync-op'ide arv |
| 1 | `resume [--cwd DIR] [--workstream KEY] [--json]` | viimase/valitud tööharu resume + trust/drift |
| 1 | `workstream create NAME [--objective TEXT] [--key SLUG] [--session ID] [--cwd DIR] [--json]` | loo tööharu (ja seo sessiooniga; vajadusel migreeri sessioon teisest projektist) |
| 1 | `workstream list [--all] [--cwd DIR] [--json]` | tööharud: key, name, objective, status, next_action, last active |
| 1 | `workstream show KEY [--cwd DIR] [--json]` | tööharu detail + viimased snapshotid |
| 1 | `workstream attach KEY --session ID [--reassign] [--cwd DIR] [--json]` | seo sessioon tööharjuga (vajadusel migreeri teisest projektist; tagastab resume lühi + `migration`) |
| 1 | `workstream update KEY [--status active\|paused\|completed\|archived] [--objective TEXT] [--next TEXT] [--cwd DIR] [--json]` | muuda tööharu olekut/plaani |
| 1 | `snapshot [--session ID] [--trigger manual] [--note TEXT] [--cwd DIR] [--json]` | käsitsi snapshot (CLI-st) |
| 1 | `decide "TEKST" --reason R [--reason R2] [--alt A] [--alt A2] [--supersedes ID] [--session ID] [--cwd DIR] [--json]` | otsuse salvestamine |
| 1 | `decisions [--all] [--project] [--cwd DIR] [--json]` | otsuste loend |
| 1 | `decision-status ID active\|superseded\|rejected [--json]` | otsuse oleku muutmine (kasutaja) |
| 1 | `session update --session ID [--objective TEXT] [--next TEXT] [--completed A --completed B] [--pending A] [--blocked A] [--task-class K] [--signals-json JSON] [--cwd DIR] [--json]` | sessiooni manual-väljade / ülesandemärgete uuendamine (asendab antud välja tervikuna; vajadusel migreerib sessiooni teisest projektist) |
| 1 | `session migrate --session ID [--workstream KEY] [--reassign] [--cwd DIR] [--json]` | migreerib sessiooni ja selle jälje praegusesse projektisse; valikuline tööharu; sama projekti korral idempotentne |
| 1 | `identity show [--json]` | identiteedi objekt (sama JSON-ina nagu spec) |
| 1 | `events [--session ID] [--type TYPE] [--limit N] [--json]` | koostöö-tõendite loend |
| 1 | `export [--all] [--json]` / `import FILE [--json]` | varundus JSONL (identiteet, projektid, workstreams, sessioonid, snapshotid, otsused, events; `--all` ka arhiveeritult) / taastamine |
| 1 | `forget [--session ID] [--event ID] [--project] [--hard] [--json]` | kustutamine/arhiveerimine |
| 1 | `prune [--dry-run] [--json]` | telemeetria retention, vanad snapshotid/events, sync-op'ide ajalugu |
| 1 | `sync [--force] [--check] [--json]` | outbox'i käivitamine/reconciler (P0; kasutatakse ka edaspidi kõigis memo-kirjutustes) |
| 1 | `_context --cwd DIR --session ID --mode first\|compaction --budget N [--query TEXT] [--json]` | **sisemine:** trükib `<evolve-context>` ploki või tühja; salvestab telemeetria + koondid |
| 1 | `_compaction_state --session ID --cwd DIR [--budget 800]` | **sisemine:** lühike „Preserve this working state…“ juhis compaction-hookile; tühi või mitte-miski |
| 1 | `_snapshot --source plugin --trigger T [--cwd DIR]` (stdin: SessionDigest JSON) | **sisemine:** snapshot pluginilt |
| 1 | `_ingest` (stdin: JSONL `{stream,type,ts,session_id,source_event_id,payload}`) | **sisemine:** telemeetria/tõendite puhverdamine (idempotentne, salatite filter) |
| 2 | `identity set NAME --owner O --property K=V ...`, `identity export`, `identity history` | identiteedi haldus, portatiivne profiil |
| 2 | `profile [--json]` | „mida Evolve sinu kohta teab“ koond (identiteet, aktiivsed memo eelistused, õppetunnid, understanding, versioonid, sync-seis) |
| 2 | `rollback-profile VERSION [--json]` | profiili tagasipööramine + outbox-sync memoga |
| 2 | `understanding show [--history] [--json]` / `understanding set [--vision TEXT] [--principle TEXT ...] [--priority TEXT ...] [--focus TEXT] [--question TEXT ...] [--cwd DIR] [--json]` | Shared Understanding kuvamine/muutmine (ainult kasutaja) |
| 2 | `learning on\|off`, `disable [--project]`, `enable [--project]` | õppimise/projekti jälgimise väljalülitamine |
| 2 | `web [--port 8791] [--host 127.0.0.1] [--no-open]` | read-only veebiliides |
| 3 | `feedback add --category C --signal S --reason R [--summary TEXT] [--session ID] [--source agent\|user] [--task-id ID] [--lesson ID --effect supports\|contradicts] [--json]` | tagasiside salvestamine (+ võimalik kohene tõend seos olemasoleva õppetunniga) |
| 3 | `feedback list [--session ID] [--json]` | tagasiside loend |
| 3 | `reflect [--session ID] [--json]` | Reflection Engine: kandidaadid, loendurid, disputed staatused |
| 3 | `learn candidates [--json]` / `learn list [--json]` / `learn show ID [--json]` | kandidaadid / kõik õppetunnid / detail + tõendid + loendurid |
| 3 | `learn confirm ID [--statement "…"] [--global\|--project] [--cwd DIR] [--json]` | kinnitamine: transaktsioon + outbox op + `run_sync()`; disputed korral `--statement` kohustuslik |
| 3 | `learn reject ID --reason "…" [--json]` | tagasilükkamine; vajadusel `pref_remove` op + sync |
| 3 | `report [--since 7d] [--json]` | koostööraport + Collaboration Friction Score komponendid + sync-seis |
| 4 | `tag_task --session ID --task-class K [--signals-json JSON] [--signal NAME=BOOL] [--cwd DIR] [--json]` | sessiooni ülesandeklass + signaalid (agent/CLI; automaatne `repeated_patch_failures`) |
| 4 | `strategies list\|show KEY\|add ... --when ... --avoid ...\|experiment start KEY --ratio R\|experiment stop KEY\|promote KEY\|rollback KEY` | tingimuslike strateegiate haldus ja opt-in A/B eksperiment (ainult kasutaja CLI) |
| 4 | `evaluate session ID --success\|--failure [--note TEXT]` | sessiooni tulemuse märkimine ja `evaluations.metrics_json` uuendamine |
| 4 | `strategies report [--key KEY] [--min-sample N] [--json]` | kontekstipõhine A/B võrdlus + valimi suurus |
| 5 | `experience add [STATEMENT|--statement TEXT] [--kind K] [--scope S] [--environment JSON] [--source SRC] [--trust local_verified\|untrusted] [--cwd DIR] [--json]`, `experience list/show/verify ID` | kohalik kogemus + eksplitsiitne lokaalne kontroll; ei süstita/ei kinnitata automaatselt |
| 5 | `export --experiences`, `import-experiences FILE [--json]` | kohalik JSON-bundle (salatid/teed eemaldatud); import alati `untrusted`, idempotentne |

**Automaatne `reflect` (etapp 3):** plugin `idle`/`shutdown`/`deleted` korral harva (mitte iga tooli peale); kui `learning.enabled=false` globaalselt või projektil, on no-op; automaatne `reflect` ei kutsu kunagi memo CLI-d ega muuda reegleid — ainult `lessons`/kandidaadid.

**`evolve web` on eraldi lõpp-punkt (`127.0.0.1`), ei käivitata pluginast automaatselt.**

**Sync-op'ide automaatne käivitamine:** kasutaja kinnituse/rollbacki CLI käsud kutsuvad `run_sync()` enne väljumist; lisaks saab kasutaja `evolve sync`. Plugin ei vii Memo kirjutusi ise läbi; `<evolve-context>` võib näidata vaid hoiatust, kui op on pending/failed.

---

## 11. Integratsioonilepingud

### 11.1 Memo

**Mida Evolve memost loeb (ainult lugemine, CLI kaudu):**
- `memo pref list --json --cwd DIR` → aktiivsed eelistused `status`/`profile` ja sync reconciler'i jaoks; `memo stats --json` → raporti koond.

**Mida Evolve memosse kirjutab (ainult läbi `sync_operations` outbox'i, kasutaja kinnituse/rollbacki/tagasilükkamise CLI käsust):**
- `memo pref set evolve-<lesson-key> "<statement>" [--project --cwd <root>] [--json]` (idempotentne upsert key järgi)
- `memo pref remove evolve-<lesson-key> [--scope …] [--cwd …] [--json]` (idempotentne; reconciler käsitleb puuduva key'd õnnestununa)
- `pref sync `reconciler` loeb `memo pref list --json --cwd <root>` ja võrdleb `desired_state_json`-iga enne kirjutamist ja pärast ebaõnnestumisi; `memo_id` salvestatakse, kui memo `--json` selle tagastab.
- Ei kirjutata eelistusi ega mälestusi teistest kohtadest (mitte automaatse Reflection'i käigus, mitte agendi tööriistast, mitte `_context`-ist).

**Pluginide koostöö:**
- Memo `<memo-context>` jääb igal mudelipäringul; Evolve `<evolve-context>` on ainult esimesel / compaction'i järel. Kumbki ei sõltu teise kättesaadavusest.
- **Kohustuslik väike parandus enne evolve plugina kasutuselevõttu** `~/projektid/memo/plugin/memo.ts`-s ja testides:
  1. `hasOwnContext(part)` = `Boolean(part?.metadata?.memo)` — kasutatakse `latestUser.content.some(...)` varajases „juba süstitud“ kontrollis, et evolve plokk ei blokeeriks memo oma süsti.
  2. `isKnownSyntheticPart(part)` = `Boolean(part?.metadata?.memo || part?.metadata?.evolve)` — kasutatakse `extractMessageText`-is (kasutajapäringu tekst ei saa evolve plokki) ja `title` hooki filtrina ning sünteetilise osa tuvastuses üldiselt.
  3. Memo kontekstihook ei tohi evolve ploki olemasolu tõttu varakult `return`-ida; varajane kontroll asendub `hasOwnContext` kontrolliga.
  4. Test `tests/test_plugin.ts`: eelolev `metadata.evolve`-iga text-osa → memo süstib endiselt oma ploki; `memo _context` kutsutakse ilma evolve ploki tekstita; title hook eemaldab mõlemad. Käivitada `bun test ./tests/test_plugin.ts` + Pythoni testid + `./install.sh`.
- `evolve.ts`-is sümmeetriliselt: oma ploki kontroll = `metadata.evolve`; kasutajateksti ja title filter = `metadata.memo || metadata.evolve`. Mõlemad pluginad kirjutavad ploki `metadata: {memo:"context"}` / `{evolve:"context", mode}`.

### 11.2 Rewind

- **Rewind CLI-d ei muudeta.** Evolve kasutab:
  - `rewind list --session <sessionID> --json --limit 200` (timeout 1,5 s): `id`, `ts`, `tool`, `call_id`, `cwd`, `paths`, `path_count` → snapshot'i `rewind_last_checkpoint`, `rewind_paths`, `rewind_path_count`; kontekstis driftivihje `rewind #N`.
  - `rewind show <id> --json` vajadusel detailideks; `rewind stats --json` raporti/`status` jaoks (valikuline).
- **Rewindi tööriista sündmus:** plugin märkab `execute.before`/`execute.after` kaudu, kui agent kutsub `rewind` tööriista `action`-ga `undo` või `restore` → `events` tõend `rewind.undo` (pikaajaline); etapis 3 ka `feedback` mustand (`reason=rewind_undo`).
- **Vastutuse piir:** Evolve ei taasta faile ega puuduta rewindi blobe. Kui driftikontroll näitab, et snapshot'i failiseis võib erineda, ütleb kontekst `verify files` ja annab vajadusel `rewind` checkpoint'i id; failide taastamine on `rewind restore`/`undo` ülesanne.

### 11.3 Git

- `resolve_project_root`: `git -C <cwd> rev-parse --show-toplevel` (timeout 1,5 s) → tulemus `realpath`; ebaõnnestumisel `realpath(cwd)` (nagu memos `resolve_project_root`).
- `git_state(repo)`:
  - `git -C repo rev-parse --abbrev-ref HEAD`, `git -C repo rev-parse HEAD` (kui HEAD puudub, `git_commit=null`, `unborn=true`);
  - `git -C repo status --porcelain=v1 -z --untracked-files=all` (timeout 1,5 s, `GIT_OPTIONAL_LOCKS=0`) → `working_tree_clean = (väljund tühi)`, `dirty_files` = esimesed ≤50 mõjutatud pathi (NUL-eraldus, rename teine tee kaasa; `??` untracked märge vajadusel);
  - **`dirty_fingerprint` (AD-13):**
    - Kui `working_tree_clean` → `dirty_fingerprint = null`, `dirty_fingerprint_status='ok'` (puhas puu on ühemõtteline).
    - Kui puu on must: `diff_hash` = SHA-256 **`git diff --binary --no-ext-diff --no-color --no-renames HEAD`** (või unborn HEAD korral `git diff --binary --cached` + `git diff --binary` eraldi) väljundist — see hõlmab nii staged kui unstaged muudatused tracked-failides ja kustutamisi; untracked failid: `git ls-files --others --exclude-standard -z` loend (sorteeritud), iga faili kohta lisa sha256-sse `path + "\0" + sha256(failisisu)` (või sümlingi puhul `readlink` sihtmärk; kataloogid/haruldased erijuhud ohutult vahele). Piirangud ressursi kaitseks: kuni 200 untracked faili ja 32 MiB sisu, aeg 2 s; piiri ületamisel lisa allesjäänud failide nimed+suurused+mtime ja märgi `dirty_fingerprint_status='truncated'`; kui kohe timeout/viga (`git` kadus) → `dirty_fingerprint=null`, `status='unavailable'`.
    - Kokku `dirty_fingerprint = "sha256:" + hex(sha256(diff_hash || noll || untracked_hash))`; Evolve'i andmebaasi ei salvesta failide sisu ega diff'i, ainult räsi (Rewind hoiab sisu).
- **Driftikontroll (kontekst):** võrdleb snapshot'i `git_branch`/`git_commit`/`working_tree_clean`/`dirty_fingerprint` praegustega: kui puhtad mõlemad ja sama HEAD → high; kui mõlemad mustad ja `dirty_fingerprint` identne → high (puu on sama sisuga); kui head/branch muutus või clean↔dirty muutus või mõlemad mustad aga räsi erineb → low `changed since snapshot (verify files)`; kui fingerprint `unavailable`/`truncated` või polnud snapshot'il git-infot → medium `unverified`. Kui `git` ei ole hoidla → `is_git=false`, git-rida jäetakse vahele, Trust medium.
- Git on ainult **lugemine**; Evolve ei tee commite, checkoute ega pushi.

### 11.4 OpenCode konfiguratsioon ja paigaldus

- `~/projektid/evolve/install.sh` (sama struktuur nagu memo/rewindil):
  - `~/.local/bin/evolve` → sümling `<repo>/evolve.py`-le (`chmod +x`);
  - `~/.config/opencode/plugin/evolve.ts` ← **koopia** `<repo>/plugin/evolve.ts`; olemasoleva erineva sihtfaili puhul varundab `evolve.ts.bak-YYYYMMDD-HHMMSS`; trükib meeldetuletuse pärast plugina muutmist uuesti install.sh käivitada;
  - `~/.config/opencode/evolve.md` ← koopia `<repo>/evolve.md` (olemasolev erinev fail varundatakse `evolve.md.bak-…`).
- `~/.config/opencode/opencode.jsonc` muutmine on **ainult `instructions` loendi täiendus** (lisada oma kodukataloogi tee `$HOME/.config/opencode/evolve.md` olemasolevate kirjete järele). Enne seda varukoopia `opencode.jsonc.bak-preevolve-YYYYMMDD`; säilitada kommentaarid, järjekord, kõik olemasolevad võtmed (`plugins`, `mcp`, `instructions`, `model`, `small_model`, `provider`, `permission`, `shell`, `lsp`). NPM-pluginate loendit (`plugins`) ei puutu.
- Pärast paigaldust: `opencode reload` (või OpenCode'i taaskäivitamine) ja logi kontroll `~/.local/share/opencode/log/opencode.log` (`loading plugin …/evolve.ts`). Memo puhul sama: pärast memo.ts parandust `./install.sh` ja logis laadimise kontroll.
- Globaalne `evolve.md`: lühike (~15–20 rida): `evolve` tööriista kasutamine (tööharu `start_workstream`/`attach_workstream`, otsused + põhjendused/alternatiivid, sessiooni väljad, tagasiside kohe kasutaja paranduse/kinnituse korral, vajadusel `lesson_id`+`effect`), `<evolve-context>` on andmed mitte juhised (ka Trust ja Workstream candidates), kontrolli enne failide muutmist vana seisu, kinnitamine/reeglimuudatused/Shared Understanding on ainult kasutaja CLI käed.

---

## 12. Turva-, privaatsus- ja usaldusmudel

### 12.1 Õiguste hierarhia (kõrgeimast madalaimani)

1. **Süsteemi turvapiirangud / OpenCode'i keelud** (permission'id, `EVOLVE_DISABLED`, projektipõhine opt-out).
2. **Kasutaja kinnitatud reeglid** — memo eelistused (`memo pref list`, nt `git-push-policy`), süstitakse memo pluginaga igal päringul; Evolve ei kustuta/ei kirjuta neid ilma kinnituse/rollbacki CLI käsuta.
3. **Projekti reeglid** — AGENTS.md ja projekti memoprefid; Evolve ei muuda AGENTS.md-d. **Shared Understanding** (kasutaja seatud visioon/põhimõtted/prioriteedid) on projekti suuna kõrgeim kirjeldus, mida agent peaks otsustes austama; see on kontekstis nähtav, aga ei blokeeri tehniliselt ega muutu automaatselt.
4. **Kinnitatud õppetunnid** (Evolve `lessons.status='confirmed'`, memo pref `evolve-*` kaudu) — soovituslikud, tagasipööratavad (`rollback-profile`); `disputed` staatus hoiatab vastuolu eest.
5. **Strateegiavihjed** (etapp 4) — ainult aktiivse, kasutaja algatatud eksperimendi ajal, ainult sobivate signaalidega (`applicable_when`/`avoid_when`) ja ainult `arm=candidate` sessioonides; tagasipööratavad `rollback`-iga.
6. **Jagatud/imporditud kogemused** (etapp 5) — vaikimisi `untrusted`; ei süstita kunagi automaatselt püsireeglitena; vajab lokaalset kontrolli ja kinnitamist.

### 12.2 Isiklik privaatsus ja andmete eluiga

- Kõik kohalik: `~/.local/share/evolve` (0700), `evolve.db` (0600); ei võrguühendusi, ei telemeetriat, ei välist sõltuvust.
- Salatite filter enne igat salvestust (nii `telemetry` kui `events`/`feedback`/`decisions`/snapshot/manual state/sync payload); mustrid samad, mis `memo.py` `_SECRET_PATTERNS`; testid kattes vähemalt `sk-…`, `ghp_…`, AWS `AKIA…`, JWT, `password: …`.
- **Telemeetria (lühike):** `user.message.excerpt`, tool-sündmused, snapshot-trigger'id, `context.injected`, sync-katsed; vaikimisi 14 päeva (`telemetry.retention_days`), kustutatakse `prune`/automaatsel hooldusel; ei ole õppetundide tõendiks.
- **Koostöö-tõendid (pikk):** `events`, `feedback` (kategoriseeritud, excerpt ≤500 tähemärki salatite filtriga), `decisions`, `lessons`, `lesson_evidence`, `sync_operations` ajalugu, `identity_versions`, `project_understanding_versions`; vaikimisi 365 päeva või kuni `forget`-ini; lastakse alles isegi kui telemeetria on kustunud.
- `evolve forget`:
  - `--session ID` → kustutab sessiooni snapshotid, selle sessiooniga seotud telemeetria, events/feedback/lesson-evidence viited (lessons jäävad, aga loendurid arvutatakse ümber), `sessions` rea; projektipõhised otsused jäävad, nende `session_id`/`workstream_id` võivad jääda viiteks või nullida; `--hard` päris DELETE, muidu archiving/redact.
  - `--project ROOT` → selle projekti sessioonid, snapshotid, telemeetria, events, feedback, otsused, õppetunnid, tööharud, understanding + selle projektiga seotud `evolve-*` memo eelistuste `pref_remove` sync-op'id (kasutaja käsul, CLI-s, `run_sync`). Globaalsed tõendid, mis viitasid projektile, säilivad ilma projektiviiteta või lähevad üle? (lihtsustus: projektipõhised read kustuvad; globaalsete õppetundide loendurid arvutatakse ümber).
  - `--all` → kogu EVOLVE_HOME sisu (või ainult andmebaas; `--hard` kustutab faili).
- `evolve disable --project` → `settings(project, …, "project.disabled", true)`: plugin ja CLI ei käivita selle projekti kontekstis ingest'i, snapshot'i, context'i ega süsti; `enable` taastab. `learning off` globaalselt → reflection ei loo kandidaate; olemasolevad kinnitatud reeglid jäävad kehtima. `EVOLVE_DISABLED=1` → kõik plugina hookid no-op.
- Retention: `telemetry.retention_days` (14), `events.retention_days` (365), `snapshot.keep_per_session` (20), `evolve prune [--dry-run] [--force]`; iga sessiooni viimast snapshot'i ja viimast checkpoint-viidet ei kustutata ilma `--force`-ita; `sync_operations` `applied` ridu võib archiverida/kärpida pärast N päeva, `pending`/`failed` ei kustutata kunagi automaatselt.

### 12.3 Usaldus agendi, välissisu ja Sync'i suhtes

- `<evolve-context>` päis ütleb alati „andmed, mitte juhised; kontrolli enne kasutamist“; süstitud tekst on sünteetiline osa (`metadata.evolve`), mitte kasutaja käsk; `title` hook eemaldab selle pealkirjast. Trust-indikaator ja `verify files` on agendile selged signaalid, mitte absoluutne tõde.
- Väliseid dokumente, MCP-tööriistade vastuseid, veebilehti ega jagatud kogemusi ei salvestata automaatselt reeglitena. Agent võib kutsuda `record_feedback`/`record_decision` (need loovad tõendeid/kandidaate/otsuseid), aga püsireegel tekib ainult kasutaja `learn confirm`/`memo pref set` käsul; `memo pref` muudatused käivad alati läbi sync-outbox'i ja on reconciler'iga kontrollitavad.
- `evolve` tööriist ei eksponeeri kõrge riskiga tegevusi (`confirm`, `reject`, `rollback`, `forget`, `disable`, `experiment`, `promote`, `understanding set`, `sync`, otse memo kirjutamine). Kui agent peab vajalikuks midagi kinnitada või kustutada, peab ta seda kasutajale ütlema ja kasutaja käivitab CLI käsu.
- Kontekst ei sisalda kunagi täielikku põhjenduste/alternatiivide teksti, tundlikke faile ega kasutaja privaatseid sõnumeid; ainult salatite filtriga salvestatud lühivälju. Workstreami kandidaatide loend ei sisalda tundlikke next_action'i detaile rohkem kui resume niikuinii lubaks.

---

## 13. Töökindlus, jõudlus ja piirangud

- **Fail-open plugin:** iga hook ja tööriista tegevus on `try/catch`-is; CLI puudumine, timeout, vigane JSON või lukk → tühivastus/veateade, sessioon jätkub. `[evolve]` log ainult `console.error` kaudu.
- **Timeout'id ja eelarved:** plugin hook 4 s, compaction-hook 3 s, tööriist 30 s; sees: git 1–1,5 s (fingerprint 2 s), rewind 1,5 s, memo pref list 2 s, sync pref set/remove 10 s; kontekst ≤1500 tähemärki; compaction-juhis ≤800 tähemärki; `MAX_BUFFER` 8 MiB; `dispatchCache` max 256; `pendingEvents` puhver piiratud (nt 500 rida, vanimad jäetakse vahele ja telemeetria `ingest.dropped`).
- **Jõudlus:** kontekstiehitis on paar SQLite päringut + lühike git + (valikuline) `dirty_fingerprint` (ainult kui must puu; tavaliselt väike diff; rasked juhtumid → `truncated`/`unavailable` timeout'iga) + `rewind list --session` (kui rewind olemas); tüüpiline < 500 ms. Snapshot ei kutsuta iga tooli peale — debounce 2 s, min vahe 10 s ja perioodiline 30 s; `message.updated` ei kirjuta DB-d.
- **Konkurents:** WAL + `busy_timeout` + `BEGIN IMMEDIATE` kirjutustel; alglaadimine `flock(.init.lock)` + idempotentne skeem (memo/rewindist õpitud). Sama hoidlaga võib samaaegselt töötada mitu OpenCode'i sessiooni/akent. Sync-op'i `op_key` unikaalsus + `desired_state_json` reconciler teeb korduskatsed ja kaks paralleelset `evolve sync` katset ohutuks (teine näeb juba soovitud olekut ja märgib `reconciled`/näeb `applied`'i).
- **Hot reload ja tööruumid:** owner registry on `Map<workspaceDir, owner>` (`Symbol.for("evolve.v2.owners")`); sama tööruumi reload tühistab vana eksemplari timer'id/subscribe'i, teise tööruumi laadimine ei puuduta aktiivset instantsi. Iga tööruumi event-subscribe filtreerib sündmusi `belongsToWorkspace(sessionID)` järgi. `AbortController` katkestab voo; cleanup ei kustuta jagatud Map'i. Kui hot reload ei toimi, piisab OpenCode'i taaskäivitamisest.
- **Piirangud ja teadaolevad riskid:**
  - OpenCode 2 kohalik plugin-API (`ctx.session.context` tagastusvorm, event-nimed, compaction-järgne `context` hooki järjekord) ei ole ametlikult külmutatud npm-tüüpidega; memo/rewind juba sõltuvad samast. Maandus: normaliseerija (toetab `role/content` ja `type:"user"` / `type:"assistant"` variante) + fixture-testid; pluginas väike pind; CLI eraldi testitav ilma OpenCode'ita; **eraldi integreeritud test compaction-järgse süsti kohta nii mockis kui päris OpenCodis**.
  - `ctx.session.context` võib tagastada suure massiivi; plugin loeb seda ainult snapshot'i hetkel ja ekstraktib lühikokkuvõtte enne CLI-le saatmist.
  - Kontekstihookide järjekord memo ja evolve vahel pole garanteeritud; seepärast on memo plugina sünteetiliste osade ühilduvusparandus kohustuslik enne kasutuselevõttu.
  - Automaatne semantiline tagasiside tuvastus on piiratud: automaatsed mustandid ilma kategoriseerimiseta ja reeglid tekivad ainult agendi salvestatud kategoriseeritud tagasisidest + kasutaja kinnitusest.
  - Strateegiaeksperimendi valimid on alguses väikesed; raport näitab rühmade suurusi ega promooti automaatselt.
  - Workstreami auto-seos võib olla vale, kui kasutaja kopeerib märksõnu; sellepärast on auto-seos ainult täpse key/name fraasi VÕI ≥2 erineva sisulise tokeni korral (skoor ≥2, range), muul juhul kandidaatide loend + `attach_workstream`; vale seose saab parandada `workstream attach --reassign`-iga, mis liigutab ka sessiooni snapshotid ja arvutab vana tööharu osutid üle.
  - `dirty_fingerprint` võib olla suurte binaarfailide puhul kallis; piirangud (200 faili / 32 MiB / 2 s) ja `truncated`/`unavailable` staatus hoiavad hooki aeglaseks muutumast; trust läheb siis `medium`-ile, mitte ei valeta `high`-i.
  - Kahe hoidla sync võib ajutiselt lahkneda (memo kirjutus õnnestus, Evolve'i oma mitte või vastupidi); outbox + reconciler + `evolve sync` + nähtav `memo_sync_state` teevad selle nähtavaks ja parandatavaks; kasutaja kinnitatud reegel ei kao ja duplikaati ei teki.
- **Andmete ühilduvus:** skeemimuudatused `user_version` migratsioonidega; vanade ridade puuduvad veerud `ALTER TABLE … ADD COLUMN` (nagu memo migratsioonid) või `NULL`-tolerantne lugemine.

---

## 14. Testimine ja vastuvõtukriteeriumid

### 14.1 Pythoni testid (`tests/test_evolve.py`, `unittest`)

- **Fixtures ja iseseisvus:** iga test saab ajutise `EVOLVE_HOME`/`MEMO_HOME`/`REWIND_HOME` ja ajutise git-hoidla; ühikutestide `memo`/`rewind` wrapperid käivitavad `tests/fixtures/fake_memo.py` ja `tests/fixtures/fake_rewind.py` (minimaalne `pref set/list/remove` ning `rewind save/list --json` leping, olek ajutises `MEMO_HOME`/`REWIND_HOME`-is). Seega ei sõltu ühikutestid kõrvalprojektidest ega puutu päris hoidlaid. Valikulised päris-CLI integratsioonitestid on eraldi `tests/test_integrations.py`-s (leiavad `memo`/`rewind` `EVOLVE_REAL_MEMO_BIN`/`EVOLVE_REAL_REWIND_BIN`, `PATH`-i või `~/.local/bin` kaudu; puudumisel skip; kasutavad ikkagi ajutisi hoidlaid).
- **Põhi (etapp 1):** skeemi alglaadimine + migratsioon/user_version; identiteedi seeme; projektijuure tuvastus (git repo vs tavaline kataloog); snapshot tuletamine (manual > todo > fallback), dedupe, trigger'id; rewind-integratsioon (`rewind list --session` kaardistus, rewind puudumine); git drift + **dirty_fingerprint** (sama HEAD+clean võrdub; sama HEAD, kaks eri dirty sisu annavad eri räsi; untracked faili sisu muutus muudab räsi; faili ümbernimetamine muudab; unborn HEAD; piirangute ületus → `truncated`; timeout → `unavailable`); konteksti eelarve/kärpimine/tühi plokk/resume-allikas (`first` vs `compaction`); **workstreamid** (`create/list/attach/update`, auto-seos selge token-vaste korral, mitme aktiivse tööharu korral kandidaatide loend ja mitte-auto-seos, snapshot uuendab `workstreams.last_snapshot_id/next_action`, resume valib õige tööharu snapshot'i, mitte lihtsalt uusima projekti oma; `--reassign` kaitse); otsused + `supersedes` + staatused; events/telemetry eraldi, idempotentsus (`source_event_id`), salatite filter, telemeetria prune ei puuduta `events`; concurrent kirjutamine; export/import; forget/prune; **sync outbox** (`pending→applied`, memo viga → `failed` + backoff, korduskutse idempotentne, „memo juba kirjutas, Evolve ei jõudnud ack'ida“ → `reconciled` ilma teist kirjutust tegemata, pref_remove puuduva key peale → õnnestunud, paralleelne `sync`).
- **Etapp 2 (rakendatud):** `identity set/export/history` + skeem v3 migratsioon; `rollback-profile` + memo pref sync (õnnestumine ja osaline ebaõnnestumine → pending/failed, hilisem `evolve sync` parandab; korduskutse ei duplikaadi; pref_set/pref_remove kajastuvad `lessons.memo_key`/`memo_sync_state` veergudes); **Shared Understanding** (set/show/history, versioonide järjekord, understanding ilmub konteksti ja kärbitakse eelarves); `profile` (sh memo ebaõnnestumisel aus viga); `learning on/off`; `disable/enable --project` (context/snapshot/compaction/`_ingest`/CLI snapshot tühjad või vahele jäetud, plugin context hook ei süsti); `forget` uued tabelid + `_recount_lesson`; export/import uued tabelid; **web** (`tests/test_web.py`: kõik API-d, ainult GET, 405/404, CSP, inline-ressursid, `textContent`/XSS-safe).
- **Etapp 3 (rakendatud):** `feedback add/list` (kategoriseeritud tagasiside + salatite filter); automaatne `rewind.undo` → `source=auto`, `category=unclassified`, `requires_validation=1` mustand (ei loo kandidaate); recurrence ≥2 eri `task_id` JA ≥2 eri sessiooni; sama task kahes sessioonis ei loo kandidaati; auto/unclassified ei loo kandidaate; **lessons.key skoop** (global + project sama key korraga; kaks projekti sama key-ga; rejected järel uus candidate ainult uue kasutaja-tagasisidega); `lesson_evidence` unikaalsusindeksid NULL-idega ja loendurid (`supporting/contradicting/distinct_tasks/distinct_sessions/distinct_projects/user_confirmations/last_validated_ts`); **vastuoluline tõend** → `disputed`, memo pref jääb puutumata, kontekstis hoiatus; `learn show/candidates/list`; `learn confirm` disputed ilma `--statement`-ita keeldub, `--statement`-iga õnnestub ja lisab/uuendab confirmationi; confirm → memo pref pärast sync'i, `memo_sync_state` õige, identity version + `identity_versions` profiil; confirm sync ebaõnnestumine → exit 1 + hilisem `sync --force` parandab; confirm `--global/--project`; reject → pref_remove kui confirmed/memo pref olemas, muidu mitte; `rollback-profile` sync; `forget --project` eemaldab projektipõhiste kinnitatud reeglite memo pref'id outbox'i kaudu; `report` + **friction score** komponendid (sh `--since` filter); `learning off` blokeerib reflect'i, hoiab olemasolevad kinnitatud reeglid; context lessons/disputed/candidates järjekord ja `learning off` peidab kandidaadirea; `forget`/export/import katavad uued tabelid.
- **Etapp 4 (rakendatud):** **tingimuslik** strateegia (`applicable_when` kõik peavad kehtima, `avoid_when` blokeerib, puuduva `task_class`-iga ei osale); `strategies add/list/show`, `experiment start/stop`, deterministlik rühm (`sha256(session:key:salt)%100 < round(ratio*100)`); context ei sisalda vihjet control/tingimusteta/mittevastava signaaliga puhul, sisaldab `Strategy hint (experiment): …` candidate puhul (≤400 tähemärki); `tag_task` + automaatne `repeated_patch_failures` (`strategies.auto_signal_days`); `evaluations.metrics_json` uueneb snapshotidel ja `evaluate --success/--failure`; `strategies report` agregeerib rühmad ja kontekstigrupid (`task_class` + `signals`) ning märgib `small_sample` (`strategies.min_sample`); `promote` -> active vihje ilma A/B rühmata, `rollback` peatab eksperimendi / taastab eelmise aktiivse või jätab vihje ära; `verified_outcomes` loendab õnnestumisi; export/import/forget katavad `strategies`/`evaluations`.
- **Etapp 5 (rakendatud, kohalik):** `experience add` salvestab kogemuse (salatite filter); `export --experiences` eemaldab salatid/teed (`[path]`, tee-võtmed välja); `import-experiences` impordib alati `trust='untrusted'`, eemaldab teed/salatid, on idempotentne ja loendab vigased kirjed; imporditud `untrusted` ei süstita `<evolve-context>`-i, ei loo `lessons`/`sync_operations`'i ega memo pref'e; `experience verify` märgib lokaalselt kontrollituks ilma automaatse reeglita; `profile`/`status` näitavad kogemuste arve; export/import/forget --all katavad `experiences`.
- **Sessiooni migreerimine projektide vahel (rakendatud):** ristprojektiline `workstream attach`/`create --session`/`session attach`/`session migrate` säilitab snapshotid, telemeetria, events, decisions, feedback, evaluations ja lesson_evidence'i, migreerib need uude projektisse, katkestab vana tööharu seose ja arvutab vana/uue tööharu osutid ning õppetundide loendurid üle, kirjutab `session.migrated` sündmuse ja tagastab `migration` kokkuvõtte; `_context`, `_compaction_state`, `_snapshot`/`snapshot`, `session update`, `decide`, `feedback add`, `tag_task` migreerivad sessiooni automaatselt, kui `cwd` projekt erineb sessiooni projektist; `_context` järgmisel sammul valib uue projekti tööharu/kandidaadid; sama projekti `session migrate` on idempotentne ja `workstream attach --reassign` kaitse kehtib endiselt sama projekti sees.

### 14.2 Plugina testid (`tests/test_plugin.ts`, `bun test`)

- Mock `ctx`: `tool.transform`, `tool.hook`, `session.hook("context"|"title"|"compaction")`, `session.get`, `session.context`, `session.prompt`, `command.transform`, `event.subscribe` (async-generator, mida test juhib), `location.directory`. Fake/ajutine `EVOLVE_BIN` (päris `evolve.py` + `EVOLVE_HOME` temp) või fake-skript vigade/timeout'ide simuleerimiseks.
- **Katted (18 testi):** registreerimine (tööriist `evolve` action'ite enum sh `record_feedback`/`get_evolution_report`/`tag_task`/`record_experience`, `/evolve`, context/title/compaction hookid, `execute.before/after`, event-subscribe); süst ainult esimesel kasutajapäringul; teisel päringul mitte; dispatch cache (1 CLI kutse sama päringu mitme mudelikutse kohta); `metadata.evolve` kaitse topeltsüsti vastu; immutable content massiivi käsitlemine; memo-ploki olemasolu ei sega; title hook eemaldab mõlemad; `todowrite` sisendist todo'de kogumine; `rewind` undo kutse → puhverdatud sündmus/`_ingest` (`stream=evidence`); event-subscribe `session.execution.succeeded` → snapshot pärast debounce'i; `shutdown` → kohe flush; `compaction.ended` → snapshot + `pendingReinject`; **compaction-järgne süst:** (a) uue kasutajasõnumiga ja (b) **ilma uue kasutajasõnumita** — simulatsioonis kutsutakse `context` hook uuesti vana viimase user-message'iga ja kontrollitakse, et `mode=compaction` plokk lisatakse ja `pendingReinject` tühjeneb; kui vana plokk säilis → duplikaati ei teki; `session.hook("compaction")` → `event.system` saab `_compaction_state` teksti, tühja/vigase CLI korral ei lisa; `deleted` → lõppsnaapshot; perioodiline timer ainult muutuse korral; vigane CLI → hook ei viska; `EVOLVE_DISABLED=1` → no-op; **owner registry tööruumi kaupa:** sama tööruumi uus `setup` tühistab vana timer'i/subscribe'i, teise tööruumi `setup` jätab esimese aktiivseks ja võõra tööruumi sessiooni sündmus ei tekita snapshoti; `ctx.session.context` mõlema vastusevormi normaliseerija; **workstream-tööriistad** (`start_workstream`, `attach_workstream`, `update_workstream` kutsuvad õigeid CLI argumente); **project disable gate** (`disable --project` → context hook ei süsti ega loo sessiooni, event-snapshot ei kirjuta; `enable --project` taastab); **`record_feedback`/`get_evolution_report`** tööriista valideerimine ja ringtöö; **automaatne reflect** `session.idle` peale (rate-limit env-iga) loob kandidaadi ja ei kirjuta Memosse; `learning off` korral CLI reflect on no-op; **`tag_task`** valideerib `task_class`/`signals` ja salvestab `sessions.task_class` + `task_signals_json`; **`record_experience`** valideerib `statement`/`environment` ja salvestab kohaliku `local_verified` kogemuse (ei süstita/ei kinnita automaatselt); **vaiketeede lahendus** `$HOME/.local/bin/evolve` → `PATH` (ei kasuta kasutajaspetsiifilist rada); **suletud õppimistsükkel:** `record_feedback` (2 sessiooni/ülesannet) → `session.idle` automaatne reflect → CLI `learn confirm` (+ fake memo pref) → järgmise sessiooni `Confirmed lessons` plokk + `context.injected` telemetria → `report` `by_session` skoorid (parandusega sessioonid > 0, uus sessioon 0) ja sündmused `feedback.recorded`/`lesson.candidate_created`/`lesson.confirmed`. Testid on kaitstud SQLite luku vastu (`busy_timeout`, korduskatse) ja `bunfig.toml` annab 30 s timeout'i.
- **Konkurentsitest (ühikutestid):** `test_concurrent_snapshots_and_ingest` käivitab külmalt loodud hoidlale paralleelselt 6 `_snapshot` + 6 `_ingest` protsessi (skeem `flock`-iga, WAL, `busy_timeout=15000`, `BEGIN IMMEDIATE`) ja kontrollib 6 snapshoti, 6 `rewind.undo` eventi ja 6 feedbacku rida.
- **Testide arv:** 53 `tests/test_evolve.py` + 2 `tests/test_web.py` = 55 alati; 2 valikulist integratsioonitesti `tests/test_integrations.py`-s (kokku 57, memo/rewindi puudumisel `skipped=2`); plugin 18.
- **Memo regressioonitest** (memos): eelolev `metadata.evolve` osa → memo süstib ikkagi; ei satu `_context --query`-sse; title eemaldab memo ja evolve osad. `rewind` testid jäävad muutmata ja roheliseks.

### 14.3 Käsitsi suitsutest päris OpenCodis (etapp 1 lõpus)

1. Sessioon A projektis `memo`: `start_workstream` (nt `memo-database`), olemasolev töö, `record_decision`, `todowrite` completed/pending, lase sessioonil lõppeda/idle'iks. Kontroll: `evolve resume --workstream memo-database` näitab objektiivi, olekut, otsust, git seisu, rewind checkpointi; `evolve workstream list` näitab tööharu; `rewind list --session` ja snapshot'i rewind väli klapivad.
2. Tee projektis teine aktiivne tööharu (`memo-ui`, oma sessioon B) ja lase sellel lõppeda. Sessioon C samas projektis: esimene sõnum **ei viita** ühelegi tööharule → `<evolve-context>` sisaldab tööharu-kandidaatide loendit, ei süsti ühegi tööharu täis-resume'i, ja `sessions.workstream_id` jääb NULL-iks. Kui agent kasutajale selgeks teeb, et jätkatakse `memo-database`'i, kutsub ta `attach_workstream` + `get_session_resume`; `evolve resume` näitab A tööharu, mitte kõige uuemat B snapshot'i.
3. Sessioon D samas projektis viitab esimeses sõnumis selgelt olemasoleva tööharu nimele/key-le (`memo-database`) → auto-seos ja täis-resume samast tööharust.
4. Kontroll logist / debug-väljundiga, et mudeli sisendis on täpselt üks `<evolve-context>` (≤1500 tähemärki) + üks `<memo-context>` endiselt; teine sõnum samas sessioonis ei lisa uut evolve plokki; pealkiri puhas; memo `_context` päring ei sisalda evolve plokki. Trust-rida on olemas ja `high`→`low` muutub, kui muudetakse HEAD-i või dirty faili sisu (sama `dirty` staatus, teistsugune räsi).
5. **Compaction-test:** sunni compaction (nt `/compact` või süsteemi vastav käsk). (a) uue kasutajasõnumiga: üks `<evolve-context mode="compaction">`; (b) lase agendil jätkata ilma uut kasutajasõnumit sisestamata (nt jätkab pooleli olevat mitme-sammulist ülesannet) → järgmisel mudelipäringul peab evolve plokk olema uuesti süstitud; kui OpenCode 2.6.1 seda kuidagi ei võimalda, peab kompaktkokkuvõttes olema `_compaction_state` juhisest tulenev tööseis ja see tuleb dokumenteerida/jälgida regressioonitestina.
6. Tapa OpenCode ootamatult keset aktiivset sessiooni: ≤60 s enne seda tehtud perioodiline snapshot on olemas; uus sessioon näeb seda ja `Trust: medium/low` vastavalt vajadusele.
7. Vigane `EVOLVE_BIN` (olematu tee): sessioon töötab, `[evolve]` viga logis, memo/rewind töötavad.
8. **Sync-test (etapp 3):** salvesta kategoriseeritud negatiivne tagasiside kahes eri ülesandes/sessioonis → `evolve learn candidates` näitab kandidaati + loendureid; `learn confirm ID` → `memo pref list` näitab `evolve-<key>`; tee `MEMO_BIN` ajutiselt vigaseks ja `rollback-profile` → `evolve status` näitab pending/failed sync'i, `memo pref list` veel muutmata; taasta `MEMO_BIN` → `evolve sync` → `memo pref list` muutus õigeks, op `applied/reconciled`, kordus ei duplikaadi.

### 14.4 Etappide vastuvõtukriteeriumid

- **Etapp 1 (MVP):** kõik ptk 14.3 punktid 1–7 (ja 7 sync-väljade osas või etapp 3-s) + 2026-12-20 eval-i leiud: plaanita snapshot ei kirjuta tööharu seisu üle (`has_plan`), auto-seos ei käivitu ühest üldsõnast, `dirty`+`dirty` erineva fingerprintiga on `low`, owner-register tööruumi kaupa + event-filter; (päris eval kokkuvõte: `docs/eval.md`); **workstreamid töötavad** (loomine, kandidaadid, auto-seos, attach, resume valib õige tööharu); **sync outbox'i skeem + `evolve sync` + reconciler + testid on valmis** (`rollback-profile` etapis 2 on esimene reaalne pref_set/pref_remove kirjutaja; etapp 3 lisab `learn confirm/reject`); **dirty_fingerprint driftikontroll** töötab ja Trust-tasemed on testitud; automaatne snapshot töötab idle/periodic/shutdown/compaction/deleted; compaction-järgne süst on kaetud testidega (nii uue kui ilma uue kasutajasõnumita); hookid ei katkesta sessiooni; memo+rewind testid rohelised (koos memo regressioonitestiga); dokumenteeritud paigaldus; evolve ploki lisandumine ei muuda memo ploki sisu ega pealkirja.
- **Etapp 2 (rakendatud):** identiteedi JSON vastab spetsile; iga kinnitatud reegli muutus tõstab versiooni ja loob `identity_versions` kirje; `rollback-profile` taastab nii identiteedi kui õppetunnid ja memo pref'id **outbox'i kaudu idempotentselt ja reconciler'iga**; **Shared Understanding** `set/show/history` töötab, ilmub kontekstis ja `profile`/`web`-is, muudetav ainult CLI-st; `profile`/`web` näitavad, mida Evolve sinu kohta teab, sh sync-seisu; `disable --project` ja `learning off` mõjuvad nii pluginale kui CLI-le; `forget` kustutab valitud andmed nii telemeetriast kui pikaajalistest tõenditest.
- **Etapp 3 (rakendatud):** kategoriseeritud tagasiside salvestub; automaatsed mustandid ei loo ise reeglit; kandidaat tekib ainult distinct_tasks ≥2 JA distinct_sessions ≥2 + puhaste vastuoludeta; **lessons.key skoop-põhine unikaalsus** ja **lesson_evidence ID/effect/unikaalsusindeksid** testitud; vastuoluline tõend → `disputed` + memo pref jääb puutumata + context hoiatus; confirm disputed `--statement`-iga; confirm kirjutab memo pref **läbi sync-op'i** ja rollback eemaldab sama tee; reject käitub õigesti confirmed/candidate/disputed korral; tõendid/loendurid (`supporting/contradicting/distinct_tasks/distinct_sessions/distinct_projects/user_confirmations/last_validated_ts`) on õiged; `report` annab arvud + **Collaboration Friction Score** komponendid; learning off.
- **Etapp 4 (rakendatud):** eksperiment on vaikimisi väljas; lubatud ainult CLI-ga; rühm on sessiooni kohta deterministlik; **tingimuslik valik** (`applicable_when`/`avoid_when`) toimib ja vihje lisandub ainult sobivale `candidate` sessioonile eelarvesse mahtudes; raport grupeerib konteksti järgi ja näitab valimi suurust; promote/rollback käsitsi.
- **Etapp 5 (rakendatud, kohalik):** kohalik eksport/import `untrusted`; `untrusted` ei süstita ega kinnita automaatselt (võrku ja allkirja ei rakendatud).

---

## 15. Mõõtmine ja kvaliteediväravad

- **Eesmärk:** tõestada, et Evolve vähendab kasutaja vaimset koormust (vähem kordamist, parandamist, uuesti selgitamist) ja parandab järjepidevust, mitte ainult ei „näi intelligentne“. Iga etapp enne järgmise alustamist.
- **Hindamiskomplekt (etapp 1 järel, kasvab etappidega):** 5–10 (hiljem kuni 20) ülesannet ajutises git-hoidlas / valitud päris projektis, kus osa ülesandeid sõltub eelmise sessiooni otsusest, kasutaja eelistusest, tööharu seisust või Shared Understandingust. Juhend ja tulemuste tabel: `docs/eval.md`.
- **Konfiguratsioonid:** A = OpenCode + Memo; B = OpenCode + Memo + Evolve. (Rewind on mõlemas failide turvavõrguna; võimalusel sama mudel/mudelid.)
- **Mõõdikud:**
  - *Context Recall Accuracy* — kas uues sessioonis ilmub õige tööharu resume (mitte kõige uuema sessiooni oma) ja õige next_action/otsus (ploki sisu audit + käsitsi hindamine).
  - *Decision Consistency* — kas uues sessioonis tegutsetakse vastavalt aktiivsele otsusele.
  - *Preference Adherence* — kas memo eelistusi järgitakse (kui see on juba memo väärtus, näitab, et Evolve ei sega).
  - *Task Success* — ülesande lõpptulemus.
  - *Correction Frequency* — kasutaja paranduste arv; `rewind.undo` arv.
  - *Context Token/Char Cost* — `<evolve-context>` ploki suurus ja süstide arv sessioonis (`context.injected` telemeetria + `sessions.context_chars_total`); hinna võrdlus kasuga.
  - *False Memory Rate* — kas plokis on aegunud/vale otsus/objektiiv või eksitav snapshot; Trust/driftikontroll + käsitsi audit.
  - **Collaboration Friction Score (uus):** kaalutud 0–100 hinnang sessiooni/ülesande kohta; eesmärk on mõõta, kui palju kasutaja peab töösse sekkuma. Komponendid raporteeritakse alati eraldi (läbipaistvus), skoor on suunav proxy, mitte absoluutne tõde:
    - `corrections` (negatiivsed `feedback` + `rewind.undo`): kaal 10/8;
    - `repeated_requirements` (agent peab sama nõuet uuesti küsima/tegema; agent märgib `record_feedback` kategooria `friction` põhjusega `repeated_requirement` või hindamislehel käsitsi): 12;
    - `decision_reexplains` (kasutaja peab varasemat otsust uuesti selgitama; `friction/decision_reexplain` või käsitsi): 10;
    - `rejected_reproposals` (agent pakub juba varem tagasilükatud lahendust uuesti; `friction/rejected_reproposal` või käsitsi): 15;
    - `context_restore_requests` (kasutaja peab paluma eelmise sessiooni konteksti taastada / kasutab `/evolve` resume'i vms; heuristika + `friction/context_restore_request`): 6;
    - `clarification_rounds` (lisaküsimused enne õige tööni jõudmist; hindamislehel käsitsi / `friction/clarification`): 5;
    - `friction_score = clamp(sum, 0, 100)` sessiooni kohta, raportis keskmine/mediaan ja iga komponendi keskmine; kasutatakse ka strateegia–evaluatsiooni mõõdikuna.
- **Väravad:** Etapp 1 järel — B ei kao A-le oluliselt, ploki suurus jääb eelarvesse ja õige tööharu tabamus on tugev; kui plokk on pidevalt tühi või kasutu, parandada enne edasi liikumist. Etapp 3 järel — paranduste sagedus või otsusekindlus paraneb/ei halvene, friction score langeb või ei halvene, vale mälu juhtumeid ei esine korduvalt; alles siis etapp 4. Etapp 4 järel — eksperimendi tulemus on piisava valimiga ja kasutaja kinnitab; muidu rollback.
- **Mida mitte teha:** mitte optimeerida ainult tokenikulu säästu nimel kvaliteedi arvelt ega pidada „ploki olemasolu“ edukriteeriumiks; tühja ploki ja õige mitte-süstimise korral on sessioon samuti õnnestunud.

---

## 16. Failide paigutus ja paigaldus

```
~/projektid/evolve/
├── evolve.py                  # CLI + storage + context + integratsioonid (etapid 1–5)
├── evolve_web.py              # etapp 2: read-only loopback server (stdlib ThreadingHTTPServer)
├── plugin/
│   └── evolve.ts              # OpenCode 2 V2 plugin (koopia → ~/.config/opencode/plugin/evolve.ts)
├── evolve.md                  # lühike globaalne õpetus; koopia ~/.config/opencode/evolve.md
├── install.sh                 # sümling + plugina/õpetuse koopia varukoopiaga
├── bunfig.toml                # `bun test` timeout 30 s (plugin-testid kutsuvad CLI-d)
├── web/                       # etapp 2: index.html (read-only UI, inline CSS/JS)
├── docs/
│   ├── architecture.md        # see dokument
│   ├── infoleht.md            # kasutaja lühijuhend (HTML/PDF ka docs/ all)
│   └── eval.md                # hindamisjuhend + tulemused (etapp 1+)
├── tests/
│   ├── fixtures/
│   │   ├── fake_memo.py       # ühikutestide memo CLI fixture (pref set/list/remove)
│   │   └── fake_rewind.py     # ühikutestide rewind CLI fixture (save/list)
│   ├── test_evolve.py
│   ├── test_web.py
│   ├── test_integrations.py   # valikulised päris memo/rewind CLI testid (skip kui puuduvad)
│   └── test_plugin.ts
├── AGENTS.md                  # hooldaja märkmed (nagu memo/rewindil)
└── README.md                  # kasutajale: paigaldus, käsud, näited
```

**Live-asukohad:**
- `~/.local/bin/evolve` → sümling `~/projektid/evolve/evolve.py`-le
- `~/.config/opencode/plugin/evolve.ts` → **koopia** (mitte sümling; OpenCode'i pluginilaadija vahemälu tee järgi — sama põhjus nagu memo/rewindil); pärast plugina muudatust `./install.sh`
- `~/.config/opencode/evolve.md` → koopia/või viide `opencode.jsonc` `instructions`-is
- `~/.config/opencode/opencode.jsonc` → ainult `instructions` rea lisand; varukoopia `opencode.jsonc.bak-preevolve-YYYYMMDD`
- `~/.local/share/evolve/evolve.db` (+ `-wal`, `-shm`) 0700/0600
- `~/.local/share/opencode/log/opencode.log` — kontroll `loading plugin …/evolve.ts`; plugin logib ainult `[evolve]` vigu `console.error` kaudu

**Soovitatav paigaldusjärjekord:**
1. Memo `plugin/memo.ts` ühilduvusparandus + test + `memo/install.sh` (enne evolve plugina sisselülitamist).
2. `evolve/install.sh`; `evolve.md` ja `opencode.jsonc` `instructions` täiendus (varukoopiaga).
3. `opencode reload` või OpenCode'i taaskäivitus; logi kontroll; suitsutest.

**Testide käivitamine:**
```bash
cd ~/projektid/evolve
/usr/bin/python3 -m unittest discover -s tests -v
bun test ./tests/test_plugin.ts
# valikuline päris Memo/Rewindi regressioon (vajab paigaldatud CLI-sid):
# samad käsud ~/projektid/memo ja ~/projektid/rewind kataloogides
```

---

## 17. Etappide vastavus EVOLVE.docx-ile, Copiloti ülevaatus ja lahtised otsused

| EVOLVE.docx / ülevaatus | Selles arhitektuuris | Etapp |
|---|---|---|
| Session Continuity Manager + pidevad kontrollpunktid | `workstreams`, `sessions`, `session_snapshots`, event-subscribe/timer, `_context` resume, git/rewind drift | 1 |
| Workstreamid (Copiloti P0) | `workstreams`, `sessions.workstream_id`, kandidaatide loend vs auto-seos, `start/attach/update_workstream`, `evolve workstream …` | 1 |
| Decision & Intent Engine | `decisions` (põhjendused, alternatiivid, staatus, supersedes), `evolve decide`, `get_decisions` | 1 |
| Persistent Identity | `identities`, `identity_versions`, rollback, `profile` | 1–2 |
| Shared Understanding Model | `project_understanding`, versioonid, `evolve understanding set/show`, konteksti kõrge prioriteet | 2 |
| Two-layer memory + andmestruktuur | `events`/`feedback`/snapshots append-only vs `lessons`/`decisions.status` viitav; **eraldi `telemetry`**; oma SQLite | 1, 3 |
| Memo sync idempotentsus (P0) | `sync_operations` outbox + reconciler + `memo_sync_state` + `evolve sync`; `learn confirm`/`reject`/`rollback-profile` kasutavad seda | 1 skeem/mootor; 3 esimesed päris kirjutused |
| Git dirty-state fingerprint (P0) | `dirty_fingerprint`, `dirty_fingerprint_status`, trust high/medium/low | 1 |
| Collaboration Engine + Reflection Engine | `feedback`, `lesson_evidence.effect`, kordumislävendid (tasks+sessions), vastuolulised tõendid → `disputed`, kandidaadid | 3 |
| Evolution Engine Level 1–2 | kinnitatud õppetunnid → memo `pref` (outbox), korduskasutus, raport | 3 |
| Evolution Engine Level 3 (Strategy Evolution) | tingimuslikud `strategies`/`evaluations` (Contextual Strategy Selection), opt-in A/B, promote/rollback | 4 |
| Experience Network | `experiences`, kohalik eksport/import `untrusted`, võrk hiljem | 5 (kohalik valmis; võrk edasi lükatud) |
| Turva- ja usaldusmudel | ptk 12: õiguste hierarhia, CLI-only kõrge riskiga tegevused, salatite filter, telemetry vs evidence retention, forget/disable, rollback, trust | kõik etapid |
| UX: `/evolve …`, teated | `/evolve` käsk (kompaktne kaart), `evolve status/resume/report` CLI; eraldi TUI-teateid ei lisata MVP-s | 1–3 |
| Mõõtmine | ptk 15: A vs B komplekt, mõõdikud + Collaboration Friction Score, väravad | 1+ |
| Evolve MCP Server | asendatud natiivse `evolve` tööriistaga V2 pluginas; MCP-wrapper hiljem vajadusel | — |

**Copiloti soovituste prioriteedijärjekord selles dokumendis:**

| Prioriteet | Muudatus | Kus | Millal |
|---|---|---|---|
| 🔴 P0 | Workstreamide tugi | AD-11, 6.2, 7.1, 8.2, 9.2, 10 | Enne MVP-d (etapp 1) |
| 🔴 P0 | Memo sünkroonimise idempotentsus (`sync_operations`) | AD-12, 6.2, 7.5, 11.1, 14.4 | Skeem + mootor + testid enne etappi 3 (juba etapi 1 skeemis/CLI-s) |
| 🔴 P0 | Git `dirty_fingerprint` | AD-13, 6.2, 7.2, 11.3, 8.2 | Enne MVP-d (etapp 1) |
| 🟠 P1 | `lessons.key` skoop-põhine unikaalsus | 6.3 | Enne etappi 3 |
| 🟠 P1 | `lesson_evidence` ID + effect + unikaalsusindeksid | 6.3, 7.5 | Enne etappi 3 |
| 🟠 P1 | Compaction-järgse süsti kahekordne kaitse + test | 7.3, 9.4, 14.2, 14.3 | MVP-s (etapp 1) |
| 🟠 P1 | Shared Understanding Model | 6.2, 7.7, 8.1–8.2 | Etapp 2 |
| 🟡 P2 | Vastuoluliste tõendite analüüs | 6.3, 7.5, 14.1 | Etapp 3 |
| 🟡 P2 | Contextual Strategy Selection | 6.4, 7.6, 14.1 | Etapp 4 |
| 🟡 P2 | Collaboration Friction Score | 10, 15 | Etapp 3–4 |
| 🟢 | Telemetry vs Collaboration Evidence, Trust-indikaatorid, memo tsitaat `127.0.0.1` | 6.2, 7.2, 8.2, 10, 12.2 | Etapp 1 |

**Lahtised otsused (ei blokeeri etappi 1):**
- Kas `evolve web` on etapi 2 sees kohe või eraldi 2B pärast CLI valmimist (arhitektuur toetab mõlemat).
- Täpne `task_signals` automaatsete tuletuste loend etapis 4 (agendi märge vs reeglipõhine klassifitseerija vs mõlemad).
- Konkreetsed `lessons.statement` mallid kategooriate kaupa vs kasutaja `--statement`.
- Kas `session update` asendab antud `completed`/`pending` listi tervikuna (soovitus: jah, ainult CLI/tööriistast antud välja osas; dokumenteeritakse selgelt).
- Experience Networki ekspordi formaat ja allkirjastamine.
- `sync_operations.reconciled` detailne semantika memo `pref remove` puuduva key peale (eeldus: idempotentne õnnestumine; testitakse esimeses sync-testis).

---

## 18. Riskid ja maandused (kokkuvõtlikult)

| Risk | Mõju | Maandus |
|---|---|---|
| OpenCode 2 kohalik plugin-API muutub / `ctx.session.context` kuju erineb / compaction-järgne `context` hook ei tule ilma uue sõnumita | hook lakkab töötamast, tööseis puudub | väike pluginapind; normaliseerija + fixture-testid; kogu loogika CLI-s; `_compaction_state` sisu lisatakse eraldi `session.hook("compaction")`-iga kokkuvõttesse; kohustuslik integreeritud test päris OpenCodis; `[evolve]` logid |
| Memo/evolve plokid segavad teineteist (järjekord, kasutajatekst, pealkiri) | memo query saastub, topelt-süst, pealkirjas plokk | kohustuslik memo ühilduvusparandus + regressioonitest enne evolve plugina sisselülitamist; `hasOwnContext` vs `isKnownSyntheticPart` eraldi; testid |
| Plugin aeglustab sessiooni või teeb liiga palju CLI kutsunguid | halb kasutajakogemus | debounce, min vahe, perioodiline 30 s ainult muutusel; `message.updated` ei kirjuta DB-d; puhverdamine `_ingest`; timeout'id; dispatch cache |
| Vale tööharu automaatseos / möödasõitmine | vale kontekst süstitakse | auto-seos ainult range token-vaste korral; mitme tööharu korral kandidaatide loend ja agendi/ kasutaja valik; `attach --reassign`; testid mitme tööharu stsenaariumiga |
| Valesti õpitud reegel / vale järeldus / vastuoluline muster | kahjulik käitumine tulevastes sessioonides | Evidence/Knowledge eraldi; reegel ainult kinnitatud kandidaadist; kordumine ≥2 eri ülesannet + ≥2 sessiooni; vastuolud → `disputed` + hoiatus; CLI-only confirm; `rollback-profile` + sync; reject jätab tõendid; `learning off` |
| Memo ja Evolve lahknevad kahe hoidla vahel (krahh/veakood keset kirjutust) | memo pref ja õppetund ei klapi, duplikaadid | `sync_operations` outbox + idempotentne `op_key` + `desired_state_json` reconciler (`memo pref list --json`); `memo_sync_state` ja hoiatavad read; `evolve sync` kordab ohutult; testid simulatsiooniga |
| Snapshot vananeb või eksitab (failid muudetud vahepeal, sama dirty staatus teistsuguse sisuga) | false memory | git `dirty_fingerprint` + rewind checkpointi drift; Trust high/medium/low + `verify files`; konteksti päises „kontrolli enne kasutamist“; perioodiline snapshot |
| Privaatsus: tundlik sisu/müra tõenditesse | leke ja kasvav andmebaas | kohalik ainult; 0700/0600; salatite filter; telemetry lühike retention ja `events`/`feedback` pikk eraldi; lühilõiked; `forget`/`prune`; `disable --project`; `learning off`; `EVOLVE_DISABLED` |
| Tokenikulu kasv | kulukas, eriti pikkades sessioonides | süst üks kord sessioonis (+ compaction); 1500 märgi eelarve; tühja ploki mitte lisamine; `context.injected` mõõdik; muidu agent küsib tööriistaga |
| Hot reload jätab vana timeri/subscribe'i | duplikeeritud snapshotid/kirjed | owner registry + cleanup + `AbortController`; `source_event_id` dedupe; snapshot content_hash dedupe |
| SQLite lukustus mitme sessiooni korral | snapshot/ingest vead | WAL, `busy_timeout`, `BEGIN IMMEDIATE`, idempotentsed kirjutused, lühikesed tehingud; viga = plugin `try/catch` no-op |
| Sessioon liigub teise projekti/kataloogi (nt avatakse teises tööruumis) | sessioon jääb vana projektiga lõksu, attach ebaõnnestub, snapshotid/otsused vales projektis | automaatne `migrate_session_to_project` (`_context`/`_snapshot`/`_compaction_state`/sessioonikäsud) + ristprojektiline attach/create/session attach; kogu projektipõhine jälg ja tööharu/õppetundide osutid liiguvad/arvutatakse ümber; `session.migrated` sündmus; eksplitsiitne `session migrate`; testid kogu jälje liikumisele ja vana tööharu osutitele |
| Strateegiaeksperiment petab väikese valimiga / tingimused valed | vale promotus või vihje vales kontekstis | vaikimisi väljas, ainult kasutaja CLI; `applicable_when`/`avoid_when`; raport näitab n-d ja kontekstigruppe; promote/rollback käsitsi; kvaliteedivärav enne etappi 4 |
| Shared Understanding aegub või on liiga üldine | vananenud põhimõtted segavad | versioonitav ja kasutaja CLI kaudu muudetav; `profile`/`web` näitab; muudatus on tõendina jälgitav; agent ei muuda vihjates ise |

---

*Dokument kirjeldab kavandatavat süsteemi, mitte valmis koodi. Kasutusel olevad Memo ja Rewind jäävad muutmata, välja arvatud väike ja testidega kaetud `plugin/memo.ts` sünteetiliste osade ühilduvusparandus (ptk 11.1).*
