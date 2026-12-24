"""Projects of a matrix's runs kept outside the repository (author's decision 24.12).

`evals/runs` is not in git, and a cloud session's container is temporary: the projects of earlier
matrices were lost, so T-613 and T-608 needed new runs. After each launch the folder goes into a zip
next to the project's shared files, and the zip's sha256 into the launch's report."""

import hashlib
import zipfile
from pathlib import Path


def pack(source: Path, target: Path) -> tuple[Path, str]:
    """source/** → target/<source name>.zip, files in sorted order; returns the path and sha256."""
    target.mkdir(parents=True, exist_ok=True)
    path = target / f"{source.name}.zip"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file in sorted(p for p in source.rglob("*") if p.is_file()):
            zf.write(file, file.relative_to(source.parent).as_posix())
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


def note(report: Path, archive: str, digest: str) -> None:
    """One line under the report: which archive holds its projects (replaced if written before)."""
    marker = "Проекты прогонов: "
    lines = [
        ln for ln in report.read_text(encoding="utf-8").splitlines() if not ln.startswith(marker)
    ]
    lines += ["", f"{marker}`{archive}`, sha256 `{digest}`"]
    report.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
