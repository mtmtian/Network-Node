"""Compose only our own generated node blocks with the shared daily rules.

Source YAML is rendered afresh in a private temporary directory, never read from
distribution copies. This is a section composer, not a general YAML parser.
"""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from client_output import atomic_write, write_outputs
from client_policy import adapt_config, protect_lightpanda
from aggregate_daily import daily_sections, OVERSEAS_DNS, X_SUFFIXES
from aggregate_balanced import (
    sections as balanced_sections, additional_google_web_rules, google_ai_rules, google_web_rules,
    STUDIO_BACKENDS,
)
from client_snapshot import (
    AUTO, CLIENTS, SENSITIVE, SOCIAL, SOCIAL_AUTO, SOCIAL_MANUAL, TRADING, TRADING_AUTO, TRADING_MANUAL, snapshot_nodes,
)
from node_identity import (
    ROLE_MANUAL_ONLY, ROLE_SENSITIVE, ROLE_SOCIAL, ROLE_TRADING, check_servers, node_verified, parse_node, server_alias,
    source_identity,
)
from sensitive_policy import domain_rules, app_rules
from ordinary_policy import TRADING_DATA, ordinary_rules, ordinary_providers
from profile_lock import profile_lock
from settings import DEVICE, NAME, load_settings, validate

CORE = Path(__file__).resolve().parent
AI = '🤖 AI / Meta 服务'
GOOGLE_AI = '✨ Google AI'
MANUAL = '🔧 手动选择'
OVERSEAS = '🌐 普通海外'
SOCIAL_SERVICES = {'youtube', 'telegram', 'threads', 'x'}
CN = '🇨🇳 国内流量'
APPLE = '🍎 Apple 基础服务'
ADS = '🛑 屏蔽流量'
META_DOMAINS = ('facebook.com', 'facebook.net', 'fb.com', 'fb.me', 'fbcdn.net',
                'fbsbx.com', 'instagram.com', 'cdninstagram.com', 'whatsapp.com',
                'whatsapp.net', 'wa.me', 'messenger.com', 'meta.com', 'meta.ai')
BUSINESS_DOMAINS = ('tiktok.com', 'tiktokshop.com', 'tiktokglobalshop.com', 'tiktokglobalshopv.com',
                    'line.biz', 'linemyshop.com', 'lineshoppingseller.com', 'brightline.tv')
DNS = {
    AI: ('1.1.1.1', '1.0.0.1'),
    # Two operators race in parallel, so one being unreachable from the exit no longer stalls each lookup.
    SENSITIVE: ('9.9.9.9', '149.112.112.112', '185.222.222.222', '45.11.45.11'),
    CN: ('223.5.5.5', '120.53.53.53'),
}


GOOGLE_EXIT = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}/(?:Reality|CDN)')
NODE_REF = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}/(?:Reality|HY2|AnyTLS|CDN)')
# Automatic dedicated pools stay on the named server; other protocols remain manual choices.
DEDICATED_AUTO_PROTOCOLS = ('Reality', 'HY2')


def dedicated_pool(fields, first, target):
    """The named node, then the server's other automatic protocol, each only when present and verified."""
    alias = first.partition('/')[0]
    pool = [name for name in dict.fromkeys([first, *(f'{alias}/{p}' for p in DEDICATED_AUTO_PROTOCOLS)])
            if name.partition('/')[2] in DEDICATED_AUTO_PROTOCOLS and name in fields
            and node_verified(fields[name], target)]
    if first not in pool:
        raise ValueError('交易与社媒的首选节点必须是主配置中已校验服务器证书的 Reality 或 HY2')
    return pool


def dedicated_social_proxy(sensitive, social_proxy):
    """A social pool borrowing a sensitive alias leaves that server in its original role."""
    if social_proxy and server_alias(social_proxy) not in {server_alias(node) for node in sensitive}:
        return social_proxy
    return None


def server_roles(sensitive, trading_proxy, social_proxy, manual_only_sources):
    """One isolation role per alias. Only pass dedicated servers for trading and social."""
    roles = {}
    for role, aliases in ((ROLE_SENSITIVE, map(server_alias, sensitive)),
                          (ROLE_TRADING, [server_alias(trading_proxy)] if trading_proxy else []),
                          (ROLE_SOCIAL, [server_alias(social_proxy)] if social_proxy else []),
                          (ROLE_MANUAL_ONLY, manual_only_sources)):
        for alias in aliases:
            if roles.setdefault(alias, role) != role:
                raise ValueError(f'服务器 {alias} 不能同时承担{roles[alias]}与{role}两种用途')
    return roles


TRADING_CLIENT_PATHS = (
    '/Applications/TradingView.app/Contents/MacOS/TradingView',
    '/Applications/TradingView.app/Contents/Frameworks/TradingView Helper.app/Contents/MacOS/TradingView Helper',
    '/Applications/IBKR Desktop/IBKR Desktop.app/Contents/MacOS/JavaApplicationStub',
    '/Applications/IBKR Desktop/.install4j/jre.bundle/Contents/Home/bin/java',
    '/Applications/IBKR Desktop/lib/qt/Frameworks/QtWebEngineCore.framework/Versions/A/Helpers/'
    'QtWebEngineProcess.app/Contents/MacOS/QtWebEngineProcess',
)


def trading_app_rules(target, device, group):
    """Mihomo only: send trading-client connections that carry no host name to the trading group.

    Mihomo parses every parenthesis in a logic payload, so the regex has no comma and only
    one balanced group. Stash gets no process rule; its docs do not say PROCESS-NAME works
    inside AND or how an empty host matches, so it relies on the domain rules alone.
    """
    if target != 'mihomo' or device != 'mac':
        return ''
    executables = '|'.join(path.replace('.', r'\.') for path in TRADING_CLIENT_PATHS)
    regex = rf'^(?:/Users/[^/]+)?(?:{executables})$'
    return f'  - AND,((PROCESS-PATH-REGEX,{regex}),(NOT,((DOMAIN-REGEX,.)))),{group}\n'


def quote(value):
    return json.dumps(value, ensure_ascii=False)


def load_plan(root, profile):
    if not NAME.fullmatch(profile):
        raise ValueError('汇总 profile 名称无效')
    path = root / 'profiles' / profile / 'aggregate.json'
    try:
        plan = json.loads(path.read_text())
    except (OSError, ValueError):
        raise ValueError('无法读取汇总 profile 的 aggregate.json（未显示内容）') from None
    if not isinstance(plan, dict):
        raise ValueError('汇总计划必须是对象')
    main_policy = plan.pop('mihomo_main_policy', 'strict')
    if main_policy not in ('strict', 'daily', 'balanced'):
        raise ValueError('mihomo_main_policy 必须为 strict/daily/balanced')
    split = plan.pop('mihomo_google_ai_exits', None)
    if split is not None and (
            'mihomo_agy_proxy' in plan or main_policy == 'strict'
            or not isinstance(split, dict) or set(split) != {'agy', 'default'}
            or not all(isinstance(n, str) and GOOGLE_EXIT.fullmatch(n) for n in split.values())):
        raise ValueError('mihomo_google_ai_exits 需要 daily/balanced、agy/default 两个明确节点，且不能与 mihomo_agy_proxy 并用')
    agy_proxy = plan.pop('mihomo_agy_proxy', None)
    if agy_proxy is not None and (not isinstance(agy_proxy, str)
                                  or not GOOGLE_EXIT.fullmatch(agy_proxy)
                                  or not isinstance(plan.get('sensitive'), list)
                                  or agy_proxy not in plan.get('sensitive', [])):
        raise ValueError('mihomo_agy_proxy 必须是 sensitive 清单中的节点')
    if agy_proxy is not None and main_policy == 'strict':
        raise ValueError('mihomo_agy_proxy 仅支持 daily/balanced 主策略')
    stash_proxy = plan.pop('stash_google_ai_proxy', None)
    if stash_proxy is not None and (not isinstance(stash_proxy, str) or not GOOGLE_EXIT.fullmatch(stash_proxy)):
        raise ValueError('stash_google_ai_proxy 必须指定一个 Reality 或 CDN 节点')
    google_select = plan.pop('google_ai_select', False)
    if not isinstance(google_select, bool) or (google_select and not (split or agy_proxy or stash_proxy)):
        raise ValueError('google_ai_select 必须为布尔值，启用时需要至少一个 Google AI 网页出口')
    standalone = plan.pop('standalone', False)
    if not isinstance(standalone, bool):
        raise ValueError('standalone 必须为布尔值')
    trading = plan.pop('trading_proxy', None)
    if trading is not None and (not isinstance(trading, str) or not NODE_REF.fullmatch(trading)):
        raise ValueError('trading_proxy 必须指定一个服务器别名/协议节点')
    if trading is not None and not trading.endswith('/Reality'):
        raise ValueError('交易主备固定为同机 Reality → 已校验 HY2，trading_proxy 必须指定 Reality 节点')
    social = plan.pop('social_services', [])
    if isinstance(social, list) and 'grok' in social:
        raise ValueError('grok 已移除：Grok 专用域名走 AI，x.com 上的 Grok 跟随 X')
    if (not isinstance(social, list)
            or any(not isinstance(name, str) or name not in SOCIAL_SERVICES for name in social)
            or len(social) != len(set(social))):
        raise ValueError('social_services 只接受不重复的 youtube、telegram、threads、x')
    if social and trading is None:
        raise ValueError('社媒分流需要指定 trading_proxy')
    alternatives = plan.pop('trading_manual_alternatives', False)
    if not isinstance(alternatives, bool) or (alternatives and not trading):
        raise ValueError('交易备选协议需要 trading_proxy 和布尔开关')
    if 'social_protocol' in plan:
        raise ValueError('social_protocol 已移除：社媒必须用 social_proxy 指定独立于交易的服务器')
    social_proxy = plan.pop('social_proxy', None)
    if social_proxy is not None and (not social or not isinstance(social_proxy, str)
                                     or not NODE_REF.fullmatch(social_proxy)):
        raise ValueError('social_proxy 需要服务器别名/协议节点与已启用的社媒分流')
    if social_proxy is not None and not social_proxy.endswith(('/Reality', '/HY2')):
        raise ValueError('社媒自动组只含已校验的 Reality、HY2，social_proxy 必须指定 Reality 或 HY2 节点')
    if social and (social_proxy is None or social_proxy.partition('/')[0] == trading.partition('/')[0]):
        raise ValueError('社媒必须用 social_proxy 指定独立于 trading_proxy 的服务器，不能与交易共用')
    manual_only = plan.pop('manual_only_sources', [])
    if (not isinstance(manual_only, list)
            or any(not isinstance(name, str) or not NAME.fullmatch(name) for name in manual_only)
            or len(manual_only) != len(set(manual_only))):
        raise ValueError('manual_only_sources 只接受不重复的服务器别名')
    google_follow = plan.pop('google_ai_follow_sensitive', False)
    if not isinstance(google_follow, bool) or (google_follow and (split or agy_proxy or stash_proxy or google_select)):
        raise ValueError('google_ai_follow_sensitive 必须为布尔值，且不能与 Google AI 指定出口或选择组并用')
    # Absent keeps each policy's own default; true sends MATCH to 🌐 普通海外 everywhere. A key that is there must be a boolean.
    unmatched_overseas = None
    if 'unmatched_overseas' in plan:
        unmatched_overseas = plan.pop('unmatched_overseas')
        if not isinstance(unmatched_overseas, bool):
            raise ValueError('unmatched_overseas 必须为布尔值')
    if unmatched_overseas is False and main_policy != 'strict':
        raise ValueError('unmatched_overseas 为 false 时不能使用 daily/balanced：这两种主策略的未匹配流量固定走 🌐 普通海外')
    shared = {'sources', 'sensitive', 'credential_identity'}
    legacy = {'sources', 'sensitive', 'devices', 'client'}
    snapshot = {'snapshot', 'sensitive'}
    if not isinstance(plan, dict) or set(plan) not in (shared, legacy, snapshot):
        raise ValueError('aggregate.json 需要 sources、sensitive、credential_identity；也接受旧版 devices/client 格式')
    if set(plan) == snapshot:
        if manual_only:
            raise ValueError('manual_only_sources 需要 sources 中的服务器')
        if trading is not None:
            raise ValueError('trading_proxy 需要 sources 中的独立交易服务器')
        if plan['snapshot'] != 'nodes.json':
            raise ValueError('快照必须引用 profile 内的 nodes.json')
        sensitive = plan['sensitive']
        if (not isinstance(sensitive, list) or not sensitive
                or any(not isinstance(name, str) or not name for name in sensitive)
                or len(set(sensitive)) != len(sensitive)):
            raise ValueError('快照敏感主备列表无效')
        return plan | {'sources': [], 'devices': ['shared'], 'credential_identity': 'shared',
                       'standalone': standalone, 'mihomo_main_policy': main_policy,
                       'mihomo_agy_proxy': agy_proxy, 'mihomo_google_ai_exits': split,
                       'stash_google_ai_proxy': stash_proxy, 'google_ai_select': google_select,
                       'google_ai_follow_sensitive': google_follow, 'unmatched_overseas': unmatched_overseas,
                       'trading_proxy': None, 'social_services': []}
    if set(plan) == shared:
        identity = plan['credential_identity']
        if not isinstance(identity, str) or not DEVICE.fullmatch(identity):
            raise ValueError('credential_identity 必须是已有的有效凭据身份')
        plan['devices'] = [identity]
    elif plan['client'] not in ('stash', 'mihomo'):
        raise ValueError('client 必须为 stash/mihomo')
    if standalone and 'credential_identity' not in plan:
        raise ValueError('单服务器输出需要共享身份计划')
    if main_policy != 'strict' and 'credential_identity' not in plan:
        raise ValueError('mihomo_main_policy daily/balanced 需要共享身份计划')
    plan['mihomo_main_policy'] = main_policy
    plan['standalone'] = standalone
    plan['mihomo_agy_proxy'] = agy_proxy
    plan['mihomo_google_ai_exits'] = split
    plan['stash_google_ai_proxy'] = stash_proxy
    plan['google_ai_select'] = google_select
    plan['google_ai_follow_sensitive'] = google_follow
    plan['unmatched_overseas'] = unmatched_overseas
    plan['trading_proxy'] = trading
    plan['social_proxy'] = social_proxy
    plan['trading_manual_alternatives'] = alternatives
    plan['manual_only_sources'] = manual_only
    plan['social_services'] = social
    devices = plan['devices']
    if (not isinstance(devices, list) or not devices
            or any(not isinstance(d, str) or not DEVICE.fullmatch(d) for d in devices)
            or len(devices) != len(set(devices))):
        raise ValueError('devices 必须是非空且不重复的有效设备名列表')
    sources = plan['sources']
    if not isinstance(sources, list) or not sources:
        raise ValueError('sources 不能为空')
    names, profiles = set(), set()
    for source in sources:
        if (not isinstance(source, dict) or set(source) != {'profile', 'name'}
                or any(not isinstance(v, str) or not NAME.fullmatch(v) for v in source.values())):
            raise ValueError('每个 source 需要有效的 profile 和 name')
        if source['name'] in names or source['profile'] in profiles or source['profile'] == profile:
            raise ValueError('source 别名/profile 不得重复，也不能引用汇总 profile 自身')
        names.add(source['name'])
        profiles.add(source['profile'])
    sensitive = plan['sensitive']
    if (not isinstance(sensitive, list) or not sensitive
            or any(not isinstance(n, str) or '/' not in n or n.split('/')[0] not in names
                   or n.split('/', 1)[1] not in ('Reality', 'CDN') for n in sensitive)
            or len(set(sensitive)) != len(sensitive)):
        raise ValueError('sensitive 必须按优先顺序列出 source 别名/Reality 或 source 别名/CDN')
    if trading:
        aliases = {server_alias(n) for n in (trading, social_proxy) if n}
        if aliases - names:
            raise ValueError('交易与社媒服务器必须在 sources 中')
        if server_alias(trading) in {server_alias(n) for n in sensitive}:
            raise ValueError('交易服务器必须独立于敏感服务')
        if any(n and server_alias(n) in aliases for n in (*(split or {}).values(), stash_proxy, agy_proxy)):
            raise ValueError('交易与社媒服务器必须独立于 Google AI 指定出口')
    pinned = [*sensitive, *(split or {}).values(), stash_proxy, agy_proxy, trading, social_proxy]
    if set(manual_only) - names or any(n and n.partition('/')[0] in manual_only for n in pinned):
        raise ValueError('手动服务器必须存在，且不能用作指定出口')
    return plan


def node_blocks(text, alias):
    """Accept only the generator's known section and node-name contract."""
    try:
        section = text.split('\nproxies:\n', 1)[1].split('\nproxy-groups:\n', 1)[0]
    except IndexError:
        raise ValueError('节点生成器输出结构改变，已停止汇总') from None
    matches = list(re.finditer(r'^  - name: "US-([A-Za-z0-9-]+)"\n', section, re.M))
    if not matches or section[:matches[0].start()].strip():
        raise ValueError('节点生成器未提供可识别节点')
    result = {}
    for i, match in enumerate(matches):
        protocol = match[1]
        if protocol not in ('Reality', 'HY2', 'AnyTLS', 'CDN', 'Reality-WARP'):
            raise ValueError('节点类型尚未纳入汇总策略')
        name = f'{alias}/{protocol}'
        if name in result:
            raise ValueError('生成器返回重复节点名称')
        end = matches[i + 1].start() if i + 1 < len(matches) else len(section)
        body = section[match.end():end].rstrip()
        result[name] = f'  - name: {quote(name)}\n{body}\n'
    return result


def collect_nodes(root, plan, target):
    """Rendered nodes per device, and per source alias what its own settings say about its server (never printed)."""
    nodes = {device: {} for device in plan['devices']}
    claims = {}
    with tempfile.TemporaryDirectory(prefix='network-node-aggregate-') as tmp:
        sources = []
        # generate() holds all source locks across both client renders.
        for source in plan['sources']:
            state = root / 'profiles' / source['profile']
            settings = load_settings(state)
            settings['CLIENT_TARGET'] = target
            validate(settings)
            if settings.get('CLIENT_CONFIG_ENABLE', 'true') == 'false':
                continue
            fingerprint = tuple((state / name).read_bytes() for name in ('deploy.conf', '.secrets.env'))
            claims[source['name']] = source_identity(settings)
            prefix = settings.get('CLIENT_FILE_PREFIX', '').strip() or source['profile']
            for device in set(settings.get('DEVICES', 'mac iphone').split()) & nodes.keys():
                directory = Path(tmp) / source['name'] / device
                env = os.environ | {
                    'NETWORK_NODE_ROOT': str(root), 'NETWORK_NODE_STATE_DIR': str(state),
                    'NETWORK_NODE_PROFILE': source['profile'], 'NETWORK_NODE_CLIENTS_DIR': str(directory),
                }
                try:
                    run = subprocess.run([sys.executable, str(CORE / 'gen-clash.py'),
                                          '--client', target, '--identity', device],
                                         env=env, capture_output=True, text=True, timeout=60)
                except subprocess.TimeoutExpired:
                    raise ValueError(f"源 profile {source['profile']} 生成超时；已保留旧汇总文件") from None
                if run.returncode:
                    # Never relay unexpected generator tracebacks containing local state.
                    raise ValueError(f"源 profile {source['profile']} 生成失败；请用 node.py validate 检查")
                text = (directory / target / f'{prefix}.yaml').read_text()
                nodes[device].update(node_blocks(text, source['name']))
            sources.append((state, fingerprint))
        for state, fingerprint in sources:
            if fingerprint != tuple((state / name).read_bytes() for name in ('deploy.conf', '.secrets.env')):
                raise ValueError('源 profile 在生成期间发生变化，请重新汇总')
    for device, available in nodes.items():
        if not available or any(name not in available for name in plan['sensitive']):
            raise ValueError(f'{device} 缺少指定的敏感服务主线/备用线，已保留旧汇总文件')
    return nodes, claims


def group(name, kind, proxies, target, *, hidden=False):
    if not proxies:
        raise ValueError('禁止生成空策略组，避免客户端将它视为直连')
    text = f'  - name: {quote(name)}\n    type: {kind}\n'
    if hidden:
        text += '    hidden: true\n'
    if kind != 'select':
        text += f'    interval: {60 if kind == "fallback" else 300}\n    lazy: false\n'
        if target == 'mihomo':
            text += '    url: https://www.gstatic.com/generate_204\n'
            if kind == 'url-test':
                text += '    tolerance: 50\n'
    return text + '    proxies:\n' + ''.join(f'      - {quote(n)}\n' for n in proxies) + '\n'


def groups(nodes, sensitive, target, *, daily=False, google_default=None, trading_proxy=None,
           social_proxy=None, manual_only_sources=(), standalone=False, all_nodes=None, claims=None):
    """`all_nodes` is every node of the main config, including those the dedicated servers drop from `nodes`.

    `claims` maps each source alias to the server identity its own profile settings add to its nodes.
    """
    fields = {name: parse_node(block) for name, block in {**(all_nodes or {}), **nodes}.items()}
    # Dedicated trading/social servers stay out of the shared auto and Google AI groups.
    social_server = dedicated_social_proxy(sensitive, social_proxy)
    dedicated_aliases = {server_alias(p) for p in (trading_proxy, social_server) if p} | set(manual_only_sources)
    general_nodes = [name for name in nodes if server_alias(name) not in dedicated_aliases]
    # Servers kept for sensitive traffic never join the latency pool, whole; a standalone file has only its own server.
    reserved = set() if standalone else {server_alias(n) for n in sensitive}
    auto = check_servers(fields, server_roles(sensitive, trading_proxy, social_server, manual_only_sources),
                         general_nodes, sensitive, reserved, target, daily=daily, claims=claims)
    selections = [(AI, [SENSITIVE])]
    dedicated = []
    if google_default is not None:
        other_nodes = [name for name in general_nodes if name != google_default and GOOGLE_EXIT.fullmatch(name)]
        selections.append((GOOGLE_AI, [google_default, *other_nodes]))
    if trading_proxy:
        pool = dedicated_pool(fields, trading_proxy, target)
        selections.append((TRADING, [TRADING_AUTO, MANUAL]))
        dedicated.append((TRADING_AUTO, 'fallback', pool))
    if social_proxy:
        pool = dedicated_pool(fields, social_proxy, target)
        selections.append((SOCIAL, [SOCIAL_AUTO, MANUAL]))
        dedicated.append((SOCIAL_AUTO, 'url-test', pool))
    selections.extend([(OVERSEAS, [AUTO, SENSITIVE, MANUAL]), (CN, ['DIRECT', SENSITIVE, MANUAL]),
                       (APPLE, ['DIRECT', OVERSEAS, SENSITIVE] if daily else [SENSITIVE, MANUAL]),
                       (ADS, ['REJECT', SENSITIVE, MANUAL, 'DIRECT'])])
    return ('proxy-groups:\n' + ''.join(group(n, 'select', options, target) for n, options in selections)
            + group(SENSITIVE, 'select' if daily else 'fallback', sensitive, target)
            + group(AUTO, 'url-test', auto, target)
            + group(MANUAL, 'select', nodes, target)
            + ''.join(group(n, kind, members, target, hidden=True) for n, kind, members in dedicated))


def dns_policy(rules, *, daily=False, general_dns=None, pinned_google_ai=False):
    """Route resolver endpoints through the same sensitive or domestic policy."""
    policies = {}
    social_dns = dict.fromkeys(X_SUFFIXES, AI if daily else None)
    policies_used = (AI, SENSITIVE, OVERSEAS, APPLE) if daily else (
        (AI, SENSITIVE, OVERSEAS) if general_dns else (AI, SENSITIVE))
    for line in rules.splitlines():
        if not line.startswith('  - '):
            continue
        fields = line[4:].split(',')
        if len(fields) < 3:
            continue
        policy = fields[2]
        if policy == TRADING:
            policy = OVERSEAS
        elif policy == SOCIAL:
            policy = social_dns.get(fields[1], OVERSEAS)
        if policy not in policies_used:
            continue
        if fields[0] == 'DOMAIN':
            policies[fields[1]] = policy
        elif fields[0] == 'DOMAIN-SUFFIX':
            policies['+.' + fields[1]] = policy
    # Sensitive sets precede CN when a domain belongs to more than one set.
    policies['geosite:category-ai-!cn'] = AI
    for name in ('facebook', 'instagram', 'whatsapp'):
        policies['geosite:' + name] = AI
    policies['geosite:apple-cn'] = CN
    policies['geosite:cn'] = CN
    if daily:
        policies['geosite:icloud'] = CN
        if pinned_google_ai:
            policies['geminiweb-pa.clients6.google.com'] = AI
    resolvers = DNS | ({OVERSEAS: OVERSEAS_DNS, APPLE: DNS[CN]} if daily else {})
    if general_dns:
        resolvers[OVERSEAS] = general_dns
    return '  nameserver-policy:\n' + ''.join(
        f'    {quote(domain)}: ' + quote([f'https://{ip}/dns-query' for ip in resolvers[policy]]) + '\n'
        for domain, policy in policies.items())


def compose(profile, device, target, nodes, sensitive, *, main_policy='strict', agy_proxy=None, split=None,
            stash_proxy=None, google_select=False, trading_proxy=None, social_services=(), social_proxy=None, manual_only_sources=(),
            google_follow=False, unmatched_overseas=None, standalone=False, all_nodes=None, claims=None):
    daily = target == 'mihomo' and main_policy == 'daily'
    balanced = target == 'mihomo' and main_policy == 'balanced'
    # Mihomo builds its Google AI rules from google_proxy under daily and balanced, and in every policy once Google AI follows sensitive.
    mihomo_google = daily or balanced or (target == 'mihomo' and google_follow)
    if agy_proxy is not None and (agy_proxy not in nodes or agy_proxy not in sensitive):
        raise ValueError('指定的 agy 节点不在主配置敏感节点中')
    if split and any(n not in nodes for n in split.values()):
        raise ValueError('mihomo_google_ai_exits 指定的节点不在主配置中')
    google_proxy = split['default'] if split else agy_proxy
    if stash_proxy is not None and stash_proxy not in nodes:
        raise ValueError('stash_google_ai_proxy 指定的节点不在 Stash 主配置中')
    if google_follow:
        # Keep every Google AI pin, login and backend rule, but target the AI group so it follows the sensitive choice.
        # Stash keeps its static rule set; every Mihomo policy builds its own from google_proxy, agy process rules included.
        google_proxy = AI
        stash_proxy = None if target == 'mihomo' else AI
    google_default = (google_proxy if mihomo_google else stash_proxy) if google_select else None
    general_dns = OVERSEAS_DNS + DNS[AI] if balanced else None
    template = (CORE / 'client.yaml.tmpl').read_text()
    rule_template = (CORE / 'aggregate-rules.yaml.tmpl').read_text()
    revision_files = ('sensitive_policy.py', 'sensitive-services.json', 'ordinary_policy.py',
                      'ordinary-services.json', 'trading-services.json', 'ordinary-rulesets.json', 'client_policy.py',
                      'aggregate_daily.py', 'aggregate_balanced.py', 'node_identity.py')
    revision = hashlib.sha256(template.encode() + rule_template.encode() + Path(__file__).read_bytes()
                              + b''.join((CORE / f).read_bytes() for f in revision_files)).hexdigest()[:12]
    values = {name: '' for name in re.findall(r'\{([A-Z0-9_]+)\}', template)}
    values.update(DEVICE=device, PROFILE_OWNER=profile, TARGET_LABEL=target,
                  STRICT_LABEL=str(not (daily or balanced)).lower(), TEMPLATE_REVISION=revision,
                  SERVER_LABEL='Aggregate; per-server credentials remain in source profiles',
                  DNS_FOLLOW_RULE='  follow-rule: true' if target == 'stash' else '  respect-rules: true')
    # Share client transport/header and provider definitions with single-server
    # output; aggregate routing has its own ordered, readable policy template.
    base = adapt_config(template.format(**values), target, False, [])
    header = base.split('\nproxies:\n', 1)[0]
    providers = base.split('\nrule-providers:\n', 1)[1].split('\nrules:\n', 1)[0]
    for name in ('facebook', 'instagram', 'whatsapp'):
        providers += (f'\n  {name}:\n    type: http\n    behavior: domain\n    format: mrs\n'
                      f'    url: "https://raw.githubusercontent.com/MetaCubeX/meta-rules-dat/meta/geo/geosite/{name}.mrs"\n'
                      f'    path: ./ruleset/meta_{name}.mrs\n    interval: 86400\n')
    service_groups = dict.fromkeys(social_services, SOCIAL)
    ordinary_provider_text, ordinary_refs = ordinary_providers(
        OVERSEAS, target=target, download_proxy=OVERSEAS if daily else SENSITIVE,
        service_groups=service_groups)
    providers += '\n' + ordinary_provider_text
    labels = dict(AI=AI, SENSITIVE=SENSITIVE, OVERSEAS=OVERSEAS, CN=CN, APPLE=APPLE, ADS=ADS)
    social_app_rules = []
    if 'x' in social_services and not daily:
        social_app_rules.extend(f'  - DOMAIN-SUFFIX,{domain},{SOCIAL}\n' for domain in X_SUFFIXES)
    values = labels | dict(
        APP_RULES=app_rules(target, device, AI),
        SOCIAL_APP_RULES=''.join(social_app_rules), SENSITIVE_RULES=domain_rules(AI),
        META_RULES='\n'.join(f'  - DOMAIN-SUFFIX,{d},{AI}' for d in META_DOMAINS),
        BUSINESS_RULES='\n'.join(f'  - DOMAIN-SUFFIX,{d},{SENSITIVE}' for d in BUSINESS_DOMAINS),
        # Preserve the previous exclusion of whole branded TLD namespaces.
        ORDINARY_EXCLUSIONS='\n'.join(f'  - DOMAIN-SUFFIX,{d},{SENSITIVE}'
                                      for d in ('bbc', 'bloomberg', 'hbo', 'playstation', 'xbox')),
        ORDINARY_LOCAL_RULES='', TRADING_RULES='', ORDINARY_RULESET_RULES=ordinary_refs.rstrip())
    values.update(CAPTIVE_RULE='', OVERSEAS_DNS_RULES='', ADDITIONAL_AI_RULES='', APPLE_TIME_RULE='',
                  SIRI_RULE='', RELAY_RULES='', APPLE_RULES='', CN_IP_RULES='', AI_CATEGORY_RULE='', ADS_OPTIONS='',
                  TRADING_APP_RULES=trading_app_rules(target, device, TRADING) if trading_proxy else '',
                  DOWNLOAD_POLICY=SENSITIVE, RELAY_POLICY=SENSITIVE, FINAL_POLICY=SENSITIVE)
    if daily:
        values.update(daily_sections(AI, SENSITIVE, OVERSEAS, APPLE,
                                     x_proxy=SOCIAL if 'x' in social_services else None))
        if google_proxy is None:
            values['ADDITIONAL_AI_RULES'] = google_ai_rules(AI) + '\n' + values['ADDITIONAL_AI_RULES']
    if balanced:
        values.update(balanced_sections(AI, OVERSEAS))
    if unmatched_overseas:
        values['FINAL_POLICY'] = OVERSEAS
    if daily or (target == 'stash' and unmatched_overseas):
        # Mirror the DNS category: domain-only MRS omits regex entries. Do not
        # let the mixed ad list resolve hosts before the overseas domain rules.
        values.update(
            AI_CATEGORY_RULE=f'  - GEOSITE,category-ai-!cn,{AI}\n',
            ADS_OPTIONS=',no-resolve',
            CN_IP_RULES=(f'  - GEOSITE,geolocation-!cn,{OVERSEAS}\n'
                         f'  - RULE-SET,cn-ip,{CN}\n  - GEOIP,CN,{CN}\n'))
    if mihomo_google and google_proxy is not None:
        web_exit = GOOGLE_AI if google_default else google_proxy
        cli_exit = None
        if split:
            cli_exit = web_exit if google_default else split['agy']
        elif google_follow:
            cli_exit = AI
        pins = google_ai_rules(web_exit, cli_proxy=cli_exit)
        values['APP_RULES'] = '\n'.join((pins, additional_google_web_rules(web_exit), values['APP_RULES']))
    if stash_proxy is not None:
        web_exit = GOOGLE_AI if google_default else stash_proxy
        values['APP_RULES'] = '\n'.join((google_web_rules(web_exit, studio_backends=True),
                                        additional_google_web_rules(web_exit), values['APP_RULES']))
    rules = rule_template.format(**values)
    protected = [(fields[0], fields[1]) for line in rules.splitlines() if line.startswith('  - ')
                 and len(fields := line[4:].split(',')) >= 3
                 and fields[0] in ('DOMAIN', 'DOMAIN-SUFFIX') and fields[2] in (AI, SENSITIVE)]
    if stash_proxy is not None or (google_proxy is not None and mihomo_google):
        protected.append(('DOMAIN', 'geminiweb-pa.clients6.google.com'))
        if split or stash_proxy is not None:
            protected.extend(('DOMAIN', host) for host in STUDIO_BACKENDS)
    values['TRADING_RULES'] = ordinary_rules(
        TRADING if trading_proxy else OVERSEAS, protected, catalog=TRADING_DATA).rstrip()
    values['ORDINARY_LOCAL_RULES'] = ordinary_rules(
        OVERSEAS, protected, service_groups=service_groups).rstrip()
    rules = rule_template.format(**values)
    used = set(re.findall(r'RULE-SET,([^,]+),', rules))
    providers = ''.join(f'  {name}:\n{body}' for name, body in re.findall(
        r'(?ms)^  ([a-z][a-z0-9-]*):\n(.*?)(?=^  [a-z][a-z0-9-]*:|\Z)', providers) if name in used)
    if daily:
        # Every provider fetch uses the ordinary overseas route in the deployed main policy.
        providers = re.sub(r'(?m)^    proxy:.*\n', '', providers)
        providers = re.sub(r'(?m)^(    interval: \d+)$', rf'\1\n    proxy: {quote(OVERSEAS)}', providers)
    header = header.split('  nameserver:\n', 1)[0]
    header = header.replace('  - captive.apple.com\n', '')
    # Bootstrap remains independent of sensitive resolver endpoints.
    header = header.replace('    - https://1.1.1.1/dns-query', '    - https://1.12.12.12/dns-query')
    header += '  nameserver:\n' + ''.join(f'    - https://{ip}/dns-query\n'
                                           for ip in (general_dns or (OVERSEAS_DNS if daily else DNS[SENSITIVE])))
    header += dns_policy(rules, daily=daily, general_dns=general_dns,
                          pinned_google_ai=daily and google_proxy is not None)
    header = '\n'.join(line for line in header.splitlines() if not line.lstrip().startswith('#') or line.startswith('#'))
    if target == 'mihomo':
        # Route exclusions replace Stash's skip-proxy for private address ranges.
        header = header.replace('  dns-hijack:\n',
            '  route-exclude-address:\n'
            '    - 127.0.0.0/8\n    - 10.0.0.0/8\n    - 172.16.0.0/12\n'
            '    - 192.168.0.0/16\n    - 169.254.0.0/16\n    - 100.64.0.0/10\n'
            '    - ::1/128\n    - fc00::/7\n    - fe80::/10\n'
            '  dns-hijack:\n')
    group_text = groups(nodes, sensitive, target, daily=daily or balanced, google_default=google_default,
                        trading_proxy=trading_proxy, social_proxy=social_proxy if social_services else None,
                        manual_only_sources=manual_only_sources, standalone=standalone, all_nodes=all_nodes,
                        claims=claims)
    config = (header + '\n\nproxies:\n' + '\n'.join(nodes.values()) + '\n'
              + group_text + 'rule-providers:\n' + providers + '\nrules:\n' + rules)
    return protect_lightpanda(config, target)


def standalone_selections(available, sensitive):
    """Partition the exact main-config nodes; never consult stale deploy profiles."""
    partitions = {}
    for name, block in available.items():
        alias, separator, _ = name.partition('/')
        if not separator or not NAME.fullmatch(alias):
            raise ValueError('单服务器输出需要合法的 server/protocol 节点名称')
        partitions.setdefault(alias, {})[name] = block
    result = {}
    for alias, nodes in partitions.items():
        preferred = [name for name in sensitive if name in nodes]
        if not preferred:
            preferred = [alias + '/' + protocol for protocol in ('Reality', 'CDN')
                         if alias + '/' + protocol in nodes]
        if not preferred:
            raise ValueError('单服务器缺少可用的 Reality/CDN 敏感出口；停止生成')
        result[alias] = (nodes, preferred)
    return result


def generate(root, profile, *, target=None, check=False, publish_to=None):
    root = Path(root)
    if not isinstance(profile, str) or not NAME.fullmatch(profile):
        raise ValueError('汇总 profile 名称无效')
    targets = CLIENTS if target in (None, 'both') else (target,)
    if any(t not in CLIENTS for t in targets):
        raise ValueError('客户端目标无效')
    if publish_to is not None and (not check or targets != ('stash',)):
        raise ValueError('发布必须先校验单个 Stash 目标')
    if (root / 'clash-configs').is_symlink():
        raise ValueError('客户端输出目录不能是符号链接')
    state = root / 'profiles' / profile
    if state.is_symlink() or not (state / 'aggregate.json').is_file():
        raise ValueError('汇总 profile 不存在或不是本地目录；先创建计划或 import')
    with ExitStack() as stack:
        stack.enter_context(profile_lock(state))
        plan = load_plan(root, profile)
        snapshot_path = root / 'profiles' / profile / 'nodes.json'
        if 'snapshot' in plan and snapshot_path.is_symlink():
            raise ValueError('节点快照不能是符号链接')
        snapshot_before = snapshot_path.read_bytes() if 'snapshot' in plan else None
        for source in sorted(plan['sources'], key=lambda s: s['profile']):
            state = root / 'profiles' / source['profile']
            if not (state / 'deploy.conf').is_file():
                raise ValueError('源 profile 不存在')
            stack.enter_context(profile_lock(state))
        bundles = []
        split = plan['mihomo_google_ai_exits']
        manual_only = plan.get('manual_only_sources', [])
        trading = plan['trading_proxy']
        # Validate the extra service exits as VLESS/UDP without adding them to the shared sensitive group.
        validated_nodes = plan['sensitive'] + (list(split.values()) if split else [])
        for client in targets:
            stash_proxy = plan['stash_google_ai_proxy'] if client == 'stash' else None
            required_nodes = validated_nodes + ([stash_proxy] if stash_proxy else [])
            # Only deploy sources have settings that say more about a server than its nodes do.
            nodes, claims = ((snapshot_nodes(root, profile, client, required_nodes), {}) if 'snapshot' in plan
                             else collect_nodes(root, plan, client))
            directory = root / 'clash-configs' / client
            rendered = {}
            for device, available in nodes.items():
                every_node = available
                general_nodes = available
                social_proxy = None
                if trading:
                    if trading not in available:
                        raise ValueError('指定的交易节点不在主配置中')
                    social_proxy = plan['social_proxy']
                    social_server = dedicated_social_proxy(plan['sensitive'], social_proxy)
                    prefixes = tuple(server_alias(n) + '/' for n in (trading, social_server) if n)
                    general_nodes = {name: block for name, block in available.items()
                                     if not name.startswith(prefixes)}
                    selected = {trading: available[trading]}
                    if social_proxy:
                        if social_proxy not in available:
                            raise ValueError('指定的社媒节点不在主配置中')
                        selected[social_proxy] = available[social_proxy]
                    # Automatic pools need their same-server protocols; other protocols stay opt-in manual choices.
                    protocols = ('Reality', 'HY2', 'AnyTLS') if plan.get('trading_manual_alternatives') else DEDICATED_AUTO_PROTOCOLS
                    for prefix in prefixes:
                        for protocol in protocols:
                            name = prefix + protocol
                            if name in available:
                                selected[name] = available[name]
                    available = general_nodes | selected
                shared = 'credential_identity' in plan
                filename = f'{profile}.yaml' if shared else f'{profile}-{device}.yaml'
                text = compose(profile, 'mac' if shared else device, client, available, plan['sensitive'],
                               main_policy=plan['mihomo_main_policy'], agy_proxy=plan['mihomo_agy_proxy'],
                               split=split, stash_proxy=stash_proxy, google_select=plan['google_ai_select'],
                               trading_proxy=trading, social_services=plan['social_services'], social_proxy=social_proxy,
                               manual_only_sources=manual_only, google_follow=plan['google_ai_follow_sensitive'],
                               unmatched_overseas=plan['unmatched_overseas'], all_nodes=every_node, claims=claims)
                if shared:
                    text = text.replace('# Network-Node config — device: mac', '# Network-Node shared client config', 1)
                rendered[directory / filename] = text
                if plan.get('standalone'):
                    child_nodes = {n: b for n, b in general_nodes.items() if n.partition('/')[0] not in manual_only}
                    for alias, (selected, preferred) in standalone_selections(child_nodes, plan['sensitive']).items():
                        # Snapshot labels alone are not proof of transport/UDP support.
                        if 'snapshot' in plan:
                            snapshot_nodes(root, profile, client, preferred)
                        child_name = f'{profile}-{alias}'
                        if not NAME.fullmatch(child_name):
                            raise ValueError('单服务器文件名超过长度限制')
                        child = compose(profile, 'mac', client, selected, preferred, standalone=True)
                        child = child.replace('# Network-Node config — device: mac', '# Network-Node shared client config', 1)
                        child += f'\n# Standalone server: {alias}; source: {profile}\n'
                        rendered[directory / (child_name + '.yaml')] = child
            bundles.append((directory, rendered))
        if snapshot_before is not None and snapshot_before != snapshot_path.read_bytes():
            raise ValueError('节点快照在生成期间发生变化，已保留原输出')
        # Render every requested target before publishing any output. Separate
        # ownership manifests prevent single-target renders removing the other.
        current = True
        for directory, rendered in bundles:
            current = write_outputs(directory, profile, rendered, check=check) and current
        if publish_to is not None:
            if not current:
                raise ValueError('Stash 配置缺失或过期；先 render，再发布')
            # Publish these verified bytes under the same source locks. Never
            # re-read a potentially changed output after releasing the locks.
            _publish_stash_files(profile, bundles[0][1], Path(publish_to))
    if check:
        print('汇总配置与所有当前源一致' if current else '汇总配置缺失或已过期，请重新 render')
        return 0 if current else 1
    print(f'已生成 {sum(len(files) for _, files in bundles)} 份汇总配置：' + '、'.join(targets))
    print('敏感出口限定为计划中的显式清单。未部署或切换客户端。')
    return 0


def publish_stash(root, profile, destination=None):
    """Explicitly distribute current Stash outputs; never publish node state."""
    destination = Path(destination) if destination is not None else (
        Path.home() / 'Library/Mobile Documents/iCloud~ws~stash~icloud/Documents')
    return generate(root, profile, target='stash', check=True, publish_to=destination)


def _publish_stash_files(profile, rendered, destination):
    if destination.is_symlink():
        raise ValueError('iCloud 分发目录不能是符号链接')
    if not destination.is_dir():
        raise ValueError('Stash iCloud 目录不存在；确认 iCloud 已启用，或指定 --icloud-dir')
    copies = []
    for source, text in rendered.items():
        target = destination / source.name
        if target.is_symlink():
            raise ValueError('分发文件不能是符号链接')
        if target.exists():
            header = target.read_text().splitlines()[:5]
            if f'# Profile: {profile}' not in header or not any(line.startswith('# Client: stash;') for line in header):
                raise ValueError('目标文件归属不明；已保留，请选择独立分发目录')
        copies.append((target, text))
    for target, text in copies:
        atomic_write(target, text)
    print(f'已发布 {len(copies)} 份 Stash 配置到本地 iCloud 目录；远端同步和客户端加载需另行验证。')
    return 0
