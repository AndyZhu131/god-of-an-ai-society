"""Build and display the authoritative chronological history of a simulation."""

from collections import Counter
from html import escape
from pathlib import Path
import sys

from .round_summary import RoundSummarizer
from .chronicle_translation import DEATH_CAUSES, counts_zh, event_label, event_zh, fact_zh, group_name, translate_summaries


CHAPTER_SIZE = 5
MILESTONE_KINDS = {
    "group_founded", "leader_changed", "faction_policy", "faction_dues_changed",
    "policy_changed", "faction_research", "new_resident", "departure", "betrayal",
    "alliance_joined", "alliance_left",
    "death", "faction_conflict", "leader_recalled", "faction_pact", "faction_dispute",
}


def ensure_round_summaries(report):
    existing = {item["round"]: item for item in report.get("round_summaries", [])}
    summarizer = RoundSummarizer()
    states = report["rounds"]
    return translate_summaries([existing.get(state["round"]) or summarizer.summarize(
        state, states[index - 1] if index else None, report["events"])
        for index, state in enumerate(states)])


def build_chronicle(report, status="finished"):
    states = report["rounds"]
    numbers = {state["round"] for state in states}
    events = [event for event in report["events"] if event["round"] in numbers]
    chapters = []
    for start in range(0, len(states), CHAPTER_SIZE):
        block = states[start:start + CHAPTER_SIZE]
        first, last = block[0]["round"], block[-1]["round"]
        counts = Counter(event["kind"] for event in events if first <= event["round"] <= last)
        chapters.append({"first_round": first, "last_round": last, "active": block[-1].get("active"),
                         "groups": block[-1].get("groups"), "event_counts": dict(counts)})
    return {
        "status": status, "completed_rounds": len(states),
        "requested_rounds": report.get("requested_rounds"),
        "final_state": states[-1] if states else {},
        "event_counts": dict(Counter(event["kind"] for event in events)),
        "death_causes": dict(Counter(event["target"] for event in events if event["kind"] == "death")),
        "chapters": chapters,
        "milestones": [event for event in events if event["kind"] in MILESTONE_KINDS],
    }


def format_round_summary(summary):
    narration = summary["narration"]
    lines = [f"Round {summary['round']} | {narration['headline']} ({summary['source']})"]
    for point in narration["points"]:
        lines.append(f"  - {point['text']} [{', '.join(point['evidence_ids'])}]")
    if summary.get("translation_zh"):
        translation = summary["translation_zh"]
        label = "AI译文" if translation["source"] == "model" else "中文事实摘要"
        lines.append(f"第{summary['round']}轮 | {translation['headline']}（{label}）")
        for point in translation["points"]:
            lines.append(f"  - {point['text']} [{', '.join(point['evidence_ids'])}]")
    return "\n".join(lines)


def configure_console():
    """Keep bilingual terminal narration safe on legacy Windows code pages."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def format_chronicle(chronicle):
    final = chronicle["final_state"]
    lines = [f"Chronicle | {chronicle['completed_rounds']} completed rounds",
             f"  Active residents: {final.get('active', 'n/a')}; groups: {final.get('groups', 'n/a')}"]
    for chapter in chronicle["chapters"]:
        counts = chapter["event_counts"]
        highlights = ", ".join(f"{key.replace('_', ' ')}={value}" for key, value in counts.items()
                               if key in MILESTONE_KINDS)
        lines.append(f"  Rounds {chapter['first_round']}-{chapter['last_round']}: "
                     f"{highlights or 'no major recorded events'}")
    lines.append("Major milestones:")
    lines.extend(f"  Round {event['round']}: {event['text']} [{event['id']}]"
                 for event in chronicle["milestones"])
    return "\n".join(lines)


def _text(value):
    return escape(str(value), quote=True)


def _bi(english, chinese):
    return f'<span data-lang="en">{_text(english)}</span><span data-lang="zh">{_text(chinese)}</span>'


def _counts(counts):
    return _bi(" · ".join(f"{key.replace('_', ' ')}: {value}" for key, value in counts.items()) or "No recorded events",
               counts_zh(counts))


def render_chronicle(report, chronicle, report_name=""):
    summaries = ensure_round_summaries(report)
    status = chronicle["status"]
    final = chronicle["final_state"]
    scenario = report.get("scenario", "Simulation")
    title = _text(scenario)
    title_zh = "余烬之地" if scenario == "The Ashlands" else scenario
    refresh = '<meta http-equiv="refresh" content="5">' if status == "running" else ""
    grouped_events = {}
    for event in report["events"]:
        grouped_events.setdefault(event["round"], []).append(event)
    chapters = "".join(
        f'<article class="chapter"><strong>{_bi(f"Rounds {chapter["first_round"]}–{chapter["last_round"]}", f"第{chapter["first_round"]}–{chapter["last_round"]}轮")}</strong>'
        f'<span>{_bi(f"{chapter["active"]} active · {chapter["groups"]} groups", f"{chapter["active"]}名活跃居民 · {chapter["groups"]}个组织")}</span>'
        f'<p>{_counts({key: count for key, count in chapter["event_counts"].items() if key in MILESTONE_KINDS})}</p></article>'
        for chapter in chronicle["chapters"]
    )
    milestones = "".join(
        f'<li><a href="#event-{_text(event["id"])}">R{event["round"]:02} · {_text(event["id"])}</a> '
        f'{_bi(event["text"], event_zh(event))}</li>' for event in chronicle["milestones"]
    ) or f'<li>{_bi("No major recorded events yet.", "暂无重要事件。")}</li>'
    cards = []
    for summary in summaries:
        number = summary["round"]
        digest = summary["digest"]
        narration = summary["narration"]
        chinese = summary["translation_zh"]
        events = grouped_events.get(number, [])
        kinds = " ".join(digest["event_counts"])
        points = ""
        for point, translated_point in zip(narration["points"], chinese["points"]):
            refs = []
            for identifier in point["evidence_ids"]:
                prefix = "fact" if ":" in identifier else "event"
                refs.append(f'<a class="ref" href="#{prefix}-{_text(identifier)}">{_text(identifier)}</a>')
            points += f'<li>{_bi(point["text"], translated_point["text"])} <span class="refs">{" ".join(refs)}</span></li>'
        facts = "".join(f'<div class="fact" id="fact-{_text(fact["id"])}"><b>{_text(fact["id"])}</b> '
                        f'{_bi(fact["text"], fact_zh(fact, digest))}</div>' for fact in digest["facts"] if ":" in fact["id"])
        raw = "".join(f'<li id="event-{_text(event["id"])}"><b>{_text(event["id"])}</b> '
                      f'<span class="kind">{_bi(event["kind"].replace("_", " "), event_label(event["kind"]))}</span>'
                      f'<p>{_bi(event["text"], event_zh(event))}</p>'
                      f'<small data-lang="zh" class="original">英文原文：{_text(event["text"])}</small></li>' for event in events)
        search = " ".join(str(event.get(key, "")) for event in events for key in ("actor", "target", "kind"))
        cards.append(
            f'<article class="round" id="round-{number}" data-kinds="{_text(kinds)}" data-search="{_text(search)}">'
            f'<div class="round-head"><span class="round-label">{_bi(f"ROUND {number:02}", f"第{number:02}轮")}</span>'
            f'<span class="source">{_bi(summary["source"].upper(), "AI译文" if chinese["source"] == "model" else "中文事实摘要")} · {_text(summary["seconds"])}s</span></div>'
            f'<h3>{_bi(narration["headline"], chinese["headline"])}</h3><ul class="points">{points}</ul>'
            f'<div class="counts">{_counts(digest["event_counts"])}</div>'
            f'<details id="details-{number}"><summary>{_bi(f"Evidence and all {len(events)} events", f"证据与全部{len(events)}条事件")}</summary>'
            f'{facts}<ul class="events">{raw or f"<li>{_bi('No recorded events.', '没有记录事件。')}</li>"}</ul></details></article>'
        )
    options = "".join(f'<option value="{_text(kind)}" data-en="{_text(kind.replace("_", " "))}" data-zh="{_text(event_label(kind))}">{_text(kind.replace("_", " "))}</option>'
                      for kind in sorted(chronicle["event_counts"]))
    support = final.get("leader_support", {})
    leaders = " · ".join(f"{group}: {leader}" + (f" ({support[group]:.0%} support)" if group in support else "")
                         for group, leader in final.get("leaders", {}).items())
    leaders_zh = " · ".join(f"{group_name(group)}：{leader}" + (f"（支持度{support[group]:.0%}）" if group in support else "")
                           for group, leader in final.get("leaders", {}).items())
    deaths = chronicle.get("death_causes", {})
    death_line = _bi("Death causes: " + ", ".join(f"{key.replace('_', ' ')}={count}" for key, count in deaths.items()),
                     "死亡原因：" + "；".join(f"{DEATH_CAUSES.get(key, key)}：{count}" for key, count in deaths.items())) if deaths else ""
    ties = [(key, other, relation["affinity"]) for key, resident in report.get("residents", {}).items()
            if resident.get("status") == "active"
            for other, relation in resident.get("relationships", {}).items()
            if relation.get("affinity") and report["residents"].get(other, {}).get("status") == "active"]
    positive = sorted((tie for tie in ties if tie[2] > 0), key=lambda tie: -tie[2])[:6]
    negative = sorted((tie for tie in ties if tie[2] < 0), key=lambda tie: tie[2])[:6]
    relations = ""
    if ties:
        def list_ties(values):
            return "".join(f'<li>{_text(first)} → {_text(second)} <b>{score:+.2f}</b></li>' for first, second, score in values)
        relations = (f'<h2>{_bi("Strongest current relationships", "当前最显著的人际关系")}</h2>'
                     f'<p class="subtle">{_bi("Directed affinity, −1 to +1; zero is neutral.", "关系值有方向，范围−1至+1；0为中立。")}</p>'
                     f'<div class="chapters"><article class="chapter"><strong>{_bi("Positive ties", "正向关系")}</strong>'
                     f'<ul>{list_ties(positive) or _bi("None", "暂无")}</ul></article>'
                     f'<article class="chapter"><strong>{_bi("Negative ties", "负向关系")}</strong>'
                     f'<ul>{list_ties(negative) or _bi("None", "暂无")}</ul></article></div>')
    error = f'<p class="subtle">{_bi("Run stopped:", "运行已停止：")} {_text(report["error"])}</p>' if report.get("error") else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
{refresh}<title>{title} · Chronicle</title>
<style>
:root{{--paper:#f7f5ef;--ink:#243630;--muted:#64766c;--line:#d9e0d8;--accent:#176454;--surface:#fffefa}}
*{{box-sizing:border-box}} body{{margin:0;background:var(--paper);color:var(--ink);font:15px/1.6 system-ui,sans-serif}}
main{{width:min(1060px,calc(100% - 36px));margin:auto;padding:38px 0 60px}} h1,h2,h3,p{{margin:0}} h1{{font-size:clamp(34px,5vw,54px);letter-spacing:-.045em;line-height:1.15}}
h2{{font-size:24px;margin:28px 0 12px}} h3{{font-size:20px;line-height:1.4}} a{{color:var(--accent);text-underline-offset:3px}}
.eyebrow,.source,.round-label{{font-size:12px;font-weight:700;letter-spacing:.07em;color:var(--accent)}}
.subtle{{color:var(--muted);font-size:13px}} .hero{{border-bottom:1px solid var(--line);padding-bottom:22px}}
.metrics{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:20px 0}}
.metric,.chapter,.round,.milestones{{background:var(--surface);border:1px solid var(--line);border-radius:12px;padding:17px}}
.metric strong{{display:block;font-size:29px;color:var(--accent);font-variant-numeric:tabular-nums}}
.metric span,.chapter span{{display:block;color:var(--muted);font-size:13px}}
.chapters{{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}} .chapter p{{font-size:13px;margin-top:6px;color:var(--muted)}}
.milestones{{margin:0;padding-left:35px;max-height:320px;overflow:auto}} .milestones li{{margin:6px 0}}
.toolbar{{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin-bottom:13px}} input,select,button{{font:inherit;border:1px solid #bac7bf;background:var(--surface);padding:9px;border-radius:7px;color:var(--ink)}}
input{{flex:1;min-width:200px}} button{{cursor:pointer;color:var(--accent)}} .timeline{{display:grid;gap:13px}}
.round-head{{display:flex;justify-content:space-between;align-items:center;margin-bottom:6px}}
.points{{padding-left:20px;margin:8px 0}} .points li{{margin:5px 0}} .ref{{font:12px/1.4 monospace;color:var(--accent);background:#e8f0e9;padding:2px 4px;border-radius:4px;text-decoration:none}}
.counts{{color:var(--muted);font-size:12px;border-top:1px solid var(--line);padding-top:8px;margin-top:10px}} details{{margin-top:9px}} summary{{cursor:pointer;color:var(--accent);font-weight:600}}
.fact{{padding:9px;margin-top:7px;background:#edf2eb;border-radius:6px;font-size:13px}} .events{{list-style:none;padding:0;margin:8px 0}}
.events li{{border-top:1px solid var(--line);padding:8px 0;font-size:13px}} .kind{{color:var(--muted);margin-left:8px}} .events p{{margin-top:2px}} :target{{outline:2px solid #bc9454;border-radius:4px}}
html[lang="en"] [data-lang="zh"],html[lang="zh-CN"] [data-lang="en"]{{display:none!important}}
.language{{display:flex;justify-content:flex-end;gap:8px;margin-bottom:12px}} .language button[aria-pressed="true"]{{background:var(--accent);color:white}}
.original{{display:block;color:var(--muted);font-size:12px;margin-top:3px}}
@media(max-width:660px){{.metrics,.chapters{{grid-template-columns:repeat(2,1fr)}}.round{{padding:13px}}}} @media(max-width:400px){{.chapters{{grid-template-columns:1fr}}}}
</style></head><body><main>
<header class="hero"><div class="language" aria-label="Language"><button id="lang-en" type="button" aria-pressed="true">English</button><button id="lang-zh" type="button" aria-pressed="false">简体中文</button></div>
<p class="eyebrow">GOD OF AN AI SOCIETY · {_bi(status.upper(), {"running": "进行中", "finished": "已完成", "stopped": "已停止"}.get(status, status))}</p><h1>{_bi(scenario, title_zh)}<br>{_bi("Chronicle", "社会编年史")}</h1>
<p class="subtle">{_bi("Evidence-linked history of the settlement. " + ("Automatically refreshes every five seconds while the simulation runs." if status == "running" else "The history is saved with the report."), "每条历史记录均关联证据。" + ("模拟进行时每5秒刷新。" if status == "running" else "历史记录已随报告保存。"))}</p>
<p class="subtle">{_text(report_name)}</p>{error}</header>
<div class="metrics">
<div class="metric"><strong>{chronicle["completed_rounds"]}</strong><span>{_bi("Completed rounds", "已完成轮数")}{f' / {_text(chronicle["requested_rounds"])}' if chronicle["requested_rounds"] is not None else ''}</span></div>
<div class="metric"><strong>{_text(final.get("active","—"))}</strong><span>{_bi("Active residents", "活跃居民")}</span></div>
<div class="metric"><strong>{_text(final.get("groups","—"))}</strong><span>{_bi("Active groups", "活跃组织")}</span></div>
<div class="metric"><strong>{sum(chronicle["event_counts"].values())}</strong><span>{_bi("Recorded events", "记录事件")}</span></div></div>
<p class="subtle">{_bi("Current leaders: " + leaders, "现任领导者：" + leaders_zh) if leaders else ""}</p>
<p class="subtle">{death_line}</p>
<p class="subtle">{_bi("Narration is a presentation layer; the linked event records and state facts are authoritative.", "叙述与翻译仅用于展示。真实事件和状态证据以英文原始记录为准。")}</p>
{relations}
<h2>{_bi("Historical chapters", "历史阶段")}</h2><div class="chapters">{chapters or f'<p>{_bi("Waiting for the first completed round.", "等待第一轮完成。")}</p>'}</div>
<h2>{_bi("Major milestones", "重要里程碑")}</h2><ul class="milestones">{milestones}</ul>
<h2>{_bi("Round-by-round history", "逐轮历史")}</h2>
<div class="toolbar"><input id="search" type="search" placeholder="Search a resident, group or event" aria-label="Search history"><select id="kind" aria-label="Filter event kind"><option value="" data-en="All event types" data-zh="全部事件类型">All event types</option>{options}</select><button id="expand">{_bi("Expand all", "全部展开")}</button><button id="collapse">{_bi("Collapse all", "全部收起")}</button></div>
<p id="visible" class="subtle"></p><div class="timeline">{"".join(cards) or f'<p>{_bi("No completed rounds yet.", "尚无已完成的回合。")}</p>'}</div>
</main><script>
const search=document.querySelector("#search"), kind=document.querySelector("#kind"), rounds=[...document.querySelectorAll(".round")];
let saved={{}}; try{{saved=JSON.parse(sessionStorage.getItem("chronicle")||"{{}}");}}catch{{}}
let language=saved.language==="zh"?"zh":"en";
search.value=saved.search||""; if([...kind.options].some(o=>o.value===saved.kind)) kind.value=saved.kind;
const openIds=new Set(saved.open||[]); rounds.forEach(r=>r.querySelector("details").open=openIds.has(r.querySelector("details").id));
function persist(){{try{{sessionStorage.setItem("chronicle",JSON.stringify({{language,search:search.value,kind:kind.value,open:[...document.querySelectorAll("details[open]")].map(d=>d.id)}}));}}catch{{}}}}
function filter(){{let count=0;const q=search.value.trim().toLowerCase();for(const r of rounds){{r.hidden=!(r.textContent.toLowerCase().includes(q)||r.dataset.search.toLowerCase().includes(q))||(kind.value&&!r.dataset.kinds.split(" ").includes(kind.value));if(!r.hidden)count++;}}document.querySelector("#visible").textContent=language==="zh"?("显示 "+count+" / "+rounds.length+" 轮"):count+" of "+rounds.length+" rounds";persist();}}
function setLanguage(next){{language=next;document.documentElement.lang=language==="zh"?"zh-CN":"en";document.querySelector("#lang-en").setAttribute("aria-pressed",language==="en");document.querySelector("#lang-zh").setAttribute("aria-pressed",language==="zh");search.placeholder=language==="zh"?"搜索居民、组织或事件":"Search a resident, group or event";for(const option of kind.options)option.textContent=option.dataset[language]||option.textContent;filter();}}
document.querySelector("#lang-en").onclick=()=>setLanguage("en");document.querySelector("#lang-zh").onclick=()=>setLanguage("zh");
search.addEventListener("input",filter);kind.addEventListener("change",filter);
document.querySelector("#expand").onclick=()=>{{rounds.filter(r=>!r.hidden).forEach(r=>r.querySelector("details").open=true);persist();}};
document.querySelector("#collapse").onclick=()=>{{document.querySelectorAll("details").forEach(d=>d.open=false);persist();}};
document.querySelectorAll("details").forEach(d=>d.addEventListener("toggle",persist));
function reveal(){{if(!location.hash)return;const node=document.getElementById(decodeURIComponent(location.hash.slice(1)));if(node){{const d=node.closest("details");if(d)d.open=true;const r=node.closest(".round");if(r)r.hidden=false;node.scrollIntoView({{block:"center"}});}}}}
window.addEventListener("hashchange",reveal); setLanguage(language); reveal();
</script></body></html>"""


def write_chronicle(path: Path, report, chronicle, report_name=""):
    pending = path.with_suffix(path.suffix + ".tmp")
    pending.write_text(render_chronicle(report, chronicle, report_name), encoding="utf8")
    pending.replace(path)
