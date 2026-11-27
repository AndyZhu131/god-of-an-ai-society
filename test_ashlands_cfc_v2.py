"""Regression tests for the opt-in CfC v2 boundary and experience policy."""

import json
import os
import unittest
from collections import Counter
from contextlib import redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from agents import AgentHarness, Decision
from run_ashlands import main as batch_main
from scenarios.ashlands.cfc_policy import CfCPolicy, candidates_for, context_for, decision_round
from scenarios.ashlands.engine import AshlandsWorld
from scenarios.ashlands.experience import DEFAULT_V2_EXPERIENCE
from scenarios.ashlands.factions import FACTIONS
from scenarios.ashlands.interventions import settle_grant
from scenarios.ashlands.resource_points import RESOURCE_POINTS
from society.characters import Memory, Relationship
from society.decision_features import ActionCandidate, EVIDENCE_FEATURES, V1, V2, V2_ACTION, V2_CONTEXT


def world_for(count):
    world = AshlandsWorld(count, 61, experience_policy=DEFAULT_V2_EXPERIENCE)
    for person in world.residents.values():
        person.template = replace(person.template, adaptability=1.0,
                                  traits=person.template.traits.with_values(
                                      {"compassion": .4, "generosity": .2, "integrity": 1.2}))
        person.traits = person.template.traits
    return world


def scripted(choices):
    return lambda turn: Decision(choices.get(turn.resident_id, "wait"))


def group(world, members, *, reserve=10, policy="members"):
    world.groups["group"] = {"members": list(members), "reserve": reserve,
                             "reserve_policy": policy, "public_aid": 0, "name": "Reserve Group"}
    for resident in members:
        world.residents[resident].group_ids = ["group"]
        world.affiliation[resident]["group"] = .7


class ExperienceV2Tests(unittest.TestCase):
    def test_actual_simultaneous_gifts_apply_once_preserve_core_and_keep_relationships(self):
        world = world_for(20)
        recipient = world.residents["R01"]
        world.stock["R01"]["food"] = 1
        gifts = {key: "share:R01" for key in world.active() if key != "R01"}
        pre = world.decision_observations()["R01"]
        world.advance(scripted(gifts), on_settlement=lambda: self.assertEqual(recipient.traits.generosity, .2))
        self.assertEqual(world.report()["event_counts"]["aid"], 19)
        changes = [e for e in world.events if e["kind"] == "personality_change" and e["actor"] == "R01"]
        self.assertEqual(Counter(e["target"] for e in changes), {"generosity": 1, "compassion": 1})
        self.assertEqual((recipient.template.traits.generosity, recipient.traits.generosity), (.2, .28))
        self.assertEqual(recipient.traits.integrity, 1.2)
        self.assertEqual(recipient.relationships["R02"], Relationship(.15, .25))
        self.assertEqual(world.residents["R02"].relationships["R01"].affinity, .05)
        self.assertEqual(world.residents["R02"].traits.generosity, .2)
        after = world.decision_observations()["R01"]
        self.assertEqual(pre.current_traits, pre.baseline_traits)
        self.assertEqual(after.baseline_traits, pre.baseline_traits)
        self.assertEqual(after.current_traits[1], .28)
        self.assertEqual(after.evidence[EVIDENCE_FEATURES.index("direct_positive")], 1)

    def test_public_relief_has_direct_and_less_powerful_observed_effects(self):
        world = world_for(4)
        group(world, ["R04"], policy="open")
        world.stock["R01"]["food"] = 0
        world.advance(scripted({}))
        direct, witness, member = (world.residents[key].traits for key in ("R01", "R02", "R04"))
        self.assertGreater(direct.compassion, member.compassion)
        self.assertGreater(member.compassion, witness.compassion)
        self.assertGreater(witness.compassion, .4)
        self.assertEqual((direct.integrity, witness.integrity), (1.2, 1.2))
        self.assertGreater(world.experience_evidence["R01"][0], world.experience_evidence["R02"][2])

    def test_private_breaches_lower_integrity_and_honored_charter_can_reverse_them(self):
        world = world_for(4)
        group(world, ["R01", "R02", "R03"])
        for _ in range(3):
            world.stock["R02"]["food"] = 4
            world.stock["R01"]["food"] = 3
            world.advance(scripted({"R02": "withdraw"}))
        injured = world.residents["R01"]
        self.assertLess(injured.traits.integrity, 1.1)
        self.assertEqual(injured.traits.generosity, .2)
        self.assertEqual(world.residents["R04"].traits.integrity, 1.2)
        self.assertEqual(world.experience_evidence["R04"][-1], 0)
        self.assertLess(injured.relationships["R02"].trust, 0)
        before = injured.traits.integrity
        world.stock["R01"]["food"] = 0
        world.stock["R01"]["energy"] = 4
        world.advance(scripted({}))
        self.assertGreater(injured.traits.integrity, before)
        self.assertEqual(injured.template.traits.integrity, 1.2)

    def test_adaptability_core_anchor_and_upper_bound(self):
        changes = {}
        for adaptability in (.25, 1.0):
            world = world_for(2)
            learner = world.residents["R01"]
            learner.template = replace(learner.template, adaptability=adaptability)
            for _ in range(6):
                world.stock["R01"] = {"food": 1, "energy": 4}
                world.stock["R02"] = {"food": 4, "energy": 4}
                # Restore the same social tie to isolate trait anchoring across rounds.
                learner.relationships.clear()
                world.advance(scripted({"R02": "share:R01"}))
            changes[adaptability] = learner.traits.generosity
            rises = [e["details"]["after"] - e["details"]["before"] for e in world.events
                     if e["kind"] == "personality_change" and e["target"] == "generosity"]
            self.assertLess(rises[-1], rises[0])
            self.assertLessEqual(max(rises), .08 * adaptability + 1e-12)
            self.assertEqual(learner.template.traits.generosity, .2)
        self.assertGreater(changes[1.0], changes[.25] + .2)
        learner.traits = learner.traits.with_values({"generosity": 1.99})
        world.stock["R01"]["food"] = 1
        world.stock["R02"]["food"] = 4
        world.advance(scripted({"R02": "share:R01"}))
        self.assertEqual(learner.traits.generosity, 2.0)

    def test_claims_and_newcomers_cannot_inherit_private_experience(self):
        config = RESOURCE_POINTS.with_name("resource_points_pressure.json")
        world = AshlandsWorld(20, 61, factions=FACTIONS, resources=config, experience_policy=DEFAULT_V2_EXPERIENCE)
        for _ in range(3):
            world.stock["R01"]["food"] = 4
            world.stock["R02"]["food"] = 1

            def setup(current):
                event = current.emit("aid", "R01", "R02", "Private aid.", audience=("R01", "R02"))
                current.residents["R03"].memories.extend((
                    Memory(event, "Unverified account.", current.tick, source="claim", speaker_id="R02"),
                    Memory(event, "Duplicate observation.", current.tick, source="claim", speaker_id="R02")))

            world.advance(scripted({}), round_setup=setup)
        self.assertEqual(world.experience_evidence["R03"][2], 0)
        arrivals = [e["target"] for e in world.events if e["kind"] == "new_resident" and e["round"] == 3]
        self.assertTrue(arrivals)
        observations = world.decision_observations()
        for newcomer in arrivals:
            self.assertNotIn(newcomer, world.experience_evidence)
            self.assertEqual(observations[newcomer].evidence, (0,) * 6)
            self.assertEqual(observations[newcomer].current_traits, observations[newcomer].baseline_traits)
            self.assertEqual(observations[newcomer].relationships, ())

    def test_verified_private_aid_account_is_new_witness_evidence_after_settlement(self):
        world = world_for(3)
        world.stock["R02"]["food"] = 1
        world.advance(scripted({"R01": "share:R02"}))
        source = next(e for e in world.events if e["kind"] == "aid")
        before = world.decision_observations()["R03"]
        effect = {"kind": "verified_account", "targetId": "R03", "sourceEventId": source["id"],
                  "sourceRound": source["round"], "fact": source["text"]}

        def deliver(working):
            result = settle_grant(working, {"id": "private-record", "effect": effect, "cost": 1}, "command")
            memories = working.residents["R03"].memories
            memories.append(memories[-1])
            return result

        world.advance(scripted({}), round_setup=deliver)
        after = world.decision_observations()["R03"]
        self.assertEqual(before.evidence[2], 0)
        self.assertEqual(after.evidence[0], 0)
        self.assertEqual(after.evidence[2], .25)
        self.assertAlmostEqual(after.current_traits[1] - before.current_traits[1], .02)
        self.assertEqual(world.experience_evidence["R01"][2], 0)


class RankerV2Tests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows can briefly lock the published report.")
    def test_opt_in_batch_retries_windows_report_replacement(self):
        original_replace = os.replace
        failures = []
        with TemporaryDirectory() as folder:
            target = Path(folder, "report.json")

            def locked_report(source, destination):
                if destination == target and len(failures) < 8:
                    failures.append(destination)
                    raise PermissionError("Windows sharing violation fixture")
                return original_replace(source, destination)

            with (redirect_stdout(StringIO()), patch("run_ashlands.os.replace", side_effect=locked_report),
                  patch("run_ashlands.sleep"), patch("run_ashlands.OllamaPolicy", side_effect=AssertionError)):
                status = batch_main(["--backend", "cfc", "--cfc-version", V2, "--experience-policy",
                                     str(DEFAULT_V2_EXPERIENCE), "--rounds", "2", "--out", str(target), "--no-view"])
            self.assertEqual(status, 0)
            self.assertEqual(len(failures), 8)
            report = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(report["cfc"]["model"]["version"], V2)
            self.assertEqual(report["cfc"]["llm_decision_calls"], 0)
            self.assertEqual(len(report["rounds"]), 2)

    def test_late_arrival_same_first_state_at_any_colony_age(self):
        frozen = world_for(2).decision_observations()["R01"]
        memory = CfCPolicy(version=V2).memory
        memory.observe("early", context_for("early", 1, frozen, V2))
        memory.observe("late", context_for("late", 80, frozen, V2))
        self.assertEqual(memory.states["early"].hidden.tolist(), memory.states["late"].hidden.tolist())
        self.assertIsNot(memory.states["early"].hidden, memory.states["late"].hidden)

    def test_candidate_relationships_are_directed_frozen_and_neutral_when_missing(self):
        world = world_for(4)
        for key in ("R02", "R03", "R04"):
            world.stock[key]["food"] = 1
        world.residents["R01"].relationships["R03"] = Relationship(.7, .5, ("observed-agreement",))
        world.residents["R02"].relationships["R01"] = Relationship(.9, .9)
        frozen = world.decision_observations()["R01"]
        world.residents["R01"].relationships["R04"] = Relationship(.9, .9)
        turn = world.observation("R01")
        rows = {candidate.action_id: dict(zip(V2_ACTION, candidate.features))
                for candidate in candidates_for(turn, V2, frozen)}
        self.assertEqual(rows["share:R02"], rows["share:R04"])
        self.assertEqual(rows["share:R02"]["target_trust"], 0)
        self.assertEqual(rows["share:R03"]["target_trust"], .7)
        self.assertEqual(rows["share:R03"]["target_affinity"], .5)
        self.assertEqual(rows["share:R03"]["target_obligation"], 1)
        resident_context = context_for("R01", 1, frozen, V2)
        self.assertEqual(dict(zip(V2_CONTEXT, resident_context.features))["current_generosity"], .1)
        policy = CfCPolicy(version=V2)
        policy.memory.observe("R01", resident_context)
        candidates = tuple(candidates_for(turn, V2, frozen))
        first = policy.memory.rank("R01", resident_context, candidates)
        self.assertEqual(first, policy.memory.rank("R01", resident_context, reversed(candidates)))
        self.assertIn(first[0], {action.id for action in turn.actions})
        with self.assertRaisesRegex(ValueError, "frozen card"):
            tuple(candidates_for(replace(turn, actions=turn.actions[:-1]), V2, frozen))
        with self.assertRaisesRegex(ValueError, "schema"):
            policy.memory.rank("R01", resident_context, [ActionCandidate.from_effects("wait", version=V1)])
        with self.assertRaisesRegex(ValueError, "schema"):
            policy.memory.observe("R02", context_for("R02", 1, frozen, V1))

    def test_checkpoint_reload_exact_and_cross_version_error(self):
        original, replay = (world_for(6) for _ in range(2))
        policy, restored = (CfCPolicy(version=V2) for _ in range(2))
        for _ in range(6):
            harness = AgentHarness(policy)
            with decision_round(original, harness):
                original.advance(harness)
            replay.advance(scripted({trace.turn.resident_id: trace.decision.action_id for trace in harness.traces}))
        self.assertEqual(original.report(), replay.report())
        with TemporaryDirectory() as folder:
            path = Path(folder, "v2.json")
            policy.save_state(original, path)
            before = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(before["state_version"], 2)
            restored.load_state(replay, path)
            with self.assertRaisesRegex(ValueError, "checkpoint version"):
                CfCPolicy().load_state(replay, path)
            self.assertEqual(restored.memory.export(), policy.memory.export())
            plain = AshlandsWorld(3)
            plain_policy = CfCPolicy()
            legacy = Path(folder, "v1.json")
            plain_policy.save_state(plain, legacy)
            with self.assertRaisesRegex(ValueError, "checkpoint version"):
                restored.load_state(replay, legacy)
        for world, ranker in ((original, policy), (replay, restored)):
            harness = AgentHarness(ranker)
            with decision_round(world, harness):
                world.advance(harness)
        self.assertEqual(original.report(), replay.report())
        self.assertEqual(restored.memory.export(), policy.memory.export())

    def test_experience_config_validation_and_checkpoint_fingerprint(self):
        config = json.loads(DEFAULT_V2_EXPERIENCE.read_text(encoding="utf-8"))
        with TemporaryDirectory() as folder:
            path = Path(folder, "different-policy.json")
            path.write_text(json.dumps({**config, "round_cap": 1}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Invalid Ashlands"):
                AshlandsWorld(2, experience_policy=path)
            path.write_text(json.dumps({**config, "step": .04}), encoding="utf-8")
            revised = AshlandsWorld(2, experience_policy=path)
            world = AshlandsWorld(2, experience_policy=DEFAULT_V2_EXPERIENCE)
            policy = CfCPolicy(version=V2)
            state = Path(folder, "state.json")
            policy.save_state(world, state)
            with self.assertRaisesRegex(ValueError, "does not belong"):
                policy.load_state(revised, state)
            with self.assertRaisesRegex(ValueError, "before the first round"):
                world.configure_experience(path)


if __name__ == "__main__":
    unittest.main()
