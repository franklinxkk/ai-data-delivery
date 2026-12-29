# 现场交付与换人复算 · Commissioning

客户交付的主线是项目经理和业务负责人能一起检查的一笔业务。先用真实材料理解它，再让另一个人或 Agent 只通过授权接口重做。客户保存决定和历史，Agent 维护下述文件与命令。运行目录、表单、调查结果和指纹仅供有权宿主使用。

首次交付时，先从[角色任务与真实消费](onsite-roles.md)确认需要交出的能力。客户有相应的封单、清点数或原始控制记录时，加上[逐键完整性检查](onsite-integrity.md)。draft 附上 --tasks tasks.json 和适用的 --checks checks.json。仅用原生发布或直接开放内部运行件会绕过角色验收。

新建交接项目使用[业务事实与角色验收](onsite-work.md)，draft 增加 --work work.json。旧决定不自动迁移。

## 接到第一批资料

从[工作台采集](capture.md)或客户的底座导出开始。复用[现有关系模型](relations.md)的 assets、form 和[口径对照](assurance.md)。执行 `python -B scripts/onsite.py survey assets.json 01调查`。可追加 `--articles articles.json` 合入[语义 ZIP](agent-reader.md) 的 articles 输出，保留整组文档、引文绑定和版本。对象可带 fields 列名说明，行可按 columns 排列或使用同字段字典。缺列与显式空值、零分开处理。每次使用已有父目录下的新输出目录。

- 先给负责人看一笔会产生不同答案的业务。指出谁或什么算一条、关系在业务中代表什么、用哪个日期、重复与撤销如何处理。对访谈分歧查原政策或独立凭证。找不到时说明差多少、谁能补、哪部分先用。不得把缺失行改成零、把同一系统的两份导出当两份原件。
- survey.json 提供结构、关系、缺口与修复建议。核对 gaps，修复 blockers。没有数据也能先交调查记录。人工陈述、未分类材料和推断可用于调查，不能在此月度入口充当正式制度。宿主必须另核来源、项目、时效和授权。
- 由 AI 生成表单，使用已审阅的 SELECT、明确的 grain、按期 parameters、来源、independent 核对点与[意图范围](intent.md)。避免重复写死参数。过滤、分组的字典来自业务定义。一个概念只绑定一种 measure，明细和汇总可以引用同一节点。试算数据用小型虚构样本，预期独立取自有依据的业务决定。不要从待检计算抄答案。

## 冻结业务决定

`python -B scripts/onsite.py draft assets.json 02初建 --form form.json --months 2026-01 2026-02`

按原问题核对业务范围后再提交。月度入口固定明确月份，含相对日期的请求由宿主依据业务日历和当前授权上下文先解析并记录。原生表单保留原约定。可用 `--holds gaps.json` 显式暂停整月，例如 `[{"months":["2026-02"],"issue":"缺结算附件","owner":"结算主管","next":"补签发版和适用月"}]`。只在有证据的月份试算。跨月结果不能冒充完整。补齐时重新提交完整范围。单节点冲突沿用 conflicts=isolate。不能隔离的跨业务依赖拆成独立交付范围。

- 交接.md 和 scope.json 给出各月本地计算状态、来源、参数、受影响对象与下一步。已试算尚未验证正式接口。
- 客户在受控登记端保留 decision.json、其原始顺序、材料、审核人及当期指纹。送审阶段输出的指纹只是内容标识。客户从外部登记系统取得当前有效指纹。**不能从待验文件临时计算或采信同目录的指纹来批准自己。** 保留旧版本用于有明确授权的历史复现。不要给最终用户开放登记端。
- 独立原件、日期核对与身份权限仍由宿主负责。代码不读取聊天记录、不签发凭证，无法鉴别客户登记系统造假。

## 更正与重开

`python -B scripts/onsite.py correct new-assets.json 03更正 --book 02初建/decision.json --pin CURRENT --patch delta.json`

指定 parameter、months、value、source、reason 和一个在生效月内的 trial。trial 沿用 assurance.trials 的 month、rows、expected。需要能让旧值和新值在受影响的概念上得出不同结果。原验例若受影响，用 replacements 数组按从零开始的 index 和 expected 明确更改受影响的预期，保留原样本和原决定。检查所有同时使用本次制度的节点和月份。程序无法从文本证明一个数值就是客户意图。

- 一次处理一个参数及同一旧值的指定月份，范围取拍板适用月，until 含截止月。支持已经建档的历史月。正常更正提供新版制度，确属原文未变的映射误录才显式设 mapping_fix 为 true。单月政策表与参数互校时，可用 policy_cell 指定 table 和 column，试算只还原该月主键行的一格制度值，其余行不变。
- 新规则覆盖的是受控月份。改变业务键、结构、单位、非数值规则、已设的外部 checks 或扩大月份时，回到原决定重新核对受影响的映射和试算。不要删除旧控制以通过检查。旧案件归档，新决定获准后再换发。
- `python -B scripts/onsite.py reopen latest.json 04移交 --book 03更正/decision.json --pin APPROVED` 复用已确认决定，在新快照上重算。使用实际的外部指纹替换 CURRENT 与 APPROVED。若使用 articles，每步提供相同来源的有效导出。字段、关系、字典值或依据失配时定位变更并重新确认。交付目录不带授权、底表和外部凭证。

## 接手者验收

在项目根目录导入 `from scripts import onsite`。宿主保管 collect(raw, articles) 返回的规范化资产。加载运行包时从独立登记端取有效决定和指纹，调用 `onsite.verify_deployment(book, pin, assets, model)`，返回的校准摘要供当前授权使用。撤回、更换快照或人员后重新核对。只有当前有权的原始任务、请求、独立解读、原件和持有人均匹配才可正式答复，详见[宿主接入](reviewed.md)。只向消费者暴露获准目录及标准 API。

给未见过建模对话的人一个陌生问题。独立取得预期列、行和确认的请求，调用 `onsite.accept(book, pin, assets, send, cases)`。send 是已授权 API 的单次请求函数。cases 每项为 request、columns、rows。返回的是这批最终答复的核验记录，只证明已测范围。拒绝、无效过期、换人撤权、下架和同值错月另外做反例，失败不得回退旧数字。

## English operator notes

Use survey to inventory authorized assets and optional articles. Resolve blocking evidence with the responsible owner. Draft a reviewed monthly form and isolate unsupported periods using holds. Retain each approved decision and its current fingerprint in a separately controlled register. The commands above show the exact arguments. A draft never grants access. Use correct for a bounded parameter revision with a discriminating independent example. Supply replacement expectations only for affected assertions. Reopen on a fresh snapshot after approval. Verify the deployed revision against the external pin, then exercise the authorized API through final delivery. Keep customer assets, receipts and grants on the host. A changed structure, withdrawn source or new reporting period requires renewed review. See [host responsibilities](reviewed.md).
