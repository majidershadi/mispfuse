"""Read-only MISP42 saved-search inventory; never silently rewrite SPL.

Reports workflow requirements, not automatic parity. Does not export credentials
or full search strings, which can contain inline sensitive values.
"""
import argparse
import configparser
import json
from pathlib import Path
import re

COMMANDS = {
    'mispgetioc': 'attribute_retrieval', 'mispgetevent': 'event_retrieval',
    'mispfetch': 'dynamic_retrieval', 'mispsearch': 'enrichment',
    'mispgetattribute': 'attribute_detail', 'misprest': 'custom_rest',
    'mispcollect': 'historical_collection', 'mispsight': 'historical_sightings',
}


def inventory(path):
    parser = configparser.RawConfigParser(interpolation=None, strict=False)
    parser.read(path, encoding='utf-8-sig')
    output = []
    for name in parser.sections():
        stanza = dict(parser.items(name))
        search = stanza.get('search', '')
        used = [command for command in COMMANDS
                if re.search(r'(?i)(?:^|\|)\s*' + command + r'\b', search)]
        actions = [key for key, value in stanza.items()
                   if key in ('action.misp_alert_create_event', 'action.misp_alert_sighting')
                   and value.strip().lower() in ('1', 'true')]
        if not used and not actions:
            continue
        blockers = []
        if 'misprest' in used:
            blockers.append('Review endpoint, method, permissions and side effects manually.')
        if re.search(r'(?i)\b(outputlookup|inputlookup)\b', search):
            blockers.append('Inventory lookup destination, readers, permissions and refresh semantics.')
        if any(x in search for x in ('json_request', 'misp_http_body', 'prefix=', 'pipesplit=')):
            blockers.append('Advanced options and output schema require explicit translation.')
        if actions:
            blockers.append('Validate action payload, grouping, publication and duplicate handling.')
        output.append({
            'name': name, 'commands': used,
            'workflows': [COMMANDS[c] for c in used], 'alert_actions': actions,
            'enabled': stanza.get('disabled', '0').lower() not in ('1', 'true'),
            'scheduled': stanza.get('is_scheduled', '0').lower() in ('1', 'true'),
            'review_required': blockers,
            'cutover': 'blocked_pending_side_by_side_validation',
        })
    return {'source_file': Path(path).name, 'items': output,
            'notice': 'Static heuristic inventory. Macros, nested SPL and external dependencies need manual review. No source configuration was modified.'}


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('savedsearches', type=Path)
    args = cli.parse_args()
    if not args.savedsearches.is_file():
        cli.error('savedsearches file not found')
    print(json.dumps(inventory(args.savedsearches), indent=2))
