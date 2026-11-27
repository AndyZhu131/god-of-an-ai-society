using System;
using System.Collections;
using System.Linq;
using System.Text;
using UnityEngine;
using UnityEngine.Networking;

[assembly: System.Runtime.CompilerServices.InternalsVisibleTo("AISociety.Replay.Tests")]

namespace AISociety.Replay
{
    [Serializable] public sealed class LiveReplaySnapshot
    {
        public string runId, state, error, phase, questionId, restartId;
        public int maxRounds, commandVersion, revision, remainingCharges, chapterVersion;
        public bool canRestart, canRetry;
        public LiveTelemetry telemetry;
        public bool AcceptsAdvance => state == "waiting" || (state == "error" && SupportsCommands && canRetry);
        public ReplayData replay;
        public LiveGrantOption[] options;
        public LiveCommandStatus lastCommand;
        public LiveQuestion[] questions;
        public LiveChapter chapter;
        public LiveKeepsake legacy, previousLegacy;
        public bool SupportsCommands => commandVersion == 1;
        public bool SupportsChapter => chapterVersion == 1;
        public bool HasLegacy => legacy != null && legacy.runId == runId && !string.IsNullOrEmpty(legacy.entry?.id);
        public bool HasPreviousLegacy => !string.IsNullOrEmpty(previousLegacy?.runId) &&
            previousLegacy.runId != runId && !string.IsNullOrEmpty(previousLegacy.entry?.id);

        public LiveNewRunCommand CreateNewRun(int seed, string question)
        {
            if (!SupportsChapter || !canRestart || !questions.Any(item => item.id == question))
                return null;
            return new LiveNewRunCommand
            {
                runId = runId, expectedRevision = revision, commandId = Guid.NewGuid().ToString("N"),
                seed = seed, questionId = question
            };
        }

        public LiveKeepCommand CreateKeep(string entry)
        {
            if (!SupportsChapter || state != "finished" || HasLegacy ||
                chapter.entries?.Any(item => item.id == entry) != true)
                return null;
            return new LiveKeepCommand
            {
                runId = runId, expectedRevision = revision, commandId = Guid.NewGuid().ToString("N"), entryId = entry
            };
        }

        public LiveGrantOption FindOption(string id) =>
            string.IsNullOrEmpty(id) ? null : options?.FirstOrDefault(option => option.id == id);

        internal LiveGrantOption[] Destinations(string power, string source)
        {
            if (!SupportsCommands || string.IsNullOrEmpty(power) || options == null)
                return Array.Empty<LiveGrantOption>();
            return options.Where(option => option.PowerKey == power &&
                (option.effect.sourceEventId ?? "") == (source ?? "")).ToArray();
        }

        public LiveAdvanceCommand CreateCommand(string optionId)
        {
            if (!SupportsCommands || !AcceptsAdvance || (state == "waiting" && phase != "player") ||
                (optionId != null && FindOption(optionId) == null))
                return null;
            return new LiveAdvanceCommand
            {
                runId = runId, expectedRevision = revision, commandId = Guid.NewGuid().ToString("N"),
                action = optionId == null ? "pass" : "grant", optionId = optionId ?? ""
            };
        }

        public static LiveReplaySnapshot Parse(string json)
        {
            var snapshot = JsonUtility.FromJson<LiveReplaySnapshot>(json);
            if (string.IsNullOrEmpty(snapshot?.runId) || snapshot.replay?.schemaVersion != 1 ||
                string.IsNullOrEmpty(snapshot.replay.scenario) || snapshot.replay.frames == null ||
                snapshot.maxRounds < 1 || snapshot.replay.frames.Length > snapshot.maxRounds ||
                (snapshot.state != "waiting" && snapshot.state != "running" &&
                 snapshot.state != "finished" && snapshot.state != "error"))
                throw new ArgumentException("Invalid live replay response.");
            if (snapshot.commandVersion != 0 && (!snapshot.SupportsCommands ||
                snapshot.revision != snapshot.replay.frames.Length || !snapshot.replay.HasInitial ||
                snapshot.remainingCharges < 0 || snapshot.options == null ||
                snapshot.options.Any(option => option?.effect == null || string.IsNullOrEmpty(option.id) ||
                    option.cost < 1 || option.cost > snapshot.remainingCharges) ||
                snapshot.phase != (snapshot.state == "waiting" ? "player" :
                    snapshot.state == "running" ? "settling" : snapshot.state)))
                throw new ArgumentException("Invalid live intervention state.");
            if (snapshot.chapterVersion != 0 && (!snapshot.SupportsChapter || !snapshot.SupportsCommands ||
                snapshot.questions == null || snapshot.questions.Any(item => string.IsNullOrEmpty(item?.id)) ||
                !snapshot.questions.Any(item => item.id == snapshot.questionId) || snapshot.chapter?.findings == null ||
                (snapshot.state == "finished" && (snapshot.chapter.entries == null ||
                    snapshot.chapter.survivors == null || snapshot.chapter.organizations == null)) ||
                (snapshot.canRestart && snapshot.state != "finished" &&
                    (snapshot.state != "waiting" || snapshot.revision != 0))))
                throw new ArgumentException("Invalid live chapter state.");
            if (string.IsNullOrEmpty(snapshot.telemetry?.backend)) snapshot.telemetry = null;
            return snapshot;
        }
    }

    [Serializable] public sealed class LiveTelemetry
    {
        public string backend, model, mode, councilModel, councilMode, stage, modelIssue, device;
        public bool think, modelChecked;
        public int total, completed, elapsedSeconds, calls, promptTokens, generatedTokens,
            invalidResponses, schemaRetries, transportRetries, timeouts, invalidFallbacks, summaryFallbacks, npcDecisions;
        public int cfcDecisions, recurrentUpdates;
        public float lastRoundSeconds, residentMeanSeconds, councilMeanSeconds;

        public string StageLabel(bool zh)
        {
            switch (stage)
            {
                case "council": return (zh ? "议会决策" : "Council decisions") + $" {completed}/{total}";
                case "residents": return (zh ? "居民决策" : "Resident decisions") + $" {completed}/{total}";
                case "settlement": return zh ? "结算中" : "Settling round";
                case "summaries": return zh ? "生成摘要" : "Preparing summaries";
                case "ready": return zh ? "已结算" : "Round settled";
                case "error": return zh ? "本轮失败" : "Round failed";
                default: return zh ? "准备中" : "Preparing";
            }
        }

        public string Details(bool zh)
        {
            string Seconds(float value) => value < 0 ? "—" : $"{value:0.000} s";
            string Tokens(int value) => value < 0 ? "—" : value.ToString();
            if (backend == "cfc")
            {
                return $"CfC · {device?.ToUpperInvariant()} · {model}\n" +
                    (stage == "error" ? (zh ? "失败前耗时" : "Failed attempt") + $" {elapsedSeconds} s\n" : "") +
                    (zh ? "上一轮总耗时" : "Last settled round") + $" {Seconds(lastRoundSeconds)}\n" +
                    (zh ? "CfC 决策 / 记忆更新" : "CfC decisions / memory updates") + $"   {cfcDecisions} / {recurrentUpdates}\n" +
                    (zh ? "程序 NPC 决策" : "Programmed NPC decisions") + $"   {npcDecisions}\n" +
                    (zh ? "LLM 决策调用" : "LLM decision calls") + $"   {calls}";
            }
            string config = backend == "ollama"
                ? $"{model} ({(think ? "think" : "fast")}, {mode})" +
                  (string.IsNullOrEmpty(councilModel) ? "" : $" · {(zh ? "议会" : "Council")} {councilModel} ({(string.IsNullOrEmpty(councilMode) ? "think" : councilMode)})")
                : (zh ? "脚本" : "Script");
            string readiness = backend != "ollama" ? "" : modelChecked ?
                (zh ? " · 已找到模型" : " · Model listed locally") :
                (zh ? " · 推进时检查模型" : " · Model check on advance");
            return $"{backend} · {config}{readiness}\n" + (string.IsNullOrEmpty(modelIssue) ? "" : modelIssue + "\n") +
                (stage == "error" ? (zh ? "失败前耗时" : "Failed attempt") + $" {elapsedSeconds} s\n" : "") +
                (zh ? "上一轮总耗时" : "Last settled round") + $" {Seconds(lastRoundSeconds)}\n" +
                (zh ? "模型平均耗时（居民 / 议会）" : "Mean model decision (resident / council)") +
                $" {Seconds(residentMeanSeconds)} / {Seconds(councilMeanSeconds)}\n" +
                (zh ? "决策调用 · 输入 / 输出词元" : "Decision calls · input / output tokens") +
                $"   {calls} · {Tokens(promptTokens)} / {Tokens(generatedTokens)}\n" +
                (zh ? "无效响应 / 格式重试 / 传输重试 / 超时" : "Invalid replies / schema retries / transport retries / timeouts") +
                $"   {invalidResponses} / {schemaRetries} / {transportRetries} / {timeouts}\n" +
                (zh ? "已结算无效行动 / 程序 NPC 决策" : "Settled invalid actions / programmed NPC decisions") +
                $"   {invalidFallbacks} / {npcDecisions}\n" +
                (zh ? "摘要或翻译失败后使用程序文本" : "Summary or translation fallbacks") + $"   {summaryFallbacks}";
        }
    }

    [Serializable] public sealed class LiveQuestion
    {
        public string id, label, labelZh;
        public string Label(bool chinese) => chinese && !string.IsNullOrEmpty(labelZh) ? labelZh : label;
    }

    [Serializable] public sealed class LiveChapter
    {
        public string answer, endReason;
        public int grantCount, influenceSpent, personalGifts, voluntaryContributions, reserveSpent;
        public string[] survivors;
        public ReplayFaction[] organizations;
        public LiveEvidence[] findings;
        public LiveLegacyEntry[] entries;
    }

    [Serializable] public sealed class LiveEvidence
    {
        public int round;
        public string eventId, subjectId, text;
    }

    [Serializable] public sealed class LiveLegacyEntry
    {
        public string id, name;
        public LiveEvidence evidence;
    }

    [Serializable] public sealed class LiveKeepsake
    {
        public string runId, questionId;
        public int seed;
        public LiveLegacyEntry entry;
    }

    [Serializable] public sealed class LiveGrantOption
    {
        public string id, powerId, label, labelZh, description, accessTerms;
        public int cost;
        internal string PowerKey => string.IsNullOrEmpty(powerId) ? id : powerId;
        public LiveGrantEffect effect;
    }

    [Serializable] public sealed class LiveGrantEffect
    {
        public string kind, resourceType, targetId, targetLabel, access, pointId, sourceEventId;
        public int amount, sourceRound;
    }

    [Serializable] public class LiveRunCommand
    {
        public string runId, commandId;
        public int expectedRevision;

        public bool Matches(LiveReplaySnapshot snapshot) =>
            snapshot != null && snapshot.runId == runId && snapshot.revision == expectedRevision;
    }

    [Serializable] public sealed class LiveAdvanceCommand : LiveRunCommand
    {
        public string action, optionId;
    }

    [Serializable] public sealed class LiveNewRunCommand : LiveRunCommand
    {
        public int seed;
        public string questionId;
    }

    [Serializable] public sealed class LiveKeepCommand : LiveRunCommand
    {
        public string entryId;
    }

    [Serializable] public sealed class LiveCommandStatus
    {
        public string commandId, status, error;
        public LiveAdvanceReceipt receipt;
    }

    [Serializable] public sealed class LiveAdvanceReceipt
    {
        public string commandId, action, optionId, eventId;
        public int revision, cost, remainingCharges;
        public LiveGrantEffect effect;
    }

    internal sealed class LiveReplayClient : IDisposable
    {
        private const string Server = "http://127.0.0.1:8765";
        private UnityWebRequest request;
        private string tag;
        private bool stepQueued, posting;
        internal LiveAdvanceCommand PendingAdvance { get; private set; }
        private LiveRunCommand pendingChapter;

        public LiveReplaySnapshot Snapshot { get; private set; }
        public string ConnectionError { get; private set; }
        public string CommandError { get; private set; }
        public bool Connected { get; private set; }
        public bool Auto { get; private set; }
        public bool StartingRound => stepQueued || PendingAdvance != null || (posting && pendingChapter == null);
        public bool CanChangeChapter => Connected && !StartingRound && pendingChapter == null && !Auto;
        public bool ChangingChapter => pendingChapter != null;
        private bool Ready => CanChangeChapter && Snapshot.AcceptsAdvance;
        public bool CanStep => Ready && !Snapshot.SupportsCommands;
        public bool CanAdvance => Ready && Snapshot.SupportsCommands;
        public bool CanAuto => Auto || (Connected && !Snapshot.SupportsCommands &&
            (Snapshot.state == "waiting" || Snapshot.state == "running"));

        public void QueueStep()
        {
            if (CanStep) stepQueued = true;
        }

        public void QueueAdvance(LiveAdvanceCommand command)
        {
            if (!CanAdvance || command == null || !command.Matches(Snapshot)) return;
            PendingAdvance = command;
            CommandError = null;
        }

        public void QueueChapter(LiveRunCommand command)
        {
            if (!CanChangeChapter || command == null || !command.Matches(Snapshot)) return;
            pendingChapter = command;
            CommandError = null;
        }

        public void ToggleAuto()
        {
            if (CanAuto) Auto = !Auto;
        }

        public IEnumerator Poll(Action changed)
        {
            while (true)
            {
                yield return Send("/status");
                changed();
                if (Connected && pendingChapter != null)
                {
                    yield return Send(pendingChapter is LiveNewRunCommand ? "/new-run" : "/legacy", pendingChapter);
                    changed();
                }
                else if (Connected && Snapshot.AcceptsAdvance && (stepQueued || Auto || PendingAdvance != null))
                {
                    stepQueued = false;
                    posting = true;
                    changed();
                    yield return Send("/step", PendingAdvance);
                    changed();
                }
                else stepQueued = false;
                yield return new WaitForSecondsRealtime(0.5f);
            }
        }

        private IEnumerator Send(string path, LiveRunCommand command = null)
        {
            bool post = path != "/status";
            request = post ? new UnityWebRequest(Server + path, UnityWebRequest.kHttpVerbPOST,
                new DownloadHandlerBuffer(), null) : UnityWebRequest.Get(Server + path);
            request.timeout = 3;
            request.redirectLimit = 0;
            if (post)
            {
                request.SetRequestHeader("X-AI-Society-Step", "1");
                if (command != null)
                {
                    request.uploadHandler = new UploadHandlerRaw(Encoding.UTF8.GetBytes(JsonUtility.ToJson(command)));
                    request.SetRequestHeader("Content-Type", "application/json");
                }
            }
            else if (tag != null) request.SetRequestHeader("If-None-Match", tag);

            UnityWebRequestAsyncOperation operation = null;
            try { operation = request.SendWebRequest(); }
            catch (InvalidOperationException failure) { Disconnect(failure.Message); }
            if (operation != null)
            {
                yield return operation;
                if (post)
                {
                    if (command != null && ((request.responseCode >= 400 && request.responseCode < 500 &&
                        request.responseCode != 408) || (path == "/new-run" && request.responseCode == 500)))
                    {
                        CommandError = request.error;
                        try { CommandError = JsonUtility.FromJson<LiveCommandStatus>(request.downloadHandler.text)?.error ?? CommandError; }
                        catch (ArgumentException) { }
                        if (path == "/step") PendingAdvance = null;
                        else pendingChapter = null;
                    }
                    else if (request.responseCode != 202 && request.responseCode != 200 && request.responseCode != 409)
                        Disconnect(request.error);
                }
                else ReadStatus();
            }
            request.Dispose();
            request = null;
        }

        private void ReadStatus()
        {
            var incoming = Snapshot;
            if (request.responseCode != 304 || Snapshot == null)
            {
                if (request.result != UnityWebRequest.Result.Success)
                {
                    Disconnect(request.error);
                    return;
                }
                try { incoming = LiveReplaySnapshot.Parse(request.downloadHandler.text); }
                catch (ArgumentException failure)
                {
                    Disconnect(failure.Message);
                    return;
                }
                tag = request.GetResponseHeader("ETag");
            }
            ReceiveSnapshot(incoming);
        }

        internal void ReceiveSnapshot(LiveReplaySnapshot incoming)
        {
            posting = false;
            if (Snapshot != null && incoming.runId != Snapshot.runId)
                CommandError = null;
            if (incoming.SupportsCommands || (Snapshot != null && incoming.runId != Snapshot.runId) ||
                incoming.state == "finished" || incoming.state == "error")
                Auto = stepQueued = false;
            Snapshot = incoming;
            Connected = true;
            ConnectionError = null;
            if (pendingChapter != null)
            {
                bool acknowledged = pendingChapter is LiveNewRunCommand
                    ? Snapshot.restartId == pendingChapter.commandId && Snapshot.runId != pendingChapter.runId
                    : pendingChapter is LiveKeepCommand keep && Snapshot.runId == keep.runId &&
                        Snapshot.HasLegacy && Snapshot.legacy.entry.id == keep.entryId;
                if (acknowledged) pendingChapter = null;
                else if (!pendingChapter.Matches(Snapshot))
                {
                    CommandError = "The live state changed before this chapter command could be confirmed.";
                    pendingChapter = null;
                }
            }
            if (PendingAdvance != null)
            {
                var command = Snapshot.lastCommand;
                if (Snapshot.runId == PendingAdvance.runId && command?.commandId == PendingAdvance.commandId)
                {
                    if (command.status == "failed") CommandError = command.error;
                    if (command.status != "pending") PendingAdvance = null;
                }
                else if (!PendingAdvance.Matches(Snapshot) || (Snapshot.state == "error" && !Snapshot.canRetry) || Snapshot.state == "finished")
                {
                    if (Snapshot.runId != PendingAdvance.runId ||
                        !Snapshot.replay.frames.Any(frame => frame.receipt?.commandId == PendingAdvance.commandId))
                        CommandError = "The live state changed before this advance could be confirmed.";
                    PendingAdvance = null;
                }
            }
        }

        internal void Disconnect(string error)
        {
            Connected = Auto = stepQueued = posting = false;
            ConnectionError = string.IsNullOrEmpty(error) ? "Request failed." : error;
        }

        public void Dispose()
        {
            request?.Abort();
            request?.Dispose();
            request = null;
        }
    }
}
