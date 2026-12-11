# Task: Multi-Module Workflow Runner DAG, Concurrent Quotas, Exclusive Locks, Cooperative Cancel & Checksummed Resume

You are working on a pure-Python (`stdlib + pytest`) workflow runner package under `src/workflow/`.
Inspect all 12 starter files and `tests/test_cli_compat.py` first, then refactor and extend the runner to support the requirements below while **strictly preserving backward compatibility** with the existing CLI flags and JSON output schema.

## Requirements

1. **DAG Resolution, Conditional Branching & Join Policies (`src/workflow/dag.py`, `src/workflow/executor.py`)**
   - Validate all `depends_on` references (`UnknownDependencyError(ValueError)`) and detect cycles (`CycleError(ValueError)`).
   - `StepDef.join_policy`: `"all_success"` (default), `"all_done"`, `"any_success"`.
   - `StepDef.when`: evaluated once dependencies satisfy `join_policy`; if `False`, step transitions to `"skipped"`.

2. **True Concurrent Execution, Priority, Tag Quotas & Exclusive Resource Locks (`src/workflow/scheduler.py`, `src/workflow/executor.py`)**
   - `StepDef` has `priority`, `tags`, and `exclusive_resources: tuple[str, ...] = ()`.
   - `WorkflowRunner` executes ready steps concurrently (`ThreadPoolExecutor`), strictly enforcing:
     - total `"running"` steps `<= max_concurrency`,
     - for each tag `t` in `tag_quotas`, running steps with tag `t` `<= tag_quotas[t]`, and
     - **exclusive resource locks**: no two concurrently `"running"` steps may share any resource name in `exclusive_resources`.

3. **Selective Retries, Timeout, Cooperative Cancellation & Fault-Isolated LIFO Compensation (`src/workflow/retry.py`, `src/workflow/state.py`, `src/workflow/executor.py`)**
   - `StepDef.retry_on: tuple[type[Exception], ...] | None = None`: if set, only retry when the raised exception is an instance of `retry_on`; non-matching exceptions fail immediately on attempt 1.
   - `StepDef.timeout_seconds: float | None = None`: per-attempt timeout.
   - **Cooperative Cancellation**: `WorkflowRunner.run(..., cancel_event: threading.Event | None = None)`. Step `fn` may accept `(outputs)` or `(outputs, cancel_event)` (inspect signature). When `cancel_event` is set externally (or on failure with `cancel_on_failure=True`), do not start new pending steps, mark pending steps `"cancelled"`, wait for in-flight steps, and run LIFO `compensate` handlers (fault-isolated: `"compensation_failed"` on exception, continuing remaining compensations).
   - Final status: `"failed"` if any step is `"failed"` or `"compensation_failed"`, `"cancelled"` if any step is `"cancelled"` without failure (or external cancel), `"completed"` otherwise.

4. **Checksummed Checkpoint Persistence & Crash Resume (`src/workflow/store.py`, `src/workflow/executor.py`)**
   - `CheckpointStore.save(state)` writes a SHA-256 `checksum` field over the canonical JSON payload (`run_id`, `completion_order`, `events`, `steps`).
   - `CheckpointStore.load()` / `WorkflowRunner.resume()` validates `checksum` if present (raising `CheckpointCorruptedError(ValueError)` on tamper), while remaining backward compatible with checkpoints lacking `checksum`.

5. **CLI & JSON Backward Compatibility (`src/workflow/cli.py`, `src/workflow/formatter.py`)**
   - Keep `run <spec.json> --format json [--checkpoint <path>]` and add `resume <checkpoint.json> <spec.json> --format json`, plus `--max-concurrency N` and `--tag-quota tag=N`.
   - Preserve exact top-level JSON keys: `run_id`, `status`, `steps` (`{id: {status, attempts, output}}`), `events`.

## Verification
Run `pytest -q` to verify your implementation. `tests/test_cli_compat.py` must continue to pass.
