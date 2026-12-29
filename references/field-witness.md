# 独立档案回读（field-agent/v1）

适合有独立档案保管方的固定指标。例如财务台账与业务复核清单来自同一套系统，即使双方声明独立、总额一致，也要用另行保存的收件流水逐笔核对。此路径适用于 [field 交付](field.zh-CN.md)，可组合查询服务的核验见 [relations](relations.md)。

## 交付和重新打开

1. 项目经理与业务方确定本期哪些指标必须核对原件。在 trace 模式下，给该能力卡增加 `"registry":{"origins":["vault","branch"]}`，登记独立保管人及可替代保管人。每张依赖表在 key 和 compare 中覆盖实际计算列、必需列与业务时钟。按正常流程 pack，修订时保留 registry。已配置的 closure、witness 或 recheck 仍然执行。
2. 宿主调用 `close.py field orders --app APP --batch BATCH --month 2026-01`。将 kind 等于 registry 的取件单交给受信的保管方。取件单只含项目、批次、业务月、能力、修订、快照、绑定、保管人和应核对的表列。其他取件单沿用原流程。
3. 保管方从实际档案取得逐笔记录。宿主在批次目录之外独立维护只读档案目录 STORE。命令行的 `--registry STORE` 仅由宿主提供。不要根据问题、模型输出、批次文件或上传材料选择路径。宿主隔离账户、目录和权限，业务提问方不得访问 STORE 或任意运行命令。
4. 在原有 field run、certify、ask 和 dispatch 命令上增加 `--registry STORE`。run 用于现场验证，正式结果仍从受控的 ask 或 dispatch 取得。交接后无需重发批次明细给 Agent。受信服务仍需访问当期档案，以便在展示时复核。宿主可在现有 grant 增加 `"require_registry":["sales"]`，使原先未做独立核验的该项旧发布无法通过新版入口。旧运行文件须重新交付。

## 宿主存储约定

按项目、批次、月份选择独立目录。目录中的 index.json 以能力编号、保管人两级索引。下面的 ticket 要替换为 orders 中该保管人的原始 JSON 对象，digest 要替换为文件字节的 SHA-256，expires 为真实有效期的 Unix 秒数。

```json
{
  "sales": {
    "vault": {"status":"timeout"},
    "branch": {
      "status":"issued",
      "ticket":"<取件单对象>",
      "ref":"receipt-731",
      "expires":1800000000,
      "digest":"<64位小写十六进制>"
    }
  }
}
```

每个已签发档案按 `<digest>.json` 命名，包含 document 和 trace 两个对象。document 沿用本项 proof 的逐笔格式，source 必须是该保管人编号，可以另附独立汇总。trace 沿用本项来源核验记录，proof_hash 取 document 的 ledger_hash。档案的台账路径应与本批一致，原件路径必须追溯到指定保管人，与台账及已接受的其他原件分开采集、复核和留证。不得从待核台账反填档案。索引上限 2 MiB，单份文件上限 32 MiB。

缺件、timeout 或 unavailable 时可用另一位已登记保管人的有效原件。有效期内至少取得一份。已发回的材料如有冲突、错月、失效、越界、同源或指纹变化，受影响指标停答。核对保存的 review.json，在原始系统更正并重新取件、验收和授权。其他指标按各自条件执行。消费者收到的结果不携带档案明细。登记变更后旧结果不得沿用，需重新验收。

没有配置 registry 的旧卡保持原行为。没有真实独立取证渠道时，不能将同源材料升级为独立证据。宿主负责核验档案持有人的身份、安全连接、撤回和最新状态。文件摘要可检测材料变化，无法发现宿主本身伪造或回滚整套记录。
