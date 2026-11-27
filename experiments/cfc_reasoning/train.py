"""Fit experimental life and game heads on fixed synthetic CPU datasets."""

import argparse
import json
import platform
from dataclasses import replace
from pathlib import Path
from random import Random
from time import perf_counter

import torch
from torch.nn import functional as F

from experiments import cfc_v2_train as social

from .freeze import digest
from .game import Game, Move, apply, encode, search
from .model import ARMS, OUTPUT_SCALE, LifeRanker, ThoughtRanker, parameter_count


TASK_SPLITS = {"train": (35713, 2400), "validation": (41737, 350), "synthetic_test": (64151, 350)}
TASK_EPOCHS = 15
TASK_BATCH = 192
LIFE_EPOCHS = 55


def worlds(split):
    seed, size = TASK_SPLITS[split]
    rng = Random(seed)
    for index in range(size):
        a, b, c, d, e = rng.sample((1, 2, 4, 8, 16), 5)
        family = index % 6
        left = rng.choice((2, 2, 3, 3, 4, 4, 4))
        stock = rng.choice((0, 2, 3, 5, 6) if split == "train" else (1, 4, 7))
        done = rng.choice((0, 0, 0, a, b, a | b))
        promised = rng.choice((0, 0, a, b, a | b, c | d)) & ~done
        goals = [0] * 5
        goals[c.bit_length() - 1] = rng.randint(4, 16)
        goals[d.bit_length() - 1] = rng.randint(2, 10)
        req_b = (0, a, 0, 0, a, e if split != "train" else 0)[family]
        req_c = (a | b, b, a, 0, a | b, b | e if split != "train" else b)[family]
        req_d = (a, 0, b, a | c, 0, c)[family]
        scheduled = None
        if family == 3:
            scheduled = Move("scheduled", requires=a | b, completes=c | d, rounds=2, uncertain=True)
        moves = [Move("idle"), Move("gather", gain=rng.randint(1, 4)),
                 Move("work-a", cost=rng.randint(0, 4), completes=a, once=a,
                      rounds=rng.choice((1, 3, 7, 15, 15, 15))),
                 Move("work-b", cost=rng.randint(0, 5), requires=req_b, completes=b, once=b),
                 Move("work-c", cost=rng.randint(0, 6), requires=req_c, completes=c, once=c,
                      rounds=rng.choice((3, 7, 15, 15))),
                 Move("work-d", cost=rng.randint(0, 5), requires=req_d, completes=d, once=d),
                 Move("other", cost=rng.randint(0, 3), gain=rng.randint(0, 4), reward=rng.randint(0, 5),
                      completes=e, once=e),
                 Move("income", reward=rng.randint(1, 4))]
        if family == 3:
            # In this layout the next rounds are reserved for the conditional specialist.
            moves = [replace(move, rounds=move.rounds & 1) if move.key != "idle" else move for move in moves]
        rng.shuffle(moves)
        game = Game(stock, left, done, promised, tuple(goals), tuple(moves), int(family in (2, 3)), scheduled)
        # Generate some consecutive decisions by simulating an actual observed first move.
        yield game
        if index % 4 == 0 and left > 2 and scheduled is None:
            opening = rng.choice([move for move in moves if move.key in game.menu()])
            stock, done = apply(opening, stock, done)
            yield replace(game, stock=stock, done=done, promised=promised & ~done, left=left - 1,
                          moves=tuple(replace(move, rounds=move.rounds >> 1) for move in moves))


def task_dataset(split):
    features, targets, menus = [], [], []
    for game in worlds(split):
        keys = game.menu()
        start = len(features)
        features.extend(encode(game, keys))
        menus.append((start, len(features)))
        depths = [search(game, depth, assume_eligible=True) for depth in range(1, 5)]
        if game.scheduled and game.scheduled.uncertain:
            # A synthetic expected reward averages both admissible eligibility hypotheses.
            unconfirmed = [search(game, depth) for depth in range(1, 5)]
            depths = [{key: (yes[key] + no[key]) / 2 for key in keys}
                      for yes, no in zip(depths, unconfirmed, strict=True)]
        targets.extend(tuple(row[key] / OUTPUT_SCALE for row in depths) for key in keys)
    return torch.tensor(features), torch.tensor(targets), menus


@torch.no_grad()
def task_metrics(model, data, steps):
    features, expected, menus = data
    predicted = torch.cat([model(batch, steps)[-1] for batch in features.split(512)])
    final = expected[:, -1]
    correct = sum(bool(final[i + int(predicted[i:j].argmax())] == final[i:j].max()) for i, j in menus)
    return {"menus": len(menus), "candidates": len(features), "top_agreement": correct / len(menus),
            "mae_points": float(F.l1_loss(predicted, final) * OUTPUT_SCALE)}


def fit_life(width, datasets):
    torch.manual_seed(90371)
    model = LifeRanker(width)
    optimizer = torch.optim.Adam(model.parameters(), lr=social.LEARNING_RATE)
    batches = torch.Generator().manual_seed(81461)
    train = datasets["train"]
    started = perf_counter()
    for _ in range(LIFE_EPOCHS):
        for indexes in torch.randperm(len(train[0]), generator=batches).split(social.BATCH):
            context, menus, targets, mental, gaps = (values[indexes] for values in train)
            hidden = context.new_zeros((len(context), width))
            scores, estimates = [], []
            for step in range(social.SEQUENCE):
                hidden = model.update(context[:, step], hidden, gaps[:, step])
                mind = model.psychology(hidden).sigmoid()
                score = model.terms(context[:, step], hidden, mind, menus[:, step]).sum(dim=-1)
                scores.append(score - score.mean(-1, keepdim=True))
                estimates.append(mind)
            loss = F.mse_loss(torch.stack(scores, dim=1), targets)
            loss += 2.5 * F.mse_loss(torch.stack(estimates, dim=1), mental)
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
    seconds = perf_counter() - started
    # The released metric function uses its module's fixed hidden width. Reuse it through a local forward pass.
    results = {}
    with torch.no_grad():
        for name, (context, menus, targets, mental, gaps) in datasets.items():
            hidden = context.new_zeros((len(context), width))
            scores, estimates = [], []
            for step in range(social.SEQUENCE):
                hidden = model.update(context[:, step], hidden, gaps[:, step])
                mind = model.psychology(hidden).sigmoid()
                score = model.terms(context[:, step], hidden, mind, menus[:, step]).sum(dim=-1)
                scores.append(score - score.mean(-1, keepdim=True))
                estimates.append(mind)
            predicted = torch.stack(scores, dim=1)
            results[name] = {"menus": targets.argmax(-1).numel(),
                             "top_agreement": float((predicted.argmax(-1) == targets.argmax(-1)).float().mean()),
                             "centered_utility_mae": float(F.l1_loss(predicted, targets)),
                             "mental_mae": float(F.l1_loss(torch.stack(estimates, dim=1), mental))}
    return model, {"seconds": seconds, "parameters": parameter_count(model), "splits": results}


def fit_task(width, steps, data):
    torch.manual_seed(68161)
    model = ThoughtRanker(width)
    optimizer = torch.optim.Adam(model.parameters(), lr=.003)
    rng = torch.Generator().manual_seed(279161)
    features, target, _ = data["train"]
    started = perf_counter()
    for epoch in range(TASK_EPOCHS):
        for ids in torch.randperm(len(features), generator=rng).split(TASK_BATCH):
            output = model(features[ids], steps)
            if steps == 1:
                loss = F.smooth_l1_loss(output[0], target[ids, -1], beta=.25)
            else:
                loss = F.smooth_l1_loss(output[:3], target[ids, :3].T, beta=.25)
                loss = .35 * loss + F.smooth_l1_loss(output[[3, 7, 15]], target[ids, -1].expand(3, -1), beta=.25)
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
        if (epoch + 1) % 5 == 0:
            print(f"Task width {width}, steps {steps}, epoch {epoch + 1}/{TASK_EPOCHS}", flush=True)
    seconds = perf_counter() - started
    return model, {"seconds": seconds, "parameters": parameter_count(model),
                   "splits": {name: task_metrics(model, dataset, steps) for name, dataset in data.items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True)
    torch.set_num_threads(1)
    torch.use_deterministic_algorithms(True)
    started = perf_counter()
    social_data = {name: social.trajectory_dataset(name) for name in ("train", "validation", "test")}
    task_data = {name: task_dataset(name) for name in TASK_SPLITS}
    report = {"torch": torch.__version__, "python": platform.python_version(), "threads": torch.get_num_threads(),
              "device": "cpu", "social_epochs": LIFE_EPOCHS, "task_epochs": TASK_EPOCHS,
              "dataset_seconds": perf_counter() - started, "life": {}, "task": {}}
    for width in (8, 32):
        model, outcome = fit_life(width, social_data)
        path = args.out / f"life-{width}.pt"
        torch.save(model.state_dict(), path)
        report["life"][width] = outcome | {"sha256": digest(path)}
        print(f"Life width {width} fitted in {outcome['seconds']:.2f}s", flush=True)
    for arm, (width, steps) in ARMS.items():
        model, outcome = fit_task(width, steps, task_data)
        path = args.out / f"task-{arm}.pt"
        torch.save(model.state_dict(), path)
        report["task"][arm] = outcome | {"sha256": digest(path)}
    report["seconds"] = perf_counter() - started
    (args.out / "training.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
