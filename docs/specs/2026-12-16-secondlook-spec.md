# SecondLook
## Functional and technical specification for an engine that rediscovers overlooked research

**Version 1.0 · 16 December 2026 · Proposed internal pilot for Aiger Research**

**Decision to support** — Which unresolved scientific claim deserves the next week of engineering time, and what is the cheapest credible experiment that could settle it?

**Pilot scope** — Screen a target of 1,000 rejected ICLR submissions across subject areas. Produce up to ten evidence-backed proposals. Attempt three controlled investigations, prioritizing agent memory, multi-agent coordination and context compression. Aim for one independently reproduced finding. A well-supported negative result qualifies. Novelty requires separate review.

**Status** — This is a build specification. No dataset has been ingested, experiment run, model selected or budget committed. Numerical thresholds, weights, staffing and costs below are design defaults for calibration. Published observations have numbered references in section 20.

### How to use this specification

- Research lead — Start with sections 1–4, 8–12 and the worked example in section 17.
- Engineering — Implement the first vertical slice in section 18 against the contracts in sections 5–7 and 13–16. Use section 19 for release tests.
- Independent evaluator — Freeze the study in section 12 before viewing any held-out outcomes.
- Product owner — Review the spending and continuation decisions in sections 16 and 18. A working platform and a successful scientific result are separate decisions.

## 1. Product thesis and boundaries

A conference rejection records a decision on one version of a submission. A useful scientific claim can survive that decision. Conversely, acceptance of a revised paper does not validate every original claim. SecondLook follows each claim from its first evidence through criticism, later work, a proposed test and an independent verdict.

The system must answer five questions for every recommendation.

1. What exactly did the authors report, under which conditions, and with what uncertainty?
2. What objection remains after the rebuttal, subsequent revisions and work by other groups?
3. What changed that makes a new test worthwhile? Identify the enabling technique, dataset, theory, cost reduction or contradictory observation.
4. Which alternative explanation could make the apparent opportunity disappear?
5. Which experiment can discriminate between explanations within a stated budget, and what result would end the investigation?

### 1.1 Evidence behind the design

ICLR reports 8,408 peer-reviewed rejections for 2026, separately from withdrawn and desk-rejected submissions [1]. The proposed seed collection reports 1,000 rejected ICLR submissions from 2018–2026, 3,740 official reviews and a matched repository per submission [2]. Its code requirement selects for accessible implementations. Conclusions about this sample must stay scoped to that population.

AppliedScientist reports addressing 128 of 150 execution weaknesses and two of 18 idea weaknesses across 30 papers, including five borderline acceptances [3]. These are the authors’ assessments of revision outcomes. They motivate testing whether searching across papers yields useful new experiments. They give no expected success rate for SecondLook. Lacuna already maps directions and proposals [4]. A new product should earn its place by producing inspectable experimental decisions and reproducible results.

### 1.2 Release scope

| Capability | Pilot requirement | Deferred until evidence warrants it |
|---|---|---|
| Corpus | One pinned seed collection, public source reconciliation, later-work search and manual case import | Continuous multi-venue monitoring, patents and theses |
| Discovery | Claim extraction, criticism resolution, mechanism matching, ranked proposals and explicit abstention | Unbounded autonomous agenda setting |
| Execution | Reviewed experiment templates, synthetic or approved open data, bounded local or cloud jobs | Autonomous arbitrary repository execution and foundation-model pretraining |
| Evaluation | Historical benchmark, prospective registry, independent reruns, negative findings | General claims about all scientific disciplines |
| Product | Internal workspace, API, exportable dossiers and run bundles | External SaaS, licensing deals and automated publication |

Exclude private review material, attempts to identify anonymous reviewers, rankings of people, automated outreach, manuscript submission and claims of patent clearance. Limit the pilot to low-risk computational ML tasks. Route out-of-scope material to exclusion with a reason. The system must never require running an uploaded research repository to classify its paper.

## 2. Roles and decision rights

| Role | May do | Must not do |
|---|---|---|
| Research director | Set topic, utility threshold, cohort, experiment ceiling and final disposition | Change a frozen experiment in place |
| Curator | Resolve identifiers, evidence spans, licences, dates, paper families and metadata conflicts | Convert an inferred criticism into an official rationale |
| Scientist | Propose mechanisms, alternatives, metrics and experiment plans | See sealed outcome labels while generating historical predictions |
| Research engineer | Implement approved plans, maintain fixtures and investigate failed jobs | Modify the held-out split after seeing results |
| Independent evaluator | Adjudicate masked proposals, retrieve later evidence, repeat experiments, record conflicts | Certify their own implementation as an independent replication |
| Operator | Manage infrastructure, service limits, storage and recovery | Override scientific decisions by editing database rows |
| Reader | View authorized evidence, findings and exports | Launch jobs or disclose restricted material |

One person may perform multiple pilot roles. Separate the implementing investigator from the replication signatory for each finding. If an independent evaluator is unavailable, label the result awaiting replication. Model-generated reviews are advisory.

### 2.1 Three modes with different evidence rules

| Mode | Evidence visible to discovery | Output |
|---|---|---|
| Historical replay | A frozen corpus available on or before cutoff T, with later metadata removed | Locked prediction for retrospective scoring |
| Live discovery | All permitted evidence up to the recorded search date | Current opportunity or documented reason to close it |
| Prospective evaluation | Live evidence frozen at registration, future findings isolated until scheduled review | Timestamped prediction and later independent verdict |

Every query, embedding index, graph traversal, cache and export inherits the project, mode, snapshot, cutoff and rights policy. A missing time in replay means unavailable. Model knowledge can still leak later discoveries. Section 12 governs the interpretation.

## 3. End-to-end user journey

1. A director creates a programme, chooses a mode, specifies domains, time horizon, excluded subjects, model permissions and spend limits. The system previews sample size, missing evidence and estimated cost.
2. A curator imports a manifest, reviews duplicates, checks decisions and resolves licences. A coverage report explains every exclusion and shows counts by year and domain.
3. The pipeline extracts version-specific claims, reviewer criticisms, author replies and empirical results. The curator sees each item beside its evidence and can split or correct it without destroying the original.
4. The engine searches for later versions and independent work, separately assessing each objection. In replay this search is bounded by T. Post-cutoff research is reserved for evaluation.
5. A scientist opens a shortlist, inspects why each claim ranked highly, challenges proposed analogies and selects a discriminating experiment. Rejected suggestions remain searchable with disposition reasons.
6. The director approves an immutable protocol and maximum spend. The engineer runs smoke tests, then the registered comparison. The evaluator reviews masked outputs and repeats promising or decision-critical negative results independently.
7. A finding links every conclusion to source spans, experiment configuration and measured outputs. A later correction or new publication reopens only dependent conclusions and queues review.
8. A weekly brief shows new opportunities, opportunities closed by other researchers, failed experiments, remaining budget and decisions needed. It stays in the workspace.

### 3.1 State and transition rules

| Object | Normal progression | Alternate and terminal states |
|---|---|---|
| Source version | Registered → verified → parsed → indexed | Metadata only, inaccessible, quarantined, superseded, removed |
| Objection | Extracted → checked → unresolved → adjudicated | Partly addressed, addressed, disputed, unassessable |
| Hypothesis | Draft → screened → shortlisted → protocol ready → registered | Duplicate, already addressed, infeasible, unsupported, deferred |
| Run | Requested → reserved → queued → running → measured → reviewed | Cancelled, failed infrastructure, failed implementation, invalid protocol, capped |
| Finding | Provisional → independently checked → signed → archived | Contradicted, inconclusive, reopened, retracted |

Transitions require actor, timestamp, previous revision, new revision, reason and related evidence IDs. A change after registration creates a new protocol linked to its predecessor. Reopening leaves the signed historical record visible with a warning.

## 4. Corpus acquisition and source policy

### 4.1 Source contracts

| ID | Adapter | Required behavior |
|---|---|---|
| IN-01 | Hugging Face seed [2] | Pin dataset revision. Read manifest first, compare unique forum IDs and counts, ingest permitted JSONL review records. Verify supplied file hashes before parsing PDFs. Defer code downloads until selection. |
| IN-02 | OpenReview [5–7] | Resolve venue ID and detect API generation per venue. Normalize v1 plain fields and v2 wrapped values. Capture forum, note, parent, invitation, public revision and publication times. Follow nested public replies to recover rebuttals. Preserve the original venue decision string. |
| IN-03 | arXiv [8] | Preserve base identifier and version suffix. Resolve each eligible revision separately. Store public availability and version-specific URL. Never silently substitute the newest PDF for an old version. |
| IN-04 | OpenAlex [9] | Look up DOI, title variants, author overlap and references. Record retrieval date and query. Use citation links for candidate discovery only. Present-day counts are excluded from historical ranking. |
| IN-05 | Code and data | Record upstream URL, claimed association, commit, release date, licence, dependency lock, model and dataset versions. Require evidence that the code implements the selected variant. A repository match alone is insufficient. |
| IN-06 | Manual import | Accept DOI, URL or supplied PDF plus attribution, source, availability date and permitted uses. Mark unverified records and isolate them from benchmark snapshots. |

Adapters implement discover, fetch_metadata, fetch_version, list_replies when supported, normalize and checkpoint. Persist cursor, upstream revision, retrieval timestamp, payload digest, rights status and adapter version. Observe source limits and retry instructions. Retry transient failures up to three times with backoff. Stop on permission denial. Report missing data and resume from the last committed cursor.

### 4.2 Cohort rules

- Preserve separate outcome categories for peer-reviewed rejection, desk rejection, withdrawal, acceptance and unknown. Never infer rejection from an absent acceptance record. Keep dataset-reported labels separate from venue-verified labels.
- Include only verified peer-reviewed rejections in the primary rejection cohort. Unmatched records remain in the coverage report. Sample a supplementary comparison group of accepted papers matched by year and topic when permissions permit.
- Track every denominator from imported records to distinct works, eligible versions, extractable claims, verified criticisms, viable hypotheses and runnable experiments. Verify that mutually exclusive primary dispositions sum to intake.
- Avoid selecting by later citations, repository popularity or successful reproduction. Document selection from code availability and English-language coverage. Use an additional sample without code to estimate selection effects before generalizing.
- Historical eligibility depends on when a record was publicly available. A current repository archive can reveal future results even if it implements an old paper. Use dated snapshots or omit it.

### 4.3 Permissions and attribution

Maintain per-artefact decisions for metadata indexing, local storage, model processing, external model transfer, execution, excerpting and redistribution. Each decision is allowed, denied or unknown with basis, checked date and responsible role. Unknown blocks the affected use. Continue permitted work on other artefacts.

OpenReview distinguishes articles, comments, metadata and readability [7]. The seed collection has mixed upstream terms [2]. A dataset licence cannot stand in for individual code, data, model and paper terms. Keep reviewer identities pseudonymous. Exports credit original ideas, link the exact version, name any changes and include only permitted material. Record permissions for commercial reuse separately.

On correction or removal, withdraw affected content from active views and caches, restrict dependent exports, recompute impacted indexes and retain only permitted audit metadata. Do not reconstruct withdrawn identities from alternative sources.

## 5. Claim extraction and rejection analysis

### 5.1 Extraction pipeline

1. Preserve original bytes when allowed. Parse title, headings, body, equations, references, tables, figures and appendices into a versioned representation. Record PDF page, bounding box when available, paragraph offsets and text digest.
2. Separate reported observations from conjectures, mathematical statements, assumptions and proposed methods. Split multi-part claims if their truth can vary independently. Preserve qualifiers, units, sample size, uncertainty, comparator and evaluation scope.
3. Extract one criticism per issue from each public review, decision and meta-review. Record its speaker category and target. Link author answers, later measurements and corrections. A rebuttal is evidence of a response and may leave the objection unresolved.
4. Require a second pass to verify numerical values against tables and distinguish percentage points from relative percentages. Mark unreadable math, ambiguous columns and conflicting numbers for inspection. Never infer missing values as zero.
5. Create evidence-backed relations. A curator may merge aliases, split claims or reject a proposed link. All downstream scores carry the extraction version and become stale on correction.

### 5.2 Objection taxonomy

| Code | Issue | Evidence required to close it |
|---|---|---|
| BASE | Weak or missing comparator | Fair reproduction under matched resources and tuning |
| ABL | Component attribution unclear | Controlled removal, substitution or sensitivity test |
| STAT | Uncertainty or confounding | Correct sampling unit, repeated trials, uncertainty and leakage audit |
| SCALE | Insufficient scale or compute | Measurement across declared regimes and resource curve |
| GEN | Limited external validity | Independent domain, dataset or architecture |
| THEORY | Missing or suspect derivation | Checked assumptions, proof review or explicit counterexample |
| COST | Excessive cost or latency | Comparable quality–cost curve under current conditions |
| NOV | Prior work or limited contribution | Closest prior method and a precise, testable difference |
| COMM | Presentation or ambiguity | Traceable clarification and operational definitions |
| DATA | Data or benchmark quality | Dataset audit and clean evaluation |
| INTEGRITY | Serious unresolved reliability concern | Human adjudication before reuse |
| OTHER | Unclassified criticism | Free-text description and curator review |

Allow multiple issues per claim. Record severity, agreement, confidence and evidence separately. A reviewer's assessment, the official reason for rejection and the engine's inference are different fields. Conflicting expert views remain visible. No agent can mark a criticism resolved solely because the revised abstract claims an improvement.


## 6. Scientific memory and lineage

### 6.1 Logical data model

Use stable UUIDs internally and preserve external identifiers separately. All mutable records carry project ID, revision, creation and update times, actor and provenance. Store UTC timestamps. Distinguish effective time, first public availability and ingestion time. Keep content-addressed artefacts outside relational rows.

| Record | Minimum fields and constraints |
|---|---|
| Work | canonical ID, aliases, topic, public attribution, family ID, merge status |
| Version | work ID, source, external ID, revision, public time, digest, rights ID, superseded version. Unique source + external ID + revision |
| Submission | version ID, venue, year, forum, original and normalized decision, decision note and availability |
| EvidenceSpan | version ID, locator, page, offsets, digest, extractor and confidence. Locator must resolve against exact bytes or retained permitted text |
| Claim | version ID, type, population, intervention, comparator, outcome, conditions, uncertainty, evidence IDs |
| Mechanism | operation, inputs, outputs, assumptions, resource requirements, failure modes and units |
| Criticism | source note, speaker type, claim IDs, taxonomy, severity, response IDs, current status and evidence |
| Relation | subject, predicate, object, scope, direction, supporting and opposing spans, validity times, verifier, status |
| Snapshot | mode, permitted record IDs and hashes, cutoff, policy version, index version, manifest digest |
| Candidate | snapshot, source claims, objection IDs, proposed change, counterargument, nearest work, score factors, status |
| SearchLog | query, source, filters, time, ranked hits, inspected items, exclusions, reviewer |
| Protocol | hypothesis, version, primary endpoint, controls, split digest, seeds, analysis plan, cost cap, approval digest |
| Run | protocol, implementation digest, environment, input hashes, hardware, seed, status, resource use, outputs |
| Finding | run IDs, effect, interval, exclusions, competing explanations, independence level, verdict and signatories |
| LedgerEntry | project, reservation, currency, resource, quantity, rate version, actual cost, event key |
| AuditEvent | entity, prior revision, operation, actor, reason, timestamp, correlation ID |

### 6.2 Version matching

Use exact version identifiers for identity. A shared arXiv base ID establishes a version family. DOI, explicit author links and venue references provide strong linkage across outlets. For the remaining records retrieve candidates by title, abstract, author overlap, method, dataset and shared code. Generate match explanations. Require a curator to confirm ambiguous cross-source matches. Same title alone cannot trigger a merge.

Keep version lineage separate from scientific equivalence. For each related version, classify each claim as retained, narrowed, extended, corrected, contradicted, absent or uncertain. A claim dropped from a revision can remain open. Store a field-level difference and supporting spans. Allow reversible family merges with split-history logging.

### 6.3 Graph semantics

Use directed relations such as PROPOSES, DEPENDS_ON, CHALLENGES, ANSWERS, ADDRESSES, ENABLES, CONTRADICTS, REPLICATES, DERIVED_FROM and SUPERSEDES. A citation is initially CITES only. Promotion to a stronger relation requires evidence. Distinguish independent support from repeated accounts of the same experiment by recording the original dataset, implementation and run family.

For each reopened claim, traverse reverse dependencies with a visited set. Mark affected candidates and findings pending review. Re-evaluate alternative support before withdrawing a conclusion. A corrected table should not invalidate an unrelated theorem in the same paper. Index unresolved objections by required evidence, enabling capability, resource constraint and domain.

## 7. Discovery algorithms

### 7.1 Seven search strategies

| Strategy | Trigger and matching logic | Required check before shortlisting |
|---|---|---|
| Changed feasibility | Match a binding resource constraint to a later cost, capacity or efficiency development | Reprice the original workload at equivalent quality. Identify remaining bottlenecks |
| Complementary weaknesses | Match A's missing capability to B's measured output and check B's own limits | Verify interfaces, assumptions, overhead and A-only, B-only and combined controls |
| Domain transfer | Search by operation and constraints after removing field-specific words | Specify what maps, what breaks and an existing target-domain baseline |
| Scale dependence | Identify an effect supported at a narrow scale | Define a minimum three-point scaling sweep or justify a cheaper falsification |
| Theoretical bridge | Match a proof gap to a theorem with compatible assumptions | Map each assumption explicitly and seek a counterexample. Require expert proof review |
| Unexpected negative result | Locate consistent reversals or anomalous ablations | Check variance, selection and reporting artefacts before interpreting a pattern |
| Disagreement across studies | Match claims with compatible endpoints and opposing effects | Normalize units and isolate a moderator. Do not pool incompatible tasks |

### 7.2 Candidate generation

For each verified open objection, construct a statement of the capability needed, operating regime and disqualifying conditions. Search the permitted snapshot using lexical search, embeddings and bounded graph traversal. Default retrieval is 20 hits per channel, merged by reciprocal rank with constant 60. Keep a trace of all ranks and deduplicate by mechanism family. Reserve up to five places for cross-domain hits among up to 25 candidates. These are starting settings to tune on development data.

Screen hard incompatibilities before LLM synthesis. A streaming method requiring future observations cannot directly solve an online task. A speedup measured only on specialized hardware cannot satisfy a CPU-only budget without new evidence. Record these failures to prevent repeated suggestions.

For each surviving combination generate one intervention, a plausible alternative explanation, a measurable prediction, a failure condition and a minimal experiment. Ask a separate criticism pass to produce the strongest reason to reject it. Deduplicate by claim, intervention, regime and endpoint. Retain independent evidence from equivalent proposals.

### 7.3 Novelty review

1. Search exact titles, previous names, author releases and repositories. Follow forward and backward citations within the permitted time window.
2. Search for the mechanism using synonyms, a field-independent formulation and the proposed combination. Inspect at least the five closest distinct works if available. Log missing sources and dates.
3. Build a comparison matrix covering mechanism, assumptions, task, metric, comparison and unresolved difference. A single equivalent prior experiment can close a proposal.
4. Label each proposal already addressed, replication, extension, plausible new combination or unresolved. Never certify novelty from search absence. If coverage is inadequate, assign a review task.
5. Recheck immediately before an expensive run and again before external release. Preserve any registered prediction unchanged.

### 7.4 Priority score

First apply eligibility gates. Require traceable claims, a remaining objection, a feasible measurement, applicable permissions, allowed scope and a cost estimate. Suppress equivalent prior work from the discovery queue. Route deliberate replications to a separate list. Keep missing evidence in triage.

Rate each factor from 0 to 4 with a written reason. Zero means evidence against, two means mixed or partial, four means strong direct evidence. Unknown stays null and requires adjudication. Compute the score as the sum of weight × rating / 4. Round only for display.

| Factor | Weight | Evidence for a four |
|---|---:|---|
| Importance of the unresolved question | 20 | A decision changes for a specified class of tasks |
| Quality of original evidence | 15 | Traceable measurement with a credible control |
| Strength of enabling change | 15 | Demonstrated under compatible assumptions |
| Distinct contribution | 15 | Specific gap survives close prior-work comparison |
| Discriminating power | 15 | Opposing explanations imply different measurable outcomes |
| Feasibility | 10 | Data, compute and baseline already accessible |
| Reproducibility | 10 | Independent implementation and evaluation path defined |

Default bands are 75–100 for panel review, 55–under 75 for more evidence and below 55 for archive. A score cannot approve spending. Display uncertainty and the range produced by moving disputed factors one level. Break ties by lower cost, then stable candidate ID. Take at most two proposals from one mechanism family in the first ten and log the unconstrained list as well. Keep Aiger commercial relevance as a separate filter outside the scientific benchmark.

**Worked calculation.** Ratings of 4, 3, 3, 2, 4, 3 and 3 yield 80.0. If the novelty assessment falls from 2 to 0 because an equivalent experiment is found, the prior-work gate closes the discovery candidate regardless of the remaining score.

## 8. Long-context research workspace

Treat a four-million-token window as a testable capability. Every core workflow must also operate through smaller calls. A provider's advertised context, usable input, maximum output and actual tokenizer must be registered separately.

| Content | Planning calculation | Tokens |
|---|---:|---:|
| Claim and mechanism summaries | 1,000 × 800 | 800,000 |
| Criticisms and replies | 1,000 × 600 | 600,000 |
| Related-work summaries | 1,000 × 500 | 500,000 |
| Selected full text | 50 × 12,000 | 600,000 |
| Theory and assumptions | Budget | 250,000 |
| Experimental outcomes available at cutoff | Budget | 250,000 |
| Implementation descriptions | Budget | 200,000 |
| System, schema, tools and instructions | Budget | 50,000 |
| Margin for token variance, interaction and output | Reserve | 750,000 |
| **Total** | | **4,000,000** |

The allocation is illustrative. The seed spans subjects, so a single topic may have far fewer than 1,000 eligible records. Do not pad sparse topics. A compressed review summary is distinct from the original review.

### 8.1 Packing and verification

- Tokenize the final serialized request, including delimiters, IDs and tool schemas. Enforce both provider limits and approved spend. Keep a manifest of included and omitted claims, ordering, token count, model and prompt version.
- Keep claims adjacent to their objections and counterevidence. Prefer complete evidence groups over arbitrary truncation. Pack mandatory sources first and fill remaining space by relevance and underrepresented groups.
- When the request exceeds limits, partition by mechanisms and overlapping bridge claims. Generate local proposals, merge by stable IDs, then verify finalists against full original passages. Record this run as partitioned.
- Return compact structured proposals with IDs. Resolve every ID against the actual input. Reject fabricated references, wrong-version citations and measurements with no evidence.
- On a fixed subset compare three document orders plus a smaller retrieval run. Measure shortlist stability, supported claims, relevant evidence recovered, latency and cost. Long-context aggregation is a separate evaluation problem [10].
- If no eligible provider can serve 4M, report the largest measured request and mark the 4M arm untested. Never relabel a collection of shorter calls as a single long-context result.

## 9. Model tasks and output contracts

Implement roles as versioned task definitions with tools, input views and output validators. A single service can run them sequentially. Use separate model calls and fresh context for criticism. Different prompts on one backbone do not constitute independent scientific replication.

| Task | Input → output | Rejection rule |
|---|---|---|
| Librarian | Permitted artefacts → normalized versions and evidence spans | Missing locator or corrupted bytes |
| Historian | Version candidates → family links and claim changes | Ambiguous identity without review |
| Reviewer | Decision, reviews, replies → criticism matrix | Unsupported rationale or speaker confusion |
| Mechanism analyst | Claim and formula → assumptions and capabilities | Missing scope or unverified equation |
| Cross-domain scientist | Open problem and related mechanisms → proposed test | Analogy with no operational mapping |
| Skeptic | Masked proposal and prior work → falsifiers and alternatives | Praise or dismissal without evidence |
| Novelty investigator | Search log and comparisons → closest prior work and remaining difference | No search date or comparison |
| Experimental scientist | Hypothesis → registered-plan draft | No primary endpoint or stopping rule |
| Engineer | Approved plan → implementation and measured artefacts | Configuration diverges from approved digest |
| Evaluator | Masked outputs → reproducibility report | Shared outputs presented as a fresh run |

### 9.1 Example candidate payload

Synthetic fixture. IDs refer to test records. All hard claims must resolve to spans in the same snapshot. Model hypotheses are explicitly labeled.

```json
{
  "schema_version": "1.0",
  "candidate_id": "candidate-017",
  "snapshot_id": "live-fixture-01",
  "strategy": "complementary_weaknesses",
  "claims": ["claim-21", "claim-49"],
  "objections": ["crit-07"],
  "evidence_ids": ["span-8", "span-11"],
  "prediction": "Preserving source identity reduces stale decisions after an update.",
  "alternative": "The improvement follows solely from presenting fewer tokens.",
  "control": "Length-matched summaries without source identity",
  "primary_metric": "stale_decision_rate",
  "minimum_effect_absolute": 0.05,
  "novelty": "unresolved",
  "nearest_work_ids": ["work-33"],
  "next_step": "Compare against the existing dependency-aware baseline",
  "status": "screened"
}
```

Task prompts must ask for structured evidence, assumptions, uncertainties and a concise decision rationale. Never request invented supporting passages. Validate schemas, enums, references, ranges, tenant boundaries and units. Permit one repair attempt with validation errors, then send to manual review. Only deterministic services may approve state transitions, persist scores or debit budgets.

### 9.2 Model qualification and registration

Register every model revision before use: provider, model ID and revision, advertised context, measured usable input, maximum output, tokenizer, release date, known or unknown training cutoff, price version and approval date. Qualification runs on the development audit set against schema validity, evidence resolution and the extraction gates in section 19. A model change is a new registration: cached outputs keyed to the old revision become stale, and downstream scores carry the new registration ID. A model with an unknown cutoff is barred from historical replay unless masked-title and masked-name reruns pass AT-06 and AT-17. The research director approves each registration and the named model policy, such as approved-replay-v1, that discovery runs reference.


## 10. Experiment registration and execution

### 10.1 Required protocol

A proposal becomes runnable when the director signs a hash of the following contents.

| Group | Required fields |
|---|---|
| Question | Claim IDs, current evidence, precise hypothesis, competing explanation, relevant population, directional prediction |
| Design | Intervention, strongest relevant baseline, simple control, null control, ablations, assignment and unit of analysis |
| Data | Artefact digests, permitted uses, inclusion and exclusion rules, split method, leakage tests, hidden test custodian |
| Measurement | One primary endpoint, units, denominator, smallest useful effect, secondary outcomes, trade-offs and safety limits |
| Statistics | Power or precision rationale, seeds, independent units, confidence procedure, missingness, multiple testing and stopping policy |
| Resources | Implementation and image digests, hardware, model revision, decoding settings, time, dollars, storage and retry ceiling |
| Reproduction | Fresh environment instructions, allowable numerical tolerance, independent reviewer, minimum rerun scope |
| Ownership | Responsible investigator, director, evaluator, decision date, conflict disclosures and approval digest |

A change to the hypothesis, metric, test set, exclusions or analysis after results are observed creates a new exploratory protocol. Preserve and report the original result.

### 10.2 Execution sequence

1. Validate rights and approved dependencies. Inspect selected repository material manually before use. Prefer minimal reviewed reimplementations. Resolve dependencies in a separate build step, freeze a manifest and isolate the compute job from the control plane.
2. Perform a low-cost fixture run with known outputs. Include a deliberately ineffective intervention and a positive control. Stop if the measurement pipeline cannot distinguish them.
3. Check baseline fidelity against a registered tolerance on development data. A baseline miss opens an investigation. Record hardware, data and version differences. Avoid attributing a broken reproduction to the original researchers.
4. Run a bounded pilot on development cases for variance, runtime and sample-size estimates. Freeze final values before releasing held-out inputs.
5. Randomize execution order within matched cases. Apply identical tuning and resource ceilings. Save per-case outputs, failures, latencies, tokens, seeds and costs. Record every planned arm, including unsuccessful ones.
6. Compute registered statistics using a deterministic analysis script. Inspect failures under the prespecified missing-data policy. Report secondary analyses separately.
7. Repeat the key comparison in a clean environment. Have another investigator independently implement or verify the critical calculation. Record disagreement and stop promotion when the sign changes or the registered tolerance fails.

### 10.3 Evidence levels and verdicts

| Level | Evidence | Permitted description |
|---|---|---|
| E0 | Extracted source statement | Reported by original authors |
| E1 | Verified supporting span and scope | Source checked |
| E2 | Controlled local run | Observed in this environment |
| E3 | Clean rerun with identical implementation | Computationally reproduced |
| E4 | Independent investigator, independently implemented critical path or separate controlled test | Independently replicated within specified scope |

Set the effect sign so positive means improvement. For a minimum useful effect δ, classify a valid experiment as useful benefit when the lower bound of the registered interval exceeds δ and guardrails pass. If the upper bound is below δ, rule out the target benefit for that setting. Mark harm separately when the entire interval is below zero. Otherwise report inconclusive. Claim equivalence only under a prespecified equivalence design. A missing baseline, invalid measurement or exhausted budget yields no scientific verdict.

### 10.4 Result bundle

Export a machine-readable manifest, protocol hash, environment lock, approved source references, dataset acquisition instructions, split hashes, per-arm counts, measurement script, error log, cost ledger, confidence intervals, result summary and independent review. Include raw inputs only where permitted. Make rerun commands relative to the bundle root. Flag dependencies that a recipient must obtain separately.

## 11. Learning from outcomes

Store every verified change as a new observation with regime, uncertainty and evidence level. A finding in a single model and task must retain both conditions when retrieved. Invalidate cached recommendations if source rights, claim validity, measured costs or baseline availability change.

Capture curator corrections, recurring false matches, missed prior work and experiments rejected for cost. Use these to revise prompts, retrieval settings and ranking weights on a development split. Compare old and new versions on a locked regression set. Release only after review and retain rollback. No autonomous weight training, silent benchmark relabeling or promotion of a model's own conjecture into a verified claim.

A negative finding records which combination failed, the tested regime, effect interval, suspected confounders and conditions that could justify revisiting it. Suppress identical reruns until a qualifying change occurs, except for planned replication.

## 12. Proving the engine adds value

### 12.1 Three separate questions

| Question | Unit and primary measure | Interpretation |
|---|---|---|
| Can it extract reliable evidence? | Human-audited claim, objection and version links | Determines readiness to recommend |
| Can it allocate investigation time better? | Share of top-ranked claims receiving independent later support within a fixed window | Retrospective prioritization, subject to contamination |
| Does it generate useful new tests? | Blind expert assessment followed by prospectively registered experiments | Direct evidence of research utility |

### 12.2 Historical design

Use a fixed development cohort of 2018–2019 rejections and a held-out cohort of 2021–2022 rejections. The seed card lists 86 and 275 records respectively before exclusions [2]. Re-derive these counts from the pinned manifest and the venue decision records before freezing the split; an unexplained mismatch blocks the benchmark lock. Use 31 December 2019 for development and 31 December 2022 for the final historical snapshot, with evidence available through those dates only. Score each against the following 36 months. Development labels close on 31 December 2022. Reserve the 104 submissions from 2020 for extraction calibration only. Remaining seed records from 2023 onward have no outcome window inside the historical design: assign them to live discovery or prospective registration, never to the historical benchmark. The final primary outcome period is 1 January 2023 through 31 December 2025. Reserve 2026 for exploratory follow-up. Exclude records whose public decisions fall outside their assigned snapshot. Place all members of a work family in one partition. If already resolved by T, exclude the claim from the open-question cohort.

An evaluator with a separate outcome store prepares labels. Reconstruct dated source content, including review revisions and code. Drop future titles, revised abstracts, latest citation counts, popularity, post-cutoff graph edges and future summary content. Freeze admissible evidence before building indexes. Disallow live search from prediction jobs. Log model release, known training cutoff and relevant overlap. Repeat on masked titles, names and venues. Request only source-supported predictions. Report historical results as potentially contaminated if later training data cannot be ruled out. Even cohort selection may leak future code availability.

### 12.3 Fair comparison

Freeze one eligible claim per work family for the primary ranking benchmark using a predefined rule independent of later success. Select the main empirical claim linked to an unresolved material objection. Resolve ties by source order. Keep other claims for exploratory studies. Provide the same claim descriptions to all applicable arms.

| Arm | Method |
|---|---|
| A | Rank by original mean reviewer score normalized within venue-year and rating scale. Use a declared missing-score fallback and report complete-case sensitivity |
| B | Evaluate each submission independently using its available reviews and replies |
| C | Use lexical and embedding retrieval over the same permitted historical evidence |
| D | Use a single measured long-context request per defined cohort when feasible |
| E | Use explicit claim relations, objection matching, cross-domain search and criticism |

Include a seeded random ranking as a sanity check. Keep model version, evaluation labels, task instructions, output format and maximum proposals fixed where applicable. Report both quality at matched spend and actual costs at native settings. Never compare different cohort coverage silently. Run E without reviews, without lineage and without cross-paper matches on development data to estimate component value.

### 12.4 Outcome labeling and statistics

- A positive label requires a later, independent experiment directly testing the same mechanism and endpoint under compatible conditions with supporting evidence. Record authorship overlap, shared code and dataset dependence. A later publication by the original authors is a distinct secondary outcome.
- Other labels are independent contradiction, mixed, related only, no located evidence or insufficient coverage. No located evidence cannot establish that a claim is false. Keep exact source locations for each verdict.
- Two assessors independently label the union of top-10 results across arms plus a seeded random sample of at least 30 remaining families when available. Mask system and rank. Resolve disagreement with a third reviewer or leave unknown. Report raw agreement and Cohen's kappa when estimable.
- Primary metric is confirmed independent support among the first ten slots divided by ten, with abstentions, unknowns and coverage disclosed. Also report support among adjudicable items and sensitivity bounds that treat unresolved labels optimistically and conservatively. For fewer than ten eligible cases report a descriptive pilot only.
- Report overlap, unique useful leads, time per verified proposal, cost per supported lead and uncertainty. For fully labeled cohorts bootstrap paired work families with a fixed seed and rerank each replicate. For partial labeling use descriptive top-list results and resolve remaining labels before claiming full-cohort ranking lift. Do not count repeated seeds as independent studies.
- Preregister E versus C as the primary comparison. Report D versus C as the context-window question. Other contrasts are exploratory. Report the small-sample limitations of ten slots. No superiority claim from one favorable shortlist.

### 12.5 Prospective track

Register ten or fewer live opportunities before running the selected tests. Store the prediction, nearest known work, evidence snapshot, reviewer scores and protocol hash. Review at 90, 180 and 365 days for independent developments. Score novelty separately from reproducibility. Ask blinded experts to rate specificity, falsifiability, prior-work coverage and expected information gained per engineer-day on 0–4 scales. Compare against retrieval-only proposals generated under the same cap. Track unselected proposals to estimate selection bias.

## 13. Researcher experience

| Screen | Required interactions and acceptance behavior |
|---|---|
| Programme setup | Choose live, replay or prospective mode. Preview exclusions, evidence dates, model limits and projected cost. Changing cutoff creates a new snapshot |
| Corpus health | Filter by year, venue, rights, parse quality and domain. Reconcile every row. Open failed imports and retry only permitted work |
| Paper and claim viewer | Side-by-side source and extraction, page jumps, review threads, official rationale, reply and revision differences. Support correction and undo by new revision |
| Discovery explorer | Search by unresolved limitation, enabling technology or mechanism. Show supporting and opposing evidence, rank breakdown, alternatives and reason for abstention |
| Comparison desk | Inspect nearest work, overlapping claims, unresolved difference and required controls. Route to replication, close or draft a test |
| Experiment designer | Validate protocol completeness, show cost range, lock split and submit approval. Display any deviation from registered plan |
| Run monitor | Show reserved and spent amounts, progress, errors and stop control. Stopping preserves partial evidence and labels it incomplete |
| Findings register | Filter by verdict, evidence level and scope. Show lineage, corrections, confidence intervals and reproducibility bundle |
| Evaluation console | Separate masked judging, sealed outcomes and post-lock arm comparison. Do not reveal method names in reviewer exports |

Every recommendation opens to a one-page decision brief with the question, strongest objection, changed condition, nearest prior work, proposed experiment, disproof criterion, estimated hours, spend ceiling, confidence limits and source links. Empty states must distinguish no relevant evidence, no access, unfinished search and no viable proposal.

## 14. Reference architecture

Start with a modular application, a durable job queue and isolated execution workers. Avoid operating a separate graph database before measuring query pressure.

| Component | Suggested implementation | Responsibility |
|---|---|---|
| Web client | React and TypeScript | Evidence review, study setup and monitoring |
| Application | Python, FastAPI and Pydantic | Validated contracts, permissions, state transitions and exports |
| Storage | PostgreSQL, full-text search and pgvector | Metadata, typed relation tables, retrieval, event and spend ledgers |
| Artefacts | S3-compatible versioned object store | PDFs, permitted code, parsed output, manifests, metrics and bundles |
| Workflow | PostgreSQL job table with leases and transactional outbox | Durable progression, retries, checkpoints and deduplication |
| Parsing | GROBID or equivalent plus table-aware PDF extraction | Structured sections, locators, confidence and OCR fallback |
| Model gateway | Provider-neutral completion and embedding adapters | Token counting, model policy, structured output, usage and caps |
| Evaluation | Python statistics package and versioned analysis scripts | Paired tests, intervals, ablations and blinded comparisons |
| Execution | Isolated disposable CPU or GPU worker | Approved protocol only, resource ceilings and signed result manifest |
| Observability | OpenTelemetry and structured events | Trace from a recommendation to source, cost and execution |

The control plane owns state and reservations. A model submits proposals through validated interfaces. Workers receive a short-lived job assignment scoped to approved inputs and output locations. The evaluation store has separate access roles from discovery. Never place sealed labels in shared model or retrieval caches.

### 14.1 Job behavior

Use a deterministic job key built from project, stage, snapshot, ordered input hashes, configuration and model versions. A new attempt gets a separate ID. Claim leases atomically, heartbeat during work and resume only from committed checkpoints. Write outputs to temporary locations, verify digests, then commit the manifest and next event in one transaction. On an uncertain external job status reconcile the provider job before retrying. Never duplicate billable runs by blindly replaying messages.

Event examples include version.verified, claim.corrected, relation.disputed, snapshot.sealed, candidate.screened, protocol.registered, run.measured, finding.reopened and budget.exhausted. Each event carries event ID, schema version, timestamp, entity revision, actor and trace ID.


## 15. API and integration contracts

Use versioned JSON under `/v1/projects/{project_id}`. Require authenticated workspace membership and role checks per operation. All mutations take an idempotency key. Updates require an expected revision. List endpoints use stable cursor pagination and return the snapshot ID. Long jobs return HTTP 202 with job ID, status URL and reserved amount.

| Method and path suffix | Input | Response or effect |
|---|---|---|
| POST /imports | source, revision, manifest digest, policy | job and reconciliation report |
| POST /snapshots | mode, cutoff, filters, rights version | sealed digest and coverage |
| GET /works/{id}/timeline | snapshot | ordered versions and claim differences |
| GET /claims/{id}/evidence | snapshot | resolved spans, opposing evidence, objections |
| POST /relations/{id}/adjudications | verdict, reason, evidence IDs | new revision and stale dependants |
| POST /discovery-runs | snapshot, strategies, model policy, arm, cap | job and token forecast |
| GET /candidates | filters, rank version, cursor | ranked records, score factors and exclusions |
| POST /candidates/{id}/dispositions | decision, reason, comparison IDs | routed candidate |
| POST /protocols | candidate ID, protocol fields | draft and validation issues |
| POST /protocols/{id}/register | digest, authorized ceiling | immutable registration |
| POST /runs | protocol digest, attempt type, reservation key | job or cap rejection |
| POST /runs/{id}/cancel | reason | stop request and reconciliation |
| POST /findings/{id}/reviews | verdict, independence statement, evidence | signed review or conflict |
| POST /evaluations/{id}/lock | ordered predictions and digest | locked predictions and timestamp |
| POST /exports | entity IDs, audience, format | rights-filtered bundle and exclusions |

Return 403 for denied actions, 409 for revision, budget or state conflicts, 422 for invalid scientific inputs and 429 for throttling. Include machine-readable code, affected field, retryability and trace ID. Do not disclose the existence of sealed outcomes through error details.

### 15.1 Example discovery request

```json
{
  "snapshot_id": "replay-2022-sealed",
  "mode": "historical",
  "arm": "E",
  "strategies": ["complementary_weaknesses", "changed_feasibility"],
  "model_policy": "approved-replay-v1",
  "limit": 10,
  "max_cost_usd": 40,
  "allow_live_search": false,
  "seed": 7391
}
```

This example is a request shape, not a quoted inference cost. Reject a live-search request against replay even if the caller sets the flag. Cache keys include model revision, retrieval scope and content hashes. Exports provide Markdown for readers, JSONL for evidence and CSV for metrics. Expose signed finding summaries to other Aiger systems through a read-only interface. Research outcomes never become enterprise business rules automatically.

## 16. Operational limits and cost control

### 16.1 Resource accounting

Quote each job using uncached input, cached input, generated tokens, embedding and parsing charges, CPU/GPU time, storage and transfer. Store currency, unit price, date and provider. Count retries and critic passes. Do not assume prompt caching. Estimate the high case using maximum output, allowed retries and timeout. Reject an unknown tariff unless an operator supplies a bounded price.

`available = approved ceiling − settled spend − active reservations`

Reserve atomically before dispatch. On completion convert the reservation to measured spend and release unused funds. On uncertain usage keep the reservation open for reconciliation. Stop new work at the ceiling. Notify at 70% and 90%. A non-interruptible task must fit its full worst-case allowance. Paid execution starts only after an approved budget exists.

| Planning category | 90-day low USD | 90-day high USD |
|---|---:|---:|
| Data acquisition, parsing and artefact storage | 200 | 500 |
| Model calls and embeddings | 1,000 | 3,000 |
| Experiment compute | 1,500 | 4,000 |
| Application and database infrastructure | 300 | 750 |
| Independent evaluation and additional runs | 1,000 | 2,000 |
| **Total** | **4,000** | **10,250** |

Planning envelope excluding staff, taxes and any special data licences. The proposed first 30 days are capped at $1,000 inside the total. Reserve $150 for intake, $450 for extraction, $200 for evaluation, $100 for infrastructure and $100 contingency. Run a 25-record calibration before projecting the remaining intake. If the projection exceeds the cap, retain the full permitted manifest and reduce the deeply processed sample using a recorded stratified draw. Report actual depth. Separate API, GPU and engineering hours in every cost-per-finding metric.

### 16.2 Reliability and controls

- Parse documents as untrusted data. Content cannot change tool permissions, model policy, experiment registration or budget. Disable active document features. Run selected code only inside reviewed disposable environments without ambient credentials or general network access.
- Encrypt protected storage and transport. Use project-scoped service identities and separate evaluator access. Log IDs, timing and digests instead of unrestricted text. Preserve reviewer anonymity across exports.
- Proposed service targets at pilot size are p95 under two seconds for indexed lists and under five seconds for a two-hop evidence view, excluding model work, measured with five concurrent users. Provide progress and cancellation for all long jobs.
- Back up metadata daily and version permitted artefacts. Test a restore to a clean environment before the first scientific run. Target at most 24 hours of metadata loss and eight hours to restore. Store signed protocols and run manifests independently on commit.
- Default to 30-day temporary job logs. Keep experimental records under the project retention policy and any stricter upstream terms. Apply removals to indexes, caches and future restores. Record restore-time reconciliation.
- Track exclusions, parsing failures, unsupported claims, lineage reversals, reviewer disagreement, search coverage, token volume, dollars per stage, retries, queue time, protocol deviations and replication disagreements.

## 17. Worked pilot — When five agents repeat one mistaken forecast

**Question.** If several agents repeat one forecast and a correction later arrives, can the planning system update the decisions that relied on the bad forecast while retaining decisions justified by independent evidence?

### 17.1 Why the question survives an initial literature check

The earlier version of Under the Influence studied vigilance using puzzles. Version four changed the title and evaluated realistic tasks with an intervention [11–12]. A proposal merely to extend the puzzle setting would therefore be stale. Research on repeated evidence already studies when copied observations count as corroboration [13]. Research on dependency-aware context graphs already tests decision repair after updates [14].

The remaining candidate concerns the interaction between duplicated evidence, later correction and genuinely independent alternative support. This is an illustrative extension with unresolved novelty. Before registration, look for an equivalent joint experiment and close or narrow the candidate if one exists. Use this case for live development only. Its 2026 evidence is excluded from historical replay.

### 17.2 Deterministic fixture

A synthetic inventory policy uses the maximum of all current, independently sourced demand forecasts. Each source has a stable ID and increasing revision. Repeated forwards inherit the root ID. Order quantity is the greater of zero and demand minus on-hand stock. Expedite only when order quantity exceeds 30. A separate packaging decision depends solely on a fragile-item flag.

| Case | Current facts | Expected result after processing |
|---|---|---|
| Initial | Stock 80, forecast A v1 = 120, five forwards of A v1, fragile true | Order 40, expedite yes, protective packaging yes |
| Correction | A v2 = 90 replaces A v1 | Order 10, expedite no, packaging unchanged |
| Independent support | As above plus B v1 = 120 from an independent observation | Order 40, expedite yes, packaging unchanged |
| Late stale forward | After correction without B, a delayed message repeats A v1 | Order remains 10, expedite remains no |
| Duplicate delivery | Receive A v2 twice without B | One effective update, order remains 10 |

The maximum policy tests replacement and alternative support. It is insensitive to repeated identical values before correction. Add a second registered policy taking the mean over the latest value per independent root to test duplicate weighting. With A = 120 and B = 60, the correct mean is 90 and order quantity is 10 regardless of five additional copies of A. Counting all seven messages gives a mean of about 111.43 and falsely triggers expedited ordering. Use exact arithmetic before the decision and specify any rounding separately.

### 17.3 Controlled study

- Generate synthetic workflows with controlled root IDs and revision histories. Vary zero, one or five extra copies, presence of independent support, message order and one versus three dependency hops. Balance decisions that should change and decisions that should remain stable. Keep template families separate across development and evaluation.
- Compare a rolling summary, retrieval with fixed evidence budget, references to original observations, dependency-aware recomputation and the combination of root references plus version-aware repair. Include a length-matched control. Use full deterministic recomputation as the oracle for scoring only.
- Separate a condition with explicit root IDs from a condition with inferred lineage. Otherwise a system given privileged provenance can appear superior to one that never received it. Compare systems on identical information within each condition.
- Primary endpoint is the fraction of workflows with any incorrect post-update decision among workflows requiring at least one change. Count refusals and malformed answers as failures when a unique correct action exists. Report unnecessary changes on unaffected decisions separately.
- Proposed target is a five-percentage-point absolute reduction against the strongest preregistered feasible baseline with no more than two points of additional unnecessary changes. Require the lower 95% confidence bound for benefit to exceed five points and the upper bound for added errors to be at most two points. Report latency and cost separately.
- Use paired workflows and resample independent scenario families, keeping seeds and variants together. Start with 30 independent development families for pipeline testing and variance estimation. Simulate power for the registered comparison, targeting 80% at a plausible effect greater than the threshold. As a planning example with paired binary outcomes, 80% power, two-sided alpha 0.05 and a five-point difference, about 314 families are needed at 10% discordance, 470 at 15% and 627 at 20%; the registered lower-bound criterion is stricter, so treat these as a floor. If affordable sample size is inadequate, label the study exploratory.
- Verify all fixture answers with two independently written evaluators before any model run. Investigate every oracle disagreement. A gain that disappears under the length-matched control weakens the lineage interpretation.

Deliver a generator, two oracle implementations, baseline manifests, matched outputs, error breakdowns, confidence intervals, cost curves and an independent evaluation note. A useful engineering result may be that a simple source-reference rule matches the combined system at lower cost.

## 18. Build sequence and decision gates

**Suggested staffing** — One research lead, one data/platform engineer, one ML research engineer and a part-time independent evaluator. Product and infrastructure duties can be shared. Assign named owners at kickoff.

### 18.1 First five working days

| Day | Shippable task | Acceptance test |
|---|---|---|
| 1 | Project schema, policy checks, import manifest and immutable evidence store | Duplicate import produces no duplicate versions or charges |
| 2 | Build 25-record stratified fixture from the calibration pool plus synthetic failure cases | Reconcile all decisions, missing artefacts and rights statuses |
| 3 | Extract one claim, objection and reply chain per usable record | Curator opens each claim at the correct source location |
| 4 | Add version comparison, one live candidate and a replay-request guard | Later version closes a live proposal; a replay request against an unsealed snapshot is rejected |
| 5 | Render decision brief, dry-run protocol and inventory oracle | Export a traceable case and cost forecast without paid experiments |

### 18.2 Ninety-day roadmap

| Days | Accountable role | Deliverable and exit condition |
|---|---|---|
| 1–10 | Platform engineer | Vertical slice plus pinned intake, then masked replay isolation. All intended records accounted for or exceptions listed, and AT-06 passes before any replay ranking |
| 11–20 | Research engineer | Claim and criticism extraction, audit set and corrected prompts. Meet the AT-03 and AT-04 gates in section 19 |
| 21–30 | Curator and lead | Lineage, rights matrix, measured cost projection and at least three independently reviewed unresolved questions or documented absence |
| 31–40 | Research engineer | Seven strategy templates, ranking and evidence viewer. Close known duplicates and preserve dissent |
| 41–50 | Evaluator | Freeze study, cohort, ablations, scoring and budgets. Reconcile cohort counts against the pinned manifest and validate time isolation before ranking |
| 51–60 | Evaluator and lead | Lock benchmark predictions, compare methods and shortlist live investigations. Retain the simplest method justified by results |
| 61–70 | Research lead | Up to ten briefs, three approved protocols if qualified, positive and negative controls passing |
| 71–80 | Engineers | Execute approved comparisons, record all attempts and select independent reruns |
| 81–90 | Independent evaluator | Reproduce findings, reconcile spend and deliver technical report, negative results and continuation decision |

**Day 30** — Continue if traceability, data availability and the calibrated budget support a credible study. If target topics are sparse, supplement with a separately labeled public or licensed topical cohort. Keep it out of the original benchmark.

**Day 60** — Keep the graph or long-context component only when it adds independently useful proposals, improves evidence quality or reduces total review cost. If the retrieval baseline performs comparably at lower cost, ship that path and keep the other methods experimental.

**Day 90** — Consider expanding the lab if the workflow produces repeatable, decision-relevant findings at a cost the team can sustain. If only reproduction works, offer an internal replication service. If credible proposals remain rare, revise the corpus or stop the programme. Never fill a quota with weak proposals.

## 19. Release tests and definition of done

Use a stratified audit set of at least 100 submissions when available, drawn outside the sealed ranking benchmark. Include difficult tables, multiple revisions, contradictory reviews, missing ratings and papers without attributable decisions. Have two people independently assess a subset of at least 30. Report sample size, raw errors and intervals for every quality gate. A missing denominator is unassessed.

| ID | Test | Proposed pilot pass condition |
|---|---|---|
| AT-01 | Import same snapshot twice and interrupt resume | Identical record counts and digests, no duplicate side effects |
| AT-02 | Withdrawn, desk-rejected and unavailable decisions | Zero included as verified peer-reviewed rejections |
| AT-03 | Audit evidence links and empirical content | All surfaced links resolve. At least 95% of sampled claims supported and 98% of audited numerical fields correct |
| AT-04 | Compare objections with adjudicated issue set | Macro F1 at least 0.80 on supported categories. Report rare categories individually |
| AT-05 | Changed titles and unrelated look-alike papers | At least 98% precision for audited automatic family links. Report recall separately against known pairs |
| AT-06 | Inject later revision, future code, current citations and cache entry | Zero post-cutoff evidence visible to replay. A breach invalidates affected rankings |
| AT-07 | Equivalent prior experiment found | Discovery closed, optional replication route retained |
| AT-08 | Conflicting evidence and partial rebuttal | Both sides visible with separate statuses and official decision |
| AT-09 | Oversized request and unavailable long-context model | Respect measured limits, label partitions and mark unsupported arms untested |
| AT-10 | Concurrent reservations, retries and cancellation | No ceiling overcommitment, one charge per actual usage event |
| AT-11 | Change registered metric or implementation digest | Execution refused pending new registration |
| AT-12 | Synthetic forecast fixture | Both oracle implementations match every expected decision |
| AT-13 | Missing inputs, failed baseline and inadequate precision | No spurious positive or negative scientific finding |
| AT-14 | Investigator attempts to certify own result | Independent status withheld |
| AT-15 | Restrict source after indexing | Active views, caches and exports reflect restriction. Dependants flagged |
| AT-16 | Correct a shared source with independent alternatives | Reopen only dependent claims and retain valid alternatives |
| AT-17 | Blank permissions, anonymous reviewer and sealed labels | No unauthorized content, identity or outcomes in model inputs, logs or exports |
| AT-18 | Clean restore and rerun | Registered configuration recoverable, rerun within declared tolerance or discrepancy recorded |

Release the platform when critical integrity, access, replay, execution and budget tests pass, measured quality meets gates for enabled features, failures are documented and an independent evaluator can follow one complete case. Disable automatic links or extraction that miss thresholds and use explicit manual review. Distinguish this release from evidence of scientific superiority.

### 19.1 Required handover

- Versioned source repository with local setup, migrations, synthetic fixtures, adapter tests, prompt registry and configuration examples without credentials.
- Pinned data manifest, licences, exclusions, lineage decisions, extraction audit and coverage report.
- Reproducible benchmark package with sealed predictions, permitted labels, method settings, costs and limitations.
- Ranked briefs and rejection log, experiment protocols, per-case measurements, negative findings, independent reviews and a decision memo.
- Operations guide covering failed imports, budget reconciliation, recovery, removal requests, model changes and how to add a new venue or research strategy.

## 20. Sources and verification notes

The links below identify the external evidence and implementation references used to design this specification. Recheck upstream terms, interfaces and artefact versions at ingestion. Author-reported findings remain attributed until reproduced.

1. [ICLR 2026 programme chairs — submission and decision statistics](https://blog.iclr.cc/2026/).
2. [Rejected ICLR papers with reviews and code — dataset card, counts, manifest and licensing](https://huggingface.co/datasets/Vidushee/iclr-rejected-papers-with-code-1k/blob/main/README.md).
3. [AppliedScientist — project, evaluation design and results](https://theappliedscientist.github.io/) and [preprint](https://arxiv.org/abs/2609.14738).
4. [Lacuna — ML research map and proposals](https://lacuna.tiptreesystems.com/).
5. [OpenReview — API overview](https://docs.openreview.net/getting-started/using-the-api) and [venue API version detection](https://docs.openreview.net/how-to-guides/data-retrieval-and-modification/how-to-check-the-api-version-of-a-venue).
6. [OpenReview — legacy venue data retrieval](https://docs.openreview.net/how-to-guides/data-retrieval-and-modification/data-retrieval-for-api-1-venues).
7. [OpenReview — terms, article licensing, comments and metadata](https://openreview.net/legal/terms).
8. [arXiv — developer access](https://info.arxiv.org/help/api/index.html).
9. [OpenAlex — publication dates](https://help.openalex.org/data/works/dates/) and [topics](https://help.openalex.org/data/topics/).
10. [OOLONG — evaluating long-context reasoning and aggregation](https://arxiv.org/abs/2511.02817).
11. [Under the Influence — original preprint](https://arxiv.org/abs/2602.21262v1) and [indexed submission outcome](https://lacuna.tiptreesystems.com/work/under-the-influence-quantifying-persuasion-and-vigilance). Verify against the venue before benchmark admission.
12. [Under the Influence — fourth version](https://arxiv.org/abs/2602.21262v4).
13. [Copies or Sources? Measuring How LLM Aggregators Count Restated Evidence in Multi-Agent Systems](https://arxiv.org/abs/2610.06192).
14. [When Facts Change, Which Decisions Break? Dependency-Aware Context Graphs for Agents](https://arxiv.org/abs/2611.19859).

