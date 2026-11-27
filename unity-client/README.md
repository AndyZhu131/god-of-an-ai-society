# God of an AI Society — Unity archive and live simulation

Open this folder in Unity Hub using Unity 6.3 LTS (6000.3.29f1). Open
`Assets/Scenes/SampleScene.unity` and press Play. The viewer is created at
runtime and loads the included Ashlands archive without running Ollama.

Use the timeline, Previous/Next, and Play/Pause to browse recorded rounds.
Select a resident, district, or resource marker to inspect its recorded
state and events. The schematic pixel-art map animates recorded changes
in membership, arrivals and resource spawning; green links identify up
to three recorded aid events. Terrain, buildings and screen positions are
illustrative, not simulated geography. Summary returns to the event
chronicle; EN/中文 switches the
available summary translation. Raw events retain their original English.

## Live simulation

Install the [CfC CPU dependencies](../README.md#run-ashlands), then start the
six-round Ashlands chapter from the Python project root.

```bash
python run_ashlands_live.py --seed 17
```

CfC is the default for Ashlands. **Live setup** in Archive shows the copyable
launch command. Start with `--backend script` to use the scripted control.

1. Select **Live**. At round 0, choose a world seed and a question, then
   **Start with selected setup**. **Use current setup** continues with the
   service's current seed and question. Both choices leave round 1 awaiting
   your first advance.
2. Select a district, resident, or resource on the atlas. **Pin focus** keeps
   a subject available across rounds. A resident card distinguishes the
   decision-time stock and traits from the settled affiliation and records.
   **Chapter** shows findings for the question printed above the timeline.
3. **Advance without intervention** plays one round from any latest inspector.
   To spend influence, open **Intervene**, select a power, then its source
   record if needed. Choose a marked destination on the map or in the list.
   Read its effect, access terms and cost before **Confirm & advance**.
   While the round settles, inspect the last recorded frame or browse Archive.
   On settlement, open the chronicle's receipt or evidence, then choose again.
   Selecting an earlier timeline frame makes Live read-only until **Latest**.
   Older Live servers expose **Step** and **Auto**.
4. At **Ending**, review survivors, organizations, and the question's findings.
   Open evidence by round and event. Player interventions, personal food gifts,
   voluntary reserve contributions, and spending from pooled reserves have
   separate totals. Choose and save one keepsake, including the empty entry.
5. Select **New Chapter**, use the same seed or enter a different one, and
   choose a question. Applying setup replaces the active Live replay. The
   last saved keepsake remains readable for the current server session.
   **Archive** returns to the bundled replay.

For the scripted check, grant a cache to a faction on round 1 and open the
receipt's event after settlement. Select round 0 again and verify that it
still shows the original reserve. Return to **Latest** and advance without intervention through round 6. Use `--rounds` to override the default. The receipt
records the deposit or the opening of an opportunity. A later withdrawal or
transfer records the use of pooled reserve food.
A selected public grant reserves an available slot during round setup, which
can reduce random spawns that round. Existing opportunities keep their slots
until collection or expiry.

To try both new powers on seed 17, **Advance without intervention** on round 1. In **Intervene**,
select **Reserve Hearing** for an eligible council and confirm round 2.
The receipt links to the review and the council's decision. The council can
retain its policy. Inspect the round's transfer events to see whether anyone
actually received reserve food. Ordinary Ashlands reviews still occur on
rounds 1 and 4. The stock script retained the current policy at all early
windows checked on seeds 1, 7, 17, 23 and 42. The live-handler tests exercise
both retention and a council opening its reserve before an actual transfer.

For round 3, select **Verified Account**. Each option names an original gift
record and one resident. Read who gave food to whom before confirming.
The tray offers up to two recent completed gifts with uninformed recipients.
Open the original gift from the delivery receipt, then return to **Latest**
and inspect the recipient's decision-time account. Seeking back to round 2
shows what that resident knew before delivery. Learning the record spends
influence and leaves the resident free to respond or ignore it.

Stop the first server with Ctrl+C before starting Orchard Commons.

```bash
python run_ashlands_live.py --scenario orchard-commons --backend script
```

The Orchard fixture defaults to three rounds and has five residents and no
council decision window. In round 0, select either the cooperative for
member access or the shared seed table for public access. Confirm one and
check that the receipt records two units of seed and spends both charges.
Finish the chapter and choose **New Chapter** to try the other destination.
Alternatively, pass twice on seed 17 to circulate a recorded gift on round 3.
Orchard charges two influence for either power and has no reserve hearing.
Selecting the shared seed
table works from the tray even when there is no matching map marker.

### Legacy Ollama backend

For a Gemma decision run, have Ollama available and the requested model installed.
The explicit Python launch reuses the local Ollama service or starts the portable
executable at `D:/AI-Society/ollama/ollama.exe` with the existing
`D:/AI-Society/ollama-models` store. It can also use Ollama on PATH.
It checks the installed model list. Unity only connects to the Python service.
The Ollama backend defaults to `gemma4:12b` in fast mode for both resident and
council decisions.
Use `--leader-think` to enable reasoning independently for the council, and
`--leader-tokens` to override its generation budget (256 fast / 2048 think).
Use `--model` and `--leader-model` to select local models explicitly.
Add `--summarize` to use model-assisted narration and
translation with program fallbacks.

```bash
python run_ashlands_live.py --backend ollama --mode hybrid
python run_ashlands_live.py --backend ollama --mode hybrid --leader-think
python run_ashlands_live.py --backend ollama --summarize
```

All backends serve `127.0.0.1:8765`. A connection loss retains the last
displayed round. If a command response is lost, the client checks the live
status and retries the same command ID when it still belongs to that run and
revision. The server keeps the active replay and one previous keepsake in memory.

Open **Service** to see model configuration and decision workload for this chapter.
CfC reports the CPU model version, neural decisions, recurrent updates, scripted NPC
decisions and zero LLM decision calls.
Council and resident progress counts refer to the current frozen window, including
programmed decisions. In Ollama mode, model latency is the mean wall time for a completed model
decision, including its retries. Calls count attempted decision requests. Token
counts cover replies with reported usage. A dash means unavailable. Optional
summary and translation calls are outside the decision metrics. Last settled round
time includes preparation, decisions, settlement and summaries through publication.
Invalid-action counts cover committed no-action outcomes. Programmed NPC choices
are counted separately.
The summary fallback counter increments when failed narration or translation
uses its program-generated text.

Each chapter advance pauses at the next player window. While waiting, browse
the timeline or Archive. Return to Live and select Latest to continue with the
same running Python process. If a round fails, read **Service** and the Python
terminal, then submit a fresh advance or
grant. The last settled round and charges stay visible throughout. Restarting
Python starts a fresh chapter.

For a two-decision Ollama smoke, run the first command below from the project root.
Seed 17 gives resident R11 several alternatives and makes the Iron council eligible
for an early hearing. The smoke writes cards, choices, timings and provider counts
to a JSON report under `unity-client/Logs`. After the smoke passes, the second
command records a six-round pass-only chapter with the same policy settings.
Its `round_wall_seconds` covers each advance through summary generation,
and its chapter `seconds` also includes startup and earlier report writes.

```bash
python smoke_ashlands.py --backend ollama --seed 17
python run_ashlands.py --backend ollama --mode hybrid --factions --resources --seed 17 --rounds 6 --no-codex --no-view --out ashlands-six-rounds.json
```

Keep the mode, model tags, seed and hardware with the measurements. Latency
depends on hardware and reasoning mode, and the same seed can yield different
model choices. Review each explanation against its decision-time card and each
claimed consequence against the settled event. A legal action can still have
a factually incorrect explanation.

## Archive export and tests

To regenerate the archive from another compatible simulation report, run
from the Python project root:

```bash
python export_unity_replay.py path/to/report.json
python -m unittest test_export_unity_replay test_ashlands_live test_ashlands_governance test_ashlands_cfc -v
```

Run the Unity **Edit Mode** tests from **Window > General > Test Runner**.
The Python tests exercise both scenarios through the HTTP handler without
running Ollama. The additional socket test requires local loopback access.

The exporter preserves the distinction between beginning-of-round decision
cards and end-of-round aggregate statistics. Membership and available
resources are rebuilt from recorded events. Relationship scores reflect
recorded updates through the selected round, not the final world state.
The replay viewer does not implement or modify simulation rules.

## Settlement inspection

Click a district, resident or resource to open its inspector. Scroll the map to
reach additional districts. The inspector shows the resident's decision-time
stock and traits, then settled affiliation and dated records. Click a roster
entry to inspect its resident, or a round/event button to inspect the evidence.
The EN/中文 button switches authored display labels and chronicle text. Earlier
archives use their recorded English names or IDs. Reserve and policy appear
when the viewed frame records them.

In **Intervene**, select a power and, for multiple gift records, a source.
Green marks show the eligible destinations for that selection.
A public site appears in the center column. Selecting a destination stages
the choice. **Confirm & advance** submits it. **Next** and **Play** show recorded
transitions. A numbered timeline button opens that frame directly.

### Walkthrough control names

The English display captions can differ from the stable UGUI object names.
Both map and list selections stage a choice. Only the two submission controls
send an advance.

| Control object | Play Mode action |
| --- | --- |
| `LIVE`, `ARCHIVE`, `Service` | Connect to Live, return to the bundled replay, or inspect local service details. |
| `World seed`, authored question label, `APPLY SEED AND QUESTION`, `TO INFLUENCE` | Edit the seed, choose the question, start the selected setup, or use the current setup. |
| `INFLUENCE` / `INSPECT` | Open the intervention tray or return to inspection. |
| `Power <powerId>`, `Source <sourceEventId>`, `Destination <optionId>` | Pick a power, recorded source and exact server option. An older option without a power ID uses its option ID as the power key. |
| Marker entity ID / public-site label | Inspect the entity, or stage it when marked as eligible. |
| `PASS`, `CONFIRM ADVANCE` | Advance without intervention, or submit the staged choice. |
| `PIN FOCUS`, `UNPIN FOCUS`, `FOCUS <id>`, `Summary` | Pin, unpin, return to the subject, or read the current frame's chronicle. |
| Round number, `< PREV`, `NEXT >`, `LATEST` | Seek a recorded frame or explicitly return to the live decision window. |
| `OPEN EVENT <id>`, `ROUND <n> · <id>` | Open the receipt event or dated evidence. |
| `ENDING`, `SAVE KEEPSAKE`, `NEW CHAPTER`, `USE SAME SEED` | Inspect findings, retain the selected entry and configure another chapter. |

### Reproduce the alternate settlement

From the repository root, run the deterministic fixture comparison:

```bash
python -m unittest test_export_unity_replay -v
```

In Unity Test Runner, run **EstuarySelectionAndSeekUseRecordedFrames** under
Edit Mode. It enters Play Mode and exercises marker hit testing, language,
resource evidence and backward seeking. For a visual check, open SampleScene
in Play Mode with Archive displayed. Select
`Assets/Tests/EditMode/Fixtures/Estuary.json` in the Project window, then
choose **AI Society > Preview selected replay**. This preview lasts for the
Play session. Check at 1600×900 and 1280×720:

1. Select Estuary Weavers, switch to 中文 and inspect its reserve. Scroll down
   to the independent district and select R05. Its compassion label is 体恤.
2. Advance to round 1. Scroll back up, select P001 and open E00001.
3. Advance to round 2, select P002 and open E00008. Click round 1 again.
   P001 returns and the round-2 point and evidence disappear.

The fixture uses Orchard mechanics and scenario-authored `displayLabels`.
Each entry has a stable `id` and optional `en`, `zh` and `icon` (a Unity
Resources texture path). Missing translations fall back to English, then ID.
Estuary Weavers deliberately references an absent texture to exercise the
district's generated artwork.
