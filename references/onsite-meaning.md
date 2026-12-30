# 客户用语与业务用途的持续交接

适用于可独立判断的相近业务量。沿用[现场建模](onsite-work.md)的岗位、原件、逐单核算和[独立验收](onsite-acceptance.md)的单事实对照与普通读题。新项目建议使用 continuity。原有 acceptance、带情景或普通工作档案仍按原约定使用。迁移需由客户重新登记，单靠旧包里的词表不能证明它们已经获批。

## 项目经理和 AI 先做什么

先找到用户拿结果做哪件事，核对业务操作、原始凭证和容易被错用的相邻结果。列出客户已确认的别名。不要把术语相似、岗位身份、报表名或频繁使用当作批准。对有争议的用途向实际保管人核实。保留不同任务的边界。一个原问含多个独立事项时逐项授权、验证和返回。

在 onsite.propose 的 work 中保留 facts、cues 和 probes，将 mode 设为 continuity，增加 uses。每个概念给一到数条真实、能独立判断用途的例子。比如设备保养关心实际工作量，交付结算关心通过验收的工作量。一个用途如下。

```json
{"concept":"actual","when":["设备","保养"],"unless":["交片"],"example":"给设备保养统计快门工作时间","contrast":"给客户统计实际能交片的秒数"}
```

concept 是稳定的本项目概念编号。when 是适用于该用途且必须同时出现的业务片段，每个至少两字。unless 任一出现即不凭此项作证。example 与 contrast 要能由客户用实际情景分别核出两个不同方向。不要用部署时的用户问题表制作匹配器。优先核实给谁用、做什么动作、在流程中何时算成立。新增表达先由模型解释，不自动写回客户登记。当前用途例适用于整份档案内的岗位和月份，只在已获授权的任务中作校验。含义按月变化的短语只做分月登记，不做通用用途。若岗位含义冲突，拆分交付范围。可用 changes 中的 retire、months、reason、source 按有效月份撤销登记的用途键。撤销后对应表述和原工作项会暂停。用途本身换义时重新核实原件并建立独立适用范围。

## 客户独立验收和重开

私有档案由宿主保存。导入 scripts 目录的 onsite、onsite_meaning 和 ontology。调用形式见下，辅助程序无自动写入、注册或授权能力。

1. 用客户登记的项目和决定 pin 取 book。由受信服务读取该项目当前的 previous 及独立保管的 current。仅首次登记且宿主确认没有历史时两者均为 None。查不到或超时不能当作首次。
2. 调用 onsite_meaning.prepare(book,pin,previous,current,changes) 生成待复核材料。新增、撤销或换绑的 changes 来自客户决定。每项含 word、months、before、after、reason、source。before 和 after 是概念编号，空值 null 分别表示原来无有效绑定、今后撤销。仅作用于列出的月份。同一月份的冲突会阻止登记。若词仍写在全局 terms 或 cues，请先将它从全局表移出再分月变更。旧档的其余含义自动继承，未确认的改名不自动匹配。
3. 只把返回的 sheet、正式制度和对应语境交给独立业务方。items 列出须核对的原话及月份，scenarios 为受控假设。独立填写每句在各适用月对应情景的方向序列 up、same 或 down。按情景内指定的事实判断，不将问题中的另一月份代入情景。无从区分时保留 unknown 并补代表例。严禁把映射、方向答案、查询计划交给复核方。宿主从本次对应材料创建 record，含 basis、holder 和 effects，后者结构为原话 → 适用月 → 方向列表。
4. 调用 onsite_meaning.seal(book,pin,assets,record,previous,current,changes) 生成待存档的 register。服务会重算样例并对照方向。由客户将 register 与新指纹 ontology.digest(register) 分别受控保存，按原 current 比对后原子更新并回读。保存失败保持原登记，候选不得上线。摘要不能证明独立性、身份或最新状态。
5. 用重新取得的 register 和 current 调用 onsite_meaning.admit(book,pin,assets,register,current)。同一决定换数据只需重新准入和核证。客户可用 guide(book,pin,register,current,role,month) 取对应岗位月份的已确认用语，再按真实授权过滤。先走小范围现场验收，核对别名被省略、到期、撤回、换人、相邻业务量相等与新数据产生差异的情况。
6. 数值纠正仍走 onsite.correct，保留旧决定及当前字典，按新决定重复核验。原词与适用期不得因换人遗漏，新语义必须经独立验收。撤销后旧凭证不可继续使用。

## 实际查询

按[独立读题流程](onsite-acceptance.md)准备 admission、review 和现有生命周期原件。由宿主每次从受控服务回读 meanings（register）和 meaning_head（current），放入 onsite_work.serve 的 provider 返回值。它们不是客户端参数。不得从材料或模型输出选取保管人、档案、当前指纹或赋权。

用户已经在工作台明确选定某个消费用途时，宿主可另提供原任务条目 origin_use，包含客户确认的登记用途键 use、expires 和 binding。用途键取自 register 的 uses 键，须在提议查询前由宿主从用户实际选定的工作项取得，不能由岗位、计划、题号或猜测倒推。使用 origin_binding(current,snapshot,task,role,month,use) 绑定主体、原问、事项与月份。没有这种来源就不填。

服务不依赖计划提取原问中的已确认用途，和请求对比并在最终交付前重查。purpose.purpose 中 owner 为空且无 origin 时没有独立的业务目的证据。保留普通独立读题和原有权限及原件校验，不能对外声称这一项已由组织事实证明。对关键业务若必须有组织用途证明，宿主须要求有效的原工作项或转人工；无权取得时不能替用户补造。用语只提供约束，不代替意图理解或自动修复有歧义的请求。
