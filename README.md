# thinknetic-livekit-agent-QA-automation

LiveKit Cloud simulations (`lk agent simulate`) for the Thinknetic Etnyre Chip Spreader support
assistant. A simulated caller (an LLM) makes the old smoke call (greeting, engine start-up steps,
picture, text, callback, rating) in one short call, and LiveKit's LLM judge grades the call
against what the agent should have done.

## Run it

```bash
./main_startfile_simulator
```

That one command does the whole run:
1. Installs the LiveKit CLI with Homebrew if it's missing.
2. Reads `.env`.
3. Picks one of the four Chip Spreader variants at random, never the one the previous run used.
4. Makes that variant's smoke call and prints the result as it goes.
5. Prints what happened in the call, line by line: every agent and caller turn, tool call and
   tool result, with its time (IST), then the verdict and the judge's reason.
6. Writes the HTML report to `report.html` in the repo root.

It exits non-zero if the call fails.

| Command | What it does |
|---|---|
| `./main_startfile_simulator` | One variant at random, never the last one run: the usual run |
| `./main_startfile_simulator fhrc28` | One variant by name: `fhrc28`, `fhrc36`, `vhrs28` or `vhrs36` |
| `./main_startfile_simulator SR_xxxx` | Rebuild the report for an earlier run |
| `ENVIRONMENT=prod ./main_startfile_simulator` | Any of the above against prod (the default is nonprod) |
| `open report.html` | Open the latest run's report |

## First-time setup

1. `cp .env.example .env`, then fill in `LIVEKIT_URL`, `LIVEKIT_API_KEY` and
   `LIVEKIT_API_SECRET`. They're in the LiveKit Cloud project settings, under Keys.
2. Set the two phone numbers, in E.164 form (`+1...`):
   - `TEST_CALLER_PHONE`: the simulated caller's own number. The callback request goes here.
   - `SMS_TEST_PHONE`: where the agent texts the steps. It must differ from `TEST_CALLER_PHONE`.
3. Set the Etnyre organisation the call is made for: `ORGANIZATION_ID` and `ORGANIZATION_SLUG`
   (nonprod: `11111111-1111-1111-1111-111111111111` and `e`).
4. Choose the agent to test:
   - **Local agent code:** set `AGENT_DIR=../thinknetic-livekit-agents`. The CLI starts that repo's
     `src/main.py` as a worker for the run and stops it afterwards. The repo needs its own `.venv`.
   - **Deployed agent:** leave `AGENT_DIR` empty and set `AGENT_NAME`, for example
     `thinknetic-agents-nonprod`.
5. For prod runs, fill in the same settings with a `PROD_` prefix: `PROD_LIVEKIT_URL`,
   `PROD_AGENT_NAME`, `PROD_ORGANIZATION_ID` and so on. The settings without a prefix are
   nonprod's. A prod run uses only the `PROD_` values: if one is missing, it stops rather than
   fall back to the nonprod value. Prod always tests the deployed agent (`AGENT_DIR` is ignored).

The agent must read the call details from the scenario's `userdata`
(`ctx.simulation_context().userdata()`). A simulated call has no room metadata, so an agent
without that change rejects the call with "Room metadata is empty".

Needs: Homebrew, and Python 3.9 or later (the report uses the standard library only).

## Scenarios

`Assistants/etnyre/scenarios/` holds one file per variant, and each file holds one call.

| File | Variant | Serial | Hopper |
|---|---|---|---|
| `fhrc28.yaml` | FHRC28 | K7174 | Fixed |
| `fhrc36.yaml` | FHRC36 | K6758 | Fixed |
| `vhrs28.yaml` | VHRS28 | K7170 | Variable |
| `vhrs36.yaml` | VHRS36 | K6757 | Variable |

Every call follows the same flow, and the judge checks each step:
1. The agent greets the caller and finds the chip spreader.
2. The caller asks how to start the engine from the operator control panel. The agent gives the
   steps one at a time, and they must cover PARK, neutral and IDLE.
3. The caller asks for the "Operator control panel or console" picture, and the agent shares it.
4. The caller asks for the steps by text. The agent texts them to `SMS_TEST_PHONE`, not to the
   caller's own number.
5. The caller asks for a callback. The agent creates one for the caller's own number,
   `TEST_CALLER_PHONE`.
6. The caller says they're all set. The agent asks for a 1-10 rating (optional) and ends the call.

Steps 2 to 5 pass only if the tool behind each one worked (`product_search`, `share_images`,
`send_text`, `request_callback`). A tool error, or a result such as "the picture couldn't be
shown", fails the call even if the agent apologises well, unless a later try of that tool works.

The caller is Dale Carter from Testing_Livekit_Automation. The phone numbers and the Etnyre
organisation aren't in the scenario files: they hold `${TEST_CALLER_PHONE}`, `${SMS_TEST_PHONE}`,
`${ORGANIZATION_ID}` and `${ORGANIZATION_SLUG}`, and `./main_startfile_simulator` fills them in
for the chosen environment before each run. The copy it ran, headed by the environment's name,
is kept as `ReportGenerator/results/<run-id>.yaml`. The call sets
`force_disable_transfer`, so the agent can't transfer the call to a real person.

**Side effects:** every run sends 1 real SMS to `SMS_TEST_PHONE` and creates 1 real callback task.

Keep the `id:` lines in the files: they tie a scenario's runs together over time. When you add a
scenario, the CLI writes its id into the file on the first run.

## Results

`report.html` in the repo root is always the latest run's report. Every run replaces it, even
one that fails or never starts; then it says why and shows the console output.
Everything else goes to `ReportGenerator/results/`. Both are git-ignored. That folder keeps the
files of the last 3 runs; after each run, older ones are deleted. Each run writes four files
there:
- `<run-id>.html`: the report, kept for every run.
- `<run-id>.json`: the run as `lk agent simulate export` gives it.
- `<run-id>.log`: the console output.
- `<run-id>.yaml`: the scenario file as run, with the phone numbers filled in.

The report shows:
- A PASS/FAIL banner for the call, with a link to the run in LiveKit Cloud.
- The judge's verdict and reason, and the agent's error when the call failed.
- The call's room ID.
- The environment (nonprod or prod) and LiveKit's summary of the run.
- The call's tool calls, the conversation and the agent log.

The report, and the console at the end of each run, give a direct link to the run in LiveKit
Cloud. Runs are on the project's **Simulations** page, not under Sessions: LiveKit leaves
simulation rooms out of the Sessions list. On the run, open the **Simulated scenarios** tab,
then the call. **Agent insights** there has the transcript, traces and logs
(project admins only; it needs Agent observability on). `lk agent simulate list` and
`lk agent simulate view <run-id>` show runs from the terminal.

The agent's start-call and end-of-call webhooks still fire for simulated calls: their URLs are
set in the agent's `settings.yaml`. Each test call therefore shows up in the Thinknetic call
log, under a room name starting with `sim-SRJ_`.

## CI

To run it by hand: in GitHub Actions, open **Agent simulations**, click **Run workflow** and pick
`nonprod` or `prod` in the **Environment** dropdown. The run's name and its report artifact
(`simulation-report-<environment>-<run>`) say which environment it tested, and only one run per
environment goes at a time. The workflow (`.github/workflows/agent-simulations.yml`) also runs, on
nonprod, for pull requests that change the scenarios, `main_startfile_simulator`,
`ReportGenerator/` or the workflow itself.

GitHub shows the **Run workflow** button only once the workflow file is on `master`, the default
branch. Before then, once the workflow has run from a pull request, start it on a branch with
the GitHub CLI: `gh workflow run agent-simulations.yml --ref <branch> -f environment=nonprod`.

Its settings are the repository's secrets and variables, with the same names as in `.env`:

| | nonprod | prod |
|---|---|---|
| Secrets | `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`, `SMS_TEST_PHONE` | the same with `PROD_` |
| Variables | `AGENT_NAME`, `TEST_CALLER_PHONE`, `ORGANIZATION_ID`, `ORGANIZATION_SLUG` | the same with `PROD_` |

The dropdown picks the set, and the run gets it without the prefix. CI tests the deployed agent,
so the `userdata` change has to be deployed first.

## From a Windows PC

**On GitHub: nothing to install but a browser.** Click **Run workflow** as described under CI and
download the report from the run's **Artifacts**. Or, from PowerShell with the GitHub CLI:

```powershell
winget install GitHub.cli
gh auth login
gh workflow run agent-simulations.yml --repo Assigncorp/thinknetic-livekit-agent-QA-automation --ref <branch> -f environment=nonprod
gh run watch --repo Assigncorp/thinknetic-livekit-agent-QA-automation
gh run download --repo Assigncorp/thinknetic-livekit-agent-QA-automation
```

**On the PC itself: in WSL (Ubuntu inside Windows).** `main_startfile_simulator` is a bash script,
so it won't run in PowerShell or cmd. Git Bash isn't enough either: `python3` has a different
name on Windows, a virtual environment's programs are in `.venv\Scripts` instead of `.venv/bin`,
and Windows line endings break the script.

```bash
# Once, in PowerShell as administrator, then restart Windows:
wsl --install

# In the Ubuntu window:
sudo apt update && sudo apt install -y git python3
curl -sSL https://get.livekit.io/cli | bash
git clone https://github.com/Assigncorp/thinknetic-livekit-agent-QA-automation.git
cd thinknetic-livekit-agent-QA-automation
git checkout develop_phase1_basic_simulated   # until this code is on master
cp .env.example .env                          # then fill it in, as in First-time setup
./main_startfile_simulator                    # ENVIRONMENT=prod ./main_startfile_simulator for prod
explorer.exe report.html                      # opens the report in the Windows browser
```

- Clone into the Ubuntu home folder, not under `/mnt/c/`: that keeps the script's line endings
  as they are, and it runs faster.
- Install the LiveKit CLI with the `curl` line before the first run. The script's own fallback
  installs it with Homebrew, which isn't there.
- To test local agent code (`AGENT_DIR`), clone the agent repo inside WSL too and create its
  `.venv` there.

## Limits

- The caller and the judge are both LLMs. The caller can stray from the script, and the judge
  grades the transcript with no exact keyword match.
- Some outcomes can't be seen in the transcript: whether the picture appeared on screen, whether
  the SMS arrived, the callback task, and the call log. The judge sees only that the tool was
  called and what it returned.
- Text mode only: no speech, timing or interruptions.
