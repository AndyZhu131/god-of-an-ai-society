"""Chinese presentation translations; English simulation records stay unchanged."""

import json
import re
from time import perf_counter

from decisions import ModelUnavailable


EVENT_LABELS = {
    "player_grant": "玩家赠予",
    "betrayal": "背叛章程", "leader_changed": "领导权更替", "leader_confirmed": "领导者连任",
    "group_founded": "建立组织", "alliance_left": "退出组织", "alliance_joined": "加入组织",
    "faction_policy": "组织政策变更", "faction_dues_changed": "会费调整", "policy_changed": "分配规则变更",
    "faction_research": "技术投资", "departure": "退出活跃聚落", "new_resident": "新增居民",
    "personality_change": "人格变化", "skill_level_up": "技能升级", "faction_public_aid": "组织对外救助",
    "mutual_aid": "组织互助", "aid": "主动赠予", "resource_collected": "资源收集",
    "membership_dues": "缴纳会费", "resource_spawned": "资源出现", "deprivation": "资源短缺",
    "allocation_denied": "能源申请未获批准", "resource_contested": "资源竞争落选",
    "resource_expired": "资源过期", "contribution": "公共储备贡献", "joint_production": "协同生产",
    "equipment_used": "使用装备", "reserve_aid": "领取紧急储备", "civic_vote": "公共投票",
    "death": "死亡", "aging": "衰老", "relationship_changed": "关系显著变化", "recall_vote": "罢免投票",
    "leader_recalled": "领导者被罢免", "pact_offered": "提出合作协议", "faction_pact": "组织结盟",
    "diplomatic_aid": "外交援助", "faction_dispute": "组织争议", "faction_conflict": "组织冲突",
    "pact_relief": "协议救助",
}
GROUP_NAMES = {
    "F-MUTUAL": "末日互助会", "F-IRON": "铁契争夺派", "F-ARK": "方舟科技派",
    "The Last-Light Mutual Aid Society": "末日互助会", "The Iron Compact": "铁契争夺派",
    "The Ark Research Collective": "方舟科技派",
}
FACTION_NAME_PATTERN = re.compile("|".join(re.escape(name) for name in GROUP_NAMES if " " in name))
TRAIT_NAMES = {"compassion": "仁慈", "generosity": "慷慨", "integrity": "正直", "production": "生产"}
POLICY_NAMES = {"open": "对外开放救助", "members": "仅救助成员", "rotation": "轮换优先", "need": "需求优先"}
RESOURCE_NAMES = {"Food cache": "食物储藏点", "Seed parcel": "种子包", "Utility supplies": "实用物资", "New arrival": "新居民机会"}
STATE_NAMES = {
    "active": "活跃居民", "groups": "活跃组织", "food": "活跃居民食物库存", "energy": "活跃居民能源库存",
    "independent_active": "独立居民", "population_total": "累计登记居民（含已退出者）",
    "faction_members": "组织人数", "leaders": "领导者", "ration_rule": "能源分配规则",
    "resource_points_remaining": "剩余资源点",
    "leader_support": "领导者支持度（0–1）",
}
DEATH_CAUSES = {"natural_lifespan": "自然寿命耗尽", "food_shortage": "食物短缺",
                "energy_shortage": "能源短缺", "food_and_energy_shortage": "食物与能源短缺",
                "health_depletion": "健康耗尽"}


def event_label(kind):
    return EVENT_LABELS.get(kind, kind.replace("_", " "))


def group_name(value):
    return GROUP_NAMES.get(value, value)


def event_zh(event):
    kind, text = event["kind"], event["text"]
    actor, target = event.get("actor", ""), event.get("target", "")
    group = group_name(target)
    resource = next((label for name, label in RESOURCE_NAMES.items() if name.lower() in text.lower()), "资源")
    details = event.get("details", {})
    if kind == "player_grant" and details:
        recipient = group_name(details["targetLabel"])
        amount = details["amount"]
        if details["access"] == "reserve":
            return f"玩家向{recipient}管理的储备存入了{amount}份食物。"
        resource = {"food": "食物", "seed": "种子"}.get(details["resourceType"], details["resourceType"])
        return f"玩家为{recipient}在资源点 {target} 投放了{amount}份{resource}。"
    if kind == "death":
        return f"{actor} 因{DEATH_CAUSES.get(target, target)}死亡。"
    if kind == "new_resident" and details.get("source") == "scheduled":
        return f"聚落接纳了独立居民 {target}，新居民从下一轮开始行动。"
    if kind == "resource_contested" and details.get("reason") == "population_capacity":
        return f"{target} 未能接纳新居民。"
    if kind in ("leader_changed", "leader_confirmed") and details.get("reason"):
        reasons = {"recall": "罢免后改选", "vacancy": "领导席位空缺", "scheduled_election": "定期选举"}
        votes = "、".join(f"{candidate}：{count}票" for candidate, count in details.get("tally", {}).items())
        return f"{group} 因{reasons.get(details['reason'], details['reason'])}选出 {actor} 担任领导者；原领导者：{details.get('previous') or '无'}；票数：{votes}。"
    if kind == "relationship_changed" and details:
        return f"{actor} 对 {target} 的关系值从 {details['before']} 变为 {details['after']}（事件 {details['cause']}）。"
    direct = {
        "alliance_joined": f"{actor} 加入了{group}。",
        "alliance_left": f"{actor} 退出了{group}。",
        "group_founded": f"{actor} 建立了组织 {target}。",
        "leader_changed": f"{group} 选出 {actor} 担任领导者。",
        "leader_confirmed": f"{group} 确认 {actor} 继续担任领导者。",
        "faction_research": f"{group} 投资协同生产技术。",
        "departure": f"{actor} 退出活跃聚落。",
        "new_resident": f"{actor} 接纳了独立居民 {target}，新居民从下一轮开始行动。",
        "contribution": f"{actor} 向{group}的储备贡献了1份食物。",
        "joint_production": f"{actor} 获得协同生产奖励。",
        "aid": f"{actor} 向 {target} 赠予1份食物。",
        "resource_spawned": f"{resource}出现在 {target}。",
        "resource_collected": f"{actor} 在 {target} 成功收集{resource}。",
        "resource_expired": f"{target} 无人领取而过期。",
        "resource_contested": f"{actor} 未能在 {target} 的资源分配中获选。",
        "allocation_denied": f"{actor} 的能源申请因站点容量不足而未获批准。",
        "deprivation": f"{actor} 缺乏食物或能源。",
        "equipment_used": f"{actor} 使用实用物资抵消一次健康损失。",
        "mutual_aid": f"{group} 弥补了 {actor} 的食物短缺。",
        "faction_public_aid": f"{group_name(actor)} 向 {target} 提供紧急食物救助。",
        "betrayal": f"{actor} 在已有食物的情况下领取组织储备，违反章程。",
        "reserve_aid": f"{actor} 在需要时领取了组织储备。",
        "civic_vote": f"{actor} 投票支持{POLICY_NAMES.get(target, target)}的能源分配规则。",
        "policy_changed": f"公共投票将能源分配规则改为{POLICY_NAMES.get(target, target)}。",
        "aging": f"{actor} 进入晚年阶段，生产能力下降。",
        "leader_recalled": f"{group} 通过多数投票罢免 {actor}。",
        "pact_offered": f"{group_name(actor)} 向{group}提出合作协议。",
        "faction_pact": f"{group_name(actor)} 与{group}达成合作协议。",
        "diplomatic_aid": f"{group_name(actor)} 向{group}提供1份公共储备食物。",
        "faction_dispute": f"{group_name(actor)} 与{group}发生公开争议，现有协议终止。",
        "faction_conflict": f"{group_name(actor)} 与{group}发生抽象组织冲突；凝聚力下降，协同生产奖励暂停至下一轮。",
        "pact_relief": f"{group_name(actor)} 依据协议向{group}转交1份储备食物。",
    }
    if kind in direct and (actor or target):
        return direct[kind]
    if kind == "faction_policy":
        match = re.search(r"changed its reserve policy to (\w+)", text)
        if match:
            organization = next((label for name, label in GROUP_NAMES.items() if text.startswith(name)), group)
            return f"{organization} 将储备政策改为{POLICY_NAMES.get(match[1], match[1])}。"
    if kind in ("faction_dues_changed", "membership_dues"):
        match = re.search(r"(?:to|paid) (\d+) food", text)
        if match:
            return (f"{group} 将会费设为{match[1]}份食物。" if kind == "faction_dues_changed"
                    else f"{actor} 向{group}缴纳了{match[1]}份食物的会费。")
    if kind == "skill_level_up":
        match = re.search(r"skill level (\d+)", text)
        if match:
            return f"{actor} 的{TRAIT_NAMES.get(target, target)}技能达到{match[1]}级。"
    if kind == "recall_vote":
        match = re.search(r"voted to recall (\w+)", text)
        if match:
            return f"{actor} 投票罢免领导者 {match[1]}。"
    if kind == "personality_change":
        match = re.search(r"changed from ([\d.]+?) to ([\d.]+)\.", text)
        if match:
            return f"{actor} 的{TRAIT_NAMES.get(target, target)}由 {match[1]} 变为 {match[2]}。"
    # Unknown mechanics retain their exact English source rather than inventing a translation.
    return f"{event_label(kind)}：{text}"


def counts_zh(counts):
    return "；".join(f"{event_label(kind)}：{count}" for kind, count in counts.items()) or "没有记录事件"


def state_zh(digest):
    values = []
    for name, value in digest["state"].items():
        if isinstance(value, dict):
            value = "、".join(f"{group_name(key)}：{item}" for key, item in value.items())
        elif name == "ration_rule":
            value = POLICY_NAMES.get(value, value)
        delta = digest["changes"].get(name)
        values.append(f"{STATE_NAMES.get(name, name)}：{value}" + (f"（{delta:+d}）" if delta else ""))
    return "本轮结束：" + "；".join(values) + "。"


def fact_zh(fact, digest):
    if fact["kind"] == "round_state":
        return state_zh(digest)
    if fact["kind"] == "round_counts":
        return "本轮完整事件统计：" + counts_zh(digest["event_counts"]) + "。"
    return event_zh(fact)


def program_translation(summary):
    digest = summary["digest"]
    facts = {fact["id"]: fact for fact in digest["facts"]}
    points = []
    for point in summary["narration"]["points"]:
        refs = point["evidence_ids"]
        descriptions = [fact_zh(facts[ref], digest) for ref in refs if ref in facts]
        points.append({"text": " ".join(descriptions) or point["text"], "evidence_ids": refs})
    important = next((fact["kind"] for fact in digest["facts"] if fact["kind"] not in ("round_state", "round_counts")), None)
    return {"headline": event_label(important) if important else "本轮无记录事件",
            "points": points, "source": "program", "error": None}


TRANSLATION_PROMPT = """Translate the supplied English chronicle headlines and summary points into fluent Simplified Chinese.
Preserve names, resident identifiers, Arabic numerals, and meaning. Keep every Arabic numeral as
written; do not convert it to Chinese number words, or introduce new Arabic numerals for words.
Keep the English faction names verbatim. The viewer applies the published Chinese names.
Do not add facts, change counts, merge points or rearrange rounds. Return the required JSON object.
Each translated round must have exactly the same number of points as the English input."""
TRANSLATION_SCHEMA = {
    "type": "object", "properties": {"translations": {"type": "array", "items": {
        "type": "object", "properties": {"round": {"type": "integer"}, "headline": {"type": "string"},
                                         "points": {"type": "array", "items": {"type": "string"}}},
        "required": ["round", "headline", "points"], "additionalProperties": False,
    }}}, "required": ["translations"], "additionalProperties": False,
}


def translate_summaries(summaries, model=None, chat=None):
    """Translate English narration in small batches, retaining deterministic Chinese fallbacks."""
    results = [{**summary, "translation_zh": summary.get("translation_zh") or program_translation(summary)}
               for summary in summaries]
    pending = [item for item in results if chat and item["source"] == "model"
               and item["translation_zh"]["source"] != "model"]
    for start in range(0, len(pending), 3):
        batch = pending[start:start + 3]
        input_rows = [{"round": item["round"], "headline": item["narration"]["headline"],
                       "points": [point["text"] for point in item["narration"]["points"]]} for item in batch]
        request = {"model": model, "stream": False, "think": False, "keep_alive": "5m",
                   "options": {"num_ctx": 4096, "num_predict": 1536, "temperature": 0.1},
                   "format": TRANSLATION_SCHEMA,
                   "messages": [{"role": "system", "content": TRANSLATION_PROMPT},
                                {"role": "user", "content": json.dumps(input_rows, ensure_ascii=False)}]}
        began = perf_counter()
        try:
            response = chat(request)
            translated = json.loads(response["message"]["content"])["translations"]
            by_round = {item["round"]: item for item in translated}
            if len(translated) != len(batch) or set(by_round) != {item["round"] for item in batch}:
                raise ValueError("Translation round IDs do not match.")
            for item in batch:
                try:
                    row = by_round[item["round"]]
                    if not isinstance(row["points"], list):
                        raise ValueError("Translation points must be an array.")
                    strings = [row["headline"], *row["points"]]
                    strings = [FACTION_NAME_PATTERN.sub(lambda match: GROUP_NAMES[match[0]], text)
                               if isinstance(text, str) else text for text in strings]
                    if (len(row["points"]) != len(item["narration"]["points"]) or
                            not all(isinstance(text, str) and re.search(r"[\u3400-\u9fff]", text) for text in strings)):
                        raise ValueError("Invalid Chinese translation or point count.")
                    for original, translated_text in zip(item["narration"]["points"], row["points"]):
                        if sorted(re.findall(r"\d+(?:\.\d+)?", original["text"])) != sorted(
                                re.findall(r"\d+(?:\.\d+)?", translated_text)):
                            raise ValueError("Translation changed numeric references.")
                    points = [{"text": text, "evidence_ids": original["evidence_ids"]}
                              for text, original in zip(strings[1:], item["narration"]["points"])]
                    item["translation_zh"] = {"headline": strings[0], "points": points, "source": "model",
                                              "error": None, "batch_size": len(batch),
                                              "batch_seconds": round(perf_counter() - began, 3)}
                except (KeyError, TypeError, ValueError) as error:
                    item["translation_zh"] = {**item["translation_zh"], "error": str(error)}
        except (ModelUnavailable, KeyError, TypeError, ValueError) as error:
            for item in batch:
                item["translation_zh"] = {**item["translation_zh"], "error": str(error)}
    return results
