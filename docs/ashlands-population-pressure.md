# Ashlands 人口补充与 CfC 压测

seed 61 使用生产 CPU 模型 `cfc-v1`（原 D），从 20 人开始完成 100 轮。结算后活跃人口峰值 50、平均 43.99、最终 47。活跃人口和待领取人口点的预留名额之和也始终在 50 以内。

## 配置与复现

| 设置 | 普通资源配置 | 压测资源配置 |
| --- | ---: | ---: |
| `--agents` 起始人口 | 20 | 20 |
| `maximum_population` 活跃人口上限 | 24 | 50 |
| `population_replenishment.target` 补员目标 | 20 | 50 |
| `population_replenishment.interval` 结算轮数间隔 | 4 | 3 |
| `population_replenishment.maximum_arrivals` 单次定期补员上限 | 3 | 5 |
| `newcomer_stock` 每种初始资源 | 2 | 2 |
| `scripted_faction_members` 初始派系成员使用 NPC 路由 | 默认启用 | false |

定期补员在指定轮结算死亡后执行，受目标、活跃上限和资源点预留名额共同限制。`population_replenishment` 是可选字段，省略时定期补员关闭。随机人口点在启用随机资源时生成，预留名额于成功领取或过期时释放。随机和定期接纳均使用由种子驱动的抽样，以场景的 `templates` 为性格候选，支持已有资源配置的单一 `newcomer_template` 字段。新居民独立、初始关系为空，接纳当轮保留初始库存和寿命。居民从下一轮开始进入 CfC 观测和行动，单项候选仍直接由程序决定。聚落全员死亡后结束。本轮活跃数见 `rounds[].active`，含死亡档案的累计登记人数见 `rounds[].population_total`。

已有 CPU 虚拟环境可在 Windows Git Bash 中执行以下命令。输出使用新文件名，保留本次测量文件。

```bash
./.venv/Scripts/python.exe -X utf8 run_ashlands.py \
  --backend cfc --factions --resource-config scenarios/ashlands/resource_points_pressure.json \
  --agents 20 --seed 61 --rounds 100 --no-view --no-codex \
  --out ashlands_cfc_population_pressure_seed61_repeat.json \
  --cfc-state-out ashlands_cfc_population_pressure_seed61_repeat_state.json
```

普通运行用 `--resources`。复现旧 40 轮 D 时使用 `--resource-config scenarios/ashlands/resource_points_legacy.json` 和 `--rounds 40`。该配置保留累计 24 人上限、随机到达者的旧 NPC 路由以及原有决策和世界状态哈希。

## 实测

- **人口与生存**　首轮 20，最低 20，第 18 轮首次到达 50。62 轮结算后至少 45 人，6 轮达到 50。累计登记 176 人，定期接纳 151 人、随机接纳 5 人，第 30 轮两种来源同时发生。129 人死亡，其中 111 人寿命耗尽、17 人缺能源、1 人缺食物；初始 20 人均在结束前死亡。
- **决策**　每轮开始有 20–50 位 CfC 合资格居民，平均 43.72 位。4,372 次居民决策中，CfC 排序 2,207 次、程序单项候选 2,165 次。176 人均建立独立 CfC 状态，其中 173 人至少一次走居民 CfC 排序。派系另有 52 次 CfC 决策。4,424 次决策全部合法；居民有 233 次合法竞争失败，其中能源 182 次、资源点 51 次。非法、异常降级、强制 NPC 路由和 LLM 调用均为 0。
- **社会演化**　32 次加入派系，包含 24 名不同的新居民。R22 在第 7 轮加入方舟（E00170）。记录了 1,787 次居民赠粮、267 次协同生产、3 次派系协定和 168 次显著关系变化，如 R08 对 R07 的亲近度从 0.25 升到 0.50（E00042）。第 7 轮互助会投票以 3 比 2 选出 R14 接替 R01（E00149），全程有 12 次领导更替。方舟第 44 轮向非成员 R79 提供紧急粮食（E01803）。三个派系分别在第 33、36、87 轮失去最后一名成员，最后 47 人均为独立居民，人口补充可持续与派系延续是两个结果。
- **记忆**　176 个八维状态均为有限数值，4,372 次更新。新居民自下一轮初始化，129 个死亡状态保留死亡当轮的时间戳。用逐轮记录重放得到相同的行动卡、结算和最终状态，状态文件可重新加载。对第 10、25、50、75、100 轮中已累计至少八次观测的 94 个 CfC 居民排序，固定当轮特征、候选和时间步长并清零先前的隐藏状态，首选行动变化 0 次。
- **旧 40 轮对照**　旧版第 40 轮剩 2 人，累计 24 人；本次第 40 轮剩 39 人，累计 82 人。同为前 40 轮，加入派系为 12 对 20 次，赠粮 148 对 627 次，协同生产 111 对 151 次。补员、人口规模和初始成员路由均有差异，这些计数用于描述两次轨迹。

## 耗时与规模

| 范围 | 平均 | p50 | p95 |
| --- | ---: | ---: | ---: |
| 每轮引擎和模型 | 33.92 ms | 约 34 ms | 约 49 ms |
| 每轮含双语摘要及报告写入 | 1.053 s | 1.015 s | 2.063 s |
| 每次决策，含居民和议会 | 0.247 ms | 0.241 ms | 0.560 ms |
| 居民 CfC 路由 | 0.389 ms | 0.354 ms | 0.665 ms |
| 居民单项候选程序路由 | 0.103 ms | 0.091 ms | 0.179 ms |
| 议会 CfC 路由 | 0.184 ms | 0.163 ms | 0.315 ms |

Windows 11、Python 3.13.5、CPU Torch 2.7.1。运行总历时 109.19 秒，进程 CPU 99.75 秒，峰值工作集 1.34 GiB。引擎和模型累计 3.39 秒，逐轮完整报告和 HTML 更新累计 101.84 秒，输出文件中的决策耗时从策略入口计时，构造菜单和结算时间计入引擎。批处理每轮原子替换累计 JSON，本次原始报告约 162 MB。最终报告中的三个耗时数组分别记录引擎与模型、写报告前的整轮、报告生成与写入。

完整居民菜单 p95 为 53 项、最多 60 项，CfC 短名单 p95 为 9 项、最多 48 项。活跃居民间的逐对赠粮候选可能随活跃人口平方增长。活跃上限也无法限制累计居民、事件、关系、决策追踪及 CfC 归档。当前逐轮重写累计历史，以及对历史的扫描和序列化，会继续拉高更长运行的 I/O 和峰值内存。

本次工作区产物包括 `ashlands_cfc_population_pressure_seed61.json`（逐轮原始报告）、`ashlands_cfc_population_pressure_seed61_rounds.json`（100 条精简记录及汇总）、`ashlands_cfc_population_pressure_seed61_state.json`（模型状态）、`ashlands_cfc_population_pressure_seed61_process.json`（进程测量）和 `ashlands_cfc_population_pressure_seed61_chronicle.html`（双语纪事）。
