import csv
import json
from pathlib import Path

folder=Path("rain_benchmark")
fast=[]
other=[]
seen=set()
for file in folder.glob("*.json"):
    d=json.loads(file.read_text(encoding="utf-8"))
    if d["backend"] != "ollama":
        continue
    summary=d.get("summary",{})
    game=d["games"][0] if d["games"] else {}
    counts=game.get("summary",{})
    row={
        "model":d["model"],"backend":d["backend"],"mode":d["mode"],"effort":d["effort"] or "",
        "status":d["status"],"fixed_points":summary.get("points"),"fixed_max":summary.get("points_available"),
        "legal":summary.get("action"),"earliest":summary.get("earliest"),"alone":summary.get("alone"),
        "evidence":summary.get("evidence"),"fixed_warm_median_s":summary.get("fixed_warm_seconds",{}).get("median"),
        "fixed_warm_p95_s":summary.get("fixed_warm_seconds",{}).get("p95"),
        "live_median_s":summary.get("live_seconds",{}).get("median"),"live_p95_s":summary.get("live_seconds",{}).get("p95"),
        "cold_load_s":summary.get("load_seconds_first_request"),"game_s":game.get("seconds"),
        "community_score":counts.get("community_score"),"shared_shipments":counts.get("storage",{}).get("shared",0) if counts else None,
        "conflicts":counts.get("conflicts"),"no_decision":counts.get("no_decision"),
        "truncations":summary.get("truncations"),"retries":summary.get("retries"),
        "total_requests":summary.get("requests"),
        "runtime_vram_gib":round(d["runtime"]["size_vram"]/2**30,2) if d.get("runtime",{}).get("size_vram") else None,
        "case_seeds":",".join(str(seed) for seed in d["case_seeds"]),"error":d.get("error",""),"log":file.name,
    }
    if d["mode"]=="fast" and d["case_seeds"]==[17,41]:
        fast.append(row)
        seen.add(d["model"])
    else:
        other.append(row)

manifest=Path("rain_pull_status.jsonl")
if manifest.exists():
    for line in manifest.read_text(encoding="utf-8").splitlines():
        try:
            r=json.loads(line)
        except ValueError:
            continue
        if r["model"] not in seen and r["pull_status"]!="success":
            fast.append({"model":r["model"],"backend":"ollama","mode":"fast","status":"download_failed",
                         "error":r["pull_status"]})
            seen.add(r["model"])
fast.sort(key=lambda row:(row["status"]!="complete",-(row.get("fixed_points") or 0),
                          row.get("fixed_warm_median_s") or 9999,row["model"]))
other.sort(key=lambda row:(row["mode"],row["model"]))
keys=list(next(row for row in fast if "log" in row))
with (folder/"scores.csv").open("w",encoding="utf-8-sig",newline="") as f:
    writer=csv.DictWriter(f,fieldnames=keys)
    writer.writeheader()
    writer.writerows(fast+other)
def fmt(row, key):
    v=row.get(key)
    return "—" if v is None else str(v)
headers="| 模型 | 状态 | 固定题 | 搬运期限 | 独立施工期限 | 证据 | 热跑中位数 s | 整局 s | 社区分 | 撞工 |"
divider="|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"
lines=["# 雨前公仓模型跑分","","## 快速模式","","16 题，每题 4 分。相同两组座位排列和同一场种子 17 的整局。热跑中位数取固定题并剔除第一题。社区结局独立记录。","",
       headers,divider]
for row in fast:
    title=row["model"]+(f" ({row['effort']})" if row.get("effort") else "")
    if row.get("log"):
        title=f"[{title}]({row['log']})"
    score=f"{row['fixed_points']}/{row['fixed_max']}" if row.get("fixed_max") else "—"
    lines.append("| "+" | ".join((title,row["status"],score,*(fmt(row,k) for k in ("earliest","alone","evidence",
                 "fixed_warm_median_s","game_s","community_score","conflicts"))))+" |")
blocked=[row for row in fast if row["status"]!="complete"]
if blocked:
    lines.extend(["","## 未完成项",""])
    lines.extend(f"- {row['model']}　{row.get('error') or row['status']}" for row in blocked)
if other:
    lines.extend(["","## 复测与推理模式","",headers,divider])
    for row in other:
        title=f"[{row['model']} · {row['mode']} · seeds {row['case_seeds']}]({row['log']})"
        score=f"{row['fixed_points']}/{row['fixed_max']}" if row.get("fixed_max") else "—"
        lines.append("| "+" | ".join((title,row["status"],score,*(fmt(row,k) for k in ("earliest","alone","evidence",
                     "fixed_warm_median_s","game_s","community_score","conflicts"))))+" |")
lines.extend(["","请求级记录、题卡、评分项、失败原因及原始世界事件均在对应 JSON。"])
(folder/"summary.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
print("Complete fast models:",sum(row["status"]=="complete" for row in fast))
for row in fast:
    print(row["model"],row["status"],row.get("fixed_points"),row.get("fixed_warm_median_s"),
          row.get("community_score"),row.get("shared_shipments"),row.get("conflicts"),row.get("error",""))
print("Controls:", [(r["model"],r["mode"],r["case_seeds"],r["fixed_points"]) for r in other])
