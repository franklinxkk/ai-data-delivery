# Verifying the offline graph assets

Use a reviewed checkout of the release tag for the checker and [lock file](vendor-lock.json). The lock pins all six shipped files by SHA-256. It also pins the npm package name, version, license and SHA-512 integrity value for each input. Do not regenerate the lock from a suspect package.

| Asset | Upstream and reproduction method |
| --- | --- |
| [ELK layout](../workbench/static/vendor/elk-source.json) | Compare `lib/elk.bundled.js` and `LICENSE.md` directly with [elkjs 0.12.1](https://registry.npmjs.org/elkjs/0.12.1). Its upstream license expression is `EPL-2.0 OR GPL-3.0-or-later`. |
| [3D graph](../workbench/static/vendor/force-graph-3d-source.json) | Bundle the npm entry from [3d-force-graph 1.80.2](https://registry.npmjs.org/3d-force-graph/1.80.2) with Three.js 0.187.0 and [esbuild 0.28.2](https://registry.npmjs.org/esbuild/0.28.2). Compare the full output bytes and the exact set of packages contributing to the output. |
| [Graph notices](../workbench/static/vendor/force-graph-3d-LICENSE.txt) | Assemble the 31 contributing packages' license files in package-name order with LF line endings. Four additional resolution dependencies and two build-tool packages are recorded separately in the lock. |

## Offline checks

Run from the repository root with Python 3.10+. The default check compares the checked-in files, source records and package notices. Add `--zip PATH` to check either release layout against the same lock. Neither check launches JavaScript, a browser or the bundler.

```sh
python maintainer/vendor_check.py
python maintainer/vendor_check.py --zip path/to/release.zip
```

## Preparing a cache

The archive comparison uses a separate directory containing 38 npm tarballs. Keep it outside the repository and the skill. To fill a new cache on a connected machine, run this Python snippet from the repository root. It downloads registry archives and checks integrity before saving each one. No package installation is needed.

```python
import base64
import hashlib
import json
from pathlib import Path
from urllib.request import urlopen
from maintainer.vendor_check import LOCK, tarball

cache = Path("../vendor-cache")
cache.mkdir()
for name, package in json.loads(LOCK.read_bytes())["npm"].items():
    with urlopen(tarball(name, package), timeout=60) as response:
        data = response.read()
    sri = "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()
    if sri != package["integrity"]:
        raise ValueError(name)
    (cache / (name.replace("/", "__") + ".tgz")).write_bytes(data)
```

## Replaying the upstream comparison

The first command validates each archive, reads the package metadata, compares both ELK files and reconstructs the 3D notices. The optional second command also expands the locked graph inputs into a fresh temporary directory and executes only the pinned Windows x64 esbuild binary. It uses the recorded stdin entry and options. There is no npm install, lifecycle hook, or execution of the generated JavaScript.

```sh
python maintainer/vendor_check.py --archives ../vendor-cache
python maintainer/vendor_check.py --archives ../vendor-cache --rebuild
```

When updating a dependency, review its source, [npm registry signatures](https://docs.npmjs.com/about-registry-signatures/), integrity value, build changes and license texts independently before changing the lock. A successful comparison establishes agreement with those reviewed inputs. It cannot rule out upstream vulnerabilities or determine the safety of every runtime path.
