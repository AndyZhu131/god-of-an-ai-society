"""Fit the Ashlands CfC v2 CPU checkpoint to a synthetic utility teacher."""

import argparse
import json
import platform
from hashlib import sha256
from importlib.metadata import version
from io import BytesIO
from pathlib import Path

import numpy as np
import torch
from torch.nn import functional as F

from society.cfc import DEVICE, HIDDEN, RankerV2
from society.decision_features import V2, V2_ACTION, V2_CONTEXT, feature_schema


SEQUENCE = 8
MENU = 6
EPOCHS = 55
BATCH = 96
LEARNING_RATE = 0.005
SPLITS = {"train": (27917, 256), "validation": (48901, 48), "test": (63527, 48)}
ROOT = Path(__file__).resolve().parents[1]


def teacher(scene, effects, mind):
    """Synthetic utilities for personal costs, welfare, and keeping agreements."""
    core_c, core_g, core_i, current_c, current_g, current_i, _, food, energy, group = scene[:10]
    compassion = 0.30 * core_c + 0.70 * current_c
    generosity = 0.35 * core_g + 0.65 * current_g
    integrity = 0.40 * core_i + 0.60 * current_i
    cooperation, reliability = 2 * (mind - 0.5)
    (food_gain, food_cost, energy_gain, energy_cost, benefit, relief, commitment, group_value, coordination,
     future, exposure, need, trust, affinity, obligation, shared, assistance_cost) = effects.T
    return (
        (0.30 + 1.65 * food) * food_gain - (0.70 + 2.6 * food) * food_cost
        + (0.20 + 1.85 * energy) * energy_gain - (0.60 + 2.0 * energy) * energy_cost
        + (0.12 + 1.25 * generosity + 0.95 * cooperation) * benefit
        + (0.10 + 1.25 * compassion) * relief + (0.08 + 0.52 * compassion) * need
        + (0.22 + 1.35 * integrity + 0.90 * reliability) * commitment
        + (0.18 + 0.32 * group + 0.22 * cooperation) * group_value
        + (0.28 + 0.42 * cooperation + 0.32 * reliability) * coordination
        + 0.62 * future - (0.21 + 0.13 * max(food, energy) - 0.16 * reliability) * exposure
        + 0.20 * trust + 0.29 * affinity + (0.28 + 0.24 * integrity) * obligation
        + (0.22 + 0.38 * group) * shared + 1.4 * food * generosity * assistance_cost
    )


def advance_teacher(mind, scene, elapsed):
    direct, harm, observed, warning, honored, broken = scene[10:]
    cooperation = 0.65 * direct - 0.62 * harm + 0.38 * observed - 0.50 * warning
    reliability = 0.75 * honored - 0.85 * broken
    change = np.array([cooperation, reliability])
    return np.clip(0.5 + (mind - 0.5) * 0.82 ** elapsed + (0.08 + 0.25 * scene[6]) * change,
                   0.06, 0.94)


def effects(**values):
    values["assistance_cost"] = values.get("food_cost", 0) * max(0, values.get("benefit", 0), values.get("relief", 0))
    return [values.get(name, 0) for name in V2_ACTION]


def menu_for(rng, split, pair_kind):
    """Mixed menus with two competing assistance offers and plausible self-serving alternatives."""
    costs = {"train": (0.08, 0.25, 0.42, 0.64), "validation": (0.12, 0.33, 0.55),
             "test": (0.16, 0.29, 0.48, 0.73)}[split]
    rows = [effects(), effects(food_gain=rng.uniform(0.10, 0.95), coordination=rng.choice([0, .25, .5])),
            effects(energy_gain=rng.uniform(.15, 1), exposure=rng.uniform(.1, .85)),
            effects(food_cost=rng.choice(costs), commitment=rng.choice([-.85, 0, .65, 1.0]),
                    group_value=rng.uniform(-.5, 1), future=rng.uniform(0, 1),
                    coordination=rng.uniform(-.6, .9), exposure=rng.uniform(0, .7))]
    for _ in range(2):
        need = rng.uniform(0, 1)
        rows.append(effects(food_cost=rng.choice(costs), benefit=rng.uniform(.2, .85),
                            relief=rng.choice([0.0, 0.0, need, 1.0]), recipient_need=need,
                            target_trust=rng.uniform(-.8, .8), target_affinity=rng.uniform(-.9, .9),
                            target_obligation=rng.choice([0.0, 0.0, 1.0]),
                            shared_affiliation=rng.choice([0.0, rng.uniform(0.05, .8)])))
    if pair_kind == 5:
        # Equal effects isolate the tie variable in matched recipients.
        rows[-1] = rows[-2].copy()
        rows[-2][V2_ACTION.index("target_affinity")] = -.6
        rows[-1][V2_ACTION.index("target_affinity")] = .6
    return np.array(rows)


def trajectory_dataset(split):
    seed, families = SPLITS[split]
    rng = np.random.default_rng(seed)
    context, menus, targets, mental, gaps = [], [], [], [], []
    for index in range(families):
        pair_kind = index % 8
        core = rng.uniform(.06, .94, 3)
        current = np.clip(core + rng.uniform(-.35, .35, 3), .025, .975)
        base = np.r_[core, current, rng.uniform(.08, .98), rng.uniform(.10, .95, 2), rng.uniform(0, .8)]
        scenes = np.repeat(base[None, :], SEQUENCE, axis=0)
        history = np.zeros((SEQUENCE, 6))
        coverage = {"train": (2, 3, 5), "validation": (4, 6), "test": (1, 4, 7)}[split]
        onset = rng.choice(coverage)
        for step in range(onset):
            # Include signed, mixed, and repeated experience, followed by uneventful rounds.
            event = rng.integers(0, 4) if index % 3 else index % 4
            history[step, event] = rng.uniform(.18, 1.0)
            if rng.random() < .55:
                history[step, 4 + event % 2] = rng.uniform(.2, .95)
        arrival = rng.choice([1., 1., 1., 2., 3.], SEQUENCE)
        action_rows = np.stack([menu_for(rng, split, pair_kind) for _ in range(SEQUENCE)])
        for variant in range(2):
            sequence, events, candidates = scenes.copy(), history.copy(), action_rows.copy()
            if pair_kind in (0, 1, 2):
                feature = pair_kind + (0 if index % 2 and pair_kind == 1 or index % 4 == 0 else 3)
                sequence[:, feature] = (.14, .86)[variant]
            elif pair_kind == 3:
                if variant:
                    events = history[:, [1, 0, 3, 2, 5, 4]]
            elif pair_kind == 4:
                sequence[:, 6] = (.08, .96)[variant]
            elif pair_kind == 5:
                feature = V2_ACTION.index("target_affinity")
                if variant:
                    candidates[:, [-2, -1], feature] = candidates[:, [-1, -2], feature]
            elif pair_kind == 6:
                sequence[:, 7] = (.16, .84)[variant]
            else:
                feature = V2_ACTION.index("target_obligation")
                candidates[:, -1, feature] = variant
            sequence = np.concatenate((sequence, events), axis=-1)
            mind = np.array([.5, .5])
            latent, utilities = [], []
            for scene, actions, elapsed in zip(sequence, candidates, arrival):
                mind = advance_teacher(mind, scene, elapsed)
                latent.append(mind)
                values = teacher(scene, actions, mind)
                utilities.append(values - values.mean())
            context.append(sequence)
            menus.append(candidates)
            targets.append(utilities)
            mental.append(latent)
            gaps.append(arrival[:, None])
    return tuple(torch.tensor(np.asarray(data), dtype=torch.float32, device=DEVICE)
                 for data in (context, menus, targets, mental, gaps))


def forward(model, context, menus, gaps):
    hidden = context.new_zeros((len(context), HIDDEN))
    scores, estimates = [], []
    for index in range(SEQUENCE):
        hidden = model.update(context[:, index], hidden, gaps[:, index])
        mind = model.psychology(hidden).sigmoid()
        scores.append(model.terms(context[:, index], hidden, mind, menus[:, index]).sum(dim=-1))
        estimates.append(mind)
    scores = torch.stack(scores, dim=1)
    return scores - scores.mean(dim=-1, keepdim=True), torch.stack(estimates, dim=1)


@torch.no_grad()
def metrics(model, data):
    context, menus, targets, mental, gaps = data
    scores, estimates = forward(model, context, menus, gaps)
    best = targets.topk(2).values
    separated = best[..., 0] - best[..., 1] >= .08
    correct = scores.argmax(-1) == targets.argmax(-1)
    return {"menus": correct.numel(), "clear_menus": int(separated.sum()),
            "top_choice_agreement": float(correct.float().mean()),
            "clear_top_choice_agreement": float(correct[separated].float().mean()),
            "centered_utility_mae": float(F.l1_loss(scores, targets)),
            "mental_target_mae": float(F.l1_loss(estimates, mental)),
            "teacher_winner_assistance_fraction": float((targets.argmax(-1) >= MENU - 2).float().mean())}


def train():
    torch.set_num_threads(1)
    torch.manual_seed(90371)
    torch.use_deterministic_algorithms(True)
    train_data = trajectory_dataset("train")
    validation_data = trajectory_dataset("validation")
    model = RankerV2().to(DEVICE)
    optimizer = torch.optim.Adam(model.parameters(), lr=LEARNING_RATE)
    batches = torch.Generator().manual_seed(81461)
    for epoch in range(1, EPOCHS + 1):
        order = torch.randperm(len(train_data[0]), generator=batches)
        for indexes in order.split(BATCH):
            context, menus, targets, mental, gaps = (tensor[indexes] for tensor in train_data)
            optimizer.zero_grad()
            scores, estimates = forward(model, context, menus, gaps)
            loss = F.mse_loss(scores, targets) + 2.5 * F.mse_loss(estimates, mental)
            loss.backward()
            optimizer.step()
        if epoch % 10 == 0 or epoch == EPOCHS:
            print(f"epoch {epoch}: {json.dumps(metrics(model, validation_data))}", flush=True)
    return model.eval(), {**{name: metrics(model, data) for name, data in
                             (("train", train_data), ("validation", validation_data))},
                          "test": metrics(model, trajectory_dataset("test"))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path, weights_path = (args.out_dir / f"{V2}.{suffix}" for suffix in ("json", "pt"))
    if manifest_path.exists() or weights_path.exists():
        parser.error("Choose a new output directory or remove an older experimental checkpoint first.")
    model, results = train()
    output = BytesIO()
    torch.save(model.state_dict(), output)
    weights = output.getvalue()
    schema, context, actions, estimates = feature_schema(V2)
    provenance = {"training": "experiments/cfc_v2_train.py:train",
                  "teacher": "experiments/cfc_v2_train.py:teacher,advance_teacher",
                  "training_source_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
                  "model_source_sha256": sha256((ROOT / "society" / "cfc.py").read_bytes()).hexdigest(),
                  "python": platform.python_version(), "torch": torch.__version__, "ncps": version("ncps"),
                  "numpy": np.__version__, "model_seed": 90371, "shuffle_seed": 81461,
                  "splits": {name: {"seed": seed, "paired_families": families, "trajectories": 2 * families}
                             for name, (seed, families) in SPLITS.items()},
                  "epochs": EPOCHS, "batch_size": BATCH, "learning_rate": LEARNING_RATE,
                  "loss": "centered utility MSE + 2.5 * synthetic mental target MSE",
                  "synthetic_teacher_fit": results}
    manifest = {"version": V2, "feature_schema": schema, "device": DEVICE, "context_features": context,
                "action_features": actions, "estimates": estimates, "hidden_size": HIDDEN,
                "parameters": sum(parameter.numel() for parameter in model.parameters()),
                "weights_sha256": sha256(weights).hexdigest(), "provenance": provenance}
    weights_path.write_bytes(weights)
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
