"""Native product tests. Set JAVA_HOME and ADD_NEO4J_HOME to exercise the embedded store."""
from contextlib import closing
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid
import zipfile

from tests.test_semantic_package import asset
from workbench.delivery_graph import LocalGraph, _parse
from workbench.neo4j_export import export_neo4j, export_project_neo4j
from workbench.semantic_package import read_package
from workbench.serve import ModelWorkspace


def delivery(path, title):
    workspace = ModelWorkspace(path).knowledge
    def save(action,**kwargs):
        return action(dict(operation_id=uuid.uuid4().hex,revision=workspace.state()["revision"],
                           **kwargs))["result"]
    predicate = '确认 "关系"\n MATCH (n) RETURN n'
    for row in (asset("a","entity",title),asset("b","entity","组织"),
                asset("edge","relation","归属",**{"from":"a","to":"b","predicate":predicate,
                                                      "relation_type":"business"})):
        save(workspace.edit,asset=row,confirm=True)
    snapshot = save(workspace.publish,asset_ids=["edge"])["snapshot_id"]
    model = path/"authorized.zip"
    model.write_bytes(workspace.download(snapshot))
    return export_project_neo4j(path,snapshot)[0], read_package(model)


def replaced(raw, filename, change):
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        entries = {n:archive.read(n) for n in archive.namelist()}
    content = change(entries[filename])
    assert content!=entries[filename]
    entries[filename] = content
    manifest = json.loads(entries["export-manifest.json"])
    manifest["files"][filename] = sha256(content).hexdigest()
    entries["export-manifest.json"] = json.dumps(manifest).encode()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf,"w",compression=zipfile.ZIP_DEFLATED) as archive:
        for k,v in entries.items():
            archive.writestr(k,v)
    return buf.getvalue()


class DeliveryChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="图库 交付 ")
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.raw, cls.pkg = delivery(cls.root/"正式","客体甲")

    def test_delivery_csv_must_match_original_model(self):
        ns,tables = _parse(self.raw)
        self.assertEqual(len(ns),64)
        self.assertEqual(len(tables["assets"]),3)
        self.assertEqual(len(tables["references"]),2)
        self.assertEqual(len(tables["relationships"]),1)
        other = export_neo4j(self.pkg,review=False)[0]
        review = export_project_neo4j(self.root/"正式",self.pkg.manifest["snapshot_id"],review=True)[0]
        for raw in (other,review,b"invalid",
                    replaced(self.raw,"snapshots.csv",lambda b:b.replace(b"delivery,", b"review_only,",1)),
                    replaced(self.raw,"assets.csv",lambda b:b.replace("客体甲".encode(),b"changed",1)),
                    replaced(self.raw,"relationships.csv",lambda b:b.replace(b",a,b,",b",b,a,",1)),
                    replaced(self.raw,"references.csv",lambda b:b.replace(b",edge,a",b",edge,b",1)),
                    replaced(self.raw,"evidence.csv",lambda b:b.replace(b"reviewer",b"other",1)),
                    replaced(self.raw,"import.cypher",lambda b:b+b"\nRETURN 1;")):
            with self.subTest(size=len(raw)), self.assertRaises(ValueError):
                _parse(raw)

    def test_never_claim_an_unrelated_directory(self):
        with self.assertRaisesRegex(ValueError,"empty directory"):
            with LocalGraph(self.root/"正式"):
                self.fail("unexpected store")

    @unittest.skipUnless(os.getenv("ADD_NEO4J_HOME"), "embedded Neo4j is optional")
    def test_native_delivery_reopen_and_refuse_damaged_graph(self):
        other, second = delivery(self.root/"第二个","客体乙")
        home = self.root/"独占库"
        def verify(graph, raw, pkg):
            got = graph.read(raw)
            self.assertEqual(got["manifest"],pkg.manifest)
            self.assertEqual({item["id"]:item for item in got["items"]},pkg.index)
        def fault(graph,query,**params):
            with closing(graph._db.beginTx()) as tx:
                values = graph._mapper.readValue(json.dumps(params),graph._map)
                tx.execute(query,values).close()
                tx.commit()
        with LocalGraph(home) as graph:
            with self.assertRaisesRegex(ValueError,"unsupported graph operation"):
                graph._run(None,"RETURN 1")
            with patch.object(graph,"_check_graph",side_effect=ValueError("verification failed")):
                with self.assertRaisesRegex(ValueError,"verification failed"):
                    graph.install(self.raw)
            with self.assertRaisesRegex(ValueError,"not installed"):
                graph.read(self.raw)
            ns = graph.install(self.raw)
            self.assertEqual(graph.install(self.raw),ns)
            other_ns = graph.install(other)
            self.assertNotEqual(other_ns,ns)
            verify(graph,self.raw,self.pkg)
            verify(graph,other,second)
            additional = [delivery(self.root/("项目"+str(i)),"同名对象") for i in range(24)]
            for raw,pkg in additional:
                graph.install(raw)
            for raw,pkg in additional:
                verify(graph,raw,pkg)
        with self.assertRaisesRegex(ValueError,"open LocalGraph"):
            graph.read(other)
        with LocalGraph(home) as graph:
            verify(graph,self.raw,self.pkg)
            verify(graph,other,second)
            for raw,pkg in additional:
                verify(graph,raw,pkg)
            for (raw,_),query,why in zip(additional,(
                    "MATCH (:SemanticAsset {namespace:$ns})-[r:SEMANTIC_RELATION]->() SET r.predicate='wrong'",
                    "MATCH (:SemanticAsset {namespace:$ns})-[r:DEPENDS_ON]->() DELETE r",
                    "MATCH (a:SemanticEvidence {namespace:$ns}) SET a.evidence_json='changed'",
                    "MATCH (s:SemanticSnapshot {namespace:$ns}) SET s.export_purpose='review_only'"),
                    ("relationships","relationships","nodes","nodes")):
                fault(graph,query,ns=_parse(raw)[0])
                with self.assertRaisesRegex(ValueError,why+" differ"):
                    graph.read(raw)
            fault(graph,"MATCH (a:SemanticAsset {namespace:$ns,id:'a'}) SET a.definition='changed'",ns=ns)
            for action in (graph.read,graph.install):
                with self.assertRaisesRegex(ValueError,"nodes differ"):
                    action(self.raw)
            verify(graph,other,second)
            fault(graph,"""MATCH (a:SemanticAsset {namespace:$left,id:'a'}),
                           (b:SemanticAsset {namespace:$right,id:'b'}) CREATE (a)-[:DEPENDS_ON]->(b)""",
                  left=other_ns,right=_parse(additional[-1][0])[0])
            with self.assertRaisesRegex(ValueError,"cross-namespace"):
                graph.read(other)
            verify(graph,*additional[-2])


if __name__=="__main__":
    unittest.main()
