# 现场对账

请业务负责人指出客户已有的封单或源系统控制记录。先核实一单的标识、覆盖时间、状态、数量与金额单位。建模者把这些列与导出明细对应一次，换快照时按相同映射复核。无需逐行编写预期。只有明细时，向资料负责人索取相同范围的控制记录，保留完整性缺口。用本次明细重算出的控制数无法发现这次漏导。

例如，封单记录每单已过账行数及金额，作废行不计入。宿主把以下清单保存为 `checks.json`，在[现场交付](onsite.md)的 `survey` 和 `draft` 命令中分别追加 `--checks checks.json`。先看 `survey.json` 中的 `integrity` 并修复差异，再建档。重开时自动使用决定中保存的清单。

```json
[
  {
    "parent": "orders", "child": "lines", "foreign_key": "order_id",
    "count": "line_count",
    "sum": {"parent": "total", "child": "amount"},
    "where": {"column": "state", "known": ["posted", "void"], "include": ["posted"]}
  }
]
```

- 使用 `onsite_assets.collect` 规范化且已排除阻塞的资产。`onsite_integrity.candidates(assets)` 仅提示已登记的跨表关系。例中 `lines.order_id` 须指向 `orders` 主键。每个父键在本次导出中唯一。检查覆盖整份导出，先在来源对齐期间与范围。
- `count` 必填，绑定父表非负整数列。少了金额为 7 和 −7 的两行，合计不变，行数仍会报错。省略 `sum` 时只核行数。启用时要求父表合计和所有计入行的值为数值，按规范化后的十进制值精确比较。金额建议使用整数分。
- 省略 `where` 时计入所有明细。指定时登记全部允许状态 `known` 及参与统计的非空子集 `include`。状态为空或未登记、主键为空或重复、缺少对应父键均阻断，作废行也检查。父表为空无法核验。没有计入行时该单必须明确为零行，已配置的合计也须为零。
- 宿主调用 `onsite_integrity.validate(assets, checks)` 查看各项 `ok` 与 `issues`，按表、列、首个出错数据行（从 1 开始）和建议回查原件。调用 `require_valid(assets, checks)` 时失败抛出 `ValueError`。两者均要求非空清单。

通过只说明已声明的逐单行数及所选合计相符。父子整单同时缺失、同数同额替换、同源共同错误仍可能漏过。`independent_verified` 始终为假。来源独立性、原件真实性及授权由宿主另核。见[现场交付](onsite.md)。
