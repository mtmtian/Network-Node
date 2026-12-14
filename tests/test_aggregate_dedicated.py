"""Dedicated trading/social pools, Google AI following the sensitive group, and manual-only servers."""
import re
import shutil
import unittest

import test_aggregate as fixtures

aggregate = fixtures.aggregate
CLIENTS = ('stash', 'mihomo')
GROUP_TARGETS = {'DIRECT', 'REJECT', 'no-resolve'}


@unittest.skipUnless(fixtures.yaml, 'PyYAML required')
class DedicatedPoolsTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.AggregateTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.shared_plan()
        root = self.fixture.root / 'profiles'
        for profile, alias in (('hongkong', 'hk'), ('japan', 'jptri'), ('spare', 'spare')):
            shutil.copytree(root / 'fast', root / profile)
            self.fixture.plan['sources'].append({'profile': profile, 'name': alias})
        self.fixture.pin_hy2('hongkong', 'japan')
        # The production intent, with synthetic credentials only.
        self.fixture.plan.update(
            standalone=True, mihomo_main_policy='daily', google_ai_follow_sensitive=True,
            trading_proxy='hk/Reality', social_proxy='jptri/HY2', trading_manual_alternatives=True,
            social_services=['youtube', 'telegram', 'threads', 'x'], unmatched_overseas=True,
            manual_only_sources=['spare'])
        self.fixture.save_plan()

    def render(self):
        self.assertEqual(self.fixture.generate(), 0)
        return {target: fixtures.yaml.safe_load(self.fixture.output(target=target).read_text())
                for target in CLIENTS}

    def test_trading_and_social_pools_follow_the_agreed_defaults(self):
        for target, cfg in self.render().items():
            with self.subTest(client=target):
                nodes = [p['name'] for p in cfg['proxies']]
                groups = {g['name']: g for g in cfg['proxy-groups']}
                self.assertNotIn(aggregate.GOOGLE_AI, groups)
                self.assertEqual(groups[aggregate.TRADING]['proxies'], [aggregate.TRADING_AUTO, aggregate.TRADING_MANUAL])
                self.assertEqual(groups[aggregate.TRADING_AUTO]['type'], 'fallback')
                # Reality first, pinned HY2 as same-server backup; unverified AnyTLS never automatic.
                self.assertEqual(groups[aggregate.TRADING_AUTO]['proxies'], ['hk/Reality', 'hk/HY2'])
                self.assertEqual(groups[aggregate.SOCIAL]['proxies'], [aggregate.SOCIAL_AUTO, aggregate.SOCIAL_MANUAL])
                self.assertEqual(groups[aggregate.SOCIAL_AUTO]['type'], 'url-test')
                self.assertEqual(groups[aggregate.SOCIAL_AUTO]['proxies'], ['jptri/HY2', 'jptri/Reality'])
                for name, first in ((aggregate.TRADING_MANUAL, ['hk/Reality', 'hk/HY2']),
                                    (aggregate.SOCIAL_MANUAL, ['jptri/HY2', 'jptri/Reality'])):
                    # Every node, own pool first, and no other group, so a rescue choice moves nothing else.
                    members = groups[name]['proxies']
                    self.assertEqual(members[:2], first)
                    self.assertEqual(sorted(members), sorted(nodes))
                for name in ('hk/AnyTLS', 'jptri/AnyTLS', 'spare/Reality', 'cstone/Reality'):
                    self.assertIn(name, groups[aggregate.TRADING_MANUAL]['proxies'])
                self.assertEqual(groups[aggregate.MANUAL]['proxies'], nodes)
                self.assertEqual(groups[aggregate.OVERSEAS]['proxies'],
                                 [aggregate.AUTO, aggregate.SENSITIVE, aggregate.MANUAL])
                automatic = {n for g in groups.values() if g['type'] != 'select' for n in g['proxies']}
                self.assertFalse({n for n in automatic if n.startswith('hk/')} - {'hk/Reality', 'hk/HY2'})
                self.assertFalse(any(n.startswith('hk/') for g in groups.values()
                                     if g['type'] == 'url-test' for n in g['proxies']))
                self.assertFalse(any(n.startswith(('hk/', 'jptri/', 'spare/')) for n in groups[aggregate.AUTO]['proxies']))
                self.assertFalse(any(n.endswith('/AnyTLS') for n in automatic - set(groups[aggregate.AUTO]['proxies'])))
                self.assertEqual(groups[aggregate.SENSITIVE]['proxies'], ['cstone/Reality', 'gcloud/CDN'])
                self.assertEqual(groups[aggregate.SENSITIVE]['type'], 'select' if target == 'mihomo' else 'fallback')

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
                app = [i for i, r in enumerate(rules) if r.startswith('PROCESS-') and r.endswith(',' + aggregate.TRADING)]
                self.assertEqual(len(app), 2 if target == 'stash' else 1)
                domain_routes = [i for i, r in enumerate(rules) if r.endswith(',' + aggregate.TRADING) and i not in app]
                # Client leftovers come after every domain rule and only before CN IP fallbacks and MATCH.
                self.assertLess(max(domain_routes), min(app))
                self.assertFalse([r for r in rules[max(app) + 1:-1] if not r.startswith(('RULE-SET,cn-ip', 'GEOIP,CN'))])
                self.assertLess(rules.index('RULE-SET,ads-lite,' + aggregate.ADS), min(app))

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

    def test_unmatched_traffic_default_is_opt_in(self):
        self.fixture.plan['unmatched_overseas'] = False
        self.fixture.save_plan()
        cfg = self.render()
        # Stash strict keeps its sensitive fallback; daily Mihomo already used ordinary overseas.
        self.assertEqual(cfg['stash']['rules'][-1], f'MATCH,{aggregate.SENSITIVE}')
        self.assertEqual(cfg['mihomo']['rules'][-1], f'MATCH,{aggregate.OVERSEAS}')
        self.fixture.plan['unmatched_overseas'] = 'true'
        self.fixture.save_plan()
        with self.assertRaisesRegex(ValueError, 'unmatched_overseas'):
            self.fixture.generate()

    def test_manual_only_server_stays_manual_everywhere(self):
        cfg = self.render()
        for target in CLIENTS:
            with self.subTest(client=target):
                groups = {g['name']: g for g in cfg[target]['proxy-groups']}
                for name in (aggregate.MANUAL, aggregate.TRADING_MANUAL, aggregate.SOCIAL_MANUAL):
                    self.assertIn('spare/Reality', groups[name]['proxies'])
                automatic = {n for g in groups.values() if g['type'] != 'select' for n in g['proxies']}
                self.assertFalse(any(n.startswith('spare/') for n in automatic))
                outputs = {p.name for p in self.fixture.output(target=target).parent.glob('routing-*.yaml')}
                self.assertEqual(outputs, {'routing-cstone.yaml', 'routing-gcloud.yaml', 'routing-lax.yaml'})
        for value, error in ((['missing'], '手动服务器必须存在'), (['spare', 'spare'], 'manual_only_sources'),
                             (['hk'], '不能用作指定出口'), ('spare', 'manual_only_sources')):
            with self.subTest(manual_only=value):
                self.fixture.plan['manual_only_sources'] = value
                self.fixture.save_plan()
                with self.assertRaisesRegex(ValueError, error):
                    self.fixture.generate()

    def test_trading_client_process_rules_match_only_the_two_apps(self):
        cfg = self.render()
        regex = next(r for r in cfg['mihomo']['rules'] if r.startswith('PROCESS-PATH-REGEX,') and 'TradingView' in r)
        pattern = re.compile(regex.split(',')[1])
        for path in ('/Applications/TradingView.app/Contents/MacOS/TradingView',
                     '/Applications/TradingView.app/Contents/Frameworks/TradingView Helper.app/Contents/MacOS/TradingView Helper',
                     '/Users/someone/Applications/IBKR Desktop/IBKR Desktop.app/Contents/MacOS/JavaApplicationStub',
                     '/Users/someone/Applications/IBKR Desktop/.install4j/jre.bundle/Contents/Home/bin/java',
                     '/Users/someone/Applications/IBKR Desktop/lib/qt/Frameworks/QtWebEngineCore.framework/Versions/A/'
                     'Helpers/QtWebEngineProcess.app/Contents/MacOS/QtWebEngineProcess',
                     '/Applications/IBKR Desktop/IBKR Desktop.app/Contents/MacOS/JavaApplicationStub'):
            self.assertTrue(pattern.match(path), path)
        for path in ('/Applications/Other.app/Contents/MacOS/JavaApplicationStub',
                     '/usr/bin/java', '/Applications/TradingViewer.app/Contents/MacOS/x',
                     '/Applications/Qt Creator.app/Contents/Frameworks/QtWebEngineProcess',
                     '/tmp/Applications/TradingView.app/x', '/Users/a/b/Applications/IBKR Desktop/x'):
            self.assertFalse(pattern.match(path), path)
        stash = [r for r in cfg['stash']['rules'] if r.startswith('PROCESS-NAME,') and r.endswith(aggregate.TRADING)]
        self.assertEqual(stash, [f'PROCESS-NAME,/Applications/TradingView.app/,{aggregate.TRADING}',
                                 f'PROCESS-NAME,/Applications/IBKR Desktop/IBKR Desktop.app/,{aggregate.TRADING}'])


if __name__ == '__main__':
    unittest.main()
