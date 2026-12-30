# 从客户保管服务取得办理事实

例如排班按三份收件安排人手，考核只认两份按期件。排班表、值班日志和办理清单都写三份，仍要查清清单是否由排班表导出。如果是，找办理部门的独立原单。若独立原单只有两份，先核对差异，不再翻找刚好等于三的其他清单。

## 现场如何查缺口

宿主按项目、业务和月份调用 `a.inspect(project, entry, month)`。看 `selected` 确认选用哪套办理凭单，看 `gaps` 的 `feed`、`reason`、`owner`、`next` 逐项找保管方。查验只读，不锁定选择。报告不返回原单、金额、连接报错原文。

| 看到的情况 | 接下来做什么 |
|---|---|
| 已选备用，主来源与收件或批次同源 | 核实办理部门确实独立留存了所选凭单。被跳过的来源仍列在缺口中。 |
| 未选到独立来源，或上游未知、有环、已撤回 | 找来源登记管理员补查每次转抄的上游编号，或请办理部门提供独立留存的原单并登记。缺件不能补零。 |
| 原件摘要、月份或版本不符 | 由相应保管人按客户原批准记录重取同批材料。不要用本次读到的内容重算登记值来消除差异。 |
| 已选来源读取失败，或办理合计不一致 | 恢复原服务，逐笔核对收件、执行、办理、冲销和批准时间，再查同一范围。不能换一份数字更合适的凭单。 |

`ready=True` 仅表示本次可取得相互核对过的原件。还要用 [verified 的签发和交付流程](onsite-custody.md) 核对归档、授权、各业务间的单号和口径。两种算法都得三份时，原件可以齐全，签发仍会要求能区分口径的原批次。

## 宿主接线

由客户宿主固定回调和先后顺序。回调都只接收 `(project, entry, month)`，每次读取该范围的当前授权原件。提案和模型都不提供回调、路径、地址、来源图或登记值。

```python
from scripts.onsite_acquisition import Acquirer
from scripts import onsite_workspace as ws

a = Acquirer(read_registry, dict(operation=read_catalog_item, batch=read_batch,
    order=read_signed_order, execution=read_execution,
    actions=read_original_vouchers, backup=read_paper_vouchers))
report = a.inspect(project, entry, month)
cert = ws.commission(book, pin, register, current, catalog, review,
                     archive=archive, custody=a.read)
# 按原流程保存证书及本轮回执，查询时继续实时读取。
provider = ws.provider(read_rule, read_workspace, custody=a.read)
```

所有回调返回的字典都含 `project, entry, month, enabled`。前三项须与本次请求相同，只有 `enabled=True` 有效。另有以下字段。

* 四个固定原件回调及另外 1 至 16 个办理凭单回调各返回 `version, data`。版本用非空文本。四个 `data` 分别对应 verified 的 `operation, batch, order, execution`，每个凭单回调返回整套 `actions`。一套凭单有多个来源时，在登记中列全这套凭单的上游。
* 独立登记回调返回 `approved_at, records, nodes`。`approved_at` 沿用客户原批准时刻的 Unix 秒。每个 `records[回调名]` 含 `source, version, digest`，分别为来源稳定编号、当时登记的版本及原件 `data` 的 `ontology.digest`。摘要来自客户独立留存的批准记录。不要在读取时从同一份待验数据生成。
* `nodes[稳定编号]` 含 `enabled, parents`。别名共用稳定编号，重新导出的副本通过 `parents` 列出全部直接上游编号，只有确认为原始来源才能填空列表。每路最多追溯 128 个不同编号，办理凭单最多 127 个。归档中声明的来源也须落在相应链上。操作定义可来自收件部门，批次、收件、执行、办理四路之间不得共享任何上游。

例如 `records["actions"]["source"]` 为 `"export-2"`，`nodes["export-2"]` 为 `{"enabled": true, "parents": ["rota-1"]}`。若收件也来自 `"rota-1"`，首次查验就跳过该副本，按宿主顺序查下一套登记。选定后才开原单，前后两次核对所选登记。主凭单通过后，再检查同一批准时点、独立于主凭单和交易链的其他已登记凭单。checked 列出通过交叉检查的来源。登记真实、范围一致、单号和时间合法且合计冲突时，停下对应业务，交两方保管人逐笔核对。备用凭单缺失、撤回或不适用不推翻主凭单，不计作支持。主凭单本身有错时直接停下，不找更合意的数字。

首次成功的 `read` 固定该范围的选择，之后固定复查所选原件，同时重查可用反证。所选版本、来源、完整关联及批准记录的指纹随 `origins.actions` 进入已有证书，宿主重启后旧证书仍能发现变更。原件临时不可用可在原件恢复后重试。确需换源或更新登记，由客户重新复核，宿主新建采集实例并重新签发。撤回仅针对所查范围，其他业务仍按各自依据办理。

**现场边界**　客户负责回调身份、访问权限、登记完整性、稳定编号、原子撤回和一致的读取时点。读前读后比对只能发现查验中可观察到的变化。若独立登记也被改写，或真实共同来源被隐瞒，程序无法单凭自洽材料还原事实。本地模拟用既有样本分别构造原件和登记，再单独注入错误，未接入真实保管服务。
