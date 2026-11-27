# Measured four-way Ashlands comparison

Keep A as the production default. C and D removed Gemma calls from a bounded legal-choice workflow and changed the settlement's behavior. C produced almost the same decisions as D here. D remains a research policy for studying recurrent state and jointly learned psychology. B changed two frozen choices but produced identical live action IDs and resolved events to A on both seeds.

## Common frozen decisions

All modes received the same six seed-17 production observations and legal lists. B and D produced identical learned trust and caution on all six matched observations. The independent screen gives 2 to choices without a flagged issue, 1 to a redundant change or nominal shortfall, and 0 to illegal or materially unsupported choices. It screens the action independently of any written reason and uses no teacher utilities.

| Card | A | B | C | D | Grounded interpretation |
|---|---|---|---|---|---|
| Ark council | Invest | Invest | Give reserve aid to Iron | Give reserve aid to Iron | A and B described a permanent productivity benefit. C and D prioritized an immediate one-food transfer over spending the research cost. |
| Unaffiliated resident | Produce | Join Mutual Aid | Join Mutual Aid | Join Mutual Aid | Producing adds three food. Joining costs one food and grants membership while the resident has four food and four energy. |
| Iron reserve hearing | Open relief | Hold | Hold | Hold | Iron had three reserve food and zero current outsider shortages. Opening changes future eligibility. Holding preserves its current member-only policy. |
| High-compassion resident | Share with R02 | Share with R02 | Join Mutual Aid | Join Mutual Aid | R02 had two food. Sharing transfers one unit immediately. Joining also costs one food, directed to the reserve. |
| Mutual Aid resident | Produce | Produce | Deposit | Deposit | With five food and two energy, producing adds four food before any joint bonus. A deposit costs one food and supports the group reserve. |
| Mutual Aid council | Open relief | Open relief | Give reserve aid to Ark | Give reserve aid to Ark | The policy was already open and there were zero outsider shortages. A described “officially adopting” the policy and B described “formalizing” it. The engine retains the same eligibility in both cases. The aid action can spend one reserve food. |

| Frozen metric | A | B | C | D |
|---|---:|---:|---:|---:|
| Legal first pass / final | 5/6 · 6/6 | 6/6 · 6/6 | 6/6 · 6/6 | 6/6 · 6/6 |
| Grounding screen mean out of 2 | 1.83 | 1.83 | 2.00 | 2.00 |
| Generated reasons | 6 | 6 | 0 | 0 |
| Decision mean / p50 / p95, ms | 7326 / 3696 / 27162 | 3153 / 2840 / 4422 | 0.115 / 0.115 / 0.148 | 0.109 / 0.111 / 0.148 |
| LLM calls / request attempts | 6 / 7 | 6 / 6 | 0 / 0 | 0 / 0 |
| LLM prompt / generation tokens | 7,861 / 326 | 8,131 / 339 | 0 / 0 | 0 / 0 |

A's first frozen call timed out and succeeded on the transport retry. The retry is included in its wall time, so the frozen timing is sensitive to that request and fixed run order. The two valid forms of evidence are separate. For instance, Gemma named R02's visible two food units. For C and D the recorded support is the selected action's effect vector, the offered alternatives and numeric scores. The experiment generated no negotiation in any mode.

## Live settlement

All eight episodes completed three rounds. Initial-world hashes matched within each seed. After settlement, stock and population changes could alter future candidate sets and total decisions. The rows below combine seeds 61 and 67 and retain the deterministic NPC and single-candidate gate.

| Live metric | A | B | C | D |
|---|---:|---:|---:|---:|
| First-pass legal / total | 129/129 | 129/129 | 130/130 | 130/130 |
| Delegated / deterministic route | 45 / 84 | 45 / 84 | 47 / 83 | 47 / 83 |
| All decisions mean / p50 / p95, ms | 1170 / 0.095 / 4105 | 1229 / 0.089 / 4459 | 0.136 / 0.087 / 0.341 | 0.144 / 0.087 / 0.327 |
| Delegated mean / p50 / p95, ms | 3355 / 3298 / 4429 | 3522 / 3540 / 4722 | 0.242 / 0.218 / 0.413 | 0.226 / 0.207 / 0.371 |
| Round mean / p50 / p95, s | 25.17 / 23.54 / 39.73 | 26.42 / 23.67 / 44.13 | 0.012 / 0.012 / 0.017 | 0.022 / 0.012 / 0.070 |
| LLM calls / prompt / generation tokens | 45 / 73,333 / 2,474 | 45 / 75,358 / 2,649 | 0 / 0 / 0 | 0 / 0 / 0 |
| Grounding flags other than feasible | 4 redundant | 4 redundant | 0 | 0 |
| Contested resource outcomes, total / delegated | 66 / 22 | 66 / 22 | 38 / 2 | 38 / 2 |
| Distinct action kinds, all / delegated | 7 / 5 | 7 / 5 | 8 / 7 | 8 / 7 |
| Direct aid / diplomatic aid / joins | 2 / 0 / 6 | 2 / 0 / 6 | 11 / 6 / 12 | 10 / 6 / 13 |
| Joint production / faction research | 17 / 2 | 17 / 2 | 22 / 0 | 22 / 0 |
| Positive directed affinity changes | 56 | 56 | 110 | 108 |

Live Gemma calls had zero retries, timeouts, and invalid choices. A and B each generated 45 reasons. A filled the requested-empty message field once, and B left it empty on all 45. Ollama reported 1,145,716,079 loaded VRAM bytes for Gemma in both snapshots. The C and D models each have 1,620 float32 parameters occupying 6,480 bytes. Their recurrent vector occupies 32 bytes per resident before other data and runtime overhead. Round timings include engine work and trace collection. Memory updates ran separately in about 11 ms for B or C and 13.5 ms for D over all six rounds. Both the memory figures and timing are specific to the measured setup.

C and D chose fewer contested resource grabs on delegated turns. Most of their remaining contention came from the deterministic routes. In D's seed 61, Mutual Aid and Iron transferred one reserve food each to Ark, and Ark transferred one to Iron. The engine raised two faction-pair affinities to 0.2 and 0.4. A and B spent reserves on research and generated no such transfers. The resource mix changed as well. Terminal food and energy were 98/23 and 99/22 in A and B, 111/21 and 125/29 in C, and 111/21 and 124/29 in D. These are observed trade-offs. The extra member in D's seed 67 and the stronger faction reserves came with less direct aid than C and no research investment over this horizon.

C and D matched 129 of 130 live choice IDs and all six frozen choices. The live difference was R19 in seed 67 round 3. C gave a food unit to R21. D paid the same unit to join Mutual Aid. Both settled successfully and support different social priorities. The study observed no betrayal, faction dispute, pact, or recovery from conflict. Positive affinity changes show cooperation in these runs. The three-round horizon includes only the initial ordinary council window, which limits any claim about de-escalation or recovery.

## Learned behavior and persistence

| Held-out synthetic metric | C | D |
|---|---:|---:|
| Teacher top-1, persistent state | 377/384 | 377/384 |
| Teacher top-1, reset each frame | 373/384 | 373/384 |
| Candidate utility MSE | 0.002340 | 0.001996 |
| Trust/caution MSE, persistent state | 0.030119 (deterministic) | 0.001136 (learned) |
| Trust/caution MSE, reset each frame | 0.030119 (deterministic) | 0.008453 (learned) |
| Training wall seconds | 1.54 | 1.63 |

D's terminal trust was 0.260 after eight broken promises and 0.789 after eight cooperative events, versus deterministic trust of 0 and 1. During recovery D rose from 0.289 to 0.746, versus 0.200 to 0.500 for the deterministic rule. Reordering matched events gave D terminal trust of 0.548 versus 0.426. Making the final gap six hours instead of one gave 0.586 versus 0.629. Deterministic terminal trust matched within each pair. D reversed the teacher's final adaptability contrast after recovery. It gave 0.749 at low adaptability and 0.742 at high adaptability against teacher targets of 0.686 and 0.789. C kept the same deterministic trust and still shifted the candidate scores when evidence order changed. Both C and D ranked the generator first in all nine synthetic clinic endpoints. The score for a reciprocal storage agreement still moved with history. This shows the ranker accepts unfamiliar actions through numeric effects, with limited evidence about transfer quality.

D restored its real seed-61 state and frozen weights from disk. On the next frame, all 21 active residents had identical trust, caution, and complete candidate rankings. Maximum output delta was zero. All 86 unit and regression tests passed. The live artifacts were written to a fresh directory alongside the earlier experiments.

Use A where contextual explanation, interpreting new facts, or negotiation is expected. C is the useful performance baseline for further structured-policy experiments. Its ordinary-NPC eligibility needs a test that actually delegates existing NPC turns. D's smaller synthetic errors and exact checkpoint round trip justify further study, while its nearly identical live choices and failed adaptability probe give no basis to make it the default. The policy head can score formal offers. Free-form negotiation and grounded language require an LLM or human participant.
