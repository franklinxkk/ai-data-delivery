# 把业务工作交给下一位 Agent

**客户现场。** 先听不同岗位各自怎样办成一件事，找到原单、签章、变更和相应制度。不要要求客户先交指标清单或写 JSON。按[现场建档](onsite.md)由 AI 起草计算和映射，用相近但应得到不同结果的两张真实原件请经办人裁决。客户未确认的范围列为待核。不要把原表、可信签发凭据和决定文件发给问答端。

## 先核哪些事实属于这批业务

- 用现有[原始控制数](onsite-integrity.md)核齐每个业务对象。整册核身份和最终状态，实际发生的单据按真实发生时间归月。预约、撤回、有争议、未签收分别核实，待定不可直接纳入已取消。缺源、漏单、未知状态和归属不明不能靠改状态、补日期或填零通过。
- 主表中撤单仍有预约时间，另一方只有撤销联时，两个记录可以同时正确。计算与独立核验节点都应只取已交付业务。撤单另按全册的共同单号和状态核，不能把预约当成签收。核对所需的时间与单位应事先约定。每个独立节点优先用双方可复核的业务键与真实事实，内部流水、未交付单的计划日期不能强加给外部持有人。
- 来源不同的事件不要合成一张所有任务都依赖的宽核验表。将每项业务量的必需凭证放在该量计算路径上，另一个不依赖该凭证的工作经核验后仍可交付。若客户只能独立核对最终业务量，按业务单核整月计算与分类，写清不能验证的中间环节。
- 在提案中明确[每个角色工作](onsite-roles.md)，区分合计、交叉分组与单查。检查一项维度能否既作筛选又作分组，反向拆分需有原始需求和授权。单查的稳定键用空值表、仅分组和 lookup，拒绝名单式主体字典。保留每项工作的原话、口径别名、责任方和缺口。

## 登记并交接

新项目按[建模与验收](onsite-acceptance.md)使用 probes 和 mode=acceptance，先核对业务词与对照样例，再让模型独立读题。仅使用 probes 的已有项目保留[线上情景复核](onsite-purpose.md)。

在 draft 原命令上加 --tasks tasks.json --work work.json 和适用的 --checks checks.json，或给 onsite.propose 传 tasks、work 和 checks。工作档案示例仅说明结构。

```json
{
  "facts": [
    {"id":"dispatch","table":"orders","state":"status","include":["已交付"],"outside":["已撤销"],"time":"signedAt","owner":"交接台","concepts":["issued","due"]}
  ],
  "cues":{"issued":["发出件数","未减退回"],"due":["应收费用","结账金额"]}
}
```

facts 关联原表的单一稳定主键。时间为两侧统一精度的本地 ISO 字符串。每份事实记录覆盖一项或多项概念，同一概念涉及多册须全部核验。多主键或多期重新编号时先在上游准备客户确认的唯一键。cues 保存经业务原件确认的、能区分易混口径的短语，多个相反短语冲突时暂停。未知问法由模型理解，不逐题登记。没有命中短语也不能证明共同判断正确。

## 宿主与最终用户

新版决定只经 scripts/onsite_work.py 的 serve 对外服务。宿主负责隔离底表、原件、内部查询权限、角色、当前决定与独立登记，不能公开裸查询服务。旧决定沿用原入口。更正后重新签发并复核 retest 和 reattest 中的任务。换人、换数据、撤权后重新取证，禁止沿用旧回答。

1. 终端按可见目录提出 task、month、where、group，单查另带当前获准的 key，用户要一个对象时 group 为空。不要让终端操作员提交内部指标表达式。宿主从原始身份和业务委托独立取授权。用 request(book, task_id, month, where, group) 编译已批准工作。单查仅在私有服务获准内部汇总时执行。
2. 传入 serve(book, pin, assets, provider, inputs, proposal)。provider() 读当前[角色规则](onsite-roles.md)，另含 registers，以事实 id 指向 o.digest(ledger)。inputs() 从可信服务重新取回 grant、packets 和以事实 id 索引的 ledgers。ledger 由客户独立登记，包含 project、decision、snapshot、fact、complete、expires、rows。每行依次为原类型主键、状态和实际发生时间，未发生可为空。完整登记只补充全册核对，不能代替原服务的[独立来源与逐笔凭证](origins.md)。摘要本身不能证明两处采集独立。
3. grant.task 保存带身份的原始问题和已批准请求。另一位解读者只看原问与目录，按可见的 concepts、months、group、where、shape 和单查 key 形成 scope。由宿主通过 ontology_api.bind_reading 绑定，不从查询计划生成解读。用户原话与校验用表达分别保留。全量分类列举必须与封闭字典相符，部分列举或否定不按全量解释。单查在公布前再次检查授权，只返回获准行。
4. 拒绝时先在授权端调用 reconcile(fact, assets, rows, months)，查看实际冲突键和字段，转给登记的 owner。终端只显示可见范围内的缺口，不能把月册错误说成当前单错误，不能透露其他单号。核验失败不自动重试。不同来源有明确冲突时先查原件。
5. 用 accept(book, pin, assets, case_id, fetch, open_case) 在宿主逐项核定。fetch(case_id) 从独立验收档案取 id、subject、question、basis、decision、snapshot、task、proposal、columns、rows、alternative。最后两项分别是原件复算的正确行和最近一种错误口径会得到的行，同值时换区分性原件。open_case(case_id) 按先前委托返回 provider、inputs，不得从待测计划倒推授权。验收需另试错误口径、漏组、漏条件、换单、撤权、缺证、口语改写与新批数据。核验仅覆盖该例，不授予任何新权限。
