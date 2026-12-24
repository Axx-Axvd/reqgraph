"""Projects of a launch go into a zip outside the repository, its sha256 into the report."""

import hashlib
import zipfile
from pathlib import Path

from reqgraph_evals import archive


def test_a_launch_is_packed_with_its_folder_and_the_report_names_the_archive(
    tmp_path: Path,
) -> None:
    source = tmp_path / "runs" / "results-x"
    (source / "M1" / "dev-01-cooperative-r1").mkdir(parents=True)
    run = source / "M1" / "dev-01-cooperative-r1"
    (run / "reqgraph.yaml").write_text("a: 1\n", encoding="utf-8")
    path, digest = archive.pack(source, tmp_path / "out")
    assert digest == hashlib.sha256(path.read_bytes()).hexdigest()
    with zipfile.ZipFile(path) as zf:
        assert zf.namelist() == ["results-x/M1/dev-01-cooperative-r1/reqgraph.yaml"]

    report = tmp_path / "results-x.md"
    report.write_text("# Отчёт\n", encoding="utf-8")
    archive.note(report, path.name, digest)
    archive.note(report, path.name, digest)  # written again: one line, not two
    text = report.read_text(encoding="utf-8")
    assert text.count("Проекты прогонов:") == 1 and digest in text
