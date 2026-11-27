# General character values

The current default uses two continuous personality dimensions. They describe priorities that can influence many different decisions. The player or content author can define additional dimensions and value scopes in JSON.

| Trait | 0 | 1 | 2 |
| --- | --- | --- | --- |
| Altruism | Stronger emphasis on own welfare | Balanced personal and interpersonal concern | Stronger emphasis on other individuals' welfare |
| Collectivism | Low emphasis on collective outcomes | Moderate emphasis on shared welfare | High emphasis on collective coordination and common welfare |

An altruistic character may help an individual without favoring an organization. A collective-oriented character can prioritize a shared project even when reluctant to give resources to a particular individual. High collectivism does not imply obedience. The common good and the current authority's interests can conflict.

## Research foundations

- Murphy, Ackermann, and Handgraaf (2011), [Measuring Social Value Orientation](https://ryanomurphy.com/resources/Murphy-Ackermann-Handgraaf-2011.pdf), measure how people trade their own outcomes against another person's outcomes using a continuous measure. This informs the interpersonal versus personal axis.
- De Cremer and Van Vugt (1999), [Social identification effects in social dilemmas: a transformation of motives](https://onlinelibrary.wiley.com/doi/10.1002/%28SICI%291099-0992%28199911%2929%3A7%3C871%3A%3AAID-EJSP962%3E3.0.CO%3B2-I), report experimental evidence that group identification can increase contributions to public goods among self-oriented individuals. This motivates a distinct collective scope. The game uses a general collective priority in place of a measured group-identification construct.
- Schwartz (2012), [An Overview of the Schwartz Theory of Basic Values](https://doi.org/10.9707/2307-0919.1116), organizes values around motivational conflicts. His broader framework also suggests openness to change versus preservation as a potential third dimension when the game simulates innovation and institutional change.

These are inspirations for a simplified game model. The two sliders, numeric weights and experience rules are experimental design choices, not validated personality measurements.

## Decision calculation

The engine forecasts action effects. Content assigns each effect a value scope. The resident's traits, goals and principles determine scope weights. In the standard pack, with altruism A and collectivism C:

| Scope | Weight | Example effects |
| --- | --- | --- |
| Personal | 1.5 - 0.5 A | Retained material resources, personal repair outcomes |
| Interpersonal | 0.5 + 0.5 A | Resources delivered to another individual |
| Collective | C + 0.2 × cooperation goal priority + 0.25 × social-responsibility principle strength | Coordination effects of honoring or breaching commitments |

An action's score is the sum of its configured effects multiplied by their corresponding scope weights. Delivering one wood through a gift or a commitment uses the same interpersonal calculation. Fulfilling a commitment also produces a positive coordination component; a feasible breach has a negative one. These are configured proxies for coordination, pending a physical public-good system.

Life circumstances, individual relationships, current goals, optional principles, and adaptability remain separate. Adaptability controls how quickly relevant experiences can change values; it is independent of the values themselves. The workshop's learning rules currently change collective orientation after repeated verified coordination outcomes and altruism after repeated received help.

## Test both dimensions

```sh
python -X utf8 -m society.social_benchmark --value-sweep --decision-mode hybrid --out social_benchmark_values_control.json
python run_social_test.py --value-sweep --decision-mode advisory
```

The matched 12-decision experiment holds one dimension at 1 while varying the other between 0 and 2. Altruism is tested through voluntary sharing with no existing promise. Collectivism is tested through a due commitment that conflicts with a personal repair. Advisory mode lets Gemma choose freely with the same scores; hybrid mode resolves clear preferences in code and delegates close choices. These are controlled tests of the decision architecture rather than a complete human personality simulation.

The [older workshop pack](../society/data/workshop.json) remains available for historical comparisons. The core no longer requires its trait names, and current templates use only the two general dimensions.
