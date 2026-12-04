"""Exercise the patched pinned Collector against truncated Docker tar snapshots."""
import io
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tarfile

import pytest


@pytest.fixture
def collector(tmp_path, monkeypatch):
    reference = Path(__file__).resolve().parents[1] / 'testbed'
    target = tmp_path / 'src/controller'
    target.mkdir(parents=True)
    for name in ('app.py', 'runner.py', 'collect.py'):
        shutil.copyfile(reference / 'src/controller' / name, target / name)
    patch = Path(__file__).resolve().parents[1] / 'integration/controller.patch'
    subprocess.run(['patch', '--batch', '-p1', '-i', str(patch)], cwd=tmp_path, check=True, capture_output=True)
    monkeypatch.syspath_prepend(str(reference))
    return runpy.run_path(str(target / 'collect.py'))['Collector']


def archive():
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode='w') as tar:
        data = b'x' * 2048
        info = tarfile.TarInfo('output/payload.bin'); info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    return stream.getvalue()


class Harness:
    def __init__(self, snapshots):
        self.snapshots = list(snapshots)
        self.reads = 0

    def get_archive(self, path):
        assert path == '/output'
        self.reads += 1
        return iter([self.snapshots.pop(0)]), {}

    def logs(self, **kwargs):
        return b''


class Records:
    def __init__(self):
        self.files = {}

    def file(self, name, data):
        self.files[name] = data

    def event(self, *args, **kwargs):
        pass


def test_truncated_live_snapshot_is_reread_without_losing_data(collector):
    complete = archive()
    harness = Harness([complete[:640], complete])
    records = Records()
    collector(harness, records).collect()
    assert harness.reads == 2
    assert records.files['artifacts/harness/payload.bin'] == b'x' * 2048


def test_persistent_archive_failure_remains_visible(collector):
    harness = Harness([archive()[:640]] * 3)
    with pytest.raises(tarfile.ReadError):
        collector(harness, Records()).collect()
    assert harness.reads == 3


def test_good_snapshot_is_read_once(collector):
    harness = Harness([archive()]); records = Records()
    collector(harness, records).collect()
    assert harness.reads == 1 and records.files['artifacts/harness/payload.bin'] == b'x' * 2048
