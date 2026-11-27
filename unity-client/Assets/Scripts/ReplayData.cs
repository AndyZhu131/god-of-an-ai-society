using System;

namespace AISociety.Replay
{
    [Serializable] public sealed class ReplayData
    {
        public int schemaVersion, presentationVersion, seed;
        public string scenario, model;
        public ReplayFrame[] frames;
        public ReplayFrame initial;
        public ReplayDisplayLabel[] displayLabels;

        public ReplayDisplayLabel Display(string id) => Array.Find(displayLabels ?? Array.Empty<ReplayDisplayLabel>(),
            label => label.id == id);

        public string Label(string id, bool chinese, string english = null)
        {
            var label = Display(id);
            if (chinese && !string.IsNullOrEmpty(label?.zh)) return label.zh;
            if (!string.IsNullOrEmpty(label?.en)) return label.en;
            return string.IsNullOrEmpty(english) ? id : english;
        }

        // JsonUtility can create an empty nested object for a missing JSON field.
        public bool HasInitial => initial != null && initial.round == 0 &&
            initial.factions != null && initial.agents != null && initial.events != null;
        public int FrameCount => frames.Length + (HasInitial ? 1 : 0);
        public ReplayFrame FrameAt(int index) => !HasInitial ? frames[index] : index == 0 ? initial : frames[index - 1];

        public int FindEvidenceFrame(int round, string id)
        {
            if (string.IsNullOrEmpty(id)) return -1;
            for (int index = 0; index < FrameCount; index++)
            {
                var frame = FrameAt(index);
                if (frame.round != round) continue;
                if (Array.Exists(frame.events, item => item.id == id) ||
                    Array.Exists(frame.agents, item => item.id == id))
                    return index;
            }
            return -1;
        }
    }

    [Serializable] public sealed class ReplayFrame
    {
        public int round, active, food, energy, population, resources, relationshipChanges;
        public ReplayFaction[] factions;
        public ReplayAgent[] agents;
        public ReplayEvent[] events;
        public string[] deaths;
        public ReplayResourcePoint[] points;
        public string[] arrivals;
        public ReplaySummary summary, summaryZh;
        public string premise;
        public int stationSlots, stationYield;
        public LiveAdvanceReceipt receipt;

        public bool ContainsSelection(string id) => Array.Exists(agents, item => item.id == id) ||
            Array.Exists(factions, item => item.id == id) || Array.Exists(events, item => item.id == id) ||
            Array.Exists(points ?? Array.Empty<ReplayResourcePoint>(), item => item.id == id) ||
            Array.IndexOf(arrivals ?? Array.Empty<string>(), id) >= 0;

        public bool HasReceipt => receipt != null && round > 0 &&
            receipt.revision == round && !string.IsNullOrEmpty(receipt.commandId);
    }

    [Serializable] public sealed class ReplayDisplayLabel
    {
        public string id, en, zh, icon;
    }

    [Serializable] public sealed class ReplayTrait
    {
        public string id;
        public float value;
    }

    [Serializable] public sealed class ReplayFaction
    {
        public string id, name, leader, reservePolicy;
        public int members, reserve;
        public float support;
    }

    [Serializable] public sealed class ReplayAgent
    {
        public string id, faction, endFaction, action, reason;
        public int health, life, food, energy;
        public bool npc, departed;
        // Schema-v1 archives stored these three values as scalar fields.
        public float compassion, generosity, integrity;
        public ReplayTrait[] traits;
        public ReplayTrait[] RecordedTraits(bool legacy) => traits?.Length > 0 || !legacy ? traits ?? Array.Empty<ReplayTrait>() : new[]
        {
            new ReplayTrait { id = nameof(compassion), value = compassion },
            new ReplayTrait { id = nameof(generosity), value = generosity },
            new ReplayTrait { id = nameof(integrity), value = integrity }
        };
        public ReplayRelationship[] relationships;
        public LiveEvidence[] verifiedAccounts;
    }

    [Serializable] public sealed class ReplayResourcePoint
    {
        public string id, type, label, status, groupAccess;
        public int quantity, expiresAfter;
    }

    [Serializable] public sealed class ReplayRelationship
    {
        public string other;
        public float value;
    }

    [Serializable] public sealed class ReplayEvent
    {
        public string id, kind, actor, target, text, phase, commandId, sourceEventId;
        public int sequence;
        public string[] audience;
        public LiveGrantEffect effect;
    }

    [Serializable] public sealed class ReplaySummary
    {
        public string headline;
        public ReplayPoint[] points;
    }

    [Serializable] public sealed class ReplayPoint
    {
        public string text;
        public string[] evidence_ids;
    }

    public sealed class ReplayCursor
    {
        public int Count { get; private set; }
        public int Index { get; private set; } = -1;
        public ReplayCursor(int count) => Resize(count);

        public void Resize(int count, bool followNewest = false)
        {
            if (count < 0) throw new ArgumentOutOfRangeException(nameof(count));
            Count = count;
            Seek(followNewest ? count - 1 : Index);
        }

        public void Seek(int index) => Index = Count == 0 ? -1 : Math.Max(0, Math.Min(Count - 1, index));
    }
}
