"""Dedicated trading/social pools, trading-first routing, the auto pool boundary, and manual-only servers."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import unittest
from unittest import mock

import test_aggregate as fixtures

aggregate = fixtures.aggregate
ordinary_policy = fixtures.ordinary_policy
CLIENTS = ('stash', 'mihomo')
GROUP_TARGETS = {'DIRECT', 'REJECT', 'no-resolve'}
BROAD_KINDS = ('RULE-SET', 'GEOSITE', 'DOMAIN-KEYWORD', 'DST-PORT', 'IP-ASN', 'GEOIP')
LAN_RULES = {'RULE-SET,private,DIRECT', 'RULE-SET,private-ip,DIRECT,no-resolve', 'GEOIP,LAN,DIRECT,no-resolve'}
# Stand-ins for downloaded rule sets: the CN set swallows these hosts unless a trading rule comes first.
FAKE_RULE_SETS = {'cn': {'cn', 'interactivebrokers.hk'}, 'ai': {'openai.com'}}
TRADING_HOSTS = ('www.interactivebrokers.hk', 'mcgw1.ibllc.com.cn', 'mcgw1-hb1.ibllc.com.cn', 'ndc1.ibllc.com',
                 'www.ibkr.com.cn', 'www.interactivebrokers.ie', 'data.tradingview.com')
NOT_TRADING_HOSTS = ('evilibllc.com', 'ibllc.com.evil.cn', 'foo.com.cn', 'ibllc.com.cn.example.org',
                     'nottradingview.com', 'tradingview.com.example.org')
APPS = ('/Applications/TradingView.app/Contents/MacOS/TradingView',
        '/Applications/TradingView.app/Contents/Frameworks/TradingView Helper.app/Contents/MacOS/TradingView Helper',
        '/Applications/IBKR Desktop/IBKR Desktop.app/Contents/MacOS/JavaApplicationStub',
        '/Applications/IBKR Desktop/.install4j/jre.bundle/Contents/Home/bin/java',
        '/Applications/IBKR Desktop/lib/qt/Frameworks/QtWebEngineCore.framework/Versions/A/Helpers/'
        'QtWebEngineProcess.app/Contents/MacOS/QtWebEngineProcess')


def first_hit(rules, host):
    """Destination of the first host-name rule that matches, as a client reads the rule list top down."""
    for rule in rules:
        kind, _, rest = rule.partition(',')
        value, _, destination = rest.partition(',')
        destination = destination.partition(',')[0]
        if kind == 'DOMAIN':
            hit = host == value
        elif kind == 'DOMAIN-SUFFIX':
            hit = host == value or host.endswith('.' + value)
        elif kind == 'DOMAIN-KEYWORD':
            hit = value in host
        elif kind == 'RULE-SET':
            hit = any(host == s or host.endswith('.' + s) for s in FAKE_RULE_SETS.get(value, ()))
        else:
            continue
        if hit:
            return destination
    return None


def node_text(form, name, server, **fields):
    """One node in either shape a node reaches the composer: the generator block or the snapshot JSON line."""
    if form == 'json':
        return '  - ' + json.dumps({'name': name, 'server': server, **fields}, ensure_ascii=False) + '\n'
    text = f'  - name: {json.dumps(name)}\n    server: {server}\n'
    for key, value in fields.items():
        if isinstance(value, dict):
            text += f'    {key}:\n' + ''.join(f'      {k}: {json.dumps(v)}\n' for k, v in value.items())
        else:
            text += f'    {key}: {str(value).lower() if isinstance(value, bool) else json.dumps(value)}\n'
    return text


class DedicatedFixture(unittest.TestCase):
    """Synthetic servers for the production intent: three ordinary or sensitive ones, plus a trading, a social and a manual-only one."""

    def setUp(self):
        self.fixture = fixtures.AggregateTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.shared_plan()
        self.fixture.pin_hy2('fast')
        self.fixture.add_source('trade', 'tradesrv', pin=True)
        self.fixture.add_source('social', 'socialsrv', pin=True)
        self.fixture.add_source('manual', 'manualsrv')
        # The production intent, with synthetic credentials only.
        self.fixture.plan.update(
            standalone=True, mihomo_main_policy='daily', google_ai_follow_sensitive=True,
            trading_proxy='tradesrv/Reality', social_proxy='socialsrv/HY2', trading_manual_alternatives=True,
            social_services=['youtube', 'telegram', 'threads', 'x'], unmatched_overseas=True,
            manual_only_sources=['manualsrv'])
        self.fixture.save_plan()

    def render(self):
        self.assertEqual(self.fixture.generate(), 0)
        return {target: fixtures.yaml.safe_load(self.fixture.output(target=target).read_text())
                for target in CLIENTS}

    def assert_not_written(self):
        for target in CLIENTS:
            self.assertFalse(self.fixture.output(target=target).exists())


@unittest.skipUnless(fixtures.yaml, 'PyYAML required')
class DedicatedPoolsTest(DedicatedFixture):

    def test_ai_category_including_regex_precedes_ads_and_domestic_fallback(self):
        for target, cfg in self.render().items():
            with self.subTest(client=target):
                rules = cfg['rules']
                # Domain-only MRS cannot express the ChatGPT Web PubSub regex.
                # Consume the whole DNS category, including future regex entries.
                category = 'category-ai-!cn'
                ai = f'GEOSITE,{category},{aggregate.AI}'
                self.assertEqual(cfg['dns']['nameserver-policy']['geosite:' + category],
                                 ['https://1.1.1.1/dns-query', 'https://1.0.0.1/dns-query'])
                self.assertEqual(rules.count(ai), 1)
                self.assertLess(rules.index('RULE-SET,ai,' + aggregate.AI), rules.index(ai))
                ads = f'RULE-SET,ads-lite,{aggregate.ADS},no-resolve'
                self.assertLess(rules.index(ai), rules.index(ads))
                self.assertLess(rules.index(ads), rules.index('RULE-SET,cn,' + aggregate.CN))
                self.assertEqual(cfg['rule-providers']['cn-ip']['behavior'], 'ipcidr')
                self.assertEqual(rules[-4:], [
                    'GEOSITE,geolocation-!cn,' + aggregate.OVERSEAS,
                    'RULE-SET,cn-ip,' + aggregate.CN,
                    'GEOIP,CN,' + aggregate.CN,
                    'MATCH,' + aggregate.OVERSEAS])

    def test_trading_and_social_pools_follow_the_agreed_defaults(self):
        for target, cfg in self.render().items():
            with self.subTest(client=target):
                nodes = [p['name'] for p in cfg['proxies']]
                groups = {g['name']: g for g in cfg['proxy-groups']}
                self.assertNotIn(aggregate.GOOGLE_AI, groups)
                self.assertEqual(len(cfg['proxy-groups']), 12)
                self.assertNotIn(aggregate.TRADING_MANUAL, groups)
                self.assertNotIn(aggregate.SOCIAL_MANUAL, groups)
                self.assertEqual({name for name, group in groups.items() if 'hidden' in group},
                                 {aggregate.TRADING_AUTO, aggregate.SOCIAL_AUTO})
                for name in (aggregate.TRADING_AUTO, aggregate.SOCIAL_AUTO):
                    self.assertIs(groups[name]['hidden'], True)
                for name in (aggregate.TRADING, aggregate.SOCIAL, aggregate.MANUAL):
                    self.assertEqual(groups[name]['type'], 'select')
                self.assertEqual(groups[aggregate.TRADING]['proxies'], [aggregate.TRADING_AUTO, aggregate.MANUAL])
                self.assertEqual(groups[aggregate.TRADING_AUTO]['type'], 'fallback')
                # Reality first, pinned HY2 as same-server backup; unverified AnyTLS never automatic.
                self.assertEqual(groups[aggregate.TRADING_AUTO]['proxies'], ['tradesrv/Reality', 'tradesrv/HY2'])
                self.assertEqual(groups[aggregate.SOCIAL]['proxies'], [aggregate.SOCIAL_AUTO, aggregate.MANUAL])
                self.assertEqual(groups[aggregate.SOCIAL_AUTO]['type'], 'url-test')
                self.assertEqual(groups[aggregate.SOCIAL_AUTO]['proxies'], ['socialsrv/HY2', 'socialsrv/Reality'])
                for name in ('tradesrv/AnyTLS', 'socialsrv/AnyTLS', 'manualsrv/Reality', 'cstone/Reality'):
                    self.assertIn(name, groups[aggregate.MANUAL]['proxies'])
                self.assertEqual(groups[aggregate.MANUAL]['proxies'], nodes)
                self.assertEqual(groups[aggregate.OVERSEAS]['proxies'],
                                 [aggregate.AUTO, aggregate.SENSITIVE, aggregate.MANUAL])
                self.assertEqual(groups[aggregate.SENSITIVE]['proxies'], ['cstone/Reality', 'gcloud/CDN'])
                self.assertEqual(groups[aggregate.SENSITIVE]['type'], 'select' if target == 'mihomo' else 'fallback')

    def test_auto_pool_holds_only_verified_nodes_of_ordinary_servers(self):
        for target, cfg in self.render().items():
            with self.subTest(client=target):
                proxies = {p['name']: p for p in cfg['proxies']}
                groups = {g['name']: g for g in cfg['proxy-groups']}
                unverified = {n for n, p in proxies.items() if p.get('skip-cert-verify')
                              and 'reality-opts' not in p and not p.get('fingerprint')
                              and not p.get('server-cert-fingerprint')}
                self.assertTrue(unverified, 'fixture must contain unverified nodes for this check to bite')
                self.assertEqual(groups[aggregate.AUTO]['proxies'], ['lax/Reality', 'lax/HY2'])
                barred = unverified | {n for n in proxies if n.startswith(('cstone/', 'gcloud/', 'tradesrv/',
                                                                           'socialsrv/', 'manualsrv/'))}
                dedicated = {aggregate.SENSITIVE, aggregate.TRADING_AUTO, aggregate.SOCIAL_AUTO}
                for name, group in groups.items():
                    if group['type'] != 'select' and name not in dedicated:
                        self.assertFalse(barred & set(group['proxies']), name)
                self.assertFalse(unverified & set(groups[aggregate.TRADING_AUTO]['proxies']))
                self.assertFalse(unverified & set(groups[aggregate.SOCIAL_AUTO]['proxies']))
        # Standalone files keep only their own server, minus nodes that fail verification.
        for target in CLIENTS:
            directory = self.fixture.output(target=target).parent
            expected = {'cstone': ['cstone/Reality'], 'gcloud': ['gcloud/Reality', 'gcloud/CDN'],
                        'lax': ['lax/Reality', 'lax/HY2']}
            for alias, members in expected.items():
                with self.subTest(client=target, standalone=alias):
                    child = fixtures.yaml.safe_load((directory / f'routing-{alias}.yaml').read_text())
                    auto = next(g for g in child['proxy-groups'] if g['name'] == aggregate.AUTO)
                    self.assertEqual(auto['proxies'], members)

    def test_auto_pool_never_falls_back_to_sensitive_or_unverified_nodes(self):
        # Only sensitive servers remain beside the dedicated ones: refuse instead of testing sensitive nodes.
        self.fixture.plan['sources'] = [s for s in self.fixture.plan['sources'] if s['name'] != 'lax']
        self.fixture.save_plan()
        with self.assertRaisesRegex(ValueError, '自动测速没有可用节点'):
            self.fixture.generate()
        self.assert_not_written()

    def test_group_builder_filters_the_pool_and_checks_the_sensitive_fallback(self):
        kinds = {'reality': {'type': 'vless', 'tls': True, 'reality-opts': {'public-key': 'placeholder-key'}},
                 'skipping': {'type': 'hysteria2', 'skip-cert-verify': True},
                 'pinned': {'type': 'hysteria2', 'skip-cert-verify': True, 'fingerprint': 'aa'},
                 'checked': {'type': 'vless', 'tls': True, 'skip-cert-verify': False}}
        for form in ('block', 'json'):
            def node(name, host, kind):
                fields = dict(kinds[kind])
                if kind == 'reality':
                    fields['reality-opts'] = {'public-key': f'placeholder-key-{host}'}
                return node_text(form, name, f'203.0.113.{host}', **fields)
            with self.subTest(form=form):
                nodes = {'sens/Reality': node('sens/Reality', 21, 'reality'),
                         'ord/Reality': node('ord/Reality', 22, 'reality'),
                         'ord/Reality-WARP': node('ord/Reality-WARP', 22, 'reality'),
                         'ord/HY2': node('ord/HY2', 22, 'skipping'), 'ord/CDN': node('ord/CDN', 22, 'checked'),
                         'pin/HY2': node('pin/HY2', 23, 'pinned')}
                text = aggregate.groups(nodes, ['sens/Reality'], 'mihomo', daily=False)
                auto = text.split('name: "⚡ 自动测速"')[1].split('name:')[0]
                self.assertEqual(re.findall(r'- "([^"]+)"', auto), ['ord/Reality', 'ord/CDN', 'pin/HY2'])
                only_sensitive = {'sens/Reality': node('sens/Reality', 21, 'reality'),
                                  'sens/HY2': node('sens/HY2', 21, 'skipping')}
                with self.assertRaisesRegex(ValueError, '自动测速没有可用节点'):
                    aggregate.groups(only_sensitive, ['sens/Reality'], 'mihomo')
                # A standalone file is its own server, so the sensitive alias is the whole pool.
                text = aggregate.groups(only_sensitive, ['sens/Reality'], 'mihomo', standalone=True)
                self.assertEqual(re.findall(r'- "([^"]+)"', text.split('name: "⚡ 自动测速"')[1].split('name:')[0]),
                                 ['sens/Reality'])
                # The fallback list may only name verified nodes; a select list is chosen by the user.
                unverified = {'sens/Reality': node('sens/Reality', 21, 'skipping'),
                              'ord/Reality': node('ord/Reality', 22, 'reality')}
                with self.assertRaisesRegex(ValueError, '敏感服务主备节点必须已校验服务器证书'):
                    aggregate.groups(unverified, ['sens/Reality'], 'stash', daily=False)
                aggregate.groups(unverified, ['sens/Reality'], 'mihomo', daily=True)

    def test_rules_keep_precedence_and_never_pin_a_node(self):
        for target, cfg in self.render().items():
            with self.subTest(client=target):
                rules = cfg['rules']
                nodes = {p['name'] for p in cfg['proxies']}
                groups = {g['name'] for g in cfg['proxy-groups']}
                for rule in rules:
                    destination = [f for f in rule.split(',')[1:] if f != 'no-resolve'][-1]
                    self.assertNotIn(destination, nodes, rule)
                    self.assertTrue(destination in groups | GROUP_TARGETS, rule)
                self.assertEqual(rules[-1], f'MATCH,{aggregate.OVERSEAS}')
                route = {tuple(r.split(',')[:2]): r.split(',')[2] for r in reversed(rules) if r.count(',') >= 2}
                for kind, value, group in (
                        ('DOMAIN-SUFFIX', 'ibllc.com', aggregate.TRADING),
                        ('DOMAIN-SUFFIX', 'tradingview.com', aggregate.TRADING),
                        ('DOMAIN-SUFFIX', 'interactivebrokers.com', aggregate.TRADING),
                        ('DOMAIN-SUFFIX', 'x.com', aggregate.SOCIAL),
                        ('DOMAIN-SUFFIX', 'telegram.org', aggregate.SOCIAL),
                        ('DOMAIN-SUFFIX', 'youtube.com', aggregate.SOCIAL),
                        ('DOMAIN-SUFFIX', 'grok.com', aggregate.AI),
                        ('DOMAIN-SUFFIX', 'x.ai', aggregate.AI),
                        ('DOMAIN-SUFFIX', 'grokipedia.com', aggregate.AI),
                        ('DOMAIN-SUFFIX', 'facebook.com', aggregate.AI),
                        ('DOMAIN', 'accounts.google.com', aggregate.AI),
                        ('DOMAIN-SUFFIX', 'gemini.google.com', aggregate.AI),
                        ('DOMAIN-SUFFIX', 'aistudio.google.com', aggregate.AI),
                        ('DOMAIN', 'geminiweb-pa.clients6.google.com', aggregate.AI),
                        ('DOMAIN', 'alkalimakersuite-pa.clients6.google.com', aggregate.AI),
                        ('DOMAIN-SUFFIX', 'notebooklm.google.com', aggregate.AI)):
                    self.assertEqual(route.get((kind, value)), group, value)
                # Grok is no longer a social route: no rule sends a Grok host to social.
                self.assertFalse([r for r in rules if r.endswith(',' + aggregate.SOCIAL) and ('grok' in r or 'x.ai' in r)])

    def test_trading_domains_precede_every_broad_rule_in_both_clients(self):
        catalog = json.loads(ordinary_policy.TRADING_DATA.read_text())
        hosts = {host for service in catalog.values() for host in service['suffixes']}
        for target, cfg in self.render().items():
            with self.subTest(client=target):
                rules = cfg['rules']
                trading = [i for i, r in enumerate(rules) if r.startswith('DOMAIN-SUFFIX,')
                           and r.endswith(',' + aggregate.TRADING)]
                self.assertEqual({rules[i].split(',')[1] for i in trading}, hosts)
                first_broad = min(i for i, r in enumerate(rules)
                                  if r.split(',')[0] in BROAD_KINDS and r not in LAN_RULES)
                self.assertLess(max(trading), first_broad)
                # The block is contiguous, so nothing else slips between trading rules.
                self.assertEqual(max(trading) - min(trading) + 1, len(trading))

    def test_first_matching_rule_sends_trading_hosts_to_trading_in_both_clients(self):
        for target, cfg in self.render().items():
            with self.subTest(client=target, trading=True):
                for host in TRADING_HOSTS:
                    self.assertEqual(first_hit(cfg['rules'], host), aggregate.TRADING, host)
                for host in NOT_TRADING_HOSTS:
                    self.assertNotEqual(first_hit(cfg['rules'], host), aggregate.TRADING, host)
        # Without a trading server the same hosts still beat the CN set, on the ordinary overseas route.
        for key in ('trading_proxy', 'social_proxy', 'trading_manual_alternatives'):
            self.fixture.plan.pop(key)
        self.fixture.plan['social_services'] = []
        self.fixture.save_plan()
        for target, cfg in self.render().items():
            with self.subTest(client=target, trading=False):
                for host in TRADING_HOSTS:
                    self.assertEqual(first_hit(cfg['rules'], host), aggregate.OVERSEAS, host)
                self.assertFalse([r for r in cfg['rules'] if aggregate.TRADING in r])
        # Standalone files never mention the trading group either, yet keep these hosts ahead of CN.
        for target in CLIENTS:
            for path in self.fixture.output(target=target).parent.glob('routing-*.yaml'):
                rules = fixtures.yaml.safe_load(path.read_text())['rules']
                self.assertEqual(first_hit(rules, 'www.interactivebrokers.hk'), aggregate.OVERSEAS, path.name)

    def test_process_fallback_is_one_mihomo_rule_for_connections_without_a_host_name(self):
        cfg = self.render()
        found = [r for r in cfg['mihomo']['rules'] if r.startswith('AND,') and r.endswith(',' + aggregate.TRADING)]
        self.assertEqual(len(found), 1)
        rule = found[0]
        head, tail = 'AND,((PROCESS-PATH-REGEX,', '),(NOT,((DOMAIN-REGEX,.)))),' + aggregate.TRADING
        self.assertTrue(rule.startswith(head) and rule.endswith(tail), rule)
        regex = rule[len(head):-len(tail)]
        # Mihomo counts every parenthesis and comma of the payload.
        self.assertNotIn(',', regex)
        self.assertEqual(regex.count('('), regex.count(')'))
        self.assertEqual(rule.count('('), rule.count(')'))
        pattern = re.compile(regex, re.IGNORECASE)
        for prefix in ('', '/Users/someone'):
            for path in APPS:
                self.assertTrue(pattern.search(prefix + path), prefix + path)
        for path in ('/Applications/IBKR Desktop/.install4j/jre.bundle/Contents/Home/bin/jrunscript',
                     '/Applications/IBKR Desktop/.install4j/Updater.app/Contents/MacOS/JavaApplicationStub',
                     '/Applications/IBKR Desktop/.install4j/Restarter.app/Contents/MacOS/JavaApplicationStub',
                     '/Applications/TradingView.app/Contents/Frameworks/TradingView Helper (GPU).app/Contents/MacOS/'
                     'TradingView Helper (GPU)',
                     '/Applications/TradingView.app/Contents/Frameworks/TradingView Helper (Renderer).app/Contents/MacOS/'
                     'TradingView Helper (Renderer)',
                     '/Applications/TradingView.app/Contents/Frameworks/TradingView Helper (Plugin).app/Contents/MacOS/'
                     'TradingView Helper (Plugin)',
                     '/usr/bin/java', '/Applications/Other.app/Contents/MacOS/JavaApplicationStub',
                     '/Applications/TradingViewer.app/Contents/MacOS/TradingView',
                     '/Users/a/b/Applications/TradingView.app/Contents/MacOS/TradingView',
                     '/tmp/Applications/IBKR Desktop/IBKR Desktop.app/Contents/MacOS/JavaApplicationStub',
                     '/Applications/TradingView.app/Contents/MacOS/TradingView/extra'):
            self.assertIsNone(pattern.search(path), path)
        rules = cfg['mihomo']['rules']
        domain_routes = [i for i, r in enumerate(rules) if r.endswith(',' + aggregate.TRADING) and i != rules.index(rule)]
        self.assertLess(max(domain_routes), rules.index(rule))
        self.assertLess(rules.index(f'RULE-SET,ads-lite,{aggregate.ADS},no-resolve'), rules.index(rule))
        self.assertEqual(rules[rules.index(rule) + 1:], [f'GEOSITE,geolocation-!cn,{aggregate.OVERSEAS}',
                                                         'RULE-SET,cn-ip,🇨🇳 国内流量', 'GEOIP,CN,🇨🇳 国内流量',
                                                         f'MATCH,{aggregate.OVERSEAS}'])
        # Stash, and every standalone file, rely on domain rules alone.
        for target in CLIENTS:
            self.assertFalse([r for r in cfg['stash']['rules'] if r.startswith(('PROCESS-', 'AND,'))
                              and r.endswith(',' + aggregate.TRADING)])
            for path in self.fixture.output(target=target).parent.glob('routing-*.yaml'):
                rules = fixtures.yaml.safe_load(path.read_text())['rules']
                self.assertFalse([r for r in rules if r.endswith(',' + aggregate.TRADING)], path.name)

    def test_mihomo_engine_accepts_the_trading_bundle(self):
        binary = os.environ.get('MIHOMO_BIN')
        if not binary or not Path(binary).is_file():
            self.skipTest('MIHOMO_BIN is not available')
        self.assertEqual(self.fixture.generate(target='mihomo'), 0)
        if os.environ.get('MIHOMO_DATA_DIR'):
            for name in ('geoip.dat', 'geosite.dat', 'ASN.mmdb', 'Country.mmdb'):
                source = Path(os.environ['MIHOMO_DATA_DIR']) / name
                if source.is_file():
                    shutil.copyfile(source, self.fixture.root / name)
        result = subprocess.run([binary, '-t', '-d', str(self.fixture.root), '-f',
                                 str(self.fixture.output(target='mihomo'))],
                                capture_output=True, text=True, timeout=180)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_process_fallback_follows_the_mac_device_in_per_device_plans(self):
        fixture = fixtures.AggregateTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.add_source('trade', 'tradesrv')
        fixture.plan['trading_proxy'] = 'tradesrv/Reality'
        fixture.save_plan()
        self.assertEqual(fixture.generate(), 0)
        for target in CLIENTS:
            for device in ('mac', 'iphone'):
                rules = fixtures.yaml.safe_load(fixture.output(device, target).read_text())['rules']
                process = [r for r in rules if r.startswith(('PROCESS-', 'AND,((PROCESS-PATH-REGEX'))
                           and r.endswith(',' + aggregate.TRADING)]
                self.assertEqual(len(process), int(target == 'mihomo' and device == 'mac'), (target, device))

    def test_new_ai_hosts_route_to_the_ai_group_in_both_clients(self):
        hosts = ('sora.com', 'chat.sora.com', 'www.poe.com', 'labs.google', 'flow.labs.google',
                 'jules.google.com', 'app.character.ai', 'suno.com', 'ideogram.ai',
                 'tenant.openai.azure.com', 'pplx-res.cloudinary.com', 'openaiapi-site.azureedge.net',
                 'api.together.xyz')
        other = ('cloudinary.com', 'img.cloudinary.com', 'azureedge.net', 'other.azureedge.net', 'together.xyz',
                 'www.together.xyz', 'azure.com', 'tenant.azure.com', 'sora.com.example.org', 'notpoe.com')
        for target, cfg in self.render().items():
            with self.subTest(client=target):
                for host in hosts:
                    self.assertEqual(first_hit(cfg['rules'], host), aggregate.AI, host)
                for host in other:
                    self.assertNotEqual(first_hit(cfg['rules'], host), aggregate.AI, host)

    def test_new_youtube_and_telegram_hosts_follow_social(self):
        hosts = ('yt3.ggpht.com', 'youtubekids.com', 'www.youtubekids.com', 'yt.be', 'tx.me', 'telegram.space',
                 'a.telegram.space')
        other = ('ggpht.com', 'lh3.ggpht.com', 'notyt.be', 'yt.be.example.org', 'tx.me.example.org')
        for target, cfg in self.render().items():
            with self.subTest(client=target):
                for host in hosts:
                    self.assertEqual(first_hit(cfg['rules'], host), aggregate.SOCIAL, host)
                for host in other:
                    self.assertNotEqual(first_hit(cfg['rules'], host), aggregate.SOCIAL, host)

    def test_social_can_borrow_sensitive_server_without_reassigning_it(self):
        original = self.render()
        plan = self.fixture.plan
        sources = plan['sources']
        plan['sources'] = [s for s in sources if s['name'] != 'socialsrv']
        plan['social_proxy'] = 'cstone/Reality'
        self.fixture.save_plan()
        for target, cfg in self.render().items():
            with self.subTest(client=target):
                old = original[target]
                self.assertEqual(cfg['rules'], old['rules'])
                self.assertEqual(cfg['dns'], old['dns'])
                groups = {g['name']: g for g in cfg['proxy-groups']}
                self.assertEqual(groups[aggregate.SOCIAL_AUTO]['proxies'], ['cstone/Reality'])
                for group in old['proxy-groups']:
                    if group['name'] not in (aggregate.SOCIAL_AUTO, aggregate.MANUAL):
                        self.assertEqual(groups[group['name']], group)
                self.assertEqual(cfg['proxies'], [p for p in old['proxies'] if not p['name'].startswith('socialsrv/')])
                self.assertEqual(groups[aggregate.MANUAL]['proxies'], [p['name'] for p in cfg['proxies']])
                self.assertTrue((self.fixture.output(target=target).parent / 'routing-cstone.yaml').is_file())
        self.assertEqual(self.fixture.generate(check=True), 0)
        plan['sources'] = sources
        plan['social_proxy'] = 'socialsrv/HY2'
        self.fixture.save_plan()
        self.assertEqual(self.render(), original)

    def test_verified_hy2_on_borrowed_server_joins_only_the_social_pool(self):
        self.fixture.pin_hy2('primary')
        self.fixture.plan['social_proxy'] = 'cstone/Reality'
        self.fixture.plan['sources'] = [s for s in self.fixture.plan['sources'] if s['name'] != 'socialsrv']
        self.fixture.save_plan()
        for target, cfg in self.render().items():
            with self.subTest(client=target):
                members = {g['name']: g['proxies'] for g in cfg['proxy-groups']}
                self.assertEqual(members[aggregate.SOCIAL_AUTO], ['cstone/Reality', 'cstone/HY2'])
                self.assertEqual(members[aggregate.SENSITIVE], self.fixture.plan['sensitive'])
                self.assertFalse(any(p.startswith('cstone/') for p in members['⚡ 自动测速']))

    def test_trading_and_explicit_google_pins_remain_separate(self):
        self.fixture.plan.update(social_proxy='cstone/Reality', trading_proxy='gcloud/Reality')
        self.fixture.save_plan()
        with self.assertRaisesRegex(ValueError, '交易'):
            self.fixture.generate()
        self.fixture.plan.update(trading_proxy='tradesrv/Reality', google_ai_follow_sensitive=False,
                                 stash_google_ai_proxy='cstone/Reality')
        self.fixture.save_plan()
        with self.assertRaisesRegex(ValueError, 'Google AI'):
            self.fixture.generate()
        self.assert_not_written()

    def test_social_must_be_separate_from_trading_and_social_protocol_is_gone(self):
        for change, error in (({'social_proxy': 'tradesrv/HY2'}, '不能与交易共用'),
                              ({'social_proxy': 'tradesrv/Reality'}, '不能与交易共用'),
                              ({'social_proxy': 'missing/Reality'}, 'sources'),
                              ({'social_proxy': 'manualsrv/Reality'}, '手动'),
                              ({'social_proxy': 'cstone/HY2'}, '已校验'),
                              ({'social_proxy': None}, '需要 social_proxy|必须用 social_proxy'),
                              ({'social_protocol': 'HY2'}, 'social_protocol 已移除'),
                              ({'social_protocol': 'HY2', 'social_proxy': 'socialsrv/HY2'}, 'social_protocol 已移除')):
            with self.subTest(change=change):
                plan = dict(self.fixture.plan)
                self.fixture.plan.update(change)
                if change.get('social_proxy', 1) is None:
                    self.fixture.plan.pop('social_proxy')
                self.fixture.save_plan()
                with self.assertRaisesRegex(ValueError, error):
                    self.fixture.generate()
                self.assert_not_written()
                self.fixture.plan = plan
                self.fixture.save_plan()

    def test_google_ai_follows_sensitive_with_the_same_hosts_and_dns(self):
        pinned = self.fixture.plan | {'google_ai_follow_sensitive': False, 'google_ai_select': True,
                                      'mihomo_google_ai_exits': {'agy': 'cstone/Reality', 'default': 'cstone/Reality'},
                                      'stash_google_ai_proxy': 'cstone/Reality'}
        follow = self.render()
        self.fixture.plan = pinned
        self.fixture.save_plan()
        before = self.render()
        for target in CLIENTS:
            with self.subTest(client=target):
                old_routes = [r for r in before[target]['rules']
                              if r.endswith((',' + aggregate.GOOGLE_AI, ',cstone/Reality'))]
                self.assertTrue(old_routes)
                rules = follow[target]['rules']
                # Same hosts at the same positions; only the destination becomes the AI group.
                self.assertEqual(rules, [r.rsplit(',', 1)[0] + ',' + aggregate.AI if r in old_routes else r
                                         for r in before[target]['rules']])
                last_pin = max(i for i, r in enumerate(before[target]['rules']) if r in old_routes)
                self.assertLess(last_pin, rules.index('RULE-SET,ai,' + aggregate.AI))
                old_policy = before[target]['dns']['nameserver-policy']
                new_policy = follow[target]['dns']['nameserver-policy']
                ai_dns = ['https://1.1.1.1/dns-query', 'https://1.0.0.1/dns-query']
                self.assertEqual(new_policy['geminiweb-pa.clients6.google.com'], ai_dns)
                self.assertEqual({k: v for k, v in new_policy.items() if k in old_policy}, old_policy)
                self.assertTrue(all(v == ai_dns for k, v in new_policy.items() if k not in old_policy))

    def test_google_follow_rejects_old_google_exits(self):
        for extra in ({'google_ai_select': True, 'stash_google_ai_proxy': 'cstone/Reality'},
                      {'stash_google_ai_proxy': 'cstone/Reality'},
                      {'mihomo_agy_proxy': 'cstone/Reality'}, {'google_ai_follow_sensitive': 'yes'}):
            with self.subTest(extra=extra):
                self.fixture.plan.update(extra)
                self.fixture.save_plan()
                with self.assertRaisesRegex(ValueError, 'google_ai_follow_sensitive'):
                    self.fixture.generate()
                for key in extra:
                    self.fixture.plan.pop(key)
                self.fixture.plan['google_ai_follow_sensitive'] = True

    def test_unmatched_traffic_follows_the_explicit_value_in_every_policy(self):
        # Absent keeps each policy's default, true sends it overseas everywhere, and an explicit false
        # that daily or balanced could never honour is refused instead of ignored.
        for policy in ('strict', 'daily', 'balanced'):
            for value in (None, True, False):
                with self.subTest(policy=policy, unmatched_overseas=value):
                    shutil.rmtree(self.fixture.root / 'clash-configs', ignore_errors=True)
                    self.fixture.plan.pop('unmatched_overseas', None)
                    self.fixture.plan.update(mihomo_main_policy=policy, **({} if value is None else {'unmatched_overseas': value}))
                    self.fixture.save_plan()
                    if value is False and policy != 'strict':
                        with self.assertRaisesRegex(ValueError, 'unmatched_overseas.*daily/balanced'):
                            self.fixture.generate()
                        self.assert_not_written()
                        continue
                    cfg = self.render()
                    fallback = aggregate.OVERSEAS if value else None
                    self.assertEqual(cfg['stash']['rules'][-1], f'MATCH,{fallback or aggregate.SENSITIVE}')
                    for target, enabled in [('stash', value is True), ('mihomo', policy == 'daily')]:
                        for rule in ('RULE-SET,cn-ip,' + aggregate.CN, 'GEOIP,CN,' + aggregate.CN,
                                     'GEOSITE,category-ai-!cn,' + aggregate.AI,
                                     'GEOSITE,geolocation-!cn,' + aggregate.OVERSEAS,
                                     f'RULE-SET,ads-lite,{aggregate.ADS},no-resolve'):
                            self.assertEqual(rule in cfg[target]['rules'], enabled, (target, rule))
                    default = aggregate.SENSITIVE if policy == 'strict' else aggregate.OVERSEAS
                    self.assertEqual(cfg['mihomo']['rules'][-1], f'MATCH,{fallback or default}')
        self.fixture.plan.update(mihomo_main_policy='daily', unmatched_overseas='true')
        self.fixture.save_plan()
        with self.assertRaisesRegex(ValueError, 'unmatched_overseas'):
            self.fixture.generate()

    def test_manual_only_server_stays_manual_everywhere(self):
        cfg = self.render()
        for target in CLIENTS:
            with self.subTest(client=target):
                groups = {g['name']: g for g in cfg[target]['proxy-groups']}
                self.assertIn('manualsrv/Reality', groups[aggregate.MANUAL]['proxies'])
                for name in (aggregate.TRADING, aggregate.SOCIAL):
                    self.assertIn(aggregate.MANUAL, groups[name]['proxies'])
                automatic = {n for g in groups.values() if g['type'] != 'select' for n in g['proxies']}
                self.assertFalse(any(n.startswith('manualsrv/') for n in automatic))
                outputs = {p.name for p in self.fixture.output(target=target).parent.glob('routing-*.yaml')}
                self.assertEqual(outputs, {'routing-cstone.yaml', 'routing-gcloud.yaml', 'routing-lax.yaml'})
        for value, error in ((['missing'], '手动服务器必须存在'), (['manualsrv', 'manualsrv'], 'manual_only_sources'),
                             (['tradesrv'], '不能用作指定出口'), ('manualsrv', 'manual_only_sources')):
            with self.subTest(manual_only=value):
                self.fixture.plan['manual_only_sources'] = value
                self.fixture.save_plan()
                with self.assertRaisesRegex(ValueError, error):
                    self.fixture.generate()

    def test_trading_and_ordinary_catalogs_share_no_domain(self):
        def entries(path):
            return [(kind, value) for service in json.loads(path.read_text()).values()
                    for field, kind in (('domains', 'DOMAIN'), ('suffixes', 'DOMAIN-SUFFIX')) for value in service[field]]
        trading, ordinary = entries(ordinary_policy.TRADING_DATA), entries(ordinary_policy.DATA)
        self.assertTrue(trading and ordinary)
        for kind, value in trading:
            for other_kind, other in ordinary:
                self.assertFalse(ordinary_policy.domain_overlap(kind, value, other_kind, other), (value, other))

    def test_trading_catalog_gets_the_same_validation_as_the_ordinary_one(self):
        catalog = self.fixture.root / 'trading.json'
        protected = [('DOMAIN-SUFFIX', 'openai.com')]
        for suffix, message in (('googleapis.com', '共享云'), ('openai.com', '敏感域名重叠'),
                                ('Bad_Host.com', '格式无效'), ('nodot', '格式无效')):
            catalog.write_text(json.dumps({'t': {'domains': [], 'suffixes': [suffix], 'ip_cidrs': []}}))
            with self.assertRaisesRegex(ValueError, message):
                ordinary_policy.ordinary_rules(aggregate.TRADING, protected, catalog=catalog)
        catalog.write_text(json.dumps({'a': {'domains': [], 'suffixes': ['dup.example.com'], 'ip_cidrs': []},
                                       'b': {'domains': [], 'suffixes': ['dup.example.com'], 'ip_cidrs': []}}))
        with self.assertRaisesRegex(ValueError, '重复'):
            ordinary_policy.ordinary_rules(aggregate.TRADING, protected, catalog=catalog)
        # Generation applies it too, against the AI/sensitive hosts of the finished rule list.
        for suffix, message in (('googleapis.com', '共享云'), ('openai.com', '敏感域名重叠')):
            catalog.write_text(json.dumps({'t': {'domains': [], 'suffixes': [suffix], 'ip_cidrs': []}}))
            with mock.patch.object(aggregate, 'TRADING_DATA', catalog):
                with self.assertRaisesRegex(ValueError, message):
                    self.fixture.generate()
            self.assert_not_written()

    def test_trading_names_only_reality_and_social_only_reality_or_hy2(self):
        original = dict(self.fixture.plan)
        for key, value, error in (
                ('trading_proxy', 'tradesrv/HY2', '必须指定 Reality'), ('trading_proxy', 'tradesrv/AnyTLS', '必须指定 Reality'),
                ('trading_proxy', 'tradesrv/CDN', '必须指定 Reality'),
                ('social_proxy', 'socialsrv/AnyTLS', 'Reality 或 HY2'), ('social_proxy', 'socialsrv/CDN', 'Reality 或 HY2')):
            with self.subTest(**{key: value}):
                # Start every case from the original plan and no output, so one failing case cannot change the next.
                for target in CLIENTS:
                    self.fixture.output(target=target).unlink(missing_ok=True)
                self.fixture.plan = {**original, key: value}
                self.fixture.save_plan()
                with self.assertRaisesRegex(ValueError, error):
                    self.fixture.generate()
                self.assert_not_written()
        self.fixture.plan = original
        # Reality is also a valid social choice; the pool then starts with it and keeps the same-server HY2 behind it.
        self.fixture.plan['social_proxy'] = 'socialsrv/Reality'
        self.fixture.save_plan()
        for target, cfg in self.render().items():
            with self.subTest(client=target, social='Reality'):
                groups = {g['name']: g for g in cfg['proxy-groups']}
                self.assertEqual(groups[aggregate.SOCIAL_AUTO]['proxies'], ['socialsrv/Reality', 'socialsrv/HY2'])
                self.assertEqual(groups[aggregate.TRADING_AUTO]['proxies'], ['tradesrv/Reality', 'tradesrv/HY2'])

    def test_dedicated_pools_never_hold_cdn_or_anytls_or_an_unverified_hy2(self):
        # Give both dedicated servers a CDN node as well; AnyTLS is unverified and only manual already.
        for profile in ('trade', 'social'):
            path = self.fixture.root / 'profiles' / profile / 'deploy.conf'
            path.write_text(path.read_text().replace('CDN_ENABLE=false', 'CDN_ENABLE=true')
                            .replace('cdn.example.com', f'cdn-{profile}.example.com'))
            secrets =self.fixture.root / 'profiles' / profile / '.secrets.env'
            secrets.write_text(secrets.read_text().replace(fixtures.HY2_PIN, ''))
        self.fixture.plan['social_proxy'] = 'socialsrv/Reality'
        self.fixture.save_plan()
        for target, cfg in self.render().items():
            with self.subTest(client=target):
                groups = {g['name']: g for g in cfg['proxy-groups']}
                # The unpinned HY2 is not verified, so each pool holds only its Reality node.
                self.assertEqual(groups[aggregate.TRADING_AUTO]['proxies'], ['tradesrv/Reality'])
                self.assertEqual(groups[aggregate.SOCIAL_AUTO]['proxies'], ['socialsrv/Reality'])
        # An unverified HY2 cannot lead the social pool either.
        self.fixture.plan['social_proxy'] = 'socialsrv/HY2'
        self.fixture.save_plan()
        with self.assertRaisesRegex(ValueError, '已校验服务器证书'):
            self.fixture.generate()

    def test_google_ai_follow_covers_the_studio_backends_in_stash_and_every_mihomo_policy(self):
        hosts = ('geminiweb-pa.clients6.google.com', 'alkalimakersuite-pa.clients6.google.com',
                 'waa-pa.clients6.google.com', 'people-pa.clients6.google.com')
        ai_dns = ['https://1.1.1.1/dns-query', 'https://1.0.0.1/dns-query']

        def google_rules(cfg):
            return [r for r in cfg['rules'] if r.startswith('DOMAIN') and 'google' in r and r.endswith(',' + aggregate.AI)]
        strict_rules = {}
        for policy in ('strict', 'daily', 'balanced'):
            shutil.rmtree(self.fixture.root / 'clash-configs', ignore_errors=True)
            self.fixture.plan.update(mihomo_main_policy=policy, unmatched_overseas=True, google_ai_follow_sensitive=True)
            self.fixture.save_plan()
            for target, cfg in self.render().items():
                with self.subTest(policy=policy, client=target):
                    # Unmatched traffic goes overseas, so a host without its own rule would leave the AI group.
                    self.assertEqual(cfg['rules'][-1], f'MATCH,{aggregate.OVERSEAS}')
                    for host in hosts:
                        self.assertEqual(first_hit(cfg['rules'], host), aggregate.AI, host)
                        self.assertEqual(cfg['dns']['nameserver-policy'].get(host), ai_dns, host)
                    for host in ('gemini.google.com', 'aistudio.google.com', 'notebooklm.google.com'):
                        self.assertEqual(first_hit(cfg['rules'], host), aggregate.AI, host)
                    if (policy, target) in (('strict', 'stash'), ('strict', 'mihomo')):
                        strict_rules[target] = google_rules(cfg)
        # Strict Mihomo carries the very same Google AI host rules as Stash; it adds only the agy / Antigravity
        # process rules, which test_google_follow_sends_agy_and_antigravity_processes_to_ai_in_every_mihomo_policy covers.
        self.assertTrue(strict_rules['stash'])
        self.assertEqual(strict_rules['mihomo'], strict_rules['stash'])

    def test_google_follow_sends_agy_and_antigravity_processes_to_ai_in_every_mihomo_policy(self):
        # Given Google AI follows sensitive, which routes the Google AI processes to the AI group
        process_rules = [
            f'AND,((PROCESS-NAME,agy_acp_server.par),(DOMAIN-SUFFIX,googleapis.com)),{aggregate.AI}',
            f'AND,((PROCESS-NAME,localharness_external),(DOMAIN-SUFFIX,googleapis.com)),{aggregate.AI}',
            f'AND,((PROCESS-NAME,agy),(DOMAIN-SUFFIX,googleapis.com)),{aggregate.AI}',
            f'AND,((PROCESS-PATH,/Applications/Antigravity.app/Contents/Resources/bin/language_server),'
            f'(DOMAIN-SUFFIX,googleapis.com)),{aggregate.AI}']
        hosts = ('geminiweb-pa.clients6.google.com', 'alkalimakersuite-pa.clients6.google.com',
                 'waa-pa.clients6.google.com', 'people-pa.clients6.google.com')
        ai_dns = ['https://1.1.1.1/dns-query', 'https://1.0.0.1/dns-query']
        for policy in ('strict', 'daily', 'balanced'):
            shutil.rmtree(self.fixture.root / 'clash-configs', ignore_errors=True)
            self.fixture.plan.update(mihomo_main_policy=policy, unmatched_overseas=True, google_ai_follow_sensitive=True)
            self.fixture.save_plan()
            # When both clients render
            for target, cfg in self.render().items():
                with self.subTest(policy=policy, client=target):
                    found = [r for r in cfg['rules'] if r.startswith('AND,((PROCESS-') and '(DOMAIN-SUFFIX,googleapis.com))' in r]
                    # Then Mihomo carries the four process rules in every policy and Stash, which has no process matching, none
                    self.assertEqual(found, process_rules if target == 'mihomo' else [])
                    for host in hosts:
                        self.assertEqual(first_hit(cfg['rules'], host), aggregate.AI, host)
                        self.assertEqual(cfg['dns']['nameserver-policy'].get(host), ai_dns, host)
                    self.assertEqual(cfg['rules'][-1], f'MATCH,{aggregate.OVERSEAS}')

    def test_unmatched_overseas_must_be_a_boolean_when_present(self):
        for policy in ('strict', 'daily', 'balanced'):
            for value in (None, 'true', 'false', 0, 1, [], {}):
                with self.subTest(policy=policy, value=value):
                    self.fixture.plan.update(mihomo_main_policy=policy, unmatched_overseas=value)
                    self.fixture.save_plan()
                    with self.assertRaisesRegex(ValueError, 'unmatched_overseas 必须为布尔值'):
                        self.fixture.generate()
                    self.assert_not_written()

    def test_a_main_file_with_trading_and_social_groups_cannot_be_imported_as_a_snapshot(self):
        # Given the production intent, whose main file holds the trading and social groups (a daily Mihomo file is no source at all)
        self.fixture.plan['mihomo_main_policy'] = 'strict'
        self.fixture.save_plan()
        self.render()
        for target in CLIENTS:
            with self.subTest(client=target):
                name = f'main-{target}'
                # When it is imported as a snapshot, Then the import refuses before creating anything, naming no address
                with self.assertRaisesRegex(ValueError, f'专用分组「{aggregate.TRADING}」') as caught:
                    fixtures.import_snapshot(self.fixture.root, name, self.fixture.output(target=target))
                self.assertNotIn('203.0.113', str(caught.exception))
                self.assertFalse((self.fixture.root / 'profiles' / name).exists())

    def test_grok_is_not_a_social_service_and_its_domains_stay_with_ai(self):
        self.fixture.plan['social_services'] = ['youtube', 'grok']
        self.fixture.save_plan()
        with self.assertRaisesRegex(ValueError, 'grok 已移除.*x.com 上的 Grok 跟随 X'):
            self.fixture.generate()
        self.assert_not_written()
        for services in (['youtube', 'x'], ['youtube']):
            self.fixture.plan['social_services'] = services
            self.fixture.save_plan()
            for target, cfg in self.render().items():
                with self.subTest(client=target, social=services):
                    for host in ('grok.com', 'www.grok.com', 'api.x.ai', 'accounts.x.ai', 'grokipedia.com'):
                        self.assertEqual(first_hit(cfg['rules'], host), aggregate.AI, host)
                    # Grok inside x.com is not split out: it follows whatever X does.
                    self.assertEqual(first_hit(cfg['rules'], 'x.com') == aggregate.SOCIAL, 'x' in services)


if __name__ == '__main__':
    unittest.main()
