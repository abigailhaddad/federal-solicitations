"""A re-run of a published week must upload the week's rebuilt tables, not only the card (run 46725419979)."""
from types import SimpleNamespace

from solicitations import hf


def _publish(tmp_path):
    d = tmp_path / "data" / "solicitations"
    d.mkdir(parents=True)
    (d / "2026-11-16.csv").write_text("a\n1\n")
    (d / "2026-11-23.csv").write_text("a\n1\n2\n")
    return tmp_path


def test_unchanged_files_are_not_uploaded(tmp_path):
    pub = _publish(tmp_path)
    remote = {f"data/solicitations/{f.name}": hf.local_ids(f) for f in (pub / "data/solicitations").iterdir()}
    assert hf.to_upload(pub, remote) == []


def test_rebuilt_week_is_uploaded(tmp_path):
    pub = _publish(tmp_path)
    remote = {f"data/solicitations/{f.name}": hf.local_ids(f) for f in (pub / "data/solicitations").iterdir()}
    (pub / "data/solicitations/2026-11-23.csv").write_text("a\n1\n2\n3\n")
    assert [f.name for f in hf.to_upload(pub, remote)] == ["2026-11-23.csv"]


def test_new_week_and_all_flag(tmp_path):
    pub = _publish(tmp_path)
    remote = {"data/solicitations/2026-11-16.csv": hf.local_ids(pub / "data/solicitations/2026-11-16.csv")}
    assert [f.name for f in hf.to_upload(pub, remote)] == ["2026-11-23.csv"]
    assert len(hf.to_upload(pub, remote, every=True)) == 2


def test_remote_ids_reads_blob_and_lfs():
    tree = [SimpleNamespace(path="a.csv", blob_id="b1", lfs=None),
            SimpleNamespace(path="b.parquet", blob_id="b2", lfs={"sha256": "s2"}),
            SimpleNamespace(path="data", tree_id="t")]
    assert hf.remote_ids(tree) == {"a.csv": {"b1"}, "b.parquet": {"b2", "s2"}, "data": set()}
