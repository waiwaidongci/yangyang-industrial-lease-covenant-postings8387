"""Expose publication, integrity checking, and contextual reading-room actions."""
from . import intake, locator, projection, semantics, verify


def configure(db):
    intake.setup(db)
    projection.setup(db)
    verify.setup(db)
    locator.setup(db)


ACTIONS = {
    'stage-covenant-postings': intake.stage,
    'publish-lease-index': projection.project,
    'search-lease-covenants': locator.search,
    'check-amendment-watermarks': verify.run,
    'record-covenant-inquiry': locator.keep,
    'show-amendment-ledger': semantics.amendment_ledger,
    'show-effective-covenant-schedule': semantics.effective_schedule,
    'source-rejections': intake.rejection_report,
    'read-source-line': intake.line_at,
    'delivery-manifest': intake.manifest,
    'restore-publication': projection.restore,
    'publication-omissions': projection.omissions,
    'source-history': projection.timeline,
    'publication-coverage': projection.coverage_by_edition,
    'browse-source-scope': locator.browse,
    'read-reading-trace': locator.trace_details,
    'replay-reading-trace': locator.replay,
    'review-reading-trace': locator.review,
    'compare-lookup-window': locator.lookup_window,
    'open-reading-traces': locator.open_traces,
    'read-integrity-report': verify.inspect,
    'compare-integrity-reports': verify.compare,
    'list-integrity-reports': verify.listings,
    'open-repair-case': verify.open_case,
    'resolve-repair-case': verify.finish_case,
    'track-recurring-findings': verify.recurring_issues,
}

REPLAY_ACTIONS = set()
