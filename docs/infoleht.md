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
| `evolve workstream attach KEY --session ID [--reassign]` | seo sessioon tööharuga; snapshote korral nõuab `--reassign` (vajadusel migreerib sessiooni teisest projektist) |
| `evolve workstream update KEY [--status …] [--objective …] [--next …]` | tööharu olek/plaan |
| `evolve session update --session ID [--objective …] [--next …] [--completed …] [--pending …] [--blocked …]` | sessiooni käsitsi seis |
| `evolve session migrate --session ID [--workstream KEY] [--cwd DIR]` | liigutab sessiooni ja selle jälje (snapshotid, telemeetria, tõendid, otsused, tagasiside) praegusesse projekti; valikuline tööharu |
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

## 5. Näidis: kuidas Evolve'i kasutada („memo-database“)

Näidis kasutab projekti `~/projektid/memo`. Ava sessioon **selle projekti
kataloogis** (mitte üldises `~/projektid`-s), et tööharud ja snapshots oleksid
selle projekti omad. Kõik alltoodud CLI-käsud võib lisada `--json`-iga.

### 5.1 Sessiooni algus — loo tööharu

Ütle agendile:

> „Alusta Evolve'is tööharu `memo-database`, eesmärk on arendada memo
> mäluhoidlat. Seo see praeguse sessiooniga ja näita mulle resume'i.“

Agent kutsub `start_workstream` (või `attach_workstream`, kui tööharu on juba
olemas). Seejärel näed terminalis või vestluses:

```bash
evolve workstream list --cwd ~/projektid/memo
evolve resume --cwd ~/projektid/memo
# või vestluses: /evolve
```

Tulemus: `Workstream: memo-database — …`, `Objective: …` ja trust/rewind read
(esialgu võib trust olla `medium`, kuni git-andmed ja snapshot on olemas).
Ilma `agent`-i tööriistata saab sama teha CLI-ga:

```bash
evolve workstream create memo-database --key memo-database \
  --objective "Memo mäluhoidla arendus" --cwd ~/projektid/memo
```

### 5.2 Töö käigus — otsus ja sessiooni seis

Kui teed arhitektuurivaliku, ütle agendile:

> „Märgi Evolve'is otsus: kasutame otsinguks SQLite FTS5-d. Põhjused: lokaalne
> ja stdlib-sõltuvusteta, piisav meie mahule. Alternatiiv: eraldi
> otsingumootor.“

Agent kutsub `record_decision`; sama teeb CLI:

```bash
evolve decide "Kasutame otsinguks SQLite FTS5-d" \
  --reason "Lokaalne ja stdlib-sõltuvusteta" --reason "Piisav meie mahule" \
  --alt "Eraldi otsingumootor" --cwd ~/projektid/memo
```

Tooli/agendi kaudu antakse `--session` automaatselt. Seejärel palu:

> „Uuenda sessiooni seisu: completed FTS5 skeem, pending otsingutestid,
> next_action kirjuta otsingutestid.“

Agent kutsub `update_session_state`; automaatne (või `evolve snapshot`)
snapshot salvestub. Järgmises sessioonis samas projektis süstitakse
`<evolve-context>` automaatselt: tööharu resume, otsus ja `Trust` hinnang.
Praegu saab kontrollida:

```bash
evolve status --cwd ~/projektid/memo
evolve resume --cwd ~/projektid/memo
evolve decisions --cwd ~/projektid/memo
```

### 5.3 Parandusest saab õppetund (ainult sinu kinnitusel)

Kui kasutaja parandab agenti (nt „ära lisa selleks uut abstraktsioonikihti“),
ütle agendile, et see tagasiside kirja läheks. Agent kutsub `record_feedback`
(category `scope_selection`, signal `negative`, reason `minimal-change`,
summary + `task_id`). Sama muster peab korduma **kahes eri sessioonis ja kahe
eri ülesande (`task_id`) korral**; seejärel `reflect` loob kandidaadi. Käsitsi:

```bash
evolve learn candidates --cwd ~/projektid/memo
evolve learn show 1 --cwd ~/projektid/memo
evolve learn confirm 1 --statement "Eelista väikeseid ja piiritletud muudatusi" \
  --cwd ~/projektid/memo
```

`learn confirm` lisab `user_confirmation` tõendi, versioonib profiili ja
sünkroonib memo eelistuse `evolve-scope_selection.minimal-change` outbox'i
kaudu. Kontroll:

```bash
memo pref list --cwd ~/projektid/memo
evolve profile --cwd ~/projektid/memo
```

Kui õppetund muutub vastuolulise tõendi tõttu `disputed`-iks, jääb memo pref
puutumata ja context näitab hoiatust; lahenda `learn confirm ID --statement "…"`
või `learn reject ID --reason "…"`-iga. `learn confirm`/`reject` on alati ainult
CLI-s, mitte agendi tööriistas.

### 5.4 Kogemus ja selle jagamine

Kui midagi rasket õnnestus ja tahad selle kohaliku kogemusena alles hoida:

> „Salvesta Evolve'is kogemus: FTS5 external-content tabeli puhul tuleb
> pärast massiimporti käivitada rebuild.“

Agent kutsub `record_experience`; käsitsi:

```bash
evolve experience add "FTS5 external-content tabeli puhul käivita pärast massiimporti rebuild" \
  --kind gotcha --scope project --cwd ~/projektid/memo
evolve experience list --cwd ~/projektid/memo
```

Kogemus ei ole reegel ega lähe `<evolve-context>`-i. Teise masinasse/projekti
jagamine:

```bash
evolve export --experiences > ~/memo-kogemused.json       # salatid ja teed eemaldatud
# teises kohas:
evolve import-experiences ~/memo-kogemused.json            # alati untrusted
evolve experience list --trust untrusted
evolve experience show 1
evolve experience verify 1 --note "kontrollisin lokaalselt"
```

Isegi `experience verify` ei loo õppetundi ega memo eelistust; see märgib
kogemuse ainult lokaalselt kontrollituks.

### 5.6 Kuidas õppetund järgmist sessiooni mõjutab

Suletud tsükkel toimib nii:

1. **Parandus:** kasutaja paranduse kohta salvestab agent `record_feedback`
   (või sina `evolve feedback add`). Automaatne `rewind.undo` märk sisestab
   ainult `unclassified` mustandi ega loo ise õppetundi.
2. **Kandidaat:** `reflect` (automaatselt `idle`/`execution`/`shutdown`/`deleted`
   korral või käsitsi) teeb kandidaadi, kui muster kordub vähemalt kahes eri
   ülesandes ja kahes eri sessioonis.
3. **Kinnitus:** sina kinnitad `evolve learn confirm ID`-iga (ainult CLI).
   Lisandub `user_confirmation` tõend, profiiliversioon ja memo eelistus
   `evolve-<key>` outbox'i kaudu.
4. **Järgmine sessioon:** plugin süstib `<evolve-context>`-i rea
   `Confirmed lessons: …`; Memo plokk näeb sama eelistust. Kinnitamata
   kandidaate, `disputed` õppetunde ega `untrusted` kogemusi ei süstita.
5. **Mõõtmine:** `evolve report --since 7d` (või `evolve report --json` /
   veebiraport) näitab Collaboration Friction Score'i, `friction.by_session`
   skoore ja kinnitatud õppetunde — võrdle tulemust enne ja pärast kinnitust,
   et näha, kas parandused vähenesid.

### 5.7 Nädalane kiirkontroll

```bash
evolve status --cwd ~/projektid/memo       # projekt, tööharud, sync, learning
evolve report --since 7d --cwd ~/projektid/memo   # Friction Score + koond
evolve profile --cwd ~/projektid/memo      # mida Evolve sinu kohta teab
evolve sync --cwd ~/projektid/memo         # kui status näitas pending/failed
evolve web                                 # read-only ülevaade 127.0.0.1:8791
evolve export > ~/evolve-backup-$(date +%F).jsonl  # täisvarundus
```

---

## 6. Sagedased olukorrad ja kiire tõrkeotsing

| Olukord | Mida teha |
|---|---|
| **Õige tööharu ei ole seotud** | `evolve resume` / `evolve workstream list`; kui vale, `evolve workstream attach KEY --session ID --reassign`; kui uus töö, `workstream create` või tööriist `start_workstream`. |
| **Sessioon oli varem teise projekti all** | Ava/liigu uue projekti kataloogi või lisa `--cwd <uue projekti kataloog>`: `evolve workstream attach KEY --session ID` või `evolve session migrate --session ID --workstream KEY` migreerib sessiooni ja kogu selle jälje (snapshotid, otsused, tagasiside, telemeetria); `forget --session` pole vaja. |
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

## 7. Viited

- Täpne spetsifikatsioon ja otsused: [`docs/architecture.md`](architecture.md)
- Paigaldus, kõik CLI-käsud ja testid: [`README.md`](../README.md)
- Hindamise juhend ja etapp 1 tulemused: [`docs/eval.md`](eval.md)
- Agendi lühike püsiõpetus: [`evolve.md`](../evolve.md)
