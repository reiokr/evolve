# evolve — koostööjärjepidevus ja areng OpenCode 2 agendile

Kohalik, sõltuvusteta (Python stdlib + õhuke OpenCode 2 V2 plugin) järjepidevuskiht **OpenCode 2** jaoks, mis ühendab sinu olemasolevad süsteemid:

| Süsteem | Vastutus |
|---|---|
| **Memo** | mälu ja püsivad eelistused (`memo pref`, FTS5, `<memo-context>`) |
| **Rewind** | failide eelnevad seisud ja `undo`/`restore` |
| **Evolve** | **tööharud (workstreams), sessiooni snapshotid, otsused, git/rewind usaldus**, idempotentne memo-outbox, identiteet/profiil ja Shared Understanding, tagasiside → õppetunnid (kinnitamine CLI-s), tingimuslikud strateegiad + opt-in A/B eksperiment, lokaalne read-only web ja koostööraport, kohalik Experience Network (portatiivsed kogemused; import alati `untrusted`) |
| **AGENTS.md** | stabiilsed, selgesõnalised reeglid (Evolve ei muuda) |

Evolve suhtleb Memo ja Rewindiga ainult nende CLI-de (`--json`) kaudu ning hoiab oma SQLite hoidlat `~/.local/share/evolve/evolve.db` (0700/0600, WAL). Täpne spetsifikatsioon: [`docs/architecture.md`](docs/architecture.md).

**Kasutajale:** lühike juhend ja näidissessioon on [`docs/infoleht.md`](docs/infoleht.md) (trükivalmis: [HTML](docs/infoleht.html), [PDF](docs/infoleht.pdf)).

**Veebisait:** [`docs/index.html`](docs/index.html) — tutvustus, funktsioonid ja paigaldus. Kogu sait on staatiline ja sõltuvusteta; GitHub Pages saab avaldada otse `docs/` kaustast.

## Paigaldus

```bash
cd ~/projektid/evolve
./install.sh
```

| Sihtkoht | Tüüp | Miks nii |
|---|---|---|
| `~/.local/bin/evolve` | sümling `evolve.py`-le | CLI on alati kättesaadav |
| `~/.config/opencode/plugin/evolve.ts` | **koopia** projektist | OpenCode'i pluginilaadija vahemälu on tee järgi; pärast `plugin/evolve.ts` muutmist käivita uuesti `./install.sh` |
| `~/.config/opencode/evolve.md` | koopia | lühike globaalne juhend agendile |

Lisa `"$HOME/.config/opencode/evolve.md"` (asenda `$HOME` oma kodukataloogiga, nt `"/home/sinu-kasutaja/.config/opencode/evolve.md"`) faili `~/.config/opencode/opencode.jsonc` -> `instructions` loendisse (olemasolevaid kirjeid säilitades; tee enne varukoopia), seejärel `opencode reload` või taaskäivita OpenCode. Kontrolli logist `~/.local/share/opencode/log/opencode.log` (`loading plugin …/evolve.ts`).

> **Enne evolve plugina kasutuselevõttu** paigalda memosse `plugin/memo.ts` ühilduvusparandus (sünteetiliste plokkide `metadata.memo || metadata.evolve` tuvastus), käivitades `~/projektid/memo/install.sh` pärast memo testide läbimist. Ilma selleta võib memo käsitleda evolve plokki kasutajatekstina/pealkirja osana. Täpsemalt `docs/architecture.md` ptk 11.1.

## Mida plugin teeb

- **Konteksti süst:** `<evolve-context>` lisatakse uue sessiooni **esimesel kasutajapäringul** ja **pärast compaction'it kohe järgmisel mudelipäringul** (ka ilma uue kasutajasõnumita). Plokk on piiratud eelarvega (vaikimisi 1500 tähemärki, `EVOLVE_CONTEXT_BUDGET`), sisaldab identiteeti, võimalikku Shared Understandingut, tööharu resume'i või kandidaatide loendit, aktiivseid otsuseid, `State`/`Trust` hinnangut ja hoiatusi. Tühi sisu = plokki ei lisata. Kui projekt on `evolve disable --project`-iga välja lülitatud, jääb plokk tühjaks ning snapshot/ingest jäetakse vahele (plugin ja CLI).
- **Tööharud (workstreams):** uues sessioonis ei valita lihtsalt „viimast snapshot'i“, vaid tööharu. Kui esimene sõnum viitab selgelt olemasoleva tööharu key/name'ile (täpne fraas või ≥2 erinevat sisulist märksõna, mis annavad selge ülekaalu teise ees), seotakse automaatselt; muidu kuvatakse kuni 3 kandidaati ja agent kutsub `attach_workstream`, kui kasutaja jätkab ühte neist. Üks üldine sõna (nt „add“) ei seo kunagi. Uus eesmärk → `start_workstream`. Ümberseostamisel liiguvad sessiooni snapshotid uue tööharu alla ja vana tööharu osutid arvutatakse üle.
- **Sessiooni liikumine projektide vahel:** kui OpenCode'i sessioon avatakse/liigub teise projekti kataloogi (või kutsutakse selle sessiooniga CLI-d uue projekti `--cwd`-ga), migreeritakse sessioon koos kogu projektipõhise jäljega (snapshotid, telemeetria, tõendid, otsused, tagasiside, hindamised, õppetundide tõendid) uude projekti; vana tööharu seos katkeb ja osutid arvutatakse üle, sündmus `session.migrated` salvestub. `_context` valib seejärel uue projekti tööharud/kandidaadid. Ristprojektiline `workstream attach`/`create --session`/`session attach` migreerivad samuti automaatselt; eksplitsiitne `evolve session migrate --session ID [--workstream KEY] [--cwd DIR]` on sama projekti sees idempotentne.
- **Snapshotid:** automaatselt `session.execution.succeeded`/`session.idle` (debounce 2 s, min vahe 10 s), perioodiliselt 30 s järel kui aktiivsus muutus, kohe `compaction`/`deleted`/`shutdown`/`disposed` puhul; lisaks käsitsi `evolve snapshot`. Snapshot hoiab objektiivi, `completed/pending/blocked`, `next_action`, git branch/commit/clean/dirty + **`dirty_fingerprint`** (SHA-256 diff'ist + untracked sisuhash'idest), rewind checkpointi ja puudutatud failid. Muutmata sisu puhul uut rida ei teki. **Plaanita snapshot** (lugemissessioon ilma `update_session_state`/`todowrite`-ta, `has_plan=0`) ei kirjuta üle tööharu osuteid ega `next_action`'i; resume/compaction eelistavad viimast plaanilist snapshoti (`has_plan=1`).
- **Compaction:** `session.hook("compaction")` lisab `event.system`-i lühikese „Preserve this working state…“ juhise (`evolve _compaction_state`) ning `session.compaction.ended` märgib sessiooni uuesti süstimiseks (`mode=compaction`).
- **Trust:** `high` (git verified — HEAD/branch/puu või dirty_fingerprint kattub), `medium` (unverified — nt pole git-andmeid), `low` (changed since snapshot — HEAD/puu muutus või uuem rewind checkpoint; `verify files`). Ei ole absoluutne tõde, vaid aus vihje.
- **Strateegiad ja opt-in eksperiment (etapp 4):** `strategies add` loob versioonitud **tingimusliku** strateegia (`task_class`, `applicable_when` kõik peavad kehtima, `avoid_when` blokeerib). `strategies experiment start KEY --ratio R` paneb kandidaatversiooni A/B eksperimenti: `tag_task`-iga märgitud sessioon saab deterministliku rühma `sha256(session:key:salt)%100 < round(ratio*100)` → `candidate` või `control`; ainult sobiv `candidate` saab `<evolve-context>`-i `Strategy hint (experiment): …` rea (≤400 tähemärki, `Applies when …; avoid …`), `control`/mittevastav ei saa. `strategies promote` muudab versiooni `active`-ks (vihje ilma A/B rühmata); `strategies rollback` peatab eksperimendi või taastab eelmise aktiivse versiooni (või jätab vihje ära). `evaluate session ID --success|--failure` ja snapshotid uuendavad `evaluations.metrics_json` (parandused, rewind-undod, tool-vead, failid, checkpointid, kestus, kontekstimärgid, friction score); `strategies report` agregeerib rühmad ja kontekstigrupid (`task_class` + signaalid) ning märgib liiga väikese valimi (`strategies.min_sample`).
- **Kohalik Experience Network (etapp 5):** `experience add/list/show/verify` hoiab portatiivseid kogemusi (`kind`, `statement`, `scope`, `environment`, `verification`, `source`, `trust`); lokaalne lisamine on vaikimisi `local_verified`, salatite filter rakendub kohe. `export --experiences` annab JSON-bundle'i (`schema="evolve.experiences.v1"`), millest on eemaldatud salatid ja failiteed/tee-võtmed (`[path]`). `import-experiences FILE` impordib kirjed **alati `untrusted`**, eemaldab teed/salatid, on `import_hash`-iga idempotentne ja loendab vigased kirjed `skipped`. Imporditud/untrusted kogemusi **ei süstita `<evolve-context>`-i ega kinnitata automaatselt** õppetundideks/reegliteks ega memo eelistusteks; `experience verify ID` on eksplitsiitne lokaalne kontroll ega loo ikkagi automaatset reeglit. Võrguprotokoll/allkiri jääb tulevikku.
- **Tööriist `evolve`** (native, `codemode: false`): `get_identity`, `get_context`, `get_project_state`, `get_session_resume`, `get_decisions`, `start_workstream`, `attach_workstream`, `update_workstream`, `record_decision`, `update_session_state`, `record_feedback`, `get_evolution_report`, `tag_task`, `record_experience`. Kõrge riskiga tegevused (õppetundide kinnitamine/tagasilükkamine, rollback, `forget`, `disable`, learning off, Shared Understanding, strateegiate/eksperimentide haldus, kogemuse `verify`) **ei ole** tööriistas — ainult CLI-s.
- **Tagasiside ja õppetunnid (etapp 3):** `feedback add` salvestab kategoriseeritud tagasiside (salatite filtriga; valikuline `--lesson ID --effect supports|contradicts`); `rewind.undo` loob automaatse `unclassified` mustandi (`source=auto`, `requires_validation=1`), mis kunagi ise reegliks ei saa. `reflect` grupeerib `key=<category>.<reason>` ja loob kandidaadi alles siis, kui muster kordub **≥2 eri ülesandes ja ≥2 eri sessioonis** (`learning.recurrence_*`); sama key võib olla üheaegselt globaalne ja projektipõhine või eri projektides eraldi. Kasutaja kinnitab/tagasilükkab CLI-ga: `learn confirm` (disputed korral kohustuslik `--statement`) lisab tõendi, versioonib profiili ja sünkroonib memo `evolve-<key>` eelistuse outbox'i kaudu; `learn reject` eemaldab varem kinnitatud reegli memo pref'i (`pref_remove`). Vastuoluline signaal → `disputed` (memo pref jääb puutumata, kontekstis hoiatus). Plugin teeb `idle`/`execution`/`shutdown`/`deleted` korral harva automaatse `reflect`-i (rate-limit `EVOLVE_REFLECT_MIN_INTERVAL_MS`, vaikimisi 60 s; `learning off` → no-op; Memosse ei kirjutata).
- **`/evolve` käsk:** kuvab vestluses kompaktse resume/status-kaardi (`delivery:"steer", resume:false`).
- **Telemeetria vs tõendid:** lühiajaline telemeetria (nt kasutajapäringu lühilõige, tool-sündmused, `context.injected`, sync-katsed) on `telemetry` tabelis lühikese säilitusega; pikaajalised tõendid (`events`: `rewind.undo`, otsused, hiljem õppetunnid; `decisions`) säilivad kaua. Mõlemad läbivad salatite filtri. Plugin puhverdab sündmused ja saadab `evolve _ingest` kaudu (5 s / 20 sündmuse / sessiooni lõpu kohta).

## CLI

Kõigil lugemiskäskudel on `--json`. Peidetud sisemised käsud (`_context`, `_compaction_state`, `_snapshot`, `_ingest`) on mõeldud pluginile.

```bash
evolve status [--cwd DIR] [--json]
evolve identity show [--json]
evolve resume [--cwd DIR] [--workstream KEY] [--session ID] [--json]

# workstreams
evolve workstream create NAME --objective "…" [--key slug] [--session ID] [--reassign] [--cwd DIR]
evolve workstream list [--all] [--cwd DIR]
evolve workstream show KEY [--cwd DIR]
evolve workstream attach KEY --session ID [--reassign] [--cwd DIR]   # migreerib vajadusel sessiooni teisest projektist
evolve workstream update KEY [--status active|paused|completed|archived] [--objective "…"] [--next "…"] [--cwd DIR]

# sessions & snapshots
evolve session update --session ID [--objective "…"] [--next "…"] [--completed X ...] [--pending X ...] [--blocked X ...] [--task-class K] [--signals-json JSON] [--cwd DIR]
evolve session migrate --session ID [--workstream KEY] [--reassign] [--cwd DIR]
evolve session attach --session ID --workstream KEY [--reassign] [--cwd DIR]
evolve snapshot [--session ID] [--trigger manual] [--note "…"] [--cwd DIR]

# decisions
evolve decide "Use PostgreSQL" --reason "Relational data" --reason "Vector search" --alt "SQLite" [--supersedes ID] [--session ID] [--cwd DIR]
evolve decisions [--all] [--cwd DIR]
evolve decision-status ID active|superseded|rejected

# otsing / audit
evolve context --query "…" [--limit 5] [--cwd DIR]
evolve events [--session ID] [--type TYPE] [--limit N]
evolve export > evolve-backup.jsonl
evolve import evolve-backup.jsonl
evolve forget --session ID | --event ID | --project [--cwd DIR] | --all [--hard]
evolve prune [--dry-run]

# identiteet, profiil ja Shared Understanding (etapp 2)
evolve identity show [--json]
evolve identity set [NAME] [--owner O] [--property KEY=VALUE ...] [--clear-property KEY ...] [--reason TEXT] [--json]
evolve identity export [--json]
evolve identity history [--json]
evolve profile [--cwd DIR] [--json]                 # mida Evolve sinu kohta teab (identiteet, eelistused, õppetunnid, understanding, sync)
evolve rollback-profile VERSION [--cwd DIR] [--json] # taastab identiteedi + reeglid, sünkroonib memo pref'id outbox'i kaudu
evolve understanding show [--history] [--cwd DIR] [--json]
evolve understanding set [--vision TEXT] [--principle TEXT ...] [--priority TEXT ...] [--focus TEXT] [--question TEXT ...] [--reason TEXT] [--cwd DIR] [--json]
evolve understanding history [--cwd DIR] [--json]

# privaatsus ja jälgimine (CLI ainult)
evolve learning on|off
evolve disable [--project] [--cwd DIR] [--json]
evolve enable [--project] [--cwd DIR] [--json]
evolve web [--port 8791] [--host 127.0.0.1] [--no-open]

# tagasiside, Reflection ja õppetunnid (etapp 3)
evolve feedback add --category C --signal positive|negative|neutral --reason SLUG [--summary TEXT] [--session ID] [--source agent|user|auto] [--task-id ID] [--lesson ID --effect supports|contradicts] [--cwd DIR] [--json]
evolve feedback list [--session ID] [--category C] [--limit N] [--json]
evolve reflect [--session ID] [--cwd DIR] [--json]   # automaatne reflect pluginast; CLI-s käsitsi
evolve learn candidates [--json]                     # candidate + disputed (vajavad ülevaatamist)
evolve learn list [--status STATUS] [--scope global|project] [--key KEY] [--json]
evolve learn show ID [--json]                        # tekst, loendurid, tõendite loend
evolve learn confirm ID [--statement "…"] [--global|--project] [--cwd DIR] [--json]  # CLI-only; disputed nõuab --statement
evolve learn reject ID --reason "…" [--cwd DIR] [--json]                            # CLI-only; pref_remove kui varem kinnitatud
evolve report [--since 7d|24h|all] [--cwd DIR] [--json]  # koond + Collaboration Friction Score komponendid

# strateegiad ja opt-in A/B eksperiment (etapp 4; haldus ainult CLI)
evolve tag_task --session ID --task-class bugfix-isolated [--signals-json '{"isolated_bug":true}'] [--signal NAME=BOOL ...] [--cwd DIR] [--json]
evolve strategies add minimal-change --task-class bugfix-isolated --hint "Locate related files, minimal change, targeted tests." --when isolated_bug --when stable_architecture --avoid systemic_design_problem [--json]
evolve strategies list [--key KEY] [--status candidate|experiment|active|retired] [--json]
evolve strategies show minimal-change [--version N] [--json]
evolve strategies experiment start minimal-change --ratio 0.5 [--version N] [--salt TEXT] [--json]
evolve strategies experiment stop minimal-change [--json]
evolve strategies promote minimal-change [--version N] [--json]
evolve strategies rollback minimal-change [--json]
evolve strategies report [--key KEY] [--min-sample N] [--json]
evolve evaluate SESSION_ID --success|--failure [--note TEXT] [--cwd DIR] [--json]

# kohalik Experience Network (etapp 5)
evolve experience add [STATEMENT|--statement TEXT] [--kind experience|gotcha|howto|pattern] [--scope global|project] [--environment JSON] [--verification JSON] [--source SRC] [--trust local_verified|untrusted] [--cwd DIR] [--json]
evolve experience list [--trust local_verified|untrusted] [--kind K] [--scope S] [--json]
evolve experience show ID [--json]
evolve experience verify ID [--note TEXT] [--json]    # eksplitsiitne lokaalne kontroll; ei loo õppetundi/reeglit
evolve export --experiences > experiences.json       # salatid/teed eemaldatud JSON-bundle
evolve import-experiences experiences.json [--json]  # alati untrusted, idempotentne

# memo sync outbox (idempotentne, reconciler'iga)
evolve sync [--force] [--check] [--cwd DIR] [--json]
```

### Read-only web (`evolve web`)

`evolve web` käivitab lokaalse kirjutuskaitstud liidese aadressil `http://127.0.0.1:8791` (ainult `GET`; kõik muud meetodid → 405, tundmatu tee → 404). See näitab identiteeti ja profiiliversioone, sessioone, snapshote, otsuseid, sündmusi, Shared Understandingut ja selle ajalugu, memo eelistusi/õppetunde (`profile`), koostööraportit (Collaboration Friction Score komponendid) ning sync-op'ide seisu. Väliseid ressursse ei laadita (inline CSS/JS, CSP, kasutajaandmed ainult `textContent` kaudu). Muudatused tehakse ainult CLI või agendi tööriistaga. API: `/api/overview`, `/api/sessions`, `/api/snapshots`, `/api/decisions`, `/api/events`, `/api/understanding`, `/api/profile`, `/api/sync`, `/api/report`, `/api/live`.

### Sync outbox (`sync_operations`)

Memo ja Evolve on kaks sõltumatut SQLite hoidlat. Kõik memo-kirjutused (`learn confirm/reject`, `rollback-profile`, `forget --project`) käivad läbi `sync_operations` outbox'i: olekud `pending → applied / failed / reconciled`. `run_sync()` kontrollib enne kirjutamist `memo pref list --json --cwd …` reconciler'iga, kas soovitud olek on memos juba olemas (krahv katkestuse korral → `reconciled` ilma teise kirjutuseta), täidab `memo pref set/remove`, kordab `failed` op'e backoff'iga (`sync.retry_backoff_seconds`, vaikimisi `[5, 30, 300]`) ja on `--force`/korduskutsetel ohutu. `evolve status` ja `<evolve-context>` näitavad ootel/ebaõnnestunud op'e; kasutaja käivitab `evolve sync`. `rollback-profile`-iga tehtud reeglimuudatused ja memos tehtud pref_set/pref_remove opid kajastuvad `lessons.memo_key`/`memo_sync_state` veergudes (ka pärast hilisemat `evolve sync`-i).

### Suletud õppimistsükkel

Ahel on läbi testitud ja toimib ilma käsitsi vaheetappideta seal, kus see ohutu on:

1. **Parandus** — agent salvestab kasutaja paranduse `record_feedback` tööriistaga (või `evolve feedback add`); automaatne `rewind.undo` loob ainult `unclassified` mustandi ega loo ise õppetundi.
2. **Kandidaat** — `reflect` (automaatselt `idle`/`execution`/`shutdown`/`deleted` korral või käsitsi) loob kandidaadi, kui muster kordub ≥2 eri ülesandes ja ≥2 eri sessioonis.
3. **Kinnitus** — sina kinnitad CLI-ga `evolve learn confirm ID` (ainult CLI) → `user_confirmation` tõend, profiiliversioon, memo pref `evolve-<key>` outbox'i ja `sync` kaudu.
4. **Järgmine sessioon** — plugin süstib `<evolve-context>`-i rea `Confirmed lessons: …`; sama eelistus on ka Memos. Kinnitamata kandidaate, `disputed` õppetunde ega `untrusted` kogemusi ei süstita.
5. **Mõõtmine** — `evolve report` / `evolve web` annab Collaboration Friction Score'i, `friction.by_session` skoorid ja kinnitatud õppetunnid; enne/pärast kinnitust võrdlus näitab, kas parandused vähenesid. Täieliku ahela katab plugin-test „closed learning loop: correction -> reflection -> confirm -> next-session context -> report“.

## Hoidla ja seadistus

- Hoidla: `EVOLVE_HOME` või `~/.local/share/evolve` (0700), `evolve.db` (0600, WAL, `flock` alglaadimine).
- Keskkond: `EVOLVE_BIN` (plugin, vaikimisi `$HOME/.local/bin/evolve`; kui seda pole, otsitakse `evolve` PATH-ist), `EVOLVE_CONTEXT_BUDGET` (1500, 300–4000), `EVOLVE_REFLECT_MIN_INTERVAL_MS` (plugin auto-reflect rate-limit, 60000), `EVOLVE_DISABLED=1` (kõik plugina hookid no-op), `MEMO_BIN` (vaikimisi `memo` PATH-ist või `$HOME/.local/bin/memo`), `REWIND_BIN` (vaikimisi `rewind` PATH-ist või `$HOME/.local/bin/rewind`); testides `MEMO_HOME`, `REWIND_HOME`, `EVOLVE_HOME`.
- Seadistused `settings` tabelis: `learning.enabled` (true), `learning.recurrence_sessions` (2), `learning.recurrence_tasks` (2), `snapshot.interval_seconds` (30), `snapshot.debounce_seconds` (2), `snapshot.min_interval_seconds` (10), `snapshot.keep_per_session` (20), `telemetry.retention_days` (14), `events.retention_days` (365), `sync.retry_backoff_seconds` (`[5, 30, 300]`), `project.disabled` (false), `strategies.min_sample` (8), `strategies.auto_signal_days` (7). Plugin'i ajastite testülekirjutused: `EVOLVE_SNAPSHOT_DEBOUNCE_MS`, `EVOLVE_SNAPSHOT_MIN_INTERVAL_MS`, `EVOLVE_SNAPSHOT_INTERVAL_MS`, `EVOLVE_INGEST_DEBOUNCE_MS`, `EVOLVE_REFLECT_MIN_INTERVAL_MS`.
- Hoidla skeem (`user_version=5`, etapid 1–5): `identities`, `identity_versions` (profiili hetktõmmised `identity`+`rules`), `projects`, `workstreams`, `sessions`, `session_snapshots` (sh `has_plan`), `decisions`, `feedback`, `lessons`, `lesson_evidence`, `strategies`, `evaluations`, `experiences`, `events`, `telemetry`, `sync_operations`, `project_understanding(_versions)`, `settings`.

## Testid

```bash
cd ~/projektid/evolve
/usr/bin/python3 -m unittest discover -s tests -v     # 53 testi (tests/test_evolve.py) + 2 testi (tests/test_web.py) = 55 alati
bun test ./tests/test_plugin.ts                      # 18 testi (plugin/evolve.ts; timeout 30 s bunfig.toml-ist)
```

Testid on iseseisvad: ühikutestid kasutavad kohalikke fixture-CLI-sid
`tests/fixtures/fake_memo.py` ja `tests/fixtures/fake_rewind.py` ning ajutist
`EVOLVE_HOME`/`MEMO_HOME`/`REWIND_HOME` + ajutisi git-hoidlaid — seega ei ole
vaja `~/projektid/memo`/`rewind` katalooge ega puudutata päris andmeid.
`tests/test_integrations.py` sisaldab **2 valikulist integratsioonitesti** päris
`memo`/`rewind` CLI-de vastu (leitud `EVOLVE_REAL_MEMO_BIN`/`EVOLVE_REAL_REWIND_BIN`,
PATH-i või `~/.local/bin` kaudu); kui neid ei ole, jäetakse need `skipped`-ina
vahele (kokku `Ran 57 tests`, `skipped=2`). Testid ei kirjuta siiski päris
Memo/Rewindi hoidlatesse. Regressioon:

```bash
cd ~/projektid/memo && /usr/bin/python3 -m unittest discover -s tests -v && bun test ./tests/test_plugin.ts
cd ~/projektid/rewind && /usr/bin/python3 -m unittest discover -s tests -v && bun test ./tests/test_plugin.ts
```

## Etapid

- **Etapp 1 (valmis):** workstreamid, snapshotid, otsused, trust/drift + `dirty_fingerprint`, kontekst ja compaction, sync-outbox'i mootor + reconciler, plugin + testid.
- **Etapp 2 (valmis):** identiteedi versioonimine/export/history + `rollback-profile` (outbox + reconciler), Shared Understanding CLI (`evolve understanding …`), `evolve profile`, `evolve web` (read-only), `learning on/off`, `disable/enable [--project]`, skeem v3.
- **Etapp 3 (valmis):** tagasiside (`feedback add/list`), automaatne `rewind.undo` mustand, Reflection Engine (`reflect`, recurrence-lävendid, skoop-põhine `lessons.key`, rejected-kaitse), vastuoluline tõend → `disputed`, `learn candidates/list/show/confirm/reject` (memo pref outbox'i kaudu, confirm lisab `user_confirmation` ja profiiliversiooni), kontekstis kinnitatud/vaidlustatud õppetunnid ja kandidaadiloend, `report` + Collaboration Friction Score komponendid, plugin `record_feedback`/`get_evolution_report` + rate-limited auto-reflect, `/api/report` web-vaade.
- **Etapp 4 (valmis):** tingimuslikud versioonitud strateegiad (`strategies add/list/show`), opt-in A/B eksperiment (`experiment start/stop`, deterministlik rühm, `evaluations`), `tag_task` + automaatne `repeated_patch_failures`, kontekstis `Strategy hint (experiment)` ainult sobival `candidate` sessioonil, aktiivne vihje pärast `promote`'i, `rollback` (eelmine aktiivne või ilma vihjeta), snapshotidel/evaluate'is uenevad `evaluations.metrics_json`, `strategies report` kontekstigruppide ja valimi suurusega, skeem v4.
- **Etapp 5 (valmis, kohalik):** kohalik Experience Network — `experiences`, `experience add/list/show/verify`, `export --experiences` (salatid/teed eemaldatud JSON-bundle), `import-experiences` (alati `untrusted`, idempotentne, ei süstita/ei kinnitata automaatselt), plugin `record_experience`, skeem v5. Võrguprotokoll/allkiri jääb tulevikuotsuseks.

Täpsem: [`docs/architecture.md`](docs/architecture.md), hindamise juhend [`docs/eval.md`](docs/eval.md).

## Tõrkeotsing

- **`evolve: command not found`** — lisa `~/.local/bin` PATH-i või kasuta `~/.local/bin/evolve`.
- **Õppetunnid ei ilmu konteksti** — kinnitatud õppetund peab olema `evolve learn confirm ID`-iga kinnitatud; vaata `evolve learn list` ja `evolve profile`; `disputed` kuvatakse hoiatusena. Kui `learning off`, siis `reflect` ei loo uusi kandidaate (olemasolevad kinnitatud reeglid jäävad).
- **Strateegiavihjet ei tule konteksti** — kontrolli `evolve strategies show KEY` (eksperiment/aktiivne staatus), `evolve tag_task --session ID --task-class …` ja signaale (`isolated_bug`, `stable_architecture`, `limited_dependencies`; `avoid_when` signaal ei tohi olla `true`); `experiment` puhul saab vihje ainult `candidate` rühm (`control` mitte), `strategies report` näitab rühmad ja valimi suurust.
- **Imporditud kogemus ei ilmu konteksti ega reeglina** — see on kavatsuslik: `import-experiences` kirjed on alati `untrusted` ega looda automaatselt õppetundi/memo eelistust; eksplitsiitne `evolve experience verify ID` märgib ainult lokaalselt kontrollituks. Vaata `evolve experience list --trust untrusted` ja `evolve experience show ID`.
- **Plokki ei tule** — vaata, kas plugin laaditi (`grep "evolve.ts" ~/.local/share/opencode/log/opencode.log`); kontrolli käsitsi `evolve _context --session ses_test --mode first --query "test"` ja `evolve resume`; uues projektis ilma tööharude/otsusteta on plokk õigesti tühi.
- **Plugin ei reageeri kohe pärast muudatust** — `plugin/evolve.ts` on paigaldatud koopiana; käivita `./install.sh` uuesti.
- **Trust on `low` ootamatult** — kontrolli `git status`/HEAD muutust ja `rewind list --path <projekt>`; see on kavatsuslik signaal `verify files`.
- **Memo sync ebaõnnestus** — `evolve status` näitab pending/failed arvu; `evolve sync` kordab ohutult (`--json` detailideks).
- **Projekti konteksti ei süstita ja snapshote ei teki** — kontrolli `evolve status`; kui `Project tracking: disabled`, käivita `evolve enable --project` (või `evolve enable` globaalselt).
- **`evolve web` ei avane** — vaikimisi avaneb `http://127.0.0.1:8791`; kui port on kinni, anna `--port 8792`; `--no-open` jätab brauseri avamata.
- **Aegunud snapshot** — `evolve snapshot --session ID --cwd DIR` loob viimasega võrreldes erineva ainult siis, kui sisu muutus (dedupe).
