"""Exercise the example plans against generated nodes and a local-only publisher."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest import mock
import urllib.parse

import yaml
import test_aggregate as fixtures
import subscription
from client_output import write_outputs

ROOT = Path(__file__).resolve().parents[1]
AI, WORLD, TRADE = '🤖 AI 与账号', '🌐 普通海外', '📈 交易'
CN, ADS, MANUAL = '🇨🇳 国内直连', '🛑 广告拦截', '🔧 手动选择'
PRIMARY, HK = '🌐 普通海外·主备', '📈 交易·主备'
AI_AUTO = '🤖 AI 与账号·同机容灾'
AI_HOSTS = ('claude.ai', 'chatgpt.com', 'gemini.google.com', 'instagram.com', 'tiktok.com',
            'ads.google.com', 'guzzoni.apple.com', 'apple-relay.apple.com', 'smoot.apple.com',
            'mask.icloud.com', 'mask-h2.icloud.com', 'mask-api.icloud.com', 'mask.apple-dns.net',
            'mask-t.apple-dns.net', 'mask-api.fe.apple-dns.net', 'cp4.cloudflare.com')
WORLD_HOSTS = ('x.com', 'youtube.com', 't.me', 'threads.net', 'netflix.com', 'github.com', 'unknown.example')
TRADE_HOSTS = ('ibkr.com', 'interactivebrokers.hk', 'ibllc.com.cn', 'tradingview.com')
CN_HOSTS = ('apple.com', 'icloud.com', 'www.icloud.com', 'www.apple.com', 'open.spotify.com',
            'audio-ak-spotify-com.akamaized.net', 'baidu.com')


def first_hit(rules, host):
    # Deliberate overlap tests priority independently of mutable remote catalogs.
    catalogs = {'cn': {'baidu.com', 'interactivebrokers.hk', 'ibllc.com.cn', 'line.me'},
                'apple-cn': {'guzzoni.apple.com', 'mask.icloud.com', 'www.apple.com'},
                'ordinary-line': {'line.me'}, 'ordinary-threads': {'threads.net'},
                'ads-lite': {'ads.google.com', 'blocked.example'},
                'category-ai-!cn': {'dynamic-ai.example'}}
    for rule in rules:
        kind, value, *rest = rule.split(',')
        if kind == 'MATCH':
            return value
        if ((kind == 'DOMAIN' and host == value)
                or (kind == 'DOMAIN-SUFFIX' and (host == value or host.endswith('.' + value)))
                or (kind == 'DOMAIN-KEYWORD' and value in host)
                or (kind in ('GEOSITE', 'RULE-SET') and host in catalogs.get(value, ()))):
            return rest[0]


def resolver(dns, host):
    policies = dns['nameserver-policy']
    if host in policies:
        return policies[host]
    labels = host.split('.')
    for start in range(len(labels)):
        suffix = '+.' + '.'.join(labels[start:])
        if suffix in policies:
            return policies[suffix]
    return policies['geosite:cn'] if host == 'baidu.com' else dns['nameserver']


class CompactTest(unittest.TestCase):
    source_name = 'example-jp'

    def setUp(self):
        self.f = fixtures.AggregateTest()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.f.add_source('trade', 'hk', pin=True)
        self.f.pin_hy2('primary')

    def plan(self, multi):
        name = 'compact-routing' if multi else 'compact-jp'
        self.f.plan = json.loads((ROOT / 'config' / (name + '.json.example')).read_text())
        self.f.save_plan()

    def test_visible_order_members_first_hits_and_dns(self):
        for multi in (False, True):
            self.plan(multi)
            self.assertEqual(self.f.generate(), 0)
            self.assertEqual(self.f.generate(check=True), 0)
            for target in ('stash', 'mihomo'):
                with self.subTest(multi=multi, target=target):
                    cfg = yaml.safe_load(self.f.output(target).read_text())
                    nodes = [f'{a}/{p}' for a in (('jp', 'hk', 'lax') if multi else ('jp',))
                             for p in ('Reality', 'HY2', 'AnyTLS')]
                    self.assertEqual([p['name'] for p in cfg['proxies']], nodes)
                    visible = [(AI, [AI_AUTO, 'jp/Reality', 'jp/HY2', 'jp/AnyTLS']),
                               (WORLD, [PRIMARY, MANUAL])]
                    hidden = [(AI_AUTO, ['jp/Reality', 'jp/HY2']),
                              (PRIMARY, ['jp/Reality', 'jp/HY2'] + (['lax/Reality'] if multi else []))]
                    if multi:
                        visible.append((TRADE, [HK, MANUAL]))
                        hidden.append((HK, ['hk/Reality', 'hk/HY2']))
                    visible.extend([(CN, ['DIRECT', WORLD]), (ADS, ['REJECT', 'DIRECT']), (MANUAL, nodes)])
                    groups = cfg['proxy-groups']
                    self.assertEqual([(g['name'], g['proxies']) for g in groups if not g.get('hidden')], visible)
                    self.assertEqual([(g['name'], g['proxies']) for g in groups if g.get('hidden')], hidden)
                    for g in groups:
                        self.assertEqual(g['type'], 'fallback' if g.get('hidden') else 'select')
                    rules, dns = cfg['rules'], cfg['dns']
                    for group, hosts, ips in (
                            (AI, AI_HOSTS, ['1.1.1.1', '1.0.0.1']),
                            (WORLD, WORLD_HOSTS, ['8.8.8.8', '8.8.4.4']),
                            (TRADE if multi else WORLD, TRADE_HOSTS, ['8.8.8.8', '8.8.4.4']),
                            (CN, CN_HOSTS, ['223.5.5.5', '120.53.53.53'])):
                        for host in hosts:
                            self.assertEqual(first_hit(rules, host), group, host)
                            self.assertEqual(resolver(dns, host), [f'https://{ip}/dns-query' for ip in ips], host)
                    self.assertEqual(first_hit(rules, 'line.me'), AI)
                    self.assertEqual(first_hit(rules, 'dynamic-ai.example'), AI)
                    self.assertEqual(first_hit(rules, 'blocked.example'), ADS)
                    self.assertEqual(dns['nameserver-policy']['geosite:line'], resolver(dns, 'claude.ai'))
                    self.assertIn(f'RULE-SET,icloud-private-relay,{AI}', rules)
                    self.assertIn(f'RULE-SET,ads-lite,{ADS},no-resolve', rules)
                    self.assertEqual(rules[-4:], [f'GEOSITE,geolocation-!cn,{WORLD}', f'RULE-SET,cn-ip,{CN}',
                                                  f'GEOIP,CN,{CN}', f'MATCH,{WORLD}'])
                    self.assertEqual(sum('PROCESS-NAME,lightpanda' in r for r in rules[:10]),
                                     10 if target == 'mihomo' else 0)
                    self.assertEqual(sum('DOMAIN-REGEX,.' in r and r.endswith(',' + TRADE) for r in rules),
                                     int(multi and target == 'mihomo'))
                    for rule in rules:
                        dest = rule.removesuffix(',no-resolve').rsplit(',', 1)[1]
                        self.assertIn(dest, {'DIRECT', 'REJECT', *(name for name, _ in visible)}, rule)

    def test_ai_uses_sensitive_alias_and_keeps_unverified_backup_manual(self):
        self.plan(True)
        self.f.plan['sensitive'] = ['lax/Reality']  # No HY2 certificate pin on fast.
        self.f.save_plan()
        self.f.generate()
        for client in ('stash', 'mihomo'):
            cfg = yaml.safe_load(self.f.output(client).read_text())
            groups = {g['name']: g['proxies'] for g in cfg['proxy-groups']}
            self.assertEqual(groups[AI], [AI_AUTO, 'lax/Reality', 'lax/HY2', 'lax/AnyTLS'])
            self.assertEqual(groups[AI_AUTO], ['lax/Reality'])
            self.assertEqual(groups[PRIMARY], ['jp/Reality', 'jp/HY2', 'lax/Reality'])

    def test_order_can_move_off_jp_and_unverified_nodes_stay_manual(self):
        self.plan(True)
        self.f.plan['overseas_fallback'] = ['lax/HY2', 'lax/Reality', 'jp/Reality']
        self.f.save_plan()
        self.f.generate()
        for client in ('stash', 'mihomo'):
            groups = {g['name']: g['proxies'] for g in yaml.safe_load(self.f.output(client).read_text())['proxy-groups']}
            self.assertEqual(groups[PRIMARY], ['lax/Reality', 'jp/Reality'])
            self.assertIn('lax/HY2', groups[MANUAL])

    def test_invalid_pools_and_hidden_sharing_preserve_previous_outputs(self):
        self.plan(True)
        self.f.generate()
        outputs = {self.f.output(c): self.f.output(c).read_bytes() for c in ('stash', 'mihomo')}
        for pool in (None, [], 'jp/Reality', ['jp/Reality'] * 2, ['jp/Reality', 'hk/HY2'],
                     ['lax/AnyTLS'], ['missing/Reality'], [[]]):
            with self.subTest(pool=pool):
                self.f.plan['overseas_fallback'] = pool
                self.f.save_plan()
                with self.assertRaisesRegex(ValueError, 'overseas_fallback'):
                    self.f.generate()
        for extra in ({'sensitive': ['jp/Reality', 'lax/Reality']},
                      {'sensitive': ['jp/Reality', 'hk/Reality']}, {'standalone': True},
                      {'social_proxy': 'lax/Reality'}, {'mihomo_main_policy': 'daily'}):
            self.plan(True)
            self.f.plan.update(extra)
            self.f.save_plan()
            with self.assertRaises(ValueError):
                self.f.generate()
        self.plan(True)
        state = self.f.root / 'profiles'
        shutil.copyfile(state / 'primary/.secrets.env', state / 'fast/.secrets.env')
        with self.assertRaisesRegex(ValueError, '服务器隔离冲突'):
            self.f.generate()
        for path, before in outputs.items():
            self.assertEqual(path.read_bytes(), before)

    @unittest.skipUnless(os.environ.get('MIHOMO_BIN'), 'set MIHOMO_BIN for kernel validation')
    def test_mihomo_checks_both_examples(self):
        if os.environ.get('MIHOMO_DATA_DIR'):
            for name in ('geoip.dat', 'geosite.dat', 'ASN.mmdb', 'Country.mmdb'):
                shutil.copyfile(Path(os.environ['MIHOMO_DATA_DIR']) / name, self.f.root / name)
        for multi in (False, True):
            with self.subTest(multi=multi):
                self.plan(multi)
                self.f.generate(target='mihomo')
                subprocess.run([os.environ['MIHOMO_BIN'], '-t', '-d', self.f.root, '-f', self.f.output('mihomo')],
                               timeout=120, check=True)

    def test_publish_existing_source_name_checks_real_aggregate_and_keeps_ownership(self):
        self.plan(False)
        root = self.f.root
        source, profile = self.source_name, 'jp-compact'
        (root / 'profiles/primary').rename(root / 'profiles' / source)
        self.f.plan['sources'][0]['profile'] = source
        self.f.save_plan()
        (root / 'profiles/routing').rename(root / 'profiles' / profile)
        shutil.copyfile(ROOT / 'aggregate.py', root / 'aggregate.py')
        (root / 'core').symlink_to(ROOT / 'core')
        directory = root / 'clash-configs/mihomo'
        old = directory / (source + '.yaml')
        write_outputs(directory, source, {old: 'existing output\n'})
        fixtures.aggregate.generate(root, profile, target='mihomo')
        current = directory / (profile + '.yaml')
        data = current.read_bytes()
        owners = json.loads((directory / '.network-node-outputs.json').read_text())
        self.assertEqual({k: list(v) for k, v in owners.items()}, {source: [old.name], profile: [current.name]})
        self.assertEqual(old.read_text(), 'existing output\n')
        config = {'account_id': 'a' * 32, 'kv_namespaces': [{'binding': 'CONFIGS', 'id': 'b' * 32}]}
        argv = ['subscription.py', 'publish', '--profile', profile, '--subscription-name', source]
        with (mock.patch.object(subscription, 'ROOT', root), mock.patch.object(sys, 'argv', argv),
              mock.patch.object(subscription, 'settings', return_value=(config, 'https://example.invalid')),
              mock.patch.object(subscription, 'keychain_token', return_value='fixture'),
              mock.patch.object(subscription, 'auth_token', return_value='fixture'),
              mock.patch.object(subscription, 'Cloudflare') as cloud,
              mock.patch.object(subscription, 'fetch_subscription') as fetch):
            cloud.return_value.request.side_effect = [None, data]
            fetch.side_effect = [(200, data, {}), (404, b'', {}), (404, b'', {})] * 2
            subscription.main()
            argv[1] = 'verify'
            subscription.main()
            calls = cloud.return_value.request.call_args_list
            self.assertEqual(len(calls), 2)
            self.assertTrue(calls[0].args[0].endswith(f'/values/mihomo%2F{source}.yaml'))
            self.assertEqual(calls[0].kwargs, {'method': 'PUT', 'content': data})
            self.assertEqual(calls[1], mock.call(calls[0].args[0], raw=True))
            self.assertEqual(len(fetch.call_args_list), 6)
            for call in fetch.call_args_list:
                self.assertEqual(urllib.parse.urlsplit(call.args[0]).path, f'/mihomo/{source}.yaml')
            argv[1] = 'publish'
            argv[-1] = 'routing'
            with self.assertRaises(subscription.PublishError):
                subscription.main()
            argv[-1] = source
            plan_path = root / 'profiles' / profile / 'aggregate.json'
            for overrides in ({'mihomo_main_policy': 'daily'},
                              {'sources': self.f.plan['sources'] + [{'profile': 'fast', 'name': 'lax'}]}):
                plan_path.write_text(json.dumps(self.f.plan | overrides))
                with self.assertRaisesRegex(subscription.PublishError, '唯一源'):
                    subscription.main()
            plan_path.write_text(json.dumps(self.f.plan))
            current.write_bytes(data + b'\n# stale\n')
            with self.assertRaisesRegex(subscription.PublishError, '外部命令失败'):
                subscription.main()
            self.assertEqual(cloud.return_value.request.call_count, 2)
