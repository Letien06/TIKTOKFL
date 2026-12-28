"""Build a private bundle without importing the supplied module."""
import sys
import tarfile
from pathlib import Path

if __name__ == "__main__":
    source = Path(sys.argv[1] if len(sys.argv)>1 else "fl.py").resolve(strict=True)
    root = Path(__file__).resolve().parent
    if not source.is_file() or source.name != "fl.py":
        raise SystemExit("Expected fl.py")
    with tarfile.open(root / "nhip.tar.gz", "w:gz") as out:
        for name in ("app.py", "index.html", "install.sh", "worker.py"):
            out.add(root / name, name)
        out.add(source, "fl.py")
    print("Created nhip.tar.gz for private deployment")
