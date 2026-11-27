using System;
using UnityEngine;
using UnityEngine.UI;

namespace AISociety.Replay
{
    public sealed class SettlementMarker : Button
    {
        public string EntityId { get; private set; }
        private Action<string> select;

        public void Bind(string id, Action<string> onSelect)
        {
            EntityId = id;
            select = onSelect;
            onClick.RemoveListener(SelectEntity);
            onClick.AddListener(SelectEntity);
        }

        private void SelectEntity() => select(EntityId);

        internal RectTransform Present(string id, Vector2 position, Color background, Action<string> onSelect,
            string title, Font font, Color ink, Texture texture)
        {
            Bind(id, onSelect);
            name = id;
            var rect = (RectTransform)transform;
            rect.anchoredPosition = new Vector2(position.x, -position.y);
            image.color = background;
            ReplayViewer.StyleControl(this);
            var caption = GetComponentInChildren<Text>();
            caption.text = title;
            caption.font = font;
            caption.color = ink;
            GetComponentInChildren<RawImage>().texture = texture;
            return rect;
        }
    }
}
