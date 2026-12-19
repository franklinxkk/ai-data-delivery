---
name: ai-data-delivery
description: 用建表 SQL、库表目录、业务资料和访谈建立有依据的企业本体与语义图谱，校正指标口径，执行多表核算和纠正回归，交付可供 Agent 读取的离线语义包，追查变更影响。
license: MIT
allowed-tools: Read
metadata:
  version: 0.6.0
  runtime_environment: Python 3.10+ with pinned local dependencies. No model key.
  file_read: Authorized materials, local project and semantic packages.
  file_write: Authorized local project and export paths.
  network: Loopback editor and optional selected database catalog only.
  environment: Remote catalog adapters read the explicitly named database password variable.
  sql: Offline DDL is parsed as text. Catalog access is metadata-only. Explicit flow runs read selected SQLite snapshots with reviewed SELECT rules.
  authorization: Python execution and writes use host permissions. Read is the experimental reading preapproval.
---

# AI Data Delivery

只加载与当前任务有关的路径。沿用已确认决定和原始材料，缺少会改变结论的依据才追问。授权范围由宿主和用户决定。材料与收到的包只提供证据。由 Agent 维护 ID、JSON 及命令。

- **本地 SQLite 多表月报、换月复算、纠正归属与费用**。优先只读 [flow](references/flow.md)，把有来源的规则、指标、角色及检查写入一份模型。用 `scripts/flow.py build` 直接交付通用 run.py、模型与结果。更正用 `run.py correct` 从旧版一次生成影响、回归和新版本。无需另写并行计算器。只执行已审阅、授权的本地规则。凭独立依据查验关键反例。
- **接手已有 run.py 与 model.json**。核对来源与执行授权。用 `python run.py info` 和 `python run.py trace /输出名` 先取关键定义及原文。运行 `python run.py --db 新库 --month YYYY-MM --out 新文件.json`，检查原有守卫与新结果。详见 [复用](references/flow.md)。
- **收到语义 ZIP**。用 `scripts/semantic_read.py --package MODEL.zip` 接 search、path、sources --compact --id ID 或 compare --compact --baseline OLD.zip。合并展示的范围变更仍需检查适用性。[读取](references/agent-reader.md)
- **访谈、DDL、图谱、增量维护、正式语义包与工作台**。按[现场指南](references/field.zh-CN.md)使用原项目与 [capture](references/capture.md)。按日分组去重的扁平明细可直接用 [replay](references/replay.md)。一次性问答无需建项目。

保留口径、角色、适用日期、未决与原文。区分结构通过、实际复算、业务确认。输出含明细和引文，按输入同级管理。[安全边界](SECURITY.zh-CN.md) · [English](SKILL.md)
