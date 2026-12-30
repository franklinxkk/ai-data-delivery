# 把现场用途交到智能工作台

项目经理让实际收件人各拿一张正在使用的表单，说明谁在什么环节作出什么决定、哪种看似相同的量不能代替它。选一张两种算法碰巧同值的原件，再找一个只改变一项事实就能分开结果的情景。按客户原件核实，保留不命中的例子。客户没有决定的含义继续标为未知。

例如柜台按所有回执排班，质检按关账日前收到的回执考核。把一张迟到回执改为按期到达，排班量不变，考核量增加。如果一份工作项同时服务两个目的，不能把页面、角色或入口标题当作用户已选定的目标。应取得该次实际选定的操作，或从独立的自由提问开始。

## 项目经理与客户一起建模

沿用[现场档案](onsite-work.md)和[词义登记](onsite-meaning.md)中的 facts、cues、probes、uses 及独立验收。采用 workbench 模式，把 routes 与上述字段一起放进 work。每条映射引用 uses 中已经单独验收过的一个 example，限定岗位与月份。没有可确认的入口时 routes 为 []，仍可接自由提问。不要增加读表或业务动作权限。

```json
{"entry":"frontdesk.hours","example":"柜台登记工时","roles":["desk"],"months":["2026-02"]}
```

宿主按真实配置回读 catalog，只取交付范围内的操作。它由客户业务系统提供，不从项目经理的映射、页面名称、模型或题库生成。

```json
{"frontdesk.hours":{"owner":"接件处","action":"为全部收件排班","excluded":"考核办理是否及时","source":"岗位登记单 3 第 2 版"}}
```

同一入口若因岗位或时间改变用途，必须给实际不同的原始操作单独登记版本。重叠、缺少独立依据或两个用例无法区分时，先隔离该映射，保留其余已验证交付。不要事后拿查询答案倒推出用途。

1. 走 onsite.propose、onsite_meaning.prepare、seal、admit。原决定、词义、当前指纹与数据准入凭证由服务端各自管理。修正制度仍用 onsite.correct，保留原用语变动和独立验收。旧项目按原模式运行，采用新模式时重新提议并验收。
2. 调用 onsite_workspace.prepare(book,pin,register,current,catalog)。只把 sheet 和对应原件给独立收件人。让他分别预测每个 action 和 excluded 在 scenarios 下的变化。方向用 up、down、same，无法判断时补例。review 含 basis、holder 和 effects，effects 为操作编号到含 action 和 excluded 两个方向数组的对象。两种用途须有不同且已验证的方向序列。
3. 调用 onsite_workspace.commission(book,pin,register,current,catalog,review)。客户复核真实来源后，用比较当前版本的方式保存返回的 certificate 和独立 head（ontology.digest(certificate)），回读校验再切换。写入失败保留上版。更改制度、词义或操作定义后重做验收。换数据重开原决定、重做数据准入并重新取证。注销、换人和撤销要及时反映在当前状态，旧回执不得恢复使用。

## 工作台接入

在受信服务端执行。所有输入来自身份系统、用户确实打开的工作记录和独立登记服务。这个模块只做本地验证，不管理登录、数据库、密钥、签名或事务。必须在服务器检查会话属于当前用户。不要接收模型或浏览器自行提交的证书、事件、用途键或回执。摘要只用于核对关联。

- 受信 session 记录含 project、session、epoch、subject、role、month、key、turn、question、item、enabled、expires。epoch 为权限版本字符串。turn 是用户此次原始任务 id，question 保留原话。月与原单由宿主根据已确认的范围记录，汇总 key 为 null。enabled 为布尔，expires 为 Unix 秒。用户没有选择操作时，宿主明确登记 item 和 event 均为 null。不能因一个选中项读取失败就退回自由提问。
- event 是带授权范围的原工作记录。与 session 共享 project、session、epoch、subject、role、month、key、item，另有 entry、version、operation、enabled、expires。version 为原单版本字符串，operation 是宿主对当前真实 catalog[entry] 计算的 ontology.digest。权限或原单变化应撤销原会话记录。用户要改做另一件事，另起独立授权的回合，不挪用旧工作项。
- 计划生成前，一名独立读者只看原话及允许披露的业务情景，提取当前目标的唯一原文片段 span 和按情景排列的 effects。让读者判断所问业务量在假设中怎么变，不把原问月份、单号或过滤条件套进假设。不得给读者指标绑定、方向答案、计划或查得的数字。纯未知时 span 为空字符串，effects 全为 unknown，继续原 focus 校验，无须仅因没命中就追问。此读者判断是模型意见，不是组织证明。
- 用原先的 focus 读者另行标注背景、明确排除和整组分列。目的片段不能和被排除的片段重叠。若读者误解同一目的，单靠语言仍可能错放或误拦。不得把测试结果写回客户用语。

```python
from scripts import onsite_workspace as ws, onsite_work

# Before planning. Persist independently under the authenticated turn.
receipt = ws.capture(certificate, head, admission, session, event, reading)
# After durable save and read-back. The two callbacks take no plan arguments.
provider = ws.provider(load_current_rule, load_workspace)
result = onsite_work.serve(book, pin, assets, provider, load_evidence, proposal)
```

load_current_rule 每次回读原 focus 的授权、当前准入、独立读题、词义及凭证。load_workspace 每次按当前认证主体及原回合重新读取 certificate、head、session、event、receipt 组成的字典。receipt 必须取自计划前不可改写的记录，不能用当前计划或新的会话临时重建。宿主把来源接口故障作为暂停，确认权限和原单恢复后重新核验。只有最终返回的 rows 可展示。返回的 purpose 内层 purpose.workbench 记录渠道、用途键、方向判别程度及回执摘要。不得把这个键当作下次授权。
