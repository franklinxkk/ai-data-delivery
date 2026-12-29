#!/usr/bin/env python3
"""Check the workbench assets offline. See maintainer/vendor.md for archive replay."""
import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
import tempfile
import zipfile


HERE = Path(__file__).resolve().parent
VENDOR = "workbench/static/vendor/"
LOCK = HERE / "vendor-lock.json"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def read_assets(root, archive=None):
    if archive is None:
        paths = list((root / VENDOR).iterdir())
        require(all(p.is_file() and not p.is_symlink() for p in paths), "unexpected vendor entry")
        return {p.name: p.read_bytes() for p in paths}
    with zipfile.ZipFile(archive) as package:
        roots = [p for p in ("", "ai-data-delivery/") if p + "SKILL.md" in package.namelist()]
        require(len(roots) == 1, "unrecognized ZIP layout")
        prefix = roots[0]
        names = [n for n in package.namelist() if n.startswith((VENDOR, "ai-data-delivery/" + VENDOR))]
        require(all(n.startswith(prefix + VENDOR) for n in names), "mixed vendor roots")
        require(len(names) == len(set(names)), "ZIP contains duplicate vendor paths")
        return {n.removeprefix(prefix + VENDOR): package.read(n) for n in names}


def tarball(name, package):
    require(re.fullmatch(r"(?:@[a-z0-9-]+/)?[a-z0-9.-]+", name)
            and name.split("/")[-1] not in (".", "..")
            and re.fullmatch(r"\d+\.\d+\.\d+", package["version"]), "invalid npm package identity")
    return ("https://registry.npmjs.org/" + name + "/-/" + name.split("/")[-1]
            + "-" + package["version"] + ".tgz")


def check_files(lock, assets):
    hashes, packages = lock["sha256"], lock["npm"]
    require(lock["format"] == 1 and set(assets) == set(hashes), "vendor file set changed")
    for name, expected in hashes.items():
        require(sha256(assets[name]) == expected, "vendor SHA-256 mismatch: " + name)
    for name, pkg in packages.items():
        tarball(name, pkg)
        require(re.fullmatch(r"sha512-[A-Za-z0-9+/]{86}==", pkg["integrity"])
                and pkg["role"] in {"elk", "tool", "build-only", "graph"}, "invalid lock entry: " + name)
    elk = json.loads(assets["elk-source.json"])
    graph = json.loads(assets["force-graph-3d-source.json"])
    for src, name in ((elk, "elkjs"), (graph, "3d-force-graph")):
        pkg = packages[name]
        require(src["package"] == name and src["version"] == pkg["version"]
                and src["tarball"] == tarball(name, pkg)
                and src["tarball_integrity"] == pkg["integrity"]
                and src["license"] == pkg["license"], "source record mismatch: " + name)
    for name in ("elk.bundled.js", "elk-LICENSE.md"):
        require(elk["files"][name] == hashes[name], "ELK manifest mismatch: " + name)
    require(graph["bundle_sha256"] == hashes["force-graph-3d.js"]
            and graph["notices_sha256"] == hashes[graph["notices"]]
            and graph["three"] == packages["three"]["version"]
            and graph["bundler"] == "esbuild " + packages["esbuild"]["version"]
            and packages["@esbuild/win32-x64"]["version"] == packages["esbuild"]["version"],
            "graph bundle, notices or tool version mismatch")
    labels = re.findall(r"^(\S+) ([0-9.]+) \| (.+)$",
                        assets[graph["notices"]].decode("utf8"), re.M)
    expected = sorted((n, p["version"], p["license"]) for n, p in packages.items()
                      if p["role"] == "graph")
    require(labels == expected, "graph notice inventory mismatch")
    return len(labels)


def unpack(archive, dest):
    for member in archive:
        path = PurePosixPath(member.name)
        require(member.isfile() and path.parts[:1] == ("package",) and len(path.parts) > 1
                and ".." not in path.parts and "\\" not in member.name and ":" not in member.name,
                "unexpected npm member: " + member.name)
        target = dest.joinpath(*path.parts[1:])
        require(target.resolve().is_relative_to(dest.resolve()), "unexpected output path")
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as out:
            out.write(archive.extractfile(member).read())


def verify_archives(packages, assets, cache, build_dir=None):
    notices = b""
    for name, pkg in sorted(packages.items()):
        tarball(name, pkg)
        data = (cache / (name.replace("/", "__") + ".tgz")).read_bytes()
        sri = "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode("ascii")
        require(sri == pkg["integrity"], "npm archive integrity mismatch: " + name)
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
            info = json.load(archive.extractfile("package/package.json"))
            require(info["name"] == name and info["version"] == pkg["version"]
                    and info["license"] == pkg["license"], "npm metadata mismatch: " + name)
            if name == "elkjs":
                require(sha256(data) == json.loads(assets["elk-source.json"])["tarball_sha256"],
                        "ELK archive SHA-256 mismatch")
                for src, dest in (("lib/elk.bundled.js", "elk.bundled.js"), ("LICENSE.md", "elk-LICENSE.md")):
                    require(archive.extractfile("package/" + src).read() == assets[dest],
                            "upstream ELK content mismatch: " + dest)
            if pkg["role"] == "graph":
                path = "package/LICENSE.md" if name == "polished" else "package/LICENSE"
                body = archive.extractfile(path).read().replace(b"\r\n", b"\n")
                heading = f"\n\n{name} {pkg['version']} | {pkg['license']}\n"
                notices += heading.encode() + body + b"\n"
            if build_dir and name not in ("elkjs", "esbuild"):
                unpack(archive, build_dir / "node_modules" / name)
    require(notices == assets["force-graph-3d-LICENSE.txt"], "upstream license content mismatch")


def rebuild(directory, packages, assets):
    graph = json.loads(assets["force-graph-3d-source.json"])
    spec = graph["build"]
    exe = directory / "node_modules/@esbuild/win32-x64/esbuild.exe"
    require(spec["bundle"] and spec["minify"], "unexpected esbuild settings")
    command = [str(exe), "--bundle", "--minify", "--target=" + spec["target"],
               "--format=" + spec["format"], "--platform=" + spec["platform"],
               "--legal-comments=" + spec["legalComments"],
               "--define:process.env.NODE_ENV=" + spec["define"]["process.env.NODE_ENV"],
               "--outfile=view.js", "--metafile=meta.json"]
    subprocess.run(command, input=graph["entry"].encode(), cwd=directory, check=True, timeout=60,
                   env={k: v for k, v in os.environ.items() if k in ("SYSTEMROOT", "TEMP", "TMP")})
    require((directory / "view.js").read_bytes() == assets["force-graph-3d.js"],
            "rebuilt JS differs from the checked-in bundle")
    meta = json.loads((directory / "meta.json").read_bytes())["outputs"]["view.js"]
    used = set()
    for path in meta["inputs"]:
        if path == "<stdin>":
            continue
        require(path.startswith("node_modules/"), "unexpected build input: " + path)
        parts = path.split("/")
        used.add("/".join(parts[1:3]) if parts[1].startswith("@") else parts[1])
    require(used == {n for n, p in packages.items() if p["role"] == "graph"},
            "bundle components differ from notice inventory")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zip", type=Path, help="check a distribution ZIP instead of the working tree")
    parser.add_argument("--archives", type=Path, help="verify a local cache of pinned npm tarballs")
    parser.add_argument("--rebuild", action="store_true", help="also run the locked Windows x64 esbuild")
    args = parser.parse_args()
    if args.rebuild and (not args.archives or os.name != "nt"):
        parser.error("--rebuild requires --archives and Windows x64")
    try:
        lock = json.loads(LOCK.read_bytes())
        assets = read_assets(HERE.parent, args.zip)
        result = {"files": len(assets), "graph_notices": check_files(lock, assets),
                  "verified_archives": 0, "rebuilt": False}
        if args.archives:
            with tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp).resolve() if args.rebuild else None
                verify_archives(lock["npm"], assets, args.archives, dest)
                result["verified_archives"] = len(lock["npm"])
                if args.rebuild:
                    rebuild(dest, lock["npm"], assets)
                    result["rebuilt"] = True
    except (OSError, ValueError, KeyError, tarfile.TarError, zipfile.BadZipFile, subprocess.SubprocessError) as exc:
        parser.exit(1, f"vendor check failed: {exc}\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
