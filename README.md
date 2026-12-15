# Thinknetic LiveKit agent: smoke test

This is the standard smoke test for the deployed Etnyre ChipSpreader support agent. It runs against one environment at a time: nonprod by default, or prod (see [Environments](#environments)). Every run executes two stages in order:

1. **Unit checks** (offline):
   - [test_data/smoke.yaml](test_data/smoke.yaml), the call's fixed inputs, is valid
   - the keyword check
   - reading the agent's logs
2. **LiveKit KB-steps call** ([test_kb_call.py](tests/live/test_kb_call.py)). One live call to the deployed agent over the LiveKit SDK asks one fixed question, the same on every run. The answer passes when it contains every expected keyword. The caller then asks for the same steps to be texted to a different number (`SMS_TEST_PHONE`), and the text the agent sent is read from the agent's own logs and checked for the same keywords.

A failure in stage 1 stops the run before the live call. The HTML report is built every time, pass or fail.

The product-page UI test (Playwright) is no longer here. It now lives in its own repo.

## Run it

> [!IMPORTANT]
> **After every `git pull`, run the smoke test with a clean uv cache:**
>
> ```bash
> git pull
> uv cache clean && make smoke
> ```
>
> `uv cache clean` drops any stale cached packages so `make smoke` installs exactly what the pulled code expects.

First-time setup:

```bash
brew install livekit-cli    # the `lk` CLI, to read the agent's logs (CI installs it too)
cp .env.example .env        # fill in the nonprod section: LIVEKIT_URL, LIVEKIT_API_KEY,
                            # LIVEKIT_API_SECRET, SMS_TEST_PHONE
make smoke                  # clean, install, check-env, unit, kb, report - the same steps as CI
open report/index.html
```

| Command | What it does |
|---|---|
| `QA_ENV=prod make smoke` | The same run against prod. Works with every command below. |
| `make check-env` | Shows the environment's settings and where each one comes from (secrets are shown as "set"). Fails if one the live call needs is missing. |
| `make test` | The same sequence without the clean and install steps. |
| `make unit` | Unit checks only. Results go to the internal report, `report-internal/index.html`. |
| `make kb` | Live call only. |
| `make report` | Builds `report/index.html` from whatever has run. |
| `KB_SEED=123456789 make kb` | Repeats a run's exact model (and so serial). The seed is printed and shown in the report. |
| `KB_MODEL=FHRC28 make kb` | Pins the model, and so its serial. Any of the four models works here, but each has its own image store, and the image in [test_data/smoke.yaml](test_data/smoke.yaml) is confirmed only in FHRC28's and FHRC36's, so a VHRS model's image check can fail. |

The live test skips if the LiveKit credentials are missing, and fails with a clear message if another setting is missing or `SMS_TEST_PHONE` is the caller's own number.

## Environments

There are two: **nonprod** (the default) and **prod**. A run's settings come from two places:

| Where | What |
|---|---|
| [test_data/assistants.json](test_data/assistants.json) (committed) | The agent name, product IDs, test caller and serials of each assistant, per environment. See [Assistants](#assistants). |
| `.env` on a laptop, repository secrets in CI | `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` and `SMS_TEST_PHONE`. This repository is public, so these never go in the JSON. |

The `.env` and secret names are the same. Nonprod's have no prefix; prod's start with `PROD_`:

```bash
LIVEKIT_URL=wss://…           # nonprod
PROD_LIVEKIT_URL=wss://…      # prod
```

- **Pick the environment:** `QA_ENV=prod make smoke` locally. In CI, use the **environment** list under Actions → **qa** → **Run workflow**.
- **Override for one run:** set the unprefixed name, for example `AGENT_NAME=… make kb`.

A prod run only ever reads `PROD_` settings and the assistant's `prod` block, so anything blank stays missing. It never falls back to nonprod's value. `KB_SEED` and `KB_MODEL` apply to both.

> [!WARNING]
> A live call is real in both environments. On prod it texts `PROD_SMS_TEST_PHONE`, creates a callback task, and writes a call log in prod's systems.

## Assistants

[test_data/assistants.json](test_data/assistants.json) has one entry per assistant, with a block for each environment it can be tested in:

```json
{
  "enterprises-product-support-assistant": {
    "nonprod": { "AGENT_NAME": "thinknetic-agents-nonprod", "PRODUCT_NAME": "Chip Spreader", "…": "…" }
  }
}
```

- **Pick the assistant:** the **assistant** list under Actions → **qa** → **Run workflow**, or `QA_ASSISTANT=<entry> make smoke` locally. Without one, as on a PR, push or scheduled run, the first entry is used.
- **Change a value:** edit the JSON and commit it. An assistant setting left in `.env` is ignored.
- **Add an assistant:** add its entry to the JSON, and its name to the `assistant` list in [smoke.yml](.github/workflows/smoke.yml). GitHub can't fill that list from a file, so `make unit` fails if the two differ.
- **Run on prod:** add a `"prod"` block to the entry. There is none yet, so a prod run stops at `make check-env`.

Every assistant is asked the same question, from [test_data/smoke.yaml](test_data/smoke.yaml), and needs a serial for each of the four models. An assistant for a different product would need its own question, keywords, image and models, which the suite doesn't support yet.

## The live call

Each run picks one of the two fixed-hopper models, FHRC28 or FHRC36, at random, and starts the call with that model's serial from [test_data/assistants.json](test_data/assistants.json). Whichever model it is, the caller asks the same question from [test_data/smoke.yaml](test_data/smoke.yaml), and the answer is checked for that file's keywords. The caller then asks to see the one image named in that file, the same on every call. Every call follows the same seventeen steps, and each one is a timed checkpoint in the report:

| # | Checkpoint | What happens |
|---|---|---|
| 1 | `call_started` | The test joins a fresh room and the agent is dispatched into it. The agent must join within 15 s. |
| 2 | `greeted` | The agent greets the caller. Serial look-up, read-back and the agent's "last time…" recap are all handled. |
| 3 | `question_asked` | The test caller asks the question from `test_data/smoke.yaml`. |
| 4 | `answer_received` | The agent answers. It gives one step per turn, so the caller declines the offer to text the steps, declines the offer to put them on screen, asks for the complete procedure including cautions, and says "done, what's next?" after each step. Collecting stops when every keyword has been said, or at the turn limit. "Let me check" holding turns are ignored. |
| 5 | `answer_valid` | The combined answer must contain every keyword (rules below). |
| 6 | `image_triggered` | While the agent explains the steps, two things must happen, or the check fails (it is never skipped): its image tool searches its image store and pushes a picture to the caller's screen (`pushing_images` in its logs), and the test caller's screen receives it (the agent's `display_images` call). If the store has no picture for the topic, that is a failure, with the searches from the logs as the reason. |
| 7 | `image_requested` | The caller asks for the image in test_data/smoke.yaml by its description, e.g. *Can you share a picture of the "Operator control panel or console"?*, and says yes if the agent asks to confirm. Two things must happen, or the check fails: **the image tool call** - within 40 s the `share_images` tool runs (`image_requested query=…`) and settles as shared (`image_request_settled status=shared`, or `discarded` when that picture was just shared), with the requested image as the one it shared (`image_outcome_noted … description=…`, matched on the description); and **the image received** - the test caller's screen gets that image (matched on its description). Another image, `not_found`, `failed`, no tool call, or no image on the screen fails, with the reason. |
| 8 | `text_asked` | The caller asks for the same steps by text. The agent offers the caller's own number; the caller refuses it, gives `SMS_TEST_PHONE` (a different number) and confirms the read-back. The agent must answer the request. |
| 9 | `text_triggered` | Checked from the agent's own logs (`lk agent logs`, followed for the whole call) **before the call moves on to thanks and the rating**. They must show the agent sent a text (`sending_text to=… message='…'`) to the `SMS_TEST_PHONE` number, not to the caller's. A refused delivery (for example a landline) never fails this. |
| 10 | `callback_asked` | The caller asks for a call back. The caller gives their own number (not the text number) as the callback number, and confirms it if asked. The agent must answer the request. |
| 11 | `callback_task_created` | Checked from the agent's own logs **before the call moves on to thanks and the rating**. They must show the `request_callback` tool call (`api_call_requested tool=request_callback args={'phone_number': …, 'reason': …}`) for the caller's own number, and an accepted (2xx) reply from the task service (`api_responded …/tasks status=201`). What the agent says is not enough; a refused or missing task fails this. |
| 12 | `thanks_sent` | The caller says thank you. This happens even if validation failed, so the report has the whole call. |
| 13 | `feedback_asked` | The agent must ask for a rating. |
| 14 | `feedback_answered` | The caller answers with a random integer from 1 to 10, which is logged. |
| 15 | `call_closed` | The agent must end the call within 30 s. The test always hangs up at the end, so no room is left open. |
| 16 | `text_valid` | After the call, the text the agent sent must contain every keyword too, like the spoken answer. |
| 17 | `call_log_complete` | After the call, checked from the agent's logs: the call record was written (transcript analysed, summary and notes extracted) and accepted (2xx) by the webhook. |

**Call length.** The call itself, from joining the room to hang-up, should take under **4:59**; the checks that run after it (text, call log) can take longer. `call_closed` shows how long each call took, and a call over 4:59 gets a note in the report. It is never cut short and never fails for this. Only a call that is genuinely stuck is stopped, after 8 minutes.

A failed call is retried once in a fresh room. The report shows that a retry happened and includes both transcripts.

**How the answer is checked.** The check is deterministic keyword matching, with no LLM judge ([keyword_validator.py](src/livekit_qa/keyword_validator.py)).
- **What passes.** The answer passes when every keyword in `test_data/smoke.yaml` (or one of its listed synonyms) is said somewhere in it. Order and the wording around the keywords don't matter, and nothing else is judged. A keyword matches whole words only, so "park" is not found in "parking".
- **Normalisation.** Both sides are normalised first: case, punctuation, curly quotes, spoken numbers ("forty to sixty" = "40–60"), units ("P S I" = PSI, "feet per minute" = FPM) and plurals.
- **What fails.** Any keyword that is never said. The report names each one.
- **The text.** The texted steps are checked for the same keywords, the same way.

## The question, keywords and serials

[test_data/smoke.yaml](test_data/smoke.yaml) holds what the call asks and expects. Edit it to change any of these; no code change is needed:

```yaml
question: I've finished my walk-around checks. Can you take me through starting the engine from the operator control panel, in the right order?

keywords:           # every one must be said, in any order
  - park
  - term: neutral
    synonyms: [centered, center position]
  - idle

image: Operator control panel or console   # the one picture every call asks to see
```

The serials, one per model, are the `SERIAL_<model>` settings in [test_data/assistants.json](test_data/assistants.json):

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
- there is no keyword, or a keyword is listed twice
- the image is missing or empty

## Read the report

`report/index.html` opens in any browser and works on a phone.

- **Banner.** PASS or FAIL for the whole run, with:
  - run time (IST), duration, branch and commit
  - the machine model and serial used
  - on failure, **Reference for what failed**: the LiveKit room ID (`RM_…`) and room name of every failed call. Search for these in LiveKit Cloud or the agent logs.
- **What was checked.** The phone-call check. The unit checks are not in this report.
- **The phone-call check.**
  - The question and its expected keywords.
  - For each attempt: **Call reference** (LiveKit room ID, room name, start time, agent participant), then **Question asked** (exactly as said on the call) and **Answer received** (the agent's answer turns, in order).
  - The seventeen checkpoints in plain English, each with its result and timing.
  - **The answer: expected keywords.** For every keyword: the sentence the agent said it in, or "Not said". The texted steps get the same table.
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
| Every pull request into `develop` | nonprod | `smoke`, always |
| Every push to `develop` (a merged PR included) | nonprod | `smoke`, always |
| Monday to Friday at 06:00 IST (scheduled), on `develop` | nonprod | `smoke`, always |
| Manual: Actions → **qa** → **Run workflow**, on the branch you pick | the one you pick from the **environment** list (NONPROD, PROD), and the assistant from the **assistant** list | the one you pick from the **suite** list |

| Suite | What it runs |
|---|---|
| `smoke` | Unit checks, then the live call. A unit failure stops it before the call. |
| `unit` | Unit checks only (offline). |
| `live` | The live call only. |

A manual run can also set the seed or the model. GitHub only runs scheduled workflows from the default branch, so the daily run needs `develop` to be the default branch. Before the live call, `make check-env` fails the run if a setting the call needs is missing. Runs on the same environment wait for each other; different environments can run at the same time.

- It starts from a clean slate: no restored caches and old reports removed.
- Every stage in the chosen suite must pass. Stages outside it show as "not in suite".
- Every run that makes a live call (`smoke`, `live`) builds the report, pass or fail:
  - **GitHub Pages** holds the latest call run on `develop` or `develop-phase1_basic`, from whichever environment and branch ran last; the report names the environment. The link is in the publish job's summary. Runs on a PR or another branch, and `unit` runs, never replace it. The publishing branches are listed in the workflow's "Plan the suite" step.
  - **The `<environment>-<suite>-report-<n>` artifact** keeps every run.
  - **The QA summary** of every call run, a PR's included, has an **Open the report** link that opens that run's report in the browser (GitHub sign-in needed).
- The unit checks are not in that report. They go to `report-internal/index.html`, kept as the separate `<environment>-internal-unit-checks-<n>` artifact and never published to Pages.
- One-time setup:
  - The settings, as repository secrets: see [Settings in CI](#settings-in-ci).
  - Settings → Pages → Source = **GitHub Actions**.
  - Settings → General → Default branch = `develop`, for the daily run.
  - Settings → Environments → `github-pages` → Deployment branches: every publishing branch must be listed. `develop-phase1_basic` is; add `develop` (needs a repo admin), or its runs fail at the publish job.

### Settings in CI

CI reads four settings from the repository secrets with the same names as in `.env` (Settings → Secrets and variables → Actions). It writes no `.env` and never prints a secret. If one is missing, `make check-env` fails the run before the call and names it.

| Setting | Nonprod | Prod |
|---|---|---|
| LiveKit project | `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | `PROD_LIVEKIT_URL`, `PROD_LIVEKIT_API_KEY`, `PROD_LIVEKIT_API_SECRET` |
| Number that receives the test text | `SMS_TEST_PHONE` | `PROD_SMS_TEST_PHONE` |

The repository already has nonprod's four. Everything else comes from [test_data/assistants.json](test_data/assistants.json); repository variables are not read.

## Layout

```
pyproject.toml, uv.lock               the Python project and its pinned dependencies
src/livekit_qa/
  settings.py                         QA_ENV, QA_ASSISTANT, each setting's name and source, every path; make check-env
  smoke_inputs.py                     loads test_data/smoke.yaml and the serials; picks the model and so the serial (seeded)
  call_flow.py                        the seventeen-checkpoint live call
  dialogue.py                         what the agent and the caller say, and which reply goes with which turn
  livekit_client.py                   LiveKit room, agent dispatch token, turn reading
  agent_logs_client.py                the agent's own logs (lk agent logs): texts, callback task, images, call log
  keyword_validator.py                deterministic keyword check
  html_report.py                      report/index.html and report-internal/index.html; make report
  helpers.py                          shared helpers: phone numbers, waiting, text and time
test_data/assistants.json             each assistant's agent, product, test caller and serials
test_data/smoke.yaml                  the question, its keywords and the image
tests/conftest.py                     loads the settings; the product and caller fixtures
tests/unit/                           offline tests, one file per module (make unit)
tests/live/test_kb_call.py            the live call (make kb)
```
