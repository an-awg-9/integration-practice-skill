# Integration Practice Skill — Design Description

## Purpose

AI agent skill for Advanced Mathematics 1 / single-variable calculus integration drills. Packaged for DeepSeek Harness and OpenAI Codex under `.agents/skills/integration-practice/`.

## Scale

- **100+ problems per technique** across six techniques (**750+** total in the bank)
- Difficulty labels **1–5** with a real spread at every level per technique
- **Multi-technique (mixed)** problems with ordered `techniques[]` and `is_mixed`; usually difficulty 4–5; included when practicing any listed technique; generator can emit mixed items (`generate --mixed`)
- **Subcategories** for finer practice (trig-by-function: sin, cos, tan, cot, sec, csc; trig-sub: sin-sub, tan-sub, sec-sub; PF classes; etc.)
- **Adaptive placement quiz** covering all six techniques; probe difficulty moves up after correct answers and down after incorrect / don't-know; auto-finishes with enough evidence (cap ~18)
- **Live ability report** with overall level, per-technique bands and recommended difficulty; training `record` updates the model immediately

## Dialogue flow

First use: offer placement (`quiz-start`) or allow `quiz-skip`. Placement serves one hidden-technique bank problem at a time with no teaching until finish. After placement (or skip): one problem at a time → wait → escalate hints → teach after exhaustion → record mastery and refresh ability. Random mode hides the technique until the first hint. Mixed problems reveal one technique per hint level. Substitution hints begin with structure, not always the exact `u`.

Adaptive branch: when targeting a weakness or when the bank is thin at the recommended difficulty, `generate` builds a parameterized instance, computes the antiderivative with SymPy, verifies by differentiation, then serves it.

## Components

| Piece | Role |
|-------|------|
| `SKILL.md` | Tutor contract |
| `problems.json` | Verified bank + subcategory metadata + references note |
| `practice.py` | serve / generate / quiz-* / report / hint / check / record / recommend / bank-stats |
| Progress JSON | Mastery, placement state, ability model, preferred difficulty, subcategory stats, generated ids |

## Verification

Every bank `answer_expr` was checked by differentiating with SymPy and comparing to the integrand at multiple sample points. Generated problems are verified the same way **before** serving. Placement prefers bank problems so diagnostics do not depend on generation quality. Duplicates are suppressed via simplified-integrand keys at build time.

## References (types only; not copied exercises)

OpenStax Calculus Vol. 1; Paul's Online Math Notes (Calc II); MIT OCW 18.01SC techniques unit; Stewart/Thomas-style progressions.

## Language

English throughout (assessment requirement).
