"""Translate analyst options into a bounded MISP restSearch request."""
import re
import uuid


class FilterError(ValueError):
    """Static messages only: never echo a user's search or an API response."""


def _option(command, name):
    value = getattr(command, name, None)
    if value is None or value == '*':
        return None
    value = str(value).strip()
    if not value or len(value) > 2048 or any(ord(char) < 32 for char in value):
        raise FilterError('Use a nonempty filter or * for any.')
    return value


def _list(value):
    parts = list(dict.fromkeys(item.strip() for item in value.split(',')))
    if len(parts) > 32 or any(not item or item == '*' or len(item) > 255 for item in parts):
        raise FilterError('Use up to 32 comma-separated entries, or * alone.')
    return parts if len(parts) > 1 else parts[0]


def _flag(value):
    flags = {'true': 1, '1': 1, 'false': 0, '0': 0}
    if value.lower() not in flags:
        raise FilterError('Choose true, false or * for IDS, publication and warning-list filters.')
    return flags[value.lower()]


def _time(value):
    if re.fullmatch(r'[1-9][0-9]{0,5}[mhd]', value):
        return value
    parts = [part.strip() for part in value.split(',')]
    if len(parts) <= 2 and all(re.fullmatch(r'[1-9][0-9]{0,9}', p) for p in parts):
        if len(parts) == 1:
            return parts[0]
        if int(parts[0]) <= int(parts[1]):
            return parts
    raise FilterError('Use a duration (30m, 12h, 7d), Unix seconds or an ordered start,end in Unix seconds.')


def search_filters(command, enrichment=False):
    filters = {}
    if not enrichment:
        for key in ('value', 'eventid', 'uuid', 'ioc_type'):
            value = _option(command, key)
            if value is None:
                continue
            if key == 'uuid' or (key == 'eventid' and not re.fullmatch(r'[1-9][0-9]{0,18}', value)):
                try:
                    value = str(uuid.UUID(value))
                except ValueError:
                    raise FilterError('Use a MISP UUID or a positive numeric event ID.') from None
            if key == 'ioc_type':
                filters['type'] = _list(value)
            else:
                filters[key] = value
    for key in ('category', 'tags'):
        value = _option(command, key)
        if value is not None:
            filters[key] = _list(value)
    for key in ('last', 'publish_timestamp', 'timestamp'):
        value = _option(command, key)
        if value is not None:
            filters[key] = _time(value)
    if 'last' in filters and 'publish_timestamp' in filters:
        raise FilterError('Choose either last or publish_timestamp, not both.')
    for key in ('to_ids', 'published'):
        value = _option(command, key)
        if value is not None:
            filters[key] = _flag(value)
    warning = _option(command, 'warninglist')
    if warning is not None:
        filters['enforceWarninglist'] = bool(_flag(warning))
    if filters.get('to_ids') == 1:
        if filters.get('enforceWarninglist') is False:
            raise FilterError('IDS-only searches require warning lists. Use warninglist=true or omit it.')
        filters['enforceWarninglist'] = True
    if not enrichment and command.resource == 'events' and (
            'to_ids' in filters or filters.get('enforceWarninglist')):
        raise FilterError('Use Indicators for IDS or warning-list filtering. Events contain full context.')
    return filters
