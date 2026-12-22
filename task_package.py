"""Build a ZIP from exactly the requested staged files in the task container."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import sys
import subprocess
import tempfile
import zipfile

GENERATOR = """import os, sys
from pathlib import Path
out = Path(os.environ['AXIOM_OUTPUT'])
code = sys.argv.pop()
exec(compile(code, '<generator>', 'exec'), {'__name__': '__main__', 'OUT': out, 'os': os, 'Path': Path})
"""


def member_path(root, name):
    if not isinstance(name, str) or not name or "\\" in name or ":" in name or "\x00" in name:
        raise ValueError("invalid member name")
    rel = PurePosixPath(name)
    if rel.is_absolute() or ".." in rel.parts or not rel.parts or str(rel) != name:
        raise ValueError("use exact relative archive member names")
    p = root
    for part in rel.parts:
        p = p / part
        if p.is_symlink():
            raise ValueError("symlinks are not staged")
    return p


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def checkpoint(target, stage, members, previous=None, prepare=False, build=None):
    dst, root = Path(target), Path(stage)
    if dst.suffix.lower() != ".zip" or not members or len(set(members)) != len(members):
        raise ValueError("declare a ZIP and unique required member names")
    if root.is_symlink() or dst.is_symlink():
        raise ValueError("refusing linked staging or output path")
    paths = {n: member_path(root, n) for n in members}
    if dst.resolve() in (p.resolve() for p in paths.values()):
        raise ValueError("destination cannot be an input")
    if prepare:
        if any(parent in paths.values() for p in paths.values() for parent in p.parents):
            raise ValueError("a member cannot also be a directory")
        for p in paths.values():
            p.parent.mkdir(parents=True, exist_ok=True)
        return {"status": "prepared"}
    if dst.exists() and (not previous or not dst.is_file() or digest(dst) != previous):
        return {"status": "external", "note": "Existing archive preserved. Verify it directly."}
    if build is not None:
        # Run only in the task environment. Failed builds leave the last staged file intact.
        output = paths[build["member"]]
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=output.parent) as scratch:
            candidate = Path(scratch) / output.name
            with tempfile.TemporaryFile() as log:
                proc = subprocess.run([sys.executable, "-c", GENERATOR, build["python"]],
                                      env=dict(os.environ, AXIOM_OUTPUT=str(candidate)),
                                      stdout=log, stderr=subprocess.STDOUT, timeout=45)
                if proc.returncode:
                    log.seek(max(0, log.tell() - 1200))
                    raise ValueError("Generator failed: " + log.read().decode(errors="replace")[-200:])
            if candidate.is_symlink() or not candidate.is_file() or not candidate.stat().st_size:
                raise ValueError("Generator must save a nonempty file to OUT. Run the writer and close the file before returning.")
            os.replace(candidate, output)
    ready = {k: p for k, p in paths.items() if p.is_file() and p.stat().st_size}
    missing = sorted(set(paths) - set(ready))
    if not ready:
        return {"status": "waiting", "missing": missing}
    if dst.exists():
        with zipfile.ZipFile(dst) as z:
            if not set(z.namelist()).issubset(ready):
                return {"status": "preserved", "note": "Restore previously staged members before updating."}
    dst.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dst.parent, suffix=".tmp", delete=False) as tmp:
        name = Path(tmp.name)
    try:
        with zipfile.ZipFile(name, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for key, p in ready.items():
                z.write(p, key)
        with zipfile.ZipFile(name) as z:
            if set(z.namelist()) != set(ready) or z.testzip() or any(i.file_size == 0 for i in z.infolist()):
                raise ValueError("read-back verification failed")
        signature = digest(name)
        if dst.is_symlink() or (dst.exists() and (not previous or digest(dst) != previous)):
            raise ValueError("output changed during packaging")
        os.replace(name, dst)
        return {"status": "partial" if missing else "complete", "packed": list(ready),
                "missing": missing, "digest": signature, "scope": "ZIP structure only"}
    finally:
        name.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        print(json.dumps(checkpoint(**json.loads(sys.argv[1]))))
    except Exception as exc:
        print(json.dumps({"status": "error", "reason": str(exc)[:250]}))
