"""Dedicated, embedded delivery store. Only accept original host-authorized graph bytes.

Set JAVA_HOME and ADD_NEO4J_HOME. JPype may be installed in this interpreter
or supplied through ADD_JPYPE_PATH. The host is responsible for authorizing
the exact export and checking revocation before each handoff.
"""
from collections import Counter
from contextlib import closing
import csv
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import sys
import threading
import zipfile
import zlib

from .neo4j_export import AUTH_NOTICE, CYPHER, NOTICES, README, encoded
from .semantic_package import (MAX_PACKAGE_BYTES, SCHEMA, asset_dependencies,
                               validate_semantic_assets)


_LOCK = threading.RLock()
_HOME = None
_STORE = ".add-delivery-graph"
_FORMAT = "ai-data-delivery/neo4j-csv/1"
_HEADERS = {
    "snapshots":"snapshot_id export_purpose manifest_json model_json sources_json task_json",
    "assets":"id kind name definition domain status scope_json asset_json",
    "evidence":"id asset_id evidence_json",
    "references":"from_id to_id",
    "relationships":"id from_id to_id predicate relation_type",
}
_LABELS = {"snapshots":"SemanticSnapshot","assets":"SemanticAsset","evidence":"SemanticEvidence"}


def _check(ok, message):
    if not ok:
        raise ValueError(message)


def _sha(raw):
    return sha256(raw).hexdigest()


def _digest(obj):
    return _sha(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",",":"),
                           allow_nan=False).encode("utf8"))


def _json(raw):
    def unique(entries):
        obj = dict(entries)
        _check(len(entries)==len(obj), "duplicate JSON field")
        return obj
    return json.loads(raw, object_pairs_hook=unique)


def _csv(raw, table, ns):
    columns = ["namespace", *_HEADERS[table].split()]
    reader = csv.reader(io.StringIO(raw.decode("utf8"), newline=""), strict=True)
    _check(next(reader, None)==columns, "invalid delivery columns: "+table)
    rows = []
    for row in reader:
        _check(len(row)==len(columns) and row[0]==ns and len(rows)<500000,
               "invalid delivery scope or oversized table: "+table)
        rows.append(dict(zip(columns,row)))
    return rows


def _decode(data):
    _check(type(data) is bytes and 0<len(data)<=MAX_PACKAGE_BYTES, "invalid graph bytes")
    names = {k+".csv" for k in _HEADERS} | {"import.cypher","README.md"}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        entries = z.infolist()
        _check(len(entries)==len(names)+1 and set(z.namelist())==names|{"export-manifest.json"}
               and sum(i.file_size for i in entries)<=4*MAX_PACKAGE_BYTES
               and all(i.file_size<=MAX_PACKAGE_BYTES and i.compress_type==zipfile.ZIP_DEFLATED
                       and not i.flag_bits & 1 for i in entries), "invalid delivery ZIP")
        declaration = _json(z.read("export-manifest.json"))
        _check(declaration.get("format")==_FORMAT and declaration.get("purpose")=="delivery"
               and declaration.get("draft") is False and declaration.get("complete") is True
               and declaration.get("missing_dependencies")==[] and declaration.get("knowledge_gap_ids")==[],
               "a complete delivery export from the current project is required")
        files = {n:z.read(n) for n in names}
    notice = NOTICES["delivery"]
    _check(declaration["files"]=={k:_sha(v) for k,v in files.items()}
           and declaration.get("notice")==notice+" "+AUTH_NOTICE
           and files["README.md"]==README.format(notice=notice,authorization=AUTH_NOTICE).encode()
           and files["import.cypher"]==CYPHER.encode(), "delivery file or import template changed")
    ns = declaration["namespace"]
    with _LOCK:
        old = csv.field_size_limit(MAX_PACKAGE_BYTES)
        try:
            tables = {t:_csv(files[t+".csv"],t,ns) for t in _HEADERS}
        finally:
            csv.field_size_limit(old)
    _check(len(tables["snapshots"])==1 and declaration["counts"]==
           {k:len(v) for k,v in tables.items() if k!="snapshots"}, "delivery counts differ")
    row = tables["snapshots"][0]
    mf,model,sources,task = [_json(row[k+"_json"]) for k in ("manifest","model","sources","task")]
    _check(row["export_purpose"]=="delivery" and mf["draft"] is False and mf["complete"] is True
           and mf["snapshot_id"]==row["snapshot_id"]==declaration["snapshot_id"]
           and ns==_sha(encoded(["delivery",mf]).encode()), "snapshot identity or purpose differs")
    _check(model["schema_version"]==SCHEMA and mf["model_sha256"]==mf["files"]["model.json"]==_digest(model)
           and mf["files"]["sources.json"]==_digest(sources)
           and mf["files"].get("task.json")==(_digest(task) if task is not None else None),
           "semantic snapshot content changed")
    assets, redirects = model["assets"],model.get("redirects",{})
    execution = mf["scope"].get("include_execution",False)
    validate_semantic_assets(assets,redirects,include_execution=execution,sources=sources)
    _check(assets and sorted(a["id"] for a in assets)==mf["scope"]["included_ids"]
           and all(a["status"]=="confirmed" and not a.get("properties",{}).get("knowledge_gaps")
                   for a in assets), "unconfirmed or incomplete assets")
    # Reconcile every projection to the canonical model, including edge direction.
    expected = {k:[] for k in _HEADERS if k!="snapshots"}
    for a in assets:
        key = a["id"]
        expected["assets"].append([key,a["kind"],a["name"],a.get("definition",""),a.get("domain",""),
                                   a["status"],encoded(a.get("scope")),encoded(a)])
        for ref in asset_dependencies(a,include_execution=execution):
            expected["references"].append([key,redirects.get(ref,ref)])
        if a["kind"] in ("relation","mapping"):
            expected["relationships"].append([key,redirects.get(a["from"],a["from"]),
                                               redirects.get(a["to"],a["to"]),a.get("predicate",""),
                                               a.get("relation_type","business")])
        for item in a.get("evidence",[]):
            expected["evidence"].append([_sha(encoded([key,item]).encode()),key,encoded(item)])
    for k,values in expected.items():
        _check(Counter(map(tuple,values))==Counter(tuple(r[f] for f in _HEADERS[k].split()) for r in tables[k]),
               "graph differs from semantic model: "+k)
    tables["snapshots"][0]["package_sha256"] = _sha(data)
    return ns,tables


def _parse(data):
    try:
        return _decode(data)
    except (zipfile.BadZipFile, zlib.error, csv.Error, TypeError, KeyError, AttributeError, RuntimeError,
            EOFError, IndexError, OverflowError) as e:
        raise ValueError("invalid graph delivery package") from e


def _start():
    global _HOME
    roots = []
    for key in ("JAVA_HOME","ADD_NEO4J_HOME"):
        location = os.environ.get(key)
        _check(location and Path(location).is_absolute() and Path(location).is_dir(),
               "set "+key+" to the installed runtime directory")
        roots.append(Path(location).resolve())
    java,neo = roots
    lib = neo/"lib"
    _check(any(lib.glob("neo4j-5*.jar")), "ADD_NEO4J_HOME must contain Neo4j 5.x lib")
    extra = os.environ.get("ADD_JPYPE_PATH")
    if extra:
        _check(Path(extra).is_absolute() and (Path(extra)/"jpype/__init__.py").is_file(),
               "ADD_JPYPE_PATH must contain jpype")
        _check(os.name!="nt" or extra.isascii(),
               "Use a Windows path with ASCII characters for the JPype native library")
        sys.path.insert(0,extra)
    try:
        import jpype
    except ImportError as exc:
        raise ValueError("Install JPype1 or set ADD_JPYPE_PATH") from exc
    finally:
        if extra:
            sys.path.remove(extra)
    if not jpype.isJVMStarted():
        jvm = next((java/p for p in ("bin/server/jvm.dll","lib/server/libjvm.so","lib/server/libjvm.dylib")
                    if (java/p).is_file()), None)
        _check(jvm, "JAVA_HOME has no server JVM")
        jpype.startJVM(str(jvm),"-Xms96m","-Xmx768m","-Djava.awt.headless=true",
                       classpath=[str(lib/"*")],convertStrings=True)
        _HOME = roots
    _check(_HOME==roots, "a different JVM is active, use a fresh Python process")
    return jpype.JClass


_WRITE = {
    "snapshots":"UNWIND $rows AS row CREATE (s:SemanticSnapshot) SET s=row",
    "assets":"""MATCH (s:SemanticSnapshot {namespace:$ns}) UNWIND $rows AS row
                CREATE (a:SemanticAsset) SET a=row CREATE (s)-[:CONTAINS]->(a)""",
    "evidence":"""UNWIND $rows AS row MATCH (a:SemanticAsset {namespace:$ns,id:row.asset_id})
                  MERGE (e:SemanticEvidence {namespace:$ns,id:row.id}) SET e=row
                  CREATE (a)-[:EVIDENCED_BY]->(e)""",
    "references":"""UNWIND $rows AS row MATCH (a:SemanticAsset {namespace:$ns,id:row.from_id}),
                    (b:SemanticAsset {namespace:$ns,id:row.to_id}) CREATE (a)-[:DEPENDS_ON]->(b)""",
    "relationships":"""UNWIND $rows AS row MATCH (a:SemanticAsset {namespace:$ns,id:row.from_id}),
                       (b:SemanticAsset {namespace:$ns,id:row.to_id})
                       CREATE (a)-[:SEMANTIC_RELATION {id:row.id,predicate:row.predicate,
                               relation_type:row.relation_type}]->(b)""",
}
_NODES = "MATCH (n {namespace:$ns}) RETURN labels(n) AS labels,properties(n) AS data"
_EDGES = """MATCH (a)-[r]->(b) WHERE a.namespace=$ns OR b.namespace=$ns
            RETURN a.namespace AS ns1,b.namespace AS ns2,labels(a) AS leftLabels,labels(b) AS rightLabels,
                   a.id AS src,b.id AS dst,type(r) AS kind,properties(r) AS props"""
_EXISTS = "MATCH (n {namespace:$ns}) RETURN 1 AS present LIMIT 1"
_CONSTRAINTS = (
    "CREATE CONSTRAINT add_snapshot_key IF NOT EXISTS FOR (n:SemanticSnapshot) REQUIRE n.namespace IS UNIQUE",
    "CREATE CONSTRAINT add_asset_key IF NOT EXISTS FOR (n:SemanticAsset) REQUIRE (n.namespace,n.id) IS UNIQUE",
    "CREATE CONSTRAINT add_evidence_key IF NOT EXISTS FOR (n:SemanticEvidence) REQUIRE (n.namespace,n.id) IS UNIQUE",
)
_FIXED = frozenset((_NODES,_EDGES,_EXISTS,*_CONSTRAINTS,*_WRITE.values()))


def _edges(tables):
    for r in tables["assets"]:
        yield ("SemanticSnapshot",None,"CONTAINS","SemanticAsset",r["id"],"{}")
    for r in tables["references"]:
        yield ("SemanticAsset",r["from_id"],"DEPENDS_ON","SemanticAsset",r["to_id"],"{}")
    for r in tables["relationships"]:
        yield ("SemanticAsset",r["from_id"],"SEMANTIC_RELATION","SemanticAsset",r["to_id"],
               encoded({k:r[k] for k in ("id","predicate","relation_type")}))
    for r in tables["evidence"]:
        yield ("SemanticAsset",r["asset_id"],"EVIDENCED_BY","SemanticEvidence",r["id"],"{}")


class LocalGraph:
    """An explicitly selected, dedicated store. JVM lifetime is process-wide."""
    def __init__(self,path):
        _check(isinstance(path,(str,os.PathLike)) and str(path).strip(), "choose a dedicated graph directory")
        self.path = Path(path).resolve()
        self._service = self._db = None

    def __enter__(self):
        with _LOCK:
            _check(self._service is None,"graph already open")
            marker = self.path/_STORE
            if self.path.exists() and any(self.path.iterdir()):
                _check(marker.is_file() and marker.read_bytes()==_FORMAT.encode(),
                       "select an empty directory or an existing ADD delivery store")
            J = _start()
            self.path.mkdir(parents=True,exist_ok=True)
            if not marker.exists():
                with marker.open("xb") as f:
                    f.write(_FORMAT.encode())
            self._mapper = J("com.fasterxml.jackson.databind.ObjectMapper")()
            self._map = J("java.util.HashMap").class_
            cfg = J("org.neo4j.configuration.GraphDatabaseSettings")
            builder = J("org.neo4j.dbms.api.DatabaseManagementServiceBuilder")(
                J("java.io.File")(str(self.path)).toPath())
            builder.setConfig(cfg.pagecache_memory,J("java.lang.Long")(64*1024*1024))
            builder.setConfig(cfg.allow_file_urls,J("java.lang.Boolean").FALSE)
            for connector in ("BoltConnector","HttpConnector","HttpsConnector"):
                builder.setConfig(J("org.neo4j.configuration.connectors."+connector).enabled,
                                  J("java.lang.Boolean").FALSE)
            self._service = builder.build()
            try:
                self._db = self._service.database("neo4j")
                with closing(self._db.beginTx()) as tx:
                    for statement in _CONSTRAINTS:
                        self._run(tx,statement)
                    tx.commit()
            except BaseException:
                self.close()
                raise
            return self

    def close(self):
        with _LOCK:
            if self._service is not None:
                self._service.shutdown()
                self._service = self._db = None

    def __exit__(self,*args):
        self.close()

    def _run(self,tx,statement,**params):
        _check(statement in _FIXED,"unsupported graph operation")
        args = self._mapper.readValue(encoded(params),self._map)
        with closing(tx.execute(statement,args)) as cursor:
            rows = []
            while cursor.hasNext():
                rows.append(json.loads(self._mapper.writeValueAsString(cursor.next())))
            return rows

    def _check_graph(self,tx,ns,tables):
        nodes = self._run(tx,_NODES,ns=ns)
        _check(nodes,"delivery is not installed")
        expected = {(label,encoded(row)) for k,label in _LABELS.items() for row in tables[k]}
        actual = Counter((tuple(r["labels"]),encoded(r["data"])) for r in nodes)
        _check(actual==Counter(((label,),data) for label,data in expected),"stored delivery nodes differ")
        edges = Counter()
        for r in self._run(tx,_EDGES,ns=ns):
            _check(r["ns1"]==r["ns2"]==ns,"cross-namespace graph edge")
            edges[(r["leftLabels"][0],r["src"],r["kind"],r["rightLabels"][0],r["dst"],
                   encoded(r["props"]))] += 1
        _check(edges==Counter(_edges(tables)),"stored delivery relationships differ")
        items = [json.loads(r["data"]["asset_json"]) for r in nodes if r["labels"]==["SemanticAsset"]]
        snap, = (r["data"] for r in nodes if r["labels"]==["SemanticSnapshot"])
        return dict(manifest=json.loads(snap["manifest_json"]),items=sorted(items,key=lambda a:a["id"]))

    def install(self,graph_bytes):
        """Install once in a single transaction. Never overwrite a damaged namespace."""
        ns,tables = _parse(graph_bytes)
        with _LOCK:
            _check(self._db is not None,"open LocalGraph before installation")
            with closing(self._db.beginTx()) as tx:
                if not self._run(tx,_EXISTS,ns=ns):
                    for k,statement in _WRITE.items():
                        for i in range(0,len(tables[k]),500):
                            self._run(tx,statement,ns=ns,rows=tables[k][i:i+500])
                self._check_graph(tx,ns,tables)
                tx.commit()
        return ns

    def read(self,graph_bytes):
        """Return only the actual graph assets after verifying the entire authorized namespace."""
        ns,tables = _parse(graph_bytes)
        with _LOCK:
            _check(self._db is not None,"open LocalGraph before reading")
            with closing(self._db.beginTx()) as tx:
                return self._check_graph(tx,ns,tables)
