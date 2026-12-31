# reqgraph

**English** | [Русский](README.ru.md)

[![ci](https://github.com/Axx-Axvd/reqgraph/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Axx-Axvd/reqgraph/actions/workflows/ci.yml)

reqgraph takes a short description of what a client needs, interviews the client and produces the system requirements, process and data diagrams, and then two documents: a software requirements specification (SRS) under ISO/IEC/IEEE 29148 and a technical specification under the Russian standard GOST 34.602-2020. The work is done by a pipeline of specialised AI agents coordinated by code, and everything they produce goes through deterministic checks that involve no AI. Errors go back to the agents for fixing until the requirements and diagrams are consistent.

The project is developed as a thesis. As of 26 November 2026, sprints S0–S5 are complete: the core, the agents, the interview with a simulated client, the metrics, document export and the baseline methods for comparison. The command line covers the whole path from a brief to the SRS and the GOST specifications. The web interface (S5) is built and published: the API, the background worker, demo limits, sign-in, the interview in the browser, the requirements graph, BPMN diagrams, the check report and document download; the public demo runs at **https://reqgraph-sigma.vercel.app** (sign in with GitHub or an email link). The site has a new look («Signal») with light and dark themes. Next is S6: first checking the evaluation itself (the judge, the simulator), then the final comparison of methods. Version 1.0 is due on 21 February 2027.

## Contents

- [Purpose](#purpose)
- [Approach](#approach)
- [How it works](#how-it-works)
- [What changes](#what-changes)
- [Evaluation](#evaluation)
- [Project status](#project-status)
- [Getting started](#getting-started)
- [Repository layout](#repository-layout)
- [Limitations](#limitations)
- [Stack](#stack)
- [License](#license)

## Purpose

Before development starts, someone has to establish what the system must do. Usually this is an analyst who interviews the client, records requirements and draws process and data diagrams. Projects go wrong at this stage more often than at any other, and the mistakes repeat from one project to the next.

Interviews are conducted from memory. The main scenario gets discussed, while questions such as what happens when the doctor is ill or the patient does not show up are never asked. Requirements for performance and for where personal data must be stored are missed the same way. These gaps surface later, when fixing them is expensive.

Requirements get lost between the interview and the document. A week later it is no longer possible to say where a requirement came from, or what the client said that never reached the document.

Diagrams are maintained separately from the text. A step is added to the text but not to the diagram. The data model keeps tables that no requirement needs.

A language model can write a specification in a minute, and the result reads convincingly. But nobody checks it: a diagram may be invalid, a requirement may be vague ("the page must load quickly"), and a process may have a branch with no way out.

Finally, projects in Russia often need both an SRS and a GOST specification. Both are filled in by hand and separately, and after a few edits they start to contradict each other.

## Approach

reqgraph treats requirements the way software teams treat code. Code is not accepted on trust: every change goes through automatic checks (CI), and a failing change is rejected. reqgraph applies the same process to requirements and diagrams.

To make this possible, all artifacts are stored in one graph. Every requirement, process step and interview turn is a separate node with its own identifier, and the edges between nodes record origin and implementation: a requirement is derived from a given turn, a process step implements a given requirement. Diagrams are also stored as text (JSON for processes, DBML for data, PlantUML and Structurizr for other models), so they can be parsed and checked by a program. The language model does not write BPMN: it describes the process in a simplified format, and a compiler builds the BPMN from it, so the diagram always conforms to the standard.

There are 24 checks. They detect specific defects: an invalid diagram file, a process with no way out, wording without a measurable criterion, a requirement not implemented in any diagram, a diagram element with no requirement behind it. The same input always gives the same result.

The interview is not conducted from memory either. A coverage tracker counts what is already known across nine areas (goals, stakeholders, scenarios, exceptions, data, rules, integrations, quality requirements, constraints), and the next question targets the least covered area.

## How it works

```mermaid
flowchart LR
  A[1 · brief] --> B[2 · interview<br/>ask where the gap is] --> C[3 · requirements<br/>business → user → functional / quality]
  C --> D[4 · models as code<br/>processes, data, architecture] --> E{5 · checks<br/>no AI}
  E -->|errors| F[6 · repair<br/>Reviewer → owner] -.->|up to 5 rounds| C
  E -->|green or limit| G[7 · documents<br/>SRS, GOST, ReqIF]
```

1. The user describes the task in a few sentences, for example "a dental clinic wants online booking".
2. The Interviewer agent asks one question at a time about the least covered area. The interview can be paused and resumed from the same point.
3. After each answer the Analyst agent records requirements of four kinds: business (why the client needs it), user (who does what), functional (what the system does) and non-functional (performance, reliability, legal requirements). Every requirement links to the interview turn it was derived from.
4. The Modeler agent describes the processes and the data model and links every step and table to a requirement.
5. The checks run.
6. On errors, the Reviewer agent passes each error to the agent responsible for it, which then fixes it. There are at most five repair rounds; remaining errors are listed in the report with an explanation.
7. The Standards agent fills in the document sections, and three documents are built from the same graph: the SRS (Wiegers' structure, IEEE 830, under ISO/IEC/IEEE 29148), the system specification under GOST 34.602-2020 and the software specification under GOST 19.201-78, as Markdown and Word, plus a ReqIF file for requirements management tools.

Nodes approved by a person are never changed by the agents. The final decision stays with the analyst.

A run on a bakery brief:

![reqgraph run on a bakery brief: requirements, processes, checks, one repair round](docs/demo/reqgraph-run.svg)

## What changes

| | Common practice | With reqgraph |
|---|---|---|
| Interview | from memory; exceptions and quality requirements are missed | the next question is chosen by gaps in coverage |
| Origin of a requirement | cannot be traced after a week | every requirement links to the client's answer |
| Diagrams | drawn separately, drift from the text | stored as code, linked to requirements, checked |
| Text from a language model | not checked | 24 checks without AI; errors go back to the agents |
| SRS and GOST specification | filled in twice by hand | one graph, two documents |
| First draft | about a day | target: about an hour |

## Evaluation

The approach has to be confirmed by measurement. Four hypotheses are tested:

- H1: an interviewer with a coverage tracker uncovers more requirements that the client knows but does not volunteer;
- H2: checks with a repair loop yield more correct diagrams than the same agents without checks;
- H3: traceability checks keep the text and the diagrams from drifting apart;
- H4 (product line, outside the thesis): the documents are no worse than a junior analyst's draft and take a tenth of the time. For the thesis, a requirements specialist reviews one package of documents instead.

For a fair comparison, all methods use the same model, the same inputs and the same budget.

The main difficulty is measuring "uncovers more". Hundreds of interviews with a real client are not feasible, so a simulator plays the client. Each scenario has a short brief and a closed list of 25–60 requirements known only to the simulator. The simulator reveals a requirement only when the question actually concerns it, so the interviewer that asks better questions finds more. The simulator and the judge that matches found requirements against the closed list run on a different model family than the agents, so that the system does not grade itself.

How far the evaluation itself can be trusted is checked too:
- **The judge.** So far its agreement with the author's manual labels is measured on 43 pairs: Cohen's kappa 0.815, 95% interval 0.63–0.95. There is one rater, and all pairs come from one method. Before the final comparison there will be about 200 pairs from two blind raters, with intervals and per method, and the judge will be of another family than the simulator.
- **The simulator.** In the single pilot session a real person working from the same card gave 0% recall, the simulator 80%. Hence 8–10 sessions with people are planned to calibrate the simulator's characters.
- **What else is added:** a measure of how well the recorded requirements are grounded in the conversation, a comparison of methods at an equal number of questions, and an analysis plan fixed before the run.

Target values (to be revised with the analysis plan: the main result is the comparison of methods with effect sizes, not absolute thresholds):

| Metric | Minimum (MVP) | Thesis target |
|---|---|---|
| Hidden requirements found | 70% | 85% |
| Valid diagrams | 95% | 100% |
| Processes that can always complete | 80% | 95% |
| Functional requirements reflected in diagrams | 80% | 95% |
| Vague requirements | at most 15% | at most 5% |

There are 15 scenarios: three are used to tune the prompts and twelve are reserved for the final evaluation. The final scenarios are sealed with hashes and stay closed until the final run. Every run records the model, temperature, seed, prompt versions, token counts, cost and time. Failed runs are recorded the same way as successful ones, in the [work log](docs/journal.md). Development uses free models and experiments use low-cost ones, with a budget of at most $20 per month.

The full method is described in [docs/tech-design/09_eval.md](docs/tech-design/09_eval.md) (in Russian).

## Project status

| Sprint | Dates | Scope | Status |
|---|---|---|---|
| S0 | 19.10–01.11.2026 | repository, CI, database, model access layer, model testing | complete |
| S1 | 02.11–15.11 | graph, process format and BPMN compiler, checks | complete |
| S2 | 16.11–29.11 | agents and the repair loop, version 0.1 | complete |
| S3 | 30.11–13.12 | interviewer with coverage, simulator, 15 scenarios, metrics | complete |
| S4 | 14.12–27.12 | SRS, GOST specifications, ReqIF, baseline methods, first run, version 0.5 | complete |
| S5 | 11.01–24.01.2027 | web interface: sign-in, interview in the browser, graph, BPMN, report, download, deployment | complete (the offline defence stand moved to S7) |
| S6 | 25.01–07.02 | checking the evaluation (judge, simulator, groundedness, equal question budget, analysis plan), then the full comparison (ablations cancelled 30.12), expert verification on one example, statistics | planned |
| S7 | 08.02–21.02 | version 1.0, technical report, video, thesis chapters | planned |

The project is ahead of schedule: by the plan, S5 starts on 11 January and S6 on 25 January. Implemented so far:

- the core: the graph and its storage in project files, the process format with a compiler to BPMN 2.0, data models in DBML, use case diagrams in PlantUML and C4 in Structurizr, diagram rendering through Kroki, 24 checks and the `reqgraph check` command;
- the agents: the run graph on LangGraph, the Analyst, Modeler, Standards and Reviewer agents, a repair loop that detects repeated errors, the `reqgraph init` and `reqgraph run` commands ([demo](docs/demo/m2.md));
- the interview: `reqgraph interview` with pause and resume, 15 scenarios with hidden requirements, a simulated client with three characters (cooperative, vague, contradictory) and four levels of IT literacy, which reveals a requirement only when asked about its topic;
- metrics computed by a script: recall through embeddings and a judge model of another family than the agents, plus ambiguity, validity, soundness and traceability from the checks. The judge agrees with the author's manual labels with Cohen's kappa 0.815 on 43 pairs (95% interval 0.63–0.95; 0.858 on the dev-03 subset, [report](evals/reports/labels/agreement-results-2026-10-28-free-check-dev03.md)); a check on 200 pairs is ahead;
- export: `reqgraph export` writes the SRS, both GOST specifications (Markdown and Word through pandoc, each BPMN diagram on its own landscape page) and ReqIF, which opens in StrictDoc;
- the experiment harness: the method matrix (M2 with coverage and checks, M1 without coverage, B1 a single prompt, B2 without checks, B3 a fixed questionnaire) with a dollar limit per launch and a report with charts;
- the web part: an API on FastAPI with Supabase sign-in, a worker that runs agents from a queue in Postgres and resumes a run after a restart, demo limits of three runs per day or the user's own OpenRouter key, and a Next.js site with sign-in, projects and the interview chat with live updates. Project pages show:
  - the processes in plain words with the client's words under each step;
  - the requirements graph for developers and BPMN diagrams;
  - check remarks one at a time;
  - the specification sheet where a click shows which answer an item came from;
  - document download and a link for the contractor.

  Browser tests cover every screen at widths from 320 to 1440 px, «break it» cases and accessibility (axe) in both themes.

Measurements so far, all on the three tuning scenarios:

- The first full matrix (45 runs, $2.23): the interviewer with coverage (M2) found 38% of hidden requirements, the fixed questionnaire (B3) 47%. With one repeat per case this is not a test of H1, but it showed why: M2 ended the interview early once every area had one answer ([results](evals/reports/results-2026-11-05-cheap-dev-v1-cheap.md)).
- Two fixes followed, each accepted by a decision rule written before the measurement: the interview no longer ends before every area has been asked about, and an area closes only after two answers with nothing new. The second fix, with 20 questions, raised recall from 47.2% to 58.3% for clients with little IT knowledge and from 60.9% to 69.2% for IT-literate clients ([results](evals/reports/results-2026-11-18-cheap-t319-after.md)).
- Two attempts to adapt the interviewer's language to the client's IT level made recall worse and were rejected; both are recorded in the [work log](docs/journal.md).
- The pilot «a person instead of the simulator» (one session): 0% recall with the person, 80% with the simulator on the same scenario. The person answered like a real client, without the numbers from the card. This is a signal, not a conclusion; a check with 8–10 people is planned.
- How much of a real specification is typical: in 180 requirements sampled from 12 public documents of the PURE dataset, 148 (82%, 95% interval 76–87%) are typical, and all non-functional requirements are ([report](evals/reports/pure-groups-2026-11-18.md)). This is the share the system can be expected to cover from domain knowledge; the rest has to come from the client.

Tasks with acceptance criteria are listed in [docs/backlog.md](docs/backlog.md); decisions and their rationale are in [docs/adr/](docs/adr/README.md).

## Getting started

Requirements: [uv](https://docs.astral.sh/uv/), Node.js 22+ and pnpm 10. Windows setup: [docs/setup/windows.md](docs/setup/windows.md).

```bash
uv sync                           # Python 3.12 and dependencies
uv run pytest -q                  # tests, no network needed
uv run python scripts/doctor.py   # environment readiness check
uv run reqgraph --version
```

Running a brief requires free provider keys in `.env`; see [docs/setup/accounts.md](docs/setup/accounts.md).

```bash
uv run reqgraph init projects/smile --name "Smile dental clinic" --brief brief.md
uv run reqgraph run projects/smile         # Analyst → Modeler → Standards → checks → repair
uv run reqgraph check projects/smile       # checks only, no AI
uv run reqgraph interview projects/smile   # interview: /готово to finish, /пауза to pause
uv run reqgraph export projects/smile      # SRS, GOST 34 and GOST 19 specifications (md, docx), ReqIF
```

Exit code 0 means no errors; 1 means errors remain and are listed in `reports/ci-report.md`; 2 means the run did not start. Prompts, check messages and the web interface are currently in Russian. The full list of commands is in [CLAUDE.md](CLAUDE.md).

The web part runs locally on the Supabase stack (requires Docker): `pnpm supabase start`, then `uv run reqgraph-api serve` (API and worker) and `pnpm -C apps/web dev`. Settings are listed in [docs/tech-design/07_deploy.md](docs/tech-design/07_deploy.md) (in Russian). The public demo — https://reqgraph-sigma.vercel.app — runs on Vercel, Render and Supabase free plans; setup: [docs/setup/deploy.md](docs/setup/deploy.md) (in Russian).

<details>
<summary>Development commands</summary>

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy packages/core evals/reqgraph_evals apps/api
uv run pre-commit install          # pre-commit hooks, once
pnpm install && pnpm -C apps/web lint && pnpm -C apps/web build
PW_CHROMIUM_PATH=<chromium> pnpm -C apps/web e2e:mock   # browser tests with a mocked API
pnpm db:start && pnpm db:reset     # local Postgres for Supabase, requires Docker
pnpm db:test                       # access rule tests (RLS)
uv run reqgraph schemas            # JSON Schemas from the Pydantic models
```

</details>

## Repository layout

| Path | Contents |
|---|---|
| `packages/core` | the library and the `reqgraph` command: graph, process format, checks, agents, model access, export, simulator |
| `evals/` | scenarios with hidden requirements, the experiment harness, run reports |
| `apps/api` | API on FastAPI and the worker that runs agents from the queue |
| `apps/web` | web interface on Next.js, Playwright browser tests |
| `supabase/` | database migrations and access rules |
| [examples/garage61](examples/garage61/README.md) | a reference project built by hand: the "Garage 61" car service |
| [docs/tech-design/](docs/tech-design/README.md) | the technical design, by section (in Russian) |
| [docs/journal.md](docs/journal.md) | the work log, including failed attempts |

## Limitations

reqgraph does not generate application code and does not estimate effort. It does not replace the analyst: any requirement can be edited or locked against changes. The texts of ISO and GOST standards are not stored in the repository, only original checklists and section names. reqgraph is not a full BPMN editor: diagrams are viewed in the browser and edited through the process format. Version 1 has no team collaboration, roles or voice input.

## Stack

Python 3.12, LangGraph, pydantic-ai, pydantic-evals, FastAPI, PM4Py, Kroki, pandoc, Next.js, Tailwind CSS with shadcn/ui components, Supabase (Postgres, Auth, Storage, Realtime), React Flow, bpmn-js, Playwright and axe. Open-weight models are used through OpenRouter, Groq and Google AI Studio, and through Ollama for offline work.

## License

[MIT](LICENSE). The texts of ISO and GOST standards are not part of the repository.

The check that a process can always complete is built on [pm4py](https://pypi.org/project/pm4py/), licensed under AGPL-3.0-or-later, so a build or a public demo that includes pm4py is distributed under the AGPL; all sources are open in this repository (ADR-014). bpmn-js is distributed under MIT with the condition that the bpmn.io watermark stays visible. Other dependencies are MIT, BSD, Apache-2.0, LGPL (psycopg) and MPL-2.0 (hypothesis and @axe-core/playwright, tests only). A new dependency is added only with a justification in its pull request.
