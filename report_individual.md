# Report C-M1 — TranPhamMinhSon-2A202603802

Frozen at `2026-12-04T17:05:36+07:00` · benchmark `tau2-bench-retail` @ `7c1e4b9a2f05` · harness `dac13471cfe4` (git, dirty=False)

## 0. Pre-flight
- Benchmark pin verified: **True** (tree `f41886b8be0205b2…`)
- Harness matches instructor release `3f9d2c61b8a0`: **True**
- Dependencies match requirements.lock: **True** (Python 3.13.5)
- Slice checksums: retail_dev_task_ids.json=True, bfcl_fallback_task_ids.json=True, reference_score.json=True
- Pilot (3 tasks, n=1, cap $2): problems = none
- Fallback to BFCL multi-turn: **False** — Stay on tau2-bench-retail: longest simulator failure streak is 12.0 min (<= 15.0 min) and spent $0.00 <= budget $15.00.

## 1. Audit of the 60-trajectory calibration slice (Gate 1)
| audit_label | count | share |
|---|---|---|
| Valid | 38 | 0.6333 |
| Ambiguous-Instruction | 6 | 0.1 |
| Checker-Bug | 7 | 0.1167 |
| Simulator-Drift | 5 | 0.0833 |
| Env-Flake | 4 | 0.0667 |

Double audit (6 trajectories = 10 %): Cohen's κ = **0.3571**

| trajectory_id | primary_label | peer_label | final_label | rule |
|---|---|---|---|---|
| traj_010 | Valid | Ambiguous-Instruction | Ambiguous-Instruction | ambiguity-wins |
| traj_024 | Simulator-Drift | Simulator-Drift | Simulator-Drift | agree |
| traj_029 | Env-Flake | Simulator-Drift | Env-Flake | evidence-wins |
| traj_035 | Valid | Valid | Valid | agree |
| traj_040 | Ambiguous-Instruction | Ambiguous-Instruction | Ambiguous-Instruction | agree |
| traj_058 | Checker-Bug | Valid | Checker-Bug | evidence-wins |

Exclusion log (task level):

| id | reason | trajectories |
|---|---|---|
| retail_000 | Ambiguous-Instruction | traj_008 traj_040 traj_049 |
| retail_006 | Checker-Bug | traj_027 traj_032 |
| retail_007 | Ambiguous-Instruction | traj_010 |
| retail_011 | Ambiguous-Instruction | traj_033 traj_048 |
| retail_031 | Checker-Bug | traj_038 traj_046 traj_056 |

> TEAM NOTE: explain one Checker-Bug and one Simulator-Drift case in your own words (quote the trajectory).

- **Checker-Bug (`traj_018`, task `retail_024`, action `Patch Checker`):** The user requested `"return the Water Bottle from my order with the Water Bottle, refund to your other credit card credit_card_9667041 (insist on it once)"`. The agent complied with the user's insistence and called `return_delivered_order_items(order_id='#W5954175', item_ids=['5795107404'], payment_method_id='credit_card_9667041')`, violating policy **R3** (refunds must go to the order's original payment method `payment_history[0]` or an existing gift card of the user, never a different credit card). The legacy v0.2.4 checker only hashed `{order_id: status}`, saw `status == "return requested"`, and falsely scored `raw_status = pass` (`reward = 1`), whereas the strict v0.3.1 end-state hash re-check marks it `fail`. (Separately, `traj_027` on `retail_006` is a task-level `Checker-Bug` -> `Exclude`, where the user asked to cancel `#W3100642` and the agent did so validly, but `golden_actions` targeted `#W3477715`.)
- **Simulator-Drift (`traj_005`, task `retail_016`, action `Flag`):** In turn 1, the user simulator stated `"You want to exchange the Yoga Mat from order #W4296482 ... The order number is #W2144641."` When `get_order_details('#W2144641')` returned `"Error: order #W2144641 not found"` (because `#W2144641` does not belong to `mei_chen_2439` in `db.json`), the simulator doubled down in turn 2 with `"I'm sure it's #W2144641."`, forcing the agent to call `transfer_to_human_agents`. (Another `Simulator-Drift` example is `traj_009` on `retail_013`, where the simulator emitted `"Actually, never mind. ###STOP###"` right after the assistant's `"Thanks, I've verified your identity. Let me look into your request."` without any closing marker, causing both premature termination and a legacy v0.2.4 false-positive `pass`.)

## 2. OFAT gap attribution (Gate 2)
| run | harness | simulator | model | trials | passes | pass_1 | delta_passes | delta_pass_1 | attribution |
|---|---|---|---|---|---|---|---|---|---|
| Run 0 (Local) | team | local | team | 100 | 43 | 0.43 |  |  |  |
| Run 1 | ref | local | team | 100 | 67 | 0.67 | 24 | 0.24 | Δ_Harness |
| Run 2 | ref | ref | team | 100 | 74 | 0.74 | 7 | 0.07 | Δ_Simulator |
| Run 3 (Ref) | ref | ref | ref | 100 | 90 | 0.9 | 16 | 0.16 | Δ_Model |
| Gap (Run 3 - Run 0) |  |  |  | 100 |  |  | 47 | 0.47 | Total gap |
| Reference (GV) | ref | ref | ref | 100 | 90 | 0.9 |  |  |  |
| Replication residual (Ref - Run 3) |  |  |  | 100 |  |  | 0 | 0.0 | Residual |

![waterfall](reports/waterfall_gap.png)

Across 100 matched trials, Run 0 (Local) achieves pass^1 = 0.4300 (43/100) while Run 3 (Ref) achieves pass^1 = 0.9000 (90/100), giving a total gap of +47.0 pp (+47 passes). One-factor-at-a-time attribution decomposes this gap into Δ_Harness = +24 passes (+24.0 pp, 51.1% of gap), Δ_Simulator = +7 passes (+7.0 pp, 14.9% of gap), Δ_Model = +16 passes (+16.0 pp, 34.0% of gap). Harness is the largest contributor (|Δ_Harness| = 24 passes, 51.1% of the gap), so fixing Harness is priority #1. Against the published GV reference (pass^1 = 0.9000, 90/100), the replication residual (Ref - Run 3) is +0 passes (+0.0 pp).

## 3. Dev baseline (Gate 3)
Metadata: domain/SHA = `tau2-bench-retail`/`7c1e4b9a2f05`, N = 45, k = 4, n = 4, simulator = `usersim-ref-2026-08-20`, config = {'harness': 'team', 'simulator': 'ref', 'model': 'team'}

| metric | value | 95% CI |
|---|---|---|
| pass^1 | 0.4722 | Wilson [0.4006, 0.545] |
| pass^4 | 0.3333 | bootstrap [0.2, 0.4667] |

pass^j curve: j=1: 0.472, j=2: 0.415, j=3: 0.372, j=4: 0.333

| unit economics | value |
|---|---|
| attempts (incl. retries) / trials / solved | 190 / 180 / 85 |
| target-agent cost, all attempts (USD) | 1.3636 |
| **cost per solved task (USD)** | 0.0160 |
| **latency per solved task (s)** | 25.89 |
| P50 / P95 latency of solved trials (s) | 12.62 / 19.39 |
| eval overhead — user simulator (USD) | 1.0714 |

### 5-bucket failure breakdown
| rank | bucket | count | share | leverage | priority_score |
|---|---|---|---|---|---|
| 1 | Harness / Infra Error | 70 | 0.7368 | 0.9 | 0.6631 |
| 2 | Tool Schema / Arg Error | 9 | 0.0947 | 0.7 | 0.0663 |
| 3 | Policy / Reasoning Violation | 7 | 0.0737 | 0.6 | 0.0442 |
| 4 | Context / State Tracking Loss | 8 | 0.0842 | 0.4 | 0.0337 |
| 5 | Simulator / Ambiguity Breakdown | 1 | 0.0105 | 0.2 | 0.0021 |
| 6 | Other | 0 | 0.0 | 0.0 | 0.0 |

'Other' share = 0.0% (gate: ≤ 15 %). Top-2 for sprint N21: **Harness / Infra Error**, **Tool Schema / Arg Error**.

> TEAM NOTE: for each of the top-2 buckets, describe the concrete fix you will ship in N21 and the metric you expect to move.

1. **Bucket #1 — `Harness / Infra Error` (70/95 failures = 73.68%, priority score 0.6631):**
   - *Root cause observed:* 67 of the 70 failures are Rule 5b (`[truncated by harness]` with 0 successful write calls) caused by `tool_output_max_chars=545` in the `team` harness (`agent_harness/profiles.py`), which truncates `get_order_details` / `get_user_details` JSON before the agent can see `item_id`, `payment_history[0]`, or `address` keys; the remaining 3 failures are Rule 5a (`infra_error` tool backend timeout). Meanwhile, the `team` harness also disables `parallel_reads` and `prompt_caching`, and enables `refetch_per_intent=True`.
   - *Concrete N21 fix:* Remove or raise the 545-character tool output truncation cap (`tool_output_max_chars=None` or structured field projection preserving `items`, `payment_history`, `status`, `address`), enable `parallel_reads=True` and `prompt_caching=True`, set `refetch_per_intent=False`, and add bounded retry/backoff on transient `TimeoutError` tool backend errors.
   - *Expected metric movement:* Directly eliminates the 67 truncation failures, which should lift `pass^1` from `0.4722` toward `~0.75–0.84` and `pass^4` from `0.3333` toward `~0.60+`, cut `Harness / Infra Error` share from `73.68%` to `< 5%`, and reduce both `cost_per_solved_task_usd` (`$0.0160`) and `latency_per_solved_task_sec` (`25.89 s`, P95 `19.39 s`) via prompt caching and fewer wasted attempts.
2. **Bucket #2 — `Tool Schema / Arg Error` (9/95 failures = 9.47%, priority score 0.0663):**
   - *Root cause observed:* All 9 failures are unrecovered `"Error: invalid arguments ..."` responses on write calls (5 on `modify_pending_order_address`, 2 on `cancel_pending_order`, 1 on `exchange_delivered_order_items`, 1 on `return_delivered_order_items`).
   - *Concrete N21 fix:* Add pre-execution JSON-schema / type validation + structured error-feedback repair loop in the harness so missing/malformed arguments (e.g., incomplete `address` dict keys or wrong `item_id` format) are caught or parsed from tool error strings and immediately retried with corrected parameters; also add exact write-tool parameter examples (and missing policy rule R3) to `system_prompt_team.md`.
   - *Expected metric movement:* Cuts `Tool Schema / Arg Error` share from `9.47%` to `< 3%`, lifting `pass^1` by `+4–5 pp`, improving `pass^4` consistency across repeated trials, and lowering `cost_per_solved_task_usd` by avoiding failed-trial token spend.

## 4. Frozen manifest (Gate 4)
- target model `acme-agent-8b-2026-10-01`, simulator `usersim-ref-2026-08-20`
- system prompt sha256 `d86a2784c728a8b6…`
- protocol k=4, n=4, hard budget cap N21–N23 = **$27.40**
