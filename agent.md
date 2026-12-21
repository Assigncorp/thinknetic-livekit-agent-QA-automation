# agent.md: project context for coding agents

Read this first in every session. Ask your agent to "read agent.md" at the start, because no tool loads this file automatically.
[README.md](README.md) is the guide for people: how to run the suite, the environments, every checkpoint, the report and CI. This file gives you the map of the code and the rules for working in it.

Last checked on 2026-12-17, after the layout and settings-source migration. If the code has moved on since then, trust the code and update this file.

---

## 1. What this project is

- **Black-box QA for a deployed voice agent.** The agent under test is the Etnyre ChipSpreader support assistant (`enterprises-product-support-assistant`), running on LiveKit Cloud. Its source lives in a separate repo (`thinknetic-livekit-agents`). The product-page UI test (Playwright) also lives in its own repo.
- **One suite, the smoke test:** offline setup checks first, then **one live call** through the LiveKit SDK with **17 timed checkpoints**, then an HTML report. A failed call is retried once in a fresh room.
- **Stack:** Python ≥ 3.11 managed with `uv`; pytest and pytest-asyncio; `livekit` and `livekit-api`; PyYAML; python-dotenv. The `lk` CLI reads the agent's own worker logs.
- **Layout:** all code is shared, in `Utilities/`. An assistant is a folder in `Assistants/` holding only its own data (`settings.json`, `smoke.yaml`) and checks of that data. The root `main.py` starts the smoke workflow.

## 2. Safety rule: the live call is real

`python main.py`, `python main.py test` and `python main.py agent-call` (and CI suites `smoke` / `agent-call`) place a **real call** to the shared agent. Every one:

- sends a **real SMS** to `SMS_TEST_PHONE`,
- creates a **real callback task** in the task service,
- writes a **real call log** through the agent's webhook,
- and on `QA_ENV=prod` does all of this in **production**.

**Never run a live call to check a code change unless you have an explicit OK for that run.** Check changes offline instead: `python main.py setup-checks`, `python main.py check-env`, `python main.py report`, and targeted pytest runs with `-m setup_checks`. If a live run is wanted, offer one pinned with `KB_SEED=<n>` so two runs are comparable. The agent's LLM answers still vary from run to run.

## 3. Commands

| Command | Live call? | What it does |
|---|---|---|
| `python main.py setup-checks` | no | 162 offline tests (`pytest -m setup_checks`); the result is in the terminal only |
| `python main.py check-env` | no | Lists each setting and where it came from (secrets shown as "set"). Fails if a required one is missing. |
| `python main.py report` | no | Builds `report/index.html` from whatever is on disk. Never fails on missing input. |
| `python main.py install` / `python main.py clean` | no | `uv sync` / delete `report/`, `report-internal/` and caches |
| `python main.py agent-call` | **yes** | The live call only (`pytest -m agent_call`) |
| `python main.py test` | **yes** | check-env → setup-checks → agent-call → report |
| `python main.py` | **yes** | clean → install → check-env → setup-checks → agent-call → report (the same steps as CI) |

- One offline test: `uv run pytest -m setup_checks Utilities/tests/setup_checks/test_results.py -k whole_words`
- Settings check: `uv run python -m Utilities.settings`
- Top-level entrypoint: `python main.py [command]`, smoke when no command is given; stdlib only, it runs everything through uv
- Modifiers: `ANSWER_CHECK=keywords|keywords+llm` (answer check), `QA_ENV=prod` (environment), `QA_ASSISTANT=<entry>` (assistant), `KB_SEED=<n>` (repeat a run's model), `KB_MODEL=FHRC28` (pin the model), `KB_RETRIES` (default 1).

## 4. Layout

```
.
├── agent.md                     this file
├── README.md                    the human guide (running, environments, checkpoints, report, CI)
├── pyproject.toml, uv.lock      the uv project; pytest finds root namespace packages through pythonpath = ["."]
├── main.py                      every entry point (python main.py [command]); QA_ENV defaults to nonprod
├── .github/workflows/smoke.yml  the "qa" workflow: triggers, settings from secrets, Pages
├── conftest.py                  settings.load() before any import; the `caller` fixture
├── Utilities/                   shared by every assistant (namespace package; no __init__.py)
│   ├── call_flow.py             the 17 checkpoints: run_attempt, Attempt/Checkpoint, call flow
│   ├── livekit.py               the product page's session, LiveKit room, turns, agent state and display_images RPC
│   ├── dialogue.py              phrase patterns, caller lines and reply rules
│   ├── config.py                loads and validates the assistant's inputs; selects model + serial
│   ├── settings.py              environment/assistant selection, models, .env and CI secrets; python main.py check-env
│   ├── tools.py                 LogTail and CallEvents for `lk agent logs`
│   ├── answer_check.py          validate: the keyword check (always); evaluate: the OpenAI judge (ANSWER_CHECK=keywords+llm)
│   ├── html_report.py           the management HTML report (the call only); python main.py report
│   ├── helpers.py               shared phone, text and timing helpers
│   └── tests/
│       ├── agent_call/test_kb_call.py  the live call, one test for every assistant (marker: agent_call)
│       └── setup_checks/               offline (marker: setup_checks): test_inputs.py, test_call.py, test_results.py = before, during, after a call
├── Assistants/Etnyre/           only what is Etnyre's own
│   ├── settings.json            models, random_models; agent, product page, caller and serials per environment
│   ├── smoke.yaml               the question, ordered expected steps, keywords, the image
│   └── tests/test_etnyre.py     offline checks of its own data (marker: setup_checks)
├── report/                      gitignored output: the call report, published to GitHub Pages
└── report-internal/             gitignored output: call and worker logs, never published
```

How the code is organised:

- **Reply tables** (`Utilities/dialogue.py`): each stage has an ordered tuple of `Rule`s, and the first that fits the agent's turn gives the caller's reply. `_Flow.negotiate` runs a table until a rule gives a result.
- **Log handlers** (`Utilities/tools.py`): `_HANDLERS` maps the first word of a log message to the `CallEvents` method that reads it.
- **Put a helper used by more than one module in `Utilities/helpers.py`**, and every path in `Utilities/settings.py`.

## 5. Code-flow map

### 5.1 The run pipeline (`python main.py`)

```mermaid
flowchart TD
    A["python main.py"] --> B["clean<br/>remove report/, report-internal/, caches"]
    B --> C["install<br/>uv sync"]
    C --> D["check-env<br/>Utilities.settings"]
    D -->|"a required setting is missing"| R
    D -->|ok| E["setup-checks<br/>pytest -m setup_checks"]
    E -->|"any failure"| R
    E -->|pass| F["agent-call<br/>pytest -m agent_call<br/>Utilities/tests/agent_call/test_kb_call.py"]
    F --> R["report<br/>Utilities.html_report<br/>always runs, pass or fail"]
    R --> X["exit code = the run's verdict"]
```

`python main.py test` is the same sequence without `clean` and `install`.

### 5.2 Module map: who calls whom

```mermaid
flowchart LR
    subgraph sg_entry["Entry points"]
        mk["main.py"]
        wf["smoke.yml (CI)"]
    end
    subgraph sg_tests["Utilities/tests/"]
        t_live["agent_call/test_kb_call.py"]
        t_off["setup_checks/test_*.py<br/>offline"]
    end
    subgraph sg_pkg["Utilities/"]
        m_set["settings.py"]
        m_in["config.py"]
        m_flow["call_flow.py"]
        m_dlg["dialogue.py"]
        m_call["livekit.py"]
        m_logs["tools.py"]
        m_val["answer_check.py"]
        m_rep["html_report.py"]
        m_help["helpers.py"]
    end
    m_conf["conftest.py<br/>settings.load + fixtures"]
    d_yaml[("Assistants/&lt;name&gt;/smoke.yaml")]
    d_json[("Assistants/&lt;name&gt;/settings.json")]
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

### 5.3 Inside the live call: `test_kb_steps_call` → `Utilities/call_flow.py:run_attempt`

```mermaid
flowchart TD
    S["test_kb_call.test_kb_steps_call<br/>skip if LiveKit keys missing, fail if a setting is missing<br/>config.sms_number_problem<br/>config.choose: seed, model, serial"] --> L0

    subgraph sg_att["Utilities/call_flow.py:run_attempt: one attempt in a fresh room, stopped after 8 min"]
        L0["_follow_logs: LogTail.start<br/>follows lk agent logs for the whole call"] --> C1
        C1["1 call_started<br/>page_session, then _connect: Call.connect, agent within 15 s"] --> C2
        C2["2 greeted<br/>first agent turn within 30 s"] --> C3
        C3["3 question_asked<br/>_greet_and_ask, _intake: serial read-back, recap, product pick"] --> C4
        C4["4 answer_received<br/>_collect_answer: one step per turn, until collection keywords"] --> C5
        C5["5 answer_valid<br/>validate (+ evaluate with keywords+llm)"] --> C6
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
        C16["16 text_valid<br/>_check_text_content: keywords (+ LLM judge) on texted message"] --> W
        W["_write_logs<br/>report-internal/call-log-attempt-N.txt<br/>report-internal/worker-log-attempt-N.txt<br/>unreached checkpoints marked failed"]
    end

    W --> P{"attempt passed?"}
    P -->|"no, and a retry is left"| L0
    P -->|"yes, or no retries left"| J["report/data/kb-smoke.json<br/>then the assertions"]
```

Any exception, and the 8-minute deadline, also land in `finally`. The checkpoint after the call that broke reads "not reached".

Where each checkpoint gets its verdict:

| # | Checkpoint | Set in (`Utilities/call_flow.py`) | Judged from |
|---|---|---|---|
| 1 | `call_started` | `_connect` | the room: an AGENT participant joined |
| 2 | `greeted` | `_greet_and_ask` | the transcript |
| 3 | `question_asked` | `_intake` | the transcript (`dialogue.intake_rules`) |
| 4 | `answer_received` | `_collect_answer` | the transcript |
| 5 | `answer_valid` | `_run_call` → `answer_check.evaluate` | ordered expected steps vs spoken answer |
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
    participant T as Test caller (Utilities/call_flow.py + livekit.Call)
    participant B as Product page backend
    participant R as LiveKit room
    participant A as Deployed agent
    participant L as lk agent logs (LogTail)
    T->>B: POST assistant-session: serial, name, company, phone
    B-->>T: LiveKit URL + token (its room config dispatches the agent)
    T->>L: start following the agent's logs, before connecting
    T->>R: connect with that token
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
    AJ[("Assistants/&lt;name&gt;/settings.json")] -->|"SERIAL_*, through settings.load"| SEL
    Y[("Assistants/&lt;name&gt;/smoke.yaml")] -->|"config.load + choose"| SEL["Selection<br/>seed, model, serial,<br/>question, expected steps,<br/>keywords, image"]
    SEL --> RA["Utilities.call_flow.run_attempt"]
    RA --> ATT["Attempt.as_dict<br/>SMS and caller numbers masked"]
    ATT --> J[("report/data/kb-smoke.json")]
    RA --> LG[("report-internal/<br/>call-log-attempt-N.txt<br/>worker-log-attempt-N.txt")]
    J --> BR["Utilities.html_report"]
    BR --> H1["report/index.html<br/>management: the call only<br/>published to GitHub Pages"]
```

`pytest -m agent_call` also writes `report/data/junit-agent-call.xml`. The report builder doesn't read it. The schema the report reads is `Attempt.as_dict()` plus the wrapper that `test_kb_call.py` writes.

### 5.6 How a setting is resolved (`settings.load`)

```mermaid
flowchart TD
    Q["QA_ENV: nonprod (default) or prod<br/>QA_ASSISTANT: a folder in Assistants/ (default: DEFAULT_ASSISTANT)"] --> P1
    P1{"Process environment has KEY?<br/>CI passes its secrets this way"} -->|yes| USE["use it"]
    P1 -->|no| K{"Which kind of setting?"}
    K -->|"ENV_SETTINGS:<br/>LiveKit URL and keys, SMS_TEST_PHONE"| P2{".env has the environment setting?<br/>KEY for nonprod, PROD_KEY for prod}
    K -->|"the assistant's settings:<br/>agent, product page, caller, serials"| P3{"the assistant's settings.json has it<br/>under the environment?"}
    P2 -->|yes| USE
    P3 -->|yes| USE
    P2 -->|no| MISS["missing: check-env fails<br/>(test_kb_call skips if the LiveKit keys are missing, fails otherwise)"]
    P3 -->|no| MISS
```

Prod never falls back to a nonprod value. Shared settings (`KB_SEED`, `KB_MODEL`, `KB_RETRIES`) come from `.env` or the process environment. Local secrets come from `.env`; CI uses repository secrets. A blank value counts as unset.

### 5.7 CI: the `qa` workflow (`.github/workflows/smoke.yml`)

```mermaid
flowchart TD
    T1["pull_request into develop"] --> PLAN
    T2["push to develop"] --> PLAN
    T3["schedule Mon-Fri 06:00 IST<br/>runs only from the default branch"] --> PLAN
    T4["workflow_dispatch<br/>environment, assistant, suite, kb_seed, kb_model"] --> PLAN
    PLAN["Plan the suite<br/>smoke = setup-checks + agent-call, or either one alone<br/>publish only on develop or develop-phase1_basic"] --> SET
    SET["Read the 4 ENV_SETTINGS secrets,<br/>named QA_PREFIX + KEY, passed on unprefixed"] --> INS["python main.py install"]
    INS --> CHK["python main.py check-env"] --> LKI["install the lk CLI"]
    LKI --> UNIT["python main.py setup-checks"] --> KB["python main.py agent-call<br/>only if setup-checks passed"]
    KB --> REP["python main.py report, always"]
    REP --> ART["artifacts: ENV-SUITE-report-N<br/>and ENV-internal-logs-N"]
    REP --> PG{"publish?"}
    PG -->|yes| PUB["publish job: deploy report/ to GitHub Pages"]
    REP --> V["Verdict: step summary,<br/>fails if any planned stage failed"]
```

Runs on the same environment queue behind each other (`concurrency: qa-<ENV>`). Different environments can run at the same time.

## 6. Design decisions (don't undo without asking)

- **Answer pass/fail is configurable** with `ANSWER_CHECK` ([settings.answer_check](Utilities/settings.py), CI's **answer_check** dropdown). `keywords`: every keyword in `smoke.yaml` must be said. `keywords+llm`: that, and the OpenAI judge ([answer_check.py](Utilities/answer_check.py)) against ordered `expected_steps`; both must pass (`call_flow._check`). Unset (the default): `keywords`. `OPENAI_API_KEY` is required only for `keywords+llm`. A judge/API error fails the judge's check; it never falls back silently. Offline tests mock the API.
- **Fixed inputs.** There is one question and one image (`Operator control panel or console`), both in the assistant's `smoke.yaml`. The only random choice is the model, FHRC28 or FHRC36 (seeded). `KB_MODEL` can pin any of the four.
- **Each model has its own product and image store.** The image is confirmed only in FHRC28's and FHRC36's stores. When an image check fails, find which model ran and its `kb_id` (`searching_images kb_id=…` in the worker log) before blaming the question. Both image checks hard-fail. They are never skipped.
- **Two environments only:** nonprod (setting names without a prefix) and prod (`PROD_` prefix). Locally, secrets are loaded from `.env`; CI reads repository secrets.
- **Settings live in two places.** Each assistant's agent, product, caller and serials are in `Assistants/<name>/settings.json`, picked by `QA_ASSISTANT` or CI's **assistant** dropdown. The LiveKit URL and keys, `SMS_TEST_PHONE` and `OPENAI_API_KEY` are in `.env` or CI secrets. **The repository is public: never put a secret or a real phone number in the JSON.** CI never reads or writes a `.env`, and doesn't read repository variables.
- **One report.** `report/` is for management and is published. It shows the live call only; never put setup checks in it. `report-internal/` holds the call and worker logs for engineers and is never published. Phone numbers are masked (`helpers.mask` / `redact`) in anything that goes into `report/`. Secrets are never printed.
- **The layout is the user's choice** (2026-12-17): the project will gain more assistants, so shared code exists once in `Utilities/` and an assistant's folder holds only its own data. Never copy code or the call test into an assistant's folder, and never name an assistant's models in shared code. There is no top-level `tests/` or `test_data/`. Folder names are capitalized, filenames are lowercase, and there are no `__init__.py` files.
- **Data structures are used where they simplify the code** (rule tables, handler maps, sets, counters), not for their own sake.

## 7. Branches and CI

```
feature branch (e.g. develop-phase1_basic) --PR--> develop --PR--> master
```

- **`develop`** is the integration and test branch. A PR into it, and every push to it, runs the **smoke suite, live call included**, on nonprod. So a push to a branch that has an open PR into `develop` places a real call: say so before pushing.
- **PRs into `develop` wait for code review** by the management team. Never merge them, and never push to `develop` or `master` directly, unless the user explicitly asks.
- **Pages:** call runs on `develop` and `develop-phase1_basic` publish their report (the list is in the "Plan the suite" step). Each publishing branch must also be allowed under Settings → Environments → github-pages → Deployment branches. `develop` isn't allowed yet, and adding it needs a repo admin.
- **Daily schedule:** GitHub runs schedules only from the default branch. That is still `master`, which has no workflow file, so the weekday 06:00 IST run doesn't happen until an admin makes `develop` the default branch.
- **Manual run on any branch** (no PR needed): `gh workflow run 360675564 --ref <branch> -f environment=NONPROD -f suite=setup-checks`. With `suite=smoke` or `suite=agent-call` it makes a live call, so it needs an explicit OK.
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
- Every test module sets `pytestmark = pytest.mark.setup_checks` or `pytest.mark.agent_call`. Offline tests must never touch the network.
- Test names read as sentences: `test_a_bad_file_fails_before_any_call`.
- Log fixtures in `test_results.py` copy real `lk agent logs` lines. When the agent's log format changes, update them with real lines.

**Where to make a change**

| To change… | Edit | Check offline with |
|---|---|---|
| an assistant's agent, product, caller or serials, or a new assistant | `Assistants/<name>/settings.json`; a new folder's name also goes in the `assistant` dropdown in `smoke.yml` | `python main.py setup-checks` (test_inputs compares the two), `python main.py check-env` |
| the question, keywords, synonyms or image | the assistant's `smoke.yaml` only, no code | `python main.py setup-checks` (test_inputs, test_etnyre) |
| how spoken forms normalise (numbers, units, plurals) | `answer_check.py` | `python main.py setup-checks` (test_results) |
| how the caller reads the agent's wording | the phrase patterns at the top of `dialogue.py` (`READY`, `TEXT_OFFER`, `FEEDBACK_ASK`, …) | `python main.py setup-checks` (test_call); a live run only with an OK |
| what the caller says, or when | the caller lines and `Rule` tables in `dialogue.py`. Order matters: the first rule that fits wins | `python main.py setup-checks` (test_call) |
| a timeout | the `*_S` constants at the top of `Utilities/call_flow.py` | `python main.py setup-checks` |
| parsing of the agent's logs | a `CallEvents` method and its `_HANDLERS` entry in `Utilities/tools.py` | `python main.py setup-checks` (test_results) |
| a setting | `Utilities/settings.py` (`ASSISTANT_REQUIRED` / `ASSISTANT_OPTIONAL`) and each assistant's `settings.json`; or for a secret `ENV_SETTINGS` / `SECRETS`, the settings step in `smoke.yml` (both the `env:` map and the `for name in` list), README "Settings in CI" | `python main.py setup-checks` (test_inputs checks the workflow against `settings.ENV_SETTINGS`) |
| a checkpoint | `Utilities.call_flow.CHECKPOINTS` (and `OPTIONAL`), a `flow.mark(...)` call, the README checkpoint table | `python main.py setup-checks`, `python main.py report` |
| the report | `Utilities/html_report.py`. Its input schema is `Attempt.as_dict()` | `python main.py report` (re-renders from the existing `report/data/`) |

When behaviour changes, update [README.md](README.md) in the same change: it documents every checkpoint, command and setting. Update this file too if the map changes.

## 9. CI tool version

CI installs one fixed `lk` release, checked against its SHA-256 (`LK_VERSION` and `LK_SHA256` in [smoke.yml](.github/workflows/smoke.yml)). To upgrade, change both.
