#!/usr/bin/env python3
"""Build a deterministic skill archive from tracked runtime files only."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import zipfile

import yaml

ROOT = Path(__file__).resolve().parents[1]
FILES = {"SKILL.md", "SKILL.zh-CN.md", "README.md", "README.zh-CN.md", "SECURITY.zh-CN.md", "CHANGELOG.md", "LICENSE", "SECURITY.md", "requirements.txt", "requirements-connectors.txt"}
RUNTIME = FILES | {
    "scripts/delivery.py", "scripts/_sql.py", "references/graph-delivery.md",
    *("workbench/delivery_" + f + ".py" for f in ("author", "graph", "host", "intake", "review", "runtime")),
    "workbench/worksheet.py","workbench/sheet_bridge.py","workbench/projection.py","workbench/fact_gate.py","workbench/static/worksheet.html","workbench/static/worksheet.js","references/sheets.md",
    "scripts/chain.py", "workbench/chain.py", "workbench/chain_discovery.py", "references/chain.md",
    "integrations/workbuddy/commands/add.md",
    "scripts/onsite_acquisition.py","references/onsite-acquisition.md",
    "scripts/onsite_job.py","references/onsite-job.md",
    "scripts/onsite_custody.py","references/onsite-custody.md",
    "scripts/onsite_assignment.py","references/onsite-assignment.md",
    "scripts/onsite_field.py","references/onsite-field.md",
    "scripts/onsite_decision.py","references/onsite-decisions.md",
    "scripts/onsite_workspace.py","references/onsite-workspace.md",
    "scripts/onsite_focus.py","scripts/onsite_meaning.py","references/onsite-meaning.md",
    "scripts/onsite_acceptance.py","references/onsite-acceptance.md",
    "scripts/onsite_purpose.py","references/onsite-purpose.md",
    "scripts/onsite_work.py","references/onsite-work.md",
    "scripts/onsite_roles.py","scripts/onsite_integrity.py",
    "references/onsite-roles.md","references/onsite-integrity.md",
    "scripts/onsite.py","scripts/onsite_assets.py","references/onsite.md",
    "scripts/ontology.py","scripts/ontology_api.py","scripts/ontology_origins.py","scripts/ontology_intent.py",
    "references/intent.md","examples/ontology/intent.py",
    "references/origins.md","references/assurance.md","examples/ontology/assured.py","references/relations.md","references/grain.md",
    "references/reviewed.md","references/field-witness.md","references/populations.md","examples/ontology/reviewed.py",
    "scripts/field.py","scripts/field_recheck.py","scripts/field_portal.py","references/portal.md","references/event-anchor.md","scripts/field_intent.py","scripts/field_assets.py","scripts/field_evidence.py",
    "references/commissioning.md","references/survey.md","references/language.md","references/trust.md","references/finality.md","references/memory.md",
    "scripts/field_words.py","scripts/field_review.py","scripts/field_finality.py","scripts/field_memory.py","scripts/field_survey.py","scripts/field_trust.py",
    "examples/ontology/demo.py", "examples/relational/demo.py", "examples/semantic-workbench/transport.sql", "examples/semantic-workbench/transport-v1.txt",
    *("workbench/static/" + f for f in (
        "app.js", "graph-layout.js", "graph-view.css", "graph-view.html", "graph-view.js", "i18n.js",
        "index.html", "knowledge.css", "knowledge.js", "metadata.js", "query-bindings.js", "scenarios.js",
        "style.css", "ui-en.json", "vendor/elk-LICENSE.md", "vendor/elk-source.json", "vendor/elk.bundled.js",
        "vendor/force-graph-3d-LICENSE.txt", "vendor/force-graph-3d-source.json", "vendor/force-graph-3d.js")),
    *("scripts/" + f + ".py" for f in (
        "_contract", "ingest_ddl", "knowledge", "start", "semantic_read", "smoke", "neo4j_export", "ontology_export",
        "capture", "replay", "flow", "close", "concepts", "tickets", "business", "review_card", "handoff", "timeline", "assure", "briefing", "regressions", "intake")),
    *("workbench/" + f + ".py" for f in (
        "__init__", "store", "serve", "knowledge", "knowledge_parsers", "definition_review", "pdf_worker", "semantic_package", "semantic_changes", "db_metadata", "replay", "citation",
        "metadata_service", "authoring_inspect", "ddl_integrity", "relation_hints", "material_task", "graph_image", "graph_view", "query_control", "scenario_contract", "ogs_export", "neo4j_export")),
    *("references/" + f + ".md" for f in (
        "advanced", "advanced.zh-CN", "field", "field.zh-CN", "flow", "close", "quick", "objects", "assure", "history", "briefing", "regressions", "delivery", "architecture", "agent-reader", "modeling", "m1-m2-contract", "readonly-metadata", "semantic-package", "capture", "replay",
        "question-workflow", "question-delivery", "query-control", "standards", "neo4j-interop")),
}


def runtime_paths(tracked):
    return sorted(p for p in tracked if p in RUNTIME)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def write_archive(archive, entries, prefix):
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as package:
        for name, data in sorted(entries.items()):
            info = zipfile.ZipInfo(prefix + name, (2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            package.writestr(info, data)
    with zipfile.ZipFile(archive) as package:
        if package.testzip() or package.namelist() != [prefix + k for k in sorted(entries)]:
            raise RuntimeError("archive integrity check failed")
        for name, data in entries.items():
            if package.read(prefix + name) != data:
                raise RuntimeError("archive content differs from source")
    return hashlib.sha256(archive.read_bytes()).hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", required=True)
    ap.add_argument("--community", action="store_true", help="also build a ZIP with SKILL.md at the archive root")
    ap.add_argument("--allow-dirty", action="store_true", help="development preview only")
    args = ap.parse_args()
    if not args.allow_dirty and git("status", "--porcelain").strip():
        ap.error("source is dirty; commit first or explicitly build a development preview")
    metadata = yaml.safe_load((ROOT / "SKILL.md").read_text(encoding="utf-8").split("---", 2)[1])
    version = str(metadata["metadata"]["version"])
    zh = yaml.safe_load((ROOT / "SKILL.zh-CN.md").read_text(encoding="utf-8").split("---", 2)[1])
    if (metadata["name"] != "ai-data-delivery" or zh["name"] != metadata["name"]
            or zh["metadata"]["version"] != version or zh["license"] != metadata["license"]):
        ap.error("skill identity, license or version mismatch")
    tracked = git("ls-files", "-z").decode("utf-8").split("\0")
    paths = runtime_paths(tracked)
    if RUNTIME - set(paths):
        ap.error("missing runtime files: " + ", ".join(sorted(RUNTIME - set(paths))))
    if any(p.endswith((".db", ".sqlite", ".sqlite3", ".pyc")) or "__pycache__" in p or p.endswith(("actual.jsonl", "report.json", "server.json")) for p in paths):
        ap.error("generated database/report/cache found in tracked runtime assets")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    archive = out / f"ai-data-delivery_v{version}.zip"
    manifest = {"name": metadata["name"], "version": version,
                "source_commit": git("rev-parse", "HEAD").decode().strip(),
                "development_preview": args.allow_dirty,
                "files": []}
    entries = {}
    for source_name in paths:
        if (ROOT / source_name).is_symlink() or ROOT not in (ROOT / source_name).resolve().parents:
            ap.error("runtime inputs must be local regular files")
        # Some registries omit extensionless files. Keep one source and one distributable license.
        name = "LICENSE.md" if source_name == "LICENSE" else source_name
        data = (ROOT / source_name).read_bytes()
        if Path(name).suffix.lower() in {".md", ".py", ".js", ".json", ".yaml", ".yml", ".txt", ".html", ".css", ".sql", ".csv"}:
            data = data.replace(b"\r\n", b"\n")
        entries[name] = data
        manifest["files"].append({"path": name, "sha256": hashlib.sha256(data).hexdigest()})
    entries["BUILD.json"] = (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()
    sha = write_archive(archive, entries, "ai-data-delivery/")
    checks = [f"{sha}  {archive.name}\n"]
    if args.community:
        flat = out / f"ai-data-delivery_v{version}_community.zip"
        checks.append(f"{write_archive(flat, entries, '')}  {flat.name}\n")
    (out / "SHA256SUMS.txt").write_text("".join(checks), encoding="utf-8", newline="\n")
    print(json.dumps({"archive": str(archive), "sha256": sha, "runtime_files": len(paths), "source_commit": manifest["source_commit"], "development_preview": args.allow_dirty}, ensure_ascii=False))


if __name__ == "__main__":
    main()
