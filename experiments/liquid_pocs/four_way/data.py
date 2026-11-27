"""Disjoint synthetic trajectory splits and identical candidate supervision for C and D."""

from dataclasses import asdict
from random import Random
from time import perf_counter

import torch

from ..cfc_data import baseline, datasets, probes, teacher
from .model import EFFECTS, Frame, MemoryBank, Ranker


SEED = 17
EPOCHS = 32


def candidate(**effects):
    return tuple(max(-1.0, min(1.0, effects.get(name, 0.0))) for name in EFFECTS)


def utility(features, psychology, choices):
    compassion, generosity, integrity = features[:3]
    food_need, energy_need = features[-2:]
    trust, caution = psychology
    weights = (0.4 + 2.3 * food_need, 0.4 + 2.5 * energy_need, 0.4 + 0.9 * generosity,
               0.45 + 1.25 * compassion, 0.6 + integrity, 0.25 + 0.55 * trust,
               0.2 + trust, 0.6 - 0.35 * caution, -0.4 - 1.4 * caution, 0.3 + 0.7 * compassion)
    return [sum(weight * value for weight, value in zip(weights, row)) for row in choices]


def samples(sequences, seed):
    rng = Random(seed)
    rows = []
    for profile, events in sequences:
        deterministic, _ = baseline(profile, events)
        hours = [0.0, *(event.hour for event in events)]
        frames = []
        for event, previous, base, psych in zip(events, hours, deterministic, teacher(profile, events)):
            features = (*event.features(profile), rng.choice((0, 0.25, 0.5, 1)),
                        rng.choice((0, 0.25, 0.5, 1)))
            choices = [candidate(), candidate(food=rng.uniform(0.25, 1), coordination=rng.random() * 0.4),
                       candidate(energy=rng.uniform(0.25, 1), exposure=rng.random() * 0.4),
                       candidate(food=-0.25, benefit=0.5, relief=rng.choice((0, 1)),
                                 recipient_need=rng.random()),
                       candidate(food=-0.25, coordination=rng.uniform(-0.6, 1), future=rng.random(),
                                 group_value=rng.uniform(-0.3, 0.6), exposure=rng.random()),
                       candidate(food=0.25, commitment=-1, group_value=-0.5),
                       candidate(food=-0.25, exposure=rng.random(), benefit=rng.uniform(-1, 0.4),
                                 coordination=rng.uniform(-1, 1))]
            choices = rng.sample(choices, rng.randint(2, len(choices)))
            targets = utility(features, psych, choices)
            padding = len(choices) * [True] + (7 - len(choices)) * [False]
            frames.append((features, [event.hour - previous], (base["trust"], base["caution_proxy"]),
                           choices + [candidate()] * (7 - len(choices)), psych,
                           targets + [0.0] * (7 - len(choices)), padding))
        rows.append(tuple(zip(*frames)))
    return tuple(torch.tensor(field, dtype=torch.bool if index == 6 else torch.float32)
                 for index, field in enumerate(zip(*rows)))


def fit_models():
    torch.set_num_threads(1)
    torch.use_deterministic_algorithms(True)
    train, heldout = datasets(SEED)
    splits = {"train": samples(train, 101), "validation": samples(heldout[:48], 102),
              "test": samples(heldout[48:], 103)}
    models, metrics = {}, {}
    for mode in ("C", "D"):
        torch.manual_seed(SEED)
        model = Ranker()
        models[mode] = model
        joint = mode == "D"
        optimizer = torch.optim.Adam(model.parameters(), lr=0.008)
        generator = torch.Generator().manual_seed(SEED)

        def measure(split, reset=False):
            x, gaps, det, choices, psych, target, mask = split
            scores, estimates = model(x, gaps, det, choices, joint=joint, reset=reset)
            utility_mse = (scores[mask] - target[mask]).square().mean()
            psych_mse = (estimates - psych).square().mean() if joint else (det - psych).square().mean()
            wins = scores.masked_fill(~mask, -torch.inf).argmax(dim=-1, keepdim=True)
            regret = target.masked_fill(~mask, -torch.inf).amax(dim=-1) - target.gather(-1, wins).squeeze(-1)
            return utility_mse, psych_mse, regret

        def evaluate(split, reset=False):
            with torch.no_grad():
                u, p, regret = measure(split, reset)
                return {"utility_mse": u.item(), "psychology_mse": p.item(),
                        "teacher_top_1": (regret <= 1e-6).float().mean().item(),
                        "mean_teacher_regret": regret.mean().item()}

        metrics[mode] = {"initial_validation": evaluate(splits["validation"])}
        started = perf_counter()
        for _ in range(EPOCHS):
            for batch in torch.randperm(len(train), generator=generator).split(32):
                optimizer.zero_grad(set_to_none=True)
                utility_mse, psychology_mse, _ = measure(tuple(field[batch] for field in splits["train"]))
                loss = utility_mse + 3 * psychology_mse if joint else utility_mse
                loss.backward()
                optimizer.step()
        model.eval()
        metrics[mode].update(training_seconds=perf_counter() - started,
                             parameters=sum(parameter.numel() for parameter in model.parameters()),
                             trained_validation=evaluate(splits["validation"]),
                             test=evaluate(splits["test"]), test_reset_each_frame=evaluate(splits["test"], True))
    return models, {"training_trajectories": len(train), "validation_trajectories": 48,
                    "test_trajectories": 48, "epochs": EPOCHS, "modes": metrics}


def diagnostics(models):
    """Hold out promise patterns, long timing gaps, and new combinations of action effects."""
    rows = {}
    alternatives = {"repair_clinic_generator": candidate(energy=0.8, benefit=0.2, future=0.3),
                    "supply_neighbor_clinic": candidate(food=-0.25, benefit=0.5, relief=0.5, recipient_need=0.5),
                    "sign_reciprocal_storage_agreement": candidate(coordination=0.9, future=0.4, exposure=0.6)}
    for name, (profile, events) in probes().items():
        banks = {mode: MemoryBank(model) for mode, model in models.items()}
        base, _ = baseline(profile, events)
        trace = []
        for event, target, deterministic in zip(events, teacher(profile, events), base):
            features = (*event.features(profile), 0.25, 0.5)
            frame = Frame(event.hour, features, (deterministic["trust"], deterministic["caution_proxy"]))
            point = {"event": asdict(event), "target": target, "deterministic": deterministic}
            for mode, bank in banks.items():
                estimates = bank.observe("actor", frame)
                scores = dict(zip(alternatives, bank.scores("actor", list(alternatives.values()), joint=mode == "D")))
                point[mode] = {"psychology": estimates if mode == "D" else frame.deterministic,
                               "scores": scores, "action": max(scores, key=scores.get)}
            trace.append(point)
        rows[name] = trace
    return {"transfer_case": "Synthetic clinic with unfamiliar action names and effect combinations",
            "candidate_effects": alternatives, "traces": rows}
