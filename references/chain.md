# 从现场问题到接手 Agent / Question-led modeling

让模型理解口语并提出备选解释，项目经理只转交能让结果发生变化的问题。工具负责定位来源、绑定字段、保存差异与核验依赖，不执行 SQL。没有业务行时可以建模和演练，不能声称客户验收。One plan per independently answerable population. The agent prepares the files, the owner judges business distinctions.

1. 保留用户原话。先想象一行结果和一笔原单，分清统计对象、计数单位、范围、归属时点、零值与未知。用业务动作找事件和明细，再回查主档。由模型把口语拆成短词，直接靠字面召回可能漏表。
2. 从空项目按[现场指南](field.zh-CN.md)导入 DDL。用下列命令查看含原文定位的候选。按需要重复 `--term` 或 `--table`。字段会截断，查原文和未命中词。不要把短键、同名或注释当作外键、权属或有效事实。一个编号有多种来源时分别对照类型、回指、作用域和目标状态。主表无明细、重复归属、同号异人、记录缺失、跨期变动应分别推演。
3. 针对真实疑点给业务方看一笔改变结果的例子。说明不同答案会改变哪一行或哪个数，允许都不选。对方只确认了结构，就保持用途待核。分清影响这次答案的 gaps 和范围外的 limits。改口后先修订规则、再核同笔与相邻反例。没有依据的项保留草稿，独立目标分开交付。

```bash
python -X utf8 scripts/chain.py --project DIR discover --question "各家交接了几票" --term 交接 --term 承运 --table shipment
python -X utf8 scripts/chain.py --project DIR review --plan plan.json
```

## 最小实例

每条链用稳定 id。objects 的 key 是该角色所在表的列名列表，joins 的 on 是同向等值键对。时间与其他约束写入 guard 和 rules，非等值路径缺少确定锚点时先保留待核。columns 把逻辑明细列映射到角色.物理列。派生含义在规则和指标描述，不虚构已建仓表。表达式中用 {列名} 标注逻辑列，uses 列出所需输入。每条规则写出同一笔 case 下的两种不同结果。一个人能决定的差异可以一起问。

```json
{
  "id": "shipment",
  "domain": "发运",
  "scope": "本仓当前交接清单",
  "question": "各承运商有几票已交接？",
  "grain": "一行一票",
  "time": "当前快照，以交接状态为准",
  "objects": {
    "s": {
      "table": "shipment",
      "name": "运单",
      "key": [
        "id"
      ]
    },
    "c": {
      "table": "carrier",
      "name": "承运商",
      "key": [
        "id"
      ]
    }
  },
  "joins": {
    "carrier": {
      "name": "承运",
      "on": [
        "s.company=c.id"
      ],
      "cardinality": "N:1",
      "guard": "仅查本仓",
      "unmatched": "无有效承运商单列待查"
    }
  },
  "columns": {
    "waybill": "s.id",
    "carrier": "c.id",
    "state": "s.state"
  },
  "rules": {
    "handoff": {
      "when": "判定交接",
      "apply": "只计状态 2，不含已制单状态 1",
      "case": "一票已制单但未交接",
      "expect": "0 票",
      "alternative": "1 票",
      "uses": [
        "state"
      ]
    }
  },
  "metrics": {
    "count": {
      "name": "交接票数",
      "unit": "票",
      "grain": "每承运商",
      "expression": "按 {carrier} 分组，对 {state}=2 的 {waybill} 去重计数",
      "inclusions": "已交接",
      "exclusions": "未交接或承运商未匹配",
      "unknown": "缺状态单列，不能报告为 0",
      "uses": [
        "state",
        "carrier",
        "waybill"
      ]
    }
  },
  "limits": [
    "不能证明货款结清"
  ],
  "gaps": []
}
```

先让业务人员回答，后记选择。下例只适用于合成演练。answers.json 的 review 取自本次 review 输出，choice 是答复实际支持的 expect 文字。选择另一结果时修订计划，再预览。不要改写原话去迁就预期。未答的规则从 decisions 中省去。遇到范围、来源或决定变更，检查 changed_cards、previous_choices 和 downstream。只有范围和依据未变的已核答复才可带回，演练记录不能用作客户确认。

```json
{"review":"本次指纹","decisions":{"handoff":{"actor":"模拟仓管员","quote":"只看已交接的票。","choice":"0 票"}}}
```

```bash
python -X utf8 scripts/chain.py --project DIR save --revision 1 --plan plan.json --answers answers.json --exercise
python -X utf8 scripts/knowledge.py --project DIR export --draft --id shipment.metric.count --out exercise.zip
```

使用实际预览的 revision。只留提议时省略 --answers 与 --exercise。模拟答复选择 --exercise，状态始终是草稿。多个根重复传 --id。保存后在同项目工作台重开，核对指标 → 规则 → 逻辑明细 → 关系、对象和字段。不要以草稿覆盖已确认交付。修改用原 ID 和完整计划，旧节点移除前单独处置下游，不静默删除。

**仅在真实授权后确认。** 将独立取得的业务原件按 material import 流程导入。检查实际内容与来源独立性，复算每笔（含反例），保存实际输入、查询和结果供复核。在对应决定下另加 `"original":{"source":"handoff.txt","quote":"原件逐字片段"},"observed":"0 票"`。同时具备结构核对及业务确认授权时用 --confirm 代替 --exercise 预览、保存，正式导出不带 --draft。程序核对引用、范围、记录的选择与复算结果一致性。它不认证身份、原件真伪和独立性，也不验证任意自然语言算式。不要将答复复制成原件或将预期复制成观测。无权确认、未复算、冲突或未决就保持待核。

交接只给本次导出的包与授权输入。接手方不需要本技能，可直接读 model.json、sources.json 和 manifest.json，按根的 refs、from/to 读取依赖。查 chain_mode、scope_limits、knowledge_gaps 及每个规则的 contrast。草稿只能试算，缺关键依据时只搁置相关项。核对更新、撤回、授权与当前数据后才能用于真实任务。
