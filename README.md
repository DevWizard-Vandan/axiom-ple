# AXIOM-PLE — evidence-led engineering agent

**Development candidate, not a qualified Kaggle submission.** No complete PLE
dev-set score is claimed. The target is Google's Physical-Engineering's Last Exam.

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

### Local development experiment (2026-12-21)

With the official evaluator running on WSL 3.0.5 / kernel 6.18.58.1, the
original full-mode Qwen3.5 4B variant completed `wind-diaphragm-shear` in
191 seconds. The measured score was 0.000, with no usable output files.
The trajectory contained repeated discovery and brief reads, empty model
compaction notes, 17 model requests, 221,776 cumulative prompt tokens and
5,259 completion tokens. This is a measured, one-task development result,
not a submission result or a score for the sponsored model.

`experiments/run_dev_v2_wsl.sh` creates a distinct, source-hashed local
snapshot. It retains the same downloaded model weights in a new 16,384-token
Ollama context configuration, uses bounded rolling context without extra
summary calls, preserves the read task brief and ledger, limits large tool
results, schedules progress checkpoints and provides up to two bounded
recoveries when a final explicitly reports missing deliverables. The worker
budget is enlarged to 90 turns with 12 reviewer turns (within that total),
and up to 4096 output tokens per call. The official evaluation path remains
unchanged, `--no-export` is retained, and there are no paid API calls.
This intentionally changes several parameters at once to diagnose the
failure; any score change is not a clean individual-component ablation.
V2 also measured 0.000, with no deliverables, in 586 seconds: 91 model
requests, 823,945 input tokens and 21,432 output tokens. The 16,384-token
context was confirmed by `ollama ps` at 100% GPU. The run reached its 90-turn
worker budget while still extracting inputs and repeatedly encountering parser
errors. This is evidence against spending more time on this 4B configuration.

### V3: source inspection, artifact contract, and stronger development model

`experiments/run_runpod_wsl.sh` prepares a distinct local-only GLM-5.3
experiment against RunPod's documented public OpenAI-compatible Model API.
It requires an operator-owned API key and confirmation of eligible credits;
it does not launch persistent GPUs or use Vertex AI. The script validates
streamed function calls and their tool-result round-trip before proceeding
to the official kit check and a
single deterministic-check dev task. A conservative per-session model-cost
guard uses the documented $0.77/M input and $2.42/M output full rates, with
extra reservation for unknown-usage calls. The $4 guard is an estimate,
not a provider billing cap; the synthetic probe and kit checks are separate
requests. No dev judge calls are made by this launcher. Prior local scores
are preserved; the new variant's performance has not yet been measured.
Use `experiments/run_runpod_wsl.sh --probe-only` to make just the two
synthetic requests and check promotional-credit eligibility in RunPod billing
before starting the longer experiment. No GPU pod is launched.
New GLM-5.3 local variants also cap attempted model requests (including
retries) at 180 and use a 45-minute model-call window; tool execution and
evaluator teardown may add time. V4 uses medium reasoning and a 4096-token
output ceiling. A 240-second single-call watchdog closes slow streams; the
first timeout permits one retry at low reasoning and a 2048-token ceiling,
and the second blocks further paid requests. Three consecutive truncated
responses without tool actions also end the local run. Provider-side billing
may continue for already-started requests after client cancellation.
V4's first measured run reached 0.000 (no exported files); its recorded
stop condition was three consecutive length-limited replies without tools.
V5 starts with low reasoning and 6144 output tokens, probes required tool
choice before any benchmark, and recovers a truncated no-tool reply by
discarding the partial turn, using low reasoning with an 8192-token ceiling,
and requiring a concrete tool action. It targets a 24000-token rolling
context and tells the agent the actual shorter local time window. The
240-second watchdog and three-strike stop still apply. V5 scored 0.000 on the same task after 2,603 seconds. The DXF source inspector supports
paginated model-space layer/type inventories, label text, raw line and
polyline coordinates, block references and approximate geometry bounds.
Block-local coordinates and OCS versus WCS caveats are preserved; this
extractor does not infer engineering dimensions or design correctness.
Its synthetic DXF tests use the optional ezdxf parser, also required in
task containers for DXF inspection.
Exact unchanged read-only action cycles
trigger two recovery prompts, then a truthful stop if they persist. These
heuristics are not proof of engineering progress or correctness. The harness
emits numeric/status-only local progress lines; `monitor_run_wsl.sh` reads
them from the participant-owned serve container without touching task inputs,
grading internals or API credentials.

`experiments/run_gemini_free_wsl.sh` provides a zero-paid-spend path for an
AI Studio project with billing disabled. It allowlists `gemini-4-hydrogen`
(also a sponsored competition model) and `gemini-helium` (local only).
The default `probe` mode makes two synthetic calls, checks streaming tool
calls and a tool-result round-trip, and sends no benchmark data. Use
`diagnose` after a provider-side HTTP 503: it compares native and
OpenAI-compatible minimal generation, checks model metadata, and tries Helium
only if Hydrogen is not usable. There are at most four generation requests,
with 16-second spacing and no retry after billing, authentication, quota, or
network errors. Provider messages and credentials are not printed. The `check`
mode adds official synthetic Docker checks. `dev` mode is opt-in only after
confirming the selected development task can be shared under Google's unpaid
service data-use terms and the dataset/competition terms. The key is entered
without echo, kept in a temporary private file outside the checkout, and
removed when the launcher exits. The local dev agent paces requests at 16
seconds, allows up to 45 attempted calls per session and stops on HTTP 429;
the probe and kit checks have separate calls. Account-level limits are shown
in AI Studio, not guaranteed by this launcher. No Vertex calls, automatic
paid fallback, judge calls or artifact export are included. These are local
experiments, not qualification or submission artifacts.

The task-specific artifact contract is derived by the agent from its live
instruction, not from task IDs or grading files. `set_deliverables` stores
explicit paths and required ZIP members, and `verify_deliverables` checks
their existence before finishing. `inspect_source` uses bounded format-aware
reads of actual project inputs, with no task-specific answer logic.
Both tools run through the official task protocol. The eventual sponsored
model selection should be benchmarked independently; GLM-5.3 public API is
not an eligible Kaggle submission model.

### Provenance

`baseline.py` and `taskbridge.py` derive from Google's Apache-2.0
`sample_submissions/custom-openai` at PLE commit
`5cf736f8b6e6f28eea71cae52de0c3bedaa88fa2`. Modifications are limited to
privacy-safe logging and avoiding a top-level cache marker on multimodal
messages. AXIOM-specific code lives in `harness.py`, `engineering.py`,
`task_inspect.py`, `task_render.py`, `task_source.py`, and `task_contract.py`. All code is Apache-2.0; original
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

## Development status (2026-12-22)

The V6 RunPod development variant passed the local kit build, model proxy,
WebSocket, smoke, MCP and cancellation checks. At turn 120, the registered
output was still absent or empty. The wind-diaphragm-shear trial finished in
2,589 seconds with a score of 0.000 and zero captured deliverable files.
The directory preparation change below has only been tested offline. This
repository tracks the source used to generate variants. The root manifest
uses a provisional sponsored model. Local RunPod runs do not qualify it.

## Submission readiness

- [x] Standalone harness with license, YAML and Python entrypoint.
- [x] Synthetic regression tests and direct schema validation.
- [ ] Run the official kit check on the sponsored entry and obtain `ready to submit`.
- [ ] Generate and review dev artifacts across the 29 tasks.
- [ ] Project research goal: compare two models and run controlled ablations.
- [ ] Official artifact export, integrity and reproducibility checks.
- [ ] Real score-vs-cost and failure figures; rubric-compliant writeup.
- [ ] Single qualifying commit pushed to GitHub and writeup submitted on Kaggle.

No benchmark results, task answers, or artifacts are manufactured or hardcoded.


### V7 local ZIP generation

The V5 wind run stopped on a budget guard. All 14 recorded checks found
the registered archive absent or empty. The capture report lists no skipped
files or capture errors. The specific budget and state of scratch files
remain uncertain.

The V6 audit recorded 15 waiting checkpoints and 11 direct write actions.
None of those actions targeted staging. The last check lacked all five
registered members. The provider/deadline stop did not identify which
condition ended the run. V7 packaged its first member at turn 86. The local wind trial
finished in 2,592 seconds with a score of 0.000. The kit exported the
task without a refusal. The 10,681-byte archive contained a workbook and
Markdown file. Three registered members were missing (PDF, DXF and
another workbook). The last generator exited without leaving a nonempty
output at the expected path. The audit cannot identify which member
that generator targeted or establish the reason for the zero score.

### V8 local generator repair

V8 has only been tested offline. The harness keeps the last failed
generator in memory so repair_member can replace a unique fragment or
append a missing save call. The original ZIP survives a failed generator.

The RunPod launcher enables AXIOM_STAGE_ZIP for V8. Register exact member
names from the task in set_deliverables. Registration now prepares the stage and nested member directories and
reports the result. ZIPs without named members require manual packaging.
The returned stage directory is
for genuine requested files only. Keep scratch programs elsewhere. Use
checkpoint_zip after generating files with shell tools. Direct writes to
stage also trigger packaging. Periodic file checks retry packaging, with
a CRC read-back and atomic replacement. Unrecognized existing archives
are preserved. Partial archives are marked incomplete in the checks.
The harness verifies ZIP structure only. An agent must still review the
engineering content and ensure the registered member list is complete.
Every six worker turns, when a checkpoint reports missing members, the
agent can generate one member, record a specific blocker, or correct its
registration. The full tool set returns the next turn. The build_member
tool runs Python in the task container for up to 45 seconds. Save the
requested file to the predefined Path named OUT. The AXIOM_OUTPUT
environment variable also remains available. A successful nonempty
output replaces the staged member and triggers packaging. Scratch writes
no longer postpone this prompt.
