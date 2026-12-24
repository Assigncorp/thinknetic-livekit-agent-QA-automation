#!/usr/bin/env python3
"""Build an HTML report for one LiveKit simulation run (standard library only).

    python3 ReportGenerator/report.py ReportGenerator/results/<run-id>.json
        [--console ReportGenerator/results/<run-id>.log] [--scenarios <file.yaml>]
        [--out ReportGenerator/results/<run-id>.html]

The JSON is what `lk agent simulate export <run-id>` prints. The console log is the
CLI's own output for the run: it holds the agent log lines LiveKit prints for a
failed scenario, which the export leaves out. ./main_startfile_simulator passes both.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import textwrap
from datetime import datetime, timedelta, timezone
from html import escape as e
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))
ANSI = re.compile(r"\x1b\[[0-9;]*m")
JOB_LINE = re.compile(r"^([✓✗]) .*\((SRJ_[A-Za-z0-9]+)\)\s*$")
CAUSE = re.compile(r"\b[A-Za-z_.]*(Error|Exception): .+")

CSS = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#1c2430;--muted:#5b6675;--line:#e3e7ec;--pass:#137a3e;--pass-bg:#e6f4ea;
--fail:#b42318;--fail-bg:#fdecea;--warn:#8a5a00;--warn-bg:#fff4dc;--accent:#2457c5;--agent:#eef2f7;--caller:#e7effd}
@media (prefers-color-scheme:dark){:root{--bg:#11151a;--card:#1a2028;--ink:#e6e9ee;--muted:#9aa5b4;--line:#2b333d;
--pass:#5fd08a;--pass-bg:#15301f;--fail:#ff8a7a;--fail-bg:#3a1c19;--warn:#f0c060;--warn-bg:#352a12;--accent:#8fb0ff;
--agent:#222a34;--caller:#1d2a44}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:16px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
main{max-width:1400px;margin:0 auto;padding:16px}
h1{font-size:1.5rem;margin:0}h2{font-size:1.2rem;margin:0 0 12px}h3{font-size:1rem;margin:16px 0 8px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px;margin:0 0 16px}
.banner{border-radius:12px;padding:20px;margin:0 0 16px;display:flex;gap:16px;align-items:flex-start;flex-wrap:wrap}
.banner.pass{background:var(--pass-bg);color:var(--pass)}.banner.fail{background:var(--fail-bg);color:var(--fail)}
.banner .big{font-size:2.6rem;font-weight:800;letter-spacing:.04em}.banner p{margin:4px 0 0;color:var(--ink)}
.pill{display:inline-block;border-radius:999px;padding:2px 10px;font-size:.8rem;font-weight:700;white-space:nowrap}
.pill.pass{background:var(--pass-bg);color:var(--pass)}.pill.fail{background:var(--fail-bg);color:var(--fail)}
.grow{flex:1;min-width:0}.muted{color:var(--muted);font-size:.9rem}
.verdict{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 12px;margin:10px 0 0;color:var(--ink)}
.verdict .why{margin:6px 0 0}.verdict .cause{color:var(--fail);margin:6px 0 0;font-family:ui-monospace,Menlo,monospace;font-size:.85rem;overflow-wrap:anywhere}
.table-wrap{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:.92rem}
th,td{text-align:left;vertical-align:top;padding:8px;border-top:1px solid var(--line)}th{color:var(--muted);font-weight:600}
.chat{display:flex;flex-direction:column;gap:8px}.bubble{max-width:85%;padding:8px 12px;border-radius:14px;overflow-wrap:anywhere}
.bubble.agent{background:var(--agent);align-self:flex-start;border-bottom-left-radius:4px}
.bubble.caller{background:var(--caller);align-self:flex-end;border-bottom-right-radius:4px}
.bubble .who{font-size:.75rem;color:var(--muted);display:block;margin-bottom:2px}
.event{font-size:.8rem;color:var(--muted);font-family:ui-monospace,Menlo,monospace;overflow-wrap:anywhere}
.event.err{color:var(--fail)}
.ref{background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:10px 12px;margin:8px 0}
.ref dl{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:6px 16px;margin:0}
.ref dt{color:var(--muted);font-size:.78rem}.ref dd{margin:0;overflow-wrap:anywhere;font-family:ui-monospace,Menlo,monospace;font-size:.9rem}
.q{background:var(--caller);border-radius:10px;padding:10px 12px;margin:6px 0 12px;white-space:pre-wrap}
details{margin-top:8px}summary{cursor:pointer;color:var(--accent)}a{color:var(--accent)}
code{font-size:.85em;background:var(--bg);padding:1px 5px;border-radius:5px}ul.plain{margin:6px 0;padding-left:20px}
pre.log{margin:8px 0 0;max-height:640px;overflow:auto;background:var(--bg);border:1px solid var(--line);border-radius:10px;
padding:10px 12px;font:12px/1.45 ui-monospace,Menlo,monospace;white-space:pre-wrap;overflow-wrap:anywhere}
pre.log .err{color:var(--fail)}pre.log .wrn{color:var(--warn)}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px}
.tile{display:flex;gap:12px;align-items:center;background:var(--bg);border:1px solid var(--line);border-radius:12px;padding:12px 14px}
.tile .ico{font-size:1.6rem;line-height:1}.tl{color:var(--muted);font-size:.78rem}.tv{font-size:1.05rem;font-weight:600;overflow-wrap:anywhere}
details.sec{margin-top:0}details.sec>summary{display:flex;align-items:center;justify-content:space-between;gap:12px;list-style:none;color:var(--ink)}
details.sec>summary::-webkit-details-marker{display:none}details.sec>summary h2{margin:0}
details.sec>summary .more{color:var(--accent);font-size:.85rem;white-space:nowrap}
details.sec[open]>summary{margin-bottom:12px}details.sec[open]>summary .more{display:none}
"""


def when(iso: str | None) -> datetime | None:
    """Parse an export timestamp. Fractions are cut to 6 digits, which Python 3.9 needs."""
    if not iso:
        return None
    iso = re.sub(r"(\.\d{6})\d+", r"\1", iso.replace("Z", "+00:00"))
    try:
        return datetime.fromisoformat(iso)
    except ValueError:
        return None


def ist(iso: str | None) -> str:
    """An export timestamp, shown in IST."""
    t = when(iso)
    return t.astimezone(IST).strftime("%d %b %Y, %I:%M:%S %p IST") if t else (iso or "-")


def span(start: str | None, end: str | None) -> str:
    """How long it took, as 1m 06s."""
    a, b = when(start), when(end)
    if not a or not b:
        return "-"
    secs = max(0, int((b - a).total_seconds()))
    return f"{secs // 60}m {secs % 60:02d}s"


def text(value: str | None) -> str:
    """LiveKit's summary text, with its <ref …> markers reduced to their words."""
    return e(re.sub(r"<ref [^>]*>(.*?)</ref>", r"\1", value or ""))


def pill(passed: bool) -> str:
    return f'<span class="pill {"pass" if passed else "fail"}">{"Pass" if passed else "Fail"}</span>'


def section(title: str, inner: str, open_: bool = False) -> str:
    """A collapsible card, closed unless open_."""
    return (f'<details class="card sec"{" open" if open_ else ""}><summary><h2>{title}</h2>'
            f'<span class="more">Click to see more</span></summary>{inner}</details>')


def tile(icon: str, label: str, value: str) -> str:
    return f'<div class="tile"><span class="ico">{icon}</span><div><div class="tl">{label}</div><div class="tv">{value}</div></div></div>'


def log_block(lines: list[str]) -> str:
    out = []
    for ln in lines:
        cls = ' class="err"' if re.search(r"\bERROR\b|Error:|Traceback", ln) else (' class="wrn"' if re.search(r"\bWARNING\b", ln) else "")
        out.append(f"<span{cls}>{e(ln)}</span>")
    return '<pre class="log">' + "\n".join(out) + "</pre>"


def read_console(path: str | None) -> tuple[list[str], dict[str, bool], dict[str, list[str]]]:
    """The CLI's output: all lines, each scenario's ✓/✗, and each scenario's agent log lines."""
    if not path or not Path(path).is_file():
        return [], {}, {}
    lines = [ANSI.sub("", ln.rstrip("\n")) for ln in Path(path).read_text(encoding="utf-8", errors="replace").splitlines()]
    marks: dict[str, bool] = {}
    logs: dict[str, list[str]] = {}
    job, in_logs = None, False
    for ln in lines:
        m = JOB_LINE.match(ln)
        if m:
            job, in_logs = m.group(2), False
            marks[job] = m.group(1) == "✓"
            continue
        if job is None:
            continue
        if ln.strip() == "Logs:":
            in_logs = True
            continue
        if in_logs:
            if ln.startswith("  ") or not ln.strip():
                logs.setdefault(job, []).append(ln.strip())
            else:
                in_logs = False
    return lines, marks, logs


def job_passed(job: dict, marks: dict[str, bool]) -> bool:
    """The CLI's ✓/✗ when the console log has it; otherwise the export's status."""
    if job.get("id") in marks:
        return marks[job["id"]]
    return job.get("status") == "STATUS_COMPLETED" and job.get("failure_reason") in (None, "", "FAILURE_REASON_UNSPECIFIED")


def likely_cause(lines: list[str]) -> str:
    """The first '…Error: message' in a scenario's agent log: usually the real reason it failed."""
    for ln in lines:
        m = CAUSE.search(ln)
        if m:
            return m.group(0)[:400]
    return ""


def chat_items(export: dict, job_id: str) -> list[dict]:
    return ((export.get("summary") or {}).get("chat_history") or {}).get(job_id, {}).get("items") or []


def render_chat(items: list[dict]) -> str:
    out = ['<div class="chat">']
    for it in items:
        if "message" in it:
            msg = it["message"]
            words = " ".join(c.get("text", "") for c in msg.get("content") or [] if c.get("text"))
            agent = msg.get("role") == "ASSISTANT"
            out.append(f'<div class="bubble {"agent" if agent else "caller"}"><span class="who">'
                       f'{"Agent" if agent else "Simulated caller"}</span>{e(words)}</div>')
        elif "function_call" in it:
            fc = it["function_call"]
            out.append(f'<div class="event">tool call: {e(fc.get("name", ""))}({e(fc.get("arguments") or "")})</div>')
        elif "function_call_output" in it:
            fo = it["function_call_output"]
            err = fo.get("is_error")
            out.append(f'<div class="event{" err" if err else ""}">{"tool error" if err else "tool result"}: '
                       f'{e(fo.get("name", ""))} → {e(str(fo.get("output") or "(empty)"))}</div>')
        elif "agent_handoff" in it:
            out.append(f'<div class="event">handoff → {e(it["agent_handoff"].get("new_agent_id") or "")}</div>')
    out.append("</div>")
    return "".join(out)


def render_tools(items: list[dict]) -> str:
    outputs = {it["function_call_output"].get("call_id"): it["function_call_output"]
               for it in items if "function_call_output" in it}
    rows = []
    for it in items:
        if "function_call" not in it:
            continue
        fc = it["function_call"]
        fo = outputs.get(fc.get("call_id")) or {}
        ok = bool(fo) and not fo.get("is_error")
        result = (pill(ok).replace(">Pass<", ">OK<").replace(">Fail<", ">Error<") if fo
                  else '<span class="muted">no output</span>')
        rows.append(f'<tr><td><strong>{e(fc.get("name", ""))}</strong></td><td><code>{e(fc.get("arguments") or "")}</code></td>'
                    f'<td>{result}</td><td class="muted">{e(str(fo.get("output") or "")) or "-"}</td></tr>')
    if not rows:
        return '<p class="muted">The agent made no tool calls.</p>'
    return ('<div class="table-wrap"><table><thead><tr><th>Tool</th><th>Arguments</th><th>Result</th><th>Output</th>'
            f'</tr></thead><tbody>{"".join(rows)}</tbody></table></div>')


def render_job(job: dict, scenario: dict, passed: bool, items: list[dict], logs: list[str]) -> str:
    m = job.get("metrics") or {}
    flags = [name.replace("_", " ") for name in ("unnecessary_tool_calls", "information_loss",
                                                 "redundant_statements", "poor_question_quality") if m.get(name)]
    ref = ('<div class="ref"><dl>'
           f'<div><dt>LiveKit room ID</dt><dd>{e(job.get("room_id") or "-")}</dd></div>'
           f'<div><dt>Room name</dt><dd>{e(job.get("room_name") or "-")}</dd></div>'
           f'<div><dt>Simulation job</dt><dd>{e(job.get("id") or "-")}</dd></div>'
           f'<div><dt>Scenario ID</dt><dd>{e(job.get("scenario_id") or "-")}</dd></div>'
           f'<div><dt>Started</dt><dd>{e(ist(job.get("started_at")))}</dd></div>'
           f'<div><dt>Duration</dt><dd>{e(span(job.get("started_at"), job.get("ended_at")))}</dd></div>'
           f'<div><dt>How it ended</dt><dd>{e((m.get("end_reason") or "-").replace("END_REASON_", "").lower())}</dd></div>'
           f'<div><dt>Judge model</dt><dd>{e(m.get("judge_model") or "-")}</dd></div>'
           '</dl></div>')
    scores = ""
    if m:
        scores = ('<h3>Scores</h3><p class="muted">'
                  f'Task completion {m.get("task_completion", "-")} · overall {round(m["overall_score"], 2) if "overall_score" in m else "-"}'
                  f' · conciseness {round(m["conciseness"], 2) if "conciseness" in m else "-"}'
                  f' · conversation progression {m.get("conversation_progression", "-")}'
                  + (f'<br>Flagged: {e(", ".join(flags))}' if flags else "") + "</p>")
    tags = scenario.get("tags") or {}
    body = (f'<h3>Call reference</h3>{ref}{scores}'
            f'<h3>Expected</h3><div class="q">{e(scenario.get("agent_expectations") or job.get("agent_expectations") or "-")}</div>'
            f'<h3>Simulated caller instructions</h3><div class="q">{e(scenario.get("instructions") or job.get("instructions") or "-")}</div>'
            + (f'<p class="muted">Tags: {e(", ".join(f"{k}={v}" for k, v in tags.items()))}</p>' if tags else "")
            + f'<h3>Tool calls</h3>{render_tools(items)}'
            + ('<details><summary>The conversation, as it happened</summary>' + render_chat(items) + "</details>"
               if items else '<p class="muted">No conversation was recorded.</p>')
            + (f'<details{"" if passed else " open"}><summary>Agent log for this scenario ({len(logs)} lines)</summary>'
               f'{log_block(logs)}</details>' if logs else ""))
    title = f'{e(job.get("label") or job.get("id") or "Scenario")} {pill(passed)}'
    return section(title, body, open_=not passed)


def run_url(run: dict) -> str:
    """The run's page in LiveKit Cloud, in the format the lk CLI uses for its own run links."""
    if not (run.get("project_id") and run.get("id")):
        return ""
    return f'https://cloud.livekit.io/projects/{run["project_id"]}/simulations/runs/{run["id"]}'


def build(export: dict, console: list[str], marks: dict[str, bool], logs: dict[str, list[str]],
          scenario_file: str | None, environment: str | None = None) -> str:
    run = export.get("run") or {}
    jobs = sorted(run.get("jobs") or [], key=lambda j: j.get("label") or "")
    scenarios = {s.get("id"): s for s in (run.get("scenario_group") or {}).get("scenarios") or []}
    results = [(job, job_passed(job, marks)) for job in jobs]
    passed_n = sum(1 for _, ok in results if ok)
    overall = bool(results) and passed_n == len(results)
    group = (run.get("scenario_group") or {}).get("name") or "LiveKit simulation"
    url = run_url(run)
    cloud = (f'<p>LiveKit Cloud: <a href="{e(url)}" target="_blank">{e(url)}</a> (Simulations, run {e(run.get("id") or "")}, then the Simulated scenarios tab)</p>' if url else "")

    # The verdict and its reason come first, for passes as well as failures.
    verdicts = []
    for job, ok in results:
        cause = "" if ok else likely_cause(logs.get(job.get("id"), []))
        verdicts.append(
            f'<div class="verdict"><strong>{e(job.get("label") or job.get("id"))}</strong> {pill(ok)}'
            f'<p class="why">{"Judge: " if ok else "Reason: "}{e(job.get("error") or "-")}</p>'
            + (f'<p class="cause">From the agent log: {e(cause)}</p>' if cause else "")
            + f'<p class="muted">Room ID <code>{e(job.get("room_id") or "-")}</code> · room <code>{e(job.get("room_name") or "-")}</code></p></div>')
    if not jobs:
        verdicts.append(f'<div class="verdict"><p class="why">No scenario ran. {e(run.get("error") or "")}</p></div>')
    banner = (f'<section class="banner {"pass" if overall else "fail"}"><div class="big">{"PASS" if overall else "FAIL"}</div>'
              f'<div class="grow"><h1>{e(group)}</h1><p>{passed_n} of {len(jobs)} call(s) passed.</p>{cloud}'
              f'{"".join(verdicts)}</div></section>')

    rm = run.get("metrics") or {}
    details = ('<section class="card"><h2>Run details</h2><div class="tiles">'
               + tile("&#128204;", "Run ID", (f'<a href="{e(url)}" target="_blank"><code>{e(run.get("id"))}</code></a>' if url
                                          else f'<code>{e(run.get("id") or "-")}</code>'))
               + tile("&#128339;", "Started", e(ist(run.get("created_at"))))
               + tile("&#9201;", "Run duration", e(span(run.get("created_at"), run.get("ended_at"))))
               + tile("&#127760;", "Environment", e(environment or "-"))
               + tile("&#129302;", "Agent", e(run.get("agent_name") or "-"))
               + tile("&#128172;", "Mode", e((run.get("mode") or "-").replace("SIMULATION_MODE_", "").lower()))
               + tile("&#127917;", "Simulated caller model", e(run.get("persona_model") or "-"))
               + tile("&#127919;", "Pass rate", e(f'{round(rm["scenario_pass_rate"] * 100)}%' if "scenario_pass_rate" in rm else "-"))
               + tile("&#11088;", "Overall score", e(f'{round(rm["overall_score"], 2)}' if "overall_score" in rm else "-"))
               + "</div></section>")

    summary = export.get("summary") or {}
    lk_summary = ""
    if summary:
        issues = "".join(f'<tr><td><strong>{text(i.get("label"))}</strong></td><td>{text(i.get("description"))}</td>'
                         f'<td class="muted">{text(i.get("suggestion"))}</td></tr>' for i in summary.get("issues") or [])
        lk_summary = section("LiveKit's summary of the run", (
            (f'<h3>Going well</h3><p>{text(summary.get("going_well"))}</p>' if summary.get("going_well") else "")
            + (f'<h3>To improve</h3><p>{text(summary.get("to_improve"))}</p>' if summary.get("to_improve") else "")
            + (f'<h3>Issues</h3><div class="table-wrap"><table><thead><tr><th>Issue</th><th>What happened</th>'
               f'<th>Suggestion</th></tr></thead><tbody>{issues}</tbody></table></div>' if issues else "")), open_=True)

    jobs_html = "".join(render_job(job, scenarios.get(job.get("scenario_id")) or {}, ok,
                                   chat_items(export, job.get("id", "")), logs.get(job.get("id"), []))
                        for job, ok in results)

    scenario_src = ""
    if scenario_file and Path(scenario_file).is_file():
        scenario_src = section(f"Scenario file: {e(scenario_file)}",
                               '<p class="muted">The file as it was when the report was built, userdata included.</p>'
                               + log_block(Path(scenario_file).read_text(encoding="utf-8").splitlines()))
    console_html = section(f"Console output ({len(console)} lines)", log_block(console)) if console else ""

    generated = datetime.now(timezone.utc).astimezone(IST).strftime("%d %b %Y, %I:%M %p IST")
    return ("<!doctype html><html lang=en><head><meta charset=utf-8>"
            "<meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>{e(group)} · {e(run.get('id') or '')}</title><style>{CSS}</style></head><body><main>"
            f"{banner}{details}{lk_summary}{jobs_html}{scenario_src}{console_html}"
            f'<p class="muted">Generated {e(generated)} from <code>lk agent simulate export</code>.</p>'
            "</main></body></html>")


def one_line(value: object, limit: int = 0) -> str:
    """Text on one line, optionally cut to `limit` characters."""
    flat = " ".join(str(value or "").split())
    return flat if not limit or len(flat) <= limit else flat[: limit - 1] + "…"


def tool_args(raw: str | None) -> str:
    """A tool call's JSON arguments as key="value" pairs."""
    try:
        args = json.loads(raw or "{}")
    except ValueError:
        return one_line(raw)
    if not isinstance(args, dict):
        return one_line(raw)
    return ", ".join(f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in args.items())


def console_call(export: dict, marks: dict[str, bool], environment: str | None = None) -> str:
    """What happened in each call, line by line, for the terminal."""
    color = sys.stdout.isatty()

    def c(code: str, s: str) -> str:
        return f"\033[{code}m{s}\033[0m" if color else s

    width = max(80, min(shutil.get_terminal_size((120, 20)).columns, 160))
    run = export.get("run") or {}
    jobs = sorted(run.get("jobs") or [], key=lambda j: j.get("label") or "")
    out = []
    if not jobs:
        out += ["", c("1;31", "FAIL") + "  No call ran. " + one_line(run.get("error"))]
    for job in jobs:
        ok = job_passed(job, marks)
        out += ["", c("1", f"What happened in the call: {job.get('label') or job.get('id')}"),
                c("2", f"Room ID {job.get('room_id') or '-'}  ·  room {job.get('room_name') or '-'}"
                        "  ·  times in IST" + (f"  ·  {environment}" if environment else "")), ""]
        n = 0
        for it in chat_items(export, job.get("id", "")):
            kind = next(iter(it), "")
            item = it.get(kind) or {}
            if kind == "message":
                agent = item.get("role") == "ASSISTANT"
                who = c("36;1", "Agent ") if agent else c("33;1", "Caller")
                said = one_line(" ".join(x.get("text", "") for x in item.get("content") or []))
            elif kind == "function_call":
                who, said = c("35", "Tool  "), f"{item.get('name', '')}({tool_args(item.get('arguments'))})"
            elif kind == "function_call_output":
                err = item.get("is_error")
                who = c("31;1", "Error ") if err else c("32", "Result")
                said = f"{item.get('name', '')} → {one_line(item.get('output') or '(empty)', 200)}"
            elif kind == "agent_handoff":
                who, said = c("2", "Switch"), f"to {item.get('new_agent_id') or '?'}"
            else:
                continue
            n += 1
            t = when(item.get("created_at"))
            clock = t.astimezone(IST).strftime("%H:%M:%S") if t else "--:--:--"
            head = f"{n:>3}  {clock}  {who}  "    # 23 characters wide, colour codes aside
            body = textwrap.wrap(said, width - 23) or [""]
            out.append(head + body[0])
            out += [" " * 23 + rest for rest in body[1:]]
        if not n:
            out.append("  (LiveKit has no conversation for this call.)")
        verdict = c("1;32", "PASS") if ok else c("1;31", "FAIL")
        reason = textwrap.wrap(one_line(job.get("error") or "-"), width - 15) or ["-"]
        out += ["", f"Verdict: {verdict}  {reason[0]}"] + [" " * 15 + rest for rest in reason[1:]]
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description="HTML report for one LiveKit simulation run.")
    ap.add_argument("export", help="JSON from `lk agent simulate export <run-id>`")
    ap.add_argument("--console", help="the CLI's console output for the run")
    ap.add_argument("--scenarios", help="the scenario file the run used")
    ap.add_argument("--out", help="where to write the HTML (default: next to the JSON)")
    ap.add_argument("--environment", help="nonprod or prod, shown in the report")
    args = ap.parse_args()

    export = json.loads(Path(args.export).read_text(encoding="utf-8"))
    console, marks, logs = read_console(args.console)
    out = Path(args.out) if args.out else Path(args.export).with_suffix(".html")
    out.write_text(build(export, console, marks, logs, args.scenarios, args.environment), encoding="utf-8")
    print(console_call(export, marks, args.environment))
    print()
    print(f"Report: {out}")
    if run_url(export.get("run") or {}):
        print(f"LiveKit Cloud: {run_url(export['run'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
