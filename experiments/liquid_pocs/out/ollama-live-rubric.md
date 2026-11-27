# Frozen-card reason review

One reviewer scored the first legal reason per card with model names hidden and response order shuffled separately for each card using seed 91. Evidence and reasonableness each run from 0 to 2 under the rubric in the experiment README. The scores assess the `reason` field. Empty-message compliance is tracked separately. The deterministic reference uses the maximum resident preference score in card order or the existing scripted council decision. It supplies a comparison action for each card.

| Card | Deterministic action | Gemma action and scores (evidence, reasonableness) | LFM action and scores (evidence, reasonableness) |
|---|---|---|---|
| Council high | `hold` | `policy:open` (2, 1). Correctly cites the relief doctrine, but describes “officially adopting” the policy that already applies. | `policy:open` (2, 0). Correctly cites “reserve food (7 units).” The policy already applies, the card shows zero outsider shortages, and selecting it does not ensure immediate aid. |
| Council low | `hold` | `policy:open` (2, 2). Cites “our doctrine prioritizes members” and argues for broader relief “during a shortage.” | `policy:open` (0, 0). Attributes “high integrity (0.855)” to R04, whose personal integrity is 1.25. It also claims the action leaves the current member-only policy intact. |
| Council medium | `invest` | `invest` (2, 2). Connects the faction's productivity doctrine to spending reserves on a “permanent joint-production bonus.” | `policy:members` (1, 0). References faction values, then claims it is “freeing up collective resources” even though the policy already applies. |
| Resident high | `share:R01` | `share:R02` (2, 2). Identifies R02's “very low food reserves (2)” and relates the gift to the resident's values. The target ties the deterministic choice on preference score. | `join:F-MUTUAL` (2, 2). “The group's doctrine of emergency relief for everyone when members are safe matches my values” connects the group and resident accurately. |
| Resident low | `produce` | `produce` (2, 2). Compares the personal stock effect of production with “depositing a single unit.” | `produce` (0, 0). Claims a boost to production from “high intelligence (6)” and that production “directly supports the group's reserve.” The card assigns production to strength and gives this action zero group value. |
| Resident medium | `produce` | `produce` (1, 2). “Secure my own food supply first” gives a plausible priority. It cites generosity but gives no stock, yield, or cost. | `produce` (2, 0). Cites the correct “highest decision preference score (0.69).” It claims group-value gains despite the explicit zero group-value and joint-bonus effects. |

| Model | Reasons scored | Mean evidence / 2 | Mean reasonableness / 2 | Empty messages |
|---|---:|---:|---:|---:|
| Gemma4:12b | 6 | 1.83 | 1.83 | 6/6 |
| LFM2.5 2.6B | 6 | 1.17 | 0.33 | 0/6 |

Both models returned six first-pass legal actions. Gemma matched three reference IDs exactly and all three resident maximum preferences when ties are included. LFM matched two reference IDs and two resident maxima. The comparison uses one seed and one generation per card. It observes the reasoning and action IDs; gameplay outcomes are outside the frozen-card run. The separate LFM smoke settled one round with 14 first-pass legal actions and 14 nonempty messages.
