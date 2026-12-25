"""SPL adapters: explicit status record alongside bounded data records."""
import json

from .access import AccessDenied, authorized_client
from .intelligence import ReadLimits, enrich, retrieve
from .search_filters import FilterError, search_filters


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def status_record(result, account):
    return {'mispfuse_record_type': 'status', 'mispfuse_account': account,
            'mispfuse_status': result.status, 'mispfuse_reason': result.reason,
            'mispfuse_count': len(result.records), 'mispfuse_pages': result.pages,
            'mispfuse_response_bytes': result.response_bytes}


def execute(command, rows=None):
    # SCP2's CSV header is inferred from the first row. Declare the union on
    # every row so later terminal status fields are not silently discarded.
    fields = ('mispfuse_record_type', 'mispfuse_account', 'mispfuse_status',
              'mispfuse_reason', 'mispfuse_count', 'mispfuse_pages',
              'mispfuse_response_bytes', 'mispfuse_uuid', 'mispfuse_event_uuid',
              'mispfuse_type', 'mispfuse_value', 'mispfuse_event_info',
              'mispfuse_category', 'mispfuse_tags', 'mispfuse_to_ids',
              'mispfuse_event_id', 'mispfuse_published', 'mispfuse_timestamp',
              'mispfuse_publish_timestamp', 'mispfuse_lookup_status', 'mispfuse_match_count',
              'mispfuse_context', 'mispfuse_source', 'mispfuse_lookups', '_raw')
    for record in _execute(command, rows):
        yield dict(dict.fromkeys(fields), **record)


def _execute(command, rows=None):
    """Always emit a separately identifiable terminal status, even on setup failure."""
    try:
        filters = search_filters(command, enrichment=rows is not None)
        client = authorized_client(command)
        limits = ReadLimits(max_records=int(command.maxrecords))
        if rows is None:
            result = retrieve(client, command.account, command.resource, filters, limits)
            for record in result.records:
                data = record['data']
                event = data if command.resource == 'events' else data.get('Event', {})
                tags = [t['name'] for obj in (data, event) for t in (obj.get('Tag') or [])
                        if isinstance(t, dict) and isinstance(t.get('name'), str)]
                yield {'mispfuse_record_type': 'data', 'mispfuse_account': record['account'],
                       'mispfuse_uuid': record['uuid'], 'mispfuse_event_uuid': record['event_uuid'],
                       'mispfuse_type': data.get('type'), 'mispfuse_value': data.get('value'),
                       'mispfuse_event_info': event.get('info'),
                       'mispfuse_event_id': data.get('event_id') or event.get('id'),
                       'mispfuse_category': data.get('category'), 'mispfuse_tags': list(dict.fromkeys(tags)),
                       'mispfuse_to_ids': data.get('to_ids'), 'mispfuse_published': event.get('published'),
                       'mispfuse_timestamp': data.get('timestamp'),
                       'mispfuse_publish_timestamp': event.get('publish_timestamp'),
                       'mispfuse_context': _json(data), '_raw': _json(record)}
        else:
            result = enrich(client, command.account, rows, command.field,
                            command.ioc_type, limits, filters=filters)
            for envelope in result.records:
                # Explicit JSON envelope preserves even reserved-name source fields.
                yield {'mispfuse_record_type': 'enrichment', 'mispfuse_account': command.account,
                       'mispfuse_lookup_status': [item['status'] for item in envelope['lookups']],
                       'mispfuse_match_count': sum(len(item['matches']) for item in envelope['lookups']),
                       'mispfuse_source': _json(envelope['source']),
                       'mispfuse_lookups': _json(envelope['lookups']), '_raw': _json(envelope)}
        if getattr(command, '_input_stop', None):
            result.status, result.reason = 'partial', command._input_stop
        yield status_record(result, command.account)
        if result.status != 'complete':
            command.write_warning('MISPFuse incomplete: ' + result.reason)
    except FilterError as exc:
        yield {'mispfuse_record_type': 'status', 'mispfuse_status': 'error',
               'mispfuse_reason': 'invalid_filter', 'mispfuse_account': command.account}
        command.write_error('MISPFuse: ' + str(exc))
    except AccessDenied:
        yield {'mispfuse_record_type': 'status', 'mispfuse_status': 'error',
               'mispfuse_reason': 'access_denied'}
        command.write_error('MISPFuse access denied. Ask an administrator to check capabilities and account policy.')
    except Exception:
        # Do not serialize exception strings from Splunk or transport libraries.
        yield {'mispfuse_record_type': 'status', 'mispfuse_status': 'error',
               'mispfuse_reason': 'setup_or_input_error'}
        command.write_error('MISPFuse setup/input failed. Check account configuration and command options.')
