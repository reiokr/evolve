# Evolve — kasutaja infoleht

**Lühijuhend:** mida Evolve teeb, mida sina teed ja kuidas andmeid kaitsta.
Seis: 22.12.2026 · skeem `user_version=5` · etapid 1–5 kohalikult valmis.

---

## 1. Lühidalt

**Evolve** on lokaalne koostööjärjepidevuse kiht OpenCode 2 agendile. Ta hoiab
tööharusid, sessiooni snapshote, otsuseid, git/rewind usaldust, memo sync
outbox'i, õppetunde, tingimuslikke strateegiaid ja portatiivseid kogemusi.

- **Kõik on kohalik:** `~/.local/share/evolve/evolve.db` (0700/0600, WAL).
  Ei võrguühendusi ega välist sõltuvust (Python stdlib + õhuke OpenCode plugin).
- **Memo ja Rewind jäävad eraldi süsteemideks.** Evolve suhtleb nendega ainult
  CLI/`--json` kaudu; Memosse kirjutatakse ainult `sync_operations` outbox'i ja
  reconciler'i kaudu.
- **Reegel tekib ainult sinu kinnitusel.** Agent võib koguda tagasisidet ja
  teha ettepaneku, kuid õppetund kinnitatakse, tagasilükatakse või pööratakse
  tagasi ainult CLI-ga.

### Kes mida teeb

| Roll | Teeb |
|---|---|
| **Plugin** (`plugin/evolve.ts`) | Süstib `<evolve-context>` esimesel kasutajapäringul ja pärast compaction'it; teeb snapshote ja telemeetria/evidence'i puhverdamise; arvutab `State`/`Trust`; käivitab harva rate-limited `reflect`-i. |
| **Agent** (tööriist `evolve`) | `start/attach/update_workstream`, `record_decision`, `update_session_state`, `record_feedback`, `tag_task`, `record_experience`; küsib `get_context`, `get_decisions`, `get_session_resume`, `get_project_state`, `get_evolution_report`. |
| **Sina (CLI)** | Õppetundide `learn confirm`/`reject`, `rollback-profile`, `forget`, `disable`/`enable`, `learning on/off`, Shared Understanding (`understanding set`), strateegiate/eksperimentide haldus (`strategies …`), kogemuse `verify`, `sync`, `prune`, `web`. |

---

## 2. Igapäevane töövoog

1. **Sessiooni algus:** plugin kutsub `evolve _context`; plokk näitab tööharu
   resume'i või kandidaate, aktiivseid otsuseid, kinnitatud/vaidlustatud
   õppetunde, võimalikku strateegiavihjet ja `Trust` hinnangut. Tühi plokk on
   uues projektis normaalne.
2. **Töö käigus:** agent seob/loob tööharu, salvestab otsuseid põhjenduste ja
   alternatiividega, uuendab sessiooni seisu ning kohe pärast kasutaja parandust
   või kiitust `record_feedback`-i. Kui ülesandeklass/signaalid on selged, kutsub
   `tag_task`.
3. **Sessiooni lõpp / compaction:** snapshot salvestub automaatselt (või
   `evolve snapshot`); vigased toolid, `rewind.undo` ja muud tõendid jõuavad
   `_ingest` kaudu lokaalsesse hoidlasse. `session.compaction.ended` järel
   süstitakse tööseis uuesti.
4. **Sina vaatad ja otsustad:** `evolve status`, `evolve resume`, `evolve report`;
   `evolve learn candidates` → `learn show ID` → `learn confirm`/`reject`.
   Kui `status` näitab pending/failed sync'i, käivita `evolve sync`.
5. **Aeg-ajalt:** `evolve profile` (mida Evolve sinu kohta teab), `evolve web`
   (read-only ülevaade), `evolve export > evolve-backup.jsonl` (varundus).

---

## 3. Kiirviited: käsud

Kõigil lugemiskäskudel on `--json`; vajadusel lisa `--cwd DIR`. Täpsed lipud:
`evolve <käsk> --help`.

### Ülevaade ja otsing

| Käsk | Mida teeb |
|---|---|
| `evolve status [--cwd DIR]` | identiteet, hoidla koond, projekt, tööharud, viimane snapshot, aktiivsed otsused, learning/seis, sync |
| `evolve resume [--workstream KEY] [--session ID]` | valitud või viimase tööharu resume + trust/drift |
| `evolve context --query "…"` | otsing tööharude, snapshotide, otsuste, understandingu ja õppetundide hulgast |
| `evolve decisions [--all]` / `evolve decision-status ID active\|superseded\|rejected` | otsused ja nende staatus |
| `evolve events [--session ID] [--type TYPE] [--limit N]` | pikaajalised koostöö-tõendid |
| `evolve profile [--cwd DIR]` | identiteet, versioonid, memo eelistused, õppetunnid, understanding, kogemuste arv, sync |
| `evolve web [--port 8791] [--no-open]` | kirjutuskaitstud lokaalne UI (`http://127.0.0.1:8791`) |

### Tööharud, sessioonid, otsused

| Käsk | Mida teeb |
|---|---|
| `evolve workstream list/show KEY` | aktiivsed tööharud / tööharu detail + viimased snapshotid |
| `evolve workstream create NAME --objective "…" [--key SLUG] [--session ID]` | uus tööharu (tavaliselt agendi tööriistaga) |
| `evolve workstream attach KEY --session ID [--reassign]` | seo sessioon tööharuga; snapshote korral nõuab `--reassign` |
| `evolve workstream update KEY [--status …] [--objective …] [--next …]` | tööharu olek/plaan |
| `evolve session update --session ID [--objective …] [--next …] [--completed …] [--pending …] [--blocked …]` | sessiooni käsitsi seis |
| `evolve snapshot [--session ID] [--note "…"]` | käsitsi snapshot (dedupe'iga) |
| `evolve decide "…" --reason "…" --alt "…" [--session ID]` | struktuurne otsus |

### Identiteet, profiil, Shared Understanding ja kaitse

| Käsk | Mida teeb |
|---|---|
| `evolve identity show/set/export/history` | püsiv identiteet ja profiiliversioonid |
| `evolve rollback-profile VERSION` | taastab identiteedi + reeglid ja sünkroonib memo pref'id outbox'i kaudu |
| `evolve understanding show [--history]` / `understanding set --vision … --principle … --priority … --focus … --question …` | Shared Understanding (muudab ainult sina CLI-st) |
| `evolve learning on\|off` | `off` peatab uued õppetundide kandidaadid; olemasolevad kinnitatud reeglid jäävad |
| `evolve disable [--project]` / `evolve enable [--project]` | lülitab jälgimise välja/taas sisse (projekt või globaalne) |

### Tagasiside ja õppetunnid

Tagasiside `category`: `implementation_style`, `scope_selection`, `planning`,
`verification`, `communication`, `tool_use`, `workflow`, `friction`, `other`.
Automaatsed mustandid on `unclassified` ega loo kunagi kandidaati.

| Käsk | Mida teeb |
|---|---|
| `evolve feedback add --category C --signal positive\|negative\|neutral --reason SLUG [--summary "…"] [--session ID] [--task-id ID] [--lesson ID --effect supports\|contradicts]` | salvestab kategoriseeritud tagasiside (või tõendi olemasolevale õppetunnile) |
| `evolve feedback list [--session ID]` | tagasiside loend |
| `evolve reflect [--session ID] [--cwd DIR]` | Reflection Engine: kordumine ≥2 eri `task_id` ja ≥2 sessiooni → kandidaat; vastuolud → `disputed` |
| `evolve learn candidates` / `learn list` / `learn show ID` | kandidaadid + vaidlustatud / kõik õppetunnid / detail, loendurid, tõendid |
| `evolve learn confirm ID [--statement "…"] [--global\|--project]` | **ainult sina:** lisa kinnitus, versiooni profiil, sünkrooni memo pref (`evolve-<key>`); `disputed` nõuab `--statement`'i |
| `evolve learn reject ID --reason "…"` | **ainult sina:** tagasilükkamine; kui varem kinnitatud, loob `pref_remove` op'i |
| `evolve report [--since 7d\|24h\|all]` | koond + Collaboration Friction Score komponendid, sync-seis |

### Strateegiad ja opt-in A/B eksperiment

| Käsk | Mida teeb |
|---|---|
| `evolve tag_task --session ID --task-class K [--signals-json JSON] [--signal NAME=BOOL]` | sessiooni ülesandeklass + signaalid (nt `isolated_bug`, `stable_architecture`); automaatne `repeated_patch_failures` |
| `evolve strategies add KEY --task-class K --hint "…" [--when S …] [--avoid S …]` | uus tingimuslik versioon (`applicable_when` kõik peavad kehtima, `avoid_when` blokeerib) |
| `evolve strategies list/show KEY` | versioonid, staatused, config |
| `evolve strategies experiment start KEY --ratio 0.5 [--version N] [--salt TEXT]` / `experiment stop KEY` | A/B eksperiment ainult sobivale `task_class`+signaalidele; rühm on deterministlik (`candidate`/`control`) |
| `evolve strategies promote KEY [--version N]` | versioon `active` → tingimustele vastav sessioon saab vihje ilma A/B rühmata |
| `evolve strategies rollback KEY` | peatab eksperimendi või taastab eelmise aktiivse versiooni (või jätab vihje ära) |
| `evolve evaluate SESSION_ID --success\|--failure [--note "…"]` | sessiooni tulemus + `evaluations.metrics_json` uuendus |
| `evolve strategies report [--key KEY] [--min-sample N]` | rühmade ja kontekstigruppide tulemused, valimi suurus, `small_sample` hoiatus |

### Kogemused (kohalik Experience Network)

| Käsk | Mida teeb |
|---|---|
| `evolve experience add "TEKST" [--kind K] [--scope S] [--environment JSON] [--source SRC] [--trust local_verified\|untrusted]` | kohalik kogemus (salatite filter); vaikimisi `local_verified`, **ei ole automaatselt reegel** |
| `evolve experience list [--trust …] [--kind K]` / `experience show ID` | kogemuste loend/detail |
| `evolve experience verify ID [--note "…"]` | eksplitsiitne lokaalne kontroll; märgib `local_verified`'iks ega loo õppetundi/memo pref'i |
| `evolve export --experiences > experiences.json` | portatiivne JSON-bundle; salatid ja failiteed (`[path]`) on eemaldatud |
| `evolve import-experiences experiences.json [--json]` | **alati `untrusted`**, eemaldab teed/salatid, `import_hash`-iga idempotentne, vigased kirjed `skipped` |

### Hooldus, varundus ja privaatsus

| Käsk | Mida teeb |
|---|---|
| `evolve sync [--force] [--check] [--cwd DIR]` | töötleb memo outbox'i pending/failed opid; `--check` raporteerib drifti ilma muutmata |
| `evolve export > evolve-backup.jsonl` / `evolve import FILE` | täielik varundus/taastamine (kõik tabelid) |
| `evolve prune [--dry-run]` | kärbib vana telemeetria/events/snapshotid ja aegunud sync-opid; uusim snapshot jääb alles |
| `evolve forget --session ID` / `--event ID` / `--project` / `--all` | valitud andmete kustutamine; `--project` eemaldab ka projektipõhiste kinnitatud reeglite memo pref'id |

---

## 4. Andmed, usaldus ja piirid

- **Hoidla:** `~/.local/share/evolve/evolve.db` (+ `-wal`/`-shm`).
- **Plugin ja agendi juhend:** `~/.config/opencode/plugin/evolve.ts`,
  `~/.config/opencode/evolve.md` (kood `~/projektid/evolve`).
- **Logi:** `~/.local/share/opencode/log/opencode.log`; plugin logib ainult
  `[evolve] …` vigu.
- **Salatite filter:** kõik salvestatavad tekstiväljad (telemeetria, events,
  feedback, decisions, snapshotid, kogemused, sync payload) läbivad mustrid
  (`sk-…`, `ghp_…`, AWS, JWT, `password: …` jne) enne salvestust.
- **Trust:** `high` = git/käiv puu kattub snapshotiga; `medium` = kontrollimatu
  (nt pole git-andmeid); `low` / `verify files` = muutus pärast snapshoti.
  Trust on aus vihje, mitte absoluutne tõde.
- **Reeglite kaitse:** `learn confirm/reject`, `rollback-profile`, `disable`,
  `learning off`, `understanding set`, strateegiate/eksperimentide haldus ja
  `experience verify` on ainult CLI-s, mitte agendi tööriistas. `disputed`
  õppetund kuvatakse kontekstis hoiatusena ega muuda memo pref'i.
- **Imporditud kogemused:** alati `untrusted`; ei süstita `<evolve-context>`-i,
  ei looda õppetundi/memo pref'i, ei kinnitata automaatselt. `verify` märgib
  ainult lokaalseks kontrollituks.
- **Jälgimise väljalülitamine:** `disable --project` peatab selle projekti
  konteksti/snapshotid/ingest'i (plugin + CLI); `EVOLVE_DISABLED=1` teeb kõik
  plugina hookid no-op'iks. `learning off` peatab uued õppetunnid, kuid
  olemasolevad kinnitatud reeglid kehtivad edasi.
- **Mida Evolve ei tee:** ei muuda AGENTS.md-d, ei kirjuta Memosse ilma
  outbox'ita, ei tee võrguühendusi ega pilve; `evolve web` serveerib ainult
  `127.0.0.1`-l ja ainult `GET`-päringuid.

---

## 5. Sagedased olukorrad ja kiire tõrkeotsing

| Olukord | Mida teha |
|---|---|
| **Õige tööharu ei ole seotud** | `evolve resume` / `evolve workstream list`; kui vale, `evolve workstream attach KEY --session ID --reassign`; kui uus töö, `workstream create` või tööriist `start_workstream`. |
| **Kontekst on tühi** | Uues projektis ilma tööharude/otsuste/õppetundideta on tühi plokk ootuspärane. Kontrolli `evolve status`, `evolve profile`, `evolve sync`. |
| **Trust näitab `low`** | Kontrolli `git status`/HEAD muutust ja `rewind list --path <projekt>`; see on signaal `verify files` enne vana seisu kasutamist. |
| **Õppetund on `disputed`** | `evolve learn show ID`; seejärel kas `learn confirm ID --statement "täpsustus"` või `learn reject ID --reason "…"`. Memo pref jääb kuni otsuseni puutumata. |
| **Tahan reegli muudatust tagasi pöörata** | `evolve identity history` → `evolve rollback-profile VERSION` (taastab identiteedi + reeglid; lahknevad pref'id sync'itakse outbox'i kaudu). |
| **Sync on pending/failed** | `evolve status` → `evolve sync` (vajadusel `--force`); `learn confirm`/`reject` ja `rollback-profile` on ka siis lokaalselt ohutult salvestatud, hilisem `sync` parandab memo. |
| **Strateegiavihjet ei tule** | `strategies show KEY` (kas `experiment`/`active`), `tag_task` õige `task_class` + signaalid; ükski `avoid_when` signaal ei tohi olla `true`; `experiment` puhul saab vihje ainult `candidate`, mitte `control`. Vaata `strategies report`. |
| **Imporditud kogemus ei ilmu kuskil** | Nii peabki olema: `import-experiences` annab alati `untrusted` ega süstita reeglina. Vaata `experience list --trust untrusted`; `experience verify` ei tee sellest ikkagi õppetundi. |
| **Plokki ei tule üldse** | Kontrolli logist `grep "evolve.ts" ~/.local/share/opencode/log/opencode.log`; käivita käsitsi `evolve _context --session ses_test --mode first --query "test"`; uues projektis on tühi vastus normaalne. |
| **Plugin ei reageeri muudatusele kohe** | `plugin/evolve.ts` on paigaldatud koopiana: käivita `cd ~/projektid/evolve && ./install.sh`. |
| **Tahan midagi unustada** | Kõigepealt varunda (`evolve export > …`), siis `evolve forget --session ID` / `--event ID` / `--project` / `--all`; `evolve prune --dry-run` näitab, mida koristus teeks. |

---

## 6. Viited

- Täpne spetsifikatsioon ja otsused: [`docs/architecture.md`](architecture.md)
- Paigaldus, kõik CLI-käsud ja testid: [`README.md`](../README.md)
- Hindamise juhend ja etapp 1 tulemused: [`docs/eval.md`](eval.md)
- Agendi lühike püsiõpetus: [`evolve.md`](../evolve.md)
