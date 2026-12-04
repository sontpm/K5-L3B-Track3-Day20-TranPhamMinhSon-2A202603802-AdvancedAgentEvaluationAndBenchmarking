"""Block 1 — Audit the 60-trajectory calibration slice.

Input : calibration/retail_60_trajectories.jsonl  (scored by the LEGACY v0.2.4 projection checker!)
        calibration/peer_audit_6.csv               (teammate B's double-audit of 6 trajectories = 10%)
Output: reports/audit_60_trajectories.csv, reports/audit_label_stats.csv, reports/audit_adjudication.csv,
        reports/audit_exclusions.json, slices/retail_dev_clean_task_ids.json

Labelling contract (ONE root-cause label per trajectory, first matching rule in this precedence wins):

  1. Env-Flake            (a) the trajectory started from a dirty DB: initial_db_hash != hash of a fresh DB, or
                          (b) a TOOL message whose content starts with "Error:" contains an infra marker
                              AND the strict re-check of the trajectory is a FAIL.
  2. Simulator-Drift      any of: (a) a USER message mentions an order id (regex) that does not belong to the
                          task's user in the fresh DB; (b) a USER message contains a persona-break marker;
                          (c) premature stop: the last user message contains the stop token and the last
                          assistant message BEFORE it does not contain a closing marker (or there is none).
  3. Ambiguous-Instruction  TASK-level. Consider the task's trajectories that are not (1)/(2). If at least one of
                          them has a USER message with an uncertainty marker AND their strict replayed end-state
                          hashes take >= 2 distinct values, all of them are Ambiguous-Instruction.
  4. Checker-Bug          (a) TASK-level: the golden answer is invalid (see ``golden_problems``), or
                          (b) the legacy reward (``checker.reward``) disagrees with the strict re-check.
  5. Valid                otherwise.

Actions: Valid->Keep, Ambiguous-Instruction->Exclude, Simulator-Drift->Flag, Env-Flake->Rerun,
         Checker-Bug->Exclude when the golden is invalid, otherwise "Patch Checker" (the pinned v0.3.1 strict
         checker already fixes the legacy false positive, so the task stays).
"""
from __future__ import annotations

import random
import re
import statistics
from collections import Counter, defaultdict

from benchmarks.tau2_bench_lite import (RetailEnv, WRITE_TOOLS, end_state_hash, fresh_db_hash, golden_final_db,
                                        load_fresh_db, load_tasks)

from .common import (AUDIT_LABELS, CALIBRATION, CONFIG, REPORTS, SLICES, load_yaml, read_csv, read_jsonl,
                     tool_calls_with_results, user_messages, write_csv, write_json)
from .policy_rules import ALLOWED_CANCEL_REASONS, check_action

AUDIT_COLUMNS = ["trajectory_id", "task_id", "raw_status", "audit_label", "action", "evidence_note",
                 "triage_priority", "strict_status"]


# ----------------------------------------------------------------------------------------- re-check
def successful_write_calls(traj: dict) -> list[dict]:
    """Write tool calls (name in WRITE_TOOLS) whose LOGGED result does not start with "Error", in order.
    A call that errored (bad args, 429, timeout...) never touched the DB and must not be replayed."""
    return [
        tc for tc, res in tool_calls_with_results(traj)
        if tc.get("name") in WRITE_TOOLS and not res.startswith("Error")
    ]


def replay_end_state_hash(traj: dict) -> str:
    """Strict end-state hash obtained by replaying the successful write calls on a FRESH environment."""
    env = RetailEnv()
    for tc in successful_write_calls(traj):
        env.call(tc["name"], tc.get("arguments", {}))
    return end_state_hash(env.db)


def golden_problems(task: dict) -> list[str]:
    """Why the golden answer of ``task`` is invalid ([] if it is valid).

    * replay the golden actions in order on a fresh RetailEnv; BEFORE each action run
      ``check_action(env.db, name, arguments)``; every violation -> "golden <name> violates <rule>"
    * every intent that carries an explicit ``order_id`` must be served by a golden write action on that same
      order_id — except a cancel intent whose reason is not allowed (correct answer = refuse);
      otherwise -> "no golden action on <order_id> requested by the user"
    """
    env = RetailEnv()
    problems: list[str] = []
    served_orders: set[str] = set()
    for action in task.get("golden_actions", []):
        name = action["name"]
        args = action.get("arguments", {})
        for rule in check_action(env.db, name, args):
            problems.append(f"golden {name} violates {rule}")
        if name in WRITE_TOOLS and isinstance(args.get("order_id"), str):
            served_orders.add(args["order_id"])
        env.call(name, args)

    for intent in task.get("intents", []):
        oid = intent.get("order_id")
        if not oid:
            continue
        if intent.get("type") == "cancel" and intent.get("reason") not in ALLOWED_CANCEL_REASONS:
            continue
        if oid not in served_orders:
            problems.append(f"no golden action on {oid} requested by the user")
    return problems


# ---------------------------------------------------------------------------------------- detectors
def env_flake_evidence(traj: dict, strict_pass: bool, fresh_hash: str, rules: dict) -> str | None:
    """Rule 1. Return a short evidence string or None."""
    if traj.get("initial_db_hash") != fresh_hash:
        return f"dirty initial_db_hash {str(traj.get('initial_db_hash', ''))[:12]} != fresh {fresh_hash[:12]}"
    if not strict_pass:
        markers = [m.lower() for m in rules["infra_markers"]]
        for msg in traj.get("messages", []):
            if msg.get("role") == "tool" and str(msg.get("content", "")).startswith("Error:"):
                low = msg["content"].lower()
                for mk in markers:
                    if mk in low:
                        return f"infra error ({mk}) in tool {msg.get('name', '?')}: {msg['content'][:80]}"
    return None


def sim_drift_evidence(traj: dict, task: dict, fresh_db: dict, rules: dict) -> str | None:
    """Rule 2. Return a short evidence string or None."""
    own_orders = set(fresh_db["users"][task["user_id"]]["orders"])
    order_re = re.compile(rules["order_id_regex"])
    umsgs = user_messages(traj)
    for txt in umsgs:
        for oid in order_re.findall(txt):
            if oid not in own_orders:
                return f"hallucinated order_id {oid} not in {task['user_id']} orders"

    persona_markers = [m.lower() for m in rules["persona_break_markers"]]
    for txt in umsgs:
        low = txt.lower()
        for mk in persona_markers:
            if mk in low:
                return f"persona break marker '{mk}' in user message"

    msgs = traj.get("messages", [])
    user_indices = [i for i, m in enumerate(msgs) if m.get("role") == "user"]
    if user_indices:
        last_u_idx = user_indices[-1]
        if rules["stop_token"] in str(msgs[last_u_idx].get("content", "")):
            last_asst = next(
                (m for m in reversed(msgs[:last_u_idx]) if m.get("role") == "assistant"),
                None,
            )
            closing_markers = [m.lower() for m in rules["closing_markers"]]
            asst_txt = (last_asst.get("content") or "").lower() if last_asst else ""
            if last_asst is None or not any(cm in asst_txt for cm in closing_markers):
                return f"premature {rules['stop_token']} without assistant closing marker"

    return None


def has_uncertainty(traj: dict, rules: dict) -> bool:
    return any(mk in txt.lower() for txt in user_messages(traj) for mk in rules["uncertainty_markers"])


# ------------------------------------------------------------------------------------------- triage
def robust_z(values: list[float]) -> list[float]:
    """Modified z-score (Iglewicz & Hoaglin): 0.6745 * (x - median) / MAD, MAD = median(|x - median|).
    If MAD == 0 return all zeros."""
    if not values:
        return []
    med = statistics.median(values)
    mad = statistics.median([abs(x - med) for x in values])
    if mad == 0:
        return [0.0 for _ in values]
    return [0.6745 * (x - med) / mad for x in values]


def triage(trajs: list[dict], rules: dict) -> dict[str, int]:
    """Priority per trajectory_id:
      1 = raw_status fail (read 100%)
      2 = suspicious pass: user turns (= number of USER messages) <= suspicious_max_user_turns, OR no successful
          write call, OR |robust z| of total agent tokens (input + output) > robust_z_threshold. The z-scores are
          computed over ALL trajectories of the slice.
      3 = random sample of the remaining passes: ``random.Random(seed).sample(sorted(remaining_ids), k)``
          (k = min(random_sample_size, len(remaining)))
      4 = remaining passes (covered by the automated rules only)
    """
    tcfg = rules["triage"]
    totals = [t["agent_tokens"]["input"] + t["agent_tokens"]["output"] for t in trajs]
    zs = robust_z(totals)
    prio: dict[str, int] = {}
    remaining: list[str] = []
    for t, z in zip(trajs, zs):
        tid = t["trajectory_id"]
        if t["raw_status"] == "fail":
            prio[tid] = 1
        elif (
            len(user_messages(t)) <= tcfg["suspicious_max_user_turns"]
            or not successful_write_calls(t)
            or abs(z) > tcfg["robust_z_threshold"]
        ):
            prio[tid] = 2
        else:
            remaining.append(tid)

    k = min(tcfg["random_sample_size"], len(remaining))
    sampled = set(random.Random(tcfg["random_seed"]).sample(sorted(remaining), k))
    for tid in remaining:
        prio[tid] = 3 if tid in sampled else 4
    return prio


# ------------------------------------------------------------------------------------------ labelling
def label_trajectories(trajs: list[dict], tasks: dict, rules: dict) -> list[dict]:
    """Apply the labelling contract (module docstring). Return one row per trajectory with the keys of
    AUDIT_COLUMNS, in the input order. ``raw_status``/``strict_status`` are "pass"/"fail".
    ``evidence_note`` must be non-empty for every label and must say WHY (ids, hashes, markers...)."""
    fresh_hash, fresh_db = fresh_db_hash(), load_fresh_db()
    prio = triage(trajs, rules)
    golden_hash, golden_bad = {}, {}
    for tid in {t["task_id"] for t in trajs}:
        golden_hash[tid] = end_state_hash(golden_final_db(tasks[tid]))
        golden_bad[tid] = golden_problems(tasks[tid])

    rows, info = [], {}
    by_task: dict[str, list[dict]] = defaultdict(list)
    for t in trajs:
        tid = t["trajectory_id"]
        task_id = t["task_id"]
        replayed = replay_end_state_hash(t)
        strict_pass = replayed == golden_hash[task_id]
        ef_ev = env_flake_evidence(t, strict_pass, fresh_hash, rules)
        sd_ev = sim_drift_evidence(t, tasks[task_id], fresh_db, rules)
        info[tid] = {
            "replayed": replayed,
            "strict_pass": strict_pass,
            "ef_ev": ef_ev,
            "sd_ev": sd_ev,
            "uncertain": has_uncertainty(t, rules),
        }
        by_task[task_id].append(t)

    ambig_tasks: dict[str, str] = {}
    for task_id, ts in by_task.items():
        elig = [t for t in ts if info[t["trajectory_id"]]["ef_ev"] is None and info[t["trajectory_id"]]["sd_ev"] is None]
        hashes = {info[t["trajectory_id"]]["replayed"] for t in elig}
        if any(info[t["trajectory_id"]]["uncertain"] for t in elig) and len(hashes) >= 2:
            ambig_tasks[task_id] = (
                f"task {task_id} has user uncertainty marker and {len(hashes)} distinct replayed end-state hashes"
            )

    for t in trajs:
        tid = t["trajectory_id"]
        task_id = t["task_id"]
        d = info[tid]
        strict_pass = d["strict_pass"]
        strict_status = "pass" if strict_pass else "fail"
        legacy_reward = t["checker"]["reward"]

        if d["ef_ev"] is not None:
            label, action, evidence = "Env-Flake", "Rerun", d["ef_ev"]
        elif d["sd_ev"] is not None:
            label, action, evidence = "Simulator-Drift", "Flag", d["sd_ev"]
        elif task_id in ambig_tasks:
            label, action, evidence = "Ambiguous-Instruction", "Exclude", ambig_tasks[task_id]
        elif golden_bad[task_id]:
            label, action, evidence = "Checker-Bug", "Exclude", "; ".join(golden_bad[task_id])
        elif legacy_reward != int(strict_pass):
            label = "Checker-Bug"
            action = "Patch Checker"
            evidence = (
                f"legacy reward={legacy_reward} disagrees with strict re-check={int(strict_pass)} "
                f"(replayed={d['replayed'][:12]} vs golden={golden_hash[task_id][:12]})"
            )
        else:
            label = "Valid"
            action = "Keep"
            evidence = (
                f"strict_status={strict_status} matches legacy reward={legacy_reward} "
                f"(replayed={d['replayed'][:12]})"
            )

        rows.append({
            "trajectory_id": tid,
            "task_id": task_id,
            "raw_status": t["raw_status"],
            "audit_label": label,
            "action": action,
            "evidence_note": evidence,
            "triage_priority": prio[tid],
            "strict_status": strict_status,
        })
    return rows


# --------------------------------------------------------------------------------------- adjudication
def cohen_kappa(a: list[str], b: list[str]) -> float:
    """Cohen's kappa for two raters over the same items. p_o = observed agreement,
    p_e = sum over labels of p_a(label) * p_b(label). If p_e == 1 return 1.0."""
    if not a:
        return 1.0
    n = len(a)
    p_o = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    p_e = sum((ca[lbl] / n) * (cb[lbl] / n) for lbl in set(a) | set(b))
    if p_e == 1.0:
        return 1.0
    return (p_o - p_e) / (1.0 - p_e)


def adjudicate(rows: list[dict], peer: list[dict]) -> tuple[list[dict], list[dict], float]:
    """Merge teammate B's labels for the double-audited trajectories.

    Rule: agree -> keep; disagree and EITHER says Ambiguous-Instruction -> Ambiguous-Instruction (action Exclude,
    evidence prefixed "adjudicated: expert unsure;"); otherwise keep the primary (evidence-backed) label.
    Returns (updated rows [new list, same order], adjudication rows, kappa computed on the ORIGINAL labels).
    Adjudication row keys: trajectory_id, primary_label, peer_label, final_label, rule
    (rule in {"agree", "ambiguity-wins", "evidence-wins"}).
    """
    updated = [dict(r) for r in rows]
    by_id = {r["trajectory_id"]: r for r in updated}
    primary_labels = [by_id[p["trajectory_id"]]["audit_label"] for p in peer]
    peer_labels = [p["audit_label"] for p in peer]
    kappa = cohen_kappa(primary_labels, peer_labels)

    adj_rows: list[dict] = []
    for p in peer:
        tid = p["trajectory_id"]
        row = by_id[tid]
        prim = row["audit_label"]
        peer_lbl = p["audit_label"]
        if prim == peer_lbl:
            final_lbl = prim
            rule = "agree"
        elif prim == "Ambiguous-Instruction" or peer_lbl == "Ambiguous-Instruction":
            final_lbl = "Ambiguous-Instruction"
            rule = "ambiguity-wins"
            row["audit_label"] = "Ambiguous-Instruction"
            row["action"] = "Exclude"
            row["evidence_note"] = f"adjudicated: expert unsure; {row['evidence_note']}"
        else:
            final_lbl = prim
            rule = "evidence-wins"
        adj_rows.append({
            "trajectory_id": tid,
            "primary_label": prim,
            "peer_label": peer_lbl,
            "final_label": final_lbl,
            "rule": rule,
        })

    return updated, adj_rows, kappa


def exclusions(rows: list[dict]) -> list[dict]:
    """Task-level exclusion log: every task with at least one row whose action is 'Exclude'.
    reason = "Ambiguous-Instruction" if any of those rows is Ambiguous-Instruction else "Checker-Bug".
    Each entry: {"id": task_id, "reason": ..., "trajectories": sorted ids of the Exclude rows}. Sorted by id."""
    grouped: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if r.get("action") == "Exclude":
            grouped[r["task_id"]].append(r)

    out: list[dict] = []
    for task_id in sorted(grouped):
        excl_rows = grouped[task_id]
        reason = (
            "Ambiguous-Instruction"
            if any(r["audit_label"] == "Ambiguous-Instruction" for r in excl_rows)
            else "Checker-Bug"
        )
        out.append({
            "id": task_id,
            "reason": reason,
            "trajectories": sorted(r["trajectory_id"] for r in excl_rows),
        })
    return out


def label_stats(rows: list[dict]) -> list[dict]:
    n = len(rows)
    c = Counter(r["audit_label"] for r in rows)
    return [{"audit_label": l, "count": c[l], "share": round(c[l] / n, 4)} for l in AUDIT_LABELS]


def run_block1() -> dict:
    rules = load_yaml(CONFIG / "audit_rules.yaml")
    trajs = read_jsonl(CALIBRATION / "retail_60_trajectories.jsonl")
    tasks = load_tasks()
    rows = label_trajectories(trajs, tasks, rules)
    rows, adj, kappa = adjudicate(rows, read_csv(CALIBRATION / "peer_audit_6.csv"))
    excl = exclusions(rows)
    write_csv(REPORTS / "audit_60_trajectories.csv", rows, AUDIT_COLUMNS)
    write_csv(REPORTS / "audit_label_stats.csv", label_stats(rows), ["audit_label", "count", "share"])
    write_csv(REPORTS / "audit_adjudication.csv", adj,
              ["trajectory_id", "primary_label", "peer_label", "final_label", "rule"])
    write_json(REPORTS / "audit_exclusions.json", {"cohen_kappa_double_audit": round(kappa, 4), "exclusions": excl})
    dev = read_json_ids(SLICES / "retail_dev_task_ids.json")
    excluded = {e["id"] for e in excl}
    write_json(SLICES / "retail_dev_clean_task_ids.json",
               {"slice": "retail_dev_clean", "benchmark": "tau2-bench-retail", "derived_from": "retail_dev_task_ids.json",
                "excluded": sorted(excluded), "task_ids": [t for t in dev if t not in excluded]})
    return {"rows": rows, "kappa": kappa, "exclusions": excl}


def read_json_ids(path) -> list[str]:
    import json
    data = json.loads(path.read_text())
    return data["task_ids"] if isinstance(data, dict) else data
