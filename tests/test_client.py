from __future__ import annotations

import json
import sys
import unittest
from unittest.mock import patch
from pathlib import Path

BIN_DIR = Path(__file__).resolve().parents[1] / "package" / "bin"
sys.path.insert(0, str(BIN_DIR))

from mispfuse_lib.client import CreatedEvent, MispApiError, MispClient, ResponseLimitError


class FakeResponse:
    def __init__(self, status, payload):
        self.status = status
        self._raw = (
            payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        )
        self.released = False
        self.closed = False
        self.read_amount = None

    def read(self, amount, decode_content=False):
        self.read_amount = amount
        return self._raw[:amount]

    def close(self):
        self.closed = True

    def release_conn(self):
        self.released = True


class FakeManager:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.responses.pop(0)


class MispClientTest(unittest.TestCase):
    def test_publication_acceptance_requires_confirmed_event_state(self):
        target = '00000000-0000-4000-8000-000000000001'
        queued = FakeResponse(200, {'success': True, 'message': 'Job queued'})
        pending = FakeResponse(200, {'Event': {'uuid': target, 'published': False}})
        client = self.make_client([queued] + [pending] * 5)
        with patch('mispfuse_lib.client.time.sleep'), self.assertRaises(MispApiError):
            client.publish_event(target)
        self.assertEqual([x[0] for x in client._http.calls], ['POST'] + ['GET'] * 5)
        client = self.make_client([FakeResponse(200, {'success': True}),
                                   FakeResponse(200, {'Event': {'uuid': target, 'published': True}})])
        self.assertTrue(client.publish_event(target)['success'])

    def test_publication_rechecks_pending_without_resubmitting(self):
        target = '00000000-0000-4000-8000-000000000001'
        client = self.make_client([FakeResponse(200, {'success': True}),
                                   FakeResponse(200, {'Event': {'uuid': target, 'published': False}}),
                                   FakeResponse(200, {'Event': {'uuid': target, 'published': True}})])
        with patch('mispfuse_lib.client.time.sleep'):
            self.assertTrue(client.publish_event(target)['success'])
        self.assertEqual([x[0] for x in client._http.calls], ['POST', 'GET', 'GET'])

    def make_client(self, responses):
        client = object.__new__(MispClient)
        client._url = "https://misp.example"
        client._key = "secret"
        client._verify_ssl = True
        client._types = None
        client._timeout = None
        client._http = FakeManager(responses)
        return client

    def test_connection_checks_version_user_and_wrapped_taxonomy(self):
        client = self.make_client([
            FakeResponse(200, {"version": "2.5.12"}),
            FakeResponse(200, {"User": {"id": "1"}}),
            FakeResponse(
                200,
                {
                    "result": {
                        "types": ["ip-src"],
                        "categories": ["Network activity"],
                        "category_type_mappings": {
                            "Network activity": ["ip-src"]
                        },
                    }
                },
            ),
        ])
        result = client.test_connection()
        self.assertEqual(result, {"version": "2.5.12", "type_count": 1})
        self.assertEqual(client.taxonomy["types"], ["ip-src"])
        self.assertEqual(len(client._http.calls), 3)
        for _, _, kwargs in client._http.calls:
            self.assertFalse(kwargs["redirect"])
            self.assertFalse(kwargs["decode_content"])
            self.assertEqual(kwargs["headers"]["Accept-Encoding"], "identity")

    def test_legacy_unwrapped_taxonomy_remains_supported(self):
        client = self.make_client([
            FakeResponse(200, {"types": ["domain"], "category_type_mappings": {}})
        ])
        self.assertEqual(client.taxonomy["types"], ["domain"])

    def test_invalid_taxonomy_error_describes_expected_shape(self):
        client = self.make_client([FakeResponse(200, {"result": {"categories": []}})])
        with self.assertRaisesRegex(MispApiError, "result.types or types"):
            _ = client.taxonomy

    def test_add_event_wraps_payload_and_parses_id(self):
        client = self.make_client([
            FakeResponse(200, {"Event": {"id": "42", "uuid": "abc"}})
        ])
        created = client.add_event({"info": "test", "Attribute": []})
        self.assertIsInstance(created, CreatedEvent)
        self.assertEqual(created.id, "42")
        body = json.loads(client._http.calls[0][2]["body"].decode("utf-8"))
        self.assertEqual(body["Event"]["info"], "test")

    def test_http_error_does_not_include_api_key(self):
        client = self.make_client([FakeResponse(403, {"message": "Forbidden"})])
        with self.assertRaises(MispApiError) as raised:
            client._request("GET", "users/view/me")
        self.assertEqual(raised.exception.status, 403)
        self.assertNotIn("secret", str(raised.exception))

    def test_non_json_response_is_rejected(self):
        client = self.make_client([FakeResponse(200, b"<html>login</html>")])
        with self.assertRaisesRegex(MispApiError, "non-JSON"):
            client._request("GET", "servers/getVersion")

    def test_attribute_search_is_read_only_and_forces_safe_flags(self):
        response = FakeResponse(200, {'response': {'Attribute': [{'uuid': 'a'}]}})
        client = self.make_client([response])
        result = client.search_page('attributes', {'page': 1, 'withAttachments': True})
        method, url, options = client._http.calls[0]
        self.assertEqual((method, url), ('POST', 'https://misp.example/attributes/restSearch'))
        self.assertFalse(json.loads(options['body'])['withAttachments'])
        self.assertEqual(json.loads(options['body'])['returnFormat'], 'json')
        self.assertFalse(options['retries'])
        self.assertFalse(options['redirect'])
        self.assertFalse(options['preload_content'])
        self.assertEqual(result.items, [{'uuid': 'a'}])
        self.assertEqual(result.response_bytes, len(response._raw))
        self.assertTrue(response.closed and response.released)

    def test_event_search_unwraps_event_but_preserves_objects(self):
        event = {'uuid': 'e', 'Object': [{'name': 'file'}]}
        client = self.make_client([FakeResponse(200, {'response': [{'Event': event}]})])
        self.assertEqual(client.search_page('events', {}).items, [event])

    def test_invalid_search_shapes_are_not_empty_success(self):
        for resource, payload in [('attributes', {}), ('attributes', {'response': []}),
                                  ('attributes', {'response': {'Attribute': {}}}),
                                  ('events', {'response': [{'oops': 1}]}),
                                  ('events', {'response': [None]})]:
            client = self.make_client([FakeResponse(200, payload)])
            with self.subTest(payload=payload), self.assertRaises(MispApiError) as raised:
                client.search_page(resource, {})
            self.assertGreater(raised.exception.response_bytes, 0)

    def test_bounded_read_releases_even_oversized_response(self):
        response = FakeResponse(200, b'x' * 100)
        client = self.make_client([response])
        with self.assertRaises(ResponseLimitError) as raised:
            client.search_page('attributes', {}, max_bytes=10)
        self.assertEqual(response.read_amount, 11)
        self.assertEqual(raised.exception.response_bytes, 11)
        self.assertTrue(response.closed and response.released)

    def test_unknown_resource_never_makes_a_request(self):
        client = self.make_client([])
        with self.assertRaises(ValueError):
            client.search_page('events/add', {})
        self.assertEqual(client._http.calls, [])

    def test_invalid_timeout_or_byte_limit_never_makes_a_request(self):
        for kwargs in ({'max_bytes': 0}, {'max_bytes': True}, {'timeout_seconds': float('nan')}):
            client = self.make_client([])
            with self.assertRaises(ValueError):
                client.search_page('attributes', {}, **kwargs)
            self.assertEqual(client._http.calls, [])

    def test_nonfinite_json_is_rejected(self):
        client = self.make_client([FakeResponse(200, b'{"response":{"Attribute":[]},"x":NaN}')])
        with self.assertRaises(MispApiError):
            client.search_page('attributes', {})

    def test_read_failure_still_closes_connection(self):
        from urllib3.exceptions import ProtocolError
        from unittest.mock import Mock
        response = FakeResponse(200, b'')
        response.read = Mock(side_effect=ProtocolError('broken read'))
        client = self.make_client([response])
        with self.assertRaises(ProtocolError):
            client.search_page('attributes', {})
        self.assertTrue(response.closed and response.released)


if __name__ == "__main__":
    unittest.main()
