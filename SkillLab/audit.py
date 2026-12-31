"""Recompute metrics from local rows only. This does not rerun the model or the tools."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def data(rel):
    return json.loads((ROOT / rel).read_text(encoding='utf8'))


def check(got, expected, name):
    if got != expected:
        raise ValueError(f'{name}: recomputed {got!r}, report says {expected!r}')


def skill():
    pairs = data('results/test.json')
    summary = data('results/summary.json')
    check(len({row['id'] for row in pairs}), len(pairs), 'unique IDs')
    check(len(pairs), summary['test'], 'test size')
    for strategy in ['seed', 'evolved']:
        scores = [row[strategy]['answer'] == row['expected'] for row in pairs]
        measured = {'ok': sum(scores), 'calls': sum(row[strategy]['calls'] for row in pairs),
                    'tokens': sum(row[strategy]['tokens'] for row in pairs)}
        for key, value in measured.items():
            check(value, summary[strategy][key], strategy + ' ' + key)
        print(f"{strategy}: {sum(scores)}/{len(scores)} exact, {measured['calls']} calls, {measured['tokens']} tokens")
    before, after = summary['ablation']['compact'], summary['evolved']
    print(f"Compression (summary comparison only): {before['tokens']} -> {after['tokens']} tokens, "
          f"{100 * (1-after['tokens']/before['tokens']):.1f}% reduction")


def traceback_cases():
    rows = data('results/evidence-cases.json')
    summary = data('results/evidence.json')
    positives = [r for r in rows if r['expected']]
    negatives = [r for r in rows if not r['expected']]
    check(len(positives), summary['n'], 'exceptions')
    check(len(negatives), summary['negative'], 'negative cases')
    for name in ('fixed', 'archive'):
        hits = sum(all((r[name]['prediction'] or {}).get(k) == v for k, v in r['expected'].items())
                   for r in positives)
        calls = sum(r[name]['calls'] for r in positives)
        refused = sum(r[name]['status'] == 'insufficient' for r in negatives)
        check([hits, calls, refused], [summary[name][k] for k in ('correct','calls','refused')], name)
        print(f'{name}: {hits}/{len(positives)} traceback matches, {calls} calls, {refused}/{len(negatives)} negatives refused')


def routing():
    rows = [r for r in data('lora/robust_predictions.json') if r['arm'] == 'numbered']
    summary = data('lora/robust_metrics.json')['by_arm']['numbered']
    labels = sorted({row['gold'] for row in rows})
    check(labels, ['lookup_symbol', 'read_lines', 'search_log'], 'tools')
    for method in ['lora', 'hybrid']:
        hits = sum(r['gold'] == r[method] for r in rows)
        scores = []
        for tool in labels:
            tp = sum(r[method] == r['gold'] == tool for r in rows)
            count = sum((r['gold'] == tool) + (r[method] == tool) for r in rows)
            scores.append(2 * tp / count)
        f1 = round(sum(scores)/len(scores), 4)
        check([len(rows), hits, f1], [summary[method][k] for k in ('n','correct','macro_f1')], method)
        print(f'{method}: {hits}/{len(rows)} tools correct, macro-F1 {f1:.4f}')
    audit = data('lora/hybrid_audit.json')
    check([(r['request'],r['tool']) for r in audit['decisions']],
          [(r['request'],r['hybrid']) for r in rows], 'routing decisions')
    used = sum(d['via'] == 'lora' for d in audit['decisions'])
    check(used, audit['summary']['model_requests'], 'actual model requests')
    check(used, summary['hybrid_model_calls'], 'ambiguous requests')
    print(f'Model used for {used}/{len(rows)} requests in the hybrid run.')


if __name__ == '__main__':
    skill()
    traceback_cases()
    routing()
    print('OK. Local report consistency only.')
