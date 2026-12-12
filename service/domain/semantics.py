"""Search effective industrial tenancy postings and reconcile source amendments."""
from collections import defaultdict
import unicodedata

INVARIANT = 'covenant_amendment_watermark_is_contiguous_and_unique'
USES = ('assembly', 'packaging', 'testing', 'storage', 'dispatch', 'finishing')


def scope(data):
    return data['scope']


def subject(value):
    from .intake import text
    return ' '.join(unicodedata.normalize('NFKC', text(value, 'covenant reference', 55)).casefold().split())


def clean(row):
    from .intake import calendar, identifier, integer, text
    use = row.get('use')
    status = row.get('status')
    if use not in USES or status not in ('allow', 'require-permit', 'deny', 'withdrawn'):
        raise ValueError('invalid tenancy use or decision')
    sequence = integer(row.get('amendment'), 'amendment', 1, 10000)
    predecessor = integer(row.get('predecessor', 0), 'predecessor', 0, 9999)
    effective = calendar(row.get('effective'), 'effective')
    until = calendar(row.get('until'), 'until') if row.get('until') is not None else None
    if predecessor >= sequence or (until is not None and until <= effective):
        raise ValueError('amendment predecessor or end date is out of order')
    return {'scope': identifier(row.get('scope'), 'industrial estate'), 'lease': subject(row.get('lease')),
            'use': use, 'status': status, 'amendment': sequence, 'predecessor': predecessor,
            'effective': effective.isoformat(), 'until': until.isoformat() if until else None,
            'bulletin': text(row.get('bulletin'), 'bulletin')}


def query(data):
    from .intake import calendar, identifier, integer
    use = data.get('use')
    if use not in USES:
        raise ValueError('invalid tenancy use')
    cap = integer(data.get('watermark', 10000), 'watermark', 1, 10000)
    return {'scope': identifier(data.get('scope'), 'industrial estate'), 'lease': subject(data.get('lease')),
            'day': calendar(data.get('day'), 'day').isoformat(), 'watermark': cap, 'use': use}


def timeline(rows):
    grouped = defaultdict(list)
    for item in rows:
        grouped[item['amendment']].append(item)
    return dict(sorted(grouped.items()))


def meaning(row):
    return tuple(row[key] for key in ('status', 'predecessor', 'effective', 'until'))


def check_chain(grouped):
    gaps = []
    valid = set()
    for step, entries in grouped.items():
        forms = {meaning(row) for row in entries}
        if len(forms) > 1:
            gaps.append((step, 'duplicate_amendment_conflict', entries))
            continue
        row = entries[0]
        if row['predecessor'] != step - 1 or (step > 1 and step - 1 not in valid):
            gaps.append((step, 'missing_predecessor_at_watermark', entries))
        elif step > 1 and row['effective'] < grouped[step - 1][0]['effective']:
            gaps.append((step, 'effective_date_moves_backwards', entries))
        else:
            valid.add(step)
    return gaps, valid


def search(rows, conditions):
    subset = [row for row in rows if row['lease'] == conditions['lease'] and row['use'] == conditions['use']
              and row['amendment'] <= conditions['watermark'] and row['effective'] <= conditions['day']]
    grouped = timeline(subset)
    gaps, valid = check_chain(grouped)
    chosen = grouped[max(valid)] if valid else []
    active = [row for row in chosen if row['until'] is None or conditions['day'] < row['until']]
    rejected = [step for step, _, _ in gaps]
    duplicates = {ordinal: len(entries) for ordinal, entries in grouped.items() if len(entries) > 1}
    if gaps:
        result = 'amendment_chain_unresolved'
    elif not active:
        result = 'covenant_not_published_for_day'
    else:
        result = f'covenant_{active[0]["status"]}'
    matches = []
    if active:
        first = active[0]
        matches = [dict(first, equivalent_sources=[entry['bulletin'] for entry in active])]
    return {'outcome': result, 'matches': matches, 'amendment_watermark': max(valid, default=0),
            'blocked_amendments': rejected,
            'duplicate_deliveries_by_amendment': {str(key): value for key, value in duplicates.items()}}


def diagnose(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[(row['lease'], row['use'])].append(row)
    findings = []
    for (lease, use), entries in sorted(groups.items()):
        gaps, valid = check_chain(timeline(entries))
        for step, reason, affected in gaps:
            findings.append({'location': f'{lease}/{use}/{step}', 'lease': lease, 'use': use, 'amendment': step,
                             'contiguous_watermark': max(valid, default=0), 'sources': sorted({row['bulletin'] for row in affected}),
                             'ids': [row['id'] for row in affected], 'suspected_cause': reason})
    return sum(len(timeline(items)) for items in groups.values()), findings


def amendment_ledger(db, data):
    from .projection import generation, view
    criteria = query(data)
    number = generation(db, data.get('generation'))
    rows = [row for row in view(db, number, criteria['scope']) if row['lease'] == criteria['lease'] and row['use'] == criteria['use']]
    grouped = timeline(rows)
    gaps, valid = check_chain(grouped)
    return {'generation': number, 'lease': criteria['lease'], 'contiguous_watermark': max(valid, default=0),
            'withheld': [{'amendment': step, 'reason': cause, 'copy_count': len(nodes)} for step, cause, nodes in gaps]}


def effective_schedule(db, data):
    from .projection import generation, view
    criteria = query(data)
    version = generation(db, data.get('generation'))
    related = [row for row in view(db, version, criteria['scope']) if (row['lease'], row['use']) == (criteria['lease'], criteria['use'])]
    markers = {row['effective'] for row in related}
    markers.update(row['until'] for row in related if row['until'] is not None)
    dates = sorted(markers)
    if len(dates) > 120:
        raise ValueError('covenant schedule exceeds 120 change boundaries')
    windows = []
    for index, date in enumerate(dates):
        state = search(related, dict(criteria, day=date))
        entry = {'from': date, 'until': dates[index + 1] if index + 1 < len(dates) else None,
                 'outcome': state['outcome'], 'watermark': state['amendment_watermark']}
        former = windows[-1] if windows else None
        if former and (former['outcome'], former['watermark']) == (entry['outcome'], entry['watermark']):
            former['until'] = entry['until']
        else:
            windows.append(entry)
    return {'generation': version, 'lease': criteria['lease'], 'use': criteria['use'], 'windows': windows}
