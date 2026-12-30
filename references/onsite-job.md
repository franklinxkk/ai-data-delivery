# 让本体知道这次结果交给谁

项目经理先拿一张真正办结的单据。让收件人指给你看，结果落在哪张表、哪个字段、谁拿它做了什么。再找一个相似用途，取两者数字会分开的历史批次。对照收件单、实际执行记录、[独立办理凭单](onsite-acquisition.md)和底座明细。只有页面标题、截图、业务口述或模型推荐时，把仍缺的办理记录、月份和保管人写进交接清单。沿用已验能力，别给新用途签发证明。

例如排班员要全部回执数，复核员只认及时回执。三份中两份及时。分别从排班工单和考核单的待填字段发起同一句“给我本月件数”，两个字段应各自约束口径。若用户只打开排班页，在对话框另问考核，走自由问答。无法判断时只澄清会改变结果的差异。填报途中换了目标，要离开填报或重开目标字段，不能把结果写回旧任务。

## 接线与交接

1. 研发把接收部门的写入历史接成只读函数 `history(project,entry,month)`。返回 `project entry month form field owner version order execution enabled`。form 和 field 为客户稳定编号，order 和 execution 为同批收件和执行单号。一个项目同一月同一个字段只能对应一个已验用途。复用字段须先取得可区别的真实业务位置。客户服务须能追溯原件，不能用项目经理制作的用途映射回填它。
2. 沿用[用途与原件验收](onsite-custody.md)的流程，在提案时指定 `work.mode=connected`，签发时调用 `ws.commission(..., archive=archive, custody=acquirer.read, destinations=history)`。证书和指纹由服务端独立保管。既有 verified 仍按原协议执行，升级要重新签发。
3. 工作台鉴权并界定项目、角色、期间和对象后，**先于查询计划**保存本轮来源。来源于用户明确的“为这个字段取数”操作，记录原始问题、选择、身份、任务版本和快照。只点菜单、恢复历史聊天或模型猜测都不能替用户发起填报。自由提问需要显式 free，任何加载失败都不得退成自由提问。
4. 经办系统的 `read_job(project,handle)` 按服务器授权引用读取 `id project subject role month key form field owner version enabled expires`，其中 id 等于 handle，key 是授权对象或空，expires 是失效时间戳。不能让模型传入地址、目标字段或任意单号来选取凭据。
5. 工作台的 `read_turn(project,subject,session,epoch,turn)` 返回下列记录。binding 绑定完整会话和快照。fill 使用原任务摘要，dispatch 仅用于已有独立派单，free 不带点选或指派。后两者的 handle 和 receipt 都为空。

```python
from scripts import onsite_job as job, onsite_workspace as ws
turn = dict(kind="fill", binding=job.binding(session, admission["snapshot"]),
            handle=task["id"], receipt=job.o.digest(task), enabled=True)
# 宿主保存 turn 后，读取来自不同保管系统的记录
channel = job.Channel(read_turn, read_job, history)
receipt = ws.capture(cert, head, admission, session, event, reading,
                     assignment=assignment, channel=channel)
# 宿主保存 receipt 及原始上下文，然后向规划器开放已授权目标
provider = ws.provider(read_rule, read_workspace, custody=acquirer.read, channel=channel)
```

6. 用既有 `onsite_work.serve` 核对提案和最终结果。独立读者只能标记用户原话中的目的、背景和排除范围。工作台或原件撤回、部门或版本变化、派单冲突时，停止对应结果，回源重取。误点通过 `onsite_field.selection` 和 `resume` 传入同一个 channel，保留原任务和原话，用新轮次确认，禁止静默切换。授权的检查和写回防重由宿主事务负责。以上接口没有提交业务单据的能力。

交接时换账号、换会话、换数据再测。核对无任务自由问、相似用途同值、错选、来源变更、任务转派、凭单撤回。记录所有仍无法排除的共同错误。宿主需要对服务身份、字段的真实用途、原始凭证和完整血缘负责。两个服务都引用同一份未披露的错误记录时，摘要和一致性检查无法证明事实正确。
