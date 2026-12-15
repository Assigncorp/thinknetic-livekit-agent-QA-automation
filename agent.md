# agent.md: project context for coding agents

Read this first in every session. Ask your agent to "read agent.md" at the start, because no tool loads this file automatically.
[README.md](README.md) is the guide for people: how to run the suite, the environments, every checkpoint, the report and CI. This file gives you the map of the code and the rules for working in it.

Last checked on 2026-12-15, after the move to the `src/` layout on `develop-phase1_basic`. If the code has moved on since then, trust the code and update this file.

---

## 1. What this project is

- **Black-box QA for a deployed voice agent.** The agent under test is the Etnyre ChipSpreader support assistant (`enterprises-product-support-assistant`), running on LiveKit Cloud. Its source lives in a separate repo (`thinknetic-livekit-agents`). The product-page UI test (Playwright) also lives in its own repo.
- **One suite, the smoke test:** offline unit checks first, then **one live call** through the LiveKit SDK with **17 timed checkpoints**, then an HTML report. A failed call is retried once in a fresh room.
- **Stack:** Python ≥ 3.11 managed with `uv`; pytest and pytest-asyncio; `livekit` and `livekit-api`; PyYAML; python-dotenv. The `lk` CLI reads the agent's own worker logs.
- **Size:** nine modules in one flat package, `src/livekit_qa/`. The flat layout below is deliberate.

## 2. Safety rule: the live call is real

`make smoke`, `make test` and `make kb` (and CI suites `smoke` / `live`) place a **real call** to the shared agent. Every one:

- sends a **real SMS** to `SMS_TEST_PHONE`,
- creates a **real callback task** in the task service,
- writes a **real call log** through the agent's webhook,
- and on `QA_ENV=prod` does all of this in **production**.

**Never run a live call to check a code change unless you have an explicit OK for that run.** Check changes offline instead: `make unit`, `make check-env`, `make report`, and targeted pytest runs with `-m offline`. If a live run is wanted, offer one pinned with `KB_SEED=<n>` so two runs are comparable. The agent's LLM answers still vary from run to run.

## 3. Commands

| Command | Live call? | What it does |
|---|---|---|
| `make unit` | no | 140 offline tests (`pytest -m offline`) → `report-internal/junit-unit.xml` |
| `make check-env` | no | Lists each setting and where it came from (secrets shown as "set"). Fails if a required one is missing. |
| `make report` | no | Builds `report/index.html` and `report-internal/index.html` from whatever is on disk. Never fails on missing input. |
| `make install` / `make clean` | no | `uv sync` / delete `report/`, `report-internal/` and caches |
| `make kb` | **yes** | The live call only (`pytest -m live`) |
| `make test` | **yes** | check-env → unit → kb → report |
| `make smoke` | **yes** | clean → install → check-env → unit → kb → report (the same steps as CI) |

- One offline test: `uv run pytest -m offline tests/unit/test_keyword_validator.py -k whole_words`
- A module as a script: `PYTHONPATH=src uv run python -m livekit_qa.settings` (the package is run from `src/`, not installed)
- Modifiers: `QA_ENV=prod` (environment), `QA_ASSISTANT=<entry>` (assistant), `KB_SEED=<n>` (repeat a run's model), `KB_MODEL=FHRC28` (pin the model), `KB_RETRIES` (default 1).

## 4. Layout

```
.
├── agent.md                     this file
├── README.md                    the human guide (running, environments, checkpoints, report, CI)
├── Makefile                     every entry point; QA_ENV defaults to nonprod
├── pyproject.toml, uv.lock      the uv project; pytest finds the package through pythonpath = ["src"]
├── .env.example                 the settings layout; copy to .env (gitignored, laptops only)
├── .github/workflows/smoke.yml  the "qa" workflow: triggers, settings from secrets, Pages
├── src/livekit_qa/              the package (a namespace package: no __init__.py needed)
│   ├── settings.py              QA_ENV, QA_ASSISTANT, setting names and sources, REQUIRED, SECRETS, all paths; make check-env
│   ├── smoke_inputs.py          loads and validates smoke.yaml and the serials; choose() picks model + serial (seeded); sms_number_problem
│   ├── call_flow.py             the 17 checkpoints: run_attempt, Attempt/Checkpoint, the checks on the agent's logs
│   ├── dialogue.py              phrase patterns, caller lines, and the Rule tables that map a turn to a reply
│   ├── livekit_client.py        the LiveKit room: token + agent dispatch, turns, agent state, display_images RPC
│   ├── agent_logs_client.py     LogTail follows `lk agent logs`; CallEvents reads the lines in one pass (_HANDLERS)
│   ├── keyword_validator.py     the keyword check: normalisation, whole-word match, synonyms
│   ├── html_report.py           report/index.html (management) + report-internal/index.html (engineers); make report
│   └── helpers.py               shared helpers: phone numbers (last10, mask, redact), wait_until, mmss
├── test_data/assistants.json    each assistant's agent, product, caller and 4 serials, per environment
├── test_data/smoke.yaml         the call's fixed inputs: the question, keywords, the image
├── tests/
│   ├── conftest.py              settings.load() before any import; `product` and `caller` fixtures
│   ├── unit/test_*.py           offline tests, one file per module (marker: offline)
│   └── live/test_kb_call.py     the live call (marker: live)
├── report/                      gitignored output: the call report, published to GitHub Pages
└── report-internal/             gitignored output: unit results, call and worker logs, never published
```

How the code is organised:

- **Reply tables** (`dialogue.py`): each stage has an ordered tuple of `Rule`s, and the first that fits the agent's turn gives the caller's reply. `_Flow.negotiate` runs a table until a rule gives a result.
- **Log handlers** (`agent_logs_client.py`): `_HANDLERS` maps the first word of a log message to the `CallEvents` method that reads it.
- **Put a helper used by more than one module in `helpers.py`**, and every path in `settings.py`.

## 5. Code-flow map

### 5.1 The run pipeline (`make smoke`)

```mermaid
flowchart TD
    A["make smoke"] --> B["clean<br/>remove report/, report-internal/, caches"]
    B --> C["install<br/>uv sync"]
    C --> D["check-env<br/>livekit_qa.settings"]
    D -->|"a required setting is missing"| R
    D -->|ok| E["unit<br/>pytest -m offline"]
    E -->|"any failure"| R
    E -->|pass| F["kb<br/>pytest -m live<br/>tests/live/test_kb_call.py"]
    F --> R["report<br/>livekit_qa.html_report<br/>always runs, pass or fail"]
    R --> X["exit code = the run's verdict"]
```

`make test` is the same sequence without `clean` and `install`.

### 5.2 Module map: who calls whom

```mermaid
flowchart LR
    subgraph sg_entry["Entry points"]
        mk["Makefile"]
        wf["smoke.yml (CI)"]
    end
    subgraph sg_tests["tests/"]
        t_live["live/test_kb_call.py"]
        t_off["unit/test_*.py<br/>offline"]
    end
    subgraph sg_pkg["src/livekit_qa/"]
        m_set["settings.py"]
        m_in["smoke_inputs.py"]
        m_flow["call_flow.py"]
        m_dlg["dialogue.py"]
        m_call["livekit_client.py"]
        m_logs["agent_logs_client.py"]
        m_val["keyword_validator.py"]
        m_rep["html_report.py"]
        m_help["helpers.py"]
    end
    m_conf["tests/conftest.py<br/>settings.load + fixtures"]
    d_yaml[("test_data/smoke.yaml")]
    d_json[("test_data/assistants.json")]
    d_env[(".env")]
    x_lk["lk CLI<br/>lk agent logs"]
    x_sdk["LiveKit SDK"]

    wf --> mk
    mk --> m_set & t_live & t_off & m_rep
    m_conf --> m_set
    t_live --> m_in & m_flow & m_dlg & m_set
    t_off --> m_in & m_val & m_logs & m_flow & m_dlg & m_set & m_help
    m_flow --> m_dlg & m_call & m_logs & m_val & m_in & m_set & m_help
    m_in --> m_val & m_set & m_help
    m_dlg & m_logs & m_val & m_rep --> m_help
    m_rep --> m_set
    m_in --> d_yaml
    m_set --> d_env & d_json
    m_logs --> x_lk
    m_call --> x_sdk
```

### 5.3 Inside the live call: `test_kb_steps_call` → `call_flow.run_attempt`

```mermaid
flowchart TD
    S["test_kb_call.test_kb_steps_call<br/>skip if LiveKit keys missing, fail if a setting is missing<br/>smoke_inputs.sms_number_problem<br/>smoke_inputs.choose: seed, model, serial"] --> L0

    subgraph sg_att["call_flow.run_attempt: one attempt in a fresh room, stopped after 8 min"]
        L0["_follow_logs: LogTail.start<br/>follows lk agent logs for the whole call"] --> C1
        C1["1 call_started<br/>_connect: agent_token + Call.connect, agent within 15 s"] --> C2
        C2["2 greeted<br/>first agent turn within 30 s"] --> C3
        C3["3 question_asked<br/>_greet_and_ask, _intake: serial read-back, recap, product pick"] --> C4
        C4["4 answer_received<br/>_collect_answer: one step per turn, until every keyword"] --> C5
        C5["5 answer_valid<br/>keyword_validator.validate"] --> C6
        C6["6 image_triggered<br/>_check_image_triggered"] --> C7
        C7["7 image_requested<br/>_request_image"] --> C8
        C8["8 text_asked<br/>negotiate(text_rules)"] --> C9
        C9["9 text_triggered<br/>_check_text_triggered"] --> C10
        C10["10 callback_asked<br/>negotiate(callback_rules)"] --> C11
        C11["11 callback_task_created<br/>_check_callback_task"] --> C12
        C12["12 thanks_sent"] --> C13
        C13["13-14 feedback_asked / feedback_answered<br/>_feedback, optional"] --> C15
        C15["15 call_closed<br/>_wait_close, within 30 s"] --> FIN
        C1 -.->|fail| FIN
        C2 -.->|fail| FIN
        C3 -.->|fail| FIN
        FIN["finally: Call.hang_up"] --> C17
        C17["17 call_log_complete<br/>_after_the_call: LogTail.finish, then _check_call_log"] --> C16
        C16["16 text_valid<br/>_check_text_content: validate the texted message"] --> W
        W["_write_logs<br/>report-internal/call-log-attempt-N.txt<br/>report-internal/worker-log-attempt-N.txt<br/>unreached checkpoints marked failed"]
    end

    W --> P{"attempt passed?"}
    P -->|"no, and a retry is left"| L0
    P -->|"yes, or no retries left"| J["report/data/kb-smoke.json<br/>then the assertions"]
```

Any exception, and the 8-minute deadline, also land in `finally`. The checkpoint after the call that broke reads "not reached".

Where each checkpoint gets its verdict:

| # | Checkpoint | Set in (`call_flow.py`) | Judged from |
|---|---|---|---|
| 1 | `call_started` | `_connect` | the room: an AGENT participant joined |
| 2 | `greeted` | `_greet_and_ask` | the transcript |
| 3 | `question_asked` | `_intake` | the transcript (`dialogue.intake_rules`) |
| 4 | `answer_received` | `_collect_answer` | the transcript |
| 5 | `answer_valid` | `_run_call` → `keyword_validator.validate` | keywords in the answer turns |
| 6 | `image_triggered` | `_check_image_triggered` | agent logs (`CallEvents.image_pushes`) **and** caller screen (`Call.images`) |
| 7 | `image_requested` | `_request_image` | agent logs (`CallEvents.image_requests`) **and** caller screen, matched by `same_image` |
| 8 | `text_asked` | `_Flow.negotiate` | the transcript (`dialogue.text_rules`) |
| 9 | `text_triggered` | `_check_text_triggered` | agent logs (`CallEvents.texts_to`), before thanks |
| 10 | `callback_asked` | `_Flow.negotiate` | the transcript (`dialogue.callback_rules`) |
| 11 | `callback_task_created` | `_check_callback_task` | agent logs (`CallEvents.callback_created`: 2xx, caller's number) |
| 12 | `thanks_sent` | `_run_call` | the caller said it |
| 13–14 | `feedback_asked`, `feedback_answered` | `_feedback` | the transcript. **Optional:** a miss is noted, not failed |
| 15 | `call_closed` | `_wait_close` | the room: agent left or room deleted |
| 16 | `text_valid` | `_check_text_content` | the texted message from the agent logs |
| 17 | `call_log_complete` | `_check_call_log` | agent logs (`CallEvents.call_record`: analysed, summary + notes, webhook 2xx) |

### 5.4 What crosses the wire during a call

```mermaid
sequenceDiagram
    participant T as Test caller (call_flow + livekit_client.Call)
    participant R as LiveKit room
    participant A as Deployed agent
    participant L as lk agent logs (LogTail)
    T->>L: start following the agent's logs, before connecting
    T->>R: connect with a self-minted token<br/>RoomConfiguration dispatches AGENT_NAME<br/>with product + serial + caller metadata
    R->>A: dispatch the agent into the room
    A-->>T: joins as a kind=AGENT participant
    A-->>T: each turn is one text stream on lk.transcription
    A-->>T: state on attribute lk.agent.state (listening, thinking, speaking)
    T->>R: caller messages on lk.chat, sent only while the agent is listening
    A-->>T: RPC display_images puts pictures on the caller's screen
    A->>L: logs sending_text, request_callback, pushing_images,<br/>image_requested, call_log_delivered
    A-->>R: deletes the room after its closing line
    T->>L: finish: wait for a call_log_* line (up to 120 s), then stop
```

### 5.5 Data and reports

```mermaid
flowchart LR
    AJ[("test_data/assistants.json")] -->|"SERIAL_*, through settings.load"| SEL
    Y[("test_data/smoke.yaml")] -->|"smoke_inputs.load + choose"| SEL["Selection<br/>seed, model, serial,<br/>question, keywords, image"]
    SEL --> RA["call_flow.run_attempt"]
    RA --> ATT["Attempt.as_dict<br/>SMS and caller numbers masked"]
    ATT --> J[("report/data/kb-smoke.json")]
    RA --> LG[("report-internal/<br/>call-log-attempt-N.txt<br/>worker-log-attempt-N.txt")]
    U["pytest -m offline"] --> JU[("report-internal/junit-unit.xml")]
    J --> BR["livekit_qa.html_report"]
    JU --> BR
    LG --> BR
    BR --> H1["report/index.html<br/>management: the call only<br/>published to GitHub Pages"]
    BR --> H2["report-internal/index.html<br/>engineers: unit checks + log links<br/>CI artifact only"]
```

`pytest -m live` also writes `report/data/junit-kb.xml`. The report builder doesn't read it. The schema the report reads is `Attempt.as_dict()` plus the wrapper that `test_kb_call.py` writes.

### 5.6 How a setting is resolved (`settings.load`)

```mermaid
flowchart TD
    Q["QA_ENV: nonprod (default) or prod<br/>QA_ASSISTANT: an assistants.json entry (default: the first)"] --> P1
    P1{"Process environment has KEY?<br/>CI passes its secrets this way"} -->|yes| USE["use it"]
    P1 -->|no| K{"Which kind of setting?"}
    K -->|"ENV_SETTINGS:<br/>LiveKit URL and keys, SMS_TEST_PHONE"| P2{".env has the environment's name?<br/>KEY for nonprod, PROD_KEY for prod"}
    K -->|"ASSISTANT_SETTINGS:<br/>agent, product, caller, serials"| P3{"assistants.json has it under<br/>assistant > environment?"}
    P2 -->|yes| USE
    P3 -->|yes| USE
    P2 -->|no| MISS["missing: check-env fails<br/>(test_kb_call skips if the LiveKit keys are missing, fails otherwise)"]
    P3 -->|no| MISS
```

Prod never falls back to a nonprod value. Shared settings (`KB_SEED`, `KB_MODEL`, `KB_RETRIES`) are read from `.env` without a prefix. An assistant setting in `.env` is ignored. A blank value counts as unset.

### 5.7 CI: the `qa` workflow (`.github/workflows/smoke.yml`)

```mermaid
flowchart TD
    T1["pull_request into develop"] --> PLAN
    T2["push to develop"] --> PLAN
    T3["schedule Mon-Fri 06:00 IST<br/>runs only from the default branch"] --> PLAN
    T4["workflow_dispatch<br/>environment, assistant, suite, kb_seed, kb_model"] --> PLAN
    PLAN["Plan the suite<br/>smoke = unit + kb, unit, live = kb only<br/>publish only on develop or develop-phase1_basic"] --> SET
    SET["Read the 4 ENV_SETTINGS secrets,<br/>named QA_PREFIX + KEY, passed on unprefixed"] --> INS["make install"]
    INS --> CHK["make check-env"] --> LKI["install the lk CLI"]
    LKI --> UNIT["make unit"] --> KB["make kb<br/>only if unit passed"]
    KB --> REP["make report, always"]
    REP --> ART["artifacts: ENV-SUITE-report-N<br/>and ENV-internal-unit-checks-N"]
    REP --> PG{"publish?"}
    PG -->|yes| PUB["publish job: deploy report/ to GitHub Pages"]
    REP --> V["Verdict: step summary,<br/>fails if any planned stage failed"]
```

Runs on the same environment queue behind each other (`concurrency: qa-<ENV>`). Different environments can run at the same time.

## 6. Design decisions (don't undo without asking)

- **The answer check is keyword-only and deterministic** ([keyword_validator.py](src/livekit_qa/keyword_validator.py)). Every keyword, or one of its synonyms, must appear as whole words, in any order. There is no LLM judge, question bank, image list or set of KB documents. Don't propose any of these unless the user raises it. **Fix a false failure** by adding a synonym in `test_data/smoke.yaml`, or a normalisation rule in `keyword_validator.py` when it's a general spoken-form issue.
- **Fixed inputs.** There is one question and one image (`Operator control panel or console`), both in `test_data/smoke.yaml`. The only random choice is the model, FHRC28 or FHRC36 (seeded). `KB_MODEL` can pin any of the four.
- **Each model has its own product and image store.** The image is confirmed only in FHRC28's and FHRC36's stores. When an image check fails, find which model ran and its `kb_id` (`searching_images kb_id=…` in the worker log) before blaming the question. Both image checks hard-fail. They are never skipped.
- **Two environments only:** nonprod (setting names without a prefix) and prod (`PROD_` prefix). The names are the same in `.env` and in GitHub.
- **Settings live in two places** (the manager's request, 2026-12-15). Each assistant's agent, product, caller and serials are in `test_data/assistants.json`, picked by `QA_ASSISTANT` or CI's **assistant** dropdown. The LiveKit URL and keys and `SMS_TEST_PHONE` are in `.env` or CI's repository secrets. **The repository is public: never put a secret or a real phone number in the JSON.** CI never reads or writes a `.env`, and doesn't read repository variables.
- **Two reports.** `report/` is for management and is published. `report-internal/` is for engineers and is never published. Phone numbers are masked (`helpers.mask` / `redact`) in anything that goes into `report/`. Secrets are never printed.
- **The layout is the user's choice** (2026-12-15): standard `src/` + `tests/` + `test_data/`, one flat package, few files with specific names, no `__init__.py`. A larger multi-package `src/` restructure was rolled back on 2026-12-02. Ask before reorganising anything, and don't split modules into one-concept files.
- **Data structures are used where they simplify the code** (rule tables, handler maps, sets, counters), not for their own sake.

## 7. Branches and CI

```
feature branch (e.g. develop-phase1_basic) --PR--> develop --PR--> master
```

- **`develop`** is the integration and test branch. A PR into it, and every push to it, runs the **smoke suite, live call included**, on nonprod. So a push to a branch that has an open PR into `develop` places a real call: say so before pushing.
- **PRs into `develop` wait for code review** by the management team. Never merge them, and never push to `develop` or `master` directly, unless the user explicitly asks.
- **Pages:** call runs on `develop` and `develop-phase1_basic` publish their report (the list is in the "Plan the suite" step). Each publishing branch must also be allowed under Settings → Environments → github-pages → Deployment branches. `develop` isn't allowed yet, and adding it needs a repo admin.
- **Daily schedule:** GitHub runs schedules only from the default branch. That is still `master`, which has no workflow file, so the weekday 06:00 IST run doesn't happen until an admin makes `develop` the default branch.
- **Manual run on any branch** (no PR needed): `gh workflow run 360675564 --ref <branch> -f environment=NONPROD -f suite=unit`. With `suite=smoke` or `suite=live` it makes a live call, so it needs an explicit OK.
- **Other branches:** `develop-sanity` is the KB sanity suite (manual trigger only). Don't merge it into `develop` as it is, because it would replace the smoke test there. `feature/bearcat-roadsaver` is built on the old `develop`. The old 411-test suite lives in `develop`'s history at `31a88ed`.
- Commit or push only when asked.

## 8. Conventions and how to change things

**Code style**
- `from __future__ import annotations`, type hints and dataclasses throughout. Python ≥ 3.11.
- Docstrings and comments are plain English and explain *why*. Text that ends up in the report is written for non-engineers.
- A broad `except` only appears with `# noqa: BLE001 - <reason>`, and the failure is recorded (in a checkpoint detail, `attempt.error` or `worker_log_note`), never swallowed.
- Settings are read with `os.getenv(X) or default`, so a blank value counts as unset.
- `html_report.py` never fails because an input is missing. It shows "Did not run" instead.
- One event loop for the whole session (pyproject `asyncio_default_*_loop_scope = "session"`), because the LiveKit SDK binds its handles to their loop.

**Tests**
- Every test module sets `pytestmark = pytest.mark.offline` or `pytest.mark.live`. Offline tests must never touch the network.
- Test names read as sentences: `test_a_bad_file_fails_before_any_call`.
- Log fixtures in `test_agent_logs_client.py` copy real `lk agent logs` lines. When the agent's log format changes, update them with real lines.

**Where to make a change**

| To change… | Edit | Check offline with |
|---|---|---|
| an assistant's agent, product, caller or serials, or a new assistant | `test_data/assistants.json`; a new entry's name also goes in the `assistant` dropdown in `smoke.yml` | `make unit` (test_settings compares the two), `make check-env` |
| the question, keywords, synonyms or image | `test_data/smoke.yaml` only, no code | `make unit` (test_smoke_inputs, test_keyword_validator) |
| how spoken forms normalise (numbers, units, plurals) | `keyword_validator.py` | `make unit` (test_keyword_validator) |
| how the caller reads the agent's wording | the phrase patterns at the top of `dialogue.py` (`READY`, `TEXT_OFFER`, `FEEDBACK_ASK`, …) | `make unit` (test_dialogue); a live run only with an OK |
| what the caller says, or when | the caller lines and `Rule` tables in `dialogue.py`. Order matters: the first rule that fits wins | `make unit` (test_dialogue) |
| a timeout | the `*_S` constants at the top of `call_flow.py` | `make unit` |
| parsing of the agent's logs | a `CallEvents` method and its `_HANDLERS` entry in `agent_logs_client.py` | `make unit` (test_agent_logs_client) |
| a setting | `settings.py` (`ASSISTANT_REQUIRED` / `ASSISTANT_SETTINGS`) and `test_data/assistants.json`; or for a secret `ENV_SETTINGS` / `SECRETS`, the settings step in `smoke.yml` (both the `env:` map and the `for name in` list), `.env.example`, README "Settings in CI" | `make unit` (test_settings checks the workflow against `settings.ENV_SETTINGS`) |
| a checkpoint | `call_flow.CHECKPOINTS` (and `OPTIONAL`), a `flow.mark(...)` call, the README checkpoint table | `make unit`, `make report` |
| the report | `html_report.py`. Its input schema is `Attempt.as_dict()` | `make report` (re-renders from the existing `report/data/`) |

When behaviour changes, update [README.md](README.md) in the same change: it documents every checkpoint, command and setting. Update this file too if the map changes.

## 9. CI tool version

CI installs one fixed `lk` release, checked against its SHA-256 (`LK_VERSION` and `LK_SHA256` in [smoke.yml](.github/workflows/smoke.yml)). To upgrade, change both.
