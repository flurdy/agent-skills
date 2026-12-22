"""Compare complete multisets, not counts, order, or a handpicked issue projection."""
import copy
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import compare  # noqa: E402


def encode(value):
    return str(value).encode().hex().upper()


class ComparisonTests(unittest.TestCase):
    def test_order_nulls_and_multiplicity(self):
        a = [['00', '-'], ['00', ''], ['00', '-']]
        self.assertEqual(compare.fingerprint(a), compare.fingerprint(list(reversed(a))))
        self.assertNotEqual(compare.fingerprint(a), compare.fingerprint(a[:2]))
        self.assertNotEqual(compare.fingerprint(a), compare.fingerprint(a[:2] + [['00', '']]))

    def test_only_documented_auxiliary_id_changes_can_pass(self):
        columns = ['issue_id', 'id', 'text']
        old = [['AA', '01', 'AB'], ['AA', '02', 'AB']]
        new = [['AA', '03', 'AB'], ['AA', '04', 'AB']]
        for table in ('comments', 'events'):
            self.assertEqual(compare.table_digest(table, columns, old, True),
                             compare.table_digest(table, columns, new, True))
            self.assertNotEqual(compare.table_digest(table, columns, old, False),
                                compare.table_digest(table, columns, new, False))
            with self.assertRaises(compare.Blocked):
                compare.table_digest(table, columns, new[:1] * 2, True)
        self.assertNotEqual(compare.table_digest('issues', columns, old, True),
                            compare.table_digest('issues', columns, new, True))
        changed = copy.deepcopy(new)
        changed[0][-1] = 'FF'
        self.assertNotEqual(compare.table_digest('events', columns, old, True),
                            compare.table_digest('events', columns, changed, True))
        self.assertNotEqual(compare.table_digest('events', columns, [], True),
                            compare.table_digest('events', columns, new, True))

    def test_id_exception_is_only_for_the_crossing_that_regenerates_ids(self):
        before = {'schema':53, 'hashes':{'events':'old', 'issues':'a'}, 'auxiliary':{'events':'same'}}
        after = {'schema':74, 'hashes':{'events':'new', 'issues':'b'}, 'auxiliary':{'events':'same'}}
        self.assertEqual(compare.comparison(before, after),
                         {'changedTables':['issues'], 'regeneratedIds':['events']})
        before['schema'] = 66
        self.assertEqual(compare.comparison(before, after)['changedTables'], ['events','issues'])

    def test_refuses_dirty_or_conflicted_state_including_server_strings(self):
        row = {'db':'tracker','branch':'main','head':'a'*32,'history':'2',
               'changes':'0','conflicts':'0','schema_conflicts':'0','violations':'0'}
        self.assertEqual(compare.state(lambda _: [row], 'tracker')['history'], 2)
        for key in ('changes','conflicts','schema_conflicts','violations'):
            with self.assertRaises(compare.Blocked):
                compare.state(lambda _, key=key: [{**row, key:'1'}], 'tracker')

    def test_marker_change_is_exact_and_reported(self):
        old = [[encode('bd_version'), encode('1.3.1')], [encode('ordinary'), encode('1.3.1')]]
        new = copy.deepcopy(old)
        new[0][1] = encode('1.4.1')
        changed = compare.reconcile_markers(['key', 'value'], new, {'bd_version': '1.3.1'}, '1.4.1')
        self.assertEqual(new, old)
        self.assertEqual(changed, ['bd_version'])
        new[1][1] = encode('1.4.1')
        compare.reconcile_markers(['key', 'value'], new, {'bd_version': '1.3.1'}, '1.4.1')
        self.assertNotEqual(new, old)
        new[0][1] = encode('2.0.0')
        with self.assertRaises(compare.Blocked):
            compare.reconcile_markers(['key', 'value'], new, {'bd_version': '1.3.1'}, '1.4.1')

    def test_schema_contract_rejects_surprises(self):
        before = {'issues':['id', 'status'], 'wisps':['id'], 'events':['id']}
        after = {**before, **{t:['id'] for t in compare.NEW_TABLES}}
        for table in ('issues', 'wisps'):
            after[table] = before[table] + sorted(compare.NEW_FIELDS)
        compare.schema_delta(before, after, 66, 74)
        for unexpected in ({**after, 'issues':['id']}, {**after,'new':['id']},
                           {k:v for k,v in after.items() if k != 'events'}):
            with self.assertRaises(compare.Blocked):
                compare.schema_delta(before, unexpected, 66, 74)
        with self.assertRaises(compare.Blocked):
            compare.schema_delta(before, after, 66, 66)

    def test_malformed_rows_and_ledgers_are_not_empty_success(self):
        for rows in ([{}], [{'f0':'GG'}], [{'f0':None}], [{'f0':'AA','f1':'BB'}]):
            with self.assertRaises(compare.Blocked):
                compare.decode_rows(rows, 1)
        for versions in ([], [1, 3], [1, 2, 2], [2, 1], [0, 1]):
            with self.assertRaises(compare.Blocked):
                compare.ledger(versions)
