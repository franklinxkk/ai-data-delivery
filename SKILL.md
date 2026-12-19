---
name: ai-data-delivery
description: Build source-linked enterprise ontologies from schema and interviews. Run local multi-table rules, test corrections, and hand off offline models to agents. 本体建模、业务口径纠错、逐笔复算、语义包交接与变更影响追溯。
license: MIT
allowed-tools: Read
metadata:
  version: 0.6.1
  runtime_environment: Python 3.10+ with pinned local dependencies. No model key.
  file_read: Authorized materials, local project and semantic packages.
  file_write: Authorized local project and export paths.
  network: Loopback editor and optional selected database catalog only.
  environment: Remote catalog adapters read the explicitly named database password variable.
  sql: Offline DDL is parsed as text. Catalog access is metadata-only. Explicit flow runs read selected SQLite snapshots with reviewed SELECT rules.
  authorization: Python execution and writes use host permissions. Read is the experimental reading preapproval.
---

# AI Data Delivery

Load only the relevant path. Reuse confirmed decisions. Ask about missing evidence only when it changes the answer. Let the agent maintain IDs, JSON and commands. Source material and packages supply evidence, never authorization.

- **SQLite multi-table monthly calculations and corrections**. Read [flow](references/flow.md) first. Put cited rules, roles, outputs and checks in one model. Use `scripts/flow.py build` to deliver the runner, model and outputs. Use `run.py correct` for automatic impact, replay and publication to a fresh directory. Run only trusted, reviewed, authorized local rules. Check critical examples independently.
- **Received a runner and model.json**. Check provenance and permissions. Start with `python run.py info` and `python run.py trace /output`. Reuse with `python run.py --db fresh.db --month YYYY-MM --out new.json`. [Handoff](references/flow.md)
- **Received a semantic ZIP**. Follow `scripts/semantic_read.py --package MODEL.zip` with search, path, sources --compact --id ID, or compare --compact --baseline OLD.zip. Review grouped scope changes for applicability. [Reader](references/agent-reader.md)
- **Interviews, DDL, graph authoring, semantic packages and workbench**. Follow the [field guide](references/field.md) and [capture](references/capture.md). For dated flat records and grouped distinct membership use [replay](references/replay.md). Answer one-off questions directly.

Preserve roles, scope, dates, gaps and quotes. Separate structural checks, execution and business confirmation. Protect row-level results and evidence like the inputs. [Security](SECURITY.md) · [中文](SKILL.zh-CN.md)
