# Integration Practice Skill

Agent skill for **practicing indefinite integration** with guided hints, a large verified bank, **subcategories** (including trig-by-function), **adaptive SymPy generation**, an **adaptive placement quiz**, and a **live ability report**. Works with **DeepSeek Harness** and **OpenAI Codex**.

## Features

- **Six techniques**, **100+ problems each** (750+ total), difficulty **1–5**
- **Placement quiz**: on first use, optionally diagnose weak areas; later questions adapt by technique and difficulty from earlier answers; finishes with an ability report (skippable)
- **Live ability report**: per-technique level, band (weak/developing/strong), recommended training difficulty; updates in real time from training `record`
- **Mixed / multi-technique** problems (substitution+parts, trig identities+sub, rewrite+partial fractions, parts+trig sub, …) with a `techniques` list; practicing one technique also serves mixed items that use it; quiz/training update every listed technique
- **Subcategories** (e.g. `tan`, `sec`, `sin-cos`, `sin-sub`, `distinct-linear`) — students can request “integrals involving tan”
- **Adaptive generation**: parameterized templates (including mixed), answers computed and verified with SymPy before serving; difficulty follows the ability report after placement; random mode prefers weak techniques
- **Socratic hints**: one level at a time; mixed hint ladders reveal one technique per level; random mode may name the technique on the first hint; placement mode does not teach until the quiz ends
- **Progress**: attempts, accuracy, mastery, preferred difficulty, per-subcategory stats, placement state, ability model; `bank-stats` for bank composition

## Layout

```
.agents/skills/integration-practice/
  SKILL.md
  problems.json
  practice.py
README.md
docs/DESCRIPTION.md
scripts/          # bank rebuild helpers
.gitignore
```

## Install

### OpenAI Codex

Project: open this repo (`.agents/skills/` is discovered automatically).

User-level:

```bash
mkdir -p ~/.agents/skills
cp -R .agents/skills/integration-practice ~/.agents/skills/
```

### DeepSeek Harness

Same project path, or copy into another project's `.agents/skills/`, or install under your user skills root. Optional:

```bash
mkdir -p .dsh/skills
ln -s ../../.agents/skills/integration-practice .dsh/skills/integration-practice
```

### Dependencies

- Python 3
- Optional but recommended: `pip install sympy` (required for `generate`, `check`, `verify-bank`, and checking quiz answers with `--answer`)

## Usage

Ask the agent for a **placement quiz**, technique, subcategory, random drill, adaptive generate, or ability **report**. Helper CLI:

```bash
cd .agents/skills/integration-practice
python3 practice.py quiz-start
python3 practice.py quiz-next
python3 practice.py quiz-answer --result correct   # or incorrect|unknown; --id optional
python3 practice.py quiz-finish
python3 practice.py report
python3 practice.py list-techniques
python3 practice.py list-subcategories --technique trigonometric-integrals
python3 practice.py serve --technique trigonometric-integrals --subcategory tan
python3 practice.py serve --random
python3 practice.py generate --adaptive
python3 practice.py generate --mixed --technique substitution --difficulty 4
python3 practice.py bank-stats
python3 practice.py progress
python3 practice.py recommend
```

Progress file: `~/.integration-practice/progress.json` (override with `INTEGRATION_PRACTICE_PROGRESS`).

## Dialogue flowchart

```mermaid
flowchart TD
  A[Student opens practice] --> Z{Placement done?}
  Z -->|No| Q[Offer quiz-start or quiz-skip]
  Q -->|quiz| QN[quiz-next one problem]
  QN --> QA[quiz-answer]
  QA --> QR{Enough evidence?}
  QR -->|No| QN
  QR -->|Yes| QF[quiz-finish + ability]
  Q -->|skip| B
  Z -->|Yes| B{Mode}
  QF --> B
  B -->|Technique / subcategory| C[serve from bank]
  B -->|Random| D[serve --random]
  B -->|Adaptive| G[generate --adaptive]
  B -->|Report / progress| P[report / progress / recommend]
  C --> E[Show one integral]
  D --> E
  G --> V{SymPy verify}
  V -->|ok| E
  V -->|fail| G
  E --> F{Student response}
  F -->|Answer| H{Check}
  H -->|Correct| R[record + ability ability]
  H -->|Wrong| I[Next hint]
  F -->|Stuck| I
  I --> J{Hints left?}
  J -->|Yes| E
  J -->|No| K[Teach solution + record]
  R --> L[Next: bank or generate]
  K --> L
  L --> B
  D -. first hint .-> T[Reveal technique]
  T --> I
```

## References (design only)

Problem **types** and difficulty progressions were informed by:

- OpenStax Calculus Volume 1 — Techniques of Integration (open license)
- Paul's Online Math Notes — Calculus II integration techniques
- MIT OCW 18.01SC — Techniques of Integration unit
- Common Stewart / Thomas-style technique chapter sequences

**No copyrighted textbook exercises were copied.** Bank items and generated instances are original.

## Example

**Student:** I just installed this. Where should I start?

**Tutor:** Offer a short placement quiz (about 12–18 integrals, no hints) to build an ability report, or skip and pick a technique.

**Student:** Practice integrals involving tan.

**Tutor:** (serves a `trigonometric-integrals` / `tan` or `tan-sec` problem at the recommended difficulty from the report)  
Evaluate: ∫ tan³(x) sec²(x) dx. …

**Student:** Hint.

**Tutor:** sec²(x) is the derivative of tan(x). What substitution does that suggest?

## License

Educational use.
