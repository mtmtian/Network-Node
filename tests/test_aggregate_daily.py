"""Preserve the deployed main policy without changing Stash or child policies."""
import hashlib
import json
import unittest

import test_aggregate as fixtures

ordinary_policy = fixtures.ordinary_policy


@unittest.skipUnless(fixtures.yaml, 'PyYAML required')
class AggregateDailyTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.AggregateTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        # Match the independently captured production node ordering using test credentials.
        sources = {s['name']: s for s in self.fixture.plan['sources']}
        self.fixture.plan['sources'] = [sources[name] for name in ('cstone', 'lax', 'gcloud')]
        self.fixture.plan['standalone'] = True
        self.fixture.save_plan()

    def outputs(self):
        return {str(p.relative_to(self.fixture.root / 'clash-configs')): fixtures.yaml.safe_load(p.read_text())
                for p in (self.fixture.root / 'clash-configs').rglob('*.yaml')}

    def test_daily_main_preserves_deployed_policy_and_other_outputs(self):
        # Given the existing strict plan, opt in only the Mihomo main output.
        self.fixture.generate()
        before = self.outputs()
        self.fixture.plan['mihomo_main_policy'] = 'daily'
        self.fixture.save_plan()
        self.fixture.generate()
        after = self.outputs()
        for name in before:
            if name != 'mihomo/routing.yaml':
                self.assertEqual(before[name], after[name], name)
        main = after['mihomo/routing.yaml']
        self.assertEqual(main['proxies'], before['mihomo/routing.yaml']['proxies'])
        # The two GeoSite categories complement the domain-only rule sets.
        categories = {'GEOSITE,category-ai-!cn,🤖 AI / Meta 服务',
                      'GEOSITE,geolocation-!cn,🌐 普通海外'}
        self.assertEqual(len(main['rules']), 429 + len(fixtures.GOOGLE_WEB_NEW_RULES)
                         + len(fixtures.NEW_TRADING_RULES) + len(fixtures.NEW_AI_RULES)
                         + len(fixtures.NEW_SOCIAL_RULES) + len(categories))
        self.assertEqual(len(main['rules']), 461)
        self.assertEqual(sum('lightpanda' in rule for rule in main['rules']), 10)
        self.assertEqual(main['rules'][-3:], ['RULE-SET,cn-ip,🇨🇳 国内流量',
                                             'GEOIP,CN,🇨🇳 国内流量', 'MATCH,🌐 普通海外'])
        self.assertLess(main['rules'].index('DOMAIN-SUFFIX,smoot.apple.com,🤖 AI / Meta 服务'),
                        main['rules'].index('DOMAIN-SUFFIX,apple.com,🍎 Apple 基础服务'))
        self.assertIn('AND,((PROCESS-NAME,agy),(DOMAIN-SUFFIX,googleapis.com)),🤖 AI / Meta 服务', main['rules'])
        self.assertIn('AND,((PROCESS-PATH,/Applications/Antigravity.app/Contents/Resources/bin/language_server),(DOMAIN-SUFFIX,googleapis.com)),🤖 AI / Meta 服务', main['rules'])
        for dependency in ('DOMAIN,maps.googleapis.com,🤖 AI / Meta 服务',
                           'DOMAIN-SUFFIX,withpersona.com,🤖 AI / Meta 服务',
                           'DOMAIN-SUFFIX,frompersona.com,🤖 AI / Meta 服务',
                           'DOMAIN-SUFFIX,sentry.io,🤖 AI / Meta 服务',
                           'DOMAIN-KEYWORD,sentry,🤖 AI / Meta 服务',
                           'DOMAIN-KEYWORD,datadog,🤖 AI / Meta 服务',
                           'DOMAIN-KEYWORD,sift,🤖 AI / Meta 服务'):
            self.assertIn(dependency, main['rules'])
        self.assertLess(main['rules'].index('AND,((PROCESS-NAME,agy),(DOMAIN-SUFFIX,googleapis.com)),🤖 AI / Meta 服务'),
                        main['rules'].index('RULE-SET,cn-ip,🇨🇳 国内流量'))
        self.assertLess(main['rules'].index('AND,((PROCESS-PATH,/Applications/Antigravity.app/Contents/Resources/bin/language_server),(DOMAIN-SUFFIX,googleapis.com)),🤖 AI / Meta 服务'),
                        main['rules'].index('RULE-SET,cn-ip,🇨🇳 国内流量'))
        self.assertEqual(main['dns']['nameserver'], ['https://8.8.8.8/dns-query', 'https://8.8.4.4/dns-query'])

        # Independent 2026-11-04 production baseline, captured BEFORE implementation.
        # 2026-11-09: rules/DNS add only muse.ai, grokbot.com and grokipedia.com;
        # fixed-fixture comparison verified all other fields and rule order unchanged.
        # 2026-11-10: adds only two DNS.SB IP-CIDR rules and appends DNS.SB to each sensitive
        # resolver list; fixed-fixture comparison verified nothing else changed.
        # Canonical JSON hashes cover every field and rule position, not credentials.
        expected = {
            'rules': '1186d11826ec369fd6b7007aeaeef0d161d700a191ca866f285c2e51db650823',
            'dns': 'dbb188876547c5876017d409de486cbcdf663299f84b4f05679d7a002593b80e',
            'rule-providers': '33888f3e51d297f73cfb603dab7b7d31ae5c559264eab07a4cf9b46bffb3a770',
            'proxy-groups': '09d5331a573248ae6c1e7d46a9be127f08ab5b68f1518cd0d151f35228a87503',
        }
        # Remove only the newly approved routes and DNS entries before comparing
        # to the independently captured baseline above.
        added_rules = {f'{match},🤖 AI / Meta 服务' for match in fixtures.GOOGLE_WEB_NEW_RULES}
        added_dns = {('+.' if kind == 'DOMAIN-SUFFIX' else '') + host
                     for kind, host in (match.split(',') for match in fixtures.GOOGLE_WEB_NEW_RULES)}
        rule_order = main['rules']
        for rule in added_rules:
            self.assertEqual(rule_order.count(rule), 1)
            self.assertLess(rule_order.index(rule), rule_order.index('RULE-SET,cn,🇨🇳 国内流量'))
        # 2026-12-15 adds only: seven IBKR hosts, eleven AI hosts and five YouTube/Telegram hosts, plus
        # DNS entries for them. The whole IBKR/TradingView list also moves, unchanged, from its old slot
        # (right before the first Spotify host) to one block ahead of the sensitive rules; every other rule keeps its place.
        trading_catalog = json.loads(ordinary_policy.TRADING_DATA.read_text())
        trading_rules = [f'DOMAIN-SUFFIX,{host},🌐 普通海外'
                         for service in trading_catalog.values() for host in service['suffixes']]
        new_trading = {f'{match},🌐 普通海外' for match in fixtures.NEW_TRADING_RULES}
        first = rule_order.index(trading_rules[0])
        self.assertEqual(rule_order[first:first + len(trading_rules)], trading_rules)
        self.assertLess(first, rule_order.index('DOMAIN-SUFFIX,anthropic.com,🤖 AI / Meta 服务'))
        self.assertLess(first, rule_order.index('RULE-SET,cn,🇨🇳 国内流量'))
        ai_rules = {f'{match},🤖 AI / Meta 服务' for match in fixtures.NEW_AI_RULES}
        social_rules = {f'{match},🌐 普通海外' for match in fixtures.NEW_SOCIAL_RULES}
        for rule in categories:
            self.assertEqual(rule_order.count(rule), 1)
        added_rules |= ai_rules | social_rules | categories
        moved = [rule for rule in trading_rules if rule not in new_trading]
        rest = [rule for rule in rule_order if rule not in added_rules | set(trading_rules)]
        # Reverse exactly the approved ad-list option for the historical digest.
        ads = 'RULE-SET,ads-lite,🛑 屏蔽流量'
        self.assertEqual(rest.count(ads + ',no-resolve'), 1)
        rest[rest.index(ads + ',no-resolve')] = ads
        restore = rest.index('DOMAIN,audio-ak-spotify-com.akamaized.net,🌐 普通海外')
        added_dns |= {('+.' if kind == 'DOMAIN-SUFFIX' else '') + host
                      for kind, host in (rule.split(',')[:2] for rule in ai_rules)}
        overseas_dns = {('+.' if kind == 'DOMAIN-SUFFIX' else '') + host
                        for kind, host in (rule.split(',')[:2] for rule in new_trading | social_rules)}
        for name in overseas_dns:
            self.assertEqual(main['dns']['nameserver-policy'][name], main['dns']['nameserver'])
        baseline = main | {'rules': rest[:restore] + moved + rest[restore:],
                           'dns': main['dns'] | {'nameserver-policy': {
                               name: servers for name, servers in main['dns']['nameserver-policy'].items()
                               if name not in added_dns | overseas_dns}},
                           'proxy-groups': [g.copy() for g in main['proxy-groups']]}
        # Check the current VPS fixture before restoring only the retired backup for the historical hash.
        groups = {g['name']: g for g in baseline['proxy-groups']}
        names = [f'{alias}/{protocol}' for alias in ('cstone', 'lax', 'gcloud')
                 for protocol in ('Reality', 'HY2', 'AnyTLS')]
        self.assertEqual(groups['🛡 敏感服务']['proxies'], ['cstone/Reality', 'gcloud/Reality'])
        self.assertEqual(groups['🔧 手动选择']['proxies'], names)
        groups['🛡 敏感服务']['proxies'] = ['cstone/Reality', 'gcloud/CDN']
        for group in ('🔧 手动选择', '⚡ 自动测速'):
            groups[group]['proxies'] = names + ['gcloud/CDN']
        auto = next(g for g in main['proxy-groups'] if g['name'] == '⚡ 自动测速')
        self.assertEqual(auto['proxies'], ['lax/Reality'])
        for name in added_dns:
            self.assertEqual(main['dns']['nameserver-policy'][name],
                             ['https://1.1.1.1/dns-query', 'https://1.0.0.1/dns-query'])
        for section, digest in expected.items():
            actual = json.dumps(baseline[section], sort_keys=True, ensure_ascii=False, separators=(',', ':'))
            self.assertEqual(hashlib.sha256(actual.encode()).hexdigest(), digest, section)
        self.assertEqual(self.fixture.generate(check=True), 0)

    def test_daily_google_ai_proxy_changes_only_the_google_ai_rules(self):
        self.fixture.plan['mihomo_main_policy'] = 'daily'
        self.fixture.save_plan()
        self.fixture.generate()
        before = self.outputs()
        self.fixture.plan['mihomo_agy_proxy'] = 'gcloud/Reality'
        self.fixture.save_plan()
        self.fixture.generate()
        after = self.outputs()
        main = after['mihomo/routing.yaml']
        before_main = before['mihomo/routing.yaml']
        self.assertTrue(
            {name: config for name, config in after.items() if name != 'mihomo/routing.yaml'}
            == {name: config for name, config in before.items() if name != 'mihomo/routing.yaml'},
            'non-Mihomo outputs changed')

        expected_rules = [
            'AND,((PROCESS-NAME,agy_acp_server.par),(DOMAIN-SUFFIX,googleapis.com)),gcloud/Reality',
            'AND,((PROCESS-NAME,localharness_external),(DOMAIN-SUFFIX,googleapis.com)),gcloud/Reality',
            'AND,((PROCESS-NAME,agy),(DOMAIN-SUFFIX,googleapis.com)),gcloud/Reality',
            'AND,((PROCESS-PATH,/Applications/Antigravity.app/Contents/Resources/bin/language_server),'
            '(DOMAIN-SUFFIX,googleapis.com)),gcloud/Reality',
            'DOMAIN-SUFFIX,aistudio.google.com,gcloud/Reality',
            'DOMAIN-SUFFIX,ai.google.dev,gcloud/Reality',
            'DOMAIN-SUFFIX,generativelanguage.googleapis.com,gcloud/Reality',
            'DOMAIN,accounts.google.com,gcloud/Reality',
            'DOMAIN,oauth2.googleapis.com,gcloud/Reality',
            'DOMAIN-SUFFIX,gemini.google.com,gcloud/Reality',
            'DOMAIN,geminiweb-pa.clients6.google.com,gcloud/Reality',
        ]
        added_pins = [f'{match},gcloud/Reality' for match in fixtures.GOOGLE_WEB_RULES]
        expected_rules.extend(added_pins)
        rules = main['rules']
        indexes = [rules.index(rule) for rule in expected_rules]
        self.assertTrue(all(rules.count(rule) == 1 for rule in expected_rules))
        self.assertEqual(indexes, list(range(indexes[0], indexes[0] + len(expected_rules))))
        old_ai_rules = [rule.replace('gcloud/Reality', '🤖 AI / Meta 服务')
                        for rule in expected_rules if rule not in added_pins]
        baseline_other_rules = list(before_main['rules'])
        for rule in old_ai_rules:
            reverse_index = baseline_other_rules[::-1].index(rule)
            del baseline_other_rules[len(baseline_other_rules) - reverse_index - 1]
        self.assertTrue(
            [rule for rule in rules if rule not in expected_rules] == baseline_other_rules,
            'daily rules other than the Google AI routes changed')
        for section in main.keys() - {'rules'}:
            self.assertTrue(main[section] == before_main[section], f'{section} changed')
        app_rule = next(i for i, rule in enumerate(rules) if rule.startswith('PROCESS-PATH-REGEX,'))
        ai_rule = rules.index('RULE-SET,ai,🤖 AI / Meta 服务')
        self.assertLess(indexes[-1], app_rule)
        self.assertLess(indexes[-1], ai_rule)
        self.assertIn('DOMAIN-SUFFIX,anthropic.com,🤖 AI / Meta 服务', rules)
        self.assertIn('DOMAIN,maps.googleapis.com,🤖 AI / Meta 服务', rules)
        self.assertIn('RULE-SET,cn-ip,🇨🇳 国内流量', rules[-3])
        self.assertEqual(main['rules'][-3:], ['RULE-SET,cn-ip,🇨🇳 国内流量',
                                             'GEOIP,CN,🇨🇳 国内流量', 'MATCH,🌐 普通海外'])
        self.assertEqual(self.fixture.generate(check=True), 0)

    def test_unknown_policy_fails_before_writing(self):
        self.fixture.generate()
        before = self.outputs()
        self.fixture.plan['mihomo_main_policy'] = 'typo'
        self.fixture.save_plan()
        with self.assertRaisesRegex(ValueError, 'mihomo_main_policy'):
            self.fixture.generate()
        self.assertEqual(self.outputs(), before)

    def test_daily_requires_shared_identity(self):
        self.fixture.plan.pop('credential_identity')
        self.fixture.plan.update(devices=['mac', 'iphone'], client='stash', standalone=False,
                                 mihomo_main_policy='daily')
        self.fixture.save_plan()
        with self.assertRaisesRegex(ValueError, '共享身份'):
            self.fixture.generate()


if __name__ == '__main__':
    unittest.main()
