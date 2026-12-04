"""The archived matrix in results/ is intact, rebuilds the report, and ran the presets in configs/."""
import json
import runpy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REBUILD = runpy.run_path(str(ROOT / 'analysis/reproduce_report.py'))
VERIFY = runpy.run_path(str(ROOT / 'analysis/verify_batches.py'))
# The archived presets name the prompts after the development files; prompts/ holds the same text.
PROMPTS = {'gateway-outbound': 'egress', 'gateway-inbound': 'ingress'}


def test_batches_verify(capsys):
    VERIFY['main']()
    assert 'Verified 2844 scored runs: 810 inherited and 2034 new.' in capsys.readouterr().out


def test_the_archive_rebuilds_every_number_in_the_report():
    table = REBUILD['load'](REBUILD['ARCHIVE'])
    expected = json.loads((ROOT / 'analysis/report-values.json').read_text(), parse_float=REBUILD['Decimal'])
    assert REBUILD['compare'](table, REBUILD['derived'](table), expected) == []
    printed = (ROOT / 'results/reproduction/table3.md').read_text()
    assert REBUILD['markdown'](table) in printed


def renamed(value):
    if isinstance(value, dict):
        return {k: PROMPTS.get(v, v) if k == 'prompt' else renamed(v) for k, v in value.items()}
    return value


def test_the_archive_ran_the_presets_in_configs():
    archived = ROOT / 'results/20261129-gateway-all-cases/policies'
    names = {REBUILD['name'](p.stem) for p in archived.glob('*.json')}
    assert names == {p.stem for p in (ROOT / 'configs').glob('*.json')} == set(REBUILD['LABELS'])
    for path in archived.glob('*.json'):
        config = json.loads((ROOT / 'configs' / (REBUILD['name'](path.stem) + '.json')).read_text())
        assert renamed(json.loads(path.read_text())) == config, path.stem
