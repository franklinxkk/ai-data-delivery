# 同一批回执如何同时做封账和流水审计

先问清业务要核对哪一笔。二月有一笔 3 件的原单，按时重传了一次。次月 5 日封账，6 日收到 8 件的更正。二月封账入账 3 件，按原单算 1 单，按全部到件算 3 条。这三个结果可以同时成立。

## 到场核对

1. 项目经理确认业务月按哪个事件日期归属，哪列表示收到时间，哪个标识对应原单，哪列标记修订，哪些业务值在同版不允许相互矛盾。用一笔迟到更正和一笔重发拆开核对。只有时间戳时先按客户时区映射为业务日期。
2. 建模者先执行 `python scripts/ontology.py review assets.json scopes.json --form form.json`。输出绑定数据快照和表单摘要。看 `gaps` 中每个待选的直接读取节点，再看 `node_reviews` 和 `link_reviews` 标出的混合口径。这个步骤不执行客户 SQL，也不能代替业务核定。只有显式登记了收件和封账规则的表才有这项检查。
3. 直接读取收件表的节点按表名设置 `population`。选择 `cutoff` 会在业务月内保留收到日期不晚于次月指定日的记录，包含截止日。选择 `all` 则保留快照中属于该业务月的全部收件，包含迟到和重传。两者都先按事件归属限制月份。查询多个月时分别计算再按目标汇总。全量按已接入快照为界，不能据此认定未来不会再收到更正。
4. 按期是否取最新有效版、是否排除撤销，以及重传是否去重，写在该节点已经审核的映射中。全量口径只决定进入计算的记录。审计流水以每次到件编号为粒度，结算以原单为粒度。若需要两者，分别从同一份原始表读取。已过滤的结果无法在下游改名恢复。
5. 从多个节点汇合时核对同一张表是否同时走了两种口径。确需“按全部回执筛选企业，再列各企业已封账金额”时，先按企业去重筛选，再关联封账结果。汇合节点或正式查询的关联角色需用 `"combine":["slips"]` 列明混用的表，派生口径显示 `mixed`。声明汇合不能替代粒度检查或补齐缺失数据。若结算不依赖全量审计，应使两者分支独立。

## 可复验示例

保存以下两份合成资料。业务月由 `day` 决定，次月截止日由 `closing` 决定。表单只声明口径及核对点，独立取证仍需宿主提供。

**assets.json**

```json
{
  "project":"desk","title":"到件与封账","relations":[],
  "documents":[
    {"id":"terms","title":"封账制度","month":"2026-02","text":"次月5日截止，取原单最新有效修订。","version":"1","kind":"policy"},
    {"id":"ledger","title":"原始回执","month":"2026-02","text":"原单B及其到件记录。","version":"1","kind":"original"}
  ],
  "objects":[{
    "id":"slips","name":"到件","key":"seq",
    "columns":["seq","item","rev","day","received","qty"],
    "rows":[[1,"B",1,"2026-02-21","2026-03-05",3],
            [2,"B",1,"2026-02-21","2026-03-05",3],
            [3,"B",2,"2026-02-21","2026-03-06",8]]
  }]
}
```

**form.json**

```json
{
  "project":"desk","delivery":"reviewed","conflicts":"isolate",
  "parameters":{"closing":[{"since":"2026-02","source":"terms","value":5}]},
  "evidence":{"slips":{
    "key":["item"],"revision":"rev","values":["day","qty"],
    "calendar":{"table":"slips","on":{"seq":"seq"},"date":"day"},
    "received":"received","cutoff":"closing"
  }},
  "nodes":[
    {"id":"settled","name":"已封账","description":"每原单取封账时的最新修订",
     "grain":["item"],"fields":{"item":"原单","qty":"件数"},
     "depends":["slips"],"sources":["ledger"],"population":{"slips":"cutoff"},
     "requires":{"ledger":"original",":closing":"policy"},"independent":"closeBook",
     "sql":"SELECT item,qty FROM (SELECT *,row_number() OVER (PARTITION BY item ORDER BY rev DESC,seq) AS pos FROM slips) WHERE pos=1"},
    {"id":"audit","name":"全部到件","description":"保留重发、迟到在内的每次到件",
     "grain":["seq"],"fields":{"seq":"到件","item":"原单"},
     "depends":["slips"],"sources":["ledger"],"population":{"slips":"all"},
     "requires":{"ledger":"original"},"independent":"inbox",
     "sql":"SELECT seq,item FROM slips ORDER BY seq"}
  ],
  "checks":[
    {"month":"2026-02","node":"settled","column":"qty","op":"sum","equals":3},
    {"month":"2026-02","node":"audit","column":"seq","op":"count","equals":3}
  ]
}
```

执行 `python scripts/ontology.py build assets.json model.json --months 2026-02 --form form.json`。检查 `model.json` 中两条控制结果。将第三行的收到日期改为 5 日，封账变为 8 件，原控制值应拒绝发布。业务重新核定后仅更新受影响的控制值，再用新路径构建。完整交付与宿主复核见[业务本体](relations.md)。

## 异常和兼容

- 截止日的更正只沿使用它的计算路径传播。纯流水未使用这个参数时不随它变更。若全量节点用 `:closing` 标注“迟到”，则仍需审核该参数。
- 同版最高有效修订的业务值不一致时，默认停止发布。明确采用 `"conflicts":"isolate"` 后，按月和取数范围隔离，受影响节点及下游停止出数。仅在截止日之后出现的同版冲突不拦此前独立结算。反过来，后到的高版本也不能替早期冲突作证。冲突检查会核对跨月同版记录，不能通过改日期掩盖矛盾。
- 旧表单未指定范围时保持原截止处理，业务月仍由旧 SQL 限定。采用正式复核后，所有直接读取这类表的节点必须明确选取范围。迁移前核对是否有依赖跨月原始明细的窗口计算，此类需求要单独建模和重验。
- 正式交付至少设置一个能用业务主键复核的独立核对点。标识在本项目内唯一。单独的未覆盖路径可以保留供后续完善，但不能据此正式出数。
