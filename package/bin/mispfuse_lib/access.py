"""Fail-closed authorization for the new SOC commands."""
import json
import re


class AccessDenied(Exception):
    pass


def authorize(service, account, action='read'):
    if action not in ('read', 'contribute', 'publish', 'collect'):
        raise AccessDenied('Unsupported operation.')
    if not isinstance(account, str) or not re.fullmatch(r'[A-Za-z]\w{0,49}', account):
        raise AccessDenied('Invalid account name.')
    try:
        response = service.get('authentication/current-context', output_mode='json')
        context = json.loads(response.body.read())['entry'][0]['content']
        capabilities = context.get('capabilities', [])
        roles = context.get('roles', [])
        if 'mispfuse_' + action not in capabilities:
            raise AccessDenied('Required MISPFuse capability is not granted.')
        policy = service.confs['mispfuse_access'][account].content
        allowed = {x.strip() for x in policy.get(action + '_roles', '').split(',') if x.strip()}
        if not allowed.intersection(roles):
            raise AccessDenied('This account is not permitted for this operation.')
    except AccessDenied:
        raise
    except Exception:
        raise AccessDenied('Unable to verify MISPFuse account permissions.') from None


def authorized_client(command, action='read'):
    authorize(command.service, command.account, action)
    if action == 'read':
        from .read_gateway import ReadClient
        return ReadClient(command.service, command.account)
    return configured_client(command.metadata.searchinfo.session_key, command.account)


def configured_client(session_key, account_name):
    from . import config
    from .client import MispClient
    account = config.get_account(session_key, account_name)
    return MispClient(account['misp_url'], account['misp_key'],
                      verify_ssl=account['verify_ssl'],
                      proxies=config.get_proxies(session_key))
