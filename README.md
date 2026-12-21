# AXIOM-PLE — evidence-led engineering agent

**Development candidate, not a qualified Kaggle submission.** No PLE dev-set
score is claimed. The target is Google's Physical-Engineering's Last Exam.

## Approach

The model works in the isolated task container via the official WebSocket
protocol. AXIOM separates *engineering work* from a bounded, fresh-context
review, activated only when task complexity or numerical evidence warrants it.
The reviewer receives the original task, a candidate summary, and bounded
evidence references, not the worker's full reasoning trace. It can inspect and
repair actual deliverables; it does not have access to graders or answers.

```mermaid
flowchart TD
    T[Task instruction and authorized task files] --> W[Worker: evidence and constraints]
    W <--> E[Task shell and MCP tools]
    W <--> C[Deterministic quantity and format checks]
    W --> L[Bounded evidence ledger]
    W --> D[Candidate deliverables]
    L --> G{Review warranted and time remains?}
    D --> G
    G -- no --> F[Honest final summary and done]
    G -- yes --> R[Fresh-context reviewer]
    R <--> E
    R <--> C
    R --> F
```

Features: dimensional conversion and hard-constraint margin checks (Pint),
format-aware artifact checks, PDF/image page rendering when model and task
support it, evidence and assumption tracking, recovery from repeated identical
tool results, deadline-aware streaming/retries and context compaction. All
task material remains session-local; no custom transcript persistence. The
format checks do not establish physical feasibility; the reviewer must verify
actual equations, source inputs, constraints and outputs.

### Provenance

`baseline.py` and `taskbridge.py` derive from Google's Apache-2.0
`sample_submissions/custom-openai` at PLE commit
`5cf736f8b6e6f28eea71cae52de0c3bedaa88fa2`. Modifications are limited to
privacy-safe logging and avoiding a top-level cache marker on multimodal
messages. AXIOM-specific code lives in `harness.py`, `engineering.py`,
`task_inspect.py`, and `task_render.py`. All code is Apache-2.0; original
copyright notices are preserved. The competition source repository is
https://github.com/google-research/ple.

## Reproduce

Install the pinned runtime dependencies, then run the synthetic tests:

```sh
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

Official qualification requires Linux (WSL 2 on Windows), Docker Desktop
configured for sufficient CPU/memory/disk, `uv`, Harbor 0.20.0 plus websockets,
authorized access to the gated Hugging Face PLE development dataset, a usable
model endpoint, and a judge. Read the actual latest Kaggle rules before
exporting final artifacts. Keep `HF_TOKEN`, judge credentials, and model keys
in a local environment outside this entry; never commit them.

On the development Windows machine, `experiments/bootstrap_wsl.sh` can be
run manually from a WSL 2 Linux terminal once Docker Desktop WSL integration
is enabled. It sets up a separate Linux-native checkout and performs only
environment preparation and schema validation; it does not make paid API calls.

From a Linux/WSL terminal in the official kit repository:

```sh
uv tool install harbor==0.20.0 --with websockets
uv run hf auth login
uv run python -m kit validate ../axiom-ple
uv run python -m kit check ../axiom-ple --env-file local.env --cancel-test
uv run python eval/run.py ../axiom-ple --env-file local.env
uv run python -m kit artifacts ../axiom-ple
```

`local.env` here is an operator-owned file outside the entry. Do not put a real
key in this repository. Local sponsored-model calls are normally billed to the
participant's cloud project; free local model evaluation needs a local
`openai-compatible/<actual-model>` variant and a reachable authenticated model
endpoint (see PLE `docs/local-models.md`). No paid model calls are authorized
by default. Gemini 4 Carbon is a **provisional** Stage 2 model selection, not a
measured choice; the final target must be selected based on real experiments.

### Controlled experiments

The `AXIOM_MODE` switch supports four modes:

* `baseline`: upstream generic tool-agent loop (privacy logging changes only).
* `plan`: engineering workflow prompt, without specialized tools or review.
* `ledger`: engineering tools and ledger, without fresh-context review.
* `full`: engineering tools, ledger, and selective independent-context review.

Create separate variants with `experiments/make_variant.py` from the
pre-artifact commit. Use the same model, judge and selected task IDs when
comparing modes. Run variants with `--no-export`; never hand-author or alter
official artifacts. Match the task set and judge across model comparisons too.
For lower budgets vary `--max-turns`, `--audit-turns` and output-token caps.
Use the actual `eval/run.py` reports with `experiments/compare.py` to create
score-versus-runtime (runtime is a compute proxy) and failure breakdown figures.
Manually classify observed failures with evidence rather than guessing causes
from scores. The comparison script rejects incomplete/mismatched measurements.

## Submission readiness

- [x] Standalone harness with license, YAML and Python entrypoint.
- [x] Synthetic regression tests and direct schema validation.
- [ ] Official Docker check, smoke and MCP tests.
- [ ] Actual 29-task development runs, two models, controlled ablations.
- [ ] Official artifact export, integrity and reproducibility checks.
- [ ] Real score-vs-cost and failure figures; rubric-compliant writeup.
- [ ] Single qualifying commit pushed to GitHub and writeup submitted on Kaggle.

No benchmark results, task answers, or artifacts are manufactured or hardcoded.
