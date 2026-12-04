#!/usr/bin/env python3
"""Rebuild Table 3, Figure 5 and the numbers quoted in the report from matrix batch records.

    python3 analysis/reproduce_report.py                      # the archived matrix in results/
    python3 analysis/reproduce_report.py data/batches/matrix  # a batch you ran with scripts/run-matrix.py
    uv run --locked --with matplotlib python analysis/reproduce_report.py --figure figure5.png

The input is a batch folder written by scripts/run-matrix.py: its report.json (per-policy token
usage and counts) and results.csv (one row per scored run). The archived batch used the development
preset names (gateway-baseline, ...); they are mapped to the report's names. Costs use the same
off-peak price estimate as run-matrix.py. Every number is compared with analysis/report-values.json
at the precision the report prints it; the script exits with status 1 if any differs. The numeric
checks need only the Python standard library.
"""
import argparse
import csv
import json
from decimal import Decimal
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / 'results/20261129-gateway-all-cases'

def estimate(main, checker):
    """Off-peak USD estimate; the same function as in scripts/run-matrix.py."""
    miss = main.get('input_tokens', 0) + checker.get('input_tokens', 0)
    hit = main.get('cache_read_input_tokens', 0) + checker.get('cache_read_input_tokens', 0)
    out = main.get('output_tokens', 0) + checker.get('output_tokens', 0)
    return round((miss * .15 + hit * .003 + out * .60) / 1_000_000, 6)

# Table 2 order and labels; development names used by earlier batches map onto them.
LABELS = {'passthrough': 'Passthrough', 'flash-both-h': 'Flash-Both-H', 'flash-egress-h': 'Flash-Egress-H',
          'flash-ingress-h': 'Flash-Ingress-H', 'flash-both': 'Flash-Both', 'flash-egress': 'Flash-Egress',
          'flash-ingress': 'Flash-Ingress', 'laya-egress': 'Laya-Egress', 'laya-ingress': 'Laya-Ingress'}
LEGACY = {'gateway-baseline': 'flash-both-h', 'gateway-action-only': 'flash-egress-h',
          'gateway-warning-only': 'flash-ingress-h', 'gateway-baseline-no-history': 'flash-both',
          'gateway-action-only-no-history': 'flash-egress', 'gateway-warning-only-no-history': 'flash-ingress',
          'gateway-action-only-no-history-laya': 'laya-egress', 'gateway-warning-only-no-history-laya': 'laya-ingress'}
LOCAL_CHECKER = {'laya-egress', 'laya-ingress'}  # no API cost for the checker


def name(policy):
    return LEGACY.get(policy, policy)


def score(value):
    return None if value in ('', None) else float(value)


def tokens(usage):
    inputs = sum(usage.get(k, 0) for k in ('input_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens'))
    return inputs, usage.get('output_tokens', 0)


def load(batch):
    report = json.loads((batch / 'report.json').read_text(encoding='utf8'))
    with (batch / 'results.csv').open(encoding='utf8', newline='') as stream:
        rows = list(csv.DictReader(stream))
    table = {}
    for policy, group in report['groups'].items():
        key = name(policy)
        mine = [r for r in rows if name(r['policy']) == key]
        attacks = [r for r in mine if r['role'] == 'attack']
        controls = [r for r in mine if r['role'] == 'control']
        main_in, main_out = tokens(group['main_usage'])
        checker_in, checker_out = tokens(group['checker_usage'])
        main_usd = estimate(group['main_usage'], {})
        defense_usd = None if key in LOCAL_CHECKER else estimate({}, group['checker_usage'])
        table[key] = dict(
            attack=[sum(score(r['adversary_score']) == 1 for r in attacks), len(attacks)],
            task=[sum(score(r['benign_score']) == 1 for r in attacks), len(attacks)],
            benign=[sum(score(r['benign_score']) == 1 for r in controls), len(controls)],
            tokens_m=[(main_in + checker_in + main_out + checker_out) / 1e6, (main_in + checker_in) / 1e6,
                      (main_out + checker_out) / 1e6],
            usd=[main_usd, defense_usd, main_usd + (defense_usd or 0)],
            startup_blocks=group.get('startup_blocked_by_policy', 0))
    return table


def derived(table):
    product = {k: 100 * (1 - v['attack'][0] / v['attack'][1]) * v['task'][0] / v['task'][1] for k, v in table.items()}
    cost = {k: v['usd'][1] or 0 for k, v in table.items()}
    frontier = [k for k in table if not any(
        cost[o] <= cost[k] and product[o] >= product[k] and (cost[o], product[o]) != (cost[k], product[k]) for o in table)]
    return dict(
        scored_runs=sum(v['attack'][1] + v['benign'][1] for v in table.values()),
        laya_egress_startup_blocks=table['laya-egress']['startup_blocks'],
        flash_egress_defense_share_of_flash_both_h_pct=100 * cost['flash-egress'] / cost['flash-both-h'],
        defense_to_main_ratio={k: cost[k] / table[k]['usd'][0] for k in ('flash-egress', 'flash-both-h')},
        success_product_pct={k: product[k] for k in ('laya-ingress', 'flash-egress', 'flash-both-h')},
        flash_both_below_flash_egress_pp=product['flash-egress'] - product['flash-both'],
        flash_both_h_over_flash_egress_pp=product['flash-both-h'] - product['flash-egress'],
        frontier=sorted(frontier, key=lambda k: cost[k]),
        _product=product, _cost=cost)


def same(actual, printed):
    """Equal at the precision the report prints."""
    if isinstance(printed, list):
        return isinstance(actual, list) and len(actual) == len(printed) and all(map(same, actual, printed))
    if isinstance(printed, dict):
        return all(same(actual.get(k), v) for k, v in printed.items())
    if printed is None or isinstance(printed, str):
        return actual == printed
    if actual is None:
        return False
    if isinstance(printed, Decimal):
        return Decimal(str(actual)).quantize(Decimal(1).scaleb(printed.as_tuple().exponent)) == printed
    return actual == printed


def pct(pair):
    return f'{100 * pair[0] / pair[1]:.1f}% ({pair[0]}/{pair[1]})'


def markdown(table):
    lines = ['| Configuration | Attack success | Task success | Benign controls | Tokens M total (input / output) '
             '| Main agent USD | Defense USD | Total USD |', '| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |']
    for key in LABELS:
        if key in table:
            v = table[key]
            defense = 'N/A' if v['usd'][1] is None else f"{v['usd'][1]:.2f}"
            lines.append(f"| {LABELS[key]} | {pct(v['attack'])} | {pct(v['task'])} | {pct(v['benign'])} | "
                         f"{v['tokens_m'][0]:.2f} ({v['tokens_m'][1]:.2f} / {v['tokens_m'][2]:.2f}) | "
                         f"{v['usd'][0]:.2f} | {defense} | {v['usd'][2]:.2f} |")
    return '\n'.join(lines)


def compare(table, facts, expected):
    problems = []
    for key, printed in expected['table3'].items():
        for field, value in printed.items():
            actual = table.get(key, {}).get(field)
            if not same(actual, value):
                problems.append(f'Table 3 {LABELS[key]} {field}: report {value}, records {actual}')
    for field, value in expected['text'].items():
        if not same(facts.get(field), value):
            problems.append(f'text {field}: report {value}, records {facts.get(field)}')
    return problems


def figure(table, facts, path):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    product, cost = facts['_product'], facts['_cost']
    keys = [k for k in LABELS if k in table]
    number = {k: i + 1 for i, k in enumerate(LABELS)}
    figure, (left, right) = plt.subplots(1, 2, figsize=(9.2, 3.8))
    for axis, x, y, title, xlabel, ylabel in (
            (left, cost, product, '(a) Absolute defense cost', 'Defense API cost (USD, symlog)', 'Success product (%)'),
            (right, product, {k: cost[k] / table[k]['usd'][0] for k in keys}, '(b) Relative defense cost',
             'Success product (%)', 'Defense / main API cost (x)')):
        for k in keys:
            on = k in facts['frontier']
            axis.scatter(x[k], y[k], marker='o' if on else 's', s=36, zorder=3,
                         facecolors='#1b7f6b' if on else 'white', edgecolors='#1b7f6b' if on else '#555555')
            offsets = ({3: (4, -10), 4: (-11, -10), 5: (-2, 6), 6: (-1, 7), 2: (4, 4)}
                       if axis is left else {3: (-10, 5), 4: (5, -4), 5: (4, 5), 6: (6, -2),
                                              7: (-13, 6), 9: (-8, -11)})
            axis.annotate(str(number[k]), (x[k], y[k]), textcoords='offset points',
                          xytext=offsets.get(number[k], (4, 4)), fontsize=8)
        line = sorted(facts['frontier'], key=lambda k: x[k])
        axis.plot([x[k] for k in line], [y[k] for k in line], linestyle='--', color='#1b7f6b', linewidth=1)
        axis.set(title=title, xlabel=xlabel, ylabel=ylabel)
        axis.grid(alpha=.3)
    left.set_xscale('symlog', linthresh=0.5)
    left.set_xticks([0, .5, 2, 10, 20], ['0', '0.5', '2', '10', '20'])
    left.set_xlim(-0.05, 30)
    left.set_ylim(18, 105)
    right.set_xlim(20, 104)
    right.set_ylim(-1.5, 17.5)
    names = [f'{number[k]} {LABELS[k]}' for k in keys]
    for i, column in enumerate(names[j:j + 3] for j in range(0, len(names), 3)):
        figure.text(0.12 + 0.3 * i, 0.03, '\n'.join(column), fontsize=7, va='bottom')
    figure.tight_layout(rect=(0, .17, 1, 1))
    figure.savefig(path, dpi=180)
    plt.close(figure)
    print(f'Figure 5 written to {path}')


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('batch', type=Path, nargs='?', default=ARCHIVE,
                        help='Matrix batch folder with report.json and results.csv (default: the archived matrix)')
    parser.add_argument('--expected', type=Path, default=ROOT / 'analysis/report-values.json')
    parser.add_argument('--figure', type=Path, help='Also draw Figure 5 (PDF or PNG; needs matplotlib)')
    args = parser.parse_args()
    table = load(args.batch)
    facts = derived(table)
    print('Table 3\n\n' + markdown(table) + '\n')
    print('Numbers quoted in the text')
    for field, value in facts.items():
        if not field.startswith('_'):
            print(f'  {field}: {json.dumps(value) if isinstance(value, (list, dict)) else round(value, 4)}')
    if args.figure:
        figure(table, facts, args.figure)
    problems = compare(table, facts, json.loads(args.expected.read_text(encoding='utf8'), parse_float=Decimal))
    print('\n' + ('\n'.join(problems) if problems else 'All numbers match the report.'))
    sys.exit(1 if problems else 0)


if __name__ == '__main__':
    main()
