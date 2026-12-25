from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'package' / 'bin'))

from urllib3.exceptions import ProtocolError
from mispfuse_lib.client import MispApiError, ResponseLimitError, SearchPage
from mispfuse_lib.intelligence import ReadLimits, enrich, normalize_indicator, retrieve


def attribute(uuid='a', value='example.org', type_='domain'):
    return {'uuid': uuid, 'event_uuid': 'event-a', 'type': type_, 'value': value,
            'Tag': [{'name': 'tlp:amber'}], 'to_ids': True}


class Client:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def search_page(self, resource, payload, **kwargs):
        self.calls.append((resource, copy.deepcopy(payload), kwargs))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def page(*items, size=100):
    return SearchPage(list(items), size)


class RetrievalTests(unittest.TestCase):
    def test_warninglist_empty_page_cannot_hide_later_matches(self):
        client = Client(page(), page(attribute('suppressed')), page(attribute('valid')), page(), page())
        result = retrieve(client, 'lab', filters={'to_ids': 1, 'enforceWarninglist': True})
        self.assertEqual(result.status, 'complete')
        self.assertEqual([r['uuid'] for r in result.records], ['valid'])
        self.assertEqual([c[1]['page'] for c in client.calls], [1, 1, 2, 3, 3])
        self.assertEqual([c[1]['enforceWarninglist'] for c in client.calls], [True, False, True, True, False])
        self.assertEqual(result.response_bytes, 500)

    def test_warninglist_probe_is_bounded_and_fails_closed(self):
        result = retrieve(Client(page()), 'lab', filters={'enforceWarninglist': True},
                          limits=ReadLimits(max_pages=1))
        self.assertEqual((result.status, result.reason), ('partial', 'page_limit'))
        result = retrieve(Client(page(), MispApiError('private')), 'lab', filters={'enforceWarninglist': True})
        self.assertEqual(result.status, 'error')
        self.assertFalse(result.records)

    def test_filter_mismatch_cannot_create_a_detection(self):
        for filters in ({'to_ids': 0}, {'published': 1}, {'published': 0}):
            result = retrieve(Client(page(attribute())), 'lab', filters=filters)
            self.assertEqual(result.status, 'error')
            self.assertFalse(result.records)

    def test_paging_to_empty_preserves_provenance_without_mutation(self):
        source = attribute()
        filters = {'tags': ['tlp:amber']}
        client = Client(page(source), page(attribute('b')), page())
        result = retrieve(client, 'lab', filters=filters)
        self.assertEqual((result.status, result.reason, result.pages),
                         ('complete', 'end_of_results', 3))
        self.assertEqual(result.response_bytes, 300)
        self.assertEqual(result.records[0]['account'], 'lab')
        self.assertEqual(result.records[0]['event_uuid'], 'event-a')
        self.assertEqual(filters, {'tags': ['tlp:amber']})
        self.assertEqual([c[1]['page'] for c in client.calls], [1, 2, 3])
        self.assertEqual(client.calls[0][1]['order'], 'Attribute.id asc')
        result.records[0]['data']['Tag'].clear()
        self.assertTrue(source['Tag'])

    def test_empty_search_is_complete(self):
        result = retrieve(Client(page()), 'lab')
        self.assertEqual((result.status, result.records), ('complete', []))

    def test_event_context_remains_nested(self):
        event = {'uuid': 'event', 'Object': [{'name': 'file', 'Attribute': []}],
                 'Galaxy': [{'name': 'campaign'}]}
        result = retrieve(Client(page(event), page()), 'lab', 'events')
        self.assertEqual(result.records[0]['data'], event)
        self.assertEqual(result.records[0]['event_uuid'], 'event')

    def test_error_without_rows_is_not_empty_success_and_is_safe(self):
        for status, reason in [(403, 'forbidden'), (401, 'unauthorized'),
                               (429, 'rate_limited'), (500, 'api_or_schema_error')]:
            with self.subTest(status=status):
                result = retrieve(Client(MispApiError('secret URL/token', status, 45)), 'lab')
                self.assertEqual((result.status, result.reason), ('error', reason))
                self.assertEqual(result.response_bytes, 45)
                self.assertNotIn('secret', repr(result))

    def test_later_error_preserves_data_and_terminal_partial(self):
        result = retrieve(Client(page(attribute()), MispApiError('secret')), 'lab')
        self.assertEqual(result.status, 'partial')
        self.assertEqual(len(result.records), 1)

    def test_transport_failure_is_sanitized(self):
        result = retrieve(Client(ProtocolError('https://user:password@proxy')), 'lab')
        self.assertEqual((result.status, result.reason), ('error', 'transport_error'))
        self.assertNotIn('password', repr(result))

    def test_overlapping_or_repeated_pages_stop(self):
        for next_page in (page(attribute()), page(attribute('b'), attribute())):
            result = retrieve(Client(page(attribute()), next_page), 'lab')
            self.assertEqual((result.status, result.reason), ('partial', 'overlapping_page'))
            self.assertEqual(len(result.records), 1)

    def test_missing_identity_is_an_error(self):
        result = retrieve(Client(page({'value': 'x', 'type': 'domain'})), 'lab')
        self.assertEqual((result.status, result.reason), ('error', 'api_or_schema_error'))

    def test_page_limit_terminal_status_after_last_row(self):
        result = retrieve(Client(page(attribute())), 'lab', limits=ReadLimits(max_pages=1))
        self.assertEqual((result.status, result.reason), ('partial', 'page_limit'))
        self.assertEqual(len(result.records), 1)

    def test_record_limit_applies_inside_page(self):
        result = retrieve(Client(page(attribute(), attribute('b'))), 'lab',
                          limits=ReadLimits(max_records=1))
        self.assertEqual((result.status, result.reason), ('partial', 'record_limit'))
        self.assertEqual(len(result.records), 1)

    def test_response_limit_zero_rows_is_partial(self):
        result = retrieve(Client(ResponseLimitError('large', response_bytes=51)), 'lab')
        self.assertEqual((result.status, result.reason, result.records),
                         ('partial', 'response_byte_limit', []))
        self.assertEqual(result.response_bytes, 51)

    def test_remaining_bytes_are_passed_to_transport(self):
        client = Client(page(attribute(), size=80), page(size=10))
        result = retrieve(client, 'lab', limits=ReadLimits(max_total_bytes=100))
        self.assertEqual(result.status, 'complete')
        self.assertEqual(client.calls[1][2]['max_bytes'], 20)

    def test_byte_limit_at_page_boundary(self):
        client = Client(page(attribute(), size=100))
        result = retrieve(client, 'lab', limits=ReadLimits(max_total_bytes=100))
        self.assertEqual(result.reason, 'response_byte_limit')
        self.assertEqual(len(client.calls), 1)

    def test_output_bytes_limit_before_first_row(self):
        result = retrieve(Client(page(attribute(value='é' * 100))), 'lab',
                          limits=ReadLimits(max_output_bytes=100))
        self.assertEqual((result.status, result.reason, result.records),
                         ('partial', 'output_byte_limit', []))

    def test_deadline_before_request_returns_terminal_status(self):
        times = iter([0, 31])
        client = Client()
        result = retrieve(client, 'lab', clock=lambda: next(times))
        self.assertEqual(result.reason, 'time_limit')
        self.assertEqual(client.calls, [])

    def test_deadline_after_response_does_not_report_success(self):
        times = iter([0, 1, 2, 31])
        result = retrieve(Client(page(attribute())), 'lab', clock=lambda: next(times))
        self.assertEqual((result.status, result.reason, result.records),
                         ('partial', 'time_limit', []))

    def test_limits_reject_disable_negative_nan_and_excess(self):
        for args in ({'max_pages': 0}, {'max_records': -1}, {'page_size': True},
                     {'max_seconds': float('nan')}, {'max_seconds': 301},
                     {'max_total_bytes': 10**10}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                ReadLimits(**args)

    def test_caller_cannot_override_endpoint_or_safety_options(self):
        for filters in ({'withAttachments': True}, {'page': 0}, {'limit': 0}, {'order': 'bad'}):
            with self.assertRaises(ValueError):
                retrieve(Client(), 'lab', filters=filters)
        with self.assertRaises(ValueError):
            retrieve(Client(), 'lab', resource='../events/add')

    def test_server_ignoring_page_size_is_partial(self):
        result = retrieve(Client(page(attribute(), attribute('b'))), 'lab',
                          limits=ReadLimits(page_size=1))
        self.assertEqual((result.status, result.reason), ('partial', 'page_size_not_honored'))

    def test_invalid_unicode_in_server_value_is_schema_failure(self):
        result = retrieve(Client(page(attribute(value='\ud800'))), 'lab')
        self.assertEqual((result.status, result.reason), ('error', 'api_or_schema_error'))

    def test_http_client_through_service_fault_fixture(self):
        from test_client import FakeResponse, MispClientTest
        client = MispClientTest().make_client([
            FakeResponse(200, {'response': {'Attribute': [attribute()]}}),
            FakeResponse(429, {'message': 'secret rate-limit detail'}),
        ])
        result = retrieve(client, 'lab')
        self.assertEqual((result.status, result.reason), ('partial', 'rate_limited'))
        self.assertEqual(len(result.records), 1)
        self.assertNotIn('secret', repr(result))


class EnrichmentTests(unittest.TestCase):
    def test_duplicate_values_one_lookup_original_rows_unchanged(self):
        rows = [{'ioc': ['EXAMPLE.org', 'example.org'], 'status': 'original'}, {'ioc': 'example.org'}]
        original = copy.deepcopy(rows)
        client = Client(page(attribute()), page())
        result = enrich(client, 'lab', rows, 'ioc', 'domain')
        self.assertEqual(result.status, 'complete')
        self.assertEqual(len(client.calls), 2)
        self.assertEqual(rows, original)
        self.assertEqual(result.records[0]['source'], rows[0])
        self.assertEqual(result.records[0]['lookups'][0]['status'], 'match')
        result.records[0]['lookups'][0]['matches'].clear()
        self.assertTrue(result.records[1]['lookups'][0]['matches'])

    def test_cache_is_not_shared_between_accounts_or_calls(self):
        client = Client(page(attribute()), page(), page(attribute()), page())
        first = enrich(client, 'one', [{'ioc': 'example.org'}], 'ioc', 'domain')
        second = enrich(client, 'two', [{'ioc': 'example.org'}], 'ioc', 'domain')
        self.assertEqual(len(client.calls), 4)
        self.assertEqual(first.records[0]['lookups'][0]['matches'][0]['account'], 'one')
        self.assertEqual(second.records[0]['lookups'][0]['matches'][0]['account'], 'two')

    def test_failed_lookup_is_not_no_match(self):
        result = enrich(Client(MispApiError('hidden', 403)), 'lab',
                        [{'ioc': 'example.org'}], 'ioc', 'domain')
        self.assertEqual(result.status, 'partial')
        self.assertEqual(result.records[0]['lookups'][0]['status'], 'error')

    def test_invalid_null_and_wildcard_values_do_not_make_requests(self):
        client = Client()
        result = enrich(client, 'lab', [{'ioc': [None, '', '*.org', '%', 123]}], 'ioc', 'domain')
        self.assertEqual(client.calls, [])
        self.assertTrue(all(x['status'] == 'invalid' for x in result.records[0]['lookups']))

    def test_broad_server_matches_are_not_treated_as_exact(self):
        client = Client(page(attribute(value='other.org')), page())
        result = enrich(client, 'lab', [{'ioc': 'example.org'}], 'ioc', 'domain')
        self.assertEqual(result.records[0]['lookups'][0]['status'], 'no_match')

    def test_page_budget_is_shared_by_distinct_values(self):
        client = Client(page())
        result = enrich(client, 'lab', [{'ioc': ['example.org', 'other.org']}],
                        'ioc', 'domain', limits=ReadLimits(max_pages=1))
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(result.records[0]['lookups'][1]['status'], 'partial')

    def test_failed_response_bytes_are_charged_across_queries(self):
        client = Client(MispApiError('bad', 403, 100))
        result = enrich(client, 'lab', [{'ioc': ['example.org', 'other.org']}],
                        'ioc', 'domain', limits=ReadLimits(max_total_bytes=100))
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(result.response_bytes, 100)

    def test_output_bound_includes_original_rows_and_repeated_matches(self):
        result = enrich(Client(), 'lab', [{'ioc': None, 'large': 'x' * 200}],
                        'ioc', 'domain', limits=ReadLimits(max_output_bytes=100))
        self.assertEqual((result.status, result.reason), ('partial', 'output_byte_limit'))

    def test_input_row_limit_is_visible(self):
        result = enrich(Client(), 'lab', [{'ioc': None}, {'ioc': None}],
                        'ioc', 'domain', limits=ReadLimits(max_records=1))
        self.assertEqual(len(result.records), 1)
        self.assertEqual(result.status, 'partial')

    def test_multivalue_limit(self):
        result = enrich(Client(), 'lab', [{'ioc': ['x.org'] * 101}], 'ioc', 'domain')
        self.assertEqual(result.reason, 'multivalue_limit')

    def test_duplicate_match_expansion_cannot_bypass_output_limit(self):
        item = attribute()
        item['comment'] = 'x' * 1000
        result = enrich(Client(page(item), page()), 'lab',
                        [{'ioc': ['example.org'] * 20}], 'ioc', 'domain',
                        limits=ReadLimits(max_output_bytes=3000))
        self.assertEqual((result.status, result.reason), ('partial', 'output_byte_limit'))
        self.assertEqual(result.records, [])

    def test_normalization(self):
        self.assertEqual(normalize_indicator('BÜCHER.example.', 'domain'), 'xn--bcher-kva.example')
        self.assertEqual(normalize_indicator('2001:0DB8::1', 'ip-dst'), '2001:db8::1')
        self.assertEqual(normalize_indicator('A' * 64, 'sha256'), 'a' * 64)
        for value, kind in [('10.0.0.0/24', 'ip-src'), ('fe80::1%eth0', 'ip-src'),
                            ('not-a-hash', 'sha256'), ('https://x', 'url')]:
            with self.assertRaises(ValueError):
                normalize_indicator(value, kind)


if __name__ == '__main__':
    unittest.main()
