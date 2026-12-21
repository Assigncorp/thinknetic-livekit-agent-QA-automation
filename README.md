# Thinknetic LiveKit agent: smoke test

This is the standard smoke test for Thinknetic's deployed support agents. Each one is an entry in [Assistants](#assistants); the first is Etnyre's ChipSpreader. It runs against one environment at a time: nonprod by default, or prod (see [Environments](#environments)). Every run executes two stages in order:

1. **Setup checks** (offline):
   - [smoke.yaml](Assistants/Etnyre/smoke.yaml), the call's fixed inputs, is valid
   - offline tests for the keyword check and the LLM judge
   - reading the agent's logs
2. **LiveKit KB-steps call** ([test_kb_call.py](Utilities/tests/agent_call/test_kb_call.py)). One live call to the deployed agent over the LiveKit SDK asks one fixed question, the same on every run. The spoken answer is checked for the keywords in `smoke.yaml`, and with `ANSWER_CHECK=keywords+llm` also by an OpenAI judge against its ordered expected steps. The caller then asks for the same steps to be texted to a different number (`SMS_TEST_PHONE`); the text is read from the agent's own logs and checked the same way.

A failure in stage 1 stops the run before the live call. The HTML report is built every time, pass or fail.

The product-page UI test (Playwright) is no longer here. It now lives in its own repo.

## Run it

> [!IMPORTANT]
> **After every `git pull`, run the smoke test with a clean uv cache:**
>
> ```bash
> git pull
> uv cache clean && python main.py
> ```
>
> `uv cache clean` drops any stale cached packages so `python main.py` installs exactly what the pulled code expects.

First-time setup:

```bash
brew install uv             # installs Python packages and runs the tests (needs Python 3.11 or later)
brew install livekit-cli    # the `lk` CLI, to read the agent's logs (CI installs it too)
cp .env.example .env        # then fill in the required local values
```

The runner reads the environment's settings from `.env` and never prints secrets; process
environment variables override `.env`.
CI continues to use GitHub Actions Secrets and does not read `.env`.

```bash
python main.py              # clean, install, check-env, setup-checks, agent-call, report - the same steps as CI
open report/index.html
```

### Choose how the answer is checked

By default the answer is checked by keywords only, with no OpenAI call. Add the LLM judge only when you want it:

```bash
# Keyword check only (the default)
python main.py

# Keywords and the LLM judge (needs a valid OPENAI_API_KEY in .env)
ANSWER_CHECK=keywords+llm python main.py

# See which check a run will use, without placing a call
python main.py check-env
```

To use the judge on every local run, add `ANSWER_CHECK=keywords+llm` to `.env`; a value on the command line, such as `ANSWER_CHECK=keywords`, overrides `.env` for that run. In CI, use the **answer_check** list under Actions → **qa** → **Run workflow**; it also defaults to `keywords`. See [How the answer is checked](#the-live-call).

Every `python main.py` run, whichever check it uses, places a real call: it sends a real text and creates a callback task.

`python main.py` is the single entrypoint; with no command it runs the whole smoke workflow. `python main.py --help` lists the commands. It needs only the standard library, so `python3 main.py` works too; the packages run through uv.

| Command | What it does |
|---|---|
| `QA_ENV=prod python main.py` | The same run against prod. Works with every command below. |
| `python main.py check-env` | Shows the environment's settings and where each one comes from (secrets are shown as "set"). Fails if one the live call needs is missing. |
| `python main.py test` | The same sequence without the clean and install steps. |
| `python main.py setup-checks` | Setup checks only, with no call. Results show in the terminal, not in a report. |
| `python main.py agent-call` | Live call only. |
| `python main.py report` | Builds `report/index.html` from whatever has run. |
| `python main.py install` / `python main.py clean` | Installs the packages / removes the old reports and caches. |
| `KB_RETRIES=0 python main.py agent-call` | Turns the retry off, so a failed call is not made again. Each call sends a real text and creates a callback task. |
| `KB_SEED=123456789 python main.py agent-call` | Repeats a run's exact model (and so serial). The seed is printed and shown in the report. |
| `KB_MODEL=FHRC28 python main.py agent-call` | Pins the model, and so its serial. Any of the four models works here, but each has its own image store, and the image in [smoke.yaml](Assistants/Etnyre/smoke.yaml) is confirmed only in FHRC28's and FHRC36's, so a VHRS model's image check can fail. |
| `ANSWER_CHECK=keywords+llm python main.py` | Adds the LLM judge to the keyword check (needs `OPENAI_API_KEY`). Without it, the default is keywords only, with no OpenAI call. See [How the answer is checked](#the-live-call). |

The live test skips if the LiveKit credentials are missing, and fails with a clear message if another setting is missing or `SMS_TEST_PHONE` is the caller's own number.

## Environments

There are two: **nonprod** (the default) and **prod**. A run's settings come from two places:

| Where | What |
|---|---|
| `Assistants/<name>/settings.json` (committed) | The product page (`APP_BASE_URL`, `ORG_SLUG`, `PRODUCT_SLUG`), agent name, test caller and serials of each assistant, per environment. See [Assistants](#assistants). |
| `.env` locally, repository secrets in CI | `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`, `SMS_TEST_PHONE` and `OPENAI_API_KEY`. This repository is public, so these never go in the JSON. The call itself joins through the product page and needs no LiveKit key; the keys are for reading the agent's logs. |

Nonprod setting names have no prefix; prod's start with `PROD_` in `.env`:

```bash
LIVEKIT_URL=wss://…           # nonprod
PROD_LIVEKIT_URL=wss://…       # prod
OPENAI_API_KEY=…               # nonprod OpenAI judge (only for ANSWER_CHECK=keywords+llm)
PROD_OPENAI_API_KEY=…           # prod OpenAI judge
```

- **Pick the environment:** `QA_ENV=prod python main.py` locally. In CI, use the **environment** list under Actions → **qa** → **Run workflow**.
- **Override for one run:** set the unprefixed name, for example `AGENT_NAME=… python main.py agent-call`.

A prod run only ever reads `PROD_` settings and the assistant's `prod` block, so anything blank stays missing. It never falls back to nonprod's value. `KB_SEED` and `KB_MODEL` apply to both.

> [!WARNING]
> A live call is real in both environments. On prod it texts `PROD_SMS_TEST_PHONE`, creates a callback task, and writes a call log in prod's systems.

## Assistants

Each assistant is a folder in [Assistants/](Assistants/) with two files. All the code is shared, in [Utilities/](Utilities/).

| File | What it holds |
|---|---|
| `settings.json` | The models, and per environment the agent name, product page, test caller and one serial per model |
| `smoke.yaml` | The question, the expected steps (LLM judge), the keywords and the image |

```json
{
  "models": { "FHRC28": "fixed", "VHRS28": "variable", "…": "…" },
  "random_models": ["FHRC28", "FHRC36"],
  "nonprod": { "AGENT_NAME": "thinknetic-agents-nonprod", "PRODUCT_SLUG": "chip-spreader", "SERIAL_FHRC28": "K7174", "…": "…" }
}
```

- **`models`:** each model, with the word that names it when the agent lists several products ("Option 1, Variable Hopper…"). Use `""` if there is none.
- **`random_models`:** the models a run picks from. Leave it out to use them all. `KB_MODEL` can still pin any model.
- **Pick the assistant:** the **assistant** list under Actions → **qa** → **Run workflow**, or `QA_ASSISTANT=Etnyre python main.py` locally. Without one, as on a PR, push or scheduled run, it is `DEFAULT_ASSISTANT` in [settings.py](Utilities/settings.py).
- **Run on prod:** add a `"prod"` block. Etnyre has none yet, so a prod run stops at `python main.py check-env`.

**To add an assistant** that also works through a product page and a serial number:

1. Copy `Assistants/Etnyre/` to `Assistants/<Name>/` and edit `settings.json` and `smoke.yaml`. Its `tests/` folder is optional: keep only checks of that assistant's own data.
2. Add `<Name>` to the `assistant` list in [smoke.yml](.github/workflows/smoke.yml). GitHub can't fill that list from a folder, so `python main.py setup-checks` fails if the two differ.
3. Run `python main.py setup-checks`. It checks every assistant's files without a call.

Every assistant goes through the same seventeen checkpoints. One without a serial, text or callback would need a code change.

## The live call

For Etnyre, each run picks one of the two fixed-hopper models, FHRC28 or FHRC36, at random, and starts the call with that model's serial from [settings.json](Assistants/Etnyre/settings.json). Whichever model it is, the caller asks the same question from [smoke.yaml](Assistants/Etnyre/smoke.yaml), and the answer is checked as `ANSWER_CHECK` says (below). The caller then asks to see the one image named in that file, the same on every call. Every call follows the same seventeen steps, and each one is a timed checkpoint in the report:

| # | Checkpoint | What happens |
|---|---|---|
| 1 | `call_started` | The test gets a session from the product page's backend, as a visitor does, and joins its fresh room. The backend dispatches the agent. The agent must join within 15 s. |
| 2 | `greeted` | The agent greets the caller. Serial look-up, read-back and the agent's "last time…" recap are all handled. |
| 3 | `question_asked` | The test caller asks the question from `smoke.yaml`. |
| 4 | `answer_received` | The agent answers. It gives one step per turn, so the caller declines the offer to text the steps, declines the offer to put them on screen, asks for the complete procedure including cautions, and says "done, what's next?" after each step. Collection stops when every keyword has been said, or at the turn limit. "Let me check" holding turns are ignored. |
| 5 | `answer_valid` | The combined answer says every keyword. With `keywords+llm`, OpenAI must also judge that it accurately covers every ordered step from `expected_steps`; equivalent wording is accepted. Both must pass. |
| 6 | `image_triggered` | While the agent explains the steps, two things must happen, or the check fails (it is never skipped): its image tool searches its image store and pushes a picture to the caller's screen (`pushing_images` in its logs), and the test caller's screen receives it (the agent's `display_images` call). If the store has no picture for the topic, that is a failure, with the searches from the logs as the reason. |
| 7 | `image_requested` | The caller asks for the image in the assistant's smoke.yaml by its description, e.g. *Can you share a picture of the "Operator control panel or console"?*, and says yes if the agent asks to confirm. Two things must happen, or the check fails: **the image tool call** - within 40 s the `share_images` tool runs (`image_requested query=…`) and settles as shared (`image_request_settled status=shared`, or `discarded` when that picture was just shared), with the requested image as the one it shared (`image_outcome_noted … description=…`, matched on the description); and **the image received** - the test caller's screen gets that image (matched on its description). Another image, `not_found`, `failed`, no tool call, or no image on the screen fails, with the reason. |
| 8 | `text_asked` | The caller asks for the same steps by text. The agent offers the caller's own number; the caller refuses it, gives `SMS_TEST_PHONE` (a different number) and confirms the read-back. The agent must answer the request. |
| 9 | `text_triggered` | Checked from the agent's own logs (`lk agent logs`, followed for the whole call) **before the call moves on to thanks and the rating**. They must show the agent sent a text (`sending_text to=… message='…'`) to the `SMS_TEST_PHONE` number, not to the caller's. A refused delivery (for example a landline) never fails this. |
| 10 | `callback_asked` | The caller asks for a call back. The caller gives their own number (not the text number) as the callback number, and confirms it if asked. The agent must answer the request. |
| 11 | `callback_task_created` | Checked from the agent's own logs **before the call moves on to thanks and the rating**. They must show the `request_callback` tool call (`api_call_requested tool=request_callback args={'phone_number': …, 'reason': …}`) for the caller's own number, and an accepted (2xx) reply from the task service (`api_responded …/tasks status=201`). What the agent says is not enough; a refused or missing task fails this. |
| 12 | `thanks_sent` | The caller says thank you. This happens even if validation failed, so the report has the whole call. |
| 13 | `feedback_asked` | The agent must ask for a rating. |
| 14 | `feedback_answered` | The caller answers with a random integer from 1 to 10, which is logged. |
| 15 | `call_closed` | The agent must end the call within 30 s. The test always hangs up at the end, so no room is left open. |
| 16 | `text_valid` | After the call, the texted steps get the same check as the spoken answer. |
| 17 | `call_log_complete` | After the call, checked from the agent's logs: the call record was written (transcript analysed, summary and notes extracted) and accepted (2xx) by the webhook. |

**Call length.** The call itself, from joining the room to hang-up, should take under **4:59**; the checks that run after it (text, call log) can take longer. `call_closed` shows how long each call took, and a call over 4:59 gets a note in the report. It is never cut short and never fails for this. Only a call that is genuinely stuck is stopped, after 8 minutes.

A failed call is retried once in a fresh room. The report shows that a retry happened and includes both transcripts.

**How the answer is checked.** `ANSWER_CHECK` picks it: an env var or `.env` line locally, the **answer_check** dropdown in CI.

| `ANSWER_CHECK` | What runs | Needs `OPENAI_API_KEY` |
|---|---|---|
| `keywords` | Every keyword in `smoke.yaml` must be said, in any order. | no |
| `keywords+llm` | The keyword check, and OpenAI `gpt-4o-mini` judges the answer against the question and ordered `expected_steps`. Both must pass. | yes; `python main.py check-env` fails without it |
| unset (the default; a PR, push or scheduled run) | `keywords` | no |

The judge accepts equivalent wording and fails omitted, out-of-order, contradicted or materially misstated steps. An API error fails the judge's check. The report shows each keyword and where it was said, and the judge's verdict and explanation when it ran. Offline tests mock the OpenAI API and make no network calls.

## The question, answer rubric, keywords and serials

[smoke.yaml](Assistants/Etnyre/smoke.yaml) holds the question, ordered expected answer steps, keywords and image:

```yaml
question: I've finished my walk-around checks. Can you take me through starting the engine from the operator control panel, in the right order?

expected_steps:     # keywords+llm only: all must be accurately explained, in this order
  - Put the Park/Drive switch in PARK.
  - Put the joystick in neutral.
  - Set the Throttle Run/Idle switch to IDLE.

keywords:           # every one must be said; also when the caller stops collecting
  - park
  - term: neutral
    synonyms: [centered, center position]
  - idle

image: Operator control panel or console   # the one picture every call asks to see
```

The serials, one per model, are the `SERIAL_<model>` settings in [settings.json](Assistants/Etnyre/settings.json):

| Model | Serial | Machine |
|---|---|---|
| FHRC28 | K7174 | RC28, fixed hopper |
| FHRC36 | K6758 | RC36, fixed hopper |
| VHRS28 | K7170 | RC28, variable hopper |
| VHRS36 | K6757 | RC36, variable hopper |

The question and the picture go together. The start-up switches are on the operator control panel, so while the agent explains the steps its image tool should find and show the "Operator control panel or console" picture (`image_triggered`), and the caller then asks for the same picture by name (`image_requested`). The start-up order is in all four models' manuals, with the same first three steps: Park/Drive switch in PARK, joystick in neutral, Throttle Run/Idle switch in IDLE. So the same question and keywords work whichever serial is used. Each model resolves to its own product and image store. The picture is confirmed in FHRC28's and FHRC36's (both shared it on 2026-11-13); VHRS28's and VHRS36's are not confirmed yet. A keyword can list synonyms (`- term: neutral` with `synonyms: [center position]`); any one of them counts. Quote a keyword that YAML would read as true or false: `'on'`, `'off'`.

Every run checks both files first. It fails before the call, naming every problem, if:

- a model has no serial
- two models share a serial
- the question is empty
- there is no ordered expected answer step
- there is no keyword, or a keyword is listed twice
- the image is missing or empty

## Read the report

`report/index.html` opens in any browser and works on a phone.

- **Banner.** PASS or FAIL for the whole run, with:
  - run time (IST), duration, branch and commit
  - the machine model and serial used
  - on failure, **Reference for what failed**: the LiveKit room ID (`RM_…`) and room name of every failed call. Search for these in LiveKit Cloud or the agent logs.
- **What was checked.** The phone-call check. The setup checks are not in this report.
- **The phone-call check.**
  - The question and ordered expected answer steps.
  - For each attempt: **Call reference** (LiveKit room ID, room name, start time, agent participant), then **Question asked** (exactly as said on the call) and **Answer received** (the agent's answer turns, in order).
  - The seventeen checkpoints in plain English, each with its result and timing.
  - **The answer.** Each keyword and where it was said; with `keywords+llm`, also the expected steps and the judge's verdict, model and explanation. For the spoken answer and the texted steps.
  - **The call, as it happened.** The full transcript as chat bubbles with timestamps, including the random rating.
- **Technical details.** A link to the raw call data and the exact command to re-run the same call.

## Branches

```
feature branch (e.g. develop-phase1_basic) --PR--> develop --PR--> master
```

- **Feature branches.** Work happens on a feature branch, and every feature branch merges into `develop` by pull request. The PR runs the smoke test, so a branch is tested before it merges.
- **`develop`** is the branch every test runs on. Each push to it, a merged PR included, runs the smoke test, and so does the daily schedule. Its call runs publish their report to GitHub Pages, and so do those on `develop-phase1_basic`.
- **`master`** only receives `develop`, by pull request, when a release is ready.

To test a feature branch without opening a PR, run the workflow by hand and pick the branch under **Use workflow from**.

## CI

[.github/workflows/smoke.yml](.github/workflows/smoke.yml) (the **qa** workflow in the Actions tab) runs one suite per run:

| Trigger | Environment | Suite |
|---|---|---|
| Every pull request into `develop`, and every push to its branch (each makes a real call) | nonprod | `smoke`, always |
| Every push to `develop` (a merged PR included) | nonprod | `smoke`, always |
| Monday to Friday at 06:00 IST (scheduled), on `develop` | nonprod | `smoke`, always |
| Manual: Actions → **qa** → **Run workflow**, on the branch you pick | the one you pick from the **environment** list (NONPROD, PROD), and the assistant from the **assistant** list | the one you pick from the **suite** list |

| Suite | What it runs |
|---|---|
| `smoke` | Setup checks, then the live call. A failed setup check stops it before the call. |
| `setup-checks` | Setup checks only (offline). |
| `agent-call` | The live call only. |

A manual run can also set the seed or the model. GitHub only runs scheduled workflows from the default branch, so the daily run needs `develop` to be the default branch. Before the live call, `python main.py check-env` fails the run if a setting the call needs is missing. Runs on the same environment wait for each other; different environments can run at the same time.

- It starts from a clean slate: no restored caches and old reports removed.
- Every stage in the chosen suite must pass. Stages outside it show as "not in suite".
- Every run that makes a live call (`smoke`, `agent-call`) builds the report, pass or fail:
  - **GitHub Pages** holds the latest call run on `develop` or `develop-phase1_basic`, from whichever environment and branch ran last; the report names the environment. The link is in the publish job's summary. Runs on a PR or another branch, and `setup-checks` runs, never replace it. The publishing branches are listed in the workflow's "Plan the suite" step.
  - **The `<environment>-<suite>-report-<n>` artifact** keeps every run.
  - **The QA summary** of every call run, a PR's included, has an **Open the report** link that opens that run's report in the browser (GitHub sign-in needed).
- The setup checks are not in any report; see their step's log. The call and worker logs (`report-internal/`) are kept as the separate `<environment>-internal-logs-<n>` artifact and never published to Pages.
- One-time setup:
  - The settings, as repository secrets: see [Settings in CI](#settings-in-ci).
  - Settings → Pages → Source = **GitHub Actions**.
  - Settings → General → Default branch = `develop`, for the daily run.
  - Settings → Environments → `github-pages` → Deployment branches: every publishing branch must be listed. `develop-phase1_basic` is; add `develop` (needs a repo admin), or its runs fail at the publish job.

### Settings in CI

CI reads the settings below from repository secrets (Settings → Secrets and variables → Actions). It writes no `.env` and never prints a secret. If one is missing, `python main.py check-env` fails the run before the call and names it.

| Setting | Nonprod | Prod |
|---|---|---|
| LiveKit project | `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | `PROD_LIVEKIT_URL`, `PROD_LIVEKIT_API_KEY`, `PROD_LIVEKIT_API_SECRET` |
| Number that receives the test text | `SMS_TEST_PHONE` | `PROD_SMS_TEST_PHONE` |
| OpenAI judge | `OPENAI_API_KEY` | `PROD_OPENAI_API_KEY` |

The repository already has all of nonprod's secrets. Prod's are not set yet. Everything else comes from [settings.json](Assistants/Etnyre/settings.json); repository variables are not read.

## Layout

```
pyproject.toml, uv.lock               the Python project and its pinned dependencies
main.py                               every entry point: python main.py [command], smoke by default
conftest.py                           loads the settings before any test; the caller fixture
Utilities/                            shared by every assistant
  call_flow.py                        the seventeen-checkpoint live call
  livekit.py                          the product page's session, LiveKit room, turn reading
  dialogue.py                         what the agent and caller say, and which reply goes with which turn
  config.py                           loads the assistant's inputs and picks the model and serial
  settings.py                         QA_ENV, assistant selection, .env/CI settings; python main.py check-env
  tools.py                            the agent's own logs (lk agent logs): texts, callback task, images, call log
  answer_check.py                     the answer: the keyword check, and the OpenAI judge
  html_report.py                      report/index.html, the live call only; python main.py report
  helpers.py                          shared helpers: phone numbers, waiting, text and time
  tests/agent_call/test_kb_call.py    the live call, for whichever assistant is picked (python main.py agent-call)
  tests/setup_checks/                 test_inputs (before a call), test_call (during), test_results (after); python main.py setup-checks
Assistants/Etnyre/                    everything that is Etnyre's own
  settings.json                       its models, agent, product page, test caller and serials
  smoke.yaml                          its question, expected steps, keywords and image
  tests/                              offline checks of its own data (python main.py setup-checks)
```
