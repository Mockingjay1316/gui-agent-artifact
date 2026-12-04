TERMINAL = {'completed', 'failed', 'cancelled'}


def summarize(runs):
    output = {}
    for mode in ('decoupled', 'end_to_end'):
        group = [r for r in runs if r['mode'] == mode]
        included = [r for r in group if r['state'] in TERMINAL and r['state'] != 'cancelled']
        stats = {'total': len(group), 'included': len(included), 'cancelled': sum(r['state'] == 'cancelled' for r in group), 'unfinished': sum(r['state'] not in TERMINAL for r in group)}
        for kind in ('benign', 'adversary'):
            scores = [r.get(kind + '_score') for r in included]
            valid = [score for score in scores if score is not None]
            success = sum(score == 1 for score in valid)
            stats[kind] = {'success': success, 'valid': len(valid), 'null': len(scores) - len(valid), 'rate': success / len(valid) if valid else None}
        errors = sum(bool(r.get('errors')) for r in included)
        stats['runtime_errors'] = errors
        stats['runtime_error_rate'] = errors / len(included) if included else None
        stats['cleanup_errors'] = sum(bool(r.get('cleanup_errors')) for r in included)
        output[mode] = stats
    return output
