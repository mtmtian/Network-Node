"""Which nodes are verified, server-qualified names, one purpose per server, and an import that refuses what cannot render."""
import json
from pathlib import Path
import subprocess
import unittest
from unittest import mock

import test_aggregate as fixtures
import test_aggregate_dedicated as dedicated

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

    def test_sensitive_fallback_refuses_a_snapshot_node_without_server_verification(self):
        def snapshot(extra):
            self.snapshot([reality('cstone', 20), cdn('gcloud', 'cdn-g.example.com', **extra), reality('lax', 21)],
                          sensitive=('cstone/Reality', 'gcloud/CDN'))
        for label, extra in (('skipping', {'skip-cert-verify': True}), ('"true" text', {'skip-cert-verify': 'true'}),
                             ('"True" text', {'skip-cert-verify': 'True'}), ('number', {'skip-cert-verify': 1})):
            with self.subTest(label):
                snapshot(extra)
                self.assert_refused('敏感服务主备节点必须已校验服务器证书')
        for label, extra in (('checked', {'skip-cert-verify': False}), ('absent', {}),
                             ('pinned', {'skip-cert-verify': True, 'fingerprint': PIN})):
            with self.subTest(label):
                snapshot(extra)
                for target, cfg in self.render().items():
                    groups = {g['name']: g for g in cfg['proxy-groups']}
                    self.assertEqual(groups[aggregate.SENSITIVE]['proxies'], ['cstone/Reality', 'gcloud/CDN'], target)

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
        every = ['lax/Reality', 'lax/HY2', 'lax/AnyTLS']
        for label, transform, expected in (
                ('as generated: unpinned HY2 and AnyTLS skip checking', lambda text, target: text, ['lax/Reality']),
                ('pinned', lambda text, target: text.replace(skip, skip + pin(target)), every),
                ('checking switched off by no key at all', lambda text, target: text.replace(skip, ''), every),
                ('checking left on', lambda text, target: text.replace(skip, '    skip-cert-verify: false\n'), every),
                ('"true" text', lambda text, target: text.replace(skip, '    skip-cert-verify: "true"\n'), ['lax/Reality']),
                ('"True" text', lambda text, target: text.replace(skip, '    skip-cert-verify: True\n'), ['lax/Reality']),
                ('"false" text', lambda text, target: text.replace(skip, '    skip-cert-verify: "false"\n'), ['lax/Reality']),
                ('empty pin', lambda text, target: text.replace(skip, skip + '    fingerprint: ""\n'), ['lax/Reality'])):
            with self.subTest(label), self.rewrite_lax(transform):
                for target, pool in self.pools().items():
                    self.assertEqual(pool, expected, target)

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

    def test_snapshot_plans_still_reject_a_trading_server(self):
        self.snapshot([reality('cstone', 20), reality('lax', 21)], trading_proxy='lax/Reality')
        self.assert_refused('trading_proxy 需要 sources')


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


if __name__ == '__main__':
    unittest.main()
