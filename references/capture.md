# 现场本体建模与局部更正 / Capture

Use `scripts/capture.py` when a field engineer has imported a schema and business notes. It expands a small UTF-8 JSON batch into the native graph editor. The host handles IDs and locators. Ask the business owner only about decisions that affect the result. For one-off answers or an existing full asset array, skip capture.

**先选一个真实问题。** 例如“哪家企业负责维护，异常车辆按什么身份去重？”让业务方指出会改变答案的一笔记录。把企业、车辆、维护责任、统计规则和物理映射分别建模。外键只能证明字段引用。本例不从字段名推导维护责任，也不声称已经能算出某天的异常数。

## 从已导入材料建模

预览新建指标时查看 `result.metric_context`。在有依据的对象上，`properties.knowledge_gaps` 保留影响计算的待核事项，`properties.scope_limits` 写明本次结果不涵盖哪些事实。两者都用文本列表。后者会随 [离线复算](replay.md) 返回。若未知事实能改变当前统计结果，保留为缺口并先核对。

在 Skill 目录运行下列命令。使用空的演练项目，真实项目直接接着已有导入结果做。下例的人工声明仅供合成演练，实际声明须来自有权确认的人员。

```bash
python -X utf8 scripts/knowledge.py --project "./work/demo" import --file examples/semantic-workbench/transport.sql --seed-draft
python -X utf8 scripts/knowledge.py --project "./work/demo" import --file examples/semantic-workbench/transport-v1.txt
```

由 Agent 将下面的内容保存为 `notes.json`。每个新对象的键是稳定 ID。材料名和引文必须与项目中最新提取的单个片段精确匹配。

```json
{
  "domain": "交通", "scope": "本次演示企业与车辆",
  "evidence": {
    "duty": {"source": "transport-v1.txt", "quote": "企业负责本企业车辆维护。"},
    "count": {"source": "transport-v1.txt", "quote": "异常车辆数按企业、按统计日统计存在有效异常标记的不同车辆 ID，单位为辆。包括当日有效异常车辆，排除正常和无效异常记录；同车多条异常只计一辆。"},
    "key": {"type": "manual", "actor": "合成演练负责人", "quote": "本例统计口径中的车辆 ID 对应 vehicle.id。"}
  },
  "physical": ["@vehicle", "@vehicle.id"],
  "assets": {
    "firm": {"kind": "entity", "name": "企业", "definition": "承担本企业车辆维护责任的企业", "cite": ["duty"]},
    "car": {"kind": "entity", "name": "车辆", "definition": "由所属企业负责维护的车辆", "cite": ["duty"]},
    "maintains": {"kind": "relation", "from": "firm", "to": "car", "name": "负责维护", "definition": "维护责任仅适用于本企业车辆", "cite": ["duty"]},
    "identity": {"kind": "mapping", "from": "car", "to": "@vehicle.id", "name": "统计用车号", "definition": "统计使用此列识别车辆", "cite": ["key"]},
    "distinct": {"kind": "rule", "name": "按车去重", "definition": "同企业同日同车只计一次", "cite": ["count"],
      "properties": {"condition": "同企业同日同车多条有效异常", "requirement": "只计一辆"}},
    "abnormal": {"kind": "metric", "name": "异常车辆数", "definition": "按企业和统计日统计有效异常车辆", "cite": ["count"],
      "refs": ["identity", "distinct"], "properties": {"unit": "辆", "grain": "每企业每日不同车辆 ID", "inclusions": "当日有效异常", "exclusions": "正常和无效异常", "time_scope": "统计日"}}
  }
}
```

```bash
python -X utf8 scripts/capture.py --project "./work/demo" --file notes.json --preview --confirm
```

先核对 `capture.physical_ids`、`result.inspection` 和 `result.would_affect`。预览不改模型。`--preview --confirm` 仅模拟确认时的校验。取得确认授权时，将下方 REV 替换为原预览回执中的项目 `revision`。无需额外建一份草稿。未获授权时，去掉 `--confirm` 可创建草稿，不会确认 `physical` 中列出的结构。

```bash
python -X utf8 scripts/capture.py --project "./work/demo" --file notes.json --revision REV --confirm
python -X utf8 scripts/knowledge.py --project "./work/demo" export --id maintains --id abnormal --out "./work/definitions.zip"
python -X utf8 scripts/semantic_read.py --package "./work/definitions.zip" path --from-id firm --to-id car
python -X utf8 scripts/semantic_read.py --package "./work/definitions.zip" context --id abnormal
python -X utf8 scripts/semantic_read.py --package "./work/definitions.zip" sources --id distinct
```

接收 Agent 应能沿 `firm → maintains → car` 查到维护责任，从指标上下文读到去重规则、映射和结构，再查确切引文。只交付 `abnormal` 不会带上旁支的维护责任。演示材料未给出每日有效性取数和明细，结构完整不证明实际异常数。

## 只核对一项推断 / Review a single inference

企业字段存在、企业登记了这台设备、企业承担维护责任是三件事。先向业务人员展示能区分两种解释的例子，例如“甲登记、乙代维，维护提醒给谁？”若只确认登记关系，保留维护责任为草稿。若仍有影响本项的 `knowledge_gaps`，先查清或缩小主张范围。不要把原话中的否定、保留或例外改成同意。

在工作台打开推断草稿，核对定义、对象和范围，填写确认人、原话、适用和不适用的两笔例子，明确采纳后保存。修改主张或依据后重新核对。

命令行由 Agent 处理绑定。原推断保留 `properties.assertion_basis: model_inferred`，先把确认人的原话作为 `manual` 依据引用到对应资产。用 `--preview` 取得 `result.claim_sha256` 下该对象的指纹。确认人明确认可该项时，在对应对象的 `properties.assertion_review` 记录下列信息。本例仅用于演练。

    {"decision":"accept","actor":"演练负责人","quote":"本次维护提醒发给实际代维方。",
     "applies":"乙已接管维护，提醒发给乙","excludes":"仅登记在甲名下，不据此提醒甲",
     "claim_sha256":"替换为本次预览中该对象的指纹"}

用 `--preview --confirm` 核验，再按原修订号保存。已确认资产修订时直接用 `--preview --confirm`，核对失败返回 `details.claim_sha256`。若不止一项发生改变，逐项核对。仅当证据和决定仍适用时重新绑定，不能盲目重试。旧版只附人工引文的推断仍可查阅，但新读取器会标出待核范围，须在原项目逐项补证后重新交付。普通有据的人工定义保留原路径。

This check binds the recorded choice to the exact scoped claim and evidence. It cannot authenticate the reviewer or decide whether their actual words support the conclusion. Defer disputed claims. Do not use a declaration, a matching digest or an example as proof of authority.

## 保留同事的改动

已有对象放入 `patch`，只传要变更的字段，使用原读取修订号。业务确认、修订保存和计算复验分开。下例演示在原 ID 上补充范围，不会自动改动已发包。

```json
{
  "evidence": {"limit": {"type": "manual", "actor": "合成演练负责人", "quote": "本例仅统计在册车辆。"}},
  "patch": {"abnormal": {"cite": ["limit"], "definition": "按企业和统计日统计在册车辆中的有效异常车辆",
    "properties": {"inclusions": "在册车辆当日有效异常"}}}
}
```

复用上述预览、保存方式，换用新文件名和更正前的修订号。核对回执里的影响路径，补查在册判定依据，按新的计算条件复算一笔记录。未确认如何识别在册时保留对应缺口。发生并发冲突时先对读修改再合并。未知写入结果使用 `knowledge.py --project DIR receipt --id ID`，或带原 `--operation-id`、输入和原修订号重试。

## Input contract

- `domain` and `scope` default only new objects. `assets` creates named IDs, `patch` updates the specified business IDs only. Never infer a correction from a name match. All changes share one guarded `edit`. Passing `--expect-grain` applies the editor's independent check for one metric.
- `@name` in `refs`, `from`, `to` and `physical` means an exact, unique, non-retired table, qualified field or physical foreign key name. Use the project ID directly without `@` to disambiguate. Only the listed physical drafts are submitted for confirmation. Review the actual structure before including them. For other structure changes use the regular source review workflow.
- Relations default to `business`, mappings to `maps_to`, and the predicate defaults to the initial name. Supply `relation_type` or `predicate` explicitly for more specific meanings. Keep required dependencies in `refs`. Use [modeling](modeling.md) for role, grain and evidence checks.
- `cite` names an array of evidence aliases. For ambiguous filenames replace `source` by `source_id`. For repeated text narrow the quote to one unique passage, or select `fragment_id`. Keep scope and exceptions. Use `type: manual` only for actual operator statements. Local evidence counts report reuse of input aliases, never business validation or hours saved.
- Omitted patch fields remain unchanged. `properties` merges by top-level key. Supplying a nested value replaces that entire value. Other lists replace the old list except `cite`, which appends. For superseded sources, use `replace_cite` with the complete reviewed list instead. This is required when editing a definition marked `needs_review`. To confirm a reviewed business draft without rewriting it, use `"patch":{"ID":{}}` and `--revision REV --confirm`. Capture refuses to turn a confirmed definition into a draft. For unreviewed alternatives use [candidate review](m1-m2-contract.md).


### 原文要求与人工声明

在需要原文的那个对象的 properties 中设置 evidence_requirement 为 document。需要宿主核验原始凭证时用 original。两项均须引用本对象的可定位原文，其他对象的引文和人工声明无法补足。其余沿用 declared。普通修订不得降低要求。人工声明仅记录操作者说了什么，不能在同一条中附上伪装成材料的来源字段。原件核验在宿主执行，独立读取见[按月交付](relations.md)。
