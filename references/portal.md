# 从客户口径到工作台

**适用范围**　一次问多个已发布的月度单值指标。按服务身份独立取数、取证与校验。仅凭用户粘贴的材料不能证明已授权、原件独立或结案仍有效。命令均从已编包的应用目录执行，路径指可信宿主控制的文件。宿主按受权客户与申请人隔离目录，不把命令行入口、原始样本和内部复核记录发给浏览器。运行包本身不访问外部站点。

## 调查与建模

从获权的对象、字段、实际关联键与指标修订开始，核对业务对象、去重和适用期。业务日历不固定时，在资产 lag_days 中登记延迟字段，SQL 使用同一参数，例如 :lag_checks_signed。能力卡可增加以下内容。日历给出每个声明的延迟参数在各月相对于次月一日的天数，截止时点不含当天。声明 calendar 后不能在缺月时沿用上一期或回退固定天数。来源覆盖、业务结案、计算和判例共用该月天数。若重放旧算法，原日历也要覆盖判例月份。

```json
{
  "calendar":{"2026-01":{"lag_checks_signed":3},"2026-02":{"lag_checks_signed":1}},
  "closure":{"office":"registry"},
  "witness":{"origin":"vault"},
  "recheck":{"origins":["issuer","counterparty"]}
}
```

涉及结算争议、原渠道可能共同污染等风险，向业务负责人确认可否由另一名持有人独立出具完整原始记录。上述配置表示任一登记渠道可独立取件，抵触或撤销须重核。每张表除 key 外的所有计算、时间、必填字段都纳入 compare。不能把证明争议的唯一原件设为可任意替代。若客户只承认一家，单独登记该家。无权取得的证据应标缺失。旧项目须按批准决定显式增配，重新编包与授权。

## 取件和验收

```sh
python close.py field orders --app . --batch INPUT --month 2026-02
python close.py field certify --app . --batch INPUT --month 2026-02 --dest RELEASE
```

第一条生成当前批次已批准能力的取件单，逐项绑定持有人、项目、月份、批次、快照、修订、能力、绑定和字段。宿主从受控服务地址簿找到持有人，独立读取原件，记录调用与失败。禁止把本地账或 Agent 结果重新包装成原件。宿主将响应写至 INPUT/originals.json，第一层以能力 ID 为键，第二层以登记的 origin 为键。每份有效回复包含以下字段。

- status 为 issued。ticket 原样回显本次取件单。ref 为可查的凭据号。
- document 与 proof.json 的单项同形，包括 project、month、batch、capability、revision、source、lines。明细给足每张表的 columns 和 rows。不能只给总数。
- trace 是与该份 document 绑定的[单项采集和复核路径](trust.md)。必须追到指定持有人，且与采集链、外部档案、其他有效外证独立。
- 超时或不可用可返回仅含 status 的 timeout 或 unavailable。全部缺失则暂停，已回件矛盾、范围有误、复核不独立、逐行不符即暂停，其他登记渠道成功也不能抵消。核验不是多数表决。主凭来源有争议但确有可用备用时仍须通过原有的独立档案和验收校验。
- 授权方每次读取结果前要回查端点，grant.confirmations[能力ID] 是当前仍有效的已采用回复的 {origin: 摘要}，摘要按 flow.ledger_hash 对整份回复计算。不得抄上一次的发布摘要充当本次回查。无法复核时不要提供确认。最新结案 seals 也必须有效。浏览器不得提交这些信息。

证据来源、时效和访问控制依赖宿主。摘要比较只能发现变化，无法鉴别所有持有人共同认错或被同一上游误导。存在未解争议时应升级给实际定案人。

## 语义发布、知识与问数

```sh
python close.py field portal --app . --file catalog.json --month 2026-02
python close.py field dispatch --app . --release RELEASE --grant grant.json --request goals.json
```

catalog 包含 project、objects、relations、metrics。对象用 id、key、columns，主键为字符串或有序数组。关系用 left、leftKey、right、rightKey，每对键分别列出。指标用 id、name、unit、revision、since，确保“名称是多少”在相应卡上可定位。portal 将目录和包的主键、字段、声明的关联、指标、版本及单位核对，输出绑定和口径。对接器负责将底座 ID 映射到已审定的物理列，核实实际 SQL 关联与所有限制均已登记，不能只按同名换绑。该命令不执行远端发布。宿主将结果绑定和定义写入审批流程，经受权服务回读核对发布和计算后，以能力 ID 为键把当前获准的 metrics 放到 grant.published。另须正常校验 grant.allow、批次、包与发布版本。

工作台将原问按独立目标切开，保留首尾、连接词和共享条件。双解读由两个隔离的解读者对照原话、选定月份和已授权目录各自作出。只允许整月单值，不支持的范围、否定、分组、单位或时点传 null。共享限定作用于全部相关项，无法确定作用范围时暂停。完整请求示意如下。

```json
{"question":"三月销售额多少，退款额呢？","month":"2026-03","segments":[{"text":"三月销售额多少，","votes":["sales","sales"]},{"text":"退款额呢？","votes":["refunds","refunds"]}]}
```

dispatch 先检查分段按序无遗漏，再校验每项的双解读、部分明显冲突、定义和当前授权。缺少证据的单项不带 value。不能从两票一致推断业务一定正确，也不能单凭表面断句消除跨项歧义。对要求绑定原句模板的任务继续使用严格的 field ask。两份模型解读若共错仍可能误放。发布时回放易混口径、额外限制及遗漏目标的反例。知识引用按获权库、适用月份、修订、有效状态和条款取回，撤销可选引用不应撤掉独立获权的数字。文件是审批条件时须同时撤销数字授权。卡片、问答和后续追问都要走当前服务，禁止将只读输出用于自动付款。
