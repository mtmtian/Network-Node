"""Verify generated nodes and keep different server roles isolated."""
from pathlib import Path
import shutil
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


def auto_pool(cfg):
    return next(g for g in cfg['proxy-groups'] if g['name'] == aggregate.AUTO)['proxies']


@unittest.skipUnless(yaml, 'PyYAML required')
class GeneratorVerificationTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.AggregateTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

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

    def test_two_ordinary_aliases_on_one_server_are_allowed_and_each_keeps_its_nodes(self):
        self.fixture.add_source('extra', 'extrasrv', pin=True)
        self.edit_secrets('extra', 'STATIC_IP', self.secret('fast', 'STATIC_IP'))
        self.edit_secrets('extra', 'REALITY_PUBLIC', self.secret('fast', 'REALITY_PUBLIC'))
        self.fixture.save_plan()
        for target, cfg in self.render().items():
            self.assertEqual(auto_pool(cfg), ['lax/Reality', 'lax/HY2', 'extrasrv/Reality', 'extrasrv/HY2'], target)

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


if __name__ == '__main__':
    unittest.main()
