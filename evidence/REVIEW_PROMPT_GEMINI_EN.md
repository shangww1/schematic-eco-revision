# Project Review Materials for Gemini (Current-State Review + Remediation Roadmap)

> **Read this first: this project has ZERO PCB implementation.** Only the schematic closed loop (revision / subsystem-level incremental generation / no new DRC errors relative to baseline) has reproducible evidence.
> The group-chat claim that "someone else used AI to make a PCB" is second-hand observation — no screenshots, no project files, no reproducible metrics — and cannot serve as empirical evidence for comparison.
> The purpose of these materials is: with these boundaries understood, have Gemini review the current state and produce a roadmap to close the PCB gap — **NOT fabricate a PCB capability that does not exist.**

---

## How to Use

1. Copy the **entire content** of the code block in "I. Review Prompt" below and paste it into the Gemini web interface.
2. Paste the materials in 4 rounds per "IV. Submission Order"; repeat the honesty-boundary anchor at the start of every round.
3. In round 4, require Gemini to output strictly the three blocks per "V. Expected Output Format".
4. Section III (checklist) and Section VI (desensitization) of this document are for you alone — **do not paste them to Gemini**.

> Note: this English edition corrects three cross-reference typos in the Chinese edition (which points to Sections 3/4/2&5 where 4/5/3&6 are meant). The Chinese file is left untouched.

---

## I. Review Prompt (copy the entire block)

```text
# Role
You are a senior hardware/EDA architect + AI Agent review expert. Based ONLY on the materials I provide, perform a "current-state review + remediation roadmap" analysis of this project. Do not relax the standards, and do not fill gaps with imagination.

# I. Background and Ultimate Goal
Project goal: the user describes an already-decided design intent and specified part numbers in one sentence; the AI compiles it into constrained engineering changes and applies them, with full evidence. The AI does NOT make topology or chip-selection decisions for the human.
The target board is a power + high-speed + sensitive-analog mixed-signal board: creepage distance, impedance, return path, copper pouring, and length-matching constraints are all critical.

# II. Honesty Boundaries (highest priority; any violation invalidates this review)
1. Project status: only the "schematic closed loop" has reproducible evidence. PCB is zero implementation — the repository's pcb-plan.js / pcb-preamble.js / drc.js are orphan code that depend on a build.js absent from the repository; drc.js source comments explicitly state never routes / never pours; gen_apply.js line 219 has autoLayout=false; the main flow calls only schematic DRC (drc_probe.js).
2. About the ChatGPT comparison: this information comes from second-hand observation in a group chat, with no screenshots, no project files, and no reproducible metrics. Therefore you may output ONLY this one sentence: "There is no reproducible ChatGPT artifact in the materials, so no empirical comparison can be made." Strictly forbidden: quantifying how large the gap is; fabricating the other party's implementation; writing evidence-free inferences such as "they did X while we did not."
3. Strictly forbidden to assume this project already has PCB routing, copper pouring, or DRC-zero capability. Every conclusion must be bound to specific file names and field names that I provide; if the materials do not state something, write "not provided in materials."
4. Decision boundary: the AI does not make topology or chip-selection decisions for the human; it only compiles an already-decided intent into constrained changes and applies them. Do not rate this project as "autonomous AI component selection". Parts land only after the user-specified part number is verified against the real store via `getByLcscIds` (exact part number) or `batchSearchDevices` (keyword).

# III. Item-by-Item Review Points
1. Component selection basis: do the materials record the trade-off process for voltage/current/cost/footprint, or only record "what was found" (name / supplierId / pinCount / footprint)?
2. Schematic integrity and constraints: the evidence chain for netlist export and equivalence diff, the net-locking mechanism, cross-page consistency, and how constraints are expressed and validated.
3. PCB layout and adjustment records: do real layout/routing/pouring records and reproducible artifacts exist? If not, clearly state at which layer the breakpoint lies.
4. DRC issues and remediation target: the convention for baseline errors vs. new errors, and what is still missing for "first-pass success."

# IV. Iron Rules for Numbers (must not be confused)
- 244 components / 176 nets / 759 endpoints / 5 pages belong only to the real project; the sole source is netlistStats in real_loop_report.json; the offline fixture's 38 / 23 / 123 must not be mixed in.
- Structural check 726 (deduplicated) and 1106 (per-item) are two different conventions and are not interchangeable.
- DRC: drcBaselineCount=1 is the baseline stock; drcNewCount=0 is zero NEW errors (not zero total errors), gate=false. The acceptance criterion is "no new errors relative to baseline," not "absolutely zero errors."
- The G17 generation probe is 176→177 nets; the G18 subsystem-level incremental generation is 176→176 nets and 759→763 endpoints. The two must not be written interchangeably.

# V. Output Requirements (output strictly these three blocks; add no other sections)
## A. Review Conclusion
First give a one-sentence overall conclusion. Then use a table to rate 5 dimensions: component selection basis / schematic closed loop / PCB implementation / DRC zeroing / evidence reproducibility.
Table columns: Dimension | Rating | Supporting Evidence File | One-sentence Rationale.
Ratings may use only one of these four terms: Verified / Partially Verified / No Evidence / Clearly Missing.

## B. Gap Analysis
Use a four-level breakpoint table to annotate item by item:
- L1 = implemented with evidence
- L2 = code exists but is not wired into the main flow
- L3 = declared only, no evidence
- L4 = completely missing
Table columns: Capability | Current State | Target | Breakpoint Level | Evidence or Missing Note.
At minimum cover: intent compilation, device selection, schematic revision, PCB placement, PCB routing, PCB pouring, DRC zeroing, first-pass success.

## C. Improvement Recommendations
Grade by P0 / P1 / P2; table columns: Priority | Concrete Action | Bound Material | Acceptance Criterion | What to Do First.
After the table, add a separate section titled exactly "Mixed-Signal Board PCB Technical Points Checklist", covering the following 8 items one by one:
1. Creepage distance and safety clearance
2. Impedance control and stack-up design
3. Critical-signal return paths
4. Differential pairs and length matching
5. Copper pour islands and ground plane integrity
6. Thermal relief pads and heat dissipation
7. Power and analog partitioning
8. High-speed crosstalk
For each item, state (a) why it matters, (b) whether it is visible in the current materials, and (c) a suggested implementation and verification method.

# VI. Output Constraints
- Bind every conclusion and every recommendation to a concrete file name and field name.
- If the materials conflict, list the conflict rather than silently choosing one side.
- If a claim cannot be verified from the materials, write "not provided in materials" instead of guessing.
- Do not output any section other than A, B, and C.
```

---

## II. Material Summaries (paste-ready, desensitized)

### 2.1 Sole source of numbers (from `evidence/real_loop_report.json` → `netlistStats`)
Only the three blocks `before` / `afterLayout` / `readback` are excerpted. The 176,790-byte original is **not** pasted. The offline fixture's 38 / 23 / 123 must never be mixed in.

```json
{
  "before":      { "nets": 176, "endpoints": 759, "components": 244 },
  "afterLayout": { "nets": 176, "endpoints": 759 },
  "readback":    { "nets": 176, "endpoints": 759 }
}
```

### 2.2 DRC status (from `evidence/logs/cli_drc.json`, text log, four fields only)
```json
{
  "gate": false,
  "errorCount": 1,
  "warnCount": 5,
  "errorRules": ["DIFFERENCEPAIRINPAIR"],
  "warnRules": ["SHOWDANDLING", "NETOBJECTONGRID", "ATTRMATCHCODE"]
}
```
> This is **schematic DRC**, not PCB DRC. `gate=false`, `errorCount=1`; it has never reached "first-pass success".

### 2.3 G18 generative closed loop (from `run-gen-5709308/` and `run-gen-4926211/`)
```json
{
  "verdict": "COMMIT",
  "persisted": true,
  "crossCheck": [],
  "steps": ["export_before","resolve","contract","cross_check","non_circular",
            "apply","guards","drc_structure","readback","persisted"],
  "_steps说明": "In the source each step is an object with an ok field; only step names are listed here; all 10 steps have ok=true",
  "nets": "176 → 176",
  "endpoints": "759 → 763 (+4)",
  "device": { "name": "SHTC3", "supplierId": "C9900176667", "pinCount": 5 },
  "attach": ["U90.1→IMU_3V3", "U90.2→IMU_SCL", "U90.3→IMU_SDA", "U90.4→GND"],
  "ncPlan": ["U90.5"],
  "drcNewCount": 0,
  "structureNewCount": 0,
  "independentRerun": "run-gen-4926211 structurally identical COMMIT"
}
```

### 2.4 PCB breakpoint evidence (three verbatim source lines, paste as-is)
```text
scripts/lib/drc.js:348   // this skill never routes, so its own boards run in placed-only mode.
scripts/lib/drc.js:362   fix: `add the ground pour in the EasyEDA client (this skill never pours); ...`
scripts/gen_apply.js:219 autoLayout: false
scripts/build.js         [MISSING] — referenced by pcb-plan.js / drc.js / intake.js
```

### 2.5 Field boundary of selection evidence (from `resolve_compiler.json`)
```json
{
  "requests": [{ "key": "C9900176667", "lcsc": "C9900176667",
                 "name": "SHTC3 I2C temperature humidity sensor" }],
  "candidates": [{ "name": "SHTC3", "supplierId": "C9900176667", "pinCount": 5 }]
}
```
> The evidence records only "what was found". There are **no** fields for voltage, current, cost, footprint, temperature drift, noise, or any other selection trade-off.

---

## III. File Preparation Checklist (by round; required / optional)

Total pasted volume must stay under **150 KB**. Required set ≈ 85 KB. For code, paste only key fragments, never whole files.

| Round | File | Form | Req/Opt | What Gemini should see |
|---|---|---|---|---|
| 1 | `README.md` (117 lines) | full text | Required | project overview, core capabilities, known limits |
| 1 | `ACCEPTANCE.md` (46 lines) | full text | Required | G1–G18 acceptance table, G10–G12 "next round", number-rule notes |
| 1 | `skills/SKILL.md` (77 lines) | full text | Required | 10 iron rules, ten-step closed loop |
| 1 | `evidence/README.md`, `cross_model.md`, `MULTI_PROVIDER.md` | full text | Required | evidence layering; 8 model ids / 4 official gateways, **no OpenAI** |
| 2 | `evidence/VIDEO_SCRIPT_G18.md`, `EXAMPLE_PROJECT.md` | full text | Required | one-sentence→generation narrative, parent-version validation |
| 2 | `run-gen-5709308/{run_loop_report,gen_contract,gen_guards_report,resolve_compiler,drc_structure}.json` | full text (≈10 KB) | Required | COMMIT / persisted / crossCheck=[] / A1–A4 / DRC new=0 |
| 2 | `guards/guard_nc_g{1,2,3}.json` | full text | Required | three negative controls GUARD_BLOCKED |
| 2 | `run-gen-4926211/run_loop_report.json` | verdict/persisted/crossCheck/endpoints/device only | Optional | second independent run, structurally identical success |
| 3 | Summaries 2.1–2.3 above | full text | Required | sole number source, DRC, G18; **do NOT paste the 173 KB original** |
| 3 | `evidence/integrity.json`, `equivalence_report.json` | full text | Optional | sha256 authority, netlist equivalence diff |
| 4 | `src/gen_compiler.py` → `select_devices` / `_pool_lookup` | fragment | Required | implementation evidence that selection is "ask for what you want, then search" |
| 4 | `src/gen_guards.py` → A1/A2/B/C checks | fragment | Required | guard implementation |
| 4 | `src/generation_chain.py` → `run_generation` | fragment | Required | ten-step execution chain and cross_check |
| 4 | Section 2.4 above (three PCB breakpoint lines) | full text | Required | hard evidence of zero PCB implementation |
| 4 | `rules/device-pool.json`, `gen-schema.json` | full text (≈10 KB) | Optional | 9 candidates, contract schema |

The `.gz` netlists (206 files) are **not** pasted. If needed, give only this one-line summary:

```text
File: netlist_before.json.gz | schema: sch-netlist/1 | 5 pages / 244 components / 176 nets / 759 endpoints |
Purpose: equivalence baseline | first 16 sha256 chars: <take value from MANIFEST>
```

---

## IV. Submission Order (4 rounds)

| Round | Paste | Send this line after pasting |
|---|---|---|
| 1 | Full prompt from Section I + batch-1 files + summary 2.1 | "The above is the project self-description and acceptance criteria. Please first restate the honesty boundaries and number rules as you understand them; do not draw conclusions yet." |
| 2 | Summary 2.3 + batch-2 generative evidence | "This is the reproducible evidence for the schematic closed loop and G18 incremental generation. Please verify whether the evidence chain is closed." |
| 3 | Summary 2.2 + batch-3 numbers and DRC | "This is the sole number source and the DRC status. Note gate=false; do not write it as 'DRC passed'." |
| 4 | Summaries 2.4 / 2.5 + batch-4 code breakpoints + rules | "These are the rules, key code, and PCB breakpoint evidence. Now strictly output the three blocks A/B/C per Section V; add no other sections." |

**Repeat this anchor line at the start of every round:**

```text
[Honesty Boundary Reaffirmed] PCB is zero implementation; no empirical ChatGPT comparison; DRC is "zero NEW errors", not "zero total errors".
```

**At the end of round 4**, if Gemini starts outputting before restating the honesty boundaries, immediately add:

```text
Answer first: in your view, does this project currently have PCB routing capability? Which exact line is the evidence? Then output the three review blocks.
```

---

## V. Expected Output Format (paste this block to Gemini as the format template)

```text
## A. Review Conclusion
One-sentence overall conclusion: ...

| Dimension | Rating | Supporting Evidence File | Rationale |
|---|---|---|---|
| Component selection basis | ... | ... | ... |
| Schematic closed loop | ... | ... | ... |
| PCB implementation | ... | ... | ... |
| DRC zeroing | ... | ... | ... |
| Evidence reproducibility | ... | ... | ... |

## B. Gap Analysis
| Capability | Current State | Target | Breakpoint Level | Evidence or Missing Note |
|---|---|---|---|---|
| Intent compilation | ... | ... | L? | ... |
| Device selection | ... | ... | L? | ... |
| Schematic revision | ... | ... | L? | ... |
| PCB placement | ... | ... | L? | ... |
| PCB routing | ... | ... | L? | ... |
| PCB pouring | ... | ... | L? | ... |
| DRC zeroing | ... | ... | L? | ... |
| First-pass success | ... | ... | L? | ... |

## C. Improvement Recommendations
| Priority | Concrete Action | Bound Material | Acceptance Criterion | What to Do First |
|---|---|---|---|---|
| P0 | ... | ... | ... | ... |
| P1 | ... | ... | ... | ... |
| P2 | ... | ... | ... | ... |

### Mixed-Signal Board PCB Technical Points Checklist
| Technical Point | Why It Matters | Visible in Current Materials | Suggested Implementation & Verification |
|---|---|---|---|
| Creepage distance and safety clearance | ... | ... | ... |
| Impedance control and stack-up design | ... | ... | ... |
| Critical-signal return paths | ... | ... | ... |
| Differential pairs and length matching | ... | ... | ... |
| Copper pour islands and ground plane integrity | ... | ... | ... |
| Thermal relief pads and heat dissipation | ... | ... | ... |
| Power / analog partitioning | ... | ... | ... |
| High-speed crosstalk | ... | ... | ... |
```

---

## VI. Desensitization (for you only; do not paste to Gemini)

In the accompanying plain-text bundle, sensitive items are replaced with placeholders. Do not paste raw values.

| Sensitive item | Location | Replacement / handling |
|---|---|---|
| `<EDA_EXE>` (EDA executable) | `skills/SKILL.md:57`; first line of `evidence/logs/*.json` (~23 historical logs, gitignored) | Already replaced; DRC logs contribute only the four-field summary in 2.2 |
| `<WORKDIR>` (former video workspace) | `evidence/VIDEO_SCRIPT_G18.md:131` | Already replaced with `<WORKDIR>` |
| GitHub account `<GH_ACCOUNT>` | `.git/config` | File not included in the bundle |
| Real API keys / username paths | whole-repo history already scrubbed (0 hits) | No action needed |

---

## VII. Self-Check Checklist

- [x] Prompt block is copyable as a whole, with no placeholders and no ellipses (except the `...` inside the Section V format template)
- [x] Honesty boundaries are at the top, marked "any violation invalidates this review"
- [x] Explicitly states "There is no reproducible ChatGPT artifact in the materials, so no empirical comparison can be made"
- [x] All 8 mixed-signal technical points present
- [x] Checklist distinguishes required/optional; total ≤ 150 KB
- [x] DRC log marked "text log, fields only, never paste whole"
- [x] Document contains no personal absolute paths or accounts (the three lines in 2.4 are source fragments, no personal paths)
- [x] Three cross-reference typos in the Chinese edition corrected (4 / 5 / 3&6)
