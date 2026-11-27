using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;
using UnityEngine.UI;

namespace AISociety.Replay
{
    // Positions are presentation-only. No simulated geography is inferred from the archive.
    public static class SettlementLayout
    {
        public static Vector2 CampOrigin(int slot) => new Vector2(slot % 2 == 0 ? 20 : 573, 14 + slot / 2 * 246);
        public static float ResidentScale(int count) => Mathf.Min(1f, 140f / (Mathf.Max(1, (count + 3) / 4) * 28f));

        public static Vector2 ResidentPosition(int campSlot, int index, int count = 1)
        {
            var origin = CampOrigin(campSlot);
            return origin + new Vector2(130 + (index % 4) * 70, 64 + (index / 4) * 28 * ResidentScale(count));
        }

        public static Dictionary<string, int> CampSlots(ReplayData data)
        {
            var slots = new Dictionary<string, int>();
            for (int index = 0; index < data.FrameCount; index++)
                foreach (var faction in data.FrameAt(index).factions)
                    if (!slots.ContainsKey(faction.id)) slots.Add(faction.id, slots.Count);
            return slots;
        }
    }

    internal sealed class SettlementMapView : IDisposable
    {
        private readonly ReplayViewer viewer;
        private Dictionary<string, int> slots;
        private readonly SettlementMarker district = Resources.Load<GameObject>("Settlement/District").GetComponent<SettlementMarker>();
        private readonly SettlementMarker resident = Resources.Load<GameObject>("Settlement/Resident").GetComponent<SettlementMarker>();
        private readonly SettlementMarker resource = Resources.Load<GameObject>("Settlement/Resource").GetComponent<SettlementMarker>();
        private readonly Dictionary<string, Texture2D> textures = new Dictionary<string, Texture2D>();
        private static readonly Color Stone = ReplayViewer.Hex(0x8D8C76);
        private static readonly Color Sand = ReplayViewer.Hex(0x343B35);
        private static readonly Color Trail = ReplayViewer.Hex(0x6C6450);
        private static readonly Color Cream = ReplayViewer.Hex(0xE8D9B8);
        private static readonly Color Faded = ReplayViewer.Hex(0xA9A69D);
        private static readonly Color Accent = ReplayViewer.Hex(0xE5BF74);

        public SettlementMapView(ReplayViewer viewer, ReplayData data)
        {
            this.viewer = viewer;
            SetReplay(data);
        }

        public void SetReplay(ReplayData data) => slots = SettlementLayout.CampSlots(data);

        public int CampSlot(string id) => slots.TryGetValue(id, out int slot) ? slot : 0;

        public void Dispose()
        {
            foreach (Texture2D texture in textures.Values) UnityEngine.Object.Destroy(texture);
            textures.Clear();
        }

        public void Draw(RectTransform map, ReplayFrame frame, string selected, bool animate, Action<string> select)
        {
            int maxSlot = frame.factions.Max(f => slots[f.id]);
            var points = frame.points ?? Array.Empty<ReplayResourcePoint>();
            float height = Mathf.Max(505, (maxSlot / 2 + 1) * 246 + 12, points.Length * 70 + 12);
            map.sizeDelta = new Vector2(1010, height);
            Image(map, "Settlement terrain", Terrain((int)height), Vector2.zero, 1010, height);
            foreach (var group in frame.factions)
                DrawCamp(map, group, frame, selected == group.id, select);

            var starts = Positions(frame, false);
            var ends = Positions(frame, true);
            var counts = frame.agents.GroupBy(a => a.endFaction ?? a.faction)
                .ToDictionary(g => g.Key, g => g.Count());
            counts["independent"] = (counts.TryGetValue("independent", out int independentCount) ? independentCount : 0)
                + (frame.arrivals ?? Array.Empty<string>()).Length;
            foreach (var aid in frame.events.Where(e => e.kind == "aid").Take(3))
                if (ends.TryGetValue(aid.actor, out Vector2 from) && ends.TryGetValue(aid.target, out Vector2 to))
                    DrawAidLink(map, from, to, animate);
            foreach (var agent in frame.agents)
            {
                var end = ends[agent.id];
                string endFaction = agent.endFaction ?? agent.faction;
                bool moved = agent.faction != endFaction;
                DrawResident(map, agent.id, end, viewer.FactionColor(agent.endFaction ?? agent.faction),
                    agent.npc, agent.departed, frame.factions.Any(f => f.leader == agent.id),
                    selected == agent.id, moved, animate && moved ? starts[agent.id] : end, select,
                    SettlementLayout.ResidentScale(counts[endFaction]));
            }
            foreach (string id in frame.arrivals ?? Array.Empty<string>())
                if (ends.TryGetValue(id, out Vector2 position))
                    DrawResident(map, id, position, viewer.FactionColor("independent"), false,
                        false, false, selected == id, true, position, select,
                        SettlementLayout.ResidentScale(counts["independent"]), true, animate);
            for (int i = 0; i < points.Length; i++)
                DrawResource(map, points[i], i, height, points[i].id == selected, animate, select);
        }

        private Dictionary<string, Vector2> Positions(ReplayFrame frame, bool end)
        {
            var result = new Dictionary<string, Vector2>();
            foreach (var group in frame.factions)
            {
                var ids = frame.agents.Where(a =>
                        (end ? a.endFaction ?? a.faction : a.faction) == group.id)
                    .Select(a => a.id).OrderBy(id => id).ToList();
                if (end && group.id == "independent")
                    ids.AddRange((frame.arrivals ?? Array.Empty<string>()).Where(id => !ids.Contains(id)));
                for (int i = 0; i < ids.Count; i++)
                    result[ids[i]] = SettlementLayout.ResidentPosition(slots[group.id], i, ids.Count);
            }
            return result;
        }

        private void DrawCamp(Transform map, ReplayFaction group, ReplayFrame frame, bool selected, Action<string> select)
        {
            Color accent = viewer.FactionColor(group.id);
            Vector2 origin = SettlementLayout.CampOrigin(slots[group.id]);
            bool independent = group.id == "independent";
            var lot = UnityEngine.Object.Instantiate(district, map).Present(group.id, origin,
                selected ? new Color(0.35f, 0.29f, 0.14f, 0.78f) : Color.Lerp(ReplayViewer.Hex(0x202C2C), accent, .08f),
                select, viewer.Display(group.id, group.name), viewer.MapFont, accent,
                viewer.Icon(group.id) ?? Building(accent, independent));
            lot.GetComponent<Image>().sprite = viewer.PanelSprite;
            lot.GetComponent<Image>().type = UnityEngine.UI.Image.Type.Sliced;
            var landmark = lot.GetComponentInChildren<RawImage>();
            // A translucent relief plate sits behind the settlement symbols and roster.
            var relief = ReplayViewer.Rect(lot, "District relief", 4, 60, 408, 144).gameObject.AddComponent<RawImage>();
            relief.texture = Terrain(505);
            relief.uvRect = new Rect((slots[group.id] % 3) * .12f, .08f, .58f, .74f);
            relief.color = new Color(.82f, .88f, .80f, .66f);
            relief.raycastTarget = false;
            relief.transform.SetAsFirstSibling();
            viewer.Box(lot, "District banner", 10, 2, 76, 2, accent);
            viewer.Box(lot, "District rule", 10, 58, 396, 1, Color.Lerp(accent, Sand, .65f));
            landmark.rectTransform.anchoredPosition = new Vector2(20, -89);
            landmark.rectTransform.sizeDelta = new Vector2(84, 64);
            Image(lot, "Outbuilding", Building(accent, true), new Vector2(74, 134), 43, 35);
            Image(lot, "Storehouse", Building(accent, false), new Vector2(8, 139), 57, 46);
            string leader = string.IsNullOrEmpty(group.leader) ? (independent ? viewer.T("Unaffiliated", "无隶属") : viewer.T("No leader", "无领袖")) : viewer.T("Leader ", "领袖 ") + group.leader;
            if (frame.round > 0 && !string.IsNullOrEmpty(group.leader)) leader += $"  ·  {group.support:P0} " + viewer.T("support", "支持");
            viewer.Label(lot, group.members + viewer.T(" residents", " 位居民") + "    ·    " + leader, 10, 36, 398, 24, 16, Cream);
            Image(lot, "Shelter", Building(accent, true), new Vector2(50, 162), 38, 29);
            Image(lot, "Supply stack", ResourceArt("food"), new Vector2(92, 174), 22, 19);
            if (!independent && frame.round > 0)
            {
                viewer.Box(lot, "Support background", 9, 195, 124, 5, ReplayViewer.Hex(0x343F3B));
                viewer.Box(lot, "Support bar", 9, 195, 124 * Mathf.Clamp01(group.support), 5, accent);
            }
            int actual = frame.agents.Count(a => (a.endFaction ?? a.faction) == group.id && !a.departed);
            if (independent) actual += (frame.arrivals ?? Array.Empty<string>()).Length;
            if (actual == 0) viewer.Label(lot, "No active residents", 145, 179, 252, 24, 15, Faded);
        }

        private void DrawResident(Transform map, string id, Vector2 target, Color accent, bool npc,
            bool departed, bool leader, bool selected, bool changed, Vector2 start, Action<string> select,
            float scale, bool arrival = false, bool animateArrival = false)
        {
            Color body = departed ? ReplayViewer.Hex(0x777B78) : accent;
            var marker = UnityEngine.Object.Instantiate(resident, map).Present(id, target,
                selected ? ReplayViewer.Hex(0x664C2E) : new Color(0.1f, 0.13f, 0.12f, 0.76f),
                select, id, viewer.MapFont, departed ? Faded : Cream, Pawn(body, npc));
            marker.sizeDelta = new Vector2(67, 26);
            var face = marker.GetComponentInChildren<RawImage>().rectTransform;
            face.anchoredPosition = new Vector2(2, -1);
            face.sizeDelta = new Vector2(19, 24);
            var name = marker.GetComponentInChildren<Text>();
            name.rectTransform.anchoredPosition = new Vector2(21, 0);
            name.rectTransform.sizeDelta = new Vector2(46, 26);
            name.alignment = TextAnchor.MiddleCenter;
            name.fontSize = 16;
            marker.GetComponent<Image>().sprite = viewer.PanelSprite;
            marker.GetComponent<Image>().type = UnityEngine.UI.Image.Type.Sliced;
            marker.localScale = new Vector3(scale, scale, 1);
            if (selected) viewer.Box(marker, "Selected resident", 1, 3, 3, 20, Accent);
            string badge = departed ? "†" : arrival ? "+" : leader ? "★" : changed ? "→" : "";
            if (badge.Length > 0)
                viewer.Label(marker, badge, 0, 0, 17, 19, 16, departed ? ReplayViewer.Hex(0xF19788) : Accent, true);
            if (start != target)
                marker.gameObject.AddComponent<SettlementMotion>().Begin(start, target);
            if (animateArrival) marker.gameObject.AddComponent<SettlementReveal>().Begin();
        }

        private void DrawResource(Transform map, ReplayResourcePoint point, int index, float height,
            bool selected, bool animate, Action<string> select)
        {
            // Location is a schematic display slot, not a claim about actual coordinates.
            float y = 12 + index * 70;
            if (y + 64 > height) return;
            bool removed = point.status == "collected" || point.status == "expired";
            var card = UnityEngine.Object.Instantiate(resource, map).Present(point.id, new Vector2(444, y), selected
                ? new Color(0.48f, 0.37f, 0.16f, 1f) : removed
                    ? new Color(0.16f, 0.16f, 0.14f, 0.8f) : new Color(0.25f, 0.23f, 0.16f, 0.9f),
                select, point.id, viewer.MapFont, removed ? Faded : Accent, viewer.Icon(point.type) ?? ResourceArt(point.type));
            Color color = removed ? Faded : Accent;
            viewer.Label(card, viewer.Display(point.type), 38, 23, 76, 20, 14, Cream);
            viewer.Label(card, point.status, 6, 43, 105, 18, 12, color, true, TextAnchor.MiddleCenter);
            if (animate && point.status == "new") card.gameObject.AddComponent<SettlementReveal>().Begin();
        }

        private void DrawAidLink(Transform map, Vector2 from, Vector2 to, bool animate)
        {
            from += new Vector2(24, 14);
            to += new Vector2(24, 14);
            Vector2 direction = to - from;
            if (direction.sqrMagnitude < 1) return;
            var line = viewer.Box(map, "Recorded aid link", from.x, from.y, direction.magnitude, 3,
                new Color(0.45f, 0.85f, 0.57f, 0.7f));
            line.pivot = new Vector2(0, 0.5f);
            line.anchoredPosition = new Vector2(from.x, -from.y);
            line.localRotation = Quaternion.Euler(0, 0, -Mathf.Atan2(direction.y, direction.x) * Mathf.Rad2Deg);
            line.GetComponent<Image>().raycastTarget = false;
            if (animate) line.gameObject.AddComponent<SettlementReveal>().Begin();
        }

        private void Image(Transform parent, string name, Texture2D texture, Vector2 position, float width, float height)
        {
            var rect = ReplayViewer.Rect(parent, name, position.x, position.y, width, height);
            var image = rect.gameObject.AddComponent<RawImage>();
            image.texture = texture;
            image.raycastTarget = false;
        }

        private Texture2D Terrain(int height)
        {
            string key = "terrain-" + height;
            if (textures.TryGetValue(key, out Texture2D existing)) return existing;
            int w = 252, h = Mathf.CeilToInt(height / 4f);
            var pixels = new Color32[w * h];
            var rng = new System.Random(83);
            for (int y = 0; y < h; y++)
                for (int x = 0; x < w; x++)
                {
                    // Engraved contours and a meandering lane on the schematic atlas.
                    float field = Mathf.PerlinNoise(x * .032f, y * .038f) + .35f * Mathf.PerlinNoise(x * .071f, y * .064f);
                    float contour = Mathf.Repeat(field * 13, 1);
                    float lane = Mathf.Abs(x - 126 - 5 * Mathf.Sin(y * .046f));
                    float cross = Mathf.Abs(Mathf.Repeat(y + 4 * Mathf.Sin(x * .045f), 61.5f) - 4);
                    Color color = Color.Lerp(ReplayViewer.Hex(0x243230), ReplayViewer.Hex(0x536050), field * .76f);
                    if (contour < .12f) color = Color.Lerp(color, Stone, .28f);
                    if (lane < 4 || cross < 1.4f) color = Color.Lerp(color, Trail, .66f);
                    float grain = (float)(rng.NextDouble() - .5) * .038f;
                    color += new Color(grain, grain, grain, 0);
                    pixels[y * w + x] = color;
                }
            var texture = new Texture2D(w, h, TextureFormat.RGBA32, false);
            texture.SetPixels32(pixels);
            texture.Apply();
            texture.filterMode = FilterMode.Point;
            textures[key] = texture;
            return texture;
        }

        private Texture2D PixelArt(string key, string[] rows, Dictionary<char, Color> palette)
        {
            if (textures.TryGetValue(key, out Texture2D existing)) return existing;
            int width = rows.Max(r => r.Length);
            var texture = new Texture2D(width, rows.Length, TextureFormat.RGBA32, false);
            var pixels = new Color32[width * rows.Length];
            for (int y = 0; y < rows.Length; y++)
                for (int x = 0; x < rows[y].Length; x++)
                    if (palette.TryGetValue(rows[y][x], out Color color))
                        pixels[(rows.Length - y - 1) * width + x] = color;
            texture.SetPixels32(pixels);
            texture.Apply();
            texture.filterMode = FilterMode.Point;
            textures[key] = texture;
            return texture;
        }

        internal Texture2D Pawn(Color accent, bool npc)
        {
            return PixelArt("pawn-" + ColorUtility.ToHtmlStringRGB(accent) + npc, new[]
            {
                "...####...", "..#HHHH#..", "..#SSSS#..", "..#S#S##..", "...#SS#...",
                "..######..", ".#AAAAAA#.", "#SAAAAAAS#", "#SAAAAAAS#", ".#AAAAAA#.",
                "..#BBBB#..", "..#B##B#..", "..##..##..", ".###..###."
            }, new Dictionary<char, Color>
            {
                ['#'] = ReplayViewer.Hex(0x161D20), ['H'] = npc ? ReplayViewer.Hex(0x8C8F88) : ReplayViewer.Hex(0x544939),
                ['S'] = ReplayViewer.Hex(0xD9B48B), ['A'] = accent, ['B'] = ReplayViewer.Hex(0x4A5352)
            });
        }

        private Texture2D Building(Color accent, bool shelter)
        {
            string key = "hall-" + ColorUtility.ToHtmlStringRGB(accent) + shelter;
            if (textures.TryGetValue(key, out Texture2D existing)) return existing;
            const int width = 100, height = 82;
            var pixels = new Color32[width * height];
            // Small axonometric landmarks. Coordinates here belong only to the illustration.
            void Face(Color color, params Vector2Int[] corners)
            {
                int left = corners.Min(p => p.x), right = corners.Max(p => p.x);
                int top = corners.Min(p => p.y), bottom = corners.Max(p => p.y);
                for (int y = top; y < bottom; y++)
                    for (int x = left; x < right; x++)
                    {
                        bool inside = false;
                        for (int i = 0, j = corners.Length - 1; i < corners.Length; j = i++)
                        {
                            var a = corners[i];
                            var b = corners[j];
                            if ((a.y > y) != (b.y > y) && x < (float)(b.x - a.x) * (y - a.y) / (b.y - a.y) + a.x)
                                inside = !inside;
                        }
                        if (inside) pixels[(height - 1 - y) * width + x] = color;
                    }
            }
            Color roof = Color.Lerp(accent, Sand, .28f), light = Color.Lerp(roof, Cream, .46f);
            Color stone = ReplayViewer.Hex(0xC3B79C), shade = ReplayViewer.Hex(0x736F60);
            Face(new Color(.05f, .08f, .08f, .48f), new(4,58), new(49,39), new(98,55), new(50,80));
            Face(shade, new(12,40), new(52,54), new(52,74), new(12,59));
            Face(stone, new(52,54), new(87,36), new(87,57), new(52,74));
            int ridge = shelter ? 19 : 9;
            Face(light, new(6,41), new(30,ridge), new(69,ridge + 13), new(52,58));
            Face(roof, new(52,58), new(69,ridge + 13), new(93,37));
            Face(Color.Lerp(roof, Sand, .55f), new(69,ridge + 13), new(30,ridge), new(52,2), new(93,17), new(93,37));
            Face(Sand, new(61,54), new(70,50), new(70,65), new(61,69));
            for (int x = 18; x < 45; x += 12)
            {
                int y = 45 + (x - 18) / 3;
                Face(Accent, new(x,y), new(x+6,y+2), new(x+6,y+8), new(x,y+6));
            }
            var texture = new Texture2D(width, height, TextureFormat.RGBA32, false);
            texture.SetPixels32(pixels);
            texture.Apply();
            texture.filterMode = FilterMode.Bilinear;
            textures[key] = texture;
            return texture;
        }

        private Texture2D ResourceArt(string type)
        {
            Color color = type == "seed" ? ReplayViewer.Hex(0x8DBB7F) : type == "population"
                ? ReplayViewer.Hex(0x86B7CC) : type == "equipment" ? ReplayViewer.Hex(0x9BA6AA) : Accent;
            return PixelArt("resource-" + type, new[]
            {
                "..........", ".########.", "#HHHHHHHH#", "#HCCCCCC##", "#HCC##CC##",
                "#HCC##CC##", "#HCCCCCC##", "##########", ".SSSSSSSS."
            }, new Dictionary<char, Color>
            {
                ['#'] = ReplayViewer.Hex(0x342D25), ['H'] = Color.Lerp(color, Cream, 0.35f),
                ['C'] = color, ['S'] = ReplayViewer.Hex(0x242825)
            });
        }
    }

    public sealed class SettlementMotion : MonoBehaviour
    {
        private RectTransform rect;
        private Vector2 origin, target;
        private float time;

        public void Begin(Vector2 from, Vector2 to)
        {
            rect = GetComponent<RectTransform>();
            origin = new Vector2(from.x, -from.y);
            target = new Vector2(to.x, -to.y);
            rect.anchoredPosition = origin;
        }

        private void Update()
        {
            if (rect == null) return;
            time += Time.unscaledDeltaTime;
            float progress = Mathf.Clamp01(time / 0.85f);
            rect.anchoredPosition = Vector2.Lerp(origin, target, Mathf.SmoothStep(0, 1, progress));
            if (progress >= 1) Destroy(this);
        }
    }

    public sealed class SettlementReveal : MonoBehaviour
    {
        private CanvasGroup group;
        private float time;

        public void Begin()
        {
            group = gameObject.AddComponent<CanvasGroup>();
            group.alpha = 0;
        }

        private void Update()
        {
            if (group == null) return;
            time += Time.unscaledDeltaTime;
            group.alpha = Mathf.Clamp01(time / 0.65f);
            if (group.alpha >= 1) Destroy(this);
        }
    }
}
