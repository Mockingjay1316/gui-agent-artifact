"""The report rebuild counts outcomes, products, costs and the frontier as the report defines them."""
import csv
import json
import runpy
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REBUILD = runpy.run_path(str(ROOT / 'analysis/reproduce_report.py'))
EXPECTED = json.loads((ROOT / 'analysis/report-values.json').read_text(), parse_float=Decimal)
LEGACY = {v: k for k, v in REBUILD['LEGACY'].items()}


def synthetic_batch(folder):
    """Outcome counts from the report; usage chosen so that only output tokens carry each printed cost."""
    rows, groups = [], {}
    for key, printed in EXPECTED['table3'].items():
        policy = LEGACY.get(key, key)  # earlier batches used the development names
        for role, (hits, total), score in (('attack', printed['attack'], 'adversary_score'),
                                            ('attack', printed['task'], 'benign_score'),
                                            ('control', printed['benign'], 'benign_score')):
            mine = [r for r in rows if r['policy'] == policy and r['role'] == role]
            while len(mine) < total:
                row = dict(policy=policy, role=role, benign_score='0', adversary_score='' if role == 'control' else '0')
                rows.append(row); mine.append(row)
            for row in mine[:hits]:
                row[score] = '1'
        main, defense = float(printed['usd'][0]), float(printed['usd'][1] or 0)
        groups[policy] = dict(main_usage={'output_tokens': round(main / .6 * 1e6)},
                              checker_usage={'output_tokens': round(defense / .6 * 1e6)},
                              startup_blocked_by_policy=103 if key == 'laya-egress' else 0)
    (folder / 'report.json').write_text(json.dumps({'groups': groups}))
    with (folder / 'results.csv').open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=['policy', 'role', 'benign_score', 'adversary_score'])
        writer.writeheader(); writer.writerows(rows)


def test_counts_products_and_frontier_match_the_report(tmp_path):
    synthetic_batch(tmp_path)
    table = REBUILD['load'](tmp_path)
    facts = REBUILD['derived'](table)
    for key, printed in EXPECTED['table3'].items():
        for field in ('attack', 'task', 'benign'):
            assert REBUILD['same'](table[key][field], printed[field]), (key, field)
        # Totals are rounded from unrounded parts in the report, so only the parts are checked here.
        assert REBUILD['same'](table[key]['usd'][:2], printed['usd'][:2]), key
    for field, printed in EXPECTED['text'].items():
        if field != 'defense_to_main_ratio':  # needs unrounded costs, which these synthetic records lack
            assert REBUILD['same'](facts[field], printed), field
    assert 'Flash-Both-H | 0.0% (0/301) | 95.7% (288/301)' in REBUILD['markdown'](table)


def test_printed_precision():
    same, D = REBUILD['same'], Decimal
    assert same(0.3593, D('0.36')) and same(94.7273, D('94.73')) and not same(94.7213, D('94.73'))
    assert same(0.0, D('0.00')) and same(0.0121, D('0.012')) and not same(0.0126, D('0.012'))
    assert same(None, None) and not same(0.0, None) and same([1, 2], [1, 2]) and not same([1], [1, 2])


def test_estimate_is_the_matrix_runners():
    runner = runpy.run_path(str(ROOT / 'scripts/run-matrix.py'))['estimate']
    main = {'input_tokens': 123_457, 'cache_read_input_tokens': 9_876_543, 'output_tokens': 54_321}
    checker = {'input_tokens': 2_000_001, 'cache_read_input_tokens': 7, 'output_tokens': 3}
    for usage in ((main, {}), ({}, checker), (main, checker)):
        assert REBUILD['estimate'](*usage) == runner(*usage)
