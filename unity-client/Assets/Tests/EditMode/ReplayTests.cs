using System.Collections;
using System.Collections.Generic;
using System.Linq;
using NUnit.Framework;
using UnityEditor;
using UnityEngine.TestTools;
using UnityEngine.EventSystems;
using UnityEngine.UI;
using UnityEngine;

namespace AISociety.Replay.Tests
{
    public class ReplayTests
    {
        [Test]
        public void CursorClampsAtBothEnds()
        {
            var cursor = new ReplayCursor(30);
            cursor.Seek(12);
            Assert.AreEqual(12, cursor.Index);
            cursor.Seek(50);
            Assert.AreEqual(29, cursor.Index);
            cursor.Seek(-10);
            Assert.AreEqual(0, cursor.Index);
        }

        [Test]
        public void LiveCursorFollowsSettledRoundsUntilBrowsingHistory()
        {
            var cursor = new ReplayCursor(0);
            cursor.Seek(0);
            Assert.AreEqual(-1, cursor.Index);
            cursor.Resize(2, followNewest: true);
            Assert.AreEqual(1, cursor.Index);
            cursor.Seek(0);
            cursor.Resize(4, followNewest: false);
            Assert.AreEqual(0, cursor.Index);
            cursor.Resize(5, followNewest: true);
            Assert.AreEqual(4, cursor.Index);
            cursor.Resize(0, followNewest: true);
            Assert.AreEqual(-1, cursor.Index);
        }

        [Test]
        public void LiveStatusCanPublishZeroRounds()
        {
            const string json = "{\"runId\":\"test\",\"state\":\"waiting\",\"maxRounds\":2,"
                + "\"replay\":{\"schemaVersion\":1,\"scenario\":\"Ashlands\",\"frames\":[]}}";
            var snapshot = LiveReplaySnapshot.Parse(json);
            Assert.AreEqual("waiting", snapshot.state);
            Assert.AreEqual(2, snapshot.maxRounds);
            Assert.IsEmpty(snapshot.replay.frames);
            Assert.AreEqual(0, snapshot.replay.FrameCount);
            Assert.IsFalse(snapshot.SupportsCommands);
            Assert.IsNull(snapshot.CreateCommand(null));
        }

        private const string CommandSnapshot = "{\"runId\":\"orchard\",\"state\":\"waiting\",\"phase\":\"player\","
            + "\"maxRounds\":3,\"commandVersion\":1,\"revision\":0,\"remainingCharges\":2,"
            + "\"replay\":{\"schemaVersion\":1,\"scenario\":\"Orchard Commons\",\"frames\":[],"
            + "\"initial\":{\"round\":0,\"active\":5,\"events\":[],\"factions\":[{\"id\":\"growers\"}],\"agents\":[]}},"
            + "\"options\":[{\"id\":\"planting-gift:shared-seed-table\",\"label\":\"Planting Gift\",\"cost\":2,"
            + "\"description\":\"Place two seed packets.\",\"effect\":{\"resourceType\":\"seed\",\"amount\":2,"
            + "\"targetId\":\"shared-seed-table\",\"targetLabel\":\"Shared seed table\",\"access\":\"public\"}}]}";

        [Test]
        public void DisconnectedAndPendingControlsRecoverOnTheSameService()
        {
            var client = new LiveReplayClient();
            var frame = new ReplayFrame { round = 1 };
            var data = new ReplayData { frames = new[] { frame } };
            var state = new LiveReplaySnapshot { runId = "test", revision = 1, replay = data,
                state = "waiting", phase = "player", commandVersion = 1 };
            Assert.IsFalse(client.CanAdvance);
            client.ReceiveSnapshot(state);
            Assert.IsTrue(client.CanAdvance);
            Assert.IsFalse(client.CanAuto);
            var step = state.CreateCommand(null);
            client.QueueAdvance(step);
            Assert.IsFalse(client.CanAdvance);
            state.state = "running";
            client.ReceiveSnapshot(state);
            client.Disconnect("Service offline");
            Assert.IsFalse(client.CanAdvance);
            Assert.AreEqual("Service offline", client.ConnectionError);
            Assert.AreSame(frame, client.Snapshot.replay.frames[0]);
            state.state = "error";
            state.canRetry = true;
            state.lastCommand = new LiveCommandStatus { commandId = step.commandId, status = "failed", error = "Model offline" };
            client.ReceiveSnapshot(state);
            Assert.AreEqual("Model offline", client.CommandError);
            Assert.IsTrue(client.CanAdvance);
            var retry = state.CreateCommand(null);
            Assert.AreNotEqual(step.commandId, retry.commandId);
            client.QueueAdvance(retry);
            client.ReceiveSnapshot(state);
            Assert.IsTrue(client.StartingRound);
            Assert.IsFalse(client.CanAdvance);
            Assert.IsNull(client.CommandError);
        }

        [Test]
        public void CfCTelemetryDisplaysCpuAndSeparateDecisionCounts()
        {
            var telemetry = JsonUtility.FromJson<LiveTelemetry>(
                "{\"backend\":\"cfc\",\"device\":\"cpu\",\"model\":\"cfc-v1\",\"modelChecked\":true," +
                "\"cfcDecisions\":14,\"recurrentUpdates\":20,\"npcDecisions\":9,\"calls\":0}");
            Assert.IsTrue(telemetry.modelChecked);
            Assert.AreEqual(14, telemetry.cfcDecisions);
            StringAssert.Contains("CfC · CPU · cfc-v1", telemetry.Details(false));
            StringAssert.Contains("CfC decisions / memory updates   14 / 20", telemetry.Details(false));
            StringAssert.Contains("LLM decision calls   0", telemetry.Details(false));
            StringAssert.Contains("程序 NPC 决策   9", telemetry.Details(true));
        }

        [Test]
        public void PendingProgressAndRecoveryUseOnlyTheLatestWindow()
        {
            var snapshot = new LiveReplaySnapshot { state = "waiting", phase = "player", commandVersion = 1,
                options = new[] { new LiveGrantOption { id = "test-option" } } };
            Assert.IsTrue(snapshot.AcceptsAdvance);
            Assert.IsTrue(string.IsNullOrEmpty(snapshot.telemetry?.stage));
            snapshot.telemetry = new LiveTelemetry { stage = "council", completed = 1, total = 3,
                backend = "ollama", model = "resident-test", councilModel = "leader-test",
                residentMeanSeconds = -1, councilMeanSeconds = -1 };
            snapshot.state = "running";
            Assert.IsFalse(snapshot.AcceptsAdvance);
            Assert.IsNull(snapshot.CreateCommand(null));
            Assert.AreEqual("Council decisions 1/3", snapshot.telemetry.StageLabel(false));
            StringAssert.Contains("议会", snapshot.telemetry.StageLabel(true));
            snapshot.telemetry.councilMode = "fast";
            StringAssert.Contains("Council leader-test (fast)", snapshot.telemetry.Details(false));
            snapshot.telemetry.councilMode = "think";
            StringAssert.Contains("Council leader-test (think)", snapshot.telemetry.Details(false));
            StringAssert.Contains("leader-test (think)", snapshot.telemetry.Details(false));
            StringAssert.Contains("— / —", snapshot.telemetry.Details(false));
            snapshot.state = snapshot.phase = snapshot.telemetry.stage = "error";
            Assert.AreEqual("Round failed", snapshot.telemetry.StageLabel(false));
            Assert.IsFalse(snapshot.AcceptsAdvance);
            snapshot.canRetry = true;
            Assert.IsTrue(snapshot.AcceptsAdvance);
            Assert.IsNotNull(snapshot.CreateCommand(null));
            Assert.IsNotNull(snapshot.CreateCommand(snapshot.options[0].id));
            snapshot.state = "finished";
            Assert.IsFalse(snapshot.AcceptsAdvance);
        }

        [Test]
        public void CommandSelectionUsesServerOptionsWithoutMapMarkers()
        {
            var snapshot = LiveReplaySnapshot.Parse(CommandSnapshot);
            Assert.IsTrue(snapshot.SupportsCommands);
            Assert.AreEqual(1, snapshot.replay.FrameCount);
            Assert.AreEqual(5, snapshot.replay.FrameAt(0).active);
            Assert.IsEmpty(snapshot.replay.FrameAt(0).events);
            var option = snapshot.options[0];
            var slots = SettlementLayout.CampSlots(snapshot.replay);
            Assert.IsTrue(slots.ContainsKey("growers"));
            Assert.IsFalse(slots.ContainsKey(option.effect.targetId));
            Assert.AreEqual("seed", option.effect.resourceType);
            Assert.AreEqual(2, option.cost);
            Assert.IsNull(snapshot.CreateCommand("missing"));

            var grant = snapshot.CreateCommand(option.id);
            Assert.AreEqual("grant", grant.action);
            Assert.AreEqual(option.id, grant.optionId);
            Assert.IsTrue(grant.Matches(snapshot));
            var wire = JsonUtility.FromJson<LiveAdvanceCommand>(JsonUtility.ToJson(grant));
            Assert.AreEqual("orchard", wire.runId);
            Assert.AreEqual(0, wire.expectedRevision);
            Assert.AreEqual(grant.commandId, wire.commandId);

            var pass = snapshot.CreateCommand(null);
            Assert.AreEqual("pass", pass.action);
            Assert.AreEqual("", pass.optionId);
            Assert.AreNotEqual(grant.commandId, pass.commandId);
            snapshot.runId = "new-run";
            Assert.IsFalse(grant.Matches(snapshot));
            snapshot.phase = "settling";
            Assert.IsNull(snapshot.CreateCommand(option.id));
        }

        [Test]
        public void DestinationsRequireDeclaredPowerAndMatchingSource()
        {
            var snapshot = new LiveReplaySnapshot { commandVersion = 1 };
            LiveGrantOption Option(string id, string power, string source) => new LiveGrantOption
            {
                id = id, powerId = power, effect = new LiveGrantEffect { sourceEventId = source }
            };
            Assert.IsEmpty(snapshot.Destinations("account", "first"));
            snapshot.options = new[] { Option("a", "account", "first"), Option("b", "account", "second"),
                Option("c", "account", "first"), Option("d", "hearing", null), Option("old-option", "", null) };
            Assert.IsEmpty(snapshot.Destinations(null, null));
            Assert.IsEmpty(snapshot.Destinations("account", null));
            Assert.IsEmpty(snapshot.Destinations("unavailable", null));
            CollectionAssert.AreEqual(new[] { "a", "c" }, snapshot.Destinations("account", "first").Select(o => o.id));
            Assert.AreEqual("b", snapshot.Destinations("account", "second").Single().id);
            Assert.AreEqual("d", snapshot.Destinations("hearing", null).Single().id);
            Assert.AreEqual("old-option", snapshot.Destinations("old-option", null).Single().id);
            snapshot.commandVersion = 0;
            Assert.IsEmpty(snapshot.Destinations("old-option", null));
        }

        [UnityTest]
        public IEnumerator StagePublicSiteInspectPassAndSeek()
        {
            yield return new EnterPlayMode();
            yield return null;
            var viewer = Object.FindFirstObjectByType<ReplayViewer>();
            var client = new LiveReplayClient();
            var snapshot = LiveReplaySnapshot.Parse(CommandSnapshot);
            snapshot.replay.initial.deaths = new string[0];
            snapshot.replay.initial.agents = new[] { new ReplayAgent { id = "Visitor", faction = "growers", health = 3 } };
            client.ReceiveSnapshot(snapshot);
            viewer.OpenLive(client);
            Button Control(string name) => viewer.GetComponentsInChildren<Button>().Single(b => b.name == name);
            bool Has(string name) => viewer.GetComponentsInChildren<Button>().Any(b => b.name == name);
            const string id = "planting-gift:shared-seed-table";
            Control("INFLUENCE").onClick.Invoke();
            Assert.IsFalse(Has("Destination " + id));
            Control("Power " + id).onClick.Invoke();
            Assert.IsTrue(Has("Destination " + id));
            Assert.IsFalse(Control("CONFIRM ADVANCE").interactable);
            Control("Shared seed table").onClick.Invoke();
            Assert.IsTrue(Control("CONFIRM ADVANCE").interactable);
            var refresh = LiveReplaySnapshot.Parse(CommandSnapshot);
            refresh.replay.initial.deaths = new string[0];
            client.ReceiveSnapshot(refresh);
            viewer.ApplyLiveSnapshot();
            Assert.IsTrue(Control("CONFIRM ADVANCE").interactable);
            Assert.IsFalse(client.StartingRound);
            Control("growers").onClick.Invoke();
            Assert.IsTrue(Control("PASS").interactable);
            Control("Visitor").onClick.Invoke();
            Assert.IsTrue(Control("PASS").interactable);
            Control("PASS").onClick.Invoke();
            Assert.IsTrue(client.StartingRound);
            Assert.AreEqual("pass", client.PendingAdvance.action);
            Assert.AreEqual("", client.PendingAdvance.optionId);
            Assert.IsFalse(Control("PASS").interactable);
            var next = LiveReplaySnapshot.Parse(CommandSnapshot);
            next.replay.initial.deaths = new string[0];
            var settled = LiveReplaySnapshot.Parse(CommandSnapshot).replay.initial;
            settled.round = 1;
            settled.deaths = new string[0];
            next.replay.frames = new[] { settled };
            next.revision = 1;
            next.lastCommand = new LiveCommandStatus { commandId = client.PendingAdvance.commandId, status = "settled" };
            client.ReceiveSnapshot(next);
            viewer.ApplyLiveSnapshot();
            Control("INFLUENCE").onClick.Invoke();
            Assert.IsTrue(Has("Power " + id));
            Assert.IsFalse(Has("Destination " + id));
            Assert.IsFalse(Control("CONFIRM ADVANCE").interactable);
            Assert.IsTrue(Control("PASS").interactable);
            Control("0").onClick.Invoke();
            Assert.IsFalse(Has("PASS"));
            Assert.IsFalse(Control("INFLUENCE").interactable);
            Control("1").onClick.Invoke();
            Assert.IsFalse(Has("PASS"));
            Control("LATEST").onClick.Invoke();
            Assert.IsTrue(Control("PASS").interactable);
            Control("Power " + id).onClick.Invoke();
            Control("Destination " + id).onClick.Invoke();
            Control("CONFIRM ADVANCE").onClick.Invoke();
            Assert.AreEqual("grant", client.PendingAdvance.action);
            Assert.AreEqual(id, client.PendingAdvance.optionId);
            Assert.AreEqual(1, client.PendingAdvance.expectedRevision);
            Assert.IsFalse(Control("PASS").interactable);
            Assert.IsFalse(Control("CONFIRM ADVANCE").interactable);
            var exhausted = LiveReplaySnapshot.Parse(CommandSnapshot);
            var last = LiveReplaySnapshot.Parse(CommandSnapshot).replay.initial;
            last.round = 2;
            last.deaths = new string[0];
            exhausted.replay.frames = new[] { settled, last };
            exhausted.revision = 2;
            exhausted.lastCommand = new LiveCommandStatus { commandId = client.PendingAdvance.commandId, status = "settled" };
            exhausted.options = new LiveGrantOption[0];
            client.ReceiveSnapshot(exhausted);
            viewer.ApplyLiveSnapshot();
            Control("INFLUENCE").onClick.Invoke();
            Assert.IsFalse(Has("Power " + id));
            Assert.IsFalse(Control("CONFIRM ADVANCE").interactable);
            Assert.IsTrue(Control("PASS").interactable);
            yield return new ExitPlayMode();
        }

        [Test]
        public void AccountSelectionKeepsRecordAudienceAndSourceFrame()
        {
            string json = CommandSnapshot.Replace("planting-gift:shared-seed-table", "account:E01234-R03")
                .Replace("\"resourceType\":\"seed\"", "\"kind\":\"verified_account\",\"sourceEventId\":\"E01234\",\"sourceRound\":1")
                .Replace("\"targetId\":\"shared-seed-table\"", "\"targetId\":\"R03\"");
            var snapshot = LiveReplaySnapshot.Parse(json);
            var option = snapshot.FindOption("account:E01234-R03");
            Assert.AreEqual("R03", option.effect.targetId);
            Assert.AreEqual("E01234", option.effect.sourceEventId);
            Assert.AreEqual(1, option.effect.sourceRound);
            Assert.AreEqual(option.id, snapshot.CreateCommand(option.id).optionId);
            Assert.AreEqual(-1, snapshot.replay.FindEvidenceFrame(0, "E01234"));
        }

        [Test]
        public void ChapterSetupUsesLocalizedAuthoredQuestionAndExactCommandFields()
        {
            string json = CommandSnapshot.Insert(1, "\"chapterVersion\":1,\"canRestart\":true,\"questionId\":\"orchard-question\","
                + "\"questions\":[{\"id\":\"orchard-question\",\"label\":\"Stay independent?\",\"labelZh\":\"保持独立？\"}],"
                + "\"chapter\":{\"findings\":[]},");
            var snapshot = LiveReplaySnapshot.Parse(json);
            Assert.IsTrue(snapshot.SupportsChapter);
            Assert.IsFalse(snapshot.HasLegacy);
            Assert.IsFalse(snapshot.HasPreviousLegacy);
            Assert.AreEqual("保持独立？", snapshot.questions[0].Label(true));
            Assert.AreEqual("Stay independent?", snapshot.questions[0].Label(false));
            Assert.IsNull(snapshot.CreateNewRun(17, "missing"));
            Assert.IsNull(snapshot.CreateKeep("none"));
            var restart = snapshot.CreateNewRun(int.MinValue, snapshot.questionId);
            string wire = JsonUtility.ToJson(restart);
            StringAssert.DoesNotContain("entryId", wire);
            var decoded = JsonUtility.FromJson<LiveNewRunCommand>(wire);
            Assert.AreEqual(int.MinValue, decoded.seed);
            Assert.AreEqual(snapshot.questionId, decoded.questionId);
            Assert.IsTrue(decoded.Matches(snapshot));
            Assert.Throws<System.ArgumentException>(() => LiveReplaySnapshot.Parse(json.Replace("\"waiting\"", "\"running\"")
                .Replace("\"player\"", "\"settling\"")));
        }

        [Test]
        public void EndingLinksToExactReplayFrameAndKeepsPriorRunIdentity()
        {
            const string json = "{\"runId\":\"current\",\"state\":\"finished\",\"phase\":\"finished\","
                + "\"commandVersion\":1,\"chapterVersion\":1,\"canRestart\":true,\"revision\":1,\"maxRounds\":1,\"options\":[],"
                + "\"questionId\":\"outsiders\",\"questions\":[{\"id\":\"outsiders\"}],"
                + "\"chapter\":{\"survivors\":[\"R01\"],\"organizations\":[],\"entries\":[{\"id\":\"none\"},{\"id\":\"E01\"}],"
                + "\"findings\":[{\"round\":1,\"eventId\":\"E01\"}]},"
                + "\"previousLegacy\":{\"runId\":\"prior\",\"entry\":{\"id\":\"E01\",\"evidence\":{\"text\":\"Prior deed\"}}},"
                + "\"replay\":{\"scenario\":\"Test\",\"schemaVersion\":1,"
                + "\"initial\":{\"events\":[],\"factions\":[],\"agents\":[{\"id\":\"R01\"}]},"
                + "\"frames\":[{\"round\":1,\"events\":[{\"id\":\"E01\",\"text\":\"Current deed\"}],\"agents\":[]}]}}";
            var snapshot = LiveReplaySnapshot.Parse(json);
            Assert.IsTrue(snapshot.HasPreviousLegacy);
            Assert.IsFalse(snapshot.HasLegacy);
            Assert.AreEqual("Prior deed", snapshot.previousLegacy.entry.evidence.text);
            var finding = snapshot.chapter.findings[0];
            int frame = snapshot.replay.FindEvidenceFrame(finding.round, finding.eventId);
            Assert.AreEqual(1, frame);
            Assert.AreEqual("Current deed", snapshot.replay.FrameAt(frame).events[0].text);
            Assert.AreEqual(-1, snapshot.replay.FindEvidenceFrame(0, finding.eventId));
            Assert.AreEqual(0, snapshot.replay.FindEvidenceFrame(0, "R01"));
            Assert.IsNull(snapshot.CreateKeep("unrecorded"));
            var keep = snapshot.CreateKeep("none");
            Assert.AreEqual("none", keep.entryId);
            Assert.AreEqual("current", keep.runId);
            Assert.IsTrue(keep.Matches(snapshot));
            StringAssert.DoesNotContain("questionId", JsonUtility.ToJson(keep));
        }

        [Test]
        public void SettledReceiptResolvesEventInItsOwnFrame()
        {
            string json = "{\"runId\":\"orchard\",\"state\":\"finished\",\"phase\":\"finished\","
                + "\"commandVersion\":1,\"revision\":1,\"remainingCharges\":0,\"maxRounds\":1,\"options\":[],"
                + "\"replay\":{\"scenario\":\"Orchard Commons\",\"schemaVersion\":1,\"initial\":{\"events\":[],\"factions\":[],\"agents\":[]},"
                + "\"frames\":[{\"round\":1,\"receipt\":{\"revision\":1,\"commandId\":\"test\",\"eventId\":\"E00001\",\"cost\":2},"
                + "\"events\":[{\"id\":\"E00001\",\"kind\":\"player_grant\",\"phase\":\"intervention\"}]}]}}";
            var replay = LiveReplaySnapshot.Parse(json).replay;
            Assert.AreEqual(2, replay.FrameCount);
            Assert.IsEmpty(replay.FrameAt(0).events);
            var settled = replay.FrameAt(1);
            Assert.IsTrue(settled.HasReceipt);
            Assert.AreEqual(settled.receipt.eventId, settled.events[0].id);
            Assert.AreEqual("intervention", settled.events[0].phase);
            Assert.AreEqual(2, settled.receipt.cost);
            Assert.Throws<System.ArgumentException>(() => LiveReplaySnapshot.Parse(json.Replace("\"revision\":1", "\"revision\":2")));
        }

        [Test]
        public void LiveStatusUsesArchiveSchemaAndKeepsFramesOnError()
        {
            var asset = Resources.Load<TextAsset>("Replay/ashlands");
            string json = "{\"runId\":\"test\",\"state\":\"error\",\"error\":\"Worker failed\",\"maxRounds\":999,\"replay\":"
                + asset.text + "}";
            var snapshot = LiveReplaySnapshot.Parse(json);
            Assert.AreEqual("error", snapshot.state);
            Assert.AreEqual("Worker failed", snapshot.error);
            Assert.AreEqual(1, snapshot.replay.frames[0].round);
            Assert.IsNotEmpty(snapshot.replay.frames[0].summary.headline);
            Assert.IsNotEmpty(snapshot.replay.frames[0].summaryZh.headline);
            Assert.Throws<System.ArgumentException>(() => LiveReplaySnapshot.Parse("{}"));
        }

        [Test]
        public void ExportedReplayContainsOrderedFramesAndEvidence()
        {
            var asset = Resources.Load<TextAsset>("Replay/ashlands");
            Assert.IsNotNull(asset);
            var replay = JsonUtility.FromJson<ReplayData>(asset.text);
            Assert.AreEqual(1, replay.schemaVersion);
            Assert.Greater(replay.frames.Length, 0);
            Assert.AreEqual(replay.frames.Length, replay.FrameCount);
            Assert.IsFalse(replay.HasInitial);
            Assert.IsFalse(replay.FrameAt(0).HasReceipt);
            Assert.AreEqual(1, replay.FrameAt(0).round);
            for (int i = 0; i < replay.frames.Length; i++)
            {
                Assert.AreEqual(i + 1, replay.frames[i].round);
                Assert.IsNotNull(replay.frames[i].agents);
                Assert.IsNotNull(replay.frames[i].events);
            }
            Assert.IsNotEmpty(replay.frames[0].summary.headline);
        }

        [Test]
        public void MapLayoutPreservesStableCampSlotsAndResourceCounts()
        {
            var replay = JsonUtility.FromJson<ReplayData>(Resources.Load<TextAsset>("Replay/ashlands").text);
            var slots = SettlementLayout.CampSlots(replay);
            Assert.AreNotEqual(slots["independent"], slots["F-MUTUAL"]);
            Assert.AreNotEqual(
                SettlementLayout.ResidentPosition(slots["independent"], 0),
                SettlementLayout.ResidentPosition(slots["F-MUTUAL"], 0));
            foreach (var frame in replay.frames)
            {
                Assert.AreEqual(frame.resources, System.Array.FindAll(frame.points,
                    p => p.status == "active" || p.status == "new").Length);
                foreach (var agent in frame.agents)
                    Assert.IsTrue(slots.ContainsKey(agent.endFaction));
            }
            Assert.AreEqual("independent", System.Array.Find(replay.frames[0].agents, a => a.id == "R19").faction);
            Assert.AreEqual("F-MUTUAL", System.Array.Find(replay.frames[0].agents, a => a.id == "R19").endFaction);
        }

        [Test]
        public void SettlementPrefabsUseFullIconTexture()
        {
            foreach (string name in new[] { "District", "Resident", "Resource" })
            {
                var prefab = Resources.Load<GameObject>($"Settlement/{name}");
                Assert.IsNotNull(prefab, name);
                Assert.AreEqual(new Rect(0, 0, 1, 1), prefab.GetComponentInChildren<RawImage>().uvRect, name);
            }
        }

        [Test]
        public void DisplayLabelsFallBackToRecordedNamesThenIds()
        {
            var replay = new ReplayData { displayLabels = new[]
            {
                new ReplayDisplayLabel { id = "group", en = "Changed English name" },
                new ReplayDisplayLabel { id = "trait", zh = "体恤" }
            } };
            Assert.AreEqual("Changed English name", replay.Label("group", true, "Original"));
            Assert.AreEqual("Recorded English", replay.Label("unnamed", true, "Recorded English"));
            Assert.AreEqual("trait", replay.Label("trait", false));
            Assert.AreEqual("体恤", replay.Label("trait", true));
            Assert.AreEqual("unknown", replay.Label("unknown", true));
        }

        [UnityTest]
        public IEnumerator EstuarySelectionAndSeekUseRecordedFrames()
        {
            yield return new EnterPlayMode();
            yield return null;
            Selection.activeObject = AssetDatabase.LoadAssetAtPath<TextAsset>("Assets/Tests/EditMode/Fixtures/Estuary.json");
            Assert.IsTrue(EditorApplication.ExecuteMenuItem("AI Society/Preview selected replay"));
            // The preview rebuilds the Canvas and ScrollRect; let Unity register the new graphics.
            yield return null;
            var viewer = Object.FindFirstObjectByType<ReplayViewer>();
            Button Control(string name) => viewer.GetComponentsInChildren<Button>().Single(b => b.name == name);
            SettlementMarker Marker(string id) => viewer.GetComponentsInChildren<SettlementMarker>().Single(m => m.EntityId == id);
            bool Shows(string text) => viewer.GetComponentsInChildren<Text>().Any(t => t.text.Contains(text));

            Assert.IsTrue(Control("LIVE").interactable);
            Control("Live setup").onClick.Invoke();
            Assert.IsTrue(Shows("python run_ashlands_live.py"));
            Assert.IsTrue(Control("Copy").interactable);
            Control("Close").onClick.Invoke();
            yield return null;

            IEnumerator ClickMarker(string id)
            {
                // UI rebuilds register their graphics on the following Canvas updates.
                // Require a genuine topmost hit, even when the Game view is docked/resized.
                var marker = Marker(id);
                var pointer = new PointerEventData(EventSystem.current);
                var hits = new List<RaycastResult>();
                float deadline = Time.realtimeSinceStartup + 2f;
                do
                {
                    Canvas.ForceUpdateCanvases();
                    pointer.position = RectTransformUtility.WorldToScreenPoint(null,
                        marker.transform.TransformPoint(new Vector3(10, -10)));
                    hits.Clear();
                    EventSystem.current.RaycastAll(pointer, hits);
                    if (hits.Count > 0 && hits[0].gameObject.GetComponentInParent<SettlementMarker>() == marker)
                        break;
                    yield return null;
                } while (Time.realtimeSinceStartup < deadline);
                Assert.IsNotEmpty(hits, $"{id} at {pointer.position} ({Screen.width}x{Screen.height})");
                Assert.AreSame(marker, hits[0].gameObject.GetComponentInParent<SettlementMarker>(), id);
                marker.OnPointerClick(pointer);
            }

            Assert.AreEqual(5, viewer.GetComponentsInChildren<SettlementMarker>().Count(m => m.GetComponent<RectTransform>().sizeDelta.x == 416));
            Assert.IsNotNull(Marker("weavers").transform.Find("Icon").GetComponent<RawImage>().texture);
            yield return ClickMarker("weavers");
            yield return null;
            Assert.IsTrue(Shows("Food reserve"));
            Control("EN").onClick.Invoke();
            yield return null;
            Assert.IsTrue(Shows("河口织工会"));
            Marker("R05").GetComponentInParent<ScrollRect>().verticalNormalizedPosition = 0;
            yield return null;
            yield return ClickMarker("R05");
            yield return null;
            Assert.IsTrue(Shows("体恤"));
            Assert.IsTrue(Shows("独立居民"));
            Control("NEXT >").onClick.Invoke();
            yield return null;
            Canvas.ForceUpdateCanvases();
            Marker("P001").GetComponentInParent<ScrollRect>().verticalNormalizedPosition = 1;
            yield return null;
            yield return ClickMarker("P001");
            yield return null;
            Control("ROUND 1 · E00001").onClick.Invoke();
            Assert.IsTrue(Shows("事件记录"));
            Control("NEXT >").onClick.Invoke();
            yield return null;
            yield return ClickMarker("P002");
            yield return null;
            Control("ROUND 2 · E00008").onClick.Invoke();
            Assert.IsTrue(Shows("E00008"));
            Control("1").onClick.Invoke();
            Assert.IsFalse(Shows("E00008"));
            Assert.IsFalse(Shows("P002"));
            Assert.IsEmpty(viewer.GetComponentsInChildren<SettlementMotion>());
            Assert.IsEmpty(viewer.GetComponentsInChildren<SettlementReveal>());
            yield return new ExitPlayMode();
        }

        [Test]
        public void DenseCampLayoutKeepsResidentsInsideDistrict()
        {
            var origin = SettlementLayout.CampOrigin(0);
            var final = SettlementLayout.ResidentPosition(0, 23, 24) - origin;
            Assert.LessOrEqual(final.x + 67 * SettlementLayout.ResidentScale(24), 416);
            Assert.LessOrEqual(final.y + 26 * SettlementLayout.ResidentScale(24), 208);
        }
    }
}
