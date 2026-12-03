
<div align="center">

# GUARDIAN

### THE FIREWALL AGAINST VIBE CODING.

**AI agents write code. Guardian makes sure they don't quietly destroy it.**

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![License](https://img.shields.io/badge/License-TBD-lightgrey?style=flat-square)](#)
[![Status](https://img.shields.io/badge/Status-Experimental-orange?style=flat-square)](#)

<br>

*Let AI build. Don't let it break.*

</div>

---

## What is Guardian?

Guardian is an independent code integrity layer designed to detect, investigate, and help prevent software regressions introduced by AI coding agents.

Modern AI agents can generate impressive amounts of code. But generating code is not the same as preserving software integrity.

A seemingly harmless change can silently remove important conditions, weaken tests, introduce architectural violations, duplicate existing implementations, or fundamentally alter established behavior.

Guardian approaches this problem differently.

Instead of trusting the agent to evaluate its own work, Guardian independently analyzes changes against a known Git baseline.

**Its job is not to write better code. Its job is to make sure new code doesn't make existing software worse.**

## The Architecture

```text
              AI CODING AGENT
                     |
                     v
             +---------------+
             |    GUARDIAN   |
             +---------------+
                     |
             Independent Analysis
                     |
          +----------+----------+
          |          |          |
          v          v          v
       Structure  Behavior  Architecture
          |          |          |
          +----------+----------+
                     |
                     v
              VERDICT ENGINE
                     |
             +-------+-------+
             |               |
             v               v
            PASS            RISK
             |               |
             v               v
          Continue       Investigation
                             |
                             v
                     Deterministic Repair
                             |
                             v
                       Verification
```

## Core Capabilities

### 01 — Structural Integrity

Analyzes changes between a Git baseline and the current working tree.

- Removed functions and symbols.
- Weakened assertions.
- Removed tests.
- Incompatible direct calls.
- Increased structural duplication.
- New import cycles.
- Forbidden architectural dependencies.
- Suspicious complexity growth.

### Structural Entropy

Signals of decay a change adds relative to its baseline (existing debt is not reported again).
They are heuristics: policy decides what they mean, by default they ask for a fix.

- Near-duplicates of existing functions instead of reuse (literal values and local names are
  abstracted; configuration variants and test code are not counted).
- New definitions nothing uses, and definitions the change leaves without production callers.
- New functions and classes that only forward their arguments to repository code.
- A cohesive module gaining a group of definitions that shares nothing with what it already does.
- A foundation module (others depend on it, it depends on none) starting to depend on a less
  used module.

### 02 — Control-Flow & Dependency Analysis

Guardian builds approximate structural representations of Python programs.

- Control-flow relationships.
- Data dependencies.
- Control dependencies.
- Changed and missing operations.
- Dependency-based grouping of modifications.

The analysis is conservative and does not claim complete semantic equivalence.

### 03 — Behavioral Analysis

Includes a bounded interpreter for a restricted subset of Python.

It can compare supported functions without executing arbitrary source code.

- Bounded input generation.
- Restricted expression evaluation.
- Comparison of observable results.
- Explicit handling of unsupported constructs.
- Execution budgets and safety limits.

### 04 — Deterministic Repair

Guardian can attempt to restore certain deleted safeguards from a Git baseline.

Supported operations include narrowly matched restoration of:

- Deleted guards.
- Simple assignments.
- Selected dependent code regions through repair previews.

Repairs are subject to structural checks and optional regression verification.

Ambiguous transformations are rejected rather than guessed.

### 05 — AI Agent Supervision

`guardian run` supervises a coding agent (Codex or Claude Code; the core takes any command
that accepts a prompt).

1. Fix the starting state: a clean worktree at `HEAD`, verified by an explicit command.
2. Run the agent, then judge the accumulated change against the starting state with the same
   analysis as `guardian check` (structure, behavior, quality gates, policy, new Ruff issues).
3. Restore removed safeguards only when the verification command proves the repair.
4. Give the agent concrete feedback: each problem with why it matters and what to do, plus
   what was resolved, what remains and what is new since its previous attempt.
5. Re-check after every correction, within a bounded number of attempts and time per attempt;
   stop early when an attempt makes no progress.

The agent is judged by the policy it started with: it cannot accept its own deviations or
loosen the policy. Guardian never discards work: the agent's changes stay in the worktree for
review, and the run record is kept in `.git/guardian/run.json`.

---

## Installation

**Requirements**

- Python 3.11+
- Git
- Optional: Ruff and pytest
- Codex CLI or Claude Code CLI for agent integration

```bash
git clone https://github.com/Bohdan-Fursa/Guardian.git
cd Guardian

python -m venv .venv
source .venv/bin/activate

pip install -e ".[dev]"
```

## Usage

### Repository inspection

```bash
guardian snapshot
```

### Check changes

```bash
guardian check
```

Strict verification:

```bash
guardian check --strict
```

### Full repository audit

```bash
guardian audit --strict
```

### Structural diff

```bash
guardian diff --base HEAD
```

### Repair preview

```bash
guardian repair --dry-run
```

Apply supported repairs:

```bash
guardian repair --apply
```

### Behavioral comparison

```bash
guardian behavior before.py after.py function_name
```

### Dependency analysis

```bash
guardian pdg before.py after.py function_name
```

### Run an AI coding agent

```bash
guardian run codex   # or: claude \
    --retries 3 \
    --agent-timeout 1800 \
    --verify "python -m pytest -q" \
    --timeout 60 \
    "Implement the requested feature"
```

### Claude Code integration

Guardian runs inside Claude Code through hooks written to the project's
`.claude/settings.local.json` (never to `~/.claude`):

- **SessionStart** fixes the starting state, including your uncommitted work, and runs the
  verification command once so that failures that already exist are not blamed on Claude.
- **PostToolUse** (Edit, Write, MultiEdit, NotebookEdit) reports problems in the file just
  edited, once each, while Claude is still working.
- **Stop** reviews the whole change of the session; problems keep Claude working, for at most
  `--retries` correction rounds per prompt and only while it makes progress.
- **UserPromptSubmit** gives each prompt its own correction budget.

The analysis, policy and feedback are the same as for `guardian check` and `guardian run`.
`--no-repair` stops Guardian from restoring removed safeguards itself; it then only reports.

---

## Using Guardian on your project

Install Guardian once, in its own environment, so your project's dependencies stay untouched:

```bash
git clone https://github.com/Bohdan-Fursa/Guardian.git ~/tools/guardian
python3 -m venv ~/tools/guardian/.venv
~/tools/guardian/.venv/bin/pip install -e "$HOME/tools/guardian[dev]"   # dev adds Ruff
```

In the project (a Git repository; use its own interpreter for the verification command):

```bash
cd /path/to/your/project
~/tools/guardian/.venv/bin/guardian check                     # what Guardian sees right now
~/tools/guardian/.venv/bin/guardian hooks install \
    --verify "/path/to/your/project/.venv/bin/python -m pytest -q" \
    --timeout 300 --retries 3                                 # add --no-repair to only report
claude                                                        # work as usual
```

After the session:

```bash
~/tools/guardian/.venv/bin/guardian check --base <commit before the session>
~/tools/guardian/.venv/bin/guardian hooks uninstall           # removes only Guardian's hooks
```

Without Claude Code hooks, an agent can be supervised end to end with `guardian run`
(requires a clean worktree):

```bash
~/tools/guardian/.venv/bin/guardian run claude --verify "python -m pytest -q" "<task>"
```

---

## Safety Principles

| Principle | Implementation |
|---|---|
| Independence | Analysis is performed outside the coding agent |
| Traceability | Changes are compared against a Git baseline |
| Conservatism | Ambiguous repairs are rejected |
| Verification | Explicit regression checks |
| Bounded execution | Analysis and retry budgets |
| Transparency | Incomplete analysis is reported as unknown |

### Verdicts

Strict checks use explicit exit codes:

| Exit code | Meaning |
|---|---|
| `0` | PASS |
| `1` | RISK or BLOCK |
| `2` | Incomplete analysis or execution error |

Incomplete coverage takes precedence over a displayed risk verdict.

Machine-readable output for other tools and agents: `guardian check --format json`.

### Policy

Analyses report what changed; `guardian.toml` decides what that means for the repository.
By default an explicit `forbid` rule blocks and every other degradation asks for a fix.

```toml
[[forbid]]                      # architecture rule: source must not import target
source = "src/domain/*.py"
target = "src/infra/*.py"

[policy]                        # code or glob -> allow | report | feedback | deny
"call_removed" = "report"
"*_growth" = "feedback"

[[accept]]                      # one concrete deviation, identified by its fingerprint
code = "validation_removed"
fingerprint = "75bd8686ee67ecf8"  # printed next to the finding
reason = "negative prices are now refunds"
```

**Trust.** A change is judged by the policy of its baseline revision, never by the policy it
brings along. Loosening the policy in a change (removing a rule, relaxing an action, adding an
acceptance) is itself reported as `policy_weakened`. `guardian run` additionally refuses any
policy change made by the agent, whatever the policy says.

**Acceptance is not an exemption.** A fingerprint covers the finding and the exact resulting
code it points at, so further degradation of the same function is reported again. Once the
change is committed the entry stops matching and is reported for removal.

### Degradation corpus

`corpus/` holds realistic degradation scenarios with the findings Guardian should report,
including pinned known gaps. It drives the tests and `guardian benchmark`
(per-detector precision and recall).

---

## Current Limitations

Guardian is experimental and actively evolving.

- Python-focused analysis.
- No general semantic equivalence proof.
- No complete program-wide alias or control-flow analysis.
- No guarantee of detecting every behavioral regression.
- Automatic repair is deliberately limited.
- AI agent integration supports Codex and Claude Code.

Guardian is intended to complement existing tests, linters, code review, and CI pipelines — not replace them.

---

## Project Direction

The long-term objective is to develop an independent verification and integrity layer for AI-assisted software engineering.

Two fundamental capabilities drive the project:

**DETECTION**

Identify structural and behavioral degradation before it becomes part of the codebase.

**REPAIR**

Use deterministic, verifiable transformations to restore supported functionality without relying on another AI-generated guess.

The broader idea is to move beyond the assumption that an AI-generated implementation is correct simply because it compiles or passes its tests.

---

<div align="center">

### GUARDIAN

**YOU SHALL NOT PASS!**

*The firewall against vibe coding.*

</div>
