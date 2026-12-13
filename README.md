# Integration Practice Skill

Agent skill for **practicing indefinite integration** with guided hints, a large verified bank, **subcategories** (including trig-by-function), and **adaptive SymPy generation**. Works with **DeepSeek Harness** and **OpenAI Codex**.

## Features

- **Six techniques**, **100+ problems each** (750+ total), difficulty **1–5**
- **Mixed / multi-technique** problems (substitution+parts, trig identities+sub, rewrite+partial fractions, parts+trig sub, …) with a `techniques` list; practicing one technique also serves mixed items that use it
- **Subcategories** (e.g. `tan`, `sec`, `sin-cos`, `sin-sub`, `distinct-linear`) — students can request “integrals involving tan”
- **Adaptive generation**: parameterized templates (including mixed), answers computed and verified with SymPy before serving; difficulty rises after unaided success and falls after mistakes / heavy hint use; random mode prefers weak techniques
- **Socratic hints**: one level at a time; mixed hint ladders reveal one technique per level; random mode may name the technique on the first hint
- **Progress**: attempts, accuracy, mastery, preferred difficulty, per-subcategory stats; `bank-stats` for bank composition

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

Same project path, or copy into another project’s `.agents/skills/`, or install under your user skills root. Optional:

```bash
mkdir -p .dsh/skills
ln -s ../../.agents/skills/integration-practice .dsh/skills/integration-practice
```

### Dependencies

- Python 3
- Optional but recommended: `pip install sympy` (required for `generate`, `check`, `verify-bank`)

## Usage

Ask the agent for a technique, subcategory, random drill, or adaptive generate. Helper CLI:

```bash
cd .agents/skills/integration-practice
python3 practice.py list-techniques
python3 practice.py list-subcategories --technique trigonometric-integrals
python3 practice.py serve --technique trigonometric-integrals --subcategory tan
python3 practice.py serve --random
python3 practice.py generate --adaptive
python3 practice.py generate --mixed --technique substitution --difficulty 4
python3 practice.py bank-stats
python3 practice.py progress
```

Progress file: `~/.integration-practice/progress.json` (gitignored patterns included).

## Dialogue flowchart

```mermaid
flowchart TD
  A[Student opens practice] --> B{Mode}
  B -->|Technique / subcategory| C[serve from bank]
  B -->|Random| D[serve --random]
  B -->|Adaptive| G[generate --adaptive]
  B -->|Progress| P[progress / recommend]
  C --> E[Show one integral]
  D --> E
  G --> V{SymPy verify}
  V -->|ok| E
  V -->|fail| G
  E --> F{Student response}
  F -->|Answer| H{Check}
  H -->|Correct| R[record + raise difficulty]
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

**Student:** Practice integrals involving tan.

**Tutor:** (serves a `trigonometric-integrals` / `tan` or `tan-sec` problem)  
Evaluate: ∫ tan³(x) sec²(x) dx. …

**Student:** Hint.

**Tutor:** sec²(x) is the derivative of tan(x). What substitution does that suggest?

## License

Educational use.
