# 无人月结 / Offline close

用于可信、已授权的本地 SQLite 累计快照。Python 3.10+ 标准库。消费者按收到的 dispatch.json 更新对应月份。先确定入口，接手不用重读所有原件。

## 直接运行

```sh
python scripts/close.py pack --start 2026-01 --file spec.json --dest app
python app/close.py --month 2026-01 --db first.db --control jan.json --dest jan
python app/close.py --month 2026-02 --db next.db --control feb.json --prior jan --dest feb
```

pack 生成可复制的 app，内含 close.py、flow.py、job.json。接下来仅更换快照、月份、控制和上次交付路径。调度器检查退出码，非零不交付。上月目录保留。输出中有 YYYY-MM.json、各端同名月报、dispatch.json、model.json、state.json 与 verification.json。多消费者分发属于部署侧，按授权单独交付，勿把整包发给每个消费者。

## 首建

沿用 [flow](flow.md) 语法，额外给 views 和 reconcile。每个节点一条 SQLite SELECT，以节点名直接引用上游。key 保证唯一非空，引文需在相对 spec 文件的 UTF-8 原件中仅出现一次。可用 :start、:end（不含）、:month。为了最小化后续重算，将不变的基础口径和可能更正的规则拆成不同节点。

```json
{"scope":"月度发货","evidence":{"a":["owner.md","按发货月统计。"]},
"nodes":{"items":{"definition":"月内发货","key":["id"],"cite":["a"],"sql":"SELECT id,dept,qty,flag FROM facts WHERE d>=:start AND d<:end"}},
"outputs":{"month":"$month","units":{"from":"items","value":"sum qty"},"details":{"from":"items","by":"id","value":["dept","qty","flag"]},"teams":{"from":"items","by":"dept","fields":{"n":"count","units":"sum qty"}}},
"reconcile":{"qty":["one","units"]},
"views":{"stock":["month","units"],"service":{"fields":["month","details"],"exclude":["details","flag","OK"]}}}
```

views 选择顶层字段，exclude 从某个键控明细排除指定字段等于指定值的行。控制文件如 `{"month":"2026-01","qty":95,"expect":{"2026-01":[[["details","A","qty"],95]]}}`。金额与样例来自独立业务原件。所有历史断言持续有效，口径变化需保留不变样例，冲突时停止并核对来源。

## 接手更正

```sh
python scripts/close.py focus --prior feb
python scripts/close.py focus --prior feb items
python scripts/close.py pack --prior feb --file patch.json --dest new_app
python new_app/close.py --month 2026-03 --db third.db --control mar.json --prior feb --policy notice.json --dest mar
```

focus 先取规则索引和当前模型 revision，指定 ID 时仅取相关定义与引文。补丁只写增量。base 填 focus 的 revision。例子如下。

```json
{"base":"模型修订指纹","since":"2026-02","allow":["details","teams","units"],"evidence":{"b":["新答复.md","从二月起只计已签收。"]},"nodes":{"items":{"definition":"月内已签收","cite":["a","b"],"sql":"SELECT id,dept,qty,flag FROM facts WHERE d>=:start AND d<:end AND flag='OK'"}}}
```

since 限定首个受影响月，不必重写此前日期分支。allow 仅列可变的受影响顶层输出。受控补丁与独立通知 `{"effective_from":"2026-02-01"}` 必须一致，只有更正轮传 --policy。更正控制 expect 至少含一变一稳的独立期望，不在补丁另写 tests。后续沿用 new_app。不能更新早于最近一次生效月的决定，重叠修订要先梳理后续规则。

每次均凭原规则在新快照重算已结账结果，防止历史污染。同月、同一读取事务内，只复用查询、参数和祖先都未变化的中间结果，重新检查所有守卫。可在 verification.json 区分 work、history_checked、impact、changed。重新落盘完整快照，只有实际变化交给消费者。旧版 flow 的 run 和 cycle 仍可用。close 从完整首版启动，旧模型迁移要重新绑定独立验证与消费者。输入、代码和模型都应可信，文件指纹用于一致性核验，不提供身份认证。
