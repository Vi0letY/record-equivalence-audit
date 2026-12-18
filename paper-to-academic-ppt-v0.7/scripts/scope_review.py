"""Review-sidecar integrity, not an automatic scientific entailment check."""
import json
from paper_claims import exact, digest, locate, need, read, parse, Review, string

SCHEMA = 'paper-talk-wording-review/v1'
FIELDS = ('title', 'cue')
DECISIONS = {'supported', 'neutral', 'contradicted', 'unresolved'}
BOUND = {'title': ('Title pending review', '标题待核'),
         'cue': ('Review the source before presenting this commentary.', '按原文核实讲稿后再讲解。')}


def record(ledger, number, row):
    # Exact row plus work order and source identity. Updating one row invalidates that row only.
    projection = {'header': {k: v for k, v in ledger.items() if k != 'slides'},
                  'slide': number, 'row': row}
    frozen = json.dumps(projection, sort_keys=True, ensure_ascii=False, allow_nan=False,
                        separators=(',', ':')).encode('utf-8')
    proposal = {k: row.get(k) for k in (*FIELDS, 'fact', 'locator', 'role', 'owner',
                                       'evidence_kind', 'figure', 'uncertainty')}
    return dict(slide=number, binding=digest(frozen), proposal=proposal)


def request(ledger):
    return dict(schema=SCHEMA, reviewer=None, rows=[
        {**record(ledger, i, row), 'decisions': {
            k: dict(verdict=None, rationale=None, locators=[]) for k in FIELDS}}
        for i, row in enumerate(ledger['slides'], 1)])


def load(path, want_sha):
    if path is None:
        return None, {}, 'wording_review_missing'
    try:
        raw = read(path, 4 << 20)
        need(digest(raw) == want_sha, 'wording_review_hash', 'Reviewed sidecar hash changed.')
        card = exact(parse(raw), 'schema reviewer rows', 'wording review')
        need(card['schema'] == SCHEMA, 'wording_review_schema', 'Wrong review sidecar schema.')
        reviewer = string(card['reviewer'], 'reviewer label', 100)
        rows = card['rows']
        need(isinstance(rows,list) and len(rows)<=120, 'wording_review_schema', 'Invalid rows.')
        indexed = {}
        for row in rows:
            exact(row, 'slide binding proposal decisions', 'review row')
            i = row['slide']
            need(type(i) is int and 1 <= i <= 120 and i not in indexed, 'wording_review_schema',
                 'Review row position is invalid or repeated.')
            indexed[i] = row
        return dict(sha256=want_sha, reviewer=reviewer, kind='reported separate read; not identity-authenticated'), indexed, None
    except (OSError, ValueError, Review) as ex:
        error = getattr(ex, 'code', 'wording_review_schema')
        return None, {}, error


def apply(ledger, row, i, entry, pages, sha, rows, review_error):
    """Keep the vetted source fact and clip; withhold just the unsupported wording."""
    review = rows.get(i)
    prior = record(ledger, i, row)
    bad = review_error or ('wording_review_missing' if not review else None)
    if not bad and (review['binding'] != prior['binding'] or review['proposal'] != prior['proposal']):
        bad = 'wording_review_stale'
    accepted = {}
    withheld = []
    zh = str(ledger.get('language','')).lower() in ('zh','zh-cn','zh-hans')
    for key in FIELDS:
        err = bad
        if not err:
            try:
                options = exact(review['decisions'], 'title cue', 'decisions')
                v = exact(options[key], 'verdict rationale locators', key)
                verdict = v['verdict']
                need(isinstance(verdict, str) and verdict in DECISIONS, 'wording_review_unresolved',
                     'Use supported, neutral, contradicted, or unresolved.')
                need(verdict in ('supported', 'neutral'), 'wording_review_' + verdict, 'Do not present this wording.')
                string(v['rationale'], key + ' rationale', 500)
                locators = v['locators']
                need(isinstance(locators, list) and (1 if verdict == 'supported' else 0) <= len(locators) <= 4,
                     'wording_review_locator', 'Supported wording requires at least one source locator.')
                proof = [locate(pages, loc, sha, key) for loc in locators]
                accepted[key] = dict(verdict=verdict, wording_sha256=digest(entry[key].encode('utf-8')),
                                     sources=[{a:p[a] for a in ('pdf_page','extracted_lines','excerpt_sha256')} for p in proof])
            except Review as ex:
                err = ex.code if ex.code.startswith('wording_review_') else 'wording_review_locator'
        if err:
            entry[key] = BOUND[key][int(zh)]
            withheld.append(dict(field=key, error=err,
                                 detail='Wording omitted; a separate source review is required for this field.'))
    if accepted:
        entry['wording_review'] = dict(binding=prior['binding'], fields=accepted)
    if withheld:
        entry['withheld_wording'] = withheld
    return entry
