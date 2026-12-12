"""Old-edition resumption countersigns for withdrawn industrial lease postings.

A countersign case is keyed by the original reply number of an old-edition
bulletin. Two paper desks collect independent opinions: ``resume`` (同意复刊)
and ``archive`` (留档). Each desk only sees its own slips, so the
authorization chosen at case opening must make it impossible for the two
desks to complete a full group at the same time even when one reviewer signs
on both desks. Two groups of three or four reviewers can only face each other
when they share at least two members: with a single double-signing reviewer
one of the two desks can never collect every signature of its group.
"""
import json

from ..codec import encode, payload_hash
from ..errors import ServiceError
from . import intake

REVIEWER_COUNT = 6
MAX_GROUPS = 16
MAX_SHIFTS = 24
NO_LEAVE = REVIEWER_COUNT
DESKS = ('resume', 'archive')
DESK_COLUMN = {'resume': 'resume_groups', 'archive': 'archive_groups'}


def setup(db):
    db.execute('''CREATE TABLE IF NOT EXISTS countersign_authorization(
        authorization_id TEXT PRIMARY KEY,
        roster TEXT NOT NULL,
        groups TEXT NOT NULL,
        shifts TEXT NOT NULL,
        resume_groups TEXT NOT NULL,
        archive_groups TEXT NOT NULL,
        guarantee_total INTEGER NOT NULL,
        resume_shifts INTEGER NOT NULL,
        both_shifts INTEGER NOT NULL,
        digest TEXT NOT NULL,
        effective_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    ) WITHOUT ROWID''')
    db.execute('''CREATE TABLE IF NOT EXISTS countersign_case(
        reply TEXT PRIMARY KEY,
        authorization_id TEXT NOT NULL REFERENCES countersign_authorization(authorization_id),
        scope TEXT NOT NULL,
        edition TEXT NOT NULL,
        report INTEGER NOT NULL REFERENCES integrity_report(id),
        resume_groups TEXT NOT NULL,
        archive_groups TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'open',
        conclusion TEXT,
        opened_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        closed_at TEXT
    ) WITHOUT ROWID''')
    db.execute('''CREATE TABLE IF NOT EXISTS countersign_review(
        reply TEXT NOT NULL REFERENCES countersign_case(reply),
        desk TEXT NOT NULL,
        reviewer TEXT NOT NULL,
        report INTEGER NOT NULL REFERENCES integrity_report(id),
        recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(reply, desk, reviewer)
    ) WITHOUT ROWID''')
    db.execute('CREATE INDEX IF NOT EXISTS countersign_case_edition ON countersign_case(edition, status)')


def _reviewer_id(value):
    return intake.identifier(value, 'reviewer')


def _roster(value):
    if not isinstance(value, list) or len(value) != REVIEWER_COUNT:
        raise ValueError(f'roster must name exactly {REVIEWER_COUNT} distinct reviewers')
    roster = [_reviewer_id(item) for item in value]
    if len(set(roster)) != REVIEWER_COUNT:
        raise ValueError('roster reviewers must be distinct')
    return roster


def _group(value, roster, seen):
    if not isinstance(value, list) or not 3 <= len(value) <= 4:
        raise ValueError('each group must contain three or four reviewers')
    members = [_reviewer_id(item) for item in value]
    if len(set(members)) != len(members):
        raise ValueError('a group cannot list the same reviewer twice')
    unknown = sorted(set(members) - set(roster))
    if unknown:
        raise ValueError(f'group contains reviewers absent from the roster: {", ".join(unknown)}')
    key = tuple(sorted(members))
    if key in seen:
        raise ValueError('duplicate group in the registered group list')
    seen.add(key)
    return key


def _groups(value, roster):
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_GROUPS:
        raise ValueError(f'groups must contain 1–{MAX_GROUPS} registered groups')
    seen = set()
    return [_group(item, roster, seen) for item in value]


def _shift(value, roster, seen):
    if not isinstance(value, dict):
        raise ValueError('each shift must be an object with shift and on_duty')
    shift = intake.identifier(value.get('shift'), 'shift')
    if shift in seen:
        raise ValueError('duplicate shift identifier')
    seen.add(shift)
    duty = value.get('on_duty')
    if not isinstance(duty, list) or not 1 <= len(duty) <= REVIEWER_COUNT:
        raise ValueError('each shift needs one to six on-duty reviewers')
    on_duty = [_reviewer_id(item) for item in duty]
    if len(set(on_duty)) != len(on_duty) or any(item not in roster for item in on_duty):
        raise ValueError('on-duty reviewers must be distinct roster members')
    return shift, frozenset(on_duty)


def _shifts(value, roster):
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_SHIFTS:
        raise ValueError(f'shifts must contain 1–{MAX_SHIFTS} rostered shifts')
    seen = set()
    return [_shift(item, roster, seen) for item in value]


def plan_authorization(roster, groups, shifts):
    """Choose desk groups maximizing the worst-case monthly countersign volume.

    The score follows the office priority. The primary metric is the smallest
    monthly total (resume plus archive cases) over the six possible whole-month
    absences, because the absent reviewer is unknown at opening time and hits
    both desks in the same month. Then come resume-capable shifts with nobody
    away, then the smaller per-business guarantee across all absences.
    """
    member_sets = [frozenset(group) for group in groups]
    duty_sets = [duty for _, duty in shifts]
    group_count = len(member_sets)
    full = (1 << group_count) - 1
    # coverage[group][scenario]: shifts the group can staff; scenario 6 = nobody away.
    coverage = [[0] * (REVIEWER_COUNT + 1) for _ in range(group_count)]
    for gi, members in enumerate(member_sets):
        for leave in range(REVIEWER_COUNT + 1):
            effective = members if leave == NO_LEAVE else members - {roster[leave]}
            mask = 0
            for si, duty in enumerate(duty_sets):
                if effective <= duty:
                    mask |= 1 << si
            coverage[gi][leave] = mask
    # Opposite-desk safety: groups must share at least two reviewers.
    compatible = [0] * group_count
    for a, members_a in enumerate(member_sets):
        mask = 0
        for b, members_b in enumerate(member_sets):
            if len(members_a & members_b) >= 2:
                mask |= 1 << b
        compatible[a] = mask
    subset_count = full + 1
    union = [[0] * (REVIEWER_COUNT + 1) for _ in range(subset_count)]
    allowed = [0] * subset_count
    bit_count = int.bit_count
    for subset in range(1, subset_count):
        low = subset & -subset
        gi = low.bit_length() - 1
        rest = subset ^ low
        row = union[subset]
        base = union[rest]
        cov = coverage[gi]
        for scenario in range(REVIEWER_COUNT + 1):
            row[scenario] = base[scenario] | cov[scenario]
        allowed[subset] = compatible[gi] if not rest else allowed[rest] & compatible[gi]
    best_score = None
    best_resume = best_archive = None
    for resume_mask in range(1, subset_count):
        archive_mask = allowed[resume_mask]
        if archive_mask == 0:
            continue
        resume_row = union[resume_mask]
        archive_row = union[archive_mask]
        worst_total = min(bit_count(resume_row[leave]) + bit_count(archive_row[leave])
                          for leave in range(REVIEWER_COUNT))
        resume_guarantee = min(bit_count(resume_row[leave]) for leave in range(REVIEWER_COUNT))
        archive_guarantee = min(bit_count(archive_row[leave]) for leave in range(REVIEWER_COUNT))
        score = (
            worst_total,
            bit_count(resume_row[NO_LEAVE]),
            min(resume_guarantee, archive_guarantee),
        )
        if best_score is None or score > best_score:
            best_score = score
            best_resume, best_archive = resume_mask, archive_mask
    if best_resume is None:
        raise ServiceError(422, 'authorization_infeasible',
                           'No registered groups can staff both desks without opposite opinions colliding')
    return {
        'resume_indexes': sorted(i for i in range(group_count) if best_resume & (1 << i)),
        'archive_indexes': sorted(i for i in range(group_count) if best_archive & (1 << i)),
        'guarantee_total': best_score[0],
        'resume_shifts': best_score[1],
        'both_shifts': best_score[2],
    }


def _names(indexes, groups):
    return [sorted(groups[i]) for i in indexes]


def register_authorization(db, data):
    authorization_id = intake.identifier(data.get('authorization'), 'authorization')
    roster = _roster(data.get('roster'))
    groups = _groups(data.get('groups'), roster)
    shifts = _shifts(data.get('shifts'), roster)
    if db.execute('SELECT 1 FROM countersign_authorization').fetchone():
        raise ServiceError(409, 'authorization_already_effective',
                           'Replace the active countersign authorization before registering another one')
    plan = plan_authorization(roster, groups, shifts)
    resume_groups = _names(plan['resume_indexes'], groups)
    archive_groups = _names(plan['archive_indexes'], groups)
    normalized_groups = [sorted(group) for group in groups]
    normalized_shifts = [{'shift': shift, 'on_duty': sorted(duty)} for shift, duty in shifts]
    body = {'authorization': authorization_id, 'roster': roster, 'groups': normalized_groups,
            'shifts': normalized_shifts, 'resume_groups': resume_groups, 'archive_groups': archive_groups,
            'guarantee_total': plan['guarantee_total'], 'resume_shifts': plan['resume_shifts'],
            'both_shifts': plan['both_shifts']}
    digest = payload_hash(body)
    db.execute('''INSERT INTO countersign_authorization(authorization_id,roster,groups,shifts,
            resume_groups,archive_groups,guarantee_total,resume_shifts,both_shifts,digest)
        VALUES(?,?,?,?,?,?,?,?,?,?)''', (
        authorization_id, encode(roster), encode(normalized_groups), encode(normalized_shifts),
        encode(resume_groups), encode(archive_groups), plan['guarantee_total'],
        plan['resume_shifts'], plan['both_shifts'], digest))
    return dict(body, digest=digest, effective=True)


def _active_authorization(db):
    row = db.execute('SELECT * FROM countersign_authorization ORDER BY effective_at DESC LIMIT 1').fetchone()
    if row is None:
        raise ServiceError(409, 'authorization_missing', 'Register an effective countersign authorization first')
    return row


def read_authorization(db, data):
    if data.get('authorization') is not None:
        identifier = intake.identifier(data.get('authorization'), 'authorization')
        row = db.execute('SELECT * FROM countersign_authorization WHERE authorization_id=?', (identifier,)).fetchone()
        if row is None:
            raise ServiceError(404, 'authorization_missing', 'Countersign authorization was not found')
    else:
        row = _active_authorization(db)
    return {'authorization': row['authorization_id'], 'roster': json.loads(row['roster']),
            'groups': json.loads(row['groups']), 'shifts': json.loads(row['shifts']),
            'resume_groups': json.loads(row['resume_groups']),
            'archive_groups': json.loads(row['archive_groups']),
            'guarantee_total': row['guarantee_total'], 'resume_shifts': row['resume_shifts'],
            'both_shifts': row['both_shifts'], 'digest': row['digest'],
            'effective_at': row['effective_at']}


def _report(db, report_id):
    from . import verify
    return verify.read(db, report_id)


def open_case(db, data):
    reply = intake.identifier(data.get('reply'), 'reply')
    report_id = intake.integer(data.get('report'), 'report', 1)
    report = _report(db, report_id)
    scope = intake.identifier(data.get('scope', report['scope']), 'scope')
    if scope != report['scope']:
        raise ServiceError(409, 'countersign_scope_mismatch', 'The report covers a different site')
    edition = intake.identifier(data.get('edition'), 'edition')
    from . import projection
    origin = projection.origin_edition(db, report['generation'])
    if origin != edition:
        raise ServiceError(409, 'countersign_report_mismatch',
                           'The report must check the generation carrying this original edition')
    existing = db.execute('SELECT 1 FROM countersign_case WHERE reply=?', (reply,)).fetchone()
    if existing is not None:
        raise ServiceError(409, 'countersign_case_exists', 'One original reply number opens at most one countersign case')
    authorization = _active_authorization(db)
    db.execute('''INSERT INTO countersign_case(reply,authorization_id,scope,edition,report,
            resume_groups,archive_groups) VALUES(?,?,?,?,?,?,?)''', (
        reply, authorization['authorization_id'], scope, edition, report_id,
        authorization['resume_groups'], authorization['archive_groups']))
    return {'reply': reply, 'authorization': authorization['authorization_id'], 'scope': scope,
            'edition': edition, 'report': report_id, 'status': 'open', 'conclusion': None,
            'resume_groups': json.loads(authorization['resume_groups']),
            'archive_groups': json.loads(authorization['archive_groups']), 'created': True}


def _case(db, reply):
    row = db.execute('SELECT * FROM countersign_case WHERE reply=?', (reply,)).fetchone()
    if row is None:
        raise ServiceError(404, 'countersign_case_missing', 'No countersign case uses this original reply number')
    return row


def _authorized_groups(case_row, desk):
    groups = [set(group) for group in json.loads(case_row[DESK_COLUMN[desk]])]
    if not groups:
        raise ServiceError(409, 'desk_not_authorized', f'No registered group is authorized for {desk}')
    return groups


def record_signature(db, data):
    reply = intake.identifier(data.get('reply'), 'reply')
    desk = data.get('desk')
    if desk not in DESKS:
        raise ValueError('desk must be resume or archive')
    reviewer = _reviewer_id(data.get('reviewer'))
    report_id = intake.integer(data.get('report'), 'report', 1)
    _report(db, report_id)
    case_row = _case(db, reply)
    groups = _authorized_groups(case_row, desk)
    if not any(reviewer in group for group in groups):
        raise ServiceError(409, 'reviewer_not_authorized',
                           f'{reviewer} is not in a group authorized to sign {desk} on this case')
    db.execute('INSERT OR IGNORE INTO countersign_review(reply,desk,reviewer,report) VALUES(?,?,?,?)',
               (reply, desk, reviewer, report_id))
    recorded = db.execute('SELECT changes() AS changed').fetchone()['changed'] == 1
    signers = {row['reviewer'] for row in db.execute(
        'SELECT reviewer FROM countersign_review WHERE reply=? AND desk=?', (reply, desk))}
    completed_group = next((sorted(group) for group in groups if group <= signers), None)
    completed = False
    if completed_group is not None and case_row['status'] == 'open':
        conclusion = 'resume' if desk == 'resume' else 'archive'
        # Atomic claim: only the first desk that closes the open case wins. A
        # concurrent desk whose group also filled in the same transaction changes
        # zero rows and cannot establish a second, opposite opinion.
        db.execute('''UPDATE countersign_case SET status='closed', conclusion=?, closed_at=CURRENT_TIMESTAMP
            WHERE reply=? AND status='open' ''', (conclusion, reply))
        completed = db.execute('SELECT changes() AS changed').fetchone()['changed'] == 1
    refreshed = _case(db, reply)
    view = _case_view(db, refreshed)
    view['signature_recorded'] = recorded
    if completed:
        view['completed_group'] = completed_group
    return view


def _case_view(db, case_row):
    reviews = db.execute('SELECT desk,reviewer,report FROM countersign_review WHERE reply=? ORDER BY desk,reviewer',
                         (case_row['reply'],)).fetchall()
    by_desk = {desk: [{'reviewer': row['reviewer'], 'report': row['report']}
                      for row in reviews if row['desk'] == desk] for desk in DESKS}
    return {'reply': case_row['reply'], 'authorization': case_row['authorization_id'],
            'scope': case_row['scope'], 'edition': case_row['edition'], 'report': case_row['report'],
            'status': case_row['status'], 'conclusion': case_row['conclusion'],
            'resume_groups': json.loads(case_row['resume_groups']),
            'archive_groups': json.loads(case_row['archive_groups']),
            'signatures': by_desk, 'opened_at': case_row['opened_at'], 'closed_at': case_row['closed_at']}


def read_case(db, data):
    reply = intake.identifier(data.get('reply'), 'reply')
    return _case_view(db, _case(db, reply))


def list_cases(db, data):
    status = data.get('status', 'open')
    if status not in ('open', 'closed', 'all'):
        raise ValueError('status must be open, closed or all')
    scope = data.get('scope')
    if scope is not None:
        scope = intake.identifier(scope, 'scope')
    edition = data.get('edition')
    if edition is not None:
        edition = intake.identifier(edition, 'edition')
    after = intake.integer(data.get('after', 0), 'after')
    limit = intake.integer(data.get('limit', 20), 'limit', 1, 100)
    clauses = ['reply > ?']
    params = [after]
    if status != 'all':
        clauses.append('status=?')
        params.append(status)
    if scope is not None:
        clauses.append('scope=?')
        params.append(scope)
    if edition is not None:
        clauses.append('edition=?')
        params.append(edition)
    sql = ('SELECT reply FROM countersign_case WHERE ' + ' AND '.join(clauses)
           + ' ORDER BY reply LIMIT ?')
    rows = db.execute(sql, (*params, limit + 1)).fetchall()
    replies = [row['reply'] for row in rows[:limit]]
    return {'status': status, 'cases': [_case_view(db, _case(db, reply)) for reply in replies],
            'next_after': replies[-1] if replies else None}


def restoration_blockers(db, edition):
    """Return countersign cases that keep an old bulletin edition unpublished.

    An edition can carry cases from several sites; every open or archived case
    blocks the whole edition, so the gate is evaluated per edition, not per site.
    """
    rows = db.execute(
        'SELECT reply,scope,status,conclusion FROM countersign_case WHERE edition=? ORDER BY reply',
        (edition,)).fetchall()
    all_cases = [dict(row) for row in rows]
    blockers = [row for row in all_cases if row['status'] != 'closed' or row['conclusion'] != 'resume']
    return blockers, all_cases


def assert_edition_restorable(db, edition):
    blockers, cases = restoration_blockers(db, edition)
    if blockers:
        raise ServiceError(409, 'countersigns_unresolved',
                           'The old edition still has open or archived countersign cases')
    return cases
