using System;
using System.Linq;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.InputSystem.UI;
using UnityEngine.UI;

namespace AISociety.Replay
{
    public sealed class ReplayViewer : MonoBehaviour
    {
        private static readonly Color Bg = Hex(0x11191D), Panel = Hex(0x202C30),
            Border = Hex(0x35464A), Ink = Hex(0xEAF0EF), Muted = Hex(0x9BADB4),
            Gold = Hex(0xE2B971), Green = Hex(0x6BC8A6), Red = Hex(0xE08278);
        private ReplayData data;
        private ReplayCursor cursor;
        private ReplayData archive;
        private ReplayCursor archiveCursor;
        private LiveReplayClient live;
        private LiveAdvanceCommand staged;
        private LiveReplaySnapshot renderedSnapshot;
        private Coroutine livePoll;
        private string liveRunId, archiveSelection;
        private bool followNewest, showInfluence, showChapter, showSetup;
        private string pinned, seedDraft, questionDraft, legacyDraft;
        private Button applySetup, saveLegacy, selectedLegacy;
        private Text liveStatus;
        private const string LaunchCommand = "python run_ashlands_live.py";
        private bool showService, showRelationships, showRecords;
        private string power, source;
        private Sprite surface;
        private Texture2D surfaceTexture;
        internal string T(string english, string zh) => chinese ? zh : english;
        private Text serviceDetails;
        private Button liveStep, liveAuto, liveLatest;
        private Button liveAdvance, livePass;
        private SettlementMapView settlement;
        private RectTransform mapContent, panelContent;
        internal Sprite PanelSprite => surface;
        internal Font MapFont => font;
        internal string Display(string id, string english = null) => data.Label(id, chinese, english);
        internal Texture2D Icon(string id)
        {
            var key = data.Display(id)?.icon;
            return string.IsNullOrEmpty(key) ? null : Resources.Load<Texture2D>(key);
        }
        private RectTransform root;
        private Font font;
        private string selected;
        private bool playing, chinese;
        private float elapsed;

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
        private static void StartViewer()
        {
            new GameObject("AI Society Replay Viewer").AddComponent<ReplayViewer>();
        }

        private void Start()
        {
            TextAsset asset = Resources.Load<TextAsset>("Replay/ashlands");
            if (asset == null)
            {
                Debug.LogError("Replay dataset is missing. Run export_unity_replay.py first.");
                return;
            }
            data = archive = JsonUtility.FromJson<ReplayData>(asset.text);
            if (data?.frames == null || data.FrameCount == 0)
            {
                Debug.LogError("Replay dataset contains no rounds.");
                return;
            }
            cursor = archiveCursor = new ReplayCursor(data.FrameCount);
            settlement = new SettlementMapView(this, data);
            Application.targetFrameRate = 60;
            font = Font.CreateDynamicFontFromOSFont(new[] { "Segoe UI", "Microsoft YaHei UI" }, 20);
            if (font == null) font = Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf");
            var canvas = new GameObject("Replay Canvas", typeof(Canvas), typeof(CanvasScaler), typeof(GraphicRaycaster));
            canvas.transform.SetParent(transform);
            canvas.GetComponent<Canvas>().renderMode = RenderMode.ScreenSpaceOverlay;
            var scaler = canvas.GetComponent<CanvasScaler>();
            scaler.uiScaleMode = CanvasScaler.ScaleMode.ScaleWithScreenSize;
            scaler.referenceResolution = new Vector2(1600, 900);
            scaler.screenMatchMode = CanvasScaler.ScreenMatchMode.Expand;
            root = canvas.GetComponent<RectTransform>();
            if (FindFirstObjectByType<EventSystem>() == null)
            {
                var system = new GameObject("Replay EventSystem", typeof(EventSystem));
                system.AddComponent<InputSystemUIInputModule>().AssignDefaultActions();
            }
            Render();
        }

#if UNITY_EDITOR
        [UnityEditor.MenuItem("AI Society/Preview selected replay")]
        private static void PreviewSelectedReplay()
        {
            var viewer = FindFirstObjectByType<ReplayViewer>();
            var asset = UnityEditor.Selection.activeObject as TextAsset;
            if (!Application.isPlaying || viewer == null || viewer.live != null || asset == null)
            {
                Debug.LogWarning("In Play Mode, switch to Archive and select a replay JSON asset.");
                return;
            }
            var replay = JsonUtility.FromJson<ReplayData>(asset.text);
            if (replay?.schemaVersion != 1 || replay.frames == null || replay.FrameCount == 0)
            {
                Debug.LogWarning("Select a schema-v1 replay with recorded frames.");
                return;
            }
            viewer.data = viewer.archive = replay;
            viewer.cursor = viewer.archiveCursor = new ReplayCursor(replay.FrameCount);
            viewer.selected = null;
            viewer.playing = false;
            viewer.mapContent = null;
            viewer.settlement.SetReplay(replay);
            viewer.Render();
        }
#endif

        private void OnDestroy()
        {
            StopLive();
            settlement?.Dispose();
            if (surface != null) Destroy(surface);
            if (surfaceTexture != null) Destroy(surfaceTexture);
        }

        private void ToggleLive()
        {
            playing = false;
            mapContent = null;
            showService = false;
            if (live == null)
            {
                OpenLive(new LiveReplayClient());
                livePoll = StartCoroutine(live.Poll(ApplyLiveSnapshot));
            }
            else
            {
                StopLive();
                data = archive;
                cursor = archiveCursor;
                selected = archiveSelection;
                settlement.SetReplay(data);
                Render();
            }
        }

        internal void OpenLive(LiveReplayClient client)
        {
            archiveSelection = selected;
            selected = liveRunId = pinned = null;
            showChapter = showSetup = false;
            data = null;
            cursor = new ReplayCursor(0);
            followNewest = true;
            live = client;
            if (client.Snapshot == null) Render();
            else ApplyLiveSnapshot();
        }

        private void StopLive()
        {
            if (livePoll != null) StopCoroutine(livePoll);
            livePoll = null;
            live?.Dispose();
            live = null;
            staged = null;
            renderedSnapshot = null;
        }

        internal void ApplyLiveSnapshot()
        {
            var snapshot = live.Snapshot;
            if (snapshot != null && (snapshot.runId != liveRunId || renderedSnapshot?.revision != snapshot.revision))
            {
                power = source = null;
                staged = null;
            }
            if (snapshot?.lastCommand?.status == "failed" && staged?.commandId == snapshot.lastCommand.commandId)
                staged = null;
            if (snapshot != null && (snapshot.runId != liveRunId || snapshot.replay.FrameCount != cursor.Count))
            {
                if (snapshot.runId != liveRunId)
                {
                    liveRunId = snapshot.runId;
                    mapContent = null;
                    selected = pinned = legacyDraft = null;
                    followNewest = true;
                    showSetup = snapshot.canRestart && snapshot.state == "waiting" && string.IsNullOrEmpty(snapshot.restartId);
                    showChapter = showSetup || snapshot.state == "finished";
                    showInfluence = false;
                    seedDraft = snapshot.replay.seed.ToString(System.Globalization.CultureInfo.InvariantCulture);
                    questionDraft = snapshot.questionId;
                    staged = null;
                }
                else if (followNewest && snapshot.SupportsCommands)
                {
                    showSetup = showInfluence = false;
                    selected = null;
                    showRecords = showRelationships = false;
                    showChapter = snapshot.state == "finished";
                    if (pinned != null)
                    {
                        selected = pinned;
                        showInfluence = false;
                    }
                }
                bool forward = data != null && data.FrameCount + 1 == snapshot.replay.FrameCount &&
                    mapContent != null && followNewest;
                data = snapshot.replay;
                cursor.Resize(data.FrameCount, followNewest);
                settlement.SetReplay(data);
                Render(forward);
            }
            else if (snapshot?.SupportsCommands == true && snapshot != renderedSnapshot &&
                (snapshot.state != "running" || renderedSnapshot?.state != "running") && followNewest &&
                (showInfluence || showChapter || snapshot.state != renderedSnapshot?.state))
                RenderKeepingScroll();
            else UpdateLiveControls();
        }

        private void Update()
        {
            if (cursor == null || !playing) return;
            elapsed += Time.unscaledDeltaTime;
            if (elapsed < 2.5f) return;
            elapsed = 0;
            playing = cursor.Index < cursor.Count - 1;
            MoveTo(cursor.Index + 1, playing);
        }

        public void Seek(int index) => MoveTo(index, false);

        private void MoveTo(int index, bool animate)
        {
            if (cursor == null) return;
            int previous = cursor.Index;
            cursor.Seek(index);
            if (selected != null && cursor.Index >= 0 && cursor.Index != previous &&
                !data.FrameAt(cursor.Index).ContainsSelection(selected))
                selected = null;
            if (live != null && cursor.Index < cursor.Count - 1)
            {
                followNewest = false;
                if (live.Auto) live.ToggleAuto();
            }
            showRelationships = showRecords = false;
            elapsed = 0;
            Render(animate);
        }

        internal static Color Hex(int value) => new Color32((byte)(value >> 16), (byte)(value >> 8), (byte)value, 255);

        internal static RectTransform Rect(Transform parent, string name, float x, float y, float width, float height)
        {
            var obj = new GameObject(name, typeof(RectTransform));
            obj.transform.SetParent(parent, false);
            var rect = obj.GetComponent<RectTransform>();
            rect.anchorMin = rect.anchorMax = new Vector2(0, 1);
            rect.pivot = new Vector2(0, 1);
            rect.anchoredPosition = new Vector2(x, -y);
            rect.sizeDelta = new Vector2(width, height);
            return rect;
        }

        internal RectTransform Box(Transform parent, string name, float x, float y, float w, float h, Color color)
        {
            var rect = Rect(parent, name, x, y, w, h);
            var image = rect.gameObject.AddComponent<Image>();
            image.color = color;
            if (w >= 38 && h >= 25)
            {
                if (surface == null)
                {
                    const int side = 16;
                    surfaceTexture = new Texture2D(side, side, TextureFormat.RGBA32, false);
                    surfaceTexture.wrapMode = TextureWrapMode.Clamp;
                    for (int py = 0; py < side; py++)
                        for (int px = 0; px < side; px++)
                        {
                            float dx = Mathf.Max(0, Mathf.Abs(px - 7.5f) - 2.5f);
                            float dy = Mathf.Max(0, Mathf.Abs(py - 7.5f) - 2.5f);
                            surfaceTexture.SetPixel(px, py, new Color(1, 1, 1, Mathf.Clamp01(5.5f - Mathf.Sqrt(dx * dx + dy * dy))));
                        }
                    surfaceTexture.Apply();
                    surface = Sprite.Create(surfaceTexture, new Rect(0, 0, side, side), Vector2.one * .5f,
                        100, 0, SpriteMeshType.FullRect, new Vector4(7, 7, 7, 7));
                }
                image.sprite = surface;
                image.type = Image.Type.Sliced;
            }
            return rect;
        }

        internal Text Label(Transform parent, string text, float x, float y, float w, float h,
            int size = 20, Color? color = null, bool bold = false, TextAnchor align = TextAnchor.UpperLeft)
        {
            var rect = Rect(parent, "Text", x, y, w, h);
            var label = rect.gameObject.AddComponent<Text>();
            label.font = font;
            label.text = text ?? "";
            label.fontSize = size;
            label.fontStyle = bold ? FontStyle.Bold : FontStyle.Normal;
            label.color = color ?? Ink;
            label.alignment = align;
            label.raycastTarget = false;
            label.horizontalOverflow = HorizontalWrapMode.Wrap;
            label.verticalOverflow = VerticalWrapMode.Truncate;
            return label;
        }

        private Button Button(Transform parent, string caption, float x, float y, float w, float h,
            Color background, Action click, int size = 18)
        {
            var rect = Box(parent, caption, x, y, w, h, background);
            var button = rect.gameObject.AddComponent<Button>();
            button.targetGraphic = rect.GetComponent<Image>();
            button.onClick.AddListener(() => click());
            StyleControl(button);
            string visible = caption switch
            {
                "INFLUENCE" => T("Intervene", "干预"), "INSPECT" => T("Inspect", "观察"),
                "LIVE" => T("Live", "实时"), "ARCHIVE" => T("Archive", "档案"), "LATEST" => T("Latest", "最新"),
                "CHAPTER" => T("Chapter", "章节"), "ENDING" => T("Ending", "结局"), "SETUP" => T("Setup", "设置"),
                "PIN FOCUS" => T("Pin focus", "关注"), "UNPIN FOCUS" => T("Unpin focus", "取消关注"),
                "SAVE KEEPSAKE" => T("Save keepsake", "保存纪念"), "NEW CHAPTER" => T("New chapter", "新篇章"),
                "USE SAME SEED" => T("Use same seed", "沿用种子"), "< PREV" => T("‹ Previous", "‹ 上一轮"),
                "NEXT >" => T("Next ›", "下一轮 ›"), "PLAY" => T("Play", "播放"), "PAUSE" => T("Pause", "暂停"),
                _ => caption
            };
            Label(rect, visible, 5, 1, w - 10, h - 2, size, Ink, true, TextAnchor.MiddleCenter);
            return button;
        }

        internal static void StyleControl(Button button)
        {
            var colors = button.colors;
            colors.normalColor = new Color(.87f, .90f, .89f);
            colors.highlightedColor = Color.white;
            colors.selectedColor = new Color(.93f, 1f, .96f);
            colors.pressedColor = new Color(.72f, .82f, .8f);
            colors.disabledColor = new Color(.5f, .52f, .52f, .65f);
            colors.fadeDuration = .09f;
            button.colors = colors;
        }

        private RectTransform Scroll(Transform parent, float x, float y, float w, float h)
        {
            var viewport = Box(parent, "Scroll View", x, y, w, h, Panel);
            viewport.gameObject.AddComponent<RectMask2D>();
            var content = Rect(viewport, "Content", 0, 0, w, h);
            var scroll = viewport.gameObject.AddComponent<ScrollRect>();
            scroll.viewport = viewport;
            scroll.content = content;
            scroll.horizontal = false;
            scroll.movementType = ScrollRect.MovementType.Clamped;
            scroll.scrollSensitivity = 30;
            return content;
        }

        private float Paragraph(Transform parent, string text, float x, float y, float width, int size = 18, Color? color = null)
        {
            var label = Label(parent, text, x, y, width, 1000, size, color);
            float height = Mathf.Max(size + 6, label.preferredHeight + 8);
            label.rectTransform.sizeDelta = new Vector2(width, height);
            return y + height;
        }

        private void RenderKeepingScroll()
        {
            float offset = panelContent != null ? panelContent.anchoredPosition.y : 0;
            Render();
            if (panelContent == null) return;
            var viewport = (RectTransform)panelContent.parent;
            float limit = Mathf.Max(0, panelContent.rect.height - viewport.rect.height);
            panelContent.anchoredPosition = new Vector2(0, Mathf.Clamp(offset, 0, limit));
        }

        private void Render(bool animate = false)
        {
            panelContent = null;
            renderedSnapshot = live?.Snapshot;
            serviceDetails = null;
            applySetup = saveLegacy = selectedLegacy = null;
            foreach (Transform child in root)
            {
                child.gameObject.SetActive(false);
                Destroy(child.gameObject);
            }
            var backdrop = Box(root, "Backdrop", 0, 0, 1600, 900, Bg);
            backdrop.anchorMin = Vector2.zero;
            backdrop.anchorMax = Vector2.one;
            backdrop.offsetMin = backdrop.offsetMax = Vector2.zero;
            var page = Box(root, "Replay Dashboard", 0, 0, 1600, 900, Bg);
            page.anchorMin = page.anchorMax = new Vector2(0.5f, 0.5f);
            page.pivot = new Vector2(0.5f, 0.5f);
            page.anchoredPosition = Vector2.zero;
            Label(page, data?.scenario ?? T("Settlement", "聚落"), 28, 9, 450, 42, 31, Ink, true);
            Label(page, live == null ? T("Archive replay", "历史档案") : T("Live simulation", "实时模拟"), 30, 55, 420, 25, 17, Gold);
            RenderSourceControls(page);
            if (cursor.Count == 0)
            {
                var empty = Box(page, "Live replay empty", 28, 90, 1544, 774, Panel);
                RenderServicePanel(empty);
                return;
            }
            ReplayFrame frame = data.FrameAt(cursor.Index);
            bool initial = frame.round == 0;
            int total = live == null ? data.frames.Length : live.Snapshot.maxRounds;
            Label(page, T("Round", "轮次") + $" {frame.round:00} / {total:00}", 1270, 14, 300, 38, 26, Ink, true, TextAnchor.MiddleRight);
            var ribbon = Box(page, "Settlement stores", 28, 88, 1544, 49, Panel);
            Metric(ribbon, 16, T("Residents", "居民"), frame.active, Green);
            Metric(ribbon, 265, T("Food", "食物"), frame.food, Gold);
            Metric(ribbon, 510, T("Energy", "能量"), frame.energy, Gold);
            Metric(ribbon, 755, T("Resource sites", "资源点"), frame.resources, Green);
            if (live?.Snapshot?.SupportsCommands == true && followNewest)
                Metric(ribbon, 1004, T("Influence", "影响力"), live.Snapshot.remainingCharges, Green);
            Label(ribbon, $"Seed {data.seed}", 1280, 8, 238, 30, 17, Muted, false, TextAnchor.MiddleRight);
            Label(page, T("Settlement atlas", "聚落图"), 30, 153, 310, 40, 26, Ink, true);
            Label(page, T("Schematic districts   ·   Select a place or resident", "示意分区   ·   选择地区或居民"), 348, 160, 674, 29, 17, Muted, false, TextAnchor.MiddleRight);
            float mapOffset = mapContent != null ? mapContent.anchoredPosition.y : 0;
            var map = mapContent = Scroll(page, 28, 201, 1010, 505);
            bool chapterView = live?.Snapshot?.SupportsChapter == true && followNewest && showChapter;
            bool influence = !chapterView && live?.Snapshot?.SupportsCommands == true && followNewest && showInfluence;
            var option = StagedOption();
            var targets = influence ? live.Snapshot.Destinations(power, source) : Array.Empty<LiveGrantOption>();
            void SelectMarker(string id)
            {
                var target = targets.FirstOrDefault(o => o.effect.targetId == id);
                if (target != null) staged = live.Snapshot.CreateCommand(target.id);
                else
                {
                    selected = id;
                    showRelationships = showRecords = false;
                    showChapter = showInfluence = false;
                }
                Render();
            }
            settlement.Draw(map, frame, influence ? option?.effect.targetId : selected, !initial && animate, SelectMarker);
            if (targets.Length > 0)
            {
                var markers = map.GetComponentsInChildren<SettlementMarker>().ToDictionary(marker => marker.EntityId);
                int siteSlot = frame.points?.Length ?? 0;
                foreach (var target in targets)
                {
                    string id = target.effect.targetId;
                    if (markers.TryGetValue(id, out var marker))
                    {
                        var rect = (RectTransform)marker.transform;
                        Box(rect, "Eligible destination", 0, 0, 4, rect.sizeDelta.y, Green);
                    }
                    else
                    {
                        float y = 12 + siteSlot++ * 70;
                        Button(map, target.effect.targetLabel, 444, y, 116, 65,
                            target == option ? Hex(0x386659) : Border, () => SelectMarker(id), 15);
                        map.sizeDelta = new Vector2(map.sizeDelta.x, Mathf.Max(map.sizeDelta.y, y + 70));
                    }
                }
            }
            map.anchoredPosition = new Vector2(0, Mathf.Clamp(mapOffset, 0, Mathf.Max(0, map.sizeDelta.y - 505)));
            if (chapterView) RenderChapter(page);
            else if (influence) RenderInfluence(page, frame, option);
            else RenderDetail(page, frame);
            RenderTimeline(page, frame);
            if (showService) RenderServicePanel(page);
            if (live != null) UpdateLiveControls();
        }

        private void RenderServicePanel(Transform parent)
        {
            var panel = Box(parent, "Local service guide", 40, 94, 770, 352, Panel);
            Label(panel, chinese ? "本地服务" : "Local service", 16, 12, 430, 30, 22, Gold, true);
            Button(panel, chinese ? "中文" : "EN", 588, 10, 58, 34, Border, () => { chinese = !chinese; Render(); }, 16);
            if (cursor.Count > 0)
                Button(panel, chinese ? "关闭" : "Close", 655, 10, 96, 34, Border,
                    () => { showService = false; Render(); }, 16);
            Label(panel, chinese ? "档案可离线浏览。实时模式会连接本地 Python 服务。在项目根目录运行" :
                "Explore Archive offline. For Live, run this from the Python project folder.", 16, 54, 735, 42, 18);
            Label(panel, LaunchCommand, 16, 98, 612, 40, 18);
            Button(panel, chinese ? "复制" : "Copy", 655, 94, 96, 36, Border,
                () => GUIUtility.systemCopyBuffer = LaunchCommand, 16);
            var content = Scroll(panel, 16, 145, 735, 196);
            serviceDetails = Label(content, "", 0, 0, 730, 196, 17, Muted);
            UpdateServiceDetails();
        }

        private void UpdateServiceDetails()
        {
            if (serviceDetails == null) return;
            var snapshot = live?.Snapshot;
            string help = chinese ? "默认使用 CPU 上的 CfC。启动服务后选择 LIVE。可用 --backend script 运行脚本模式。" :
                "CfC runs on CPU by default. Select LIVE after startup. Use --backend script for scripted play.";
            if (live != null && !live.Connected)
                help = chinese ? "正在重试本地连接。请确认 Python 服务在 127.0.0.1:8765 运行。可随时浏览档案。" :
                    "Retrying automatically. Check the Python service at 127.0.0.1:8765. Archive is available.";
            else if (snapshot?.state == "error")
                help = snapshot.error + "\n" + (chinese ? "检查服务终端和模型。进入影响面板重新选择并推进。" :
                    "Check the service terminal and installed model. Return to the latest round to submit a fresh advance.");
            else if (snapshot != null)
                help = snapshot.telemetry == null ? (chinese ? "此服务没有运行指标。" : "Telemetry unavailable on this service.") : "";
            if (live == null && !string.IsNullOrEmpty(data?.model)) help += "\n" + T("Recorded model · ", "记录模型 · ") + data.model;
            serviceDetails.text = help + (live?.ConnectionError == null ? "" : "\n" + live.ConnectionError) + (snapshot?.telemetry == null ? "" : "\n" + snapshot.telemetry.Details(chinese));
            float height = Mathf.Max(196, serviceDetails.preferredHeight + 6);
            serviceDetails.rectTransform.sizeDelta = new Vector2(730, height);
            ((RectTransform)serviceDetails.transform.parent).sizeDelta = new Vector2(735, height);
        }

        private void RenderSourceControls(Transform parent)
        {
            Button(parent, live == null ? "LIVE" : "ARCHIVE", 490, 17, 108, 34, Hex(0x386659), ToggleLive, 16);
            if (live == null)
            {
                Button(parent, chinese ? "本地服务" : "Live setup", 608, 17, 150, 34, Border,
                    () => { showService = !showService; Render(); }, 16);
                Label(parent, T("Browse recorded rounds or start a live chapter", "浏览已记录的轮次或进入实时章节"), 490, 53, 575, 26, 16, Muted);
                return;
            }
            liveStep = liveAuto = liveAdvance = livePass = null;
            bool commands = live.Snapshot?.SupportsCommands == true;
            if (!commands)
            {
                liveStep = Button(parent, "STEP", 606, 17, 86, 34, Border,
                    () => { live.QueueStep(); UpdateLiveControls(); }, 16);
                liveAuto = Button(parent, "AUTO", 700, 17, 96, 34, Border,
                    () => { live.ToggleAuto(); UpdateLiveControls(); }, 16);
            }
            liveLatest = Button(parent, "LATEST", commands ? 606 : 804, 17, 96, 34, Border,
                () =>
                {
                    followNewest = true;
                    showChapter = live.Snapshot?.SupportsChapter == true && live.Snapshot.state == "finished";
                    showSetup = false;
                    Seek(cursor.Count - 1);
                }, 16);
            if (live.Snapshot?.SupportsChapter == true)
                Button(parent, live.Snapshot.state == "finished" ? "ENDING" :
                    live.Snapshot.canRestart ? "SETUP" : "CHAPTER", 710, 17, 110, 34, Border, () =>
                    {
                        showChapter = true;
                        showSetup = live.Snapshot.canRestart && live.Snapshot.state == "waiting";
                        Render();
                    }, 16).interactable = followNewest;
            if (pinned != null && cursor.Count > 0 && data.FrameAt(cursor.Index).ContainsSelection(pinned))
                Button(parent, $"FOCUS {pinned}", 828, 17, 172, 34, Border, () =>
                {
                    selected = pinned;
                    showChapter = showInfluence = false;
                    Render();
                }, 14);
            liveStatus = Label(parent, "", 490, 53, 580, 25, 17, Muted);
            if (cursor.Count > 0)
                Button(parent, chinese ? "服务" : "Service", 1210, 53, 96, 28, Border,
                    () => { showService = !showService; Render(); }, 15);
            UpdateLiveControls();
        }

        private void UpdateLiveControls()
        {
            var snapshot = live.Snapshot;
            if (cursor.Count > 0 && !followNewest) liveStatus.text = T("Historical frame · Select Latest to play", "历史画面 · 选择最新轮次继续");
            else if (!live.Connected)
                liveStatus.text = live.ConnectionError == null ? (chinese ? "连接中…" : "Connecting to local service…") :
                    T("Service offline · Reconnecting", "服务离线 · 正在重连");
            else if (snapshot.state == "error") liveStatus.text = T("Round failed · See Service for details", "本轮失败 · 查看服务详情");
            else if (!string.IsNullOrEmpty(live.CommandError)) liveStatus.text = live.CommandError;
            else if (live.ChangingChapter) liveStatus.text = chinese ? "已连接 · 更新章节…" : "Connected · Updating chapter…";
            else if (snapshot.state == "running" && snapshot.telemetry != null)
                liveStatus.text = $"{snapshot.telemetry.StageLabel(chinese)} · {snapshot.telemetry.elapsedSeconds} s";
            else if (snapshot.state == "running" || live.StartingRound)
                liveStatus.text = chinese ? $"已连接 · 正在处理第 {snapshot.replay.frames.Length + 1} 轮" :
                    $"Connected · Running round {snapshot.replay.frames.Length + 1}";
            else if (snapshot.state == "finished")
                liveStatus.text = chinese ? $"已结束 · 共 {snapshot.replay.frames.Length} 轮" :
                    $"Connected · Finished after {snapshot.replay.frames.Length} rounds";
            else if (!string.IsNullOrEmpty(snapshot.telemetry?.modelIssue)) liveStatus.text = chinese ?
                "模型未就绪 · 查看服务详情" : "Model unavailable · see Service";
            else liveStatus.text = snapshot.telemetry?.backend == "ollama" && !snapshot.telemetry.modelChecked ?
                (chinese ? "已连接 · 首次推进时检查模型" : "Connected · model checked on first advance") :
                (chinese ? "已连接 · 等待下一轮" : "Connected · Waiting for next round");
            UpdateServiceDetails();
            liveStatus.color = live.ConnectionError != null || live.CommandError != null || snapshot?.state == "error" ? Red : Muted;
            if (liveStep != null) liveStep.interactable = followNewest && live.CanStep;
            if (liveAuto != null)
            {
                liveAuto.interactable = (live.Auto || followNewest) && live.CanAuto;
                liveAuto.GetComponentInChildren<Text>().text = live.Auto ? "PAUSE" : "AUTO";
            }
            if (liveAdvance != null) liveAdvance.interactable = followNewest && live.CanAdvance && StagedOption() != null;
            if (livePass != null) livePass.interactable = followNewest && live.CanAdvance;
            if (applySetup != null) applySetup.interactable = live.CanChangeChapter && snapshot.canRestart && TrySeed(out _);
            if (saveLegacy != null) saveLegacy.interactable = live.CanChangeChapter && !snapshot.HasLegacy && legacyDraft != null;
            liveLatest.interactable = cursor.Count > 0 && !followNewest;
            if (livePass != null && !livePass.interactable && (live.StartingRound || snapshot?.state == "running"))
                livePass.GetComponentInChildren<Text>().text = T("Settling round…", "正在结算…");
            else if (livePass != null)
                livePass.GetComponentInChildren<Text>().text = T("Advance without intervention", "不干预并推进");
        }

        private LiveGrantOption StagedOption()
        {
            var snapshot = live?.Snapshot;
            return staged?.Matches(snapshot) == true ? snapshot.FindOption(staged.optionId) : null;
        }

        private bool TrySeed(out int seed) => int.TryParse(seedDraft, System.Globalization.NumberStyles.AllowLeadingSign,
            System.Globalization.CultureInfo.InvariantCulture, out seed);

        private void RenderChapter(Transform parent)
        {
            var snapshot = live.Snapshot;
            var chapter = snapshot.chapter;
            var panel = Box(parent, "Chapter", 1050, 149, 522, 727, Panel);
            Label(panel, showSetup ? T("Chapter setup", "章节设置") : snapshot.state == "finished" ? T("Chapter ending", "章节结局") : T("Chapter findings", "章节发现"),
                16, 12, 430, 30, 22, Gold, true);
            Button(panel, chinese ? "中文" : "EN", 455, 10, 48, 35, Border, () => { chinese = !chinese; Render(); }, 16);
            var content = panelContent = Scroll(panel, 12, 56, 498, 596);
            float y = 8;
            if (showSetup && snapshot.canRestart)
            {
                if (!string.IsNullOrWhiteSpace(data.initial?.premise))
                    y = Paragraph(content, data.initial.premise, 8, y, 472, 18, Muted) + 8;
                y = Paragraph(content, T("World seed", "世界种子"), 8, y, 472, 17);
                var field = Box(content, "World seed", 8, y, 220, 38, Border);
                var input = field.gameObject.AddComponent<InputField>();
                input.targetGraphic = field.GetComponent<Image>();
                input.textComponent = Label(field, "", 8, 2, 206, 34, 18, Ink, false, TextAnchor.MiddleLeft);
                input.characterLimit = 11;
                input.text = seedDraft;
                input.onValueChanged.AddListener(value => { seedDraft = value; UpdateLiveControls(); });
                Button(content, "USE SAME SEED", 238, y, 242, 38, Border,
                    () => input.text = snapshot.replay.seed.ToString(System.Globalization.CultureInfo.InvariantCulture), 16);
                y = Paragraph(content, T("Which question will you follow?", "你想追踪哪个问题？"), 8, y + 48, 472, 17, Gold);
                foreach (var question in snapshot.questions)
                {
                    Button(content, question.Label(chinese), 8, y, 472, 52,
                        question.id == questionDraft ? Hex(0x386659) : Border,
                        () => { questionDraft = question.id; Render(); }, 17);
                    y += 58;
                }
                y = Paragraph(content, "Applying setup replaces the active Live replay. The archive remains available.", 8, y, 472, 17, Muted);
                if (snapshot.HasLegacy)
                    y = RenderKeepsake(content, snapshot.legacy, y, "Keepsake to carry forward", true);
                if (snapshot.HasPreviousLegacy)
                    y = RenderKeepsake(content, snapshot.previousLegacy, y, "Previous chapter keepsake", false);
                applySetup = Button(panel, "APPLY SEED AND QUESTION", 16, 665, 320, 43, Hex(0x386659),
                    () =>
                    {
                        if (TrySeed(out int seed)) live.QueueChapter(snapshot.CreateNewRun(seed, questionDraft));
                        UpdateLiveControls();
                    }, 16);
                var continueSetup = Button(panel, snapshot.state == "finished" ? "BACK TO ENDING" : "TO INFLUENCE", 344, 665, 162, 43, Border,
                    () => { showSetup = false; showChapter = snapshot.state == "finished"; showInfluence = !showChapter; Render(); }, 15);
                continueSetup.GetComponentInChildren<Text>().text = snapshot.state == "finished" ? T("Back to ending", "返回结局") : T("Use current setup", "沿用当前设置");
                applySetup.GetComponentInChildren<Text>().text = T("Start with selected setup", "应用设置并开始");
            }
            else
            {
                var question = snapshot.questions.First(item => item.id == snapshot.questionId);
                y = Paragraph(content, question.Label(chinese), 8, y, 472, 22, Gold);
                y = Paragraph(content, $"Settled rounds {snapshot.revision}/{snapshot.maxRounds} · Focus {pinned ?? "none"}", 8, y, 472, 17, Muted);
                if (snapshot.state == "finished")
                {
                    y = Paragraph(content, chapter.endReason + " " + chapter.answer, 8, y, 472, 19);
                    var survivors = chapter.survivors;
                    y = Paragraph(content, $"Survivors ({survivors.Length}) · " +
                        (survivors.Length == 0 ? "None" : string.Join(", ", survivors)), 8, y, 472, 17);
                    y = Paragraph(content, "Organizations at chapter end", 8, y, 472, 17, Gold);
                    if (chapter.organizations.Length == 0)
                        y = Paragraph(content, "None", 8, y, 472, 17);
                    foreach (var organization in chapter.organizations)
                        y = Paragraph(content, $"{Display(organization.id, organization.name)} · {organization.members} active members · reserve {organization.reserve}",
                            8, y, 472, 17);
                }
                else if (chapter.findings.Length == 0)
                    y = Paragraph(content, "No qualifying finding in the settled rounds so far.", 8, y, 472, 17, Muted);
                foreach (var finding in chapter.findings)
                    y = RenderEvidenceLink(content, finding, y);
                y = Paragraph(content, $"Player interventions · {chapter.grantCount} used · {chapter.influenceSpent} influence spent",
                    8, y + 8, 472, 17, Gold);
                foreach (var frame in data.frames.Where(item => item.HasReceipt && item.receipt.action == "grant"))
                {
                    var grant = frame.events.FirstOrDefault(item => item.id == frame.receipt.eventId);
                    if (grant != null) y = RenderEvidenceLink(content, new LiveEvidence
                        { round = frame.round, eventId = grant.id, text = grant.text }, y);
                }
                y = Paragraph(content, $"Resident spending · {chapter.personalGifts} personal food gifts · " +
                    $"{chapter.voluntaryContributions} voluntary reserve contributions", 8, y + 8, 472, 17, Gold);
                y = Paragraph(content, $"Organization spending · {chapter.reserveSpent} food out of shared reserves. " +
                    "Reserve food is pooled.", 8, y, 472, 17, Muted);
                if (snapshot.state == "finished")
                {
                    if (snapshot.HasLegacy)
                        y = RenderKeepsake(content, snapshot.legacy, y, "Saved keepsake", true);
                    if (snapshot.HasPreviousLegacy)
                        y = RenderKeepsake(content, snapshot.previousLegacy, y, "Previous chapter keepsake", false);
                    if (snapshot.HasLegacy)
                    {
                        foreach (var entry in chapter.entries.Where(item => item.id != "none" && item.id != snapshot.legacy.entry.id))
                            y = RenderEvidenceLink(content, entry.evidence, y);
                    }
                    else
                    {
                        y = Paragraph(content, "Choose one keepsake", 8, y + 8, 472, 18, Gold);
                        foreach (var entry in chapter.entries)
                        {
                            Button choice = null;
                            choice = Button(content, entry.name, 8, y, 472, 37, Border, () =>
                            {
                                if (selectedLegacy != null) selectedLegacy.targetGraphic.color = Border;
                                selectedLegacy = choice;
                                choice.targetGraphic.color = Hex(0x386659);
                                legacyDraft = entry.id;
                                UpdateLiveControls();
                            }, 16);
                            if (entry.id == legacyDraft)
                            {
                                selectedLegacy = choice;
                                choice.targetGraphic.color = Hex(0x386659);
                            }
                            y += 41;
                            if (entry.id != "none") y = RenderEvidenceLink(content, entry.evidence, y);
                        }
                        saveLegacy = Button(panel, "SAVE KEEPSAKE", 16, 665, 220, 43, Hex(0x386659),
                            () => { live.QueueChapter(snapshot.CreateKeep(legacyDraft)); UpdateLiveControls(); }, 16);
                    }
                    Button(panel, "NEW CHAPTER", 286, 665, 220, 43, Border,
                        () => { showSetup = true; Render(); }, 16);
                }
                else if (snapshot.HasPreviousLegacy)
                    y = RenderKeepsake(content, snapshot.previousLegacy, y, "Previous chapter keepsake", false);
            }
            content.sizeDelta = new Vector2(498, Mathf.Max(596, y + 16));
        }

        private float RenderKeepsake(Transform content, LiveKeepsake keepsake, float y, string title, bool link)
        {
            y = Paragraph(content, $"{title} · Seed {keepsake.seed} · {keepsake.entry.name}", 8, y + 8, 472, 17, Gold);
            if (!link) y = Paragraph(content, $"Run {keepsake.runId} · {keepsake.questionId}", 8, y, 472, 15, Muted);
            if (keepsake.entry.id == "none") return y;
            var evidence = keepsake.entry.evidence;
            return link ? RenderEvidenceLink(content, evidence, y) :
                Paragraph(content, $"Round {evidence.round} · {evidence.eventId} · {evidence.text}", 8, y, 472, 16);
        }

        private float RenderEvidenceLink(Transform content, LiveEvidence evidence, float y)
        {
            y = Paragraph(content, evidence.text, 8, y, 472, 17);
            if (!string.IsNullOrEmpty(evidence.eventId))
            {
                var link = Button(content, $"ROUND {evidence.round} · {evidence.eventId}", 8, y, 236, 32, Border,
                    () => OpenEvidence(evidence.round, evidence.eventId), 14);
                link.GetComponentInChildren<Text>().text = T("View record · Round ", "查看记录 · 轮次 ") + evidence.round;
            }
            else
            {
                Button(content, "STARTING ROSTER", 8, y, 184, 32, Border, () => OpenEvidence(0, evidence.subjectId), 14);
                Button(content, $"ROUND {evidence.round} · {evidence.subjectId}", 202, y, 236, 32, Border,
                    () => OpenEvidence(evidence.round, evidence.subjectId), 14);
            }
            return y + 38;
        }

        private void OpenEvidence(int round, string id)
        {
            int index = data.FindEvidenceFrame(round, id);
            if (index < 0) return;
            selected = id;
            showChapter = showInfluence = false;
            Seek(index);
        }

        private void RenderInfluence(Transform parent, ReplayFrame frame, LiveGrantOption selectedOption)
        {
            var snapshot = live.Snapshot;
            var panel = Box(parent, "Intervention Tray", 1050, 149, 522, 727, Panel);
            Label(panel, T("Intervention", "干预"), 16, 12, 272, 30, 22, Gold, true);
            Label(panel, $"{snapshot.remainingCharges} available", 280, 12, 160, 30, 18, Green, false, TextAnchor.MiddleRight);
            Button(panel, chinese ? "中文" : "EN", 455, 10, 48, 35, Border, () => { chinese = !chinese; Render(); }, 16);

            var content = panelContent = Scroll(panel, 12, 56, 498, 596);
            float y = 8;
            if (selectedOption != null)
            {
                y = Paragraph(content, $"Cost {selectedOption.cost} influence", 8, y + 6, 472, 20, Gold);
                y = Paragraph(content, FactionLabel(frame, selectedOption.effect.targetId, selectedOption.effect.targetLabel), 8, y, 472, 21, Green);
                y = Paragraph(content, selectedOption.description, 8, y, 472, 18);
                y = Paragraph(content, selectedOption.accessTerms, 8, y + 4, 472, 17, Muted);
            }
            if (snapshot.state == "running")
                y = Paragraph(content, T("This round is settling. Select a resident to inspect the last settled record.", "本轮结算中，可选择居民查看已结算的记录。"), 8, y, 472, 18, Muted);
            if (snapshot.AcceptsAdvance && snapshot.options.Length == 0)
                y = Paragraph(content, "No intervention is available this round. You can pass to advance.", 8, y + 8, 472, 18, Muted);
            if (snapshot.options.Length > 0)
                y = Paragraph(content, T("Choose a power", "选择干预方式"), 8, y + 8, 472, 19, Gold);
            foreach (var group in snapshot.options.GroupBy(item => item.PowerKey))
            {
                var first = group.First();
                string label = chinese && !string.IsNullOrEmpty(first.labelZh) ? first.labelZh : first.label;
                var button = Button(content, $"{label}   ·   {first.cost}", 8, y, 472, 38,
                    power == group.Key ? Hex(0x386659) : Border, () =>
                    {
                        power = group.Key;
                        var sources = group.Select(item => item.effect.sourceEventId).Distinct().ToArray();
                        source = sources.Length == 1 ? sources[0] : null;
                        staged = null;
                        Render();
                    }, 17);
                button.name = "Power " + group.Key;
                y += 44;
            }
            foreach (var record in snapshot.options.Where(item => item.PowerKey == power &&
                !string.IsNullOrEmpty(item.effect.sourceEventId)).GroupBy(item => item.effect.sourceEventId))
            {
                var effect = record.First().effect;
                var index = data.FindEvidenceFrame(effect.sourceRound, record.Key);
                string fact = index < 0 ? record.Key : data.FrameAt(index).events.FirstOrDefault(e => e.id == record.Key)?.text ?? record.Key;
                var button = Button(content, $"R{effect.sourceRound}   {fact}", 8, y, 472, 62,
                    source == record.Key ? Hex(0x386659) : Border,
                    () => { source = record.Key; staged = null; Render(); }, 16);
                button.name = "Source " + record.Key;
                y += 68;
            }
            var destinations = snapshot.Destinations(power, source);
            if (destinations.Length > 0)
                y = Paragraph(content, T("Choose a destination on the map or below", "在地图或列表中选择目标"), 8, y, 472, 17, Gold);
            foreach (var option in destinations)
            {
                var button = Button(content, FactionLabel(frame, option.effect.targetId, option.effect.targetLabel),
                    8, y, 472, 38, option == selectedOption ? Hex(0x386659) : Border,
                    () => { staged = snapshot.CreateCommand(option.id); Render(); }, 17);
                button.name = "Destination " + option.id;
                y += 44;
            }
            content.sizeDelta = new Vector2(498, Mathf.Max(596, y + 16));
            liveAdvance = Button(panel, "CONFIRM ADVANCE", 16, 666, 490, 43, Hex(0x386659), () => SubmitAdvance(staged));
            liveAdvance.GetComponentInChildren<Text>().text = selectedOption == null ? T("Select a destination", "请选择目标") :
                T("Confirm & advance", "确认并推进") + $" · {selectedOption.effect.targetLabel}";
        }

        private void SubmitAdvance(LiveAdvanceCommand command)
        {
            if (!live.CanAdvance || !followNewest || command == null || !command.Matches(live.Snapshot)) return;
            if (command.action == "grant" && live.Snapshot.FindOption(command.optionId) == null) return;
            live.QueueAdvance(command);
            UpdateLiveControls();
        }

        private float RenderReceipt(Transform content, ReplayFrame frame, float y, bool link)
        {
            var receipt = frame.receipt;
            if (!frame.HasReceipt) return y;
            var grant = frame.events.FirstOrDefault(record => record.id == receipt.eventId);
            y = Paragraph(content, T("Your round ", "你的轮次 ") + receipt.revision + T(" choice", "选择"), 8, y, 472, 17, Gold);
            y = Paragraph(content, grant?.text ?? (receipt.action == "pass" ? "Passed" : "Grant settled"), 8, y, 472, 18);
            y = Paragraph(content, $"Spent {receipt.cost} influence · {receipt.remainingCharges} remaining",
                8, y, 472, 17, Muted);
            if (grant != null && link)
            {
                var receiptLink = Button(content, $"OPEN EVENT {grant.id}", 8, y + 2, 202, 33, Border,
                    () => { selected = grant.id; showChapter = showInfluence = false; Render(); }, 15);
                receiptLink.GetComponentInChildren<Text>().text = T("Open receipt", "查看回执");
                y += 39;
            }
            if (grant?.kind == "reserve_hearing")
            {
                var decision = frame.events.FirstOrDefault(item => item.sourceEventId == grant.id);
                if (decision != null) y = RenderEvidenceLink(content, new LiveEvidence
                    { round = frame.round, eventId = decision.id, text = decision.text }, y);
            }
            if (grant?.kind == "verified_account")
                y = RenderEvidenceLink(content, new LiveEvidence { round = grant.effect.sourceRound,
                    eventId = grant.effect.sourceEventId, text = chinese ? "原始赠予记录" : "Original gift record" }, y);
            return y;
        }

        private void Metric(Transform parent, float x, string title, int amount, Color accent)
        {
            Box(parent, title, x, 13, 3, 23, accent);
            Label(parent, title, x + 12, 8, 157, 32, 18, Muted, false, TextAnchor.MiddleLeft);
            Label(parent, amount.ToString(), x + 156, 6, 57, 36, 23, Ink, true, TextAnchor.MiddleRight);
        }

        internal Color FactionColor(string id)
        {
            switch (settlement.CampSlot(id) % 5)
            {
                case 0: return Hex(0x87B8E4);
                case 1: return Hex(0xD18B74);
                case 2: return Green;
                case 3: return Gold;
                default: return Muted;
            }
        }

        private string FactionLabel(ReplayFrame frame, string id, string fallback = null) =>
            Display(id, frame.factions.FirstOrDefault(f => f.id == id)?.name ?? fallback);

        private void RenderDetail(Transform parent, ReplayFrame frame)
        {
            var panel = Box(parent, "Inspector", 1050, 149, 522, 727, Panel);
            bool initial = frame.round == 0;
            ReplayAgent agent = frame.agents.FirstOrDefault(a => a.id == selected);
            ReplayFaction faction = frame.factions.FirstOrDefault(f => f.id == selected);
            ReplayResourcePoint point = (frame.points ?? Array.Empty<ReplayResourcePoint>()).FirstOrDefault(p => p.id == selected);
            ReplayEvent evidence = frame.events.FirstOrDefault(record => record.id == selected);
            string title = faction != null ? T("District", "组织") : point != null ? T("Resource site", "资源点")
                : agent != null ? T("Resident", "居民") : evidence != null ? T("Event record", "事件记录")
                : initial ? T("Founding record", "初始记录") : T("Round chronicle", "本轮纪事");
            Label(panel, title, 16, 12, 374, 27, 22, Gold, true);
            Button(panel, chinese ? "中文" : "EN", 397, 10, 48, 35, Border, () => { chinese = !chinese; Render(); }, 16);
            Button(panel, "Summary", 449, 10, 64, 35, Border, () => { selected = null; Render(); }, 12);
            var content = panelContent = Scroll(panel, 12, 56, 498, 656);
            float y = 8;
            if (live?.Snapshot?.SupportsChapter == true && selected != null &&
                (agent != null || faction != null || selected == pinned))
            {
                bool isPinned = selected == pinned;
                Button(content, isPinned ? "UNPIN FOCUS" : "PIN FOCUS", 8, y, 168, 33, isPinned ? Hex(0x386659) : Border,
                    () => { pinned = isPinned ? null : selected; Render(); }, 15);
                y += 40;
            }
            if (agent != null)
            {
                var identity = Box(content, "Resident card", 8, y, 472, 88, Bg);
                Color accent = FactionColor(agent.faction);
                Box(identity, "Affiliation", 0, 8, 4, 72, accent);
                var portrait = Rect(identity, "Portrait", 14, 10, 48, 66).gameObject.AddComponent<RawImage>();
                portrait.texture = settlement.Pawn(accent, agent.npc);
                portrait.raycastTarget = false;
                Label(identity, agent.id, 78, 7, 370, 36, 27, Ink, true);
                Label(identity, FactionLabel(frame, agent.faction) + (agent.npc ? " · NPC" : ""), 78, 46, 376, 32, 20, accent);
                y += 98;
                y = Paragraph(content, initial ? T("At chapter start", "章节开始时") : T("At decision time", "决策时"), 8, y, 472, 17, Gold);
                y = Paragraph(content, T("Health", "健康") + $" {agent.health}    " + T("Lifespan", "寿命") + $" {agent.life}    " +
                    T("Food", "食物") + $" {agent.food}    " + T("Energy", "能量") + $" {agent.energy}", 8, y, 472, 19);
                foreach (var trait in agent.RecordedTraits(data.presentationVersion == 0))
                {
                    var chip = Box(content, "Trait " + trait.id, 8, y, 472, 29, Border);
                    Label(chip, Display(trait.id), 10, 1, 365, 27, 16, Ink, false, TextAnchor.MiddleLeft);
                    Label(chip, trait.value.ToString("0.##"), 379, 1, 80, 27, 18, Green, true, TextAnchor.MiddleRight);
                    y += 33;
                }
                if (!initial)
                {
                    y = Paragraph(content, agent.departed ? "Departed this round" :
                        $"End-of-round affiliation · {FactionLabel(frame, agent.endFaction ?? agent.faction)}",
                        8, y + 4, 472, 18, agent.departed ? Red : Gold);
                    y = Paragraph(content, "Decision: " + agent.action, 8, y + 8, 472, 20, Green);
                    y = Paragraph(content, agent.reason, 8, y, 472, 17, Muted);
                    if (agent.verifiedAccounts?.Length > 0)
                    {
                        y = Paragraph(content, chinese ? "决策时已获知的核实记录" : "Verified accounts known at decision time",
                            8, y + 8, 472, 18, Gold);
                        foreach (var account in agent.verifiedAccounts)
                            y = RenderEvidenceLink(content, account, y);
                    }
                    y = RenderDirectEvidence(content, frame, y + 8);
                    Button(content, T("Settled relationships", "轮末关系") + $" ({agent.relationships.Length})", 8, y + 8, 472, 36, Border,
                        () => { showRelationships = !showRelationships; RenderKeepingScroll(); }, 17);
                    y += 48;
                    if (showRelationships)
                    {
                        if (agent.relationships.Length == 0) y = Paragraph(content, "No recorded relationship changes yet.", 8, y, 472, 17, Muted);
                        foreach (var relation in agent.relationships.OrderByDescending(r => Mathf.Abs(r.value)))
                        {
                            y = Paragraph(content, $"{relation.other}   {relation.value:+0.00;-0.00;0.00}", 12, y, 464, 18,
                                relation.value >= 0 ? Green : Red);
                        }
                    }
                }
            }
            else if (faction != null)
            {
                y = Paragraph(content, Display(faction.id, faction.name), 8, y, 472, 24, FactionColor(faction.id));
                y = Paragraph(content, $"{(initial ? "At chapter start" : "End of round")}: {faction.members} active members", 8, y, 472, 20);
                if (!string.IsNullOrEmpty(faction.leader))
                {
                    var leader = initial ? $"Leader {faction.leader}" : $"Leader {faction.leader}  ·  Support {faction.support:P0}";
                    y = Paragraph(content, leader, 8, y, 472, 20, Green);
                }
                if (!string.IsNullOrEmpty(faction.reservePolicy))
                    y = Paragraph(content, $"Food reserve {faction.reserve}  ·  Access {Display(faction.reservePolicy)}", 8, y, 472, 18);
                y = Paragraph(content, T("Residents", "居民"), 8, y + 10, 472, 19, Gold);
                foreach (var member in frame.agents.Where(a => (a.endFaction ?? a.faction) == faction.id && !a.departed))
                {
                    Button(content, member.id + (member.id == faction.leader ? "  ·  Leader" : "")
                        + (member.npc ? "  ·  NPC" : "  ·  Agent"), 8, y, 236, 33, Border,
                        () => { selected = member.id; Render(); }, 16);
                    y += 38;
                }
                if (faction.id == "independent" && frame.arrivals != null)
                    foreach (string arrival in frame.arrivals)
                    {
                        Button(content, arrival + "  ·  New arrival", 8, y, 236, 33, Border, () => { selected = arrival; Render(); }, 16);
                        y += 38;
                    }
                if (!initial) y = RenderDirectEvidence(content, frame, y + 8);
            }
            else if (point != null)
            {
                y = Paragraph(content, point.id + "  ·  " + Display(point.id, point.label), 8, y, 472, 24, Gold);
                y = Paragraph(content, "Status: " + point.status, 8, y, 472, 20, Green);
                y = Paragraph(content, $"Type: {Display(point.type)}\nQuantity: {point.quantity}\nRecorded expiry: round {point.expiresAfter}", 8, y, 472, 18);
                if (!string.IsNullOrEmpty(point.groupAccess))
                    y = Paragraph(content, $"Group access: {FactionLabel(frame, point.groupAccess)}", 8, y, 472, 18);
                y = Paragraph(content, T("Recorded site events", "资源点事件"), 8, y + 12, 472, 19, Gold);
                foreach (var record in frame.events.Where(e => e.target == point.id || e.effect?.pointId == point.id))
                    y = RenderEvidenceLink(content, new LiveEvidence { round = frame.round, eventId = record.id, text = record.text }, y);
            }
            else if (evidence != null)
            {
                y = RenderEventList(content, new[] { evidence }, y);
                if (!string.IsNullOrEmpty(evidence.effect?.targetId))
                    y = Paragraph(content, $"Recipient {FactionLabel(frame, evidence.effect.targetId, evidence.effect.targetLabel)} · Access {evidence.effect.access}",
                        8, y, 472, 17, Muted);
            }
            else if (initial)
            {
                y = Paragraph(content, frame.premise, 8, y, 472, 20);
                y = Paragraph(content, $"Station capacity {frame.stationSlots} · Energy per allocation {frame.stationYield}", 8, y, 472, 17, Muted);
                y = Paragraph(content, "The chapter starts here. Decisions and events appear after the first advance.", 8, y, 472, 17, Muted);
            }
            else
            {
                if ((frame.arrivals ?? Array.Empty<string>()).Contains(selected))
                    y = Paragraph(content, $"{selected} arrived this round. Their first decision will be recorded next round.", 8, y, 472, 18, Green);
                else if (!string.IsNullOrEmpty(selected))
                    y = Paragraph(content, $"{selected} has no decision record this round.", 8, y, 472, 18, Muted);
                var summary = chinese && !string.IsNullOrEmpty(frame.summaryZh?.headline) ? frame.summaryZh : frame.summary;
                y = Paragraph(content, string.IsNullOrWhiteSpace(summary?.headline) ?
                    frame.events.FirstOrDefault()?.text ?? T("No events recorded", "无事件记录") : summary.headline, 8, y, 472, 24, Gold);
                y = RenderReceipt(content, frame, y + 8, link: true);
                foreach (var summaryPoint in summary?.points ?? Array.Empty<ReplayPoint>())
                {
                    y = Paragraph(content, summaryPoint.text, 8, y + 6, 472, 18);
                    var links = (summaryPoint.evidence_ids ?? Array.Empty<string>())
                        .Where(id => data.FindEvidenceFrame(frame.round, id) >= 0).ToArray();
                    for (int i = 0; i < links.Length; i++)
                    {
                        string id = links[i];
                        var link = Button(content, id, 8 + (i % 2) * 240, y + (i / 2) * 35,
                            232, 31, Border, () => OpenEvidence(frame.round, id), 15);
                        var record = frame.events.FirstOrDefault(item => item.id == id);
                        link.GetComponentInChildren<Text>().text = (record?.kind?.Replace('_', ' ') ?? id) +
                            $"  › {i + 1}";
                    }
                    y += ((links.Length + 1) / 2) * 35;
                }
                y = Paragraph(content, $"{frame.active} active of {frame.population} registered · {frame.relationshipChanges} relationship changes · " +
                    $"{frame.deaths.Length} departures", 8, y + 4, 472, 16, Muted);
                if (cursor.Index > 0)
                {
                    var previous = data.FrameAt(cursor.Index - 1);
                    y = Paragraph(content, $"Food {frame.food - previous.food:+#;-#;0} · Energy {frame.energy - previous.energy:+#;-#;0} " +
                        T("since the previous frame", "相较上一画面"), 8, y, 472, 16, Muted);
                }
                Button(content, T("All round records", "本轮全部记录") + $"  ·  {frame.events.Length}", 8, y + 8, 472, 38, Border,
                    () => { showRecords = !showRecords; RenderKeepingScroll(); }, 17);
                y += 50;
                if (showRecords)
                    foreach (var record in frame.events)
                        y = RenderEvidenceLink(content, new LiveEvidence { round = frame.round, eventId = record.id, text = record.text }, y);
            }
            content.sizeDelta = new Vector2(498, Mathf.Max(656, y + 16));
        }

        private float RenderDirectEvidence(Transform content, ReplayFrame frame, float y)
        {
            string subject = selected;
            var evidenceFrames = data.frames.Where(item => item.round <= frame.round);
            var records = evidenceFrames.SelectMany(item => item.events
                .Where(record => record.actor == subject || record.target == subject || record.effect?.targetId == subject)
                .Select(record => new LiveEvidence { round = item.round, eventId = record.id, text = record.text })).ToArray();
            y = Paragraph(content, $"Direct records for {subject} · through round {frame.round}", 8, y, 472, 17, Gold);
            var recent = records.Where(record => record.round == frame.round).ToArray();
            if (recent.Length == 0)
                y = Paragraph(content, "No direct records this round.", 8, y, 472, 16, Muted);
            foreach (var record in recent.Length > 0 ? recent : records.TakeLast(2).Reverse())
                y = RenderEvidenceLink(content, record, y);
            return y;
        }

        private float RenderEventList(Transform content, System.Collections.Generic.IEnumerable<ReplayEvent> records, float y)
        {
            foreach (var record in records)
            {
                y = Paragraph(content, record.id + "  " + record.kind.Replace('_', ' ').ToUpperInvariant(), 8, y + 7, 472, 14, Muted);
                y = Paragraph(content, record.text, 8, y, 472, 17);
            }
            return y;
        }

        private void RenderTimeline(Transform parent, ReplayFrame frame)
        {
            var panel = Box(parent, "Timeline", 28, 716, 1010, 160, Panel);
            var summary = chinese && !string.IsNullOrEmpty(frame.summaryZh?.headline) ? frame.summaryZh : frame.summary;
            string question = live?.Snapshot?.questions?.FirstOrDefault(q => q.id == live.Snapshot.questionId)?.Label(chinese);
            string headline = frame.round == 0 ? T("A new chapter begins", "新的章节开始") : summary?.headline;
            if (string.IsNullOrWhiteSpace(headline)) headline = frame.events.FirstOrDefault()?.text;
            Label(panel, headline ?? T("Settlement record", "聚落记录"), 14, 6, 980, 45, 19, Ink, true);
            Label(panel, question ?? T("★ Leader    → Joined    + Arrival    † Departure    ·    Green lines show recorded aid", "★ 领袖    → 加入    + 抵达    † 离开    ·    绿线表示援助记录"),
                14, 54, 980, 25, 16, Gold);
            int count = Mathf.Min(cursor.Count, 24);
            int start = Mathf.Clamp(cursor.Index - count / 2, 0, cursor.Count - count);
            float step = Mathf.Min(55, 982f / count);
            for (int i = start; i < start + count; i++)
            {
                int index = i;
                var marker = data.FrameAt(i);
                Button(panel, marker.round.ToString(), 12 + step * (i - start), 80, step - 2, 34,
                    i == cursor.Index ? Hex(0x8A6840) : i <= cursor.Index && (marker.deaths?.Length ?? 0) > 0 ? Hex(0x613E3D) : Border,
                    () => { playing = false; Seek(index); }, 17);
            }
            Button(panel, "< PREV", 12, 119, 110, 34, Border, () => { playing = false; Seek(cursor.Index - 1); }).interactable = cursor.Index > 0;
            if (live == null)
                Button(panel, playing ? "PAUSE" : "PLAY", 130, 119, 128, 34, Hex(0x386659), () =>
                {
                    playing = !playing;
                    Seek(playing && cursor.Index == cursor.Count - 1 ? 0 : cursor.Index);
                });
            Button(panel, "NEXT >", live == null ? 266 : 130, 119, 110, 34, Border,
                () => { playing = false; MoveTo(cursor.Index + 1, cursor.Index + 1 < cursor.Count); }).interactable = cursor.Index < cursor.Count - 1;
            if (live?.Snapshot?.SupportsCommands == true && live.Snapshot.state != "finished")
            {
                bool choosing = showInfluence && !showChapter && followNewest;
                var intervene = Button(panel, choosing ? "INSPECT" : "INFLUENCE", 388, 117, 186, 38, Border, () =>
                {
                    showInfluence = !choosing;
                    showChapter = showSetup = false;
                    Render();
                }, 18);
                intervene.interactable = followNewest && !(showSetup && showChapter);
            }
            if (live?.Snapshot?.SupportsCommands == true && followNewest && live.Snapshot.state != "finished" &&
                !(showSetup && showChapter))
            {
                livePass = Button(panel, "PASS", 586, 117, 410, 38,
                    StagedOption() == null ? Hex(0x33675D) : Border,
                    () => SubmitAdvance(live.Snapshot.CreateCommand(null)), 18);
                livePass.GetComponentInChildren<Text>().text = T("Advance without intervention", "不干预并推进");
            }
            else
            {
                string state = live != null && !followNewest ? T("History · Latest returns to play", "历史 · 选择最新轮次继续") :
                    frame.round == 0 ? T("Initial settlement", "初始聚落") :
                    $"Round {frame.round}   ·   {frame.events.Length} records   ·   {frame.agents.Length} decisions";
                Label(panel, state, 582, 117, 412, 33, 17, Muted, false, TextAnchor.MiddleRight);
            }
        }
    }
}
