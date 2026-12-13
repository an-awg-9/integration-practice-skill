#!/usr/bin/env python3
"""Integration Practice helper — bank serving, adaptive generation, progress.

Commands:
  list-techniques
  list-subcategories [--technique ID]
  serve --technique ID | --random [--difficulty N] [--subcategory S]
  generate [--technique ID] [--difficulty N] [--subcategory S] [--adaptive]
  show / hint / solution / check / record / progress / recommend
  verify-bank / bank-stats
  quiz-start [--restart] / quiz-next / quiz-answer / quiz-status / quiz-finish / quiz-skip
  report
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from collections import Counter

SKILL_DIR = Path(__file__).resolve().parent
PROBLEMS_PATH = SKILL_DIR / "problems.json"

try:
    import sympy as sp
    HAS_SYMPY = True
except ImportError:
    HAS_SYMPY = False


def progress_path() -> Path:
    env = os.environ.get("INTEGRATION_PRACTICE_PROGRESS")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".integration-practice" / "progress.json"


def load_bank() -> dict:
    with PROBLEMS_PATH.open(encoding="utf-8") as f:
        return json.load(f)


def save_progress(data: dict) -> None:
    path = progress_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")


def ensure_tech(progress: dict, tech_id: str) -> dict:
    return progress["techniques"].setdefault(
        tech_id,
        {
            "attempts": 0,
            "correct": 0,
            "incorrect": 0,
            "solved_with_hints": 0,
            "gave_up": 0,
            "hints_used_total": 0,
            "mastery": 0.0,
            "preferred_difficulty": 2,
            "last_practiced": None,
            "subcategories": {},
        },
    )


def mastery_update(tech: dict) -> float:
    attempts = tech["attempts"]
    if attempts == 0:
        tech["mastery"] = 0.0
        return 0.0
    score = (
        tech["correct"] * 1.0
        + tech["solved_with_hints"] * 0.55
        + tech["incorrect"] * 0.15
        + tech["gave_up"] * 0.05
    ) / attempts
    avg_hints = tech["hints_used_total"] / attempts
    mastery = max(0.0, min(1.0, score - min(0.25, 0.05 * avg_hints)))
    tech["mastery"] = round(mastery, 3)
    return tech["mastery"]


def accuracy(tech: dict) -> float:
    if tech["attempts"] == 0:
        return 0.0
    return (tech["correct"] + tech["solved_with_hints"]) / tech["attempts"]


def tune_difficulty(tech: dict, result: str, hints_used: int) -> int:
    """Raise/lower preferred difficulty from recent outcomes."""
    d = int(tech.get("preferred_difficulty", 2))
    if result == "correct" and hints_used == 0:
        d = min(5, d + 1)
    elif result == "correct" and hints_used <= 1:
        d = min(5, d)  # stay
    elif result in ("incorrect", "gave_up") or hints_used >= 2:
        d = max(1, d - 1)
    elif result == "hints":
        d = max(1, d - (1 if hints_used >= 2 else 0))
    tech["preferred_difficulty"] = d
    return d


def choose_technique(progress: dict, bank: dict) -> str:
    techs = [t["id"] for t in bank["techniques"]]
    weights = []
    for tid in techs:
        st = ensure_tech(progress, tid)
        mastery_update(st)
        w = (1.0 - st["mastery"]) ** 2 + 0.15
        if st["attempts"] == 0:
            w += 0.35
        weights.append(w)
    return random.choices(techs, weights=weights, k=1)[0]


def adaptive_difficulty(progress: dict, tech_id: str) -> int:
    """Prefer live ability recommended difficulty when evidence exists."""
    ability = ensure_ability(progress)
    at = ensure_ability_tech(ability, tech_id)
    total = at["quiz_attempts"] + at["training_attempts"]
    if total > 0 or ability.get("placement_complete"):
        return int(at.get("recommended_difficulty", 2))
    st = ensure_tech(progress, tech_id)
    return int(st.get("preferred_difficulty", 2))


# --- Placement quiz & live ability report (begin) ---

TECHNIQUE_ORDER = [
    "basic",
    "substitution",
    "integration-by-parts",
    "trigonometric-integrals",
    "trigonometric-substitution",
    "partial-fractions",
]

QUIZ_MIN_PER_TECH = 2
QUIZ_TARGET_TOTAL = 12
QUIZ_MAX_ITEMS = 18
QUIZ_START_DIFFICULTY = 2
ABILITY_PRIMARY_WEIGHT = 1.0
ABILITY_SECONDARY_WEIGHT = 0.55


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_ability_tech(ability: dict, tech_id: str) -> dict:
    techs = ability.setdefault("techniques", {})
    return techs.setdefault(
        tech_id,
        {
            "quiz_attempts": 0,
            "quiz_correct": 0,
            "quiz_incorrect": 0,
            "quiz_unknown": 0,
            "training_attempts": 0,
            "training_correct": 0,
            "training_incorrect": 0,
            "training_hints": 0,
            "training_gave_up": 0,
            "estimated_level": 2.5,
            "recommended_difficulty": 2,
            "band": "untested",
            "confidence": 0.0,
            "subcategories": {},
        },
    )


def ensure_ability(progress: dict) -> dict:
    ability = progress.setdefault(
        "ability",
        {
            "overall_level": 2.5,
            "techniques": {},
            "updated_at": None,
            "placement_complete": False,
        },
    )
    ability.setdefault("techniques", {})
    ability.setdefault("overall_level", 2.5)
    ability.setdefault("placement_complete", False)
    for tid in TECHNIQUE_ORDER:
        ensure_ability_tech(ability, tid)
    # Soft-seed from legacy mastery once when ability has no quiz/training evidence yet
    if not ability.get("_seeded_from_mastery"):
        for tid in TECHNIQUE_ORDER:
            at = ensure_ability_tech(ability, tid)
            if at["quiz_attempts"] + at["training_attempts"] > 0:
                continue
            st = progress.get("techniques", {}).get(tid)
            if not st or int(st.get("attempts", 0)) <= 0:
                continue
            at["training_attempts"] = int(st.get("attempts", 0))
            at["training_correct"] = int(st.get("correct", 0))
            at["training_incorrect"] = int(st.get("incorrect", 0))
            at["training_hints"] = int(st.get("solved_with_hints", 0))
            at["training_gave_up"] = int(st.get("gave_up", 0))
            pref = int(st.get("preferred_difficulty", 2))
            mastery = float(st.get("mastery", 0.0) or 0.0)
            at["estimated_level"] = round(
                max(1.0, min(5.0, 1.0 + mastery * 3.0 + (pref - 2) * 0.35)), 3
            )
        ability["_seeded_from_mastery"] = True
    return ability


def ensure_placement(progress: dict) -> dict:
    placement = progress.setdefault(
        "placement",
        {
            "status": "not_started",  # not_started | in_progress | completed | skipped
            "started_at": None,
            "finished_at": None,
            "current_problem_id": None,
            "items": [],
            "probe_difficulty": {},
            "stable_techniques": [],
        },
    )
    placement.setdefault("status", "not_started")
    placement.setdefault("items", [])
    placement.setdefault("probe_difficulty", {})
    placement.setdefault("stable_techniques", [])
    placement.setdefault("current_problem_id", None)
    for tid in TECHNIQUE_ORDER:
        placement["probe_difficulty"].setdefault(tid, QUIZ_START_DIFFICULTY)
    return placement


def load_progress() -> dict:
    path = progress_path()
    if not path.exists():
        data = {
            "version": 2,
            "techniques": {},
            "history": [],
            "generated_ids": [],
        }
        ensure_ability(data)
        ensure_placement(data)
        return data
    with path.open(encoding="utf-8") as f:
        data = json.load(f)
    data.setdefault("generated_ids", [])
    data.setdefault("history", [])
    data.setdefault("techniques", {})
    ability = ensure_ability(data)
    ensure_placement(data)
    # Refresh bands after possible legacy seed
    if any(
        ensure_ability_tech(ability, tid)["training_attempts"]
        + ensure_ability_tech(ability, tid)["quiz_attempts"]
        > 0
        for tid in TECHNIQUE_ORDER
    ):
        recompute_ability_summary(data)
    return data


def band_for_level(level: float, attempts: int) -> str:
    if attempts <= 0:
        return "untested"
    if level < 2.4:
        return "weak"
    if level < 3.5:
        return "developing"
    return "strong"


def recompute_ability_summary(progress: dict) -> dict:
    ability = ensure_ability(progress)
    placement = ensure_placement(progress)
    levels = []
    for tid in TECHNIQUE_ORDER:
        at = ensure_ability_tech(ability, tid)
        quiz_n = at["quiz_attempts"]
        train_n = at["training_attempts"]
        total = quiz_n + train_n
        at["band"] = band_for_level(at["estimated_level"], total)
        # confidence grows with evidence, capped
        at["confidence"] = round(min(1.0, total / 6.0), 3)
        # recommended difficulty from estimated level
        rec = int(round(at["estimated_level"]))
        rec = max(1, min(5, rec))
        # if weak accuracy on recent training, nudge down
        if train_n >= 2:
            train_ok = at["training_correct"]
            train_bad = at["training_incorrect"] + at["training_gave_up"]
            if train_bad > train_ok:
                rec = max(1, rec - 1)
        at["recommended_difficulty"] = rec
        # Keep legacy preferred_difficulty in sync when ability has evidence
        if total > 0:
            st = ensure_tech(progress, tid)
            st["preferred_difficulty"] = rec
        if total > 0:
            levels.append(at["estimated_level"])
    ability["overall_level"] = round(sum(levels) / len(levels), 2) if levels else 2.5
    ability["placement_complete"] = placement.get("status") == "completed"
    ability["updated_at"] = _now_iso()
    return ability


def apply_ability_outcome(
    progress: dict,
    techniques: list[str],
    primary: str,
    difficulty: int,
    result: str,
    source: str,
    subcategory: str | None = None,
) -> None:
    """Update ability for all techniques on a problem. result: correct|incorrect|unknown|hints|gave_up."""
    ability = ensure_ability(progress)
    for i, tid in enumerate(techniques):
        weight = ABILITY_PRIMARY_WEIGHT if tid == primary or i == 0 else ABILITY_SECONDARY_WEIGHT
        at = ensure_ability_tech(ability, tid)
        level = float(at["estimated_level"])
        d = float(difficulty)

        if source == "quiz":
            at["quiz_attempts"] += 1
            if result == "correct":
                at["quiz_correct"] += 1
                # Pull level toward difficulty + 0.7
                target = d + 0.7
                level = level + weight * 0.45 * (target - level)
            elif result == "incorrect":
                at["quiz_incorrect"] += 1
                target = max(1.0, d - 1.0)
                level = level + weight * 0.55 * (target - level)
            else:  # unknown / don't-know
                at["quiz_unknown"] += 1
                target = max(1.0, d - 1.2)
                level = level + weight * 0.6 * (target - level)
        else:
            at["training_attempts"] += 1
            if result == "correct":
                at["training_correct"] += 1
                target = d + 0.8
                level = level + weight * 0.35 * (target - level)
            elif result == "hints":
                at["training_hints"] += 1
                target = d - 0.3
                level = level + weight * 0.25 * (target - level)
            elif result == "incorrect":
                at["training_incorrect"] += 1
                target = max(1.0, d - 1.0)
                level = level + weight * 0.4 * (target - level)
            elif result == "gave_up":
                at["training_gave_up"] += 1
                target = max(1.0, d - 1.2)
                level = level + weight * 0.45 * (target - level)

        at["estimated_level"] = round(max(1.0, min(5.0, level)), 3)

        if subcategory and tid == primary:
            sc = at.setdefault("subcategories", {}).setdefault(
                subcategory,
                {"attempts": 0, "correct": 0, "incorrect": 0, "unknown": 0, "hints": 0, "gave_up": 0},
            )
            sc["attempts"] += 1
            key = {
                "correct": "correct",
                "incorrect": "incorrect",
                "unknown": "unknown",
                "hints": "hints",
                "gave_up": "gave_up",
            }.get(result, "incorrect")
            sc[key] = sc.get(key, 0) + 1

    recompute_ability_summary(progress)


def quiz_evidence(placement: dict, tech_id: str) -> int:
    n = 0
    for item in placement.get("items", []):
        if item.get("result") is None:
            continue
        techs = item.get("techniques") or [item.get("technique")]
        if tech_id in techs:
            n += 1
    return n


def quiz_technique_results(placement: dict, tech_id: str) -> list[str]:
    out = []
    for item in placement.get("items", []):
        if item.get("result") is None:
            continue
        techs = item.get("techniques") or [item.get("technique")]
        if tech_id in techs:
            out.append(item["result"])
    return out


def update_probe_difficulty(placement: dict, tech_id: str, difficulty: int, result: str) -> int:
    probes = placement.setdefault("probe_difficulty", {})
    cur = int(probes.get(tech_id, QUIZ_START_DIFFICULTY))
    old = cur
    if result == "correct":
        # Move up toward / past the problem difficulty
        cur = max(cur, min(5, difficulty + 1))
        if difficulty >= cur:
            cur = min(5, difficulty + 1)
    else:
        # incorrect / unknown — step down
        cur = min(cur, max(1, difficulty - 1))
        if result == "unknown":
            cur = max(1, cur - (1 if difficulty <= cur else 0))
    # Also nudge relative to old probe
    if result == "correct" and difficulty >= old:
        cur = min(5, max(cur, old + 1))
    elif result != "correct":
        cur = max(1, min(cur, old - 1))
    probes[tech_id] = cur
    return cur


def mark_stable_if_ready(placement: dict, tech_id: str, old_probe: int, new_probe: int) -> None:
    stable = placement.setdefault("stable_techniques", [])
    results = quiz_technique_results(placement, tech_id)
    if len(results) >= QUIZ_MIN_PER_TECH and old_probe == new_probe:
        if tech_id not in stable:
            stable.append(tech_id)
    # Also stabilize after 3+ evidence items
    if len(results) >= 3 and tech_id not in stable:
        stable.append(tech_id)


def technique_still_climbing(placement: dict, tech_id: str) -> bool:
    """True when the last scored quiz item for this technique was correct and the next probe is harder."""
    last = None
    for item in placement.get("items", []):
        if item.get("result") is None:
            continue
        techs = item.get("techniques") or [item.get("technique")]
        target = item.get("target_technique") or item.get("technique")
        if tech_id in techs or target == tech_id:
            last = item
    if last is None or last.get("result") != "correct":
        return False
    probe = int(placement.get("probe_difficulty", {}).get(tech_id, QUIZ_START_DIFFICULTY))
    return probe > int(last.get("difficulty", QUIZ_START_DIFFICULTY))


def placement_ready_to_finish(placement: dict) -> bool:
    if placement.get("status") == "completed":
        return True
    items = [i for i in placement.get("items", []) if i.get("result") is not None]
    if len(items) >= QUIZ_MAX_ITEMS:
        return True
    all_min = all(quiz_evidence(placement, tid) >= QUIZ_MIN_PER_TECH for tid in TECHNIQUE_ORDER)
    if not all_min:
        return False
    # Keep going while a technique is still succeeding and the next probe is harder,
    # so a strong student can be measured above difficulty 3. Cap remains QUIZ_MAX_ITEMS.
    if any(technique_still_climbing(placement, tid) for tid in TECHNIQUE_ORDER):
        return False
    stable = set(placement.get("stable_techniques", []))
    if len(items) >= QUIZ_TARGET_TOTAL and all(tid in stable or quiz_evidence(placement, tid) >= 3 for tid in TECHNIQUE_ORDER):
        return True
    if all(tid in stable for tid in TECHNIQUE_ORDER):
        return True
    # Finish once every tech has min evidence and we hit target total, unless still climbing.
    if all_min and len(items) >= QUIZ_TARGET_TOTAL:
        return True
    return False


def choose_quiz_target(placement: dict) -> tuple[str, int]:
    """Pick next technique and difficulty for placement."""
    evidence = {tid: quiz_evidence(placement, tid) for tid in TECHNIQUE_ORDER}
    stable = set(placement.get("stable_techniques", []))
    probes = placement.get("probe_difficulty", {})

    # Priority 1: techniques below minimum evidence
    needy = [tid for tid in TECHNIQUE_ORDER if evidence[tid] < QUIZ_MIN_PER_TECH]
    if needy:
        # Prefer never-tested, then lowest evidence
        needy.sort(key=lambda t: (evidence[t], TECHNIQUE_ORDER.index(t)))
        tid = needy[0]
        return tid, int(probes.get(tid, QUIZ_START_DIFFICULTY))

    # Priority 2: unstable techniques with least evidence
    unstable = [tid for tid in TECHNIQUE_ORDER if tid not in stable]
    if unstable:
        unstable.sort(key=lambda t: (evidence[t], TECHNIQUE_ORDER.index(t)))
        tid = unstable[0]
        return tid, int(probes.get(tid, QUIZ_START_DIFFICULTY))

    # Priority 3: weakest probe / lowest estimated — but finish should catch this
    tid = min(TECHNIQUE_ORDER, key=lambda t: (probes.get(t, 2), evidence[t]))
    return tid, int(probes.get(tid, QUIZ_START_DIFFICULTY))


def pick_quiz_problem(bank: dict, placement: dict, tech_id: str, difficulty: int) -> dict | None:
    used = {item["problem_id"] for item in placement.get("items", [])}
    # Prefer pure (single-technique) for cleaner diagnostic signal on early evidence
    evidence = quiz_evidence(placement, tech_id)

    def pool_for(diff: int, pure_only: bool) -> list[dict]:
        out = []
        for p in bank["problems"]:
            if p["id"] in used:
                continue
            if not matches_technique(p, tech_id):
                continue
            if p["difficulty"] != diff:
                continue
            techs = problem_techniques(p)
            is_mixed = bool(p.get("is_mixed") or len(techs) > 1)
            if pure_only and is_mixed:
                continue
            # Prefer primary match
            out.append(p)
        # Sort: primary technique first
        out.sort(key=lambda p: (0 if p["technique"] == tech_id else 1, p["id"]))
        return out

    pure_first = evidence < QUIZ_MIN_PER_TECH
    for delta in (0, 1, -1, 2, -2):
        d = difficulty + delta
        if d < 1 or d > 5:
            continue
        pool = pool_for(d, pure_only=pure_first)
        if not pool and pure_first:
            pool = pool_for(d, pure_only=False)
        if pool:
            return pool[0]
    # Last resort: any unused matching technique
    pool = [p for p in bank["problems"] if p["id"] not in used and matches_technique(p, tech_id)]
    pool.sort(key=lambda p: (abs(p["difficulty"] - difficulty), 0 if p["technique"] == tech_id else 1, p["id"]))
    return pool[0] if pool else None


def format_quiz_problem(p: dict) -> str:
    lines = [
        "MODE: placement-quiz",
        f"DIFFICULTY: {p['difficulty']} (1=easiest, 5=hardest)",
        "SOURCE: bank",
        "TECHNIQUE: (hidden during placement)",
        f"PROMPT: {p['prompt']}",
        "INSTRUCTIONS_FOR_TUTOR: Placement is diagnostic, not teaching. "
        "Present only the prompt. Do not show hints, solution, technique name, "
        "or subcategory unless the student explicitly asks to stop the quiz. "
        "After they answer or say they do not know, call quiz-answer without needing a problem id. "
        "Do not show internal problem ids; their prefixes name the technique.",
    ]
    return "\n".join(lines)


def format_ability_report(progress: dict, bank: dict) -> str:
    ability = recompute_ability_summary(progress)
    placement = ensure_placement(progress)
    tech_names = {t["id"]: t["name"] for t in bank["techniques"]}
    lines: list[str] = []
    lines.append("ABILITY_REPORT")
    lines.append(f"OVERALL_LEVEL: {ability['overall_level']} (1=beginner … 5=advanced)")
    status = placement.get("status", "not_started")
    lines.append(f"PLACEMENT_STATUS: {status}")
    if status == "completed":
        lines.append(f"PLACEMENT_FINISHED_AT: {placement.get('finished_at')}")
    elif status == "in_progress":
        scored = sum(1 for i in placement.get("items", []) if i.get("result") is not None)
        lines.append(f"PLACEMENT_PROGRESS: {scored} scored item(s); finish with quiz-finish when ready")
    elif status == "skipped":
        lines.append("NOTE: Placement was skipped; estimates come from training only until you run quiz-start.")
    else:
        lines.append("NOTE: Placement not started. Offer quiz-start on first use, or skip and practice.")
    lines.append("")
    lines.append("PER_TECHNIQUE:")
    hdr = (
        f"{'technique':28s} {'band':11s} {'level':>5} {'rec':>3} "
        f"{'q_ok':>4} {'q_bad':>5} {'t_ok':>4} {'t_n':>4} {'conf':>5}"
    )
    lines.append(hdr)
    weak = []
    developing = []
    strong = []
    for tid in TECHNIQUE_ORDER:
        at = ensure_ability_tech(ability, tid)
        q_bad = at["quiz_incorrect"] + at["quiz_unknown"]
        t_n = at["training_attempts"]
        line = (
            f"{tid:28s} {at['band']:11s} {at['estimated_level']:5.2f} {at['recommended_difficulty']:3d} "
            f"{at['quiz_correct']:4d} {q_bad:5d} {at['training_correct']:4d} {t_n:4d} {at['confidence']:5.2f}"
        )
        lines.append(line)
        name = tech_names.get(tid, tid)
        if at["band"] == "weak":
            weak.append((tid, name, at))
        elif at["band"] == "developing":
            developing.append((tid, name, at))
        elif at["band"] == "strong":
            strong.append((tid, name, at))

    # Weak subcategories
    weak_subs: list[str] = []
    for tid in TECHNIQUE_ORDER:
        at = ensure_ability_tech(ability, tid)
        for sub, sc in sorted(at.get("subcategories", {}).items()):
            att = sc.get("attempts", 0)
            if att < 2:
                continue
            ok = sc.get("correct", 0)
            if ok / att < 0.45:
                weak_subs.append(f"{tid}/{sub} ({ok}/{att})")
    if weak_subs:
        lines.append("")
        lines.append("WEAK_SUBCATEGORIES:")
        for s in weak_subs[:12]:
            lines.append(f"  - {s}")

    lines.append("")
    lines.append("RECOMMENDED_TRAINING_PLAN:")
    plan_items = []
    for tid, name, at in weak + developing:
        plan_items.append(
            f"  - Start with {tid} ({name}) at difficulty {at['recommended_difficulty']} "
            f"[{at['band']}, level {at['estimated_level']:.2f}]"
        )
    for tid, name, at in strong:
        plan_items.append(
            f"  - Light review: {tid} ({name}) at difficulty {at['recommended_difficulty']} "
            f"[strong, level {at['estimated_level']:.2f}]"
        )
    if not plan_items:
        lines.append("  - Take the placement quiz (quiz-start) or begin practice; no ability data yet.")
    else:
        lines.extend(plan_items[:8])

    lines.append("")
    lines.append(
        "NOTE: Training outcomes update this report in real time via record. "
        "Call report anytime; serve/generate --adaptive use recommended difficulty per technique."
    )
    if ability.get("updated_at"):
        lines.append(f"UPDATED_AT: {ability['updated_at']}")
    return "\n".join(lines)


def cmd_quiz_start(args: argparse.Namespace) -> int:
    bank = load_bank()
    progress = load_progress()
    placement = ensure_placement(progress)
    restart = bool(getattr(args, "restart", False))

    if placement["status"] == "in_progress" and not restart:
        scored = sum(1 for i in placement["items"] if i.get("result") is not None)
        print("QUIZ_STATUS: in_progress (resumed; use --restart to wipe and start over)")
        print(f"SCORED_ITEMS: {scored}")
        print("CURRENT_PROBLEM: pending" if placement.get("current_problem_id") else "CURRENT_PROBLEM: none")
        print("NEXT: Run quiz-next to serve the current or next placement problem.")
        save_progress(progress)
        return 0

    if placement["status"] == "completed" and not restart:
        print("QUIZ_STATUS: completed")
        print("NOTE: Placement already finished. Use quiz-start --restart to retake, or report to view the ability report.")
        print(format_ability_report(progress, bank))
        return 0

    # Fresh start / restart
    placement["status"] = "in_progress"
    placement["started_at"] = _now_iso()
    placement["finished_at"] = None
    placement["current_problem_id"] = None
    placement["items"] = []
    placement["probe_difficulty"] = {tid: QUIZ_START_DIFFICULTY for tid in TECHNIQUE_ORDER}
    placement["stable_techniques"] = []
    # Reset quiz counters in ability but preserve training evidence
    ability = ensure_ability(progress)
    for tid in TECHNIQUE_ORDER:
        at = ensure_ability_tech(ability, tid)
        at["quiz_attempts"] = 0
        at["quiz_correct"] = 0
        at["quiz_incorrect"] = 0
        at["quiz_unknown"] = 0
        # Re-seed estimated level from training if any, else neutral
        if at["training_attempts"] > 0:
            # leave estimated_level as-is from training
            pass
        else:
            at["estimated_level"] = 2.5
            at["band"] = "untested"
            at["recommended_difficulty"] = 2
            at["confidence"] = 0.0
    ability["placement_complete"] = False
    recompute_ability_summary(progress)
    save_progress(progress)
    print("QUIZ_STATUS: started")
    print(f"PLACEMENT_GOAL: Cover all {len(TECHNIQUE_ORDER)} techniques; about {QUIZ_TARGET_TOTAL}–{QUIZ_MAX_ITEMS} questions.")
    print("RULES: Diagnostic only — no hints or solutions during the quiz unless the student stops.")
    print("NEXT: Run quiz-next for the first problem.")
    return 0


def cmd_quiz_next(_: argparse.Namespace) -> int:
    bank = load_bank()
    progress = load_progress()
    placement = ensure_placement(progress)

    if placement["status"] in ("not_started", "skipped"):
        print("No placement quiz in progress. Run quiz-start first.", file=sys.stderr)
        return 2
    if placement["status"] == "completed":
        print("Placement already completed. Use report, or quiz-start --restart to retake.", file=sys.stderr)
        return 2

    # If a current problem is waiting for an answer, re-serve it
    cur = placement.get("current_problem_id")
    if cur:
        # Check if already answered
        open_item = None
        for item in reversed(placement["items"]):
            if item["problem_id"] == cur:
                open_item = item
                break
        if open_item and open_item.get("result") is None:
            p = get_problem(bank, cur, progress)
            print(format_quiz_problem(p))
            print("NOTE: Waiting for quiz-answer on this problem.")
            return 0

    if placement_ready_to_finish(placement):
        print("QUIZ_READY_TO_FINISH: true")
        print("Enough evidence gathered. Run quiz-finish to generate the ability report.")
        return 0

    tech_id, diff = choose_quiz_target(placement)
    p = pick_quiz_problem(bank, placement, tech_id, diff)
    if p is None:
        print(f"No unused bank problem for {tech_id} near difficulty {diff}. Try quiz-finish.", file=sys.stderr)
        return 1

    placement["current_problem_id"] = p["id"]
    placement["items"].append(
        {
            "problem_id": p["id"],
            "technique": p["technique"],
            "techniques": problem_techniques(p),
            "difficulty": p["difficulty"],
            "target_technique": tech_id,
            "probe_difficulty": diff,
            "result": None,
            "at": None,
        }
    )
    save_progress(progress)
    print(format_quiz_problem(p))
    scored = sum(1 for i in placement["items"] if i.get("result") is not None)
    print(f"QUIZ_ITEM: {scored + 1} (max {QUIZ_MAX_ITEMS})")
    return 0


def cmd_quiz_answer(args: argparse.Namespace) -> int:
    bank = load_bank()
    progress = load_progress()
    placement = ensure_placement(progress)

    if placement["status"] != "in_progress":
        print("No placement quiz in progress.", file=sys.stderr)
        return 2

    pid = args.id or placement.get("current_problem_id")
    if not pid:
        print("No current quiz problem. Run quiz-next first.", file=sys.stderr)
        return 2
    # Find open item
    item = None
    for it in reversed(placement["items"]):
        if it["problem_id"] == pid and it.get("result") is None:
            item = it
            break
    if item is None:
        # Allow answering current even if already recorded? No — reject
        for it in reversed(placement["items"]):
            if it["problem_id"] == pid:
                print(f"Problem {pid} already scored as {it.get('result')}.", file=sys.stderr)
                return 2
        print(f"Problem {pid} is not the current quiz item. Run quiz-next first.", file=sys.stderr)
        return 2

    result = getattr(args, "result", None)
    answer = getattr(args, "answer", None)
    if result and answer:
        print("Provide either --result or --answer, not both.", file=sys.stderr)
        return 2
    if not result and not answer:
        print("Provide --result correct|incorrect|unknown or --answer EXPR.", file=sys.stderr)
        return 2

    if answer is not None:
        p = get_problem(bank, pid, progress)
        if not HAS_SYMPY:
            print("sympy required to check --answer; use --result instead.", file=sys.stderr)
            return 2
        status, msg = try_sympy_check(p["integrand"], p["answer_expr"], answer)
        print(f"CHECK_STATUS: {status}")
        print(f"MESSAGE: {msg}")
        result = "correct" if status == "ok" else "incorrect"
    else:
        if result not in ("correct", "incorrect", "unknown"):
            print("result must be correct|incorrect|unknown", file=sys.stderr)
            return 2

    p = get_problem(bank, pid, progress)
    techs = problem_techniques(p)
    primary = p["technique"]
    difficulty = int(p["difficulty"])
    item["result"] = result
    item["at"] = _now_iso()
    item["techniques"] = techs

    # Update probe for target technique (and primary)
    targets = []
    tt = item.get("target_technique") or primary
    targets.append(tt)
    if primary not in targets:
        targets.append(primary)

    for tid in targets:
        old_probe = int(placement["probe_difficulty"].get(tid, QUIZ_START_DIFFICULTY))
        new_probe = update_probe_difficulty(placement, tid, difficulty, result)
        mark_stable_if_ready(placement, tid, old_probe, new_probe)
        # Do not print the technique name while placement is in progress.

    apply_ability_outcome(
        progress,
        techs,
        primary,
        difficulty,
        result,
        source="quiz",
        subcategory=p.get("subcategory"),
    )

    # Also lightly update legacy mastery so progress stays coherent (quiz counts as attempt)
    for i, tid in enumerate(techs):
        st = ensure_tech(progress, tid)
        # Weight: full credit only for primary on mastery counters
        if tid != primary and i != 0:
            # half-weight: only bump attempts lightly via fractional? Keep integer — count full but mastery already soft
            pass
        st["attempts"] += 1
        if result == "correct":
            st["correct"] += 1
        elif result == "incorrect":
            st["incorrect"] += 1
        else:
            st["gave_up"] += 1  # unknown ~ gave up diagnostically
        st["last_practiced"] = item["at"]
        mastery_update(st)
        # Sync preferred from ability
        at = ensure_ability_tech(ensure_ability(progress), tid)
        st["preferred_difficulty"] = at["recommended_difficulty"]

    progress["history"].append(
        {
            "problem_id": pid,
            "technique": primary,
            "techniques": techs,
            "subcategory": p.get("subcategory"),
            "result": "correct" if result == "correct" else ("gave_up" if result == "unknown" else "incorrect"),
            "hints_used": 0,
            "difficulty": difficulty,
            "source": "placement-quiz",
            "at": item["at"],
        }
    )
    if len(progress["history"]) > 500:
        progress["history"] = progress["history"][-500:]

    if placement.get("current_problem_id") == pid:
        placement["current_problem_id"] = None

    save_progress(progress)

    print(f"QUIZ_RECORDED: result={result}")
    scored = sum(1 for i in placement["items"] if i.get("result") is not None)
    print(f"SCORED_ITEMS: {scored}/{QUIZ_MAX_ITEMS}")

    if placement_ready_to_finish(placement):
        print("QUIZ_READY_TO_FINISH: true")
        print("Run quiz-finish to see the ability report (or quiz-next will remind you).")
    else:
        print("NEXT: quiz-next")
    return 0


def cmd_quiz_status(_: argparse.Namespace) -> int:
    progress = load_progress()
    placement = ensure_placement(progress)
    ability = ensure_ability(progress)
    print(f"QUIZ_STATUS: {placement.get('status')}")
    print(f"STARTED_AT: {placement.get('started_at')}")
    print(f"FINISHED_AT: {placement.get('finished_at')}")
    print("CURRENT_PROBLEM: pending" if placement.get("current_problem_id") else "CURRENT_PROBLEM: none")
    scored = [i for i in placement.get("items", []) if i.get("result") is not None]
    pending = [i for i in placement.get("items", []) if i.get("result") is None]
    print(f"SCORED_ITEMS: {len(scored)}")
    print(f"PENDING_ITEMS: {len(pending)}")
    print("EVIDENCE_BY_TECHNIQUE:")
    for tid in TECHNIQUE_ORDER:
        n = quiz_evidence(placement, tid)
        probe = placement.get("probe_difficulty", {}).get(tid, QUIZ_START_DIFFICULTY)
        stable = tid in placement.get("stable_techniques", [])
        at = ensure_ability_tech(ability, tid)
        print(
            f"  {tid}: evidence={n} probe_diff={probe} stable={stable} "
            f"level={at['estimated_level']:.2f} band={at['band']}"
        )
    print(f"READY_TO_FINISH: {placement_ready_to_finish(placement)}")
    # Do not reveal answers or problem solutions
    if scored:
        print("RECENT_RESULTS (no answers shown):")
        for n, item in enumerate(scored[-8:], start=max(1, len(scored) - 7)):
            print(f"  item {n}: {item['result']} (d{item['difficulty']})")
    return 0


def cmd_quiz_finish(_: argparse.Namespace) -> int:
    bank = load_bank()
    progress = load_progress()
    placement = ensure_placement(progress)

    if placement["status"] == "not_started":
        print("No placement quiz to finish. Run quiz-start first.", file=sys.stderr)
        return 2
    if placement["status"] == "skipped":
        print("Placement was skipped. Use quiz-start to begin, or report for training-based estimates.")
        print(format_ability_report(progress, bank))
        return 0

    scored = [i for i in placement.get("items", []) if i.get("result") is not None]
    if placement["status"] == "in_progress" and not scored:
        print("No scored quiz items yet. Answer at least one question, or quiz-start --restart.", file=sys.stderr)
        return 2

    # Drop unanswered dangling current item
    placement["items"] = [i for i in placement["items"] if i.get("result") is not None]
    placement["current_problem_id"] = None
    placement["status"] = "completed"
    placement["finished_at"] = _now_iso()
    ability = ensure_ability(progress)
    ability["placement_complete"] = True
    recompute_ability_summary(progress)
    save_progress(progress)

    print("QUIZ_STATUS: completed")
    print(f"SCORED_ITEMS: {len(scored)}")
    print("")
    print(format_ability_report(progress, bank))
    return 0


def cmd_quiz_skip(_: argparse.Namespace) -> int:
    """Allow skipping placement without breaking ordinary practice."""
    progress = load_progress()
    placement = ensure_placement(progress)
    if placement["status"] == "completed":
        print("Placement already completed; nothing to skip.")
        return 0
    placement["status"] = "skipped"
    placement["finished_at"] = _now_iso()
    placement["current_problem_id"] = None
    # Keep any partial items but mark skipped
    ensure_ability(progress)["placement_complete"] = False
    save_progress(progress)
    print("QUIZ_STATUS: skipped")
    print("NOTE: Ordinary practice works as usual. You can run quiz-start later.")
    return 0


def cmd_report(_: argparse.Namespace) -> int:
    bank = load_bank()
    progress = load_progress()
    print(format_ability_report(progress, bank))
    print(f"PROGRESS_FILE: {progress_path()}")
    return 0


# --- Placement quiz & live ability report (end) ---


def format_problem(p: dict, reveal_technique: bool) -> str:
    lines = [
        f"PROBLEM_ID: {p['id']}",
        f"DIFFICULTY: {p['difficulty']} (1=easiest, 5=hardest)",
        f"SOURCE: {p.get('source', 'bank')}",
    ]
    techs = problem_techniques(p)
    if reveal_technique:
        if p.get("is_mixed") or len(techs) > 1:
            lines.append(f"TECHNIQUES: {', '.join(techs)} (mixed)")
            lines.append(f"PRIMARY: {p['technique']}")
        else:
            lines.append(f"TECHNIQUE: {p['technique']}")
        if p.get("subcategory"):
            lines.append(f"SUBCATEGORY: {p['subcategory']}")
    else:
        lines.append("TECHNIQUE: (hidden — reveal on first hint in random mode)")
    lines.append(f"PROMPT: {p['prompt']}")
    lines.append(f"HINT_LEVELS: {len(p['hints'])}")
    lines.append(
        "INSTRUCTIONS_FOR_TUTOR: Present only the prompt to the student. "
        "Do not show hints, solution, or answer yet. "
        "For mixed problems, reveal one technique per hint level."
    )
    return "\n".join(lines)


def get_problem(bank: dict, pid: str, progress: dict | None = None) -> dict:
    for p in bank["problems"]:
        if p["id"] == pid:
            return p
    if progress:
        for p in progress.get("generated_problems", []):
            if p["id"] == pid:
                return p
    raise SystemExit(f"Unknown problem id: {pid}")


def problem_techniques(p: dict) -> list[str]:
    """Return all techniques a problem uses (primary + extras)."""
    techs = p.get("techniques")
    if isinstance(techs, list) and techs:
        return list(techs)
    return [p["technique"]]


def matches_technique(p: dict, technique: str) -> bool:
    """True if primary technique matches or technique appears in techniques[]."""
    return technique in problem_techniques(p)


def pick_from_bank(
    bank: dict,
    progress: dict,
    technique: str | None,
    difficulty: int | None,
    subcategory: str | None,
    avoid_recent: int = 8,
) -> dict | None:
    recent = {h["problem_id"] for h in progress.get("history", [])[-avoid_recent:]}
    pool = bank["problems"]
    if technique:
        # Include pure and mixed problems that use this technique
        pool = [p for p in pool if matches_technique(p, technique)]
    else:
        technique = choose_technique(progress, bank)
        pool = [p for p in pool if matches_technique(p, technique)]
    if subcategory:
        pool = [p for p in pool if p.get("subcategory") == subcategory]
    if difficulty is None and technique:
        difficulty = adaptive_difficulty(progress, technique)
    if difficulty is not None:
        exact = [p for p in pool if p["difficulty"] == difficulty]
        if exact:
            pool = exact
        else:
            # nearest difficulties
            near = [p for p in pool if abs(p["difficulty"] - difficulty) <= 1]
            if near:
                pool = near
    prefer = [p for p in pool if p["id"] not in recent]
    if prefer:
        pool = prefer
    if not pool:
        return None
    return random.choice(pool)


# ---------- Adaptive generator (SymPy) ----------



def _sympy_timeout(fn, seconds=3, default=None):
    """Run fn() under SIGALRM; return default on timeout/error."""
    import signal as _signal
    class _Timeout(Exception):
        pass
    def _handler(signum, frame):
        raise _Timeout()
    old = _signal.signal(_signal.SIGALRM, _handler)
    _signal.alarm(max(1, int(seconds)))
    try:
        return fn()
    except _Timeout:
        return default
    except Exception:
        return default
    finally:
        _signal.alarm(0)
        _signal.signal(_signal.SIGALRM, old)


def _integrate_timeout(integ, var, seconds=8):
    """Bounded sympy.integrate to avoid hangs on hard antiderivatives."""
    res = _sympy_timeout(lambda: sp.integrate(integ, var), seconds=seconds, default=None)
    if res is None:
        raise TimeoutError('integrate timed out')
    return res


def _simplify_timeout(expr, seconds=2):
    """Bounded simplify; return expr unchanged on timeout."""
    out = _sympy_timeout(lambda: sp.simplify(expr), seconds=seconds, default=None)
    return expr if out is None else out


def _force_abs_latex(s: str) -> str:
    """Ensure arcsec|x| / arcsec|x/a| style when Abs was stripped by assumptions."""
    import re as _re_abs
    bs = chr(92)
    s = s.replace(bs + "arcsec" + bs + "left(x" + bs + "right)", bs + "arcsec|x|")
    s = s.replace(bs + "arcsec" + bs + "left(" + bs + "left|x" + bs + "right|" + bs + "right)", bs + "arcsec|x|")

    def _arcsec_frac(m):
        return bs + "arcsec" + bs + "left|" + bs + "frac{x}{" + m.group(1) + "}" + bs + "right|"

    s = _re_abs.sub(
        _re_abs.escape(bs + "arcsec" + bs + "left(" + bs + "frac{x}{") + r"([^}]+)" + _re_abs.escape("}" + bs + "right)"),
        _arcsec_frac,
        s,
    )

    def _arcsec_slash(m):
        return bs + "arcsec|x/" + m.group(1) + "|"

    s = _re_abs.sub(
        _re_abs.escape(bs + "arcsec(x/") + r"([^)]+)" + _re_abs.escape(")"),
        _arcsec_slash,
        s,
    )
    s = s.replace(bs + "ln" + bs + "left(x" + bs + "right)", bs + "ln|x|")
    s = s.replace(bs + "ln" + bs + "left(" + bs + "left|x" + bs + "right|" + bs + "right)", bs + "ln|x|")
    return s


def textbook_latex(expr) -> str:
    # Prefer log forms of inverse hyperbolics for first-year courses
    try:
        e = expr
        for atom in list(e.atoms(sp.asinh)):
            u = atom.args[0]
            e = e.subs(atom, sp.log(u + sp.sqrt(u**2 + 1)))
        for atom in list(e.atoms(sp.acosh)):
            u = atom.args[0]
            e = e.subs(atom, sp.log(u + sp.sqrt(u**2 - 1)))
        # Absolute values on logs when the argument may change sign
        x = sp.Symbol("x")
        for atom in list(e.atoms(sp.log)):
            arg = atom.args[0]
            if arg.func == sp.Abs:
                continue
            c = sp.simplify(arg - x**2)
            always_pos = False
            if c.is_number and c.is_real and c > 0:
                always_pos = True
            else:
                try:
                    r = sp.simplify(arg / (x**2))
                    if r.is_number and r > 0:
                        always_pos = True
                except Exception:
                    pass
            if not always_pos:
                e = e.subs(atom, sp.log(sp.Abs(arg)))
        expr = e  # keep Abs; do not simplify them away
    except Exception:
        pass
    s = sp.latex(expr)
    s = s.replace(chr(92)+"log", chr(92)+"ln")
    s = s.replace(chr(92)+"operatorname{asin}", chr(92)+"arcsin")
    s = s.replace(chr(92)+"operatorname{acos}", chr(92)+"arccos")
    s = s.replace(chr(92)+"operatorname{atan}", chr(92)+"arctan")
    s = s.replace(chr(92)+"operatorname{asec}", chr(92)+"arcsec")
    s = s.replace(chr(92)+"operatorname{asinh}", chr(92)+"operatorname{arcsinh}")
    s = s.replace(chr(92)+"operatorname{acosh}", chr(92)+"operatorname{arccosh}")
    return _force_abs_latex(s)

def _verify(integ, ans, samples):
    x = sp.symbols("x", real=True, positive=True)
    integ = integ.subs(sp.Symbol("x"), x) if hasattr(integ, "subs") else integ
    ans = ans.subs(sp.Symbol("x"), x) if hasattr(ans, "subs") else ans
    err = sp.diff(ans, x) - integ
    vals = []
    for s in samples:
        try:
            vals.append(abs(complex(err.subs(x, s).doit().evalf(n=20))))
        except Exception:
            continue
    return len(vals) >= 2 and max(vals) < 1e-6


def _worked_steps_for(integ, ans, techs, sub, tl):
    """Concrete worked solution for a generated integrand (no hint text)."""
    x = sp.symbols('x', real=True, positive=True)
    u = sp.Symbol('u')
    bs = chr(92)
    primary = techs[0]

    def mathint(body, var='x'):
        return '$' + bs + 'displaystyle' + bs + 'int ' + body + bs + ', d' + var + '$'

    def final(steps, final_ans=None):
        import re as _re
        pat = r'(?<![0-9])1(' + _re.escape(chr(92)) + r'(?:sin|cos|tan|sec|csc))'
        cleaned = []
        for s in steps:
            s = _re.sub(pat, lambda m: m.group(1), s)
            s = s.replace(bs + ', dx$ = $', bs + ', dx = $')
            s = s.replace('$ = $', ' = ')
            s = s.replace(bs + ', dx$ =', bs + ', dx =')
            cleaned.append(s)
        if final_ans is not None:
            fa = tl(final_ans)
        else:
            _plf_s = _parts_log_form(integ)
            fa = _plf_s[2] if _plf_s is not None else tl(ans)
        cleaned.append('Therefore ' + mathint(tl(integ))[:-1] + ' = ' + fa + ' + C$.')
        return cleaned

    steps = ['Start with ' + mathint(tl(integ)) + '.']
    if len(techs) > 1:
        steps.append('Techniques used, in order: ' + ', '.join(techs) + '.')

    try:
        def try_tan_sec():
            if not (integ.has(sp.tan) and integ.has(sp.sec)):
                return None
            for atom in list(integ.atoms(sp.tan)):
                arg = atom.args[0]
                a = sp.simplify(sp.diff(arg, x))
                if a == 0 or not integ.has(sp.sec(arg)):
                    continue
                reduced = sp.simplify(integ / sp.sec(arg) ** 2)
                if reduced.has(sp.sec):
                    continue
                st = list(steps)
                st.append('Let $u = ' + tl(sp.tan(arg)) + '$. Then $du = ' + tl(a * sp.sec(arg) ** 2) + bs + ', dx$.')
                expr_u = sp.simplify(reduced.subs(sp.tan(arg), u) / a)
                if expr_u.has(x):
                    continue
                st.append('The integral becomes ' + mathint(tl(expr_u), 'u') + '.')
                anti_u = _integrate_timeout(expr_u, u, seconds=5)
                st.append('Integrating with respect to $u$ yields $' + tl(anti_u) + ' + C$.')
                back = anti_u.subs(u, sp.tan(arg))
                st.append('Substitute $u = ' + tl(sp.tan(arg)) + '$ back to obtain $' + tl(back) + ' + C$.')
                return final(st, back)
            return None

        def try_sec_even():
            atoms = list(integ.atoms(sp.sec))
            if not atoms:
                return None
            if integ.has(sp.tan) or integ.has(sp.sin) or integ.has(sp.cos):
                return None
            arg = atoms[0].args[0]
            sec_pow = 0
            coef = sp.Integer(1)
            pieces = sp.Mul.make_args(sp.together(integ))
            if integ.func == sp.Pow and integ.base == sp.sec(arg):
                sec_pow = integ.exp
            elif integ == sp.sec(arg):
                return None
            else:
                for f in pieces:
                    b, pw = (f.base, f.exp) if f.is_Pow else (f, sp.Integer(1))
                    if b == sp.sec(arg):
                        sec_pow += pw
                    else:
                        coef *= f
            try:
                n = int(sec_pow)
            except Exception:
                return None
            if n < 2 or n % 2 != 0:
                return None
            a = sp.simplify(sp.diff(arg, x))
            if a == 0:
                return None
            leftover = sp.simplify(integ / (coef * sp.sec(arg) ** n))
            if leftover != 1:
                return None
            k = n // 2
            st = list(steps)
            if n == 2:
                # Pure sec^2(ax): standard antiderivative, no leftover power to rewrite
                back = coef * sp.tan(arg) / a
                st.append(
                    'Use the standard antiderivative: the derivative of $' + tl(sp.tan(arg))
                    + '$ is $' + tl(a * sp.sec(arg) ** 2) + '$.'
                )
                if a == 1 and coef == 1:
                    st.append('Therefore the antiderivative is $' + tl(sp.tan(arg)) + ' + C$.')
                else:
                    st.append(
                        'Accounting for the chain-rule factor $' + tl(a) + '$'
                        + ('' if coef == 1 else ' and the constant coefficient $' + tl(coef) + '$')
                        + ', the antiderivative is $' + tl(back) + ' + C$.'
                    )
                return final(st, back)
            st.append(
                'The power of secant is even. Save one factor of $' + bs + 'sec^{2}$ and write the rest with $'
                + bs + 'sec^{2}' + bs + 'theta = 1 + ' + bs + 'tan^{2}' + bs + 'theta$.'
            )
            st.append('Let $u = ' + tl(sp.tan(arg)) + '$. Then $du = ' + tl(a * sp.sec(arg) ** 2) + bs + ', dx$.')
            expr_u = sp.expand(coef * (1 + u ** 2) ** (k - 1) / a)
            st.append('The integral becomes ' + mathint(tl(expr_u), 'u') + '.')
            anti_u = _integrate_timeout(expr_u, u, seconds=5)
            st.append('Integrating the polynomial in $u$ yields $' + tl(anti_u) + ' + C$.')
            back = anti_u.subs(u, sp.tan(arg))
            st.append('Substitute $u = ' + tl(sp.tan(arg)) + '$ back to obtain $' + tl(back) + ' + C$.')
            return final(st, back)

        def try_tan_power():
            """Odd powers of tan: rewrite tan^2 = sec^2 - 1 and integrate."""
            if not integ.has(sp.tan) or integ.has(sp.sec) or integ.has(sp.sin) or integ.has(sp.cos):
                return None
            atoms = list(integ.atoms(sp.tan))
            if not atoms:
                return None
            arg = atoms[0].args[0]
            tan_pow = 0
            coef = sp.Integer(1)
            if integ.func == sp.Pow and integ.base == sp.tan(arg):
                tan_pow = integ.exp
            elif integ == sp.tan(arg):
                tan_pow = 1
            else:
                for f in sp.Mul.make_args(sp.together(integ)):
                    b, pw = (f.base, f.exp) if f.is_Pow else (f, sp.Integer(1))
                    if b == sp.tan(arg):
                        tan_pow += pw
                    else:
                        coef *= f
            try:
                n = int(tan_pow)
            except Exception:
                return None
            if n < 1:
                return None
            a = sp.simplify(sp.diff(arg, x))
            if a == 0:
                return None
            leftover = sp.simplify(integ / (coef * sp.tan(arg) ** n))
            if leftover != 1:
                return None
            st = list(steps)
            arg_tex = tl(arg) if arg != x else "x"
            if n == 1:
                st.append('Rewrite $' + tl(coef * sp.tan(arg)) + ' = ' + bs + 'frac{' + bs + 'sin(' + arg_tex + ')}{' + bs + 'cos(' + arg_tex + ')}$.')
                st.append('Let $u = ' + tl(sp.cos(arg)) + '$. Then $du = ' + tl(-a * sp.sin(arg)) + bs + ', dx$.')
                expr_u = -coef / a / u
                st.append('The integral becomes ' + mathint(tl(expr_u), 'u') + '.')
                back = -(coef / a) * sp.log(sp.Abs(sp.cos(arg)))
                st.append('Integrating yields $' + tl(back) + ' + C$.')
                return final(st, back)
            st.append(
                'Rewrite $' + bs + 'tan^{2} = ' + bs + 'sec^{2} - 1$ to reduce the power of tangent.'
            )
            if n == 3:
                st.append(
                    'Write $' + bs + 'tan^{3}(' + arg_tex + ') = ' + bs + 'tan(' + arg_tex + ')(' + bs + 'sec^{2}(' + arg_tex + ') - 1)$, so'
                    ' the integral splits as $' + bs + 'displaystyle' + bs + 'int ' + tl(coef) + bs + 'tan(' + arg_tex + ')' + bs + 'sec^{2}(' + arg_tex + ')' + bs + ', dx'
                    ' - ' + bs + 'displaystyle' + bs + 'int ' + tl(coef) + bs + 'tan(' + arg_tex + ')' + bs + ', dx$.'
                )
                st.append('For the first piece, let $u = ' + tl(sp.tan(arg)) + '$. Then $du = ' + tl(a * sp.sec(arg) ** 2) + bs + ', dx$.')
                expr_u = coef * u / a
                st.append('The first piece becomes ' + mathint(tl(expr_u), 'u') + '.')
                piece1 = coef * sp.tan(arg) ** 2 / (2 * a)
                st.append('It integrates to $' + tl(piece1) + '$.')
                st.append('For the second piece, rewrite $' + bs + 'tan = ' + bs + 'frac{' + bs + 'sin}{' + bs + 'cos}$ and let $v = ' + tl(sp.cos(arg)) + '$.')
                _c = coef / a
                if getattr(_c, 'is_Rational', False) and _c > 0:
                    _body = '-' + (bs + 'frac{1}{v}' if _c == 1 else bs + 'frac{' + str(_c.p) + '}{' + str(_c.q) + ' v}')
                elif _c.is_number and _c > 0:
                    _body = '-' + bs + 'frac{' + tl(_c) + '}{v}'
                else:
                    _body = bs + 'frac{' + tl(-_c) + '}{v}'
                st.append('Then $dv = ' + tl(-a * sp.sin(arg)) + bs + ', dx$, so that piece becomes $' + bs + 'displaystyle' + bs + 'int ' + _body + bs + ', dv$.')
                piece2 = (coef / a) * sp.log(sp.Abs(sp.cos(arg)))
                st.append('It integrates to $' + tl(piece2) + '$.')
                back = piece1 + piece2
                st.append('Combining both pieces yields $' + tl(back) + ' + C$.')
                return final(st, back)
            if n == 2:
                st[-1] = ('Rewrite $' + bs + 'tan^{2}(' + arg_tex + ') = ' + bs + 'sec^{2}(' + arg_tex + ') - 1$, so $'
                          + bs + 'displaystyle' + bs + 'int ' + tl(coef * sp.tan(arg) ** 2) + bs + ', dx = '
                          + bs + 'displaystyle' + bs + 'int ' + tl(coef * sp.sec(arg) ** 2) + bs + ', dx - '
                          + bs + 'displaystyle' + bs + 'int ' + tl(coef) + bs + ', dx$.')
                st.append('Using $' + bs + 'frac{d}{dx}' + bs + 'tan(' + arg_tex + ') = ' + tl(a * sp.sec(arg) ** 2) + '$, the first integral is $'
                          + tl(coef * sp.tan(arg) / a) + '$, and the second is $' + tl(coef * x) + '$.')
                back2 = coef * sp.tan(arg) / a - coef * x
                st.append('Combining gives $' + tl(coef * sp.tan(arg) / a) + ' - ' + tl(coef * x) + ' + C$.')
                return final(st, back2)
            st.append('Continue reducing with $' + bs + 'tan^{2} = ' + bs + 'sec^{2} - 1$ until each term is integrable.')
            anti = _integrate_timeout(integ, x, seconds=5)
            st.append('Integrating yields $' + tl(anti) + ' + C$.')
            return final(st, anti)

        def try_csc_standard():
            """Pure csc^2(ax): standard antiderivative -cot(ax)/a."""
            if not integ.has(sp.csc) or integ.has(sp.cot) or integ.has(sp.sin) or integ.has(sp.cos) or integ.has(sp.sec) or integ.has(sp.tan):
                return None
            atoms = list(integ.atoms(sp.csc))
            if not atoms:
                return None
            arg = atoms[0].args[0]
            a = sp.simplify(sp.diff(arg, x))
            if a == 0:
                return None
            csc_pow = 0
            coef = sp.Integer(1)
            if integ.func == sp.Pow and integ.base == sp.csc(arg):
                csc_pow = integ.exp
            elif integ == sp.csc(arg):
                return None
            else:
                for f in sp.Mul.make_args(sp.together(integ)):
                    b, pw = (f.base, f.exp) if f.is_Pow else (f, sp.Integer(1))
                    if b == sp.csc(arg):
                        csc_pow += pw
                    else:
                        coef *= f
            try:
                n = int(csc_pow)
            except Exception:
                return None
            if n != 2:
                return None
            leftover = sp.simplify(integ / (coef * sp.csc(arg) ** 2))
            if leftover != 1:
                return None
            st = list(steps)
            back = -coef * sp.cot(arg) / a
            st.append(
                'Use the standard antiderivative: the derivative of $' + tl(sp.cot(arg))
                + '$ is $' + tl(-a * sp.csc(arg) ** 2) + '$.'
            )
            if a == 1 and coef == 1:
                st.append('Therefore the antiderivative is $' + tl(-sp.cot(arg)) + ' + C$.')
            else:
                st.append(
                    'Accounting for the chain-rule factor $' + tl(a) + '$'
                    + ('' if coef == 1 else ' and the constant coefficient $' + tl(coef) + '$')
                    + ', the antiderivative is $' + tl(back) + ' + C$.'
                )
            return final(st, back)

        def try_cot_csc():
            # Pure cot(ax): rewrite with the actual argument
            if integ.has(sp.cot) and not integ.has(sp.csc) and not integ.has(sp.sin) and not integ.has(sp.cos) and not integ.has(sp.tan) and not integ.has(sp.sec):
                atoms = list(integ.atoms(sp.cot))
                if atoms:
                    arg = atoms[0].args[0]
                    a = sp.simplify(sp.diff(arg, x))
                    if a != 0:
                        cot_pow = 0
                        coef = sp.Integer(1)
                        if integ.func == sp.Pow and integ.base == sp.cot(arg):
                            cot_pow = integ.exp
                        elif integ == sp.cot(arg):
                            cot_pow = 1
                        else:
                            for f in sp.Mul.make_args(sp.together(integ)):
                                b, pw = (f.base, f.exp) if f.is_Pow else (f, sp.Integer(1))
                                if b == sp.cot(arg):
                                    cot_pow += pw
                                else:
                                    coef *= f
                        try:
                            n = int(cot_pow)
                        except Exception:
                            n = -1
                        if n == 1 and sp.simplify(integ / (coef * sp.cot(arg))) == 1:
                            st = list(steps)
                            arg_tex = tl(arg)
                            st.append(
                                'Rewrite $' + bs + 'cot' + bs + 'left(' + arg_tex + bs + 'right) = '
                                + bs + 'frac{' + bs + 'cos' + bs + 'left(' + arg_tex + bs + 'right)}{'
                                + bs + 'sin' + bs + 'left(' + arg_tex + bs + 'right)}$.'
                            )
                            st.append(
                                'Let $u = ' + tl(sp.sin(arg)) + '$. Then $du = '
                                + tl(a * sp.cos(arg)) + bs + ', dx$.'
                            )
                            expr_u = coef / (a * u)
                            st.append('The integral becomes ' + mathint(tl(expr_u), 'u') + '.')
                            back = (coef / a) * sp.log(sp.Abs(sp.sin(arg)))
                            st.append('Integrating yields $' + tl(back) + ' + C$.')
                            return final(st, back)
            if not (integ.has(sp.cot) and integ.has(sp.csc)):
                return None
            for atom in list(integ.atoms(sp.cot)):
                arg = atom.args[0]
                a = sp.simplify(sp.diff(arg, x))
                if a == 0 or not integ.has(sp.csc(arg)):
                    continue
                reduced = sp.simplify(integ / sp.csc(arg) ** 2)
                if reduced.has(sp.csc):
                    continue
                st = list(steps)
                st.append('Let $u = ' + tl(sp.cot(arg)) + '$. Then $du = ' + tl(-a * sp.csc(arg) ** 2) + bs + ', dx$.')
                expr_u = sp.simplify(reduced.subs(sp.cot(arg), u) / (-a))
                if expr_u.has(x):
                    continue
                st.append('The integral becomes ' + mathint(tl(expr_u), 'u') + '.')
                anti_u = _integrate_timeout(expr_u, u, seconds=5)
                st.append('Integrating with respect to $u$ yields $' + tl(anti_u) + ' + C$.')
                back = anti_u.subs(u, sp.cot(arg))
                st.append('Substitute $u = ' + tl(sp.cot(arg)) + '$ back to obtain $' + tl(back) + ' + C$.')
                return final(st, back)
            return None

        def try_sin_cos():
            if not (integ.has(sp.sin) or integ.has(sp.cos)):
                return None
            for odd_fn, even_fn, use_u in (
                (sp.sin, sp.cos, 'cos'),
                (sp.cos, sp.sin, 'sin'),
            ):
                atoms = list(integ.atoms(odd_fn))
                if not atoms:
                    continue
                arg = atoms[0].args[0]
                a = sp.simplify(sp.diff(arg, x))
                odd_pow = 0
                even_pow = 0
                for f in sp.Mul.make_args(integ):
                    b, pw = (f.base, int(f.exp)) if f.is_Pow else (f, 1)
                    if b == odd_fn(arg):
                        odd_pow += pw
                    elif b == even_fn(arg):
                        even_pow += pw
                if odd_pow % 2 == 0 or odd_pow < 1:
                    continue
                st = list(steps)
                k = (odd_pow - 1) // 2
                if use_u == 'cos':
                    if k == 0:
                        st.append(
                            'The factor $' + tl(odd_fn(arg)) + '$ matches the differential of $'
                            + tl(even_fn(arg)) + '$ (up to a constant factor).'
                        )
                    else:
                        st.append(
                            'The power of sine is odd. Save one factor of sine and convert the remaining even power with $'
                            + bs + 'sin^{2}' + bs + 'theta = 1 - ' + bs + 'cos^{2}' + bs + 'theta$.'
                        )
                    st.append('Let $u = ' + tl(even_fn(arg)) + '$. Then $du = ' + tl(-a * odd_fn(arg)) + bs + ', dx$.')
                    expr_u = ((1 - u ** 2) ** k) * (u ** even_pow) / (-a)
                    if k > 0:
                        st.append(
                            "After saving one sine factor, rewrite $(" + bs + "sin^{2})^{" + str(k) + "} = (1 - " + bs + "cos^{2})^{" + str(k) + "}$ "
                            "and multiply by the cosine power; in terms of $u$ the integrand is $"
                            + tl(sp.expand(((1 - u ** 2) ** k) * (u ** even_pow) / (-a))) + "$."
                        )
                else:
                    if k == 0:
                        st.append(
                            'The factor $' + tl(odd_fn(arg)) + '$ matches the differential of $'
                            + tl(even_fn(arg)) + '$ (up to a constant factor).'
                        )
                    else:
                        st.append(
                            'The power of cosine is odd. Save one factor of cosine and convert the remaining even power with $'
                            + bs + 'cos^{2}' + bs + 'theta = 1 - ' + bs + 'sin^{2}' + bs + 'theta$.'
                        )
                    st.append('Let $u = ' + tl(even_fn(arg)) + '$. Then $du = ' + tl(a * odd_fn(arg)) + bs + ', dx$.')
                    expr_u = ((1 - u ** 2) ** k) * (u ** even_pow) / a
                    if k > 0:
                        st.append(
                            "After saving one cosine factor, rewrite $(" + bs + "cos^{2})^{" + str(k) + "} = (1 - " + bs + "sin^{2})^{" + str(k) + "}$ "
                            "and multiply by the sine power; in terms of $u$ the integrand is $"
                            + tl(sp.expand(((1 - u ** 2) ** k) * (u ** even_pow) / a)) + "$."
                        )
                st.append('The integral becomes ' + mathint(tl(sp.expand(expr_u)), 'u') + '.')
                anti_u = _integrate_timeout(sp.expand(expr_u), u, seconds=5)
                if k == 0:
                    st.append('Integrating with respect to $u$ yields $' + tl(anti_u) + ' + C$.')
                else:
                    st.append('Integrating the polynomial in $u$ yields $' + tl(anti_u) + ' + C$.')
                back = anti_u.subs(u, even_fn(arg))
                st.append('Substitute $u = ' + tl(even_fn(arg)) + '$ back to obtain $' + tl(back) + ' + C$.')
                return final(st, back)
            for use_sin in (True, False):
                fn = sp.sin if use_sin else sp.cos
                other = sp.cos if use_sin else sp.sin
                atoms = list(integ.atoms(fn))
                if not atoms:
                    continue
                arg = atoms[0].args[0]
                a = sp.simplify(sp.diff(arg, x))
                if not integ.has(other(arg)):
                    continue
                reduced = sp.simplify(integ / other(arg))
                if reduced.has(other(arg)):
                    continue
                st = list(steps)
                du = (a if use_sin else -a) * other(arg)
                st.append('Let $u = ' + tl(fn(arg)) + '$. Then $du = ' + tl(du) + bs + ', dx$.')
                expr_u = sp.simplify(reduced.subs(fn(arg), u) / a)
                if not use_sin:
                    expr_u = -expr_u
                if expr_u.has(x):
                    continue
                st.append('The integral becomes ' + mathint(tl(expr_u), 'u') + '.')
                anti_u = _integrate_timeout(expr_u, u, seconds=5)
                st.append('Integrating with respect to $u$ yields $' + tl(anti_u) + ' + C$.')
                back = anti_u.subs(u, fn(arg))
                st.append('Substitute $u = ' + tl(fn(arg)) + '$ back to obtain $' + tl(back) + ' + C$.')
                return final(st, back)
            return None

        def try_even_power_reduction():
            """Even powers of sin/cos via power-reduction; also sin^2 cos^2."""
            # sin^2(ax) cos^2(ax) = (sin 2ax)^2 / 4
            if integ.has(sp.sin) and integ.has(sp.cos):
                for atom in list(integ.atoms(sp.sin)):
                    arg = atom.args[0]
                    a = sp.simplify(sp.diff(arg, x))
                    if a == 0:
                        continue
                    reduced = sp.simplify(integ / (sp.sin(arg) ** 2 * sp.cos(arg) ** 2))
                    if reduced.has(sp.sin(arg)) or reduced.has(sp.cos(arg)) or reduced.has(x):
                        continue
                    st = list(steps)
                    coef_tex = '' if reduced == 1 else tl(reduced)
                    st.append(
                        'Rewrite the product with the double-angle identity $'
                        + bs + 'sin' + bs + 'theta' + bs + 'cos' + bs + 'theta = '
                        + bs + 'frac{1}{2}' + bs + 'sin 2' + bs + 'theta$, so $'
                        + bs + 'sin^{2}' + bs + 'theta' + bs + 'cos^{2}' + bs + 'theta = '
                        + bs + 'frac{1}{4}' + bs + 'sin^{2} 2' + bs + 'theta$.'
                    )
                    st.append(
                        'With $' + bs + 'theta = ' + tl(arg) + '$, $'
                        + tl(integ) + ' = ' + coef_tex + bs + 'frac{1}{4}' + bs + 'sin^{2}'
                        + bs + 'left(' + tl(2 * arg) + bs + 'right)$.'
                    )
                    # Then reduce sin^2(2arg)
                    st.append(
                        'Apply power-reduction: $' + bs + 'sin^{2}' + bs + 'left('
                        + tl(2 * arg) + bs + 'right) = ' + bs + 'frac{1 - '
                        + bs + 'cos' + bs + 'left(' + tl(4 * arg) + bs + 'right)}{2}$.'
                    )
                    rewritten = reduced * sp.Rational(1, 8) * (1 - sp.cos(4 * arg))
                    st.append('The integrand becomes $' + tl(sp.expand(rewritten)) + '$.')
                    cand = reduced * (x / 8 - sp.sin(4 * arg) / (32 * a))
                    try:
                        if sp.simplify(sp.diff(cand, x) - integ) != 0:
                            cand = _integrate_timeout(sp.expand(rewritten), x, seconds=5)
                    except Exception:
                        cand = _integrate_timeout(sp.expand(rewritten), x, seconds=5)
                    st.append('Integrate term by term to obtain $' + tl(cand) + ' + C$.')
                    return final(st, cand)

            # Pure even powers sin^{2k} / cos^{2k}, k >= 1
            for fn, name, sign in ((sp.sin, 'sin', -1), (sp.cos, 'cos', 1)):
                atoms = list(integ.atoms(fn))
                if not atoms:
                    continue
                arg = atoms[0].args[0]
                a = sp.simplify(sp.diff(arg, x))
                if a == 0:
                    continue
                # Extract even power
                pow_n = None
                coef = sp.Integer(1)
                if integ.func == sp.Pow and integ.base == fn(arg):
                    pow_n = integ.exp
                elif integ == fn(arg):
                    continue
                else:
                    leftover_ok = True
                    pow_n = 0
                    for f in sp.Mul.make_args(sp.together(integ)):
                        b, pw = (f.base, f.exp) if f.is_Pow else (f, sp.Integer(1))
                        if b == fn(arg):
                            pow_n += pw
                        elif b.has(sp.sin) or b.has(sp.cos) or b.has(sp.tan) or b.has(sp.sec):
                            leftover_ok = False
                            break
                        else:
                            coef *= f
                    if not leftover_ok:
                        continue
                try:
                    n = int(pow_n)
                except Exception:
                    continue
                if n < 2 or n % 2 != 0:
                    continue
                leftover = sp.simplify(integ / (coef * fn(arg) ** n))
                if leftover != 1:
                    continue
                st = list(steps)
                half = sp.Rational(1, 2)
                if n == 2:
                    if sign < 0:
                        st.append(
                            'Use the power-reduction identity $' + bs + 'sin^{2}' + bs + 'theta = '
                            + bs + 'frac{1 - ' + bs + 'cos 2' + bs + 'theta}{2}$.'
                        )
                        st.append(
                            'With $' + bs + 'theta = ' + tl(arg) + '$, rewrite the integrand: $'
                            + tl(integ) + ' = ' + ('' if coef == 1 else tl(coef))
                            + bs + 'frac{1 - ' + bs + 'cos' + bs + 'left(' + tl(2 * arg)
                            + bs + 'right)}{2}$.'
                        )
                        rewritten = coef * half * (1 - sp.cos(2 * arg))
                        cand = coef * (x / 2 - sp.sin(2 * arg) / (4 * a))
                    else:
                        st.append(
                            'Use the power-reduction identity $' + bs + 'cos^{2}' + bs + 'theta = '
                            + bs + 'frac{1 + ' + bs + 'cos 2' + bs + 'theta}{2}$.'
                        )
                        st.append(
                            'With $' + bs + 'theta = ' + tl(arg) + '$, rewrite the integrand: $'
                            + tl(integ) + ' = ' + ('' if coef == 1 else tl(coef))
                            + bs + 'frac{1 + ' + bs + 'cos' + bs + 'left(' + tl(2 * arg)
                            + bs + 'right)}{2}$.'
                        )
                        rewritten = coef * half * (1 + sp.cos(2 * arg))
                        cand = coef * (x / 2 + sp.sin(2 * arg) / (4 * a))
                    st.append('The integral becomes ' + mathint(tl(sp.expand(rewritten))) + '.')
                    try:
                        if sp.simplify(sp.diff(cand, x) - integ) != 0:
                            cand = _integrate_timeout(sp.expand(rewritten), x, seconds=5)
                    except Exception:
                        cand = _integrate_timeout(sp.expand(rewritten), x, seconds=5)
                    st.append('Integrate term by term to obtain $' + tl(cand) + ' + C$.')
                    return final(st, cand)

                # n >= 4 even: apply power-reduction to the actual power
                if sign < 0:
                    id_line = (
                        'Use the power-reduction identity $' + bs + 'sin^{2}' + bs + 'theta = '
                        + bs + 'frac{1 - ' + bs + 'cos 2' + bs + 'theta}{2}$.'
                    )
                    st.append(id_line)
                    st.append(
                        'Write $' + bs + 'sin^{' + str(n) + '} = (' + bs + 'sin^{2})^{'
                        + str(n // 2) + '}$ and apply the identity to the actual power with $'
                        + bs + 'theta = ' + tl(arg) + '$.'
                    )
                    # Build ( (1-cos(2arg))/2 )^(n/2)
                    base_red = half * (1 - sp.cos(2 * arg))
                    rewritten = coef * sp.expand(base_red ** (n // 2))
                    # Further reduce any remaining cos^2 of multiple angles
                    rewritten = sp.expand(rewritten.rewrite(sp.cos))
                    # Prefer expanding cos^2 via power reduction once more when present
                    # Manual expand for n==4 (most common generated case)
                    if n == 4:
                        st.append(
                            'First $' + bs + 'sin^{2}' + bs + 'left(' + tl(arg) + bs + 'right) = '
                            + bs + 'frac{1 - ' + bs + 'cos' + bs + 'left(' + tl(2 * arg)
                            + bs + 'right)}{2}$, so $' + bs + 'sin^{4}' + bs + 'left('
                            + tl(arg) + bs + 'right) = ' + bs + 'left(' + bs + 'frac{1 - '
                            + bs + 'cos' + bs + 'left(' + tl(2 * arg) + bs + 'right)}{2}'
                            + bs + 'right)^{2}$.'
                        )
                        rewritten = coef * sp.expand((half * (1 - sp.cos(2 * arg))) ** 2)
                        # Reduce cos^2(2arg)
                        c2 = sp.cos(2 * arg) ** 2
                        rewritten = rewritten.subs(c2, half * (1 + sp.cos(4 * arg)))
                        rewritten = sp.expand(rewritten)
                        st.append(
                            'Expand and reduce $' + bs + 'cos^{2}' + bs + 'left('
                            + tl(2 * arg) + bs + 'right) = ' + bs + 'frac{1 + '
                            + bs + 'cos' + bs + 'left(' + tl(4 * arg) + bs + 'right)}{2}$: '
                            'the rewritten integrand is $' + tl(rewritten) + '$.'
                        )
                    else:
                        st.append('The rewritten integrand is $' + tl(sp.expand(rewritten)) + '$.')
                        rewritten = sp.expand(rewritten)
                else:
                    st.append(
                        'Use the power-reduction identity $' + bs + 'cos^{2}' + bs + 'theta = '
                        + bs + 'frac{1 + ' + bs + 'cos 2' + bs + 'theta}{2}$.'
                    )
                    st.append(
                        'Write $' + bs + 'cos^{' + str(n) + '} = (' + bs + 'cos^{2})^{'
                        + str(n // 2) + '}$ and apply the identity to the actual power with $'
                        + bs + 'theta = ' + tl(arg) + '$.'
                    )
                    if n == 4:
                        st.append(
                            'First $' + bs + 'cos^{2}' + bs + 'left(' + tl(arg) + bs + 'right) = '
                            + bs + 'frac{1 + ' + bs + 'cos' + bs + 'left(' + tl(2 * arg)
                            + bs + 'right)}{2}$, so $' + bs + 'cos^{4}' + bs + 'left('
                            + tl(arg) + bs + 'right) = ' + bs + 'left(' + bs + 'frac{1 + '
                            + bs + 'cos' + bs + 'left(' + tl(2 * arg) + bs + 'right)}{2}'
                            + bs + 'right)^{2}$.'
                        )
                        rewritten = coef * sp.expand((half * (1 + sp.cos(2 * arg))) ** 2)
                        c2 = sp.cos(2 * arg) ** 2
                        rewritten = rewritten.subs(c2, half * (1 + sp.cos(4 * arg)))
                        rewritten = sp.expand(rewritten)
                        st.append(
                            'Expand and reduce $' + bs + 'cos^{2}' + bs + 'left('
                            + tl(2 * arg) + bs + 'right) = ' + bs + 'frac{1 + '
                            + bs + 'cos' + bs + 'left(' + tl(4 * arg) + bs + 'right)}{2}$: '
                            'the rewritten integrand is $' + tl(rewritten) + '$.'
                        )
                    else:
                        base_red = half * (1 + sp.cos(2 * arg))
                        rewritten = coef * sp.expand(base_red ** (n // 2))
                        st.append('The rewritten integrand is $' + tl(sp.expand(rewritten)) + '$.')
                        rewritten = sp.expand(rewritten)
                st.append('The integral becomes ' + mathint(tl(rewritten)) + '.')
                # Preferred closed form for n==4
                if n == 4:
                    # coef * (3/8 x +/- sin(2arg)/(4a) + sin(4arg)/(32a)) with signs
                    # sin^4: 3x/8 - sin(2a)/(4a)*? For arg=ax, a=diff: bank sin^4(3x): 3x/8 - sin(6x)/12 + sin(12x)/96
                    # = 3x/8 - sin(2arg)/(4*a) wait: sin(6x)/12 = sin(2*3x)/(4*3) yes
                    # + sin(12x)/96 = sin(4*3x)/(32*3)
                    if sign < 0:
                        cand = coef * (sp.Rational(3, 8) * x - sp.sin(2 * arg) / (4 * a) + sp.sin(4 * arg) / (32 * a))
                    else:
                        cand = coef * (sp.Rational(3, 8) * x + sp.sin(2 * arg) / (4 * a) + sp.sin(4 * arg) / (32 * a))
                else:
                    cand = _integrate_timeout(rewritten, x, seconds=5)
                try:
                    if sp.simplify(sp.diff(cand, x) - integ) != 0:
                        cand = _integrate_timeout(rewritten, x, seconds=5)
                except Exception:
                    cand = _integrate_timeout(rewritten, x, seconds=5)
                st.append('Integrate term by term to obtain $' + tl(cand) + ' + C$.')
                return final(st, cand)
            return None

        def try_exp_chain():
            if not integ.has(sp.exp):
                return None
            # Do not hijack e^{ax} sin/cos with u = ax
            if (integ.has(sp.sin) or integ.has(sp.cos)):
                has_quad = False
                for atom in integ.atoms(sp.exp):
                    ug = atom.args[0]
                    if ug.has(x ** 2) or (ug.is_Mul and any(
                        (f.is_Pow and f.base == x and f.exp == 2) or f == x ** 2
                        for f in sp.Mul.make_args(ug)
                    )):
                        has_quad = True
                if not has_quad:
                    return None
            for atom in integ.atoms(sp.exp):
                ug = atom.args[0]
                dug = sp.diff(ug, x)
                if dug == 0:
                    continue
                is_quad = ug.has(x ** 2) or (ug.is_Mul and any(
                    f == x ** 2 or (f.is_Pow and f.base == x and f.exp == 2)
                    for f in sp.Mul.make_args(ug)
                ))
                if is_quad:
                    a_coef = sp.simplify(ug / x ** 2)
                    if a_coef.is_number and a_coef != 0:
                        for use_u in (ug, x ** 2):
                            dug2 = sp.diff(use_u, x)
                            ratio = sp.simplify(integ / dug2)
                            ratio_u = ratio.subs(atom, sp.exp(a_coef * u if use_u == x ** 2 else u))
                            ratio_u = sp.simplify(ratio_u.subs(x ** 2, u if use_u == x ** 2 else u / a_coef))
                            if ratio_u.has(x):
                                continue
                            st = list(steps)
                            st.append('Let $u = ' + tl(use_u) + '$. Then $du = ' + tl(dug2) + bs + ', dx$.')
                            st.append('The integral becomes ' + mathint(tl(ratio_u), 'u') + '.')
                            needs_parts = False
                            for f in sp.Mul.make_args(sp.together(ratio_u)):
                                if f == u or (f.is_Pow and f.base == u and f.exp.is_Integer and f.exp >= 1):
                                    needs_parts = True
                            if needs_parts or 'integration-by-parts' in techs:
                                st.append('The remaining integrand is a polynomial times an exponential, so integrate by parts in $u$.')
                                poly_u = None
                                for f in sp.Mul.make_args(sp.together(ratio_u)):
                                    if f == u or (f.is_Pow and f.base == u and f.exp.is_Integer and f.exp > 0):
                                        poly_u = f
                                if poly_u is not None:
                                    rest_u = sp.simplify(ratio_u / poly_u)
                                    v_u = sp.integrate(rest_u, u)
                                    rem = sp.simplify(v_u * sp.diff(poly_u, u))
                                    st.append(
                                        'Let $U = ' + tl(poly_u) + '$ and $dV = ' + tl(rest_u) + bs + ', du$. '
                                        'Then $dU = ' + tl(sp.diff(poly_u, u)) + bs + ', du$ and $V = ' + tl(v_u) + '$.'
                                    )
                                    st.append(
                                        'So $UV - ' + bs + 'int V' + bs + ', dU = '
                                        + tl(poly_u * v_u) + ' - ' + mathint(tl(rem), 'u')[1:-1] + '$.'
                                    )
                            anti_u = _integrate_timeout(ratio_u, u, seconds=5)
                            st.append('Integrating with respect to $u$ yields $' + tl(anti_u) + ' + C$.')
                            back = anti_u.subs(u, use_u)
                            st.append('Substitute $u = ' + tl(use_u) + '$ back to obtain $' + tl(back) + ' + C$.')
                            return final(st, back)
                ratio = sp.simplify(integ / dug)
                ratio_u = ratio.subs(atom, sp.exp(u))
                if ratio_u.has(x):
                    ratio_u = sp.simplify(ratio.subs(atom, sp.exp(u)).subs(ug, u))
                if ratio_u.has(x) or ratio_u.has(sp.sin) or ratio_u.has(sp.cos):
                    continue
                st = list(steps)
                st.append('Let $u = ' + tl(ug) + '$. Then $du = ' + tl(dug) + bs + ', dx$.')
                st.append('The integral becomes ' + mathint(tl(ratio_u), 'u') + '.')
                anti_u = _integrate_timeout(ratio_u, u, seconds=5)
                st.append('Integrating with respect to $u$ yields $' + tl(anti_u) + ' + C$.')
                back = anti_u.subs(u, ug)
                st.append('Substitute $u = ' + tl(ug) + '$ back to obtain $' + tl(back) + ' + C$.')
                return final(st, back)
            return None

        def try_poly_inner():
            # Integrands of the form f(x^2+c) * x only (even f)
            try:
                # Exp chain (including x^n e^{a x^2}) belongs to try_exp_chain / parts
                if integ.has(sp.exp):
                    return None
                # Reject trig of linear x (parts / cyclic / etc.)
                for atom in list(integ.atoms(sp.sin, sp.cos, sp.tan, sp.sec, sp.log)):
                    arg = atom.args[0]
                    if sp.diff(sp.diff(arg, x), x) == 0 and sp.diff(arg, x) != 0:
                        # linear argument: not a poly-inner substitution
                        return None
                # Do not steal improper rationals that belong to division / partial fractions
                if primary in ("partial-fractions",) or (
                    primary == "basic" and "partial-fractions" in techs
                ):
                    return None
                ratio = sp.together(integ / x)
                # f must be even in x (function of x^2)
                if sp.simplify(ratio.subs(x, -x) - ratio) != 0:
                    return None
                # Exact insides appearing under a power/root or as a factor
                insides = []
                for atom in list(integ.atoms(sp.Pow)):
                    insides.append(sp.simplify(atom.base))
                for atom in list(integ.atoms(sp.log)):
                    insides.append(sp.simplify(atom.args[0]))
                num_r, den_r = sp.fraction(sp.together(ratio))
                for piece in (num_r, den_r):
                    try:
                        insides.append(sp.simplify(piece))
                    except Exception:
                        pass
                best = None  # (score_tuple, base, ratio_u)
                for c in range(0, 21):
                    base = x ** 2 + c
                    ru = sp.simplify(ratio.subs(base, u))
                    if ru.has(x):
                        continue
                    # Prefer u that matches an expression already inside the integrand
                    appear_pen = 0 if any(sp.simplify(base - inn) == 0 for inn in insides) else 1
                    # Penalize remaining u+k shifts under roots/powers (chosen u was off by a constant)
                    shift_pen = 0
                    for atom in list(ru.atoms(sp.Pow)):
                        b0 = atom.base
                        if b0.is_Add and u in getattr(b0, "free_symbols", set()):
                            shift_pen += 2
                    term_pen = len(sp.Add.make_args(sp.expand(ru)))
                    score = (appear_pen, shift_pen, term_pen)
                    if best is None or score < best[0]:
                        best = (score, base, ru)
                if best is not None:
                    _, base, ratio_u = best
                    st = list(steps)
                    st.append('Let $u = ' + tl(base) + '$. Then $du = 2x' + bs + ', dx$, so $x' + bs + ', dx = ' + bs + 'frac{1}{2}' + bs + ', du$.')
                    expr_u = sp.simplify(ratio_u / 2)
                    st.append('The integral becomes ' + mathint(tl(expr_u), 'u') + '.')
                    anti_u = _integrate_timeout(expr_u, u, seconds=5)
                    # Keep anti_u unexpanded when it is a power of u
                    st.append('Integrating with respect to $u$ yields $' + tl(anti_u) + ' + C$.')
                    back = anti_u.subs(u, base)
                    st.append('Substitute $u = ' + tl(base) + '$ back to obtain $' + tl(back) + ' + C$.')
                    return final(st, back)
            except Exception:
                pass
            A = sp.Wild('A')
            m = integ.match(x * sp.sqrt(A - x ** 2))
            if m and m[A].is_number and m[A] > 0:
                base = m[A] - x ** 2
                st = list(steps)
                st.append('Let $u = ' + tl(m[A]) + ' - x^{2}$. Then $du = -2x' + bs + ', dx$, so $x' + bs + ', dx = -' + bs + 'frac{1}{2}' + bs + ', du$.')
                st.append('The integral becomes ' + mathint('-' + bs + 'frac{1}{2}' + bs + 'sqrt{u}', 'u') + '.')
                anti_u = sp.integrate(-sp.Rational(1, 2) * sp.sqrt(u), u)
                st.append('Integrating with respect to $u$ yields $' + tl(anti_u) + ' + C$.')
                back = anti_u.subs(u, base)
                st.append('Substitute $u = ' + tl(base) + '$ back to obtain $' + tl(back) + ' + C$.')
                return final(st, back)
            num, den = sp.fraction(sp.together(integ))
            try:
                coeffs = sp.Poly(sp.expand(den), x).all_coeffs()
                nc = sp.Poly(sp.expand(num), x).all_coeffs()
            except Exception:
                coeffs, nc = None, None
            if coeffs is not None and len(coeffs) == 5 and coeffs[0] == 1 and coeffs[1] == coeffs[2] == coeffs[3] == 0 and nc is not None and len(nc) == 2 and nc[1] == 0:
                a_const, k = coeffs[4], nc[0]
                st = list(steps)
                st.append('Let $u = x^{2}$. Then $du = 2x' + bs + ', dx$, so $x' + bs + ', dx = ' + bs + 'frac{1}{2}' + bs + ', du$.')
                expr_u = sp.simplify(k / 2 / (u ** 2 + a_const))
                st.append('The integral becomes ' + mathint(tl(expr_u), 'u') + '.')
                anti_u = _integrate_timeout(expr_u, u, seconds=5)
                st.append('Integrating with respect to $u$ yields $' + tl(anti_u) + ' + C$.')
                back = anti_u.subs(u, x ** 2)
                st.append('Substitute $u = x^{2}$ back to obtain $' + tl(back) + ' + C$.')
                return final(st, back)
            return None


        def try_log_den():
            num, den = sp.fraction(sp.together(integ))
            if den == 1:
                return None
            dden = sp.diff(den, x)
            if sp.simplify(num - dden) != 0:
                return None
            st = list(steps)
            st.append('The numerator is the derivative of the denominator.')
            st.append('Let $u = ' + tl(den) + '$. Then $du = ' + tl(dden) + bs + ', dx$.')
            st.append('The integral becomes ' + mathint(bs + 'frac{1}{u}', 'u') + ' = $' + bs + 'ln' + bs + 'left|{u}' + bs + 'right| + C$.')
            den_f = sp.factor(den)
            # Prefer ln|(x-a)(x-b)| or sum of ln|linear| without nested Abs
            linears = []
            for f in sp.Mul.make_args(sp.Mul(den_f, 1)):
                base, exp = (f.base, int(f.exp)) if f.is_Pow else (f, 1)
                if base.is_number:
                    continue
                try:
                    if sp.Poly(sp.expand(base), x).degree() == 1 and exp == 1:
                        linears.append(base)
                except Exception:
                    pass
            if len(linears) >= 2:
                back = sum((sp.log(sp.Abs(L)) for L in linears), sp.Integer(0))
                back_tex = ' + '.join(bs + 'ln' + bs + 'left|' + tl(L) + bs + 'right|' for L in linears)
                st.append('Back-substitute to obtain $' + back_tex + ' + C$.')
                out = final(st, back)
                out[-1] = 'Therefore ' + mathint(tl(integ))[:-1] + ' = ' + back_tex + ' + C$.'
                return out
            back_tex = bs + 'ln' + bs + 'left|' + tl(den_f) + bs + 'right|'
            st.append('Back-substitute to obtain $' + back_tex + ' + C$.')
            out = final(st, sp.log(sp.Abs(den_f)))
            out[-1] = 'Therefore ' + mathint(tl(integ))[:-1] + ' = ' + back_tex + ' + C$.'
            return out


        def _pf_term_latex(t):
            t = sp.together(t)
            num, den = sp.fraction(t)
            den_f = sp.factor(den)
            if den_f == 1:
                return tl(sp.simplify(num))
            return bs + 'frac{' + tl(sp.simplify(num)) + '}{' + tl(den_f) + '}'

        def try_pf():
            xx = sp.Symbol('x')
            integ_x = integ.subs(x, xx)
            # Reject cancelled / single-linear-factor forms — not genuine PF problems
            cancelled = sp.cancel(sp.together(integ_x))
            num_c, den_c = sp.fraction(sp.together(cancelled))
            try:
                deg_d_c = sp.degree(sp.Poly(sp.expand(den_c), xx)) if den_c != 1 else 0
            except Exception:
                deg_d_c = 0
            if den_c == 1 or deg_d_c < 2:
                return None
            num, den = sp.fraction(sp.together(integ_x))
            if den == 1:
                return None
            st = list(steps)
            poly = 0
            integ2 = sp.together(integ_x)
            try:
                deg_n = sp.degree(sp.Poly(sp.expand(num), xx))
                deg_d = sp.degree(sp.Poly(sp.expand(den), xx))
            except Exception:
                return None
            if deg_n >= deg_d:
                q, r = sp.div(sp.Poly(sp.expand(num), xx), sp.Poly(sp.expand(den), xx))
                st.append(
                    'The fraction is improper. Divide first: $' + tl(integ) + ' = '
                    + tl(q.as_expr()) + ' + ' + bs + 'frac{' + tl(r.as_expr()) + '}{' + tl(sp.factor(den)) + '}$.'
                )
                integ2 = sp.simplify(r.as_expr() / den)
                poly = q.as_expr()
            num2, den2 = sp.fraction(sp.together(integ2))
            den2_f = sp.factor(den2)
            if sp.simplify(den2_f - den2) != 0:
                st.append('Factor the denominator: $' + _pf_term_latex(integ2) + ' = ' + bs + 'frac{' + tl(num2) + '}{' + tl(den2_f) + '}$.')
                integ2 = num2 / den2_f
            apart = sp.apart(integ2, xx)
            pieces_xx = [t for t in sp.Add.make_args(apart) if t != 0]
            def _clean_log_abs(expr):
                out = expr
                for atom in list(out.atoms(sp.log)):
                    arg = atom.args[0]
                    core = arg.args[0] if arg.func == sp.Abs else arg
                    if core.is_Mul:
                        nums = [f for f in sp.Mul.make_args(core) if f.is_number]
                        rests = [f for f in sp.Mul.make_args(core) if not f.is_number]
                        if nums and rests:
                            out = out.subs(atom, sp.log(sp.Abs(sp.Mul(*rests))))
                            continue
                    if core.is_Add:
                        try:
                            lin = sp.Poly(sp.expand(core), xx)
                            if lin.degree() == 1:
                                a_coef, b_coef = lin.all_coeffs()
                                if a_coef != 0 and a_coef != 1:
                                    out = out.subs(atom, sp.log(sp.Abs(xx + b_coef / a_coef)))
                                    continue
                        except Exception:
                            pass
                    if arg.func != sp.Abs:
                        out = out.subs(atom, sp.log(sp.Abs(arg)))
                return out

            if len(pieces_xx) <= 1 and poly == 0:
                # Single term after cancel — not a partial-fraction decomposition
                return None
            if len(pieces_xx) > 1:
                rhs_parts = [_pf_term_latex(t) for t in pieces_xx]
                rhs = ' + '.join(rhs_parts).replace('+ -', '- ')
                lhs = _pf_term_latex(integ2)
                if rhs.replace(' ', '') != lhs.replace(' ', ''):
                    st.append('Decompose into partial fractions: $' + lhs + ' = ' + rhs + '$.')
                else:
                    st.append('Decompose into partial fractions: $' + lhs + ' = ' + rhs + '$.')
            elif poly != 0 and len(pieces_xx) == 1:
                # Improper with a single proper remainder term still shows the split
                st.append(
                    'After division, the proper remainder is $' + _pf_term_latex(pieces_xx[0]) + '$.'
                )
            if poly != 0:
                pieces_xx = [poly] + list(pieces_xx)
            piece_antis = []
            for t in pieces_xx[:6]:
                ti = sp.integrate(t, xx)
                ti_disp = _clean_log_abs(ti)
                piece_antis.append(ti_disp)
                st.append(
                    '$' + bs + 'displaystyle' + bs + 'int ' + _pf_term_latex(t) + bs + ', dx = '
                    + tl(ti_disp) + '$.'
                )
            if piece_antis:
                combined = _clean_log_abs(sp.Add(*piece_antis))
                return final(st, combined)
            return final(st)

        def try_parts():
            st = list(steps)
            m = sp.Wild('m'); a = sp.Wild('a'); b = sp.Wild('b')
            d = integ.match(m * sp.exp(a * x) * sp.sin(b * x))
            if not d:
                d = integ.match(sp.exp(a * x) * sp.sin(b * x))
                if d:
                    d[m] = 1
            if d and all(d[k].is_number for k in (m, a, b) if k in d):
                aa, bb, mm = d[a], d[b], d[m]
                ax = 'x' if aa == 1 else tl(aa) + 'x'
                bx = 'x' if bb == 1 else tl(bb) + 'x'
                st.append('This is a cyclic integration-by-parts integral (exponential times sine).')
                st.append('Let $I = ' + mathint(tl(integ))[1:-1] + '$.')
                st.append('Let $u = ' + bs + 'sin{' + bx + '}$ and $dv = ' + ('' if mm == 1 else tl(mm)) + 'e^{' + ax + '}' + bs + ', dx$.')
                st.append('Then $du = ' + tl(bb * sp.cos(bb * x)) + bs + ', dx$ and $v = ' + tl(mm * sp.exp(aa * x) / aa) + '$.')
                st.append(
                    'So $I = '
                    + tl(mm * sp.sin(bb * x) * sp.exp(aa * x) / aa)
                    + ' - ' + mathint(tl(mm * bb / aa * sp.exp(aa * x) * sp.cos(bb * x)))[1:-1] + '$.'
                )
                # Second parts on cos integral
                st.append('Apply parts again to the cosine integral: let $u = ' + bs + 'cos{' + bx + '}$ and $dv = ' + tl(mm * bb / aa) + 'e^{' + ax + '}' + bs + ', dx$.')
                st.append('Then $du = ' + tl(-bb * sp.sin(bb * x)) + bs + ', dx$ and $v = ' + tl(mm * bb / aa * sp.exp(aa * x) / aa) + '$.')
                # After second parts: I = A sin e - (B cos e - (-C) int sin e) = A sin e - B cos e - D I
                # Standard result: I = e^{ax}(a sin(bx) - b cos(bx))/(a^2+b^2) for mm=1
                coef_cos = mm * bb / aa
                v2 = coef_cos * sp.exp(aa * x) / aa
                rem_after = sp.simplify((-bb) * v2)  # coefficient of sin in the new integral (times e is already in)
                # I = (mm/aa) e sin - [ (mm*bb/aa^2) e cos - int (mm*bb/aa^2)*(-bb) e sin ]
                # I = (mm/aa) e sin - (mm*bb/aa^2) e cos - (mm*bb^2/aa^2) I / mm? wait
                # int e sin with coef mm; after first: I = (mm/a)e sin - (mm b/a) int e cos
                # second on int e cos: u=cos, dv=e dx, v=e/a, du=-b sin dx
                # int e cos = (e/a) cos - int (e/a)(-b) sin = (e/a)cos + (b/a) int e sin
                # so I = (mm/a)e sin - (mm b/a)[ (e/a)cos + (b/a)(I/mm) ]
                # I = (mm/a)e sin - (mm b/a^2) e cos - (mm b^2/a^2)(I/mm)
                # I = (mm/a)e sin - (mm b/a^2)e cos - (b^2/a^2) I
                # I (1 + b^2/a^2) = ...
                st.append(
                    'The cosine integral becomes $'
                    + tl(mm * bb / (aa ** 2) * sp.exp(aa * x) * sp.cos(bb * x))
                    + ' + ' + mathint(tl(mm * bb ** 2 / (aa ** 2) * sp.exp(aa * x) * sp.sin(bb * x)))[1:-1] + '$.'
                )
                st.append(
                    'Substitute back: $I = '
                    + tl(mm / aa * sp.exp(aa * x) * sp.sin(bb * x))
                    + ' - '
                    + tl(mm * bb / (aa ** 2) * sp.exp(aa * x) * sp.cos(bb * x))
                    + ' - ' + tl(bb ** 2 / (aa ** 2)) + ' I$.'
                )
                st.append(
                    'Collect the $I$ terms: $I' + bs + 'left(1 + '
                    + tl(bb ** 2 / (aa ** 2))
                    + bs + 'right) = '
                    + tl(mm / aa * sp.exp(aa * x) * sp.sin(bb * x))
                    + ' - '
                    + tl(mm * bb / (aa ** 2) * sp.exp(aa * x) * sp.cos(bb * x))
                    + '$.'
                )
                st.append('Solve for $I$ to obtain $' + tl(ans) + ' + C$.')
                return final(st)
            d2 = integ.match(m * sp.exp(a * x) * sp.cos(b * x))
            if not d2:
                d2 = integ.match(sp.exp(a * x) * sp.cos(b * x))
                if d2:
                    d2[m] = 1
            if d2 and all(d2[k].is_number for k in (m, a, b) if k in d2):
                aa, bb, mm = d2[a], d2[b], d2[m]
                ax = 'x' if aa == 1 else tl(aa) + 'x'
                bx = 'x' if bb == 1 else tl(bb) + 'x'
                st.append('This is a cyclic integration-by-parts integral (exponential times cosine).')
                st.append('Let $I = ' + mathint(tl(integ))[1:-1] + '$.')
                st.append('Let $u = ' + bs + 'cos{' + bx + '}$ and $dv = ' + ('' if mm == 1 else tl(mm)) + 'e^{' + ax + '}' + bs + ', dx$.')
                st.append('Then $du = ' + tl(-bb * sp.sin(bb * x)) + bs + ', dx$ and $v = ' + tl(mm * sp.exp(aa * x) / aa) + '$.')
                st.append(
                    'So $I = '
                    + tl(mm * sp.cos(bb * x) * sp.exp(aa * x) / aa)
                    + ' - ' + mathint(tl(-mm * bb / aa * sp.exp(aa * x) * sp.sin(bb * x)))[1:-1] + '$.'
                )
                st.append('Apply parts again to the sine integral; the original integral $I$ reappears.')
                st.append(
                    'After the second parts step, collect $I$ terms and solve to obtain $' + tl(ans) + ' + C$.'
                )
                # Show algebra briefly
                st.append(
                    'Explicitly: the second parts yields a multiple of $I$, so '
                    '$I' + bs + 'left(1 + ' + tl(bb ** 2 / (aa ** 2)) + bs + 'right)$ equals an elementary expression; divide to get $I$.'
                )
                return final(st)
            if integ.has(sp.log):
                lg = list(integ.atoms(sp.log))[0]
                rest = sp.simplify(integ / lg)
                v = sp.integrate(rest, x)
                st.append('Let $u = ' + tl(lg) + '$ and $dv = ' + tl(rest) + bs + ', dx$.')
                st.append('Then $du = ' + tl(sp.diff(lg, x)) + bs + ', dx$ and $v = ' + tl(v) + '$.')
                rem = sp.simplify(v * sp.diff(lg, x))
                st.append(
                    'Evaluate $uv - ' + bs + 'int v' + bs + ', du = '
                    + tl(lg * v) + ' - ' + mathint(tl(rem))[1:-1] + '$.'
                )
                _plf_r = _parts_log_form(integ)
                st.append('The result is $' + (_plf_r[2] if _plf_r is not None else tl(ans)) + ' + C$.')
                return final(st)
            poly = None
            for f in sp.Mul.make_args(integ):
                if f == x or (f.is_Pow and f.base == x and f.exp.is_Integer and f.exp > 0):
                    poly = f
            if poly is not None:
                rest = sp.simplify(integ / poly)
                if rest.has(sp.sqrt):
                    return None
                # Repeated parts: show each degree step
                cur_poly = poly
                cur_integ = integ
                remaining = integ
                deg = 1 if poly == x else int(poly.exp)
                for step_i in range(deg):
                    p_factor = x ** (deg - step_i) if (deg - step_i) > 1 else x
                    # use actual factor from remaining
                    pf = None
                    for f in sp.Mul.make_args(sp.together(remaining)):
                        if f == x or (f.is_Pow and f.base == x and f.exp.is_Integer and f.exp > 0):
                            pf = f
                    if pf is None:
                        break
                    rrest = sp.simplify(remaining / pf)
                    vv = sp.integrate(rrest, x)
                    st.append('Let $u = ' + tl(pf) + '$ and $dv = ' + tl(rrest) + bs + ', dx$.')
                    st.append('Then $du = ' + tl(sp.diff(pf, x)) + bs + ', dx$ and $v = ' + tl(vv) + '$.')
                    rem = sp.simplify(vv * sp.diff(pf, x))
                    st.append(
                        'Evaluate $uv - ' + bs + 'int v' + bs + ', du = '
                        + tl(pf * vv) + ' - ' + mathint(tl(rem))[1:-1] + '$.'
                    )
                    remaining = rem
                rem_anti = _integrate_timeout(remaining, x, seconds=5)
                if rem_anti is None:
                    rem_anti = sp.integrate(remaining, x)
                if remaining.has(sp.sin) or remaining.has(sp.cos) or remaining.has(sp.tan):
                    kind = 'trigonometric'
                elif remaining.has(sp.exp):
                    kind = 'exponential'
                elif remaining.has(sp.log):
                    kind = 'logarithmic'
                else:
                    kind = 'remaining'
                st.append(
                    'The remaining ' + kind + ' integral is ' + mathint(tl(remaining))[:-1]
                    + ' = ' + tl(rem_anti) + ' + C$.'
                )
                st.append('Combining all pieces yields $' + tl(ans) + ' + C$.')
                return final(st)
            st.append('Choose $u$ and $dv$ by LIATE, compute $du$ and $v$, and evaluate $uv - ' + bs + 'int v' + bs + ', du$.')
            st.append('The result is $' + tl(ans) + ' + C$.')
            return final(st)


        def try_trigsub():
            st = list(steps)
            A = sp.Wild('A')
            m = integ.match(1 / sp.sqrt(A - x ** 2))
            if m and m[A].is_number and m[A] > 0:
                aa = sp.sqrt(m[A])
                st.append('The form $' + bs + 'sqrt{a^{2} - x^{2}}$ with $a = ' + tl(aa) + '$ suggests $x = ' + tl(aa) + bs + 'sin' + bs + 'theta$.')
                st.append('Then $dx = ' + tl(aa) + bs + 'cos' + bs + 'theta' + bs + ', d' + bs + 'theta$ and $' + bs + 'sqrt{a^{2} - x^{2}} = ' + tl(aa) + bs + 'cos' + bs + 'theta$.')
                st.append('The integral simplifies to $' + bs + 'displaystyle' + bs + 'int 1' + bs + ', d' + bs + 'theta = ' + bs + 'theta + C$.')
                th_expr = sp.asin(x / aa)
                st.append('Back-substitute $' + bs + 'theta = ' + bs + 'arcsin' + bs + 'left(' + (tl(x) if aa == 1 else bs + 'frac{x}{' + tl(aa) + '}') + bs + 'right)$ to obtain $' + tl(th_expr) + ' + C$.')
                return final(st, th_expr)
            m = integ.match(1 / (x ** 2 + A))
            if m and m[A].is_number and m[A] > 0:
                aa = sp.sqrt(m[A])
                st.append('The form $a^{2} + x^{2}$ with $a = ' + tl(aa) + '$ suggests $x = ' + tl(aa) + bs + 'tan' + bs + 'theta$, or the standard arctangent formula.')
                st.append('Then $dx = ' + tl(aa) + bs + 'sec^{2}' + bs + 'theta' + bs + ', d' + bs + 'theta$.')
                st.append(
                    'After using $1 + ' + bs + 'tan^{2}' + bs + 'theta = ' + bs + 'sec^{2}' + bs + 'theta$, the integral becomes $'
                    + bs + 'displaystyle' + bs + 'int ' + bs + 'frac{1}{' + tl(aa) + '}' + bs + ', d' + bs + 'theta = '
                    + bs + 'frac{1}{' + tl(aa) + '}' + bs + 'theta + C$.'
                )
                back = (1 / aa) * sp.atan(x / aa)
                st.append('Back-substitute $' + bs + 'theta = ' + bs + 'arctan' + bs + 'left(' + bs + 'frac{x}{' + tl(aa) + '}' + bs + 'right)$ to obtain $' + tl(back) + ' + C$.')
                return final(st, back)
            m = integ.match(1 / sp.sqrt(x ** 2 + A))
            if m and m[A].is_number and m[A] > 0:
                aa = sp.sqrt(m[A])
                st.append('The form $' + bs + 'sqrt{x^{2} + a^{2}}$ with $a = ' + tl(aa) + '$ suggests $x = ' + tl(aa) + bs + 'tan' + bs + 'theta$.')
                st.append('Then $dx = ' + tl(aa) + bs + 'sec^{2}' + bs + 'theta' + bs + ', d' + bs + 'theta$ and $' + bs + 'sqrt{x^{2} + a^{2}} = ' + tl(aa) + bs + 'sec' + bs + 'theta$.')
                st.append('The integral becomes $' + bs + 'displaystyle' + bs + 'int ' + bs + 'sec' + bs + 'theta' + bs + ', d' + bs + 'theta$.')
                st.append('Integrating gives $' + bs + 'ln' + bs + 'left|' + bs + 'sec' + bs + 'theta + ' + bs + 'tan' + bs + 'theta' + bs + 'right| + C$.')
                st.append(
                    'Back-substitute using $' + bs + 'tan' + bs + 'theta = ' + bs + 'frac{x}{' + tl(aa) + '}$ and $'
                    + bs + 'sec' + bs + 'theta = ' + bs + 'frac{' + bs + 'sqrt{x^{2}+' + tl(m[A]) + '}}{' + tl(aa) + '}$ to obtain $'
                    + tl(ans) + ' + C$.'
                )
                return final(st)
            m = integ.match(sp.sqrt(x ** 2 - A) / x)
            if m and m[A].is_number and m[A] > 0:
                aa = sp.sqrt(m[A])
                st.append('The form $' + bs + 'sqrt{x^{2} - a^{2}}$ with $a = ' + tl(aa) + '$ suggests $x = ' + tl(aa) + bs + 'sec' + bs + 'theta$ (with $|x| > a$).')
                st.append('Then $dx = ' + tl(aa) + bs + 'sec' + bs + 'theta' + bs + 'tan' + bs + 'theta' + bs + ', d' + bs + 'theta$ and $' + bs + 'sqrt{x^{2} - a^{2}} = ' + tl(aa) + bs + 'tan' + bs + 'theta$.')
                st.append(
                    'The integral becomes $' + bs + 'displaystyle' + bs + 'int '
                    + tl(aa) + bs + 'tan^{2}' + bs + 'theta' + bs + ', d' + bs + 'theta$.'
                )
                st.append('Rewrite $' + bs + 'tan^{2}' + bs + 'theta = ' + bs + 'sec^{2}' + bs + 'theta - 1$, so the integral is $' + tl(aa) + '(' + bs + 'tan' + bs + 'theta - ' + bs + 'theta) + C$.')
                # Keep Abs in the printed answer (positive-x assumption would strip it from tl)
                if aa == 1:
                    bank = sp.sqrt(x ** 2 - 1) - sp.asec(sp.Abs(x))
                    ans_tex = bs + 'sqrt{x^{2}-1} - ' + bs + 'arcsec|x|'
                    st.append(
                        'Back-substitute $' + bs + 'tan' + bs + 'theta = ' + bs + 'sqrt{x^{2}-1}$ and $'
                        + bs + 'theta = ' + bs + 'arcsec|x|$ to obtain $' + ans_tex + ' + C$.'
                    )
                else:
                    bank = sp.sqrt(x ** 2 - m[A]) - aa * sp.asec(sp.Abs(x) / aa)
                    ans_tex = (
                        bs + 'sqrt{x^{2} - ' + tl(m[A]) + '} - ' + tl(aa) + bs + 'arcsec'
                        + bs + 'left|' + bs + 'frac{x}{' + tl(aa) + '}' + bs + 'right|'
                    )
                    st.append(
                        'Back-substitute $' + bs + 'tan' + bs + 'theta = ' + bs + 'frac{1}{' + tl(aa) + '}'
                        + bs + 'sqrt{x^{2}-' + tl(m[A]) + '}$ and $' + bs + 'theta = ' + bs + 'arcsec'
                        + bs + 'left|' + bs + 'frac{x}{' + tl(aa) + '}' + bs + 'right|$ to obtain $'
                        + ans_tex + ' + C$.'
                    )
                out = final(st, bank)
                out[-1] = 'Therefore ' + mathint(tl(integ))[:-1] + ' = ' + ans_tex + ' + C$.'
                return out
            m = integ.match(1 / (x * sp.sqrt(x ** 2 - A)))
            if m and m[A].is_number and m[A] > 0:
                aa = sp.sqrt(m[A])
                st.append('The form $' + bs + 'sqrt{x^{2} - a^{2}}$ with $a = ' + tl(aa) + '$ suggests $x = ' + tl(aa) + bs + 'sec' + bs + 'theta$.')
                st.append('Then $dx = ' + tl(aa) + bs + 'sec' + bs + 'theta' + bs + 'tan' + bs + 'theta' + bs + ', d' + bs + 'theta$ and $' + bs + 'sqrt{x^{2} - a^{2}} = ' + tl(aa) + bs + 'tan' + bs + 'theta$.')
                st.append('The integral becomes $' + bs + 'displaystyle' + bs + 'int ' + bs + 'frac{1}{' + tl(aa) + '}' + bs + ', d' + bs + 'theta = ' + bs + 'frac{1}{' + tl(aa) + '}' + bs + 'theta + C$.')
                bank = (1 / aa) * sp.asec(sp.Abs(x) / aa) if aa != 1 else sp.asec(sp.Abs(x))
                if aa == 1:
                    ans_tex = bs + 'arcsec|x|'
                else:
                    ans_tex = bs + 'frac{1}{' + tl(aa) + '}' + bs + 'arcsec' + bs + 'left|' + bs + 'frac{x}{' + tl(aa) + '}' + bs + 'right|'
                st.append(
                    'Back-substitute $' + bs + 'theta = ' + bs + 'arcsec' + bs + 'left|' + bs + 'frac{x}{'
                    + tl(aa) + '}' + bs + 'right|$ to obtain $' + ans_tex + ' + C$.'
                )
                out = final(st, bank)
                out[-1] = 'Therefore ' + mathint(tl(integ))[:-1] + ' = ' + ans_tex + ' + C$.'
                return out
            m = integ.match(x * sp.sqrt(A - x ** 2))
            if m and m[A].is_number and m[A] > 0:
                return try_poly_inner()
            st.append('Use the trigonometric substitution matching the quadratic under the radical.')
            st.append('Write the integral in $' + bs + 'theta$, integrate, then back-substitute to obtain $' + tl(ans) + ' + C$.')
            return final(st)

        def try_basic():
            st = list(steps)
            terms = sp.Add.make_args(sp.expand(integ))
            if len(terms) > 1:
                st.append('Integrate term by term:')
                for t in terms[:8]:
                    ti = sp.simplify(sp.integrate(t, x))
                    st.append(mathint(tl(t))[:-1] + ' = ' + tl(ti) + '$.')
                return final(st)
            if integ.func == sp.exp or (integ.is_Pow and integ.base == sp.E) or (
                integ.is_Mul and any(f.func == sp.exp or (f.is_Pow and f.base == sp.E) for f in sp.Mul.make_args(integ))
            ):
                # Name the concrete linear argument when possible
                _arg = None
                if integ.func == sp.exp:
                    _arg = integ.args[0]
                elif integ.is_Pow and integ.base == sp.E:
                    _arg = integ.exp
                else:
                    for _f in sp.Mul.make_args(integ):
                        if _f.func == sp.exp:
                            _arg = _f.args[0]; break
                        if _f.is_Pow and _f.base == sp.E:
                            _arg = _f.exp; break
                if _arg is not None:
                    _aa = sp.simplify(sp.diff(_arg, x))
                    st.append(
                        'Apply the exponential rule: the antiderivative of $' + tl(sp.exp(_arg))
                        + '$ is $' + tl(sp.exp(_arg) / _aa) + '$.'
                    )
                else:
                    st.append('Apply the exponential rule: the antiderivative of $e^{ax}$ is $' + bs + 'frac{1}{a}e^{ax}$.')
            elif integ.has(sp.sin) and not integ.has(sp.cos):
                _atoms = list(integ.atoms(sp.sin))
                _arg = _atoms[0].args[0] if _atoms else x
                _aa = sp.simplify(sp.diff(_arg, x))
                st.append(
                    'Apply the sine rule: the antiderivative of $' + tl(sp.sin(_arg))
                    + '$ is $' + tl(-sp.cos(_arg) / _aa) + '$.'
                )
            elif integ.has(sp.cos) and not integ.has(sp.sin):
                _atoms = list(integ.atoms(sp.cos))
                _arg = _atoms[0].args[0] if _atoms else x
                _aa = sp.simplify(sp.diff(_arg, x))
                st.append(
                    'Apply the cosine rule: the antiderivative of $' + tl(sp.cos(_arg))
                    + '$ is $' + tl(sp.sin(_arg) / _aa) + '$.'
                )
            elif integ.has(sp.sec) and not integ.has(sp.tan) and not integ.has(sp.sin):
                _atoms = list(integ.atoms(sp.sec))
                _arg = _atoms[0].args[0] if _atoms else x
                _aa = sp.simplify(sp.diff(_arg, x))
                st.append(
                    'Apply the secant-squared rule: the antiderivative of $' + tl(sp.sec(_arg) ** 2)
                    + '$ is $' + tl(sp.tan(_arg) / _aa) + '$.'
                )
            elif integ.has(sp.tan):
                atoms = list(integ.atoms(sp.tan))
                arg = atoms[0].args[0] if atoms else x
                a = sp.simplify(sp.diff(arg, x))
                coef = sp.simplify(integ / sp.tan(arg))
                st.append('Rewrite $' + tl(coef * sp.tan(arg)) + ' = ' + ('' if coef == 1 else tl(coef)) + bs + 'frac{' + bs + 'sin(' + tl(arg) + ')}{' + bs + 'cos(' + tl(arg) + ')}$.')
                st.append('Let $u = ' + tl(sp.cos(arg)) + '$. Then $du = ' + tl(-a * sp.sin(arg)) + bs + ', dx$.')
                _c = coef / a
                if getattr(_c, 'is_Rational', False) and _c > 0:
                    _body = '-' + (bs + 'frac{1}{u}' if _c == 1 else bs + 'frac{' + str(_c.p) + '}{' + str(_c.q) + ' u}')
                else:
                    _body = '-' + bs + 'frac{' + tl(_c) + '}{u}'
                st.append('The integral becomes $' + bs + 'displaystyle' + bs + 'int ' + _body + bs + ', du$.')
                back = -_c * sp.log(sp.Abs(sp.cos(arg)))
                st.append('Integrating yields $' + tl(back) + ' + C$.')
                return final(st, back)
            else:
                if sp.simplify(integ * x).is_number or sp.simplify(integ - 1 / x) == 0:
                    st.append('Apply the logarithm rule: the antiderivative of $1/x$ is $' + bs + 'ln|x|$.')
                    st.append('The antiderivative is $' + bs + 'ln|x| + C$.')
                    return final(st, sp.log(sp.Abs(x)))
                st.append('Apply the power rule: raise the exponent by 1 and divide by the new exponent.')
            st.append('The antiderivative is $' + tl(ans) + ' + C$.')
            return final(st)

        if primary == 'substitution':
            fns = []
            if 'integration-by-parts' in techs:
                fns.append(try_exp_chain)
            fns.extend([try_poly_inner, try_tan_sec, try_sec_even, try_csc_standard, try_tan_power, try_cot_csc, try_sin_cos])
            if 'integration-by-parts' not in techs:
                fns.append(try_exp_chain)
            fns.append(try_log_den)
            for fn in fns:
                out = fn()
                if out:
                    return out
        elif primary == 'trigonometric-integrals':
            for fn in (try_sec_even, try_csc_standard, try_tan_sec, try_tan_power, try_cot_csc, try_sin_cos, try_even_power_reduction, try_exp_chain):
                out = fn()
                if out:
                    return out
            # Concrete last-resort handlers (never a generic strategy sentence)
            out = try_csc_standard() or try_cot_csc() or try_sec_even() or try_tan_power() or try_even_power_reduction()
            if out:
                return out
            st = list(steps)
            if integ.has(sp.cot) and not integ.has(sp.csc):
                atoms = list(integ.atoms(sp.cot))
                arg = atoms[0].args[0] if atoms else x
                a = sp.simplify(sp.diff(arg, x))
                arg_tex = tl(arg)
                st.append(
                    'Rewrite $' + bs + 'cot' + bs + 'left(' + arg_tex + bs + 'right) = '
                    + bs + 'frac{' + bs + 'cos' + bs + 'left(' + arg_tex + bs + 'right)}{'
                    + bs + 'sin' + bs + 'left(' + arg_tex + bs + 'right)}$.'
                )
                st.append(
                    'Let $u = ' + tl(sp.sin(arg)) + '$. Then $du = '
                    + tl(a * sp.cos(arg)) + bs + ', dx$.'
                )
            elif integ.has(sp.tan) and not integ.has(sp.sec):
                st.append('Rewrite $' + bs + 'tan^{2} = ' + bs + 'sec^{2} - 1$ and integrate term by term.')
            elif integ.has(sp.sec) and not integ.has(sp.tan):
                atoms = list(integ.atoms(sp.sec))
                arg = atoms[0].args[0] if atoms else x
                a = sp.simplify(sp.diff(arg, x))
                st.append(
                    'Use the standard antiderivative of $' + bs + 'sec^{2}' + bs + 'left('
                    + tl(arg) + bs + 'right)$: $' + bs + 'frac{1}{' + tl(a) + '}' + bs + 'tan'
                    + bs + 'left(' + tl(arg) + bs + 'right)$ (or the matching substitution $u = '
                    + tl(sp.tan(arg)) + '$ with no leftover secant power).'
                )
            elif integ.has(sp.csc) and not integ.has(sp.cot):
                atoms = list(integ.atoms(sp.csc))
                arg = atoms[0].args[0] if atoms else x
                a = sp.simplify(sp.diff(arg, x))
                st.append(
                    'Use the standard antiderivative of $' + bs + 'csc^{2}' + bs + 'left('
                    + tl(arg) + bs + 'right)$: $-' + bs + 'frac{1}{' + tl(a) + '}' + bs + 'cot'
                    + bs + 'left(' + tl(arg) + bs + 'right)$.'
                )
            else:
                # Should be unreachable for covered even-power cases; still be concrete
                anti_tmp = sp.integrate(integ, x)
                st.append('Rewrite the integrand with concrete trig identities matching its factors, then integrate term by term.')
                st.append('Integrating yields $' + tl(anti_tmp) + ' + C$.')
                return final(st, anti_tmp)
            anti = sp.integrate(integ, x)
            st.append('Integrating yields $' + tl(anti) + ' + C$.')
            return final(st, anti)
        elif primary == 'integration-by-parts':
            out = try_exp_chain()
            if out:
                return out
            return try_parts()
        elif primary == 'partial-fractions':
            # Prefer a genuine partial-fraction decomposition over the log-substitution shortcut
            out = try_pf()
            if out:
                return out
        elif primary == 'trigonometric-substitution':
            return try_trigsub()
        elif primary == 'basic':
            # Improper rationals: show polynomial division (not term-by-term expand)
            if 'partial-fractions' in techs:
                out = try_pf()
                if out:
                    return out
            else:
                # Still prefer division when the integrand is an improper rational
                try:
                    num_b, den_b = sp.fraction(sp.together(integ))
                    if den_b != 1:
                        deg_n = sp.degree(sp.Poly(sp.expand(num_b), x))
                        deg_d = sp.degree(sp.Poly(sp.expand(den_b), x))
                        if deg_n >= deg_d:
                            out = try_pf()
                            if out:
                                return out
                except Exception:
                    pass
            if integ.has(sp.cot) or integ.has(sp.csc):
                out = try_cot_csc() or try_csc_standard()
                if out:
                    return out
            out = try_basic()
            if out:
                return out

        for fn in (try_poly_inner, try_sec_even, try_csc_standard, try_tan_sec, try_tan_power, try_cot_csc, try_sin_cos, try_even_power_reduction, try_exp_chain, try_log_den, try_pf):
            out = fn()
            if out:
                return out
        st = list(steps)
        st.append('Carry out the planned technique(s) on the integrand.')
        st.append('The antiderivative is $' + tl(ans) + ' + C$.')
        return final(st)
    except Exception:
        st = list(steps)
        st.append('Carry out the planned technique(s) on the integrand.')
        st.append('The antiderivative is $' + tl(ans) + ' + C$.')
        return final(st)



def _trig_name(tex: str) -> str:
    t = tex.replace('\\left', '').replace('\\right', '').replace('{', '').replace('}', '').replace('\\', '')
    t = re.sub(r'\s+', '', t)
    return t


def _hint_number(v) -> str:
    if v == int(v):
        return str(int(v))
    return str(v)


def _sincos_powers(integ, x):
    """Return (arg, m, n, coef) when integ = coef * sin(arg)^m * cos(arg)^n, else None."""
    sins = list(integ.atoms(sp.sin))
    coses = list(integ.atoms(sp.cos))
    if not sins and not coses:
        return None
    if integ.has(sp.tan) or integ.has(sp.sec) or integ.has(sp.cot) or integ.has(sp.csc):
        return None
    if integ.has(sp.exp) or integ.has(sp.log):
        return None
    arg = (sins or coses)[0].args[0]
    for a in sins + coses:
        if a.args[0] != arg:
            return None
    m = n = 0
    coef = sp.Integer(1)
    for f in sp.Mul.make_args(integ):
        b, pw = (f.base, f.exp) if f.is_Pow else (f, sp.Integer(1))
        if b == sp.sin(arg):
            if not pw.is_Integer or pw < 0:
                return None
            m += int(pw)
        elif b == sp.cos(arg):
            if not pw.is_Integer or pw < 0:
                return None
            n += int(pw)
        elif f.has(x):
            return None
        else:
            coef *= f
    try:
        if sp.simplify(integ - coef * sp.sin(arg) ** m * sp.cos(arg) ** n) != 0:
            return None
    except Exception:
        return None
    return arg, m, n, coef


def _sincos_solution_hints(integ, worked, tl):
    """Hints for sin^m cos^n integrands that follow the method and substitution in the worked solution."""
    x = sp.symbols('x', real=True, positive=True)
    info = _sincos_powers(integ, x)
    if info is None:
        return None
    arg, m, n, coef = info
    a = sp.simplify(sp.diff(arg, x))
    if not a.is_number:
        return None
    a_txt = _hint_number(a)
    arg_txt = 'x' if arg == x else '%sx' % a_txt
    text = ' '.join(worked or [])
    sin_p = 'sin(%s)' % arg_txt
    cos_p = 'cos(%s)' % arg_txt
    sin_pow = sin_p if m == 1 else '%s^%s' % (sin_p, m)
    cos_pow = cos_p if n == 1 else '%s^%s' % (cos_p, n)

    # Which substitution does the solution actually use?
    u_tex = None
    du_tex = None
    for s in worked or []:
        if s.startswith('Substitute') or s.startswith('Back-substitute'):
            continue
        mm = re.search(r'[Ll]et \$u = (.+?)\$\. Then \$du = (.+?)\\, d', s)
        if mm:
            u_tex, du_tex = mm.group(1), mm.group(2)
            break
    u_name = _trig_name(u_tex) if u_tex else None
    if u_name and u_name.startswith('sin'):
        du_calc = sp.diff(sp.sin(arg), x)
    elif u_name and u_name.startswith('cos'):
        du_calc = sp.diff(sp.cos(arg), x)
    else:
        du_calc = None
    if du_calc is not None:
        c_, rest_ = du_calc.as_coeff_Mul()
        rest_txt = _trig_name(tl(rest_))
        rest_txt = re.sub(r'(sin|cos)\(?([0-9]*x)\)?', lambda mm: '%s(%s)' % (mm.group(1), mm.group(2)), rest_txt)
        if c_ == 1:
            du_name = rest_txt
        elif c_ == -1:
            du_name = '-' + rest_txt
        else:
            du_name = '%s %s' % (_hint_number(c_) if c_ > 0 else '-' + _hint_number(-c_), rest_txt)
    else:
        du_name = None

    def du_phrase(u_label, du_label):
        return 'Let u = %s. Then du = %s dx.' % (u_label, du_label)

    if u_name:
        low = text.lower()
        saves_sine = ('save one factor of sine' in low) or bool(re.search(r'save one factor of \$\\sin', low))
        saves_cosine = ('save one factor of cosine' in low) or bool(re.search(r'save one factor of \$\\cos', low))
        if u_name.startswith('sin'):
            if saves_cosine and n >= 3:
                h1 = ('The power of cosine is odd: save one factor of %s and rewrite the remaining '
                      'even power with cos^2 = 1 - sin^2, so every factor except the saved cosine '
                      'is written in terms of %s.' % (cos_p, sin_p))
                h3 = ('Express the integrand as a polynomial in u (the remaining cosine powers become '
                      'powers of 1 - u^2), integrate, and substitute u = %s back; add +C.' % sin_p)
            else:
                if m == 0:
                    h1 = 'Rewrite the integrand using a substitution that matches the derivative of %s.' % sin_p
                    if n == 1:
                        h1 = 'The factor %s is the derivative of %s%s.' % (cos_p, sin_p, '' if a == 1 else ', up to the chain-rule constant %s' % a_txt)
                elif n == 1 and m == 1:
                    h1 = 'The factor %s is the derivative of %s%s.' % (cos_p, sin_p, '' if a == 1 else ', up to the chain-rule constant %s' % a_txt)
                else:
                    h1 = ('The factor %s is a constant multiple of the derivative of %s, so the power %s '
                          'can be treated directly as a power of u.' % (cos_p, sin_p, sin_pow))
                h3 = 'Integrate the resulting power of u and substitute u = %s back; add +C.' % sin_p
            return [h1, du_phrase(sin_p, du_name or ''), h3]
        if u_name.startswith('cos'):
            if saves_sine and m >= 3:
                h1 = ('The power of sine is odd: save one factor of %s and rewrite the remaining '
                      'even power with sin^2 = 1 - cos^2, so every factor except the saved sine '
                      'is written in terms of %s.' % (sin_p, cos_p))
                h3 = ('Express the integrand as a polynomial in u (the remaining sine powers become '
                      'powers of 1 - u^2), integrate, and substitute u = %s back; add +C.' % cos_p)
            else:
                if m == 1 and n <= 1:
                    h1 = 'The factor %s is the derivative of %s, up to a sign%s.' % (sin_p, cos_p, '' if a == 1 else ' and the chain-rule constant %s' % a_txt)
                else:
                    h1 = ('The factor %s is a constant multiple of the derivative of %s, so the power %s '
                          'can be treated directly as a power of u.' % (sin_p, cos_p, cos_pow))
                h3 = 'Integrate the resulting power of u and substitute u = %s back; add +C.' % cos_p
            return [h1, du_phrase(cos_p, du_name or ''), h3]
        return None

    # No u-substitution in the solution: identity-based methods.
    if 'double-angle identity' in text and m >= 2 and n >= 2 and m % 2 == 0 and n % 2 == 0:
        return [
            ('Both powers are even: rewrite %s^2 %s^2 = (sin(2%s))^2 / 4 using sin(t) cos(t) = sin(2t) / 2.' % (sin_p, cos_p, arg_txt))
            if (m, n) == (2, 2) else
            ('Both powers are even: rewrite the integrand with sin^2(t) = (1 - cos 2t) / 2 and cos^2(t) = (1 + cos 2t) / 2, t = %s.' % arg_txt),
            ('Reduce sin^2(2%s) with sin^2(t) = (1 - cos 2t) / 2, which gives cos(4%s).' % (arg_txt, arg_txt))
            if (m, n) == (2, 2) else
            'Expand and reduce the resulting even powers with power-reduction identities until only constants and multiple-angle cosines remain.',
            'Integrate the resulting constant and cosine term by term; add +C.',
        ]
    if 'power-reduction' in text:
        if m >= 2 and n == 0:
            k = m
            if k == 2:
                return [
                    'Even power of sine: apply sin^2(theta) = (1 - cos 2theta) / 2 with theta = %s.' % arg_txt,
                    'Rewrite %s^2 = (1 - cos(%s)) / 2.' % (sin_p, '2x' if arg == x else '%sx' % _hint_number(2 * a)),
                    'Integrate the constant and cosine term by term; add +C.',
                ]
            return [
                'Even power of sine: write %s^%s = (%s^2)^%s and apply sin^2(theta) = (1 - cos 2theta) / 2 with theta = %s.' % (sin_p, k, sin_p, k // 2, arg_txt),
                'Expand and reduce the remaining even powers of cos(%s) with cos^2(t) = (1 + cos 2t) / 2.' % ('2x' if arg == x else '%sx' % _hint_number(2 * a)),
                'Integrate the resulting constants and multiple-angle cosines term by term; add +C.',
            ]
        if n >= 2 and m == 0:
            k = n
            if k == 2:
                return [
                    'Even power of cosine: apply cos^2(theta) = (1 + cos 2theta) / 2 with theta = %s.' % arg_txt,
                    'Rewrite %s^2 = (1 + cos(%s)) / 2.' % (cos_p, '2x' if arg == x else '%sx' % _hint_number(2 * a)),
                    'Integrate the constant and cosine term by term; add +C.',
                ]
            return [
                'Even power of cosine: write %s^%s = (%s^2)^%s and apply cos^2(theta) = (1 + cos 2theta) / 2 with theta = %s.' % (cos_p, k, cos_p, k // 2, arg_txt),
                'Expand and reduce the remaining even powers of cos(%s) with cos^2(t) = (1 + cos 2t) / 2.' % ('2x' if arg == x else '%sx' % _hint_number(2 * a)),
                'Integrate the resulting constants and multiple-angle cosines term by term; add +C.',
            ]
    return None


def _parts_log_form(integ):
    """For c*x**k*ln(a*x): the parts antiderivative written like the bank,
    (c*x**(k+1)/(k+1)) ln(a|x|) - c*x**(k+1)/(k+1)**2 (no bars when a == 1).
    Returns (verify_expr, answer_expr_str, answer_latex) or None."""
    try:
        x = sp.symbols('x', real=True, positive=True)
        y = sp.Symbol('x')
        logs = list(integ.atoms(sp.log))
        if len(logs) != 1 or integ.count(logs[0]) != 1:
            return None
        lg = logs[0]
        a = lg.args[0] / x
        if not (a.is_number and a.is_rational and a > 0):
            return None
        rest = sp.cancel(integ / lg)
        if rest.has(sp.log) or not rest.is_polynomial(x):
            return None
        poly = sp.Poly(rest, x)
        if len(poly.terms()) != 1:
            return None
        (k,), c = poly.terms()[0]
        if k < 0 or not c.is_rational:
            return None
        v_y = c * y ** (k + 1) / (k + 1)
        rem_y = c * y ** (k + 1) / (k + 1) ** 2
        log_disp = sp.log(y) if a == 1 else sp.log(a * sp.Abs(y))
        disp = sp.Add(v_y * log_disp, -rem_y, evaluate=False)
        verify = (c * x ** (k + 1) / (k + 1)) * lg - c * x ** (k + 1) / (k + 1) ** 2
        expr_str = str(disp).replace(" ", "")
        s_tex = sp.latex(disp).replace(chr(92) + "log", chr(92) + "ln")
        return verify, expr_str, s_tex
    except Exception:
        return None


def generate_problem(
    technique: str,
    difficulty: int,
    subcategory: str | None,
    progress: dict,
    mixed: bool | None = None,
) -> dict:
    if not HAS_SYMPY:
        raise SystemExit('sympy is required for generate; fall back to serve from the bank.')

    x = sp.symbols('x', real=True, positive=True)
    difficulty = max(1, min(5, int(difficulty)))
    used = set(progress.get('generated_ids', []))
    force_mixed = mixed is True
    if mixed is None:
        mixed = difficulty >= 4 and random.random() < 0.45
    if force_mixed and difficulty < 3:
        difficulty = 3

    def tl(expr) -> str:
        return textbook_latex(expr)

    def pack(integ, sub, hints, steps, samples, n_try: int, techniques: list[str] | None = None) -> dict | None:
        try:
            I = _integrate_timeout(integ, x, seconds=8)
            if isinstance(I, sp.Piecewise):
                for expr, cond in I.args:
                    if cond is True or str(cond) == 'True':
                        I = expr
                        break
                else:
                    I = I.args[-1][0]
            ans = _simplify_timeout(I, seconds=2)
            if not _verify(integ, ans, samples):
                return None
            # Student-facing transforms (no nested brute-force simplify loops)
            try:
                for atom in list(ans.atoms(sp.asinh)):
                    uu = atom.args[0]
                    ans2 = ans.subs(atom, sp.log(uu + sp.sqrt(uu**2 + 1)))
                    if _verify(integ, ans2, samples):
                        ans = ans2
                for atom in list(ans.atoms(sp.acosh)):
                    uu = atom.args[0]
                    ans2 = ans.subs(atom, sp.log(uu + sp.sqrt(uu**2 - 1)))
                    if _verify(integ, ans2, samples):
                        ans = ans2
                # Prefer bank form for sqrt(x^2-a^2)/x
                Aw = sp.Wild("A")
                msec = integ.match(sp.sqrt(x**2 - Aw) / x)
                if msec and msec[Aw].is_number and msec[Aw] > 0:
                    aa = sp.sqrt(msec[Aw])
                    if aa == 1:
                        bank = sp.sqrt(x**2 - 1) - sp.asec(sp.Abs(x))
                    else:
                        bank = sp.sqrt(x**2 - msec[Aw]) - aa * sp.asec(sp.Abs(x) / aa)
                    if _verify(integ, bank, samples):
                        ans = bank
                # Prefer unexpanded (x^2+c)^{n+1} for x*(x^2+c)^n via match, not nested simplify
                Cw = sp.Wild("C", properties=[lambda v: v.is_number])
                Nw = sp.Wild("N", properties=[lambda v: v.is_Integer and v > 0])
                Kw = sp.Wild("K", properties=[lambda v: v.is_number])
                mpoly = integ.match(Kw * x * (x**2 + Cw) ** Nw)
                if mpoly:
                    coef, c0, n_pw = mpoly[Kw], mpoly[Cw], int(mpoly[Nw])
                    cand = sp.Rational(coef, 2) / (n_pw + 1) * (x**2 + c0) ** (n_pw + 1)
                    if _verify(integ, cand, samples):
                        ans = cand
                else:
                    mpoly2 = integ.match(x * (x**2 + Cw) ** Nw)
                    if mpoly2:
                        c0, n_pw = mpoly2[Cw], int(mpoly2[Nw])
                        cand = sp.Rational(1, 2) / (n_pw + 1) * (x**2 + c0) ** (n_pw + 1)
                        if _verify(integ, cand, samples):
                            ans = cand
                # Prefer substituted form for x*sqrt(A-x^2)
                mm = integ.match(x * sp.sqrt(Aw - x**2))
                if mm and mm[Aw].is_number:
                    cand = -sp.Rational(1, 3) * (mm[Aw] - x**2)**sp.Rational(3, 2)
                    if _verify(integ, cand, samples):
                        ans = cand
                # Prefer tan form for even powers of sec
                if integ.has(sp.sec) and not integ.has(sp.tan) and not integ.has(sp.sin) and not integ.has(sp.cos):
                    ans_tan = _simplify_timeout(ans.rewrite(sp.tan), seconds=2)
                    if ans_tan is not None and ans_tan.has(sp.tan) and _verify(integ, ans_tan, samples):
                        ans = ans_tan
                # Restore Abs on logs (cheap checks only)
                for atom in list(ans.atoms(sp.log)):
                    arg = atom.args[0]
                    if arg.func == sp.Abs:
                        continue
                    diff = _simplify_timeout(arg - x**2, seconds=1)
                    always_pos = diff is not None and diff.is_number and diff.is_real and diff > 0
                    if not always_pos:
                        ans2 = ans.subs(atom, sp.log(sp.Abs(arg)))
                        if _verify(integ, ans2, samples):
                            ans = ans2
            except Exception:
                pass
        except Exception:
            return None
        techs = list(techniques or [technique])
        # Do not invent technique tags the solution does not use.
        # Demote false mixed: pure u = tan / sec^2 substitution is a single technique
        if len(techs) > 1 and integ.has(sp.tan) and integ.has(sp.sec):
            try:
                reduced = sp.simplify(integ / sp.sec(x) ** 2)
            except Exception:
                reduced = None
            if reduced is not None and not reduced.has(sp.sec) and not reduced.has(sp.sin) and not reduced.has(sp.cos):
                techs = ['substitution'] if 'substitution' in techs else [techs[0]]
        primary = techs[0]
        is_mixed = len(techs) > 1
        pid = "gen-%s-%s-%s" % (primary[:4], n_try, random.randint(1000, 9999))
        if pid in used:
            return None
        worked = _worked_steps_for(integ, ans, techs, sub, tl)
        # Tag only techniques actually used in the worked solution
        work_txt = " ".join(worked or []).lower()
        if "partial-fractions" in techs:
            uses_pf = (
                "partial fraction" in work_txt
                or "decompose into" in work_txt
                or "decompose the" in work_txt
                or "after division, the proper remainder" in work_txt
            )
            if not uses_pf:
                # PF was requested: do not serve a demoted basic/substitution problem
                requested_pf = techniques is not None and "partial-fractions" in techniques
                if requested_pf or primary == "partial-fractions":
                    return None
                techs = [t for t in techs if t != "partial-fractions"]
                if not techs:
                    techs = ["basic"]
                primary = techs[0]
                is_mixed = len(techs) > 1
                if worked and len(worked) > 1 and worked[1].startswith("Techniques used"):
                    if is_mixed:
                        worked[1] = "Techniques used, in order: " + ", ".join(techs) + "."
                    else:
                        worked.pop(1)
                pid = "gen-%s-%s-%s" % (primary[:4], n_try, random.randint(1000, 9999))
        # Sync primary/is_mixed after any demotion
        primary = techs[0]
        is_mixed = len(techs) > 1
        # Prefer the antiderivative shown in the last concrete "obtain" / Therefore line
        import re as _re
        ans_tex = tl(ans)
        obtain_tex = None
        therefore_tex = None
        for sstep in reversed(worked or []):
            m = _re.search(r"obtain \$(.+?) \+ C\$", sstep)
            if not m:
                m = _re.search(r"obtain \$(.+?)\+ C\$", sstep)
            if m and obtain_tex is None:
                obtain_tex = m.group(1).strip()
            if sstep.startswith("Therefore"):
                m = _re.search(r"= (.+) \+ C\$", sstep)
                if not m:
                    m = _re.search(r"= (.+)\+ C\$", sstep)
                if m and therefore_tex is None:
                    therefore_tex = m.group(1).strip()
        if obtain_tex:
            ans_tex = obtain_tex
        elif therefore_tex:
            ans_tex = therefore_tex
        ans_tex = ans_tex.replace("$", "").strip()
        # Hints must follow the method and substitution actually used in the worked solution
        aligned_hints = hints
        try:
            if any(tt in ("trigonometric-integrals", "substitution") for tt in techs):
                new_hints = _sincos_solution_hints(integ, worked, tl)
                if new_hints:
                    aligned_hints = new_hints
        except Exception:
            aligned_hints = hints
        ans_expr_str = str(ans).replace(" ", "")
        _plf = _parts_log_form(integ)
        if _plf is not None and _verify(integ, _plf[0], samples):
            ans_expr_str, ans_tex = _plf[1], _plf[2]
        return {
            "id": pid,
            "technique": primary,
            "techniques": techs,
            "is_mixed": is_mixed,
            "difficulty": difficulty,
            "subcategory": sub,
            "prompt": (("Evaluate: $" + chr(92) + "int %s" + chr(92) + ", dx$") % tl(integ)),
            "integrand": str(integ).replace(" ", ""),
            "variable": "x",
            "hints": aligned_hints,
            "solution_steps": worked,
            "answer": "$%s + C$" % ans_tex,
            "answer_latex": ans_tex,
            "answer_expr": ans_expr_str,
            "source": "generated",
        }

    SE = [sp.Rational(i, 9) for i in range(1, 6)]
    ST = [sp.Rational(i, 15) for i in range(1, 6)]
    SP = [sp.Integer(i) for i in range(2, 7)]

    MIXED_TEMPLATES = [
        (
            'substitution',
            ['substitution', 'integration-by-parts'],
            'mixed-sub-parts',
            lambda a, b, n: (x ** 3) * sp.exp(a * x ** 2),
            SE,
            [
                'First look for a substitution suggested by the chain-rule factor in the exponential.',
                'After that substitution, the remaining integral still needs integration by parts.',
                'Apply parts in the new variable, then back-substitute to x.',
            ],
            [
                'Let u = {a} x^2 so the exponential becomes elementary in u.',
                'Rewrite leftover polynomial factors in u and integrate by parts.',
                'Back-substitute and add +C.',
            ],
        ),
        (
            'trigonometric-integrals',
            ['trigonometric-integrals', 'substitution'],
            'mixed-trig-sub',
            lambda a, b, n: sp.sin(a * x) ** (2 * n + 1) * sp.cos(a * x) ** 2,
            ST,
            [
                'Use a trigonometric identity or odd-power strategy first.',
                'A substitution will finish the integral after the identity step.',
                'Integrate in the new variable and return to x.',
            ],
            [
                'Save one sine factor and convert remaining sines with sin^2 = 1 - cos^2.',
                'Let u = cos({ax}) and match du.',
                'Integrate the resulting polynomial in u.',
            ],
        ),
        (
            'partial-fractions',
            ['basic', 'partial-fractions'],
            'mixed-rewrite-pf',
            lambda a, b, n: (x ** 3 + a * x + 1) / ((x ** 2 + 1) * (x + max(1, b or 1))),
            SE,
            [
                'The fraction is improper or needs algebraic rewrite before decomposing.',
                'Compare degrees: divide the improper fraction, then decompose the proper rational part into partial fractions.',
                'Integrate each piece (powers, logs, arctangents).',
            ],
            [
                'Perform polynomial division if the degree of the numerator is at least the denominator.',
                'Decompose into partial fractions.',
                'Integrate term by term and add +C.',
            ],
        ),
        (
            'integration-by-parts',
            ['substitution', 'integration-by-parts'],
            'mixed-sub-parts-high',
            lambda a, b, n: (x ** 3) * sp.exp((a % 5 + 1) * x ** 2),
            SE,
            [
                'Substitute to clear the chain-rule factor in the exponential.',
                'The leftover polynomial in u still needs integration by parts.',
                'Finish parts and back-substitute.',
            ],
            [
                'Let u = a x^2.',
                'Integrate by parts in u.',
                'Back-substitute.',
            ],
        ),
    ]


    for n_try in range(1, 80):
        a = random.randint(1, 6 + difficulty)
        b = random.randint(0, 5)
        n = random.randint(1, 2 + difficulty)
        sub = subcategory
        p = None

        if mixed:
            multi = [t for t in MIXED_TEMPLATES if len(t[1]) >= 2]
            if force_mixed:
                # Prefer templates that include the requested technique; otherwise any multi-tech
                cands = [t for t in multi if technique in t[1] or technique == t[0]]
                if not cands:
                    cands = multi
            else:
                cands = [t for t in MIXED_TEMPLATES if technique in t[1] or technique == t[0]]
                if not cands:
                    # No mixed template covers this technique (e.g. trigonometric-substitution).
                    # Fall through to pure single-technique generation instead of failing the run.
                    mixed = False
                    cands = []
            if cands:
                tmpl = random.choice(cands)
                prim, techs, msub, maker, samples, hints, steps = tmpl
                techs = list(techs)
                if force_mixed and len(techs) < 2:
                    continue
                if technique in techs:
                    techs = [technique] + [t for t in techs if t != technique]
                    prim = technique
                elif not force_mixed:
                    # random mixed at high difficulty must still use the requested technique
                    continue
                try:
                    integ = maker(a, b or 1, max(1, n))
                except Exception:
                    continue
                _ax = 'x' if a == 1 else '%sx' % a
                def _fmt_list(items):
                    out = []
                    for s in items:
                        try:
                            out.append(s.format(a=a, ax=_ax, b=(b or 1)))
                        except Exception:
                            out.append(s)
                    return out
                hints = _fmt_list(list(hints))
                steps = _fmt_list(list(steps))
                if msub == 'mixed-rewrite-pf':
                    try:
                        _num, _den = sp.fraction(sp.together(integ))
                        _q, _r = sp.div(sp.Poly(sp.expand(_num), x), sp.Poly(sp.expand(_den), x))
                        _fac = [f for f, _e in sp.factor_list(_den)[1]]
                        _lin = [f for f in _fac if sp.degree(f, x) == 1]
                        _quad = [f for f in _fac if sp.degree(f, x) == 2]
                        _lf = tl(_lin[0]) if _lin else 'the linear factor'
                        _qf = tl(_quad[0]) if _quad else 'the quadratic factor'
                        _dec = ' + '.join([chr(92) + 'frac{A}{' + _lf + '}', chr(92) + 'frac{Bx + C}{' + _qf + '}'])
                        _denf = tl(sp.factor(_den))
                        hints = [
                            'Compare degrees: the numerator $' + tl(_num) + '$ and the denominator $'
                            + _denf + '$ are both of degree $' + str(sp.degree(_den, x))
                            + '$, so the fraction is improper. What must you do before partial fractions can be used?',
                            'Divide to write the integrand as the quotient $' + tl(_q.as_expr()) + '$ plus $'
                            + chr(92) + 'frac{' + tl(_r.as_expr()) + '}{' + _denf + '}$. Then decompose the proper remainder as $'
                            + _dec + '$ using the factors $' + _lf + '$ and $' + _qf + '$.',
                            'Integrate the quotient $' + tl(_q.as_expr()) + '$ by the power rule and $A/(' + _lf
                            + ')$ as a logarithm. Split $(Bx + C)/(' + _qf + ')$ into a multiple of the derivative of $'
                            + _qf + '$ (which gives a logarithm) and a constant over $' + _qf
                            + '$ (which gives an arctangent). Add + C.',
                        ]
                    except Exception:
                        pass
                elif msub in ('mixed-sub-parts', 'mixed-sub-parts-high'):
                    try:
                        _exps = list(integ.atoms(sp.exp))
                        if len(_exps) == 1:
                            _inner = _exps[0].args[0]
                            _dinner = sp.diff(_inner, x)
                            hints = [
                                'Look at the exponent $' + tl(_inner) + '$ of the exponential. Its derivative is $'
                                + tl(_dinner) + '$, and a multiple of that appears as a factor in front of the exponential, so a substitution for the exponent is suggested.',
                                'Let $u = ' + tl(_inner) + '$. Then $du = ' + tl(_dinner) + chr(92) + ', dx$. Write $x^{3} = x ' + chr(92) + 'cdot x^{2}$ and express the remaining factor in terms of $u$.',
                                'The integral in $u$ is a constant times $' + chr(92) + 'int u e^{u}' + chr(92) + ', du$. Integrate by parts with $U = u$, then substitute $u = '
                                + tl(_inner) + '$ back and add + C.',
                            ]
                    except Exception:
                        pass
                p = pack(integ, msub, hints, steps, samples, n_try, techniques=techs)
                if p:
                    if force_mixed and len(p.get('techniques') or []) < 2:
                        continue
                    return p
                if force_mixed:
                    continue

        if force_mixed:
            continue

        if technique == 'basic':
            sub = sub or random.choice(['power', 'exponential', 'sin', 'cos', 'tan', 'sec', 'mixed'])
            if sub == 'power':
                integ = (a) * x ** (n if difficulty < 4 else sp.Rational(n, 2))
                hints = ['Use the power rule.', 'Raise the exponent by 1 and divide by the new exponent.', 'Add + C.']
            elif sub == 'exponential':
                integ = sp.exp(a * x)
                _ax = 'x' if a == 1 else '%sx' % a
                if a == 1:
                    hints = ['The integrand is the basic exponential e^{x}.', 'The antiderivative of e^{x} is e^{x} itself.', 'Write e^{x} + C.']
                else:
                    hints = [
                        'The integrand is the exponential e^{%s}.' % _ax,
                        'The antiderivative of e^{%s} is (1/%s) e^{%s}.' % (_ax, a, _ax),
                        'Write (1/%s) e^{%s} + C.' % (a, _ax),
                    ]
            elif sub in ('sin', 'cos', 'tan', 'sec', 'csc', 'cot'):
                fn = {'sin': sp.sin, 'cos': sp.cos, 'tan': sp.tan, 'sec': lambda u: sp.sec(u)**2,
                      'csc': lambda u: sp.csc(u)**2, 'cot': sp.cot}[sub]
                integ = fn(a * x)
                _ax = 'x' if a == 1 else '%sx' % a
                if sub == 'sin':
                    hints = [
                        'This is the basic sine integral int sin(%s) dx.' % _ax,
                        ('The antiderivative of sin(x) is -cos(x).' if a == 1 else
                         'The antiderivative of sin(%s) is -cos(%s)/%s.' % (_ax, _ax, a)),
                        'Write the antiderivative and add +C.',
                    ]
                elif sub == 'cos':
                    hints = [
                        'This is the basic cosine integral int cos(%s) dx.' % _ax,
                        ('The antiderivative of cos(x) is sin(x).' if a == 1 else
                         'The antiderivative of cos(%s) is sin(%s)/%s.' % (_ax, _ax, a)),
                        'Write the antiderivative and add +C.',
                    ]
                elif sub == 'tan':
                    hints = [
                        'This is tangent with argument %s.' % _ax,
                        'Write tan(%s) = sin(%s)/cos(%s) and let u = cos(%s).' % (_ax, _ax, _ax, _ax),
                        ('The integral becomes -ln|cos(x)| + C.' if a == 1 else 'The integral becomes -(1/%s) ln|cos(%s)| + C.' % (a, _ax)),
                    ]
                elif sub == 'cot':
                    hints = [
                        'This is cotangent with argument %s.' % _ax,
                        'Write cot(%s) = cos(%s)/sin(%s) and let u = sin(%s).' % (_ax, _ax, _ax, _ax),
                        ('The integral becomes ln|sin(x)| + C.' if a == 1 else 'The integral becomes (1/%s) ln|sin(%s)| + C.' % (a, _ax)),
                    ]
                elif sub == 'sec':
                    hints = [
                        'This is the basic sec^2 integral int sec^2(%s) dx.' % _ax,
                        ('Use d/dx[tan(x)] = sec^2(x).' if a == 1 else 'Use d/dx[tan(%s)] = %s sec^2(%s).' % (_ax, a, _ax)),
                        ('The antiderivative is tan(x) + C.' if a == 1 else 'The antiderivative is tan(%s)/%s + C.' % (_ax, a)),
                    ]
                elif sub == 'csc':
                    hints = [
                        'This is the basic csc^2 integral int csc^2(%s) dx.' % _ax,
                        ('Use d/dx[cot(x)] = -csc^2(x).' if a == 1 else 'Use d/dx[cot(%s)] = -%s csc^2(%s).' % (_ax, a, _ax)),
                        ('The antiderivative is -cot(x) + C.' if a == 1 else 'The antiderivative is -cot(%s)/%s + C.' % (_ax, a)),
                    ]
                else:
                    hints = ['Use the standard antiderivative for %s(%s).' % (sub, _ax), 'Include the chain-rule factor 1/%s.' % a, 'Add + C.']
            else:
                integ = a * x ** n + (sp.exp(x) if difficulty > 2 else 0) + sp.cos((b or 1) * x)
                hints = ['Integrate term by term.', 'Apply a basic rule to each piece.', 'Combine and add + C.']
                sub = 'mixed'
            p = pack(integ, sub, hints, ['Apply basic antiderivative rules.'], ST if sub in ('sin','cos','tan','sec','csc','cot') else SE, n_try, techniques=['basic'])
        elif technique == 'substitution':
            sub = sub or random.choice(['polynomial-inner', 'exponential', 'sin', 'radical', 'rational'])
            if sub == 'polynomial-inner':
                integ = a * x * (x ** 2 + (b + 1)) ** n
                hints = ['The factor x is a constant multiple of the derivative 2x of the inner quadratic x^2 + %s.' % (b + 1),
                         'Let u = x^2 + %s, so du = 2x dx and x dx = du/2.' % (b + 1),
                         'The integral becomes a constant times the integral of u^%s; integrate the power of u, substitute u = x^2 + %s back, and add +C.' % (n, b + 1)]
            elif sub == 'exponential':
                integ = x * sp.exp(a * x ** 2)
                hints = [
                    'The exponent is quadratic: e^{%s x^2}.' % a,
                    'Let u = %s x^2.' % a,
                    'Then du = %s x dx, so x dx = du/%s.' % (2 * a, 2 * a),
                ]
            elif sub == 'sin':
                integ = sp.sin(x) ** n * sp.cos(x)
                hints = ['Cosine is the derivative of sine.', 'Let u = sin(x).', 'Integrate the resulting power of u.']
            elif sub == 'radical':
                integ = x / sp.sqrt(x ** 2 + (b + 1))
                hints = ['The expression x^2 + %s under the radical has derivative 2x, and the numerator is x.' % (b + 1),
                         'Let u = x^2 + %s, so du = 2x dx and x dx = du/2.' % (b + 1),
                         'The integral becomes a constant times the integral of u^(-1/2); integrate, substitute u = x^2 + %s back, and add +C.' % (b + 1)]
            else:
                integ = (2 * x + 1) / (x ** 2 + x + (b + 1))
                hints = ['The numerator 2x + 1 is the derivative of the denominator x^2 + x + %s.' % (b + 1),
                         'Let u = x^2 + x + %s, so du = (2x + 1) dx.' % (b + 1),
                         'The integral becomes the integral of 1/u, which is ln|u|; substitute back to get ln|x^2 + x + %s| + C.' % (b + 1)]
                sub = 'rational'
            p = pack(integ, sub, hints, ['Use a structured u-substitution.'], SE, n_try, techniques=['substitution'])
        elif technique == 'integration-by-parts':
            sub = sub or random.choice(['polynomial-exp', 'polynomial-trig', 'log', 'cyclic'])
            if sub == 'polynomial-exp':
                integ = (x ** min(n, 3)) * sp.exp(a * x)
                _ax = 'x' if a == 1 else '%sx' % a
                _poly = 'x' if min(n, 3) == 1 else 'x^%s' % min(n, 3)
                hints = [
                    'Let u = %s, the polynomial factor, and differentiate it.' % _poly,
                    'Let dv = e^{%s} dx.' % _ax,
                    'Differentiate u and integrate dv; repeat if degree > 1.',
                ]
            elif sub == 'polynomial-trig':
                integ = (x ** min(n, 3)) * sp.sin(a * x)
                _ax = 'x' if a == 1 else '%sx' % a
                hints = [
                    'Choose u = %s, the polynomial factor, and dv = sin(%s) dx.' % ('x' if min(n, 3) == 1 else 'x^%s' % min(n, 3), _ax),
                    'Differentiate the polynomial.',
                    'Integrate the sine factor, including the chain-rule factor from sin(%s).' % _ax,
                ]
            elif sub == 'log':
                integ = (x ** (n - 1 if n > 1 else 0)) * sp.log(a * x) if n > 1 else sp.log(a * x)
                _ax = 'x' if a == 1 else '%sx' % a
                hints = [
                    'Take u = ln(%s).' % _ax,
                    'Let dv = %s, the power of x that multiplies the logarithm, and integrate it to find v.' % ('x^%s dx' % (n - 1) if n > 2 else 'x dx' if n == 2 else 'dx'),
                    'Evaluate uv - integral of v du; since du = dx/x, the new integral is a power of x, which integrates by the power rule.',
                ]
            else:
                integ = sp.exp(a * x) * sp.sin((b or 1) * x)
                _ax = 'x' if a == 1 else '%sx' % a
                _bx = 'x' if (b or 1) == 1 else '%sx' % (b or 1)
                hints = [
                    'Apply parts twice to e^{%s} sin(%s) until the original integral returns.' % (_ax, _bx),
                    'Track the signs carefully when differentiating and integrating.',
                    'Solve algebraically for the integral I.',
                ]
                sub = 'cyclic'
            samples = SP if sub == 'log' else (ST if 'trig' in sub or sub == 'cyclic' else SE)
            p = pack(integ, sub, hints, ['Use integration by parts.'], samples, n_try, techniques=['integration-by-parts'])
        elif technique == 'trigonometric-integrals':
            sub = sub or random.choice(['sin', 'cos', 'sin-cos', 'tan', 'sec', 'tan-sec', 'cot', 'csc', 'cot-csc'])
            if sub == 'sin':
                pwr = 1 + (difficulty % 4)
                has_cos = random.random() < 0.5
                integ = sp.sin(a * x) ** pwr * (sp.cos(a * x) if has_cos else 1)
                if has_cos and pwr % 2 == 1:
                    hints = [
                        'The cosine factor matches the derivative of sine (up to the chain-rule constant %s).' % a,
                        'Let u = sin(%sx) and rewrite the remaining even power of sine as a power of u.' % ('' if a == 1 else '%s' % a),
                        'Integrate the resulting power of u and back-substitute; add +C.',
                    ]
                elif has_cos:
                    _ax = '' if a == 1 else '%s' % a
                    hints = [
                        'The cosine factor matches the derivative of sine (up to the chain-rule constant %s).' % a,
                        'Let u = sin(%sx); the even power of sine becomes a power of u.' % _ax,
                        'Integrate the power of u and return to x; add +C.',
                    ]
                elif pwr % 2 == 0:
                    hints = [
                        'Even power of sine: apply sin^2(theta) = (1 - cos 2theta)/2 to sin^%s(%sx).' % (pwr, '' if a == 1 else '%s' % a),
                        'Expand and reduce any remaining cos^2 of a multiple angle the same way.',
                        'Integrate the resulting constants and cosines term by term; add +C.',
                    ]
                else:
                    hints = [
                        'Odd power of sine with no cosine factor: save one sin and convert sin^2 = 1 - cos^2.',
                        'Let u = cos(%sx) so du = -%s sin(%sx) dx.' % (('' if a == 1 else '%s' % a), a, ('' if a == 1 else '%s' % a)),
                        'Integrate the polynomial in u and back-substitute; add +C.',
                    ]
            elif sub == 'cos':
                pwr = 1 + (difficulty % 4)
                has_sin = random.random() < 0.5
                integ = sp.cos(a * x) ** pwr * (sp.sin(a * x) if has_sin else 1)
                if has_sin and pwr % 2 == 1:
                    hints = [
                        'The sine factor matches the derivative of cosine (up to a sign and the chain-rule constant %s).' % a,
                        'Let u = cos(%sx) and rewrite leftover cosine powers as powers of u.' % ('' if a == 1 else '%s' % a),
                        'Integrate the power of u and back-substitute; add +C.',
                    ]
                elif has_sin:
                    _ax = '' if a == 1 else '%s' % a
                    hints = [
                        'The sine factor matches the derivative of cosine (up to a sign and the chain-rule constant %s).' % a,
                        'Let u = cos(%sx); the even power of cosine becomes a power of u.' % _ax,
                        'Integrate the power of u and return to x; add +C.',
                    ]
                elif pwr % 2 == 0:
                    hints = [
                        'Even power of cosine: apply cos^2(theta) = (1 + cos 2theta)/2 to cos^%s(%sx).' % (pwr, '' if a == 1 else '%s' % a),
                        'Expand and reduce any remaining cos^2 of a multiple angle the same way.',
                        'Integrate the resulting constants and cosines term by term; add +C.',
                    ]
                else:
                    hints = [
                        'Odd power of cosine with no sine factor: save one cos and convert cos^2 = 1 - sin^2.',
                        'Let u = sin(%sx) so du = %s cos(%sx) dx.' % (('' if a == 1 else '%s' % a), a, ('' if a == 1 else '%s' % a)),
                        'Integrate the polynomial in u and back-substitute; add +C.',
                    ]
            elif sub == 'tan-sec':
                integ = sp.tan(x) ** n * sp.sec(x) ** 2
                hints = ['sec^2 is the derivative of tan.', 'Let u = tan(x).', 'Integrate the power of u.']
            elif sub == 'cot-csc':
                integ = sp.cot(x) ** n * sp.csc(x) ** 2
                hints = ['csc^2 relates to the derivative of cot.', 'Let u = cot(x).', 'Watch the sign of du.']
            elif sub == 'tan':
                integ = sp.tan(a * x) ** min(n, 3)
                _tp = min(n, 3)
                _ax = 'x' if a == 1 else '%sx' % a
                if _tp == 1:
                    hints = [
                        'Write tan(%s) = sin(%s)/cos(%s); the numerator is a multiple of the derivative of cos(%s).' % (_ax, _ax, _ax, _ax),
                        'Let u = cos(%s), so du = %s dx, and the integral becomes a multiple of the integral of 1/u.' % (_ax, '-sin(x)' if a == 1 else '-%s sin(%s)' % (a, _ax)),
                        ('Integrate to get -ln|cos(x)| + C.' if a == 1 else 'Integrate to get -(1/%s) ln|cos(%s)| + C.' % (a, _ax)),
                    ]
                elif _tp == 2:
                    hints = [
                        'Rewrite tan^2(%s) = sec^2(%s) - 1.' % (_ax, _ax),
                        'The antiderivative of sec^2(%s) is %s.' % (_ax, 'tan(x)' if a == 1 else 'tan(%s)/%s' % (_ax, a)),
                        ('Subtract the integral of 1, which is x, and add +C.' if a == 1 else 'Subtract the integral of 1, which is x, and add +C.'),
                    ]
                else:
                    hints = [
                        'Write tan^3(%s) = tan(%s)(sec^2(%s) - 1), so the integral splits into the integral of tan(%s) sec^2(%s) minus the integral of tan(%s).' % (_ax, _ax, _ax, _ax, _ax, _ax),
                        'For the first piece let u = tan(%s); for the second piece write tan(%s) = sin(%s)/cos(%s) and let v = cos(%s).' % (_ax, _ax, _ax, _ax, _ax),
                        'Integrate both pieces (a power of u and a logarithm), combine them, and add +C.',
                    ]
            elif sub == 'sec':
                sec_n = 2 * min(n, 3)
                integ = sp.sec(x) ** sec_n
                if sec_n == 2:
                    hints = [
                        'Recognize sec^2(x) as the derivative of tan(x).',
                        'The antiderivative is tan(x) (no leftover secant power to rewrite).',
                        'Add +C.',
                    ]
                else:
                    hints = [
                        'The power of secant is even and at least 4: save one sec^2 for du.',
                        'Write the remaining sec^{%s} with sec^2 = 1 + tan^2.' % (sec_n - 2),
                        'Let u = tan(x) and integrate the resulting polynomial in u; add +C.',
                    ]
            elif sub == 'cot':
                integ = sp.cot(a * x)
                _ax = '' if a == 1 else str(a)
                _du = 'cos(%sx) dx' % _ax if a == 1 else '%s cos(%sx) dx' % (a, _ax)
                _int = 'Integrate (1/u) du to get ln|sin(x)| + C.' if a == 1 else (
                    'Integrate (1/%s)(1/u) du to get (1/%s) ln|sin(%sx)| + C.' % (a, a, _ax))
                hints = [
                    'Rewrite cot(%sx) = cos(%sx)/sin(%sx).' % (_ax, _ax, _ax),
                    'Let u = sin(%sx). Then du = %s.' % (_ax, _du),
                    _int,
                ]
            elif sub == 'csc':
                integ = sp.csc(a * x) ** 2
                hints = [
                    ('Recognize csc^2(x) as the negative of the derivative of cot(x).' if a == 1 else
                     'Recognize csc^2(%sx) as the negative of the derivative of cot(%sx), up to the chain-rule factor %s.' % (a, a, a)),
                    ('The antiderivative is -cot(x).' if a == 1 else 'The antiderivative is -cot(%sx)/%s.' % (a, a)),
                    'Add +C.',
                ]
            else:
                # Prefer even*even product or odd-power cases with concrete next steps
                if n % 2 == 0:
                    integ = sp.sin(x) ** 2 * sp.cos(x) ** 2
                    hints = [
                        'Rewrite sin^2(x) cos^2(x) = (sin(2x))^2 / 4 using the double-angle identity.',
                        'Reduce sin^2(2x) with (1 - cos(4x))/2.',
                        'Integrate the resulting constants and cos(4x) term by term; add +C.',
                    ]
                else:
                    integ = sp.sin(x) ** 2 * sp.cos(x)
                    hints = [
                        'The cosine factor matches the derivative of sine.',
                        'Let u = sin(x). Then du = cos(x) dx, and the integrand becomes u^2.',
                        'Integrate u^2 and back-substitute; add +C.',
                    ]
                sub = 'sin-cos'
            p = pack(integ, sub, hints, ['Use a trigonometric-integral technique.'], ST, n_try, techniques=['trigonometric-integrals'])
        elif technique == 'trigonometric-substitution':
            sub = sub or random.choice(['sin-sub', 'tan-sub', 'sec-sub'])
            if sub == 'sin-sub':
                integ = 1 / sp.sqrt(a ** 2 - x ** 2)
                hints = ['Form sqrt(%s - x^2) suggests the substitution x = %s sin theta.' % (a ** 2, a), 'Substitute dx = %s cos theta d theta and use %s - x^2 = %s cos^2 theta to simplify the radical.' % (a, a ** 2, a ** 2), 'Integrate with respect to theta, then use sin theta = x/%s to write the result in terms of x and add +C.' % a]
                samples = [sp.Rational(1, 12), sp.Rational(1, 8), sp.Rational(1, 6), sp.Rational(1, 5)]
            elif sub == 'tan-sub':
                integ = 1 / sp.sqrt(x ** 2 + a ** 2) if difficulty >= 3 else 1 / (x ** 2 + a ** 2)
                hints = ['Form %s + x^2 suggests the substitution x = %s tan theta (or the standard arctangent formula).' % (a ** 2, a), 'Substitute dx = %s sec^2 theta d theta and use 1 + tan^2 theta = sec^2 theta to simplify the resulting theta integral.' % a, 'Integrate with respect to theta, then use tan theta = x/%s to write the result in terms of x and add +C.' % a]
                samples = SE
            else:
                integ = sp.sqrt(x ** 2 - a ** 2) / x
                hints = ['Form sqrt(x^2 - %s) suggests the substitution x = %s sec theta, with |x| > %s.' % (a ** 2, a, a), 'Substitute dx = %s sec theta tan theta d theta and use x^2 - %s = %s tan^2 theta to simplify the radical, which leads to a tangent power.' % (a, a ** 2, a ** 2), 'Integrate the tangent power in theta, then use sec theta = x/%s to write the result in terms of x and add +C.' % a]
                samples = [a + sp.Rational(1, 2), a + 1, a + 2, a + 3]
                sub = 'sec-sub'
            p = pack(integ, sub, hints, ['Use a trigonometric substitution.'], samples, n_try, techniques=['trigonometric-substitution'])
        elif technique == 'partial-fractions':
            sub = sub or random.choice(['distinct-linear', 'repeated-linear', 'irreducible-quadratic', 'improper'])
            r1 = random.randint(-3, 2)
            r2 = r1 + random.randint(1, 4)
            if sub == 'distinct-linear':
                # Choose a numerator that does not cancel with either linear factor
                integ = (a * x + (b if b is not None else 1)) / ((x - r1) * (x - r2))
                cancelled = sp.cancel(sp.together(integ))
                _n, _d = sp.fraction(sp.together(cancelled))
                try:
                    if _d == 1 or sp.degree(sp.Poly(sp.expand(_d), x)) < 2:
                        continue
                except Exception:
                    continue
                def _lin(r):
                    if r == 0:
                        return 'x'
                    if r > 0:
                        return 'x - %s' % r
                    return 'x + %s' % (-r)
                hints = [
                    'Factor the denominator into distinct linear factors (%s) and (%s).' % (_lin(r1), _lin(r2)),
                    'Write the integrand as A/(%s) + B/(%s).' % (_lin(r1), _lin(r2)),
                    'Solve for A and B (clear the denominator or plug in roots), then integrate each log term.',
                ]
                samples = [r1 + sp.Rational(1, 3), r2 + sp.Rational(1, 3), 8, -8]
            elif sub == 'repeated-linear':
                integ = 1 / ((x - r1) ** 2 * (x - r2))
                def _linr(r):
                    if r == 0:
                        return 'x'
                    if r > 0:
                        return 'x - %s' % r
                    return 'x + %s' % (-r)
                _lr, _ls = _linr(r1), _linr(r2)
                _plr = _lr if r1 == 0 else '(%s)' % _lr
                _pls = _ls if r2 == 0 else '(%s)' % _ls
                hints = [
                    'The denominator %s^2%s contains the repeated linear factor %s, so use partial fractions with a term for each power of that factor.' % (_plr, _pls, _plr),
                    'Write 1/(%s^2%s) = A/%s + B/%s^2 + C/%s, clear the denominator, and solve for A, B, and C.' % (_plr, _pls, _plr, _plr, _pls),
                    'Integrate the simple linear terms as logarithms with absolute values, and integrate the 1/%s^2 term by the power rule to get a multiple of -1/%s. Add +C.' % (_plr, _plr),
                ]
                samples = [r1 + sp.Rational(1, 3), r2 + sp.Rational(1, 3), 9, -9]
            elif sub == 'irreducible-quadratic':
                integ = 1 / (x * (x ** 2 + a))
                hints = [
                    'The denominator x(x^2 + %s) is a linear factor times the irreducible quadratic x^2 + %s, so use partial fractions.' % (a, a),
                    'Write 1/(x(x^2 + %s)) = A/x + (Bx + C)/(x^2 + %s), clear the denominator, and solve for A, B, and C.' % (a, a),
                    'Integrate A/x as a logarithm; the quadratic term has numerator proportional to x, the derivative of x^2 + %s, so it integrates by substitution to a logarithm of x^2 + %s. Add +C.' % (a, a),
                ]
                samples = SP
            else:
                # Needs division (or rewrite) plus a real partial-fraction split
                integ = (x ** 3 + a) / (x * (x ** 2 + 1))
                hints = [
                    'Compare degrees; divide or rewrite so the rational part is proper.',
                    'Decompose into A/x + (Bx+C)/(x^2+1).',
                    'Integrate each term (log and arctangent).',
                ]
                samples = SP
                sub = 'improper'
            # Reject cancelled / single-factor rationals for any PF subcategory
            cancelled = sp.cancel(sp.together(integ))
            _n, _d = sp.fraction(sp.together(cancelled))
            try:
                _deg = 0 if _d == 1 else sp.degree(sp.Poly(sp.expand(_d), x))
            except Exception:
                _deg = 0
            if _d == 1 or _deg < 2:
                continue
            p = pack(integ, sub, hints, ['Use partial fractions.'], samples, n_try, techniques=['partial-fractions'])
            if p and p.get('technique') != 'partial-fractions':
                continue
        else:
            raise SystemExit('Unknown technique: %s' % technique)

        if p:
            return p
    raise SystemExit(('Could not generate a verified mixed multi-technique problem; try --technique with another id or use the bank.') if force_mixed else 'Could not generate a verified problem; try again or use the bank.')


def cmd_list_techniques(_: argparse.Namespace) -> int:
    bank = load_bank()
    progress = load_progress()
    print("Available techniques:")
    for t in bank["techniques"]:
        st = ensure_tech(progress, t["id"])
        mastery_update(st)
        nbank = sum(1 for p in bank["problems"] if p["technique"] == t["id"])
        print(
            f"  {t['id']:28s}  {t['name']}  | bank={nbank} attempts={st['attempts']} "
            f"mastery={st['mastery']:.2f} pref_diff={st.get('preferred_difficulty', 2)}"
        )
        print(f"    {t['description']}")
        subs = bank.get("subcategories", {}).get(t["id"], [])
        if subs:
            print(f"    subcategories: {', '.join(subs)}")
    return 0


def cmd_list_subcategories(args: argparse.Namespace) -> int:
    bank = load_bank()
    subs = bank.get("subcategories", {})
    techs = [args.technique] if args.technique else list(subs)
    for tid in techs:
        print(f"{tid}:")
        pool = [p for p in bank["problems"] if matches_technique(p, tid)]
        counts = Counter(p.get("subcategory", "?") for p in pool)
        for s in subs.get(tid, sorted(counts)):
            print(f"  {s}: {counts.get(s, 0)} bank problems")
        mixed_n = sum(1 for p in pool if p.get("is_mixed") or len(problem_techniques(p)) > 1)
        print(f"  (includes {mixed_n} mixed problems that also use this technique)")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    bank = load_bank()
    progress = load_progress()
    if bool(args.technique) == bool(args.random) and not (args.technique or args.random):
        print("Specify --technique or --random.", file=sys.stderr)
        return 2
    if args.random and args.technique:
        print("Use only one of --technique or --random.", file=sys.stderr)
        return 2
    technique = None if args.random else args.technique
    p = pick_from_bank(bank, progress, technique, args.difficulty, args.subcategory)
    if p is None:
        print("No bank problem matched; try generate --adaptive.", file=sys.stderr)
        return 1
    reveal = technique is not None
    print(format_problem(p, reveal_technique=reveal))
    if args.random:
        print("RANDOM_MODE: true")
        print("FIRST_HINT_POLICY: On first hint, tell the student which technique to use.")
    return 0


def cmd_generate(args: argparse.Namespace) -> int:
    bank = load_bank()
    progress = load_progress()
    progress.setdefault("generated_problems", [])
    tech = args.technique
    if args.adaptive or not tech:
        tech = tech or choose_technique(progress, bank)
    diff = args.difficulty
    if diff is None or args.adaptive:
        diff = adaptive_difficulty(progress, tech)
    sub = args.subcategory
    # If bank still has unused items at this level, tutor may prefer bank; generation still allowed explicitly.
    force_mixed = bool(getattr(args, "mixed", False))
    p = generate_problem(tech, diff, sub, progress, mixed=True if force_mixed else None)
    progress["generated_ids"].append(p["id"])
    progress["generated_problems"].append(p)
    if len(progress["generated_problems"]) > 200:
        progress["generated_problems"] = progress["generated_problems"][-200:]
    save_progress(progress)
    print(format_problem(p, reveal_technique=True))
    print("GENERATED: true")
    print("NOTE: Answer was SymPy-verified before serving.")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    bank = load_bank()
    progress = load_progress()
    p = get_problem(bank, args.id, progress)
    print(format_problem(p, reveal_technique=True))
    return 0


def cmd_hint(args: argparse.Namespace) -> int:
    bank = load_bank()
    progress = load_progress()
    p = get_problem(bank, args.id, progress)
    level = args.level
    n = len(p["hints"])
    if level < 1 or level > n:
        print(f"Hint level must be between 1 and {n}.", file=sys.stderr)
        return 2
    techs = problem_techniques(p)
    if args.technique_reveal:
        # Mixed: reveal one technique per hint level
        if len(techs) > 1:
            idx = min(level, len(techs)) - 1
            revealed = techs[idx]
            name = next((t["name"] for t in bank["techniques"] if t["id"] == revealed), revealed)
            print(f"TECHNIQUE_REVEAL: At this hint level, focus on '{revealed}' ({name}).")
            print(f"TECHNIQUES_SO_FAR: {', '.join(techs[: idx + 1])}")
            if level >= len(techs):
                print(f"ALL_TECHNIQUES: {', '.join(techs)} (mixed)")
        else:
            print(f"TECHNIQUE_REVEAL: Use the technique '{p['technique']}'.")
            name = next((t["name"] for t in bank["techniques"] if t["id"] == p["technique"]), p["technique"])
            print(f"TECHNIQUE_NAME: {name}")
        if p.get("subcategory"):
            print(f"SUBCATEGORY: {p['subcategory']}")
    print(f"HINT_LEVEL: {level}/{n}")
    print(f"HINT: {p['hints'][level - 1]}")
    if level == n:
        print("NOTE: Last hint. If still stuck, teach the full solution next.")
    else:
        print(f"REMAINING_HINTS: {n - level}")
    return 0


def cmd_solution(args: argparse.Namespace) -> int:
    bank = load_bank()
    progress = load_progress()
    p = get_problem(bank, args.id, progress)
    print(f"PROBLEM_ID: {p['id']}")
    techs = problem_techniques(p)
    if len(techs) > 1 or p.get("is_mixed"):
        print(f"TECHNIQUES: {', '.join(techs)} (mixed)")
        print(f"PRIMARY: {p['technique']}")
    else:
        print(f"TECHNIQUE: {p['technique']}")
    if p.get("subcategory"):
        print(f"SUBCATEGORY: {p['subcategory']}")
    print("SOLUTION_STEPS:")
    for i, step in enumerate(p["solution_steps"], 1):
        print(f"  {i}. {step}")
    print(f"ANSWER: {p['answer']}")
    print("TEACHING_NOTE: Briefly restate each technique used, then offer another problem.")
    return 0


def try_sympy_check(integrand: str, answer_expr: str, student: str) -> tuple[str, str]:
    if not HAS_SYMPY:
        return (
            "unavailable",
            "sympy not installed; differentiate the student answer and compare to the integrand.",
        )
    x = sp.symbols("x")
    try:
        s = student.strip()
        for suffix in ("+ C", "+C", "+ c", "+c"):
            if s.endswith(suffix):
                s = s[: -len(suffix)].strip()
                break
        s = s.replace("^", "**")
        student_expr = sp.sympify(
            s, locals={"x": x, "ln": sp.log, "arcsin": sp.asin, "arccos": sp.acos, "arctan": sp.atan}
        )
        official = sp.sympify(answer_expr, locals={"x": x})
        integrand_expr = sp.sympify(integrand, locals={"x": x})
        if sp.simplify(sp.diff(student_expr - official, x)) == 0:
            return "ok", "Matches official antiderivative up to a constant."
        if sp.simplify(sp.diff(student_expr, x) - integrand_expr) == 0:
            return "ok", "Differentiates to the integrand (equivalent form)."
        # numeric
        for xv in [0.4, 0.7, 1.3, 2.1]:
            try:
                if abs(complex(sp.diff(student_expr - official, x).subs(x, xv).evalf())) > 1e-6:
                    break
            except Exception:
                continue
        else:
            return "ok", "Matches numerically up to a constant."
        return "fail", "Not equivalent. Ask the student to check differentiation or algebra."
    except Exception as e:
        return "parse_error", f"Could not parse student answer: {e}"


def cmd_check(args: argparse.Namespace) -> int:
    bank = load_bank()
    progress = load_progress()
    p = get_problem(bank, args.id, progress)
    status, msg = try_sympy_check(p["integrand"], p["answer_expr"], args.answer)
    print(f"CHECK_STATUS: {status}")
    print(f"MESSAGE: {msg}")
    print(f"OFFICIAL_ANSWER: {p['answer']}")
    print(f"INTEGRAND: {p['integrand']}")
    return 0 if status == "ok" else 1


def cmd_record(args: argparse.Namespace) -> int:
    bank = load_bank()
    progress = load_progress()
    p = get_problem(bank, args.id, progress)
    tech = ensure_tech(progress, p["technique"])
    result = args.result
    hints_used = args.hints_used if args.hints_used is not None else 0
    tech["attempts"] += 1
    tech["hints_used_total"] += max(0, hints_used)
    tech["last_practiced"] = datetime.now(timezone.utc).isoformat()
    if result == "correct":
        tech["correct"] += 1
    elif result == "incorrect":
        tech["incorrect"] += 1
    elif result == "hints":
        tech["solved_with_hints"] += 1
    elif result == "gave_up":
        tech["gave_up"] += 1
    else:
        print("result must be correct|incorrect|hints|gave_up", file=sys.stderr)
        return 2
    # subcategory stats
    sub = p.get("subcategory")
    if sub:
        sc = tech.setdefault("subcategories", {}).setdefault(
            sub, {"attempts": 0, "correct": 0, "hints": 0, "gave_up": 0}
        )
        sc["attempts"] += 1
        if result == "correct":
            sc["correct"] += 1
        elif result == "hints":
            sc["hints"] += 1
        elif result == "gave_up":
            sc["gave_up"] += 1
    mastery_update(tech)
    new_diff = tune_difficulty(tech, result, hints_used)

    # Update all techniques on mixed problems (primary weighted more inside apply_ability_outcome)
    techs = problem_techniques(p)
    ability_result = result
    apply_ability_outcome(
        progress,
        techs,
        p["technique"],
        int(p.get("difficulty") or new_diff),
        ability_result,
        source="training",
        subcategory=sub,
    )
    # Secondary techniques: also bump legacy counters lightly for mixed
    for tid in techs:
        if tid == p["technique"]:
            continue
        st2 = ensure_tech(progress, tid)
        st2["attempts"] += 1
        if result == "correct":
            st2["correct"] += 1
        elif result == "incorrect":
            st2["incorrect"] += 1
        elif result == "hints":
            st2["solved_with_hints"] += 1
        elif result == "gave_up":
            st2["gave_up"] += 1
        st2["hints_used_total"] += max(0, hints_used)
        st2["last_practiced"] = tech["last_practiced"]
        mastery_update(st2)
        at2 = ensure_ability_tech(ensure_ability(progress), tid)
        st2["preferred_difficulty"] = at2["recommended_difficulty"]

    # Sync primary preferred_difficulty with ability recommendation
    at_primary = ensure_ability_tech(ensure_ability(progress), p["technique"])
    new_diff = int(at_primary["recommended_difficulty"])
    tech["preferred_difficulty"] = new_diff

    progress["history"].append(
        {
            "problem_id": p["id"],
            "technique": p["technique"],
            "techniques": techs,
            "subcategory": sub,
            "result": result,
            "hints_used": hints_used,
            "difficulty": p.get("difficulty"),
            "source": p.get("source", "bank"),
            "at": tech["last_practiced"],
        }
    )
    if len(progress["history"]) > 500:
        progress["history"] = progress["history"][-500:]
    save_progress(progress)
    print(f"RECORDED: {p['id']} result={result} hints_used={hints_used}")
    print(f"TECHNIQUE: {p['technique']}")
    if len(techs) > 1:
        print(f"TECHNIQUES_UPDATED: {', '.join(techs)}")
    if sub:
        print(f"SUBCATEGORY: {sub}")
    print(f"ATTEMPTS: {tech['attempts']}")
    print(f"ACCURACY: {accuracy(tech):.1%}")
    print(f"MASTERY: {tech['mastery']:.3f}")
    print(f"PREFERRED_DIFFICULTY: {new_diff}")
    print(
        f"ABILITY_UPDATE: {p['technique']} level={at_primary['estimated_level']:.2f} "
        f"band={at_primary['band']} recommended_difficulty={new_diff}"
    )
    print(f"PROGRESS_FILE: {progress_path()}")
    return 0


def cmd_progress(_: argparse.Namespace) -> int:
    bank = load_bank()
    progress = load_progress()
    print(f"PROGRESS_FILE: {progress_path()}")
    print("TECHNIQUE_SUMMARY:")
    hdr = f"{'id':28s} {'att':>4} {'ok':>4} {'hint':>4} {'bad':>4} {'quit':>4} {'acc':>7} {'mastery':>8} {'diff':>4}"
    print(hdr)
    total = 0
    for t in bank["techniques"]:
        st = ensure_tech(progress, t["id"])
        mastery_update(st)
        total += st["attempts"]
        print(
            f"{t['id']:28s} {st['attempts']:4d} {st['correct']:4d} {st['solved_with_hints']:4d} "
            f"{st['incorrect']:4d} {st['gave_up']:4d} {accuracy(st):7.1%} {st['mastery']:8.3f} "
            f"{int(st.get('preferred_difficulty', 2)):4d}"
        )
        for sub, sc in sorted(st.get("subcategories", {}).items()):
            print(f"    sub:{sub}: attempts={sc['attempts']} correct={sc['correct']}")
    print(f"TOTAL_ATTEMPTS: {total}")
    print(f"HISTORY_ENTRIES: {len(progress.get('history', []))}")
    print(f"GENERATED_SERVED: {len(progress.get('generated_ids', []))}")
    return 0


def cmd_recommend(_: argparse.Namespace) -> int:
    bank = load_bank()
    progress = load_progress()
    ability = recompute_ability_summary(progress)
    placement = ensure_placement(progress)
    if placement.get("status") in ("not_started",) and all(
        ensure_ability_tech(ability, t["id"])["quiz_attempts"]
        + ensure_ability_tech(ability, t["id"])["training_attempts"]
        == 0
        for t in bank["techniques"]
    ):
        print("PLACEMENT_OFFER: No ability data yet. Offer quiz-start (or quiz-skip to practice immediately).")
    ranked = []
    band_priority = {"weak": 0, "untested": 1, "developing": 2, "strong": 3}
    for t in bank["techniques"]:
        st = ensure_tech(progress, t["id"])
        mastery_update(st)
        at = ensure_ability_tech(ability, t["id"])
        priority = (
            (3 - band_priority.get(at["band"], 1)) * 2.0
            + (1.0 - st["mastery"]) * 2.0
            + (1.0 / (1 + st["attempts"]))
            + (5 - at["estimated_level"]) * 0.15
        )
        ranked.append((priority, t, st, at))
    ranked.sort(key=lambda x: -x[0])
    print("RECOMMENDATIONS (highest priority first):")
    for i, (pri, t, st, at) in enumerate(ranked, 1):
        reason = []
        if at["band"] == "untested" and st["attempts"] == 0:
            reason.append("not practiced yet")
        reason.append(f"ability {at['band']} (level {at['estimated_level']:.2f})")
        if st["mastery"] < 0.4 and st["attempts"]:
            reason.append("low mastery")
        elif st["mastery"] < 0.7 and st["attempts"]:
            reason.append("needs consolidation")
        elif st["attempts"]:
            reason.append("mastery ok")
        reason.append(f"recommended difficulty {at['recommended_difficulty']}")
        print(
            f"  {i}. {t['id']} ({t['name']}) mastery={st['mastery']:.2f} "
            f"attempts={st['attempts']} — {', '.join(reason)}"
        )
    best = ranked[0][1]
    best_at = ranked[0][3]
    print(
        f"NEXT_SUGGESTION: Practice technique '{best['id']}' at difficulty "
        f"{best_at['recommended_difficulty']} (or generate --adaptive)."
    )
    print("TIP: Run report for the full ability report and training plan.")
    return 0


def cmd_verify_bank(_: argparse.Namespace) -> int:
    if not HAS_SYMPY:
        print("sympy required", file=sys.stderr)
        return 2
    bank = load_bank()
    x = sp.symbols("x", real=True, positive=True)
    ok = fail = 0
    for p in bank["problems"]:
        try:
            integ = sp.sympify(p["integrand"], locals={"x": x})
            ans = sp.sympify(p["answer_expr"], locals={"x": x})
            err = sp.diff(ans, x) - integ
            # Prefer samples away from singularities; include small positives and larger values
            samples = [sp.Rational(i, 13) for i in range(1, 6)] + [
                sp.Rational(1, 4), sp.Rational(3, 7), 2, 3, 5, sp.Rational(7, 2)
            ]
            tech = p.get("technique", "")
            if tech == "trigonometric-substitution" or "sqrt" in p.get("integrand", ""):
                samples = [sp.Rational(1, 12), sp.Rational(1, 8), sp.Rational(1, 6),
                           sp.Rational(1, 5), sp.Rational(1, 4), sp.Rational(2, 7)]
            vals = []
            for xv in samples:
                try:
                    v = err.subs(x, xv).evalf()
                    vals.append(abs(complex(v)))
                except Exception:
                    continue
            good = bool(vals) and max(vals) < 1e-5
            if good:
                ok += 1
            else:
                fail += 1
                print(f"FAIL {p['id']} vals={vals[:3] if vals else None}")
        except Exception as e:
            fail += 1
            print(f"FAIL {p['id']}: {e}")
    print(f"SUMMARY: ok={ok} fail={fail} total={ok+fail}")
    return 0 if fail == 0 else 1



def cmd_bank_stats(_: argparse.Namespace) -> int:
    bank = load_bank()
    problems = bank["problems"]
    print(f"BANK_VERSION: {bank.get('version', '?')}")
    print(f"TOTAL_PROBLEMS: {len(problems)}")
    mixed = [p for p in problems if p.get("is_mixed") or len(problem_techniques(p)) > 1]
    print(f"MIXED_PROBLEMS: {len(mixed)}")
    print("BY_TECHNIQUE (primary / including mixed):")
    for t in bank["techniques"]:
        tid = t["id"]
        primary = sum(1 for p in problems if p["technique"] == tid)
        including = sum(1 for p in problems if matches_technique(p, tid))
        mix_here = sum(
            1
            for p in problems
            if matches_technique(p, tid) and (p.get("is_mixed") or len(problem_techniques(p)) > 1)
        )
        diffs = Counter(p["difficulty"] for p in problems if matches_technique(p, tid))
        dstr = " ".join(f"d{d}={diffs.get(d, 0)}" for d in range(1, 6))
        print(f"  {tid}: primary={primary} including_mixed={including} mixed_tagged={mix_here} | {dstr}")
    print("MIXED_BY_PAIR:")
    pairs = Counter()
    for p in mixed:
        techs = tuple(sorted(problem_techniques(p)))
        pairs[techs] += 1
    for pair, n in pairs.most_common():
        print(f"  {' + '.join(pair)}: {n}")
    print("TRIG_INTEGRAL_SUBCATEGORIES:")
    pool = [p for p in problems if matches_technique(p, "trigonometric-integrals")]
    for s, n in sorted(Counter(p.get("subcategory", "?") for p in pool).items()):
        print(f"  {s}: {n}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Integration practice skill helper")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list-techniques")
    s = sub.add_parser("list-subcategories")
    s.add_argument("--technique")
    s = sub.add_parser("serve")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--technique")
    g.add_argument("--random", action="store_true")
    s.add_argument("--difficulty", type=int, choices=[1, 2, 3, 4, 5])
    s.add_argument("--subcategory")
    s = sub.add_parser("generate")
    s.add_argument("--technique")
    s.add_argument("--difficulty", type=int, choices=[1, 2, 3, 4, 5])
    s.add_argument("--subcategory")
    s.add_argument("--adaptive", action="store_true", help="Choose technique/difficulty from mastery")
    s.add_argument("--mixed", action="store_true", help="Force a multi-technique problem")
    s = sub.add_parser("show"); s.add_argument("--id", required=True)
    s = sub.add_parser("hint")
    s.add_argument("--id", required=True)
    s.add_argument("--level", type=int, required=True)
    s.add_argument("--technique-reveal", action="store_true")
    s = sub.add_parser("solution"); s.add_argument("--id", required=True)
    s = sub.add_parser("check"); s.add_argument("--id", required=True); s.add_argument("--answer", required=True)
    s = sub.add_parser("record")
    s.add_argument("--id", required=True)
    s.add_argument("--result", required=True, choices=["correct", "incorrect", "hints", "gave_up"])
    s.add_argument("--hints-used", type=int, default=0)
    sub.add_parser("progress")
    sub.add_parser("recommend")
    sub.add_parser("verify-bank")
    sub.add_parser("bank-stats")
    # Placement quiz & ability report
    s = sub.add_parser("quiz-start", help="Begin or resume placement quiz")
    s.add_argument("--restart", action="store_true", help="Wipe in-progress/completed quiz and start over")
    sub.add_parser("quiz-next", help="Serve the next placement problem")
    s = sub.add_parser("quiz-answer", help="Score a placement answer")
    s.add_argument("--id", required=False, help="Optional. Defaults to the current placement problem.")
    s.add_argument("--answer", help="Student answer expression (checked with SymPy)")
    s.add_argument("--result", choices=["correct", "incorrect", "unknown"])
    sub.add_parser("quiz-status", help="Placement progress without revealing answers")
    sub.add_parser("quiz-finish", help="End placement and print ability report")
    sub.add_parser("quiz-skip", help="Skip placement and practice normally")
    sub.add_parser("report", help="Print the current integration ability report")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return {
        "list-techniques": cmd_list_techniques,
        "list-subcategories": cmd_list_subcategories,
        "serve": cmd_serve,
        "generate": cmd_generate,
        "show": cmd_show,
        "hint": cmd_hint,
        "solution": cmd_solution,
        "check": cmd_check,
        "record": cmd_record,
        "progress": cmd_progress,
        "recommend": cmd_recommend,
        "verify-bank": cmd_verify_bank,
        "bank-stats": cmd_bank_stats,
        "quiz-start": cmd_quiz_start,
        "quiz-next": cmd_quiz_next,
        "quiz-answer": cmd_quiz_answer,
        "quiz-status": cmd_quiz_status,
        "quiz-finish": cmd_quiz_finish,
        "quiz-skip": cmd_quiz_skip,
        "report": cmd_report,
    }[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
