# Relay

**Evidence-backed incident investigation for shipment data pipelines**

KassaK Squad · Shaastra 2027 FedEx Hackathon · Self-Healing Platform (Level 02)

[Live app](https://relay-incident-intelligence-production.up.railway.app) · **[Demo video](https://youtu.be/21fjA-IsXco)** · [Presentation deck](https://drive.google.com/file/d/1UaNC5l07keakc8gAmv2RI2sgwgJT-PXI/view?usp=sharing) · [Technical design](docs/Relay_Technical_Design_Document.pdf) · [Sample package](docs/level2-example/package.md)

> [!IMPORTANT]
> **Watch the Demo Video:** **[Relay Level 02 End-to-End Walkthrough (YouTube)](https://youtu.be/21fjA-IsXco)**

A tracking page can be stale while a shipment is still moving. Relay follows the scan pipeline upstream, tests competing explanations and links each supported finding to the observations behind it. Operators can see what was checked, where the fault originated and what evidence is still missing before they decide how to respond.

## Level 02 judge walkthrough

Open the [live Railway app](https://relay-incident-intelligence-production.up.railway.app), or run locally with Python 3.13 and Node 22.21+ / 24 (`./run.sh` on macOS/Linux, `.\run.ps1` on Windows, then open [localhost:8080](http://127.0.0.1:8080)).

1. Select **Local** in **Live flow** and simulate a quota reduction. Wait for **View report**. Inspect a cited observation and the timeline.
2. Open **Compare recovery options** in Live flow or **Remediation** in the report to review the **Stress-Test Matrix**, **Minimax Regret** selection, and **Capacity-Loss Boundary Search**. Drag the timeline to compare the same second across options. Open **Try a different processing speed** and compare 30 with 48 scans per second for the live quota example. This exploratory replay never changes the proposal. Inspect the recorded steps and toggle observed impact and potential exposure. Expand the risk, impact, validation and rollback checks. Download the dual JSON and Markdown packages before deciding.
3. Select **Keep quota fixed** and **Send back for revision**. Version 2 should explain the remaining throughput deficit and lock approval. Reopen version 1 to inspect the original proposal.
4. Try **Snapshot lab → Run sales analytics demo** for a measured schema failure. Test human approval on the independently checked fixture. Approval only records a decision. Other failure classes with insufficient replay coverage remain blocked.
5. Choose **Hide quota history** in a fresh quota snapshot to demonstrate an evidence request. Compare against a healthy snapshot and a compound incident.

Upload [the mapped snapshot](docs/level2-snapshot.json) or [the original bundle](docs/example_bundle.json) in Snapshot lab. The mapped example intentionally lacks sufficient proof. Try the combined quota and schema incident to see the cost of waiting for a contract repair before releasing the queue.

The simulator tests changes against synthetic workloads. Review is available for verified queue, sales contract, shipment projection, missed-job and duplicate quarantine experiments. Other experiments show what still needs confirmation. Disputing a diagnosis, requesting more evidence or restoring a live incident prevents approval of the old proposal. The simulator resets a fault after 90 seconds. Use a snapshot for an untimed walkthrough within the 30-minute evidence window.

[Sample package](docs/level2-example/package.md) · [JSON](docs/level2-example/package.json) · [Evidence and diagnosis](docs/level2-example/report.json) · [Planning trace](docs/level2-example/events.json) · [Usage declaration](docs/USAGE_DECLARATION.md)

## Try the deployed prototype

| Entry point | What to try | Data source |
| --- | --- | --- |
| [Live app (Railway)](https://relay-incident-intelligence-production.up.railway.app) | Run Level 01 investigation and Level 02 remediation stress-testing, replay comparison and human approval. | Synthetic shipment scans, bounded replay and live sandbox |
| [Investigation simulator](https://relay-incident-intelligence-production.up.railway.app/?simulator) | Inject a fault, follow the Investigation Map, stress-test fixes and export dual approval packages. | Synthetic shipment scans processed by a SQLite worker |
| [Live Supabase sandbox](https://relay-incident-intelligence-production.up.railway.app/?demo) | Stall publishing, watch the freshness alert, then resume and verify recovery. No credentials needed. | Real PostgreSQL timestamps from a synthetic shipment feed |
| [Connect your database](https://relay-incident-intelligence-production.up.railway.app/?connect) | Preview visible tables and relationships, select a timestamp and start a freshness monitor. | Your authorized Supabase test database |
| [Interactive walkthrough](docs/demo/index.html) | Review the captured demo screens and benchmark. Open the HTML locally to run the walkthrough. | Saved demonstration |

### Judge walkthrough

1. **Find the cause.** In the simulator, open **Live flow** and choose **Reduce scan API quota**. Start the investigation. Select **View report**, open the **Investigation Map**, and follow one evidence ID back to its source. The quota reduction, steady request demand and HTTP 429 responses support the diagnosis. Use **Restore service** to drain the simulated backlog.
2. **Test what happens when evidence is missing.** Open **Snapshot lab**, select **Provider quota cut** and enable **Hide quota history**. Relay can observe throttling but marks the cause inconclusive. Try **Two simultaneous faults** to see independent quota and contract failures reported together.
3. **Verify recovery against PostgreSQL.** In the Supabase sandbox, **Stall publishing** and wait for the incident. Open **Investigation map** to inspect the late output. Click **Resume publishing** and watch fresh observations confirm recovery.

The optional Gemini mode assists with planning and review. The public demo allows up to 20 Gemini investigations per UTC day across visitors. Choose **Local** for deterministic runs without model calls. A cold Render Free instance can take about a minute to wake up.

## How an investigation works

```mermaid
flowchart LR
    A["Alert or snapshot"] --> B["Observe and classify"]
    B --> C["Generate competing hypotheses"]
    C --> D["Plan the next read"]
    D --> E["Collect and normalize evidence"]
    E --> F["Verify cause and test rivals"]
    F -->|"Unresolved check and budget remains"| D
    F -->|"Supported"| G["Propose and stress-test fixes"]
    F -->|"Inconclusive"| H["Report missing evidence"]
    G --> I["Dual approval package (MD and JSON)"]
    I --> J["Human approve, reject or revise"]
```

| Stage | What Relay does | What the operator sees |
| --- | --- | --- |
| Observe and classify | Compare metrics, run history, dependencies and errors. Decide whether the signal represents a genuine incident, a false alarm or an uncertain alert. | Incident scope, severity and timeline |
| Hypothesize and collect | Rank read-only checks by their ability to distinguish plausible causes. Capture source, timestamp and scope for each observation. | Executed steps, evidence links, tool failures and missing data |
| Verify | Check source validity, temporal order, the causal mechanism and rival explanations. Keep competing causes or report uncertainty when the evidence warrants it. | Proof gates, dependency paths and the supported diagnosis |
| Propose and stress-test | Replay candidate fixes against observed load, arrival surges and capacity loss; rank surviving options by minimax regret and find capacity-loss boundaries. | Stress-Test Matrix, minimax regret comparison and safety checks |
| Package and review | Freeze a versioned proposal into linked Markdown and JSON packages; record human approve, reject or constraint-driven revise decisions. | Dual approval package, revision history and audit trail |

The engine covers nine failure classes across pipeline scheduling, schema contracts, SQL transforms, cloud services, access, infrastructure, API dependencies, data quality and application code. Gemini can suggest checks and challenge a candidate. Deterministic policy controls tool execution, evidence verification and remediation readiness. Relay records approvals and has no remediation executor. [Workflow and API reference](docs/WORKFLOW.md)

**Level 02 references** · [Planning workflow and CLI](docs/LEVEL2_PERSON2.md) · [Ingestion and review APIs](docs/LEVEL2_PERSON1.md) · [Queue resilience](docs/LEVEL2_QUEUE_RESILIENCE.md) · [Package schema](docs/level2-package.schema.json). A second LangGraph proposes changes from frozen evidence, with independent safety verification required before human approval.

### Connect a Supabase database

1. Use an existing read-only login or create one scoped to the table and timestamp you want to monitor. Relay accepts eligible read-only role names and checks database privileges.
2. In Supabase, copy **Connect → Session pooler** on port **5432**. Use `YOUR_ROLE.PROJECT_REF` as the username and enter that role’s password in Relay. On the hosted service, a direct connection requires a reachable IPv4 endpoint.
3. Continue as guest, click **Connect & preview**, select an indexed `timestamptz` field, and set the freshness threshold to match the expected publishing interval.
4. Click **Start live investigation**. Relay samples the latest visible timestamp every 30 seconds while the backend is awake. Two consecutive late samples trigger a freshness incident. The monitor checks for advancing output and fresh samples before recording recovery. Use **Disconnect & forget** when done.

The monitor reads the selected timestamp and catalog metadata. The topology represents visible tables and declared foreign keys. Personal monitoring pauses while Render Free sleeps. The scheduled public sandbox runs independently. [Supabase setup and troubleshooting](docs/SUPABASE_MONITORING.md)

## Run locally

Use Python 3.13, Node 24 and npm for native setup. From the repository root, run the command for your platform.

| Platform | Start command |
| --- | --- |
| macOS or Linux | `./run.sh` |
| Windows PowerShell | `./run.ps1` |
| Docker | `docker compose up --build` |

Open the [local dashboard](http://127.0.0.1:8080) or the [local OpenAPI reference](http://127.0.0.1:8080/docs). The first run installs dependencies and builds the frontend. Stop the server with Ctrl+C.

Local mode needs no API key. To enable Gemini in the dashboard, set `GOOGLE_API_KEY` in the server environment or the ignored repository-root `.env` file.

### Replay an incident without the dashboard

Run from the repository root in the Python environment prepared by the launcher. On macOS or Linux, use `.venv/bin/python`. For PowerShell, set `$env:PYTHONPATH = "$PWD/.relay/python"` first.

```bash
python -m backend.app.workflow --bundle docs/example_bundle.json
python -m backend.app.workflow --simulate quota --hide-quota
python -m backend.app.workflow --simulate compound
```

The commands print JSON reports. Use `execution` and `trace` for the investigation sequence, `proofs` and `evidence` for the diagnosis, and `usage` for resource accounting. [Archived traces and expected results](docs/traces/README.md)

## Architecture and repository map

| Area | Responsibility |
| --- | --- |
| [Workflow](backend/app/workflow/) | FastAPI endpoints, LangGraph orchestration, playbooks, read-only connectors, simulators and the connected monitor |
| [Remediation & replay](backend/app/workflow/remediation/) | Level 02 planning graph, stress-test matrix, minimax regret, capacity-loss boundary search, safety checks, versioned store and bounded [replay](backend/app/workflow/replay/) |
| [Proof engine](backend/app/investigation/proof_engine/) | Evidence validation, causal paths, proof gates and independent verification |
| [API failure specialist](backend/app/failure_modules/api_failure/) | API response normalization, throttling and dependency checks |
| [Dashboard](frontend/src/) | React views for live flow, investigation, recovery comparison, queue stress, human approval, playbooks, evidence and run history |
| [Hosting](hosting/README.md) | Railway deployment, Cloudflare Pages gateway and isolated Supabase projects |
| [Connector reference](docs/CONNECTORS.md) | Contracts for authorized read-only integrations |

## Verification and scope

The archived offline benchmark recorded **72/72 exact matches** on 24 synthetic cases with three variants each. The run used 714 read calls, zero model tokens and produced zero invalid citations. The cases share fixture code, so these results measure controlled regression coverage. Production accuracy and FedEx system integration were outside the evaluation. [Benchmark data and per-case results](docs/benchmark.json)

Relay uses synthetic shipment and sales fixtures for fault injection, plus an authorized read-only path for real Supabase timestamp checks. The deployed prototype was exercised with live simulator investigations, sandbox stall and recovery, and successful Supabase ingestion using a column-level read grant.

## Submission artifacts

| Organizer requirement | Where to find it |
| --- | --- |
| Source code | [Repository](./) and the component map above |
| Deployed app | [Live Railway prototype](https://relay-incident-intelligence-production.up.railway.app) |
| Presentation deck | [Hackathon PPT (Google Drive)](https://drive.google.com/file/d/1UaNC5l07keakc8gAmv2RI2sgwgJT-PXI/view?usp=sharing) |
| Demo video | **[YouTube walkthrough](https://youtu.be/21fjA-IsXco)** |
| README and setup | [Run locally](#run-locally), [Level 02 walkthrough](#level-02-judge-walkthrough) and [judge walkthrough](#judge-walkthrough) |
| Design document | [Four-page technical design PDF](docs/Relay_Technical_Design_Document.pdf) |
| Approval packages | [Level 02 dual package (MD)](docs/level2-example/package.md) · [JSON](docs/level2-example/package.json) · [Schema](docs/level2-package.schema.json) · [Level 01 packages](docs/approval-packages/README.md) |
| Reasoning traces | [Level 02 planning trace](docs/level2-example/events.json) · [Level 01 traces](docs/traces/README.md) |
| Usage declaration | [Models, AI development assistance, data and services](docs/USAGE_DECLARATION.md) |
