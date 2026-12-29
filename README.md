# qradar-mcp

**Ask IBM QRadar questions in plain language, and act on offenses with a human always in the loop.**

An [MCP](https://modelcontextprotocol.io) server for IBM QRadar SIEM, with a local web interface and a chat that works with Claude, ChatGPT or a model running on your own hardware. An analyst can list and triage offenses, search logs with AQL, check log sources and reference sets, and add notes, close or assign offenses after confirming each change.

![Offenses view with the detail of one offense](docs/images/offenses.png)

*Every screenshot uses the built-in demo mode. The data is fictitious and the IP addresses come from the ranges reserved for documentation.*

**Contents:** [Features](#features) · [Architecture](#architecture) · [How a change is confirmed](#how-a-change-is-confirmed) · [Tools](#tools) · [Security design](#security-design) · [Try the demo](#try-the-demo) · [Setup](#setup) · [Testing and status](#testing-and-status)

## Features

- **Natural-language investigation.** The model picks the tools, writes the AQL and summarizes the result. Each step is shown, so the query behind a figure can be checked.
- **Three ways to use it.** From an MCP client such as Claude Desktop or Claude Code, from the web interface, or from a terminal chat.
- **Choice of model.** A local model (LM Studio or Ollama), ChatGPT, Claude, or any service compatible with the OpenAI Chat Completions API.
- **Private by choice.** With a local model, chat data goes only to that model. Cloud models require explicit consent first.
- **Controlled changes.** Notes, closures and assignments wait for a person to confirm them. The program enforces this, not the prompt.
- **Answers you can audit.** The program, not the model, adds a line to each answer saying what was queried and whether the list was partial.
- **Bounded searches.** Only `SELECT`, with a mandatory time window, row limit and timeout. Stopping a search also cancels it in QRadar.
- **English and Spanish interface**, in light and dark themes.

### Chat

The question becomes an AQL query, which is displayed above the answer. Here the model is Gemma, running locally.

![Chat answering which source IPs generated the most events](docs/images/chat.png)

### Changes with confirmation

The card shows the offense as read from QRadar, not as described by the model.

![Confirmation card before closing an offense](docs/images/confirm-change.png)

<details>
<summary>After confirming</summary>

![The offense closed after confirmation](docs/images/change-applied.png)

</details>

### Logs, log sources and reference sets

Logs can be filtered by period, IP, user, event and source, or searched with your own AQL.

![Logs view with the original log of one event](docs/images/logs.png)

<details>
<summary>Log sources: status, last log and silent sources</summary>

![Log sources view](docs/images/log-sources.png)

</details>

<details>
<summary>Reference sets: contents and filter</summary>

![Reference sets view](docs/images/reference-sets.png)

</details>

<details>
<summary>Model picker, with consent for cloud services</summary>

![Model picker](docs/images/model-picker.png)

</details>

## Architecture

```mermaid
flowchart LR
    subgraph clients["Clients"]
        A["Claude Desktop / Claude Code"]
        B["Web interface (127.0.0.1)"]
        C["Terminal chat"]
    end
    subgraph server["MCP server"]
        T["18 tools"]
        G["Guards: endpoint allowlist, AQL rules, limits"]
        H["HTTP client: retries, audit log"]
    end
    L["Local model: LM Studio / Ollama"]
    K["Cloud model: ChatGPT, Claude, other"]
    Q[("IBM QRadar REST API")]
    A -- "MCP over stdio" --> T
    B -- "MCP over stdio" --> T
    C -- "MCP over stdio" --> T
    B -. "chat" .-> L
    B -. "chat, after consent" .-> K
    C -. "chat" .-> L
    T --> G --> H -- "HTTPS" --> Q
```

The web interface and the terminal chat are MCP clients too, so every request goes through the same guards. The data views go from QRadar to the browser without passing through any model.

## How a change is confirmed

```mermaid
sequenceDiagram
    actor P as Analyst
    participant M as Model
    participant S as MCP server
    participant Q as QRadar
    P->>M: Close offense 1002 as Policy Violation
    M->>S: close_offense(1002, Policy Violation)
    S->>Q: Read the offense and the closing reasons
    Q-->>S: Current data
    S->>P: Show the offense and the exact change
    alt The analyst accepts
        P->>S: Apply
        S->>Q: Close the offense
        S-->>M: done = true
    else Rejected, stopped or window timed out
        S-->>M: done = false, nothing changed
    end
```

With Claude Desktop or Claude Code, the confirmation is a Windows dialog opened by the server, whose default button is **No** and which expires after 3 minutes. The server does not rely on the client to ask, because a third-party client could skip the question or answer it by itself. The web interface shows a card, and the terminal chat asks for a typed answer.

## Tools

| Area | Tool | What it does |
| --- | --- | --- |
| Offenses | `list_offenses` | Filter by status, magnitude, dates and text; sort over the whole list |
| | `get_offense` | Detail: source, categories, log sources, rules |
| | `list_offense_notes` | Analyst notes |
| | `list_offense_types` | Offense types |
| | `list_closing_reasons` | Reasons available for closing |
| | `list_users` | Users an offense can be assigned to |
| **Changes** | `add_offense_note` | Add a note, with confirmation |
| | `close_offense` | Close with a reason, with confirmation |
| | `assign_offense` | Assign to a user, with confirmation |
| Logs | `run_aql` | Run a guarded AQL query on events or flows |
| | `list_ariel_databases` | Databases available for AQL |
| | `get_ariel_fields` | Fields available for AQL |
| Log sources | `list_log_sources` | Filter by status, name or hours without events |
| | `get_log_source` | Detail of one log source |
| Reference data | `list_reference_sets` | List, search and sort reference sets |
| | `get_reference_set` | Contents, with search over the whole set |
| System | `qradar_connection_check` | Test the connection and the token |
| | `qradar_system_info` | Product version |

### Example questions

- "Which open offenses of magnitude 5 or higher were updated in the last 24 hours?"
- "Triage offense 123: source, related events and recommended next step."
- "Which users had the most failed logins in the last 6 hours?"
- "Which log sources have been silent for more than a day?"
- "Does the reference set 'Blocked IPs' contain 192.0.2.10?"
- "Add a note to offense 123: reviewed with the network team."

## Security design

| Risk | Measure |
| --- | --- |
| The model calls something it should not | Allowlist of API endpoints and methods. The only writes accepted are the three offense changes, with their exact parameters |
| The model picks the wrong offense | A person confirms every change, looking at data read from QRadar |
| The model claims work it did not do | The program reports which tools ran and whether each change was applied |
| Heavy searches | Time window of up to 7 days, row limit, timeout, two searches in parallel, and cancellation in QRadar |
| Duplicate changes after a network failure | A write is not retried if it may have been applied; the error asks the analyst to check |
| Text in logs that tries to give orders or inject code | The model is told to treat tool output as data, changes still need a person, and the page shows log text only as text, without links or images |
| Another website calling the local interface | It listens only on 127.0.0.1, checks the host, requires a per-session token and sets a strict Content Security Policy |
| Leaked credentials | The QRadar token stays in the MCP server. Tokens and keys are read from the environment or ignored files and never logged. A saved API key is never sent to a different address |

The limits are configurable in [`.env.example`](.env.example), and the rules live in [`guards.py`](src/qradar_mcp/guards.py).

## Try the demo

No QRadar needed. Requires Python 3.11 or later.

```powershell
git clone https://github.com/charlyvegu-vg/qradar-mcp-server.git
cd qradar-mcp-server
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
python -m qradar_mcp.web --demo
```

It opens `http://127.0.0.1:8765` with fictitious data. The views work right away; the chat needs a model, chosen at the top right.

## Setup

1. Copy `.env.example` to `.env` and set `QRADAR_URL`.
2. Create an authorized service token in QRadar with only the capabilities you need, and save it in the file named by `QRADAR_TOKEN_FILE`. Git ignores both files.
3. Start the web interface with `python -m qradar_mcp.web`, or register the server in an MCP client:

```powershell
claude mcp add qradar -- C:\path\to\qradar-mcp-server\.venv\Scripts\qradar-mcp.exe
```

More detail, in Spanish: [full guide](docs/guia.md), [web interface](docs/interfaz-web.md) and [local model](docs/llm-local.md).

## Testing and status

```powershell
pytest
```

The 196 automated tests cover the guards, the confirmation flow, cancellation, pagination, model providers and translations. They run against a simulated QRadar.

| Part | Checked with |
| --- | --- |
| Read tools, web interface, chat with a local model | A QRadar test lab and the demo |
| Notes, closing and assignment | A QRadar test lab and the demo |
| ChatGPT, Claude and other services in the web chat | Automated tests with simulated responses only |

Known limits:

- Small local models make mistakes. While preparing this README, one answered a two-part question with an invented IP address. The line under its answer said that no events had been queried, which is how to spot it.
- Confirmation from third-party MCP clients works only on Windows.
- Server messages and tool descriptions are in Spanish; the web interface translates them.

## Built with

Python, the MCP Python SDK, Starlette, Uvicorn, HTTPX, the Anthropic SDK, and plain JavaScript and CSS with no front-end framework.

---

Independent project, not affiliated with or endorsed by IBM. IBM and QRadar are trademarks of International Business Machines Corporation.
