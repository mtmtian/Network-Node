"""Which nodes are verified, server-qualified names, one purpose per server, and an import that refuses what cannot render."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest import mock

import test_aggregate as fixtures
import test_aggregate_dedicated as dedicated
import client_snapshot

aggregate = fixtures.aggregate
yaml = fixtures.yaml
CLIENTS = dedicated.CLIENTS
UUID = '00000000-0000-4000-8000-000000000001'
PIN = 'ab' * 32


def reality(alias, host, protocol='Reality'):
    return {'name': f'{alias}/{protocol}', 'type': 'vless', 'server': f'203.0.113.{host}', 'port': 443, 'uuid': UUID,
            'network': 'tcp', 'tls': True, 'udp': True, 'flow': 'xtls-rprx-vision', 'servername': 'www.example.com',
            'client-fingerprint': 'chrome',
            'reality-opts': {'public-key': f'placeholder-key-{host}', 'short-id': '0123456789abcdef'}}


def hy2(alias, host, **fields):
    return {'name': f'{alias}/HY2', 'type': 'hysteria2', 'server': f'203.0.113.{host}', 'port': 31000,
            'password': 'placeholder', 'sni': 'www.example.com', 'alpn': ['h3'], **fields}


def anytls(alias, host, **fields):
    return {'name': f'{alias}/AnyTLS', 'type': 'anytls', 'server': f'203.0.113.{host}', 'port': 21000,
            'password': 'placeholder', 'sni': 'www.example.com', **fields}


def cdn(alias, hostname, **fields):
    return {'name': f'{alias}/CDN', 'type': 'vless', 'server': hostname, 'port': 443, 'uuid': UUID, 'network': 'ws',
            'tls': True, 'udp': True, 'servername': hostname,
            'ws-opts': {'path': '/ws-test', 'headers': {'Host': hostname}}, **fields}


def auto_pool(cfg):
    return next(g for g in cfg['proxy-groups'] if g['name'] == aggregate.AUTO)['proxies']


@unittest.skipUnless(yaml, 'PyYAML required')
class SnapshotCase(unittest.TestCase):
    """A snapshot profile beside the synthetic deploy sources, rendered through generate()."""

    def setUp(self):
        self.fixture = fixtures.AggregateTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root

    def snapshot(self, nodes, sensitive=('cstone/Reality',), **plan):
        state = self.root / 'profiles' / 'snap'
        state.mkdir(exist_ok=True)
        (state / 'nodes.json').write_text(json.dumps(nodes))
        (state / 'aggregate.json').write_text(json.dumps({'snapshot': 'nodes.json', 'sensitive': list(sensitive), **plan}))

    def outputs(self):
        return {target: self.root / 'clash-configs' / target / 'snap.yaml' for target in CLIENTS}

    def render(self):
        self.assertEqual(aggregate.generate(self.root, 'snap'), 0)
        return {target: yaml.safe_load(path.read_text()) for target, path in self.outputs().items()}

    def assert_refused(self, message):
        with self.assertRaisesRegex(ValueError, message) as caught:
            aggregate.generate(self.root, 'snap')
        for path in self.outputs().values():
            self.assertFalse(path.exists())
        return str(caught.exception)


class SnapshotVerificationTest(SnapshotCase):
    def test_pool_holds_exactly_the_snapshot_nodes_whose_fields_verify_the_server(self):
        # Given ordinary servers whose JSON-line nodes spell the certificate fields in every way a snapshot can
        cases = (('skipping HY2', hy2('skip', 31, **{'skip-cert-verify': True}), False),
                 ('pinned HY2', hy2('pin', 32, **{'skip-cert-verify': True, 'fingerprint': PIN}), True),
                 ('checked HY2', hy2('ca', 33, **{'skip-cert-verify': False}), True),
                 ('HY2 without the key', hy2('bare', 34), True),
                 ('skipping AnyTLS', anytls('any', 35, **{'skip-cert-verify': True}), False),
                 ('uTLS hello is no pin', hy2('hello', 36, **{'skip-cert-verify': True, 'client-fingerprint': 'chrome'}), False),
                 ('"true" text', hy2('text', 37, **{'skip-cert-verify': 'true'}), False),
                 ('"True" text', hy2('capital', 38, **{'skip-cert-verify': 'True'}), False),
                 ('"false" text', hy2('quoted', 39, **{'skip-cert-verify': 'false'}), False),
                 ('empty pin', hy2('empty', 40, **{'skip-cert-verify': True, 'fingerprint': ''}), False),
                 ('CDN checked by the CA', cdn('edge', 'cdn-edge.example.com'), True),
                 ('Reality', reality('real', 42), True))
        self.snapshot([reality('cstone', 20), *(node for _, node, _ in cases)])
        expected = [node['name'] for _, node, verified in cases if verified]
        # When both clients render
        rendered = self.render()
        for target, cfg in rendered.items():
            # Then only the verified ones are latency tested, whatever their spelling
            self.assertEqual(auto_pool(cfg), expected, target)
        stash = {p['name']: p for p in rendered['stash']['proxies']}
        self.assertEqual(stash['pin/HY2']['server-cert-fingerprint'], PIN)

    def test_vless_is_verified_only_with_tls_on_and_a_ca_check_or_a_pin_in_the_key_the_client_reads(self):
        # Given ordinary snapshot nodes: VLESS with tls off, missing or written as text; a CA check; and pins in either client's key
        def vless(alias, **fields):
            node = cdn(alias, f'cdn-{alias}.example.com', **fields)
            return {key: value for key, value in node.items() if value is not None}
        skip, stash_pin = {'skip-cert-verify': True}, {'server-cert-fingerprint': PIN}
        # (label, node, verified by Stash, verified by Mihomo); a snapshot stores one spelling, Mihomo's `fingerprint`
        cases = (('tls off', vless('off', tls=False), False, False),
                 ('tls missing', vless('missing', tls=None), False, False),
                 ('tls as text', vless('text', tls='true'), False, False),
                 ('tls on, CA checked', vless('checked'), True, True),
                 ('tls off, pinned', vless('offpin', tls=False, fingerprint=PIN, **skip), False, False),
                 ('pin in the Mihomo key', vless('mihomo', fingerprint=PIN, **skip), False, True),
                 ('pin in the Stash key', vless('stash', **stash_pin, **skip), True, False),
                 ('HY2 pin in the Mihomo key, renamed for Stash', hy2('hy2m', 31, fingerprint=PIN, **skip), True, True),
                 ('HY2 pin in the Stash key', hy2('hy2s', 32, **stash_pin, **skip), True, False),
                 ('AnyTLS pin in the Mihomo key', anytls('anym', 33, fingerprint=PIN, **skip), False, True),
                 ('AnyTLS pin in the Stash key', anytls('anys', 34, **stash_pin, **skip), True, False))
        self.snapshot([reality('cstone', 20), reality('lax', 21), *(node for _, node, _, _ in cases)])
        # When both clients render
        rendered = self.render()
        for target, cfg in rendered.items():
            # Then each client tests only the nodes its own fields verify
            expected = ['lax/Reality'] + [node['name'] for _, node, *verified in cases if dict(zip(CLIENTS, verified))[target]]
            self.assertEqual(auto_pool(cfg), expected, target)

    def test_sensitive_fallback_refuses_a_snapshot_node_without_server_verification(self):
        def snapshot(extra):
            node = {key: value for key, value in cdn('gcloud', 'cdn-g.example.com', **extra).items() if value is not None}
            self.snapshot([reality('cstone', 20), node, reality('lax', 21)], sensitive=('cstone/Reality', 'gcloud/CDN'))
        for label, extra in (('skipping', {'skip-cert-verify': True}), ('"true" text', {'skip-cert-verify': 'true'}),
                             ('"True" text', {'skip-cert-verify': 'True'}), ('number', {'skip-cert-verify': 1}),
                             ('zero', {'skip-cert-verify': 0}),
                             ('tls off', {'tls': False}), ('tls missing', {'tls': None}), ('tls as text', {'tls': 'true'})):
            with self.subTest(label):
                snapshot(extra)
                self.assert_refused('敏感服务主备节点必须已校验服务器证书')
        for label, extra in (('checked', {'skip-cert-verify': False}), ('absent', {})):
            with self.subTest(label):
                snapshot(extra)
                for target, cfg in self.render().items():
                    groups = {g['name']: g for g in cfg['proxy-groups']}
                    self.assertEqual(groups[aggregate.SENSITIVE]['proxies'], ['cstone/Reality', 'gcloud/CDN'], target)
        # A pin counts only in the key the client reads: a snapshot spells a VLESS pin `fingerprint`, which Mihomo
        # reads and Stash does not, so only Mihomo accepts it as the sensitive fallback.
        snapshot({'skip-cert-verify': True, 'fingerprint': PIN})
        with self.assertRaisesRegex(ValueError, '敏感服务主备节点必须已校验服务器证书'):
            aggregate.generate(self.root, 'snap', target='stash')
        self.assertEqual(aggregate.generate(self.root, 'snap', target='mihomo'), 0)

    def test_unparseable_snapshot_node_stops_generation_without_writing(self):
        broken = reality('lax', 21)
        broken['reality-opts'] = 'not-a-mapping'
        self.snapshot([reality('cstone', 20), broken])
        message = self.assert_refused('节点格式无法识别')
        self.assertNotIn('not-a-mapping', message)


class GeneratorVerificationTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.AggregateTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.shared_plan()

    def rewrite_lax(self, transform):
        """Run the real generator, then respell the ordinary server's nodes the way a hand-edited source might."""
        real = subprocess.run

        def run(command, **kwargs):
            result = real(command, **kwargs)
            env = kwargs['env']
            if env['NETWORK_NODE_PROFILE'] == 'fast':
                for path in Path(env['NETWORK_NODE_CLIENTS_DIR']).rglob('*.yaml'):
                    path.write_text(transform(path.read_text(), command[command.index('--client') + 1]))
            return result
        return mock.patch.object(aggregate.subprocess, 'run', side_effect=run)

    def pools(self):
        self.assertEqual(self.fixture.generate(), 0)
        return {target: auto_pool(yaml.safe_load(self.fixture.output(target=target).read_text()))
                for target in CLIENTS}

    def test_generator_blocks_are_judged_by_fields_in_both_clients(self):
        skip = '    skip-cert-verify: true\n'
        pin = lambda target: ('    server-cert-fingerprint: ' if target == 'stash' else '    fingerprint: ') + f'"{PIN}"\n'
        other_pin = lambda target: ('    fingerprint: ' if target == 'stash' else '    server-cert-fingerprint: ') + f'"{PIN}"\n'
        every = ['lax/Reality', 'lax/HY2', 'lax/AnyTLS']
        for label, transform, expected in (
                ('as generated: unpinned HY2 and AnyTLS skip checking', lambda text, target: text, ['lax/Reality']),
                ('pinned', lambda text, target: text.replace(skip, skip + pin(target)), every),
                ('checking switched off by no key at all', lambda text, target: text.replace(skip, ''), every),
                ('checking left on', lambda text, target: text.replace(skip, '    skip-cert-verify: false\n'), every),
                ('"true" text', lambda text, target: text.replace(skip, '    skip-cert-verify: "true"\n'), ['lax/Reality']),
                ('"True" text', lambda text, target: text.replace(skip, '    skip-cert-verify: True\n'), ['lax/Reality']),
                ('"false" text', lambda text, target: text.replace(skip, '    skip-cert-verify: "false"\n'), ['lax/Reality']),
                ('empty pin', lambda text, target: text.replace(skip, skip + '    fingerprint: ""\n'), ['lax/Reality']),
                ('pin in the other client key', lambda text, target: text.replace(skip, skip + other_pin(target)), ['lax/Reality']),
                ('a type the policy does not know, checking on',
                 lambda text, target: text.replace(skip, '    skip-cert-verify: false\n').replace('type: hysteria2', 'type: tuic'),
                 ['lax/Reality', 'lax/AnyTLS'])):
            with self.subTest(label), self.rewrite_lax(transform):
                for target, pool in self.pools().items():
                    self.assertEqual(pool, expected, target)

    def enable_cdn_on_lax(self):
        path = self.fixture.root / 'profiles' / 'fast' / 'deploy.conf'
        path.write_text(path.read_text().replace('CDN_ENABLE=false', 'CDN_ENABLE=true')
                        .replace('cdn.example.com', 'cdn-lax.example.com'))

    def test_generator_vless_needs_tls_on_and_a_ca_check_or_a_pin_in_the_key_the_client_reads(self):
        # Given the ordinary server also offers a CDN node, which is VLESS without Reality
        self.enable_cdn_on_lax()
        tls = '    network: ws\n    tls: true\n'
        hello = '    client-fingerprint: chrome\n    ws-opts:\n'
        skip = '    skip-cert-verify: true\n'
        own = lambda target: 'server-cert-fingerprint' if target == 'stash' else 'fingerprint'
        other = lambda target: 'fingerprint' if target == 'stash' else 'server-cert-fingerprint'
        pinned = lambda text, key: text.replace(hello, f'{skip}    {key}: "{PIN}"\n{hello}')
        for label, transform, verified in (
                ('tls on, CA checked', lambda text, target: text, True),
                ('tls off', lambda text, target: text.replace(tls, '    network: ws\n    tls: false\n'), False),
                ('tls missing', lambda text, target: text.replace(tls, '    network: ws\n'), False),
                ('tls as text', lambda text, target: text.replace(tls, '    network: ws\n    tls: "true"\n'), False),
                ('checking skipped, no pin', lambda text, target: text.replace(hello, skip + hello), False),
                ('checking skipped, pin in the key the client reads', lambda text, target: pinned(text, own(target)), True),
                ('checking skipped, pin in the other client key', lambda text, target: pinned(text, other(target)), False),
                ('tls off, pin in the key the client reads',
                 lambda text, target: pinned(text, own(target)).replace(tls, '    network: ws\n    tls: false\n'), False),
                ('reality-opts without a public key, tls on, CA checked',
                 lambda text, target: text.replace(hello, '    client-fingerprint: chrome\n    reality-opts:\n      short-id: "00"\n    ws-opts:\n'), False)):
            # When both clients render
            with self.subTest(label), self.rewrite_lax(transform):
                for target, pool in self.pools().items():
                    # Then the CDN node is latency tested only when its fields verify the server
                    self.assertEqual('lax/CDN' in pool, verified, target)
                    self.assertIn('lax/Reality', pool)

    def test_a_field_that_cannot_be_read_unambiguously_fails_closed(self):
        skip = '    skip-cert-verify: true\n'
        # A switch or pin that is not one plain reading leaves the node unverified, the render still succeeds
        for label, transform in (
                ('switch with a trailing comment', lambda text, target: text.replace(skip, '    skip-cert-verify: false # checked\n')),
                ('pin written with a YAML-only escape',
                 lambda text, target: text.replace(skip, skip + '    fingerprint: "\\x41"\n    server-cert-fingerprint: "\\x41"\n')),
                ('pin in single quotes',
                 lambda text, target: text.replace(skip, skip + "    fingerprint: 'ab'\n    server-cert-fingerprint: 'ab'\n"))):
            with self.subTest(label), self.rewrite_lax(transform):
                for target, pool in self.pools().items():
                    self.assertEqual(pool, ['lax/Reality'], target)
        # An address or type that cannot be read stops the render before anything is written
        for label, transform in (
                ('server with a YAML-only escape', lambda text, target: text.replace('    server: 203.0.113.12\n', '    server: "\\x41"\n')),
                ('server in single quotes', lambda text, target: text.replace('    server: 203.0.113.12\n', "    server: '203.0.113.12'\n")),
                ('type in single quotes', lambda text, target: text.replace('    type: hysteria2\n', "    type: 'hysteria2'\n"))):
            for target in CLIENTS:
                self.fixture.output(target=target).unlink(missing_ok=True)
            with self.subTest(label), self.rewrite_lax(transform):
                with self.assertRaisesRegex(ValueError, '节点格式无法识别') as caught:
                    self.fixture.generate()
                self.assertNotIn('203.0.113', str(caught.exception))
                for target in CLIENTS:
                    self.assertFalse(self.fixture.output(target=target).exists(), target)

    def test_credentials_with_yaml_escapes_render_exactly_as_the_generator_wrote_them(self):
        # Given an HY2 and an AnyTLS password that use the YAML escapes \x41, \" and \\ inside double quotes
        secret = r'synthetic\x41\"\\end'
        secrets = self.fixture.root / 'profiles' / 'fast' / '.secrets.env'
        secrets.write_text(secrets.read_text() + f"HY2_PASS_mac='{secret}'\nANYTLS_PASS='{secret}'\n")
        # When both clients render and the outputs are checked
        self.assertEqual(self.fixture.generate(), 0)
        self.assertEqual(self.fixture.generate(check=True), 0)
        for target, hy2_line in (('stash', f'    auth: "mac:{secret}"'), ('mihomo', f'    password: "mac:{secret}"')):
            # Then the node lines are untouched and a YAML reader decodes them as the generator meant
            path = self.fixture.output(target=target)
            lines = path.read_text().split('\n')
            self.assertIn(hy2_line, lines, target)
            self.assertIn(f'    password: "{secret}"', lines, target)
            nodes = {p['name']: p for p in yaml.safe_load(path.read_text())['proxies']}
            self.assertEqual(nodes['lax/HY2']['auth' if target == 'stash' else 'password'], 'mac:syntheticA"\\end', target)
            self.assertEqual(nodes['lax/AnyTLS']['password'], 'syntheticA"\\end', target)

    def test_unparseable_generator_block_stops_generation_without_writing(self):
        with self.rewrite_lax(lambda text, target: text.replace('    skip-cert-verify: true\n', '\tskip-cert-verify: false\n')):
            with self.assertRaisesRegex(ValueError, '节点格式无法识别'):
                self.fixture.generate()
        for target in CLIENTS:
            self.assertFalse(self.fixture.output(target=target).exists())


class ServerNamesTest(SnapshotCase):
    def test_names_without_a_server_alias_are_refused_so_whole_servers_can_be_excluded(self):
        for name in ('US-Reality', 'cstone/', '/Reality', 'bad alias/Reality', 'a/b/c'):
            with self.subTest(name=name):
                nodes = [dict(reality('cstone', 20), name=name), reality('lax', 21)]
                self.snapshot(nodes, sensitive=(name,))
                message = self.assert_refused('服务器别名/协议.*重新导入')
                self.assertNotIn('203.0.113', message)

    def test_every_protocol_of_a_sensitive_server_stays_out_of_the_pool(self):
        self.snapshot([reality('cstone', 20), cdn('cstone', 'cdn-c.example.com'),
                       hy2('cstone', 20, fingerprint=PIN, **{'skip-cert-verify': True}),
                       reality('lax', 21), hy2('lax', 21, **{'skip-cert-verify': False})])
        for target, cfg in self.render().items():
            self.assertEqual(auto_pool(cfg), ['lax/Reality', 'lax/HY2'], target)


class ServerRolesTest(SnapshotCase):
    def test_a_sensitive_server_cannot_also_be_an_ordinary_one(self):
        same_key = reality('lax', 21)
        same_key['reality-opts'] = reality('cstone', 20)['reality-opts']
        for label, nodes, sensitive in (
                ('same address', [reality('cstone', 20), reality('lax', 20)], ('cstone/Reality',)),
                ('same Reality key', [reality('cstone', 20), same_key], ('cstone/Reality',)),
                ('same CDN host', [reality('cstone', 20), cdn('gcloud', 'cdn-shared.example.com'), reality('lax', 21),
                                   cdn('lax', 'cdn-shared.example.com')], ('cstone/Reality', 'gcloud/CDN'))):
            with self.subTest(label):
                self.snapshot(nodes, sensitive=sensitive)
                message = self.assert_refused('服务器隔离冲突：\\w+（敏感服务）与 lax（普通）')
                for private in ('203.0.113', 'placeholder-key', 'cdn-shared'):
                    self.assertNotIn(private, message)

    def test_two_ordinary_aliases_may_share_one_server(self):
        self.snapshot([reality('cstone', 20), reality('lax', 21), hy2('lax', 21, **{'skip-cert-verify': False}),
                       reality('copy', 21)])
        for target, cfg in self.render().items():
            self.assertEqual(auto_pool(cfg), ['lax/Reality', 'lax/HY2', 'copy/Reality'], target)

    def test_one_server_has_one_spelling_whatever_the_case_brackets_zeros_or_root_dot(self):
        # Given a sensitive server and an ordinary one that spell the same IPv6 address or host name differently
        v6 = dict(reality('cstone', 20), server='2001:db8::1')
        edge = lambda alias, host: cdn(alias, host, **{'skip-cert-verify': False})
        for label, nodes, sensitive in (
                *((f'IPv6 vs {other}', [v6, dict(reality('lax', 21), server=other)], ('cstone/Reality',))
                  for other in ('2001:DB8:0:0::1', '[2001:db8::1]', '2001:db8:0:0:0:0:0:1', '2001:0db8::0001')),
                *((f'host {a} vs {b}', [reality('cstone', 20), edge('gcloud', a), reality('lax', 21), edge('lax', b)],
                   ('cstone/Reality', 'gcloud/CDN'))
                  for a, b in (('edge.example.com', 'EDGE.example.com.'), ('edge.example.com.', 'edge.example.com'),
                               ('Edge.Example.Com', 'edge.example.com')))):
            with self.subTest(label):
                self.snapshot(nodes, sensitive=sensitive)
                # When it renders, Then the two roles are refused as one server, naming no address
                message = self.assert_refused('服务器隔离冲突：\\w+（敏感服务）与 lax（普通）')
                for private in ('2001:', 'edge.example', 'Edge'):
                    self.assertNotIn(private, message)

    def test_different_servers_stay_different_servers(self):
        # Nothing is resolved: another address, a host name beside an address, and Reality keys that differ in case are all distinct.
        lower_key = reality('lax', 21)
        lower_key['reality-opts'] = {'public-key': reality('cstone', 20)['reality-opts']['public-key'].upper()}
        for label, nodes in (
                ('another IPv6 address', [dict(reality('cstone', 20), server='2001:db8::1'), dict(reality('lax', 21), server='2001:db8::2')]),
                ('a host name beside an address', [reality('cstone', 20), dict(reality('lax', 21), server='edge.example.com')]),
                ('keys that differ in case', [reality('cstone', 20), lower_key])):
            with self.subTest(label):
                self.snapshot(nodes)
                for target, cfg in self.render().items():
                    self.assertEqual(auto_pool(cfg), ['lax/Reality'], target)

    def test_two_ordinary_aliases_may_share_one_server_spelled_differently(self):
        self.snapshot([reality('cstone', 20), dict(reality('lax', 21), server='HOST.example.com'),
                       dict(reality('copy', 22), server='host.example.com.')])
        for target, cfg in self.render().items():
            self.assertEqual(auto_pool(cfg), ['lax/Reality', 'copy/Reality'], target)

    def test_snapshot_plans_still_reject_a_trading_server(self):
        self.snapshot([reality('cstone', 20), reality('lax', 21)], trading_proxy='lax/Reality')
        self.assert_refused('trading_proxy 需要 sources')


class SnapshotPlanValueTest(SnapshotCase):
    def test_unmatched_overseas_must_be_a_boolean_when_present(self):
        nodes = [reality('cstone', 20), reality('lax', 21)]
        for value in (None, 'true', 'false', 0, 1, [], {}):
            with self.subTest(value=value):
                self.snapshot(nodes, unmatched_overseas=value)
                self.assert_refused('unmatched_overseas 必须为布尔值')
        # Absent keeps the policy default; a real boolean is honoured.
        for plan, fallback in (({}, aggregate.SENSITIVE), ({'unmatched_overseas': True}, aggregate.OVERSEAS)):
            with self.subTest(plan=plan):
                self.snapshot(nodes, **plan)
                for target, cfg in self.render().items():
                    self.assertEqual(cfg['rules'][-1], f'MATCH,{fallback}', target)


class DeployRolesTest(dedicated.DedicatedFixture):
    """The same-server rule between purposes, with the real generator and the production intent."""

    def edit_secrets(self, profile, key, value):
        path = self.fixture.root / 'profiles' / profile / '.secrets.env'
        lines = [line for line in path.read_text().splitlines() if not line.startswith(key + '=')]
        path.write_text('\n'.join([*lines, f'{key}={value}']) + '\n')

    def secret(self, profile, key):
        text = (self.fixture.root / 'profiles' / profile / '.secrets.env').read_text()
        return next(line.partition('=')[2] for line in text.splitlines() if line.startswith(key + '='))

    def test_servers_with_different_purposes_cannot_share_an_address_or_a_key(self):
        # profile, alias, borrowed-from profile, borrowed-from alias, the two roles in node order
        pairs = (('fast', 'lax', 'primary', 'cstone', ('cstone', '敏感服务'), ('lax', '普通')),
                 ('social', 'socialsrv', 'primary', 'cstone', ('cstone', '敏感服务'), ('socialsrv', '社媒')),
                 ('social', 'socialsrv', 'trade', 'tradesrv', ('tradesrv', '交易'), ('socialsrv', '社媒')),
                 ('fast', 'lax', 'trade', 'tradesrv', ('lax', '普通'), ('tradesrv', '交易')),
                 ('fast', 'lax', 'social', 'socialsrv', ('lax', '普通'), ('socialsrv', '社媒')),
                 ('fast', 'lax', 'manual', 'manualsrv', ('lax', '普通'), ('manualsrv', '仅手动')),
                 ('trade', 'tradesrv', 'backup', 'gcloud', ('gcloud', '敏感服务'), ('tradesrv', '交易')),
                 ('manual', 'manualsrv', 'trade', 'tradesrv', ('tradesrv', '交易'), ('manualsrv', '仅手动')))
        for key in ('STATIC_IP', 'REALITY_PUBLIC'):
            for profile, alias, source, source_alias, first, second in pairs:
                with self.subTest(shared=key, a=first, b=second):
                    borrowed = self.secret(source, key)
                    original = self.secret(profile, key)
                    self.edit_secrets(profile, key, borrowed)
                    with self.assertRaisesRegex(ValueError, f'服务器隔离冲突：{first[0]}（{first[1]}）与 {second[0]}（{second[1]}）') as caught:
                        self.fixture.generate()
                    self.assertNotIn('203.0.113', str(caught.exception))
                    self.assertNotIn(borrowed, str(caught.exception))
                    self.assert_not_written()
                    self.edit_secrets(profile, key, original)

    def test_a_cdn_hostname_is_one_server_even_when_the_dedicated_server_drops_that_node(self):
        # The trading server's CDN node never reaches the config, yet the hostname still belongs to it.
        for profile, alias in (('trade', 'tradesrv'), ('fast', 'lax')):
            with self.subTest(alias=alias):
                path = self.fixture.root / 'profiles' / profile / 'deploy.conf'
                original = path.read_text()
                path.write_text(original.replace('CDN_ENABLE=false', 'CDN_ENABLE=true'))
                role = '交易' if alias == 'tradesrv' else '普通'
                with self.assertRaisesRegex(ValueError, f'服务器隔离冲突：gcloud（敏感服务）与 {alias}（{role}）') as caught:
                    self.fixture.generate()
                self.assertNotIn('cdn.example.com', str(caught.exception))
                self.assert_not_written()
                path.write_text(original)

    def test_two_ordinary_aliases_on_one_server_are_allowed_and_each_keeps_its_nodes(self):
        self.fixture.add_source('extra', 'extrasrv', pin=True)
        self.edit_secrets('extra', 'STATIC_IP', self.secret('fast', 'STATIC_IP'))
        self.edit_secrets('extra', 'REALITY_PUBLIC', self.secret('fast', 'REALITY_PUBLIC'))
        self.fixture.save_plan()
        for target, cfg in self.render().items():
            self.assertEqual(auto_pool(cfg), ['lax/Reality', 'lax/HY2', 'extrasrv/Reality', 'extrasrv/HY2'], target)

    def edit_conf(self, profile, old, new):
        path = self.fixture.root / 'profiles' / profile / 'deploy.conf'
        path.write_text(path.read_text().replace(old, new))

    def make_cdn_only(self, profile):
        """CDN on and CDN_ONLY, with a CDN host name of its own."""
        for old in ('CDN_ENABLE=true', 'CDN_ENABLE=false'):
            self.edit_conf(profile, old, 'CDN_ENABLE=true\nCDN_ONLY=true')
        self.edit_conf(profile, 'CDN_HOSTNAME=cdn.example.com', f'CDN_HOSTNAME=cdn-{profile}.example.com')

    def test_a_cdn_only_profile_still_owns_its_own_address_and_key(self):
        # Given the sensitive server shows only its CDN node, so no node of it carries its STATIC_IP or Reality key
        self.make_cdn_only('backup')
        for key in ('STATIC_IP', 'REALITY_PUBLIC'):
            with self.subTest(shared=key):
                borrowed, original = self.secret('trade', key), self.secret('backup', key)
                # When the trading server's own value is also the sensitive profile's
                self.edit_secrets('backup', key, borrowed)
                # Then the shared server is refused, naming aliases and roles only
                with self.assertRaisesRegex(ValueError, '服务器隔离冲突：gcloud（敏感服务）与 tradesrv（交易）') as caught:
                    self.fixture.generate()
                self.assertNotIn(borrowed, str(caught.exception))
                self.assertNotIn('203.0.113', str(caught.exception))
                self.assert_not_written()
                self.edit_secrets('backup', key, original)
        # And with servers of their own the same pair renders
        for target, cfg in self.render().items():
            self.assertEqual(auto_pool(cfg), ['lax/Reality', 'lax/HY2'], target)

    def test_a_disabled_cdn_claims_no_host_name_and_a_cdn_only_ordinary_server_may_share_an_address(self):
        # Given the other profiles spell the sensitive profile's CDN_HOSTNAME but have CDN off: they claim no host name
        for target, cfg in self.render().items():
            self.assertEqual(auto_pool(cfg), ['lax/Reality', 'lax/HY2'], target)
        # When an ordinary profile is CDN-only and a second ordinary profile shares its address
        self.fixture.add_source('extra', 'extrasrv', pin=True)
        self.make_cdn_only('fast')
        self.edit_secrets('extra', 'STATIC_IP', self.secret('fast', 'STATIC_IP'))
        self.fixture.save_plan()
        for target, cfg in self.render().items():
            self.assertEqual(sorted(auto_pool(cfg)), sorted(['lax/CDN', 'extrasrv/Reality', 'extrasrv/HY2']), target)

    def test_one_cdn_host_or_ipv6_address_is_one_server_whatever_its_spelling(self):
        # (sensitive profile's CDN host, trading or ordinary profile's CDN host): case and one trailing root dot do not matter
        for sensitive_host, other_host in (('cdn.example.com', 'CDN.Example.COM.'), ('cdn.example.com.', 'cdn.example.com'),
                                           ('Cdn.Example.Com', 'cdn.example.com')):
            for profile, alias, role in (('trade', 'tradesrv', '交易'), ('fast', 'lax', '普通')):
                with self.subTest(sensitive=sensitive_host, other=other_host, alias=alias):
                    self.edit_conf('backup', 'CDN_HOSTNAME=cdn.example.com', f'CDN_HOSTNAME={sensitive_host}')
                    self.edit_conf(profile, 'CDN_ENABLE=false', 'CDN_ENABLE=true')
                    self.edit_conf(profile, 'CDN_HOSTNAME=cdn.example.com', f'CDN_HOSTNAME={other_host}')
                    with self.assertRaisesRegex(ValueError, f'服务器隔离冲突：gcloud（敏感服务）与 {alias}（{role}）') as caught:
                        self.fixture.generate()
                    self.assertNotIn('example.com', str(caught.exception))
                    self.assert_not_written()
                    self.edit_conf('backup', f'CDN_HOSTNAME={sensitive_host}', 'CDN_HOSTNAME=cdn.example.com')
                    self.edit_conf(profile, 'CDN_ENABLE=true', 'CDN_ENABLE=false')
                    self.edit_conf(profile, f'CDN_HOSTNAME={other_host}', 'CDN_HOSTNAME=cdn.example.com')
        # Two ordinary aliases may still share a CDN host written two ways
        self.fixture.add_source('extra', 'extrasrv', pin=True)
        for profile, host in (('fast', 'cdn-shared.example.com'), ('extra', 'CDN-SHARED.example.com.')):
            self.edit_conf(profile, 'CDN_ENABLE=false', 'CDN_ENABLE=true')
            self.edit_conf(profile, 'CDN_HOSTNAME=cdn.example.com', f'CDN_HOSTNAME={host}')
        self.fixture.save_plan()
        for target, cfg in self.render().items():
            self.assertEqual(sorted(auto_pool(cfg)), sorted(['lax/Reality', 'lax/HY2', 'lax/CDN', 'extrasrv/Reality', 'extrasrv/HY2', 'extrasrv/CDN']), target)

    def test_ipv6_static_addresses_are_one_server_in_any_spelling(self):
        v6 = '2001:db8::1'
        self.edit_secrets('primary', 'STATIC_IP', v6)
        for other, conflict in (('2001:DB8:0:0::1', True), ('2001:db8:0:0:0:0:0:1', True), ('2001:db8::2', False)):
            with self.subTest(other=other):
                original = self.secret('fast', 'STATIC_IP')
                self.edit_secrets('fast', 'STATIC_IP', other)
                if conflict:
                    with self.assertRaisesRegex(ValueError, '服务器隔离冲突：cstone（敏感服务）与 lax（普通）') as caught:
                        self.fixture.generate()
                    self.assertNotIn('2001:', str(caught.exception))
                    self.assert_not_written()
                else:
                    for target, cfg in self.render().items():
                        self.assertEqual(auto_pool(cfg), ['lax/Reality', 'lax/HY2'], target)
                self.edit_secrets('fast', 'STATIC_IP', original)
        # A bracketed address is a YAML flow sequence in a generator block: unreadable, so the render stops without writing
        shutil.rmtree(self.fixture.root / 'clash-configs', ignore_errors=True)
        self.edit_secrets('fast', 'STATIC_IP', '[2001:db8::1]')
        with self.assertRaisesRegex(ValueError, '节点格式无法识别') as caught:
            self.fixture.generate()
        self.assertNotIn('2001:', str(caught.exception))
        self.assert_not_written()


@unittest.skipUnless(yaml, 'PyYAML required')
class ImportRefusalTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.AggregateTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.shared_plan()
        self.fixture.plan['standalone'] = True
        self.fixture.save_plan()
        self.assertEqual(self.fixture.generate(target='stash'), 0)
        self.directory = self.fixture.output().parent

    def source(self, **edit):
        """A client file as the aggregate wrote it, optionally edited; returns its path."""
        data = yaml.safe_load((self.directory / 'routing.yaml').read_text())
        for key, change in edit.items():
            data[key] = change(data[key])
        path = self.fixture.root / 'source.yaml'
        path.write_text(yaml.safe_dump(data, allow_unicode=True))
        return path

    def assert_refused(self, source, message):
        with self.assertRaisesRegex(ValueError, message):
            fixtures.import_snapshot(self.fixture.root, 'imported', source)
        self.assertFalse((self.fixture.root / 'profiles' / 'imported').exists())

    def test_a_single_server_client_file_with_unqualified_names_is_refused(self):
        # The one-server generator names its nodes US-Reality, US-HY2, so no server alias exists to exclude.
        def rename(proxies):
            return [dict(p, name='US-' + p['name'].partition('/')[2]) for p in proxies if p['name'].startswith('cstone/')]

        def regroup(groups):
            return [dict(g, proxies=['US-Reality']) if g['name'] == aggregate.SENSITIVE else g for g in groups]
        self.assert_refused(self.source(proxies=rename, **{'proxy-groups': regroup}), '服务器别名/协议')

    def test_a_standalone_file_of_the_only_sensitive_server_is_refused(self):
        # Its next render would exclude that server and have nothing left to latency test.
        self.assert_refused(self.directory / 'routing-cstone.yaml', '自动测速没有可用节点')

    def test_a_file_whose_only_ordinary_nodes_are_unverified_is_refused(self):
        keep = lambda proxies: [p for p in proxies if p['name'] != 'lax/Reality']
        self.assert_refused(self.source(proxies=keep), '自动测速没有可用节点')

    def test_a_file_whose_ordinary_server_is_a_sensitive_one_is_refused(self):
        def borrow(proxies):
            sensitive = next(p for p in proxies if p['name'] == 'cstone/Reality')
            return [dict(p, server=sensitive['server']) if p['name'] == 'lax/Reality' else p for p in proxies]
        self.assert_refused(self.source(proxies=borrow), '服务器隔离冲突')

    def test_a_file_with_an_unverified_sensitive_node_is_refused(self):
        def skip(proxies):
            return [dict(p, **{'skip-cert-verify': True}) if p['name'] == 'gcloud/CDN' else p for p in proxies]
        self.assert_refused(self.source(proxies=skip), '敏感服务主备节点必须已校验服务器证书')

    def test_a_valid_aggregate_file_imports_and_renders_with_the_same_checks(self):
        self.assertEqual(fixtures.import_snapshot(self.fixture.root, 'imported', self.directory / 'routing.yaml'), 0)
        self.assertEqual(aggregate.generate(self.fixture.root, 'imported'), 0)
        for target in CLIENTS:
            cfg = yaml.safe_load((self.fixture.root / 'clash-configs' / target / 'imported.yaml').read_text())
            self.assertEqual(auto_pool(cfg), ['lax/Reality'])

    def client_files(self):
        """The main file of each client, as the aggregate wrote it."""
        for target in CLIENTS:
            self.assertEqual(self.fixture.generate(target=target), 0)
        return {target: self.fixture.output(target=target) for target in CLIENTS}

    def assert_imports_and_renders_the_same_pool(self, name, source):
        self.assertEqual(fixtures.import_snapshot(self.fixture.root, name, source), 0)
        self.assertEqual(aggregate.generate(self.fixture.root, name), 0)
        self.assertEqual(aggregate.generate(self.fixture.root, name, check=True), 0)
        for target in CLIENTS:
            cfg = yaml.safe_load((self.fixture.root / 'clash-configs' / target / f'{name}.yaml').read_text())
            self.assertEqual(auto_pool(cfg), ['lax/Reality'], target)

    def test_both_clients_main_files_import_when_their_pool_equals_the_sources_own(self):
        for target, path in self.client_files().items():
            with self.subTest(client=target):
                self.assert_imports_and_renders_the_same_pool(f'from-{target}', path)

    def test_a_file_with_a_dedicated_group_is_refused_because_a_snapshot_has_no_dedicated_server(self):
        # Given a client file that carries any one of the trading or social groups
        for name in (aggregate.TRADING, aggregate.TRADING_AUTO, aggregate.TRADING_MANUAL,
                     aggregate.SOCIAL, aggregate.SOCIAL_AUTO, aggregate.SOCIAL_MANUAL):
            with self.subTest(group=name):
                add = lambda groups: groups + [{'name': name, 'type': 'select', 'proxies': ['lax/Reality']}]
                # When it is imported, Then the import refuses before creating anything, naming the group and no address
                with self.assertRaisesRegex(ValueError, f'专用分组「{name}」') as caught:
                    fixtures.import_snapshot(self.fixture.root, 'imported', self.source(**{'proxy-groups': add}))
                self.assertNotIn('203.0.113', str(caught.exception))
                self.assertFalse((self.fixture.root / 'profiles' / 'imported').exists())

    def test_a_server_the_source_keeps_out_of_its_auto_group_is_refused_instead_of_joining_it(self):
        # Given a manual-only server in the plan, so neither client's own ⚡ 自动测速 holds it
        self.fixture.add_source('manual', 'manualsrv')
        self.fixture.plan['manual_only_sources'] = ['manualsrv']
        self.fixture.save_plan()
        for target, path in self.client_files().items():
            with self.subTest(client=target):
                groups = {g['name']: g for g in yaml.safe_load(path.read_text())['proxy-groups']}
                self.assertNotIn('manualsrv/Reality', groups[aggregate.AUTO]['proxies'])
                self.assertIn('manualsrv/Reality', groups[aggregate.MANUAL]['proxies'])
                # When the file is imported, Then the next render would test that server, so the import refuses and names its alias
                with self.assertRaisesRegex(ValueError, f'{aggregate.AUTO}.*多出服务器 manualsrv 的节点.*未显示内容') as caught:
                    fixtures.import_snapshot(self.fixture.root, 'imported', path)
                self.assertNotIn('203.0.113', str(caught.exception))
                self.assertFalse((self.fixture.root / 'profiles' / 'imported').exists())

    def test_a_source_auto_group_missing_a_verified_ordinary_node_is_refused(self):
        short = lambda groups: [dict(g, proxies=['lax/AnyTLS']) if g['name'] == aggregate.AUTO else g for g in groups]
        self.assert_refused(self.source(**{'proxy-groups': short}), f'{aggregate.AUTO}.*多出服务器 lax 的节点')

    def test_a_file_without_an_auto_group_skips_the_comparison_and_imports(self):
        without = lambda groups: [g for g in groups if g['name'] != aggregate.AUTO]
        self.assert_imports_and_renders_the_same_pool('no-auto', self.source(**{'proxy-groups': without}))

    def test_import_checks_the_very_lines_a_render_reads_for_each_client(self):
        # Given a snapshot of one HY2 whose Mihomo bandwidth text Stash can convert, and the same node for Mihomo
        node = hy2('lax', 21, up='30 mbps', down='1 gbps', **{'skip-cert-verify': False})
        for target in CLIENTS:
            with self.subTest(client=target):
                state = self.fixture.root / 'profiles' / 'snap'
                state.mkdir(exist_ok=True)
                (state / 'nodes.json').write_text(json.dumps([reality('cstone', 20), node]))
                lines = client_snapshot.snapshot_nodes(self.fixture.root, 'snap', target, ['cstone/Reality'])['shared']
                # When the render and the import pre-check each build the node, Then they use the same function
                self.assertEqual(lines['lax/HY2'], client_snapshot.node_line(node, target))
        stash = json.loads(client_snapshot.node_line(node, 'stash')[4:])
        self.assertEqual((stash['up-speed'], stash['down-speed'], stash['auth']), (30, 1000, 'placeholder'))
        mihomo = json.loads(client_snapshot.node_line(node, 'mihomo')[4:])
        self.assertEqual((mihomo['up'], mihomo['down'], mihomo['password']), ('30 mbps', '1 gbps', 'placeholder'))

    def test_a_bandwidth_stash_cannot_convert_is_refused_at_import_not_at_the_first_render(self):
        # Given an HY2 node whose up/down is text Stash cannot turn into Mbps
        for source_client, path in self.client_files().items():
            with self.subTest(source=source_client):
                def spoil(proxies):
                    return [dict(p, up='automatic', down='automatic') if p['name'] == 'lax/HY2' else p for p in proxies]
                data = yaml.safe_load(path.read_text())
                data['proxies'] = spoil(data['proxies'])
                spoiled = self.fixture.root / 'spoiled.yaml'
                spoiled.write_text(yaml.safe_dump(data, allow_unicode=True))
                # When it is imported, Then the import refuses (the Stash render would), and nothing is created
                with self.assertRaisesRegex(ValueError, 'HY2 带宽无法转换为 Stash Mbps 数值') as caught:
                    fixtures.import_snapshot(self.fixture.root, 'imported', spoiled)
                self.assertNotIn('automatic', str(caught.exception))
                self.assertFalse((self.fixture.root / 'profiles' / 'imported').exists())
        # And a bandwidth Stash can convert imports; Stash converts it and Mihomo keeps the text
        data = yaml.safe_load(path.read_text())
        data['proxies'] = [dict(p, up='30 mbps', down='100 Mbps') if p['name'] == 'lax/HY2' else p for p in data['proxies']]
        converted = self.fixture.root / 'converted.yaml'
        converted.write_text(yaml.safe_dump(data, allow_unicode=True))
        self.assertEqual(fixtures.import_snapshot(self.fixture.root, 'imported', converted), 0)
        self.assertEqual(aggregate.generate(self.fixture.root, 'imported'), 0)
        seen = {target: next(p for p in yaml.safe_load((self.fixture.root / 'clash-configs' / target / 'imported.yaml').read_text())['proxies']
                             if p['name'] == 'lax/HY2') for target in CLIENTS}
        self.assertEqual((seen['stash']['up-speed'], seen['stash']['down-speed']), (30, 100))
        self.assertEqual((seen['mihomo']['up'], seen['mihomo']['down']), ('30 mbps', '100 Mbps'))


if __name__ == '__main__':
    unittest.main()
