"""Table-driven checks that close the classes behind server verification and server identity.

Every table is data with an explicit expected column, written from the rules in docs/aggregate-routing.md and never
computed by the code under test. Where the product of dimensions is large, the spec is a short list of patterns and a
row is expected to verify (or conflict) exactly when it matches one of them.
"""
import itertools
import json
import unittest

import test_aggregate as fixtures
import test_aggregate_dedicated as dedicated
import test_aggregate_isolation as isolation
import node_identity

aggregate = fixtures.aggregate
yaml = fixtures.yaml
CLIENTS = dedicated.CLIENTS
PIN = isolation.PIN
UUID = isolation.UUID
SHAPE_ERROR = '节点格式无法识别'


# ----------------------------------------------------------------------------- 1. verification, unit level
# One value per spelling the dimension can take. Each dimension lists the symbolic values a row may hold.
TYPES = ('vless', 'hysteria2', 'anytls', 'trojan', 'vmess')
TLS = ('absent', 'true', 'false', 'text')                       # text: the string "true"
SKIP = ('absent', 'false', 'true', 'null', 'text-false', 'zero')  # text-false: the string "false"; zero: the number 0
PINS = ('absent', 'set', 'empty')
HELLO = ('absent', 'chrome')
REALITY = ('absent', 'empty-block', 'blank-key', 'key')
TARGETS = ('stash', 'mihomo')

# How the generator writes each value: the alternatives it may use, each a tuple of lines.
# Every value has a generator spelling, so nothing is skipped for that shape; null has two (the word, or no value at all).
GENERATOR_TLS = {'absent': [()], 'true': [('    tls: true',)], 'false': [('    tls: false',)], 'text': [('    tls: "true"',)]}
GENERATOR_SKIP = {'absent': [()], 'false': [('    skip-cert-verify: false',)], 'true': [('    skip-cert-verify: true',)],
                  'null': [('    skip-cert-verify: null',), ('    skip-cert-verify:',)],
                  'text-false': [('    skip-cert-verify: "false"',)], 'zero': [('    skip-cert-verify: 0',)]}
GENERATOR_HELLO = {'absent': [()], 'chrome': [('    client-fingerprint: chrome',)]}
GENERATOR_REALITY = {'absent': [()], 'empty-block': [('    reality-opts:',)],
                     'blank-key': [('    reality-opts:', '      public-key: ""')],
                     'key': [('    reality-opts:', '      public-key: placeholder-key')]}


def generator_pin(key):
    return {'absent': [()], 'set': [(f'    {key}: "{PIN}"',)], 'empty': [(f'    {key}: ""',)]}


def verification_rows():
    names = ('type', 'tls', 'skip', 'stash_pin', 'mihomo_pin', 'hello', 'reality', 'target')
    for values in itertools.product(TYPES, TLS, SKIP, PINS, PINS, HELLO, REALITY, TARGETS):
        yield dict(zip(names, values))


def generator_nodes(row):
    """Every spelling of the row as a generator block (several only where a value has several)."""
    stash, mihomo = generator_pin('server-cert-fingerprint'), generator_pin('fingerprint')
    choices = (GENERATOR_TLS[row['tls']], GENERATOR_SKIP[row['skip']], stash[row['stash_pin']], mihomo[row['mihomo_pin']],
               GENERATOR_HELLO[row['hello']], GENERATOR_REALITY[row['reality']])
    for picked in itertools.product(*choices):
        lines = ['  - name: "cand/Reality"', f'    type: {row["type"]}', '    server: 203.0.113.9', '    port: 443',
                 *(line for part in picked for line in part)]
        yield '\n'.join(lines) + '\n'


# The spec: a node is verified exactly when its row matches one of these patterns. Dimensions not named in a pattern
# may hold any value. `checking` and `pin` are derived below from the row: checking is on when skip-cert-verify is
# absent or false, and a pin counts only as a non-empty string in the key the target client reads.
VERIFIED_PATTERNS = (
    # VLESS needs tls true. A Reality key alone proves the server, whatever checking, pins or hello say.
    {'type': {'vless'}, 'tls': {'true'}, 'reality': {'key'}},
    # VLESS without a Reality block is proved by certificate checking, or by a pin ...
    {'type': {'vless'}, 'tls': {'true'}, 'reality': {'absent'}, 'checking': {'on'}},
    {'type': {'vless'}, 'tls': {'true'}, 'reality': {'absent'}, 'pin': {'yes'}},
    # HY2 and AnyTLS are always TLS: their own checking or a pin, and any Reality block or tls value is ignored.
    {'type': {'hysteria2', 'anytls'}, 'checking': {'on'}},
    {'type': {'hysteria2', 'anytls'}, 'pin': {'yes'}},
)
# Counted by hand: VLESS+key 216, VLESS plain 2 targets x (2 checking x 18 + 4 not checking x 6) = 120,
# HY2 and AnyTLS 2 types x 4 tls x 4 reality x 2 targets x 60 = 3840.
EXPECTED_VERIFIED_ROWS = 216 + 120 + 3840
EXPECTED_ROWS = 5 * 4 * 6 * 3 * 3 * 2 * 4 * 2


def derived(row):
    own_pin = row['stash_pin'] if row['target'] == 'stash' else row['mihomo_pin']
    return {**row, 'checking': 'on' if row['skip'] in ('absent', 'false') else 'off',
            'pin': 'yes' if own_pin == 'set' else 'no'}


def verified_by_spec(row):
    view = derived(row)
    return any(all(view[key] in allowed for key, allowed in pattern.items()) for pattern in VERIFIED_PATTERNS)


def label(row):
    return ' '.join(f'{key}={value}' for key, value in row.items())


class VerificationTableTest(unittest.TestCase):
    def test_specification_counts_match_the_hand_count(self):
        rows = list(verification_rows())
        self.assertEqual(len(rows), EXPECTED_ROWS)
        self.assertEqual(sum(verified_by_spec(row) for row in rows), EXPECTED_VERIFIED_ROWS)

    def test_table_1_every_generator_spelling(self):
        checked = 0
        for row in verification_rows():
            expected = verified_by_spec(row)
            with self.subTest(label(row)):
                for text in generator_nodes(row):
                    checked += 1
                    block = node_identity.node_verified(node_identity.parse_node(text), row['target'])
                    self.assertEqual(block, expected, f'generator block {text!r}')
        self.assertEqual(checked, EXPECTED_ROWS + EXPECTED_ROWS // len(SKIP))

# ----------------------------------------------------------------------------- 3. one canonical address
# (label, one spelling, another spelling, the same server?)
ADDRESS_PAIRS = (
    ('case', 'edge.example.com', 'EDGE.Example.COM', True),
    ('root dot', 'edge.example.com', 'edge.example.com.', True),
    ('case and root dot', 'Edge.Example.Com.', 'edge.example.com', True),
    ('surrounding spaces', 'edge.example.com', '  edge.example.com ', True),
    ('IPv6 expanded', '2001:db8::1', '2001:db8:0:0:0:0:0:1', True),
    ('IPv6 zero padded', '2001:db8::1', '2001:0db8:0000:0000:0000:0000:0000:0001', True),
    ('IPv6 upper case', '2001:db8::1', '2001:DB8::1', True),
    ('IPv6 brackets', '2001:db8::1', '[2001:db8::1]', True),
    ('IPv6 brackets, upper case, expanded', '[2001:DB8:0:0:0:0:0:1]', '2001:db8::1', True),
    ('IPv6 partly compressed', '2001:DB8:0:0::1', '2001:db8::1', True),
    ('IPv4-mapped dotted', '203.0.113.20', '::ffff:203.0.113.20', True),
    ('IPv4-mapped hex', '203.0.113.20', '::ffff:cb00:7114', True),
    ('IPv4-mapped expanded', '203.0.113.20', '0:0:0:0:0:ffff:203.0.113.20', True),
    ('IPv4-mapped fully expanded hex', '203.0.113.20', '0000:0000:0000:0000:0000:ffff:cb00:7114', True),
    ('IPv4-mapped bracketed', '203.0.113.20', '[::ffff:203.0.113.20]', True),
    ('IPv4-mapped upper case', '203.0.113.20', '::FFFF:203.0.113.20', True),
    ('IPv4-mapped bracketed upper case hex', '203.0.113.20', '[::FFFF:CB00:7114]', True),
    ('two IPv4-mapped spellings', '::ffff:203.0.113.20', '::ffff:cb00:7114', True),
    ('bracketed and expanded IPv4-mapped', '[::ffff:203.0.113.20]', '0:0:0:0:0:ffff:cb00:7114', True),
    ('IPv4-compatible stays IPv6', '203.0.113.20', '::203.0.113.20', False),
    ('IPv4-compatible hex', '203.0.113.20', '::cb00:7114', False),
    ('NAT64 stays IPv6', '203.0.113.20', '64:ff9b::203.0.113.20', False),
    ('NAT64 beside IPv4-mapped', '::ffff:203.0.113.20', '64:ff9b::203.0.113.20', False),
    ('IPv4-translated stays IPv6', '203.0.113.20', '::ffff:0:203.0.113.20', False),
    ('leading zeros stay a host name', '203.0.113.20', '203.0.113.020', False),
    ('leading zeros in every octet', '203.0.113.20', '203.000.113.020', False),
    ('IPv4-mapped beside another IPv4', '::ffff:203.0.113.20', '203.0.113.21', False),
    ('two different IPv4-mapped', '::ffff:203.0.113.20', '::ffff:203.0.113.21', False),
    ('another IPv6', '2001:db8::1', '2001:db8::2', False),
    ('IPv6 prefix', '2001:db8::1', '2001:db8::10', False),
    ('IPv4 prefix', '203.0.113.2', '203.0.113.20', False),
    ('host label prefix', 'edge.example.com', 'edge2.example.com', False),
    ('host suffix', 'edge.example.com', 'myedge.example.com', False),
    ('host with a longer tail', 'edge.example.com', 'edge.example.com.cn', False),
    ('host beside an address', 'edge.example.com', '203.0.113.20', False),
    ('two root dots', 'edge.example.com.', 'edge.example.com..', False),
    ('IPv6 beside IPv4', '2001:db8::1', '203.0.113.1', False),
)
OTHER_ROLES = (node_identity.ROLE_TRADING, node_identity.ROLE_SOCIAL, node_identity.ROLE_MANUAL_ONLY, node_identity.ROLE_SENSITIVE)


def address_fields(host, key):
    value = json.dumps(host) if host.strip() != host or host.startswith('[') else host
    return node_identity.parse_node(
        f'  - name: "x"\n    type: vless\n    server: {value}\n    reality-opts:\n      public-key: {key}\n')


class AddressTableTest(unittest.TestCase):
    def test_invalid_server_names_are_rejected_without_echoing_the_node(self):
        for name in ('US-Reality', 'cstone/', '/Reality', 'bad alias/Reality', 'a/b/c'):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, '服务器别名/协议') as caught:
                node_identity.server_alias(name)
            self.assertNotIn(name, str(caught.exception))

    def test_table_3_check_roles_refuses_one_server_under_two_roles_and_allows_one_role(self):
        for text, a, b, same in ADDRESS_PAIRS:
            fields = {'one/Reality': address_fields(a, 'placeholder-key-1'),
                      'two/Reality': address_fields(b, 'placeholder-key-2')}
            for role in OTHER_ROLES:
                with self.subTest(f'{text} {role} vs ordinary'):
                    roles = {'one': role}
                    if same:
                        with self.assertRaisesRegex(ValueError, f'服务器隔离冲突：one（{role}）与 two（普通）') as caught:
                            node_identity.check_roles(fields, roles)
                        self.assertNotIn('203.0.113', str(caught.exception))
                        self.assertNotIn('example.com', str(caught.exception))
                    else:
                        node_identity.check_roles(fields, roles)
            with self.subTest(f'{text} one role on both'):
                for role in (node_identity.ROLE_ORDINARY, *OTHER_ROLES):
                    node_identity.check_roles(fields, {'one': role, 'two': role})

# ----------------------------------------------------------------------------- 4. source claims
def settings_of(path):
    return dict(line.split('=', 1) for line in path.read_text().splitlines() if '=' in line)


class SourceClaimTableTest(unittest.TestCase):
    """A source without the requested credential emits no node and creates no conflict."""

    def world(self, devices, share, against):
        fixture = fixtures.AggregateTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture, self.root = fixture, fixture.root
        fixture.add_source('probe', 'probe', pin=False)
        fixture.save_plan()
        self.conf('probe', DEVICES=devices)
        if share in ('STATIC_IP', 'REALITY_PUBLIC'):
            donor = {'cstone': 'primary', 'gcloud': 'backup', 'lax': 'fast'}[against]
            self.secret('probe', share, self.secret(donor, share))
        return fixture

    def conf(self, profile, **changes):
        path = self.root / 'profiles' / profile / 'deploy.conf'
        values = settings_of(path)
        for key, value in changes.items():
            if value is None:
                values.pop(key, None)
            else:
                values[key] = value
        path.write_text(''.join(f'{key}={value}\n' for key, value in values.items()))

    def secret(self, profile, key, value=None):
        path = self.root / 'profiles' / profile / '.secrets.env'
        values = settings_of(path)
        if value is None:
            return values[key]
        values[key] = value
        path.write_text(''.join(f'{k}={v}\n' for k, v in values.items()))

    def assert_conflict(self, first, second, role='普通'):
        with self.assertRaisesRegex(ValueError, f'服务器隔离冲突：{first}（敏感服务）与 {second}（{role}）') as caught:
            self.fixture.generate()
        for private in ('203.0.113', 'example.com', 'AAAA', 'BBBB', 'CCCC', 'DDDD'):
            self.assertNotIn(private, str(caught.exception))
        for target in CLIENTS:
            self.assertFalse(self.fixture.output(target=target).exists())

    @unittest.skipUnless(yaml, 'PyYAML required')
    def test_table_4_one_server_can_only_be_shared_by_sources_of_the_same_role(self):
        for devices, share, against in itertools.product(('mac iphone', 'iphone'),
                                                         ('none', 'STATIC_IP', 'REALITY_PUBLIC'),
                                                         ('cstone', 'gcloud', 'lax')):
            with self.subTest(devices=devices, share=share, against=against):
                self.world(devices, share, against)
                emits = 'mac' in devices.split()
                if emits and share != 'none' and against != 'lax':
                    self.assert_conflict(against, 'probe')
                else:
                    self.assertEqual(self.fixture.generate(), 0)
                    expected = ['lax/Reality', 'probe/Reality'] if emits else ['lax/Reality']
                    for target in CLIENTS:
                        cfg = yaml.safe_load(self.fixture.output(target=target).read_text())
                        self.assertEqual(isolation.auto_pool(cfg), expected, target)


# ----------------------------------------------------------------------------- 5. generator-block duplicate keys
BASE_BLOCK = ('  - name: "cand/Reality"', '    type: vless', '    server: 203.0.113.9', '    port: 443',
              f'    uuid: {UUID}', '    network: tcp', '    tls: true', '    udp: true', '    flow: xtls-rprx-vision',
              '    servername: "www.example.com"', '    client-fingerprint: chrome', '    skip-cert-verify: false',
              f'    fingerprint: "{PIN}"', f'    server-cert-fingerprint: "{PIN}"', '    reality-opts:',
              '      public-key: placeholder-key', '      short-id: "0123456789abcdef"')
# (label, the extra lines appended after the base block)
DUPLICATE_ROWS = (
    ('a second name', ('    name: "other/Reality"',)),
    ('type twice', ('    type: hysteria2',)),
    ('server twice', ('    server: 203.0.113.10',)),
    ('tls twice', ('    tls: false',)),
    ('skip-cert-verify twice', ('    skip-cert-verify: true',)),
    ('fingerprint twice', ('    fingerprint: "other"',)),
    ('server-cert-fingerprint twice', ('    server-cert-fingerprint: "other"',)),
    ('a key the policy never reads twice (port)', ('    port: 444',)),
    ('another unread key twice (flow)', ('    flow: xtls-rprx-vision',)),
    ('client-fingerprint twice', ('    client-fingerprint: firefox',)),
    ('public-key twice under reality-opts', ('      public-key: other',)),
    ('short-id twice under reality-opts', ('      short-id: "00"',)),
    ('reality-opts twice', ('    reality-opts:', '      short-id: "00"')),
)


class DuplicateKeyTableTest(unittest.TestCase):
    def test_table_5_the_block_with_each_key_once_is_accepted(self):
        fields = node_identity.parse_node('\n'.join(BASE_BLOCK) + '\n')
        self.assertEqual((fields['type'], fields['server'], fields['tls'], fields['skip-cert-verify']),
                         ('vless', '203.0.113.9', True, False))
        self.assertEqual(fields['reality-opts'], {'public-key': 'placeholder-key'})

    def test_table_5_a_repeated_key_is_a_shape_error(self):
        for text, extra in DUPLICATE_ROWS:
            with self.subTest(text):
                with self.assertRaisesRegex(ValueError, SHAPE_ERROR) as caught:
                    node_identity.parse_node('\n'.join((*BASE_BLOCK, *extra)) + '\n')
                self.assertNotIn('203.0.113', str(caught.exception))


@unittest.skipUnless(yaml, 'PyYAML required')
class ReviewCommentTest(unittest.TestCase):
    def test_strict_mihomo_with_google_ai_following_sensitive_routes_the_studio_backends_to_ai(self):
        fixture = fixtures.AggregateTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.plan.update(mihomo_main_policy='strict', google_ai_follow_sensitive=True)
        fixture.save_plan()
        self.assertEqual(fixture.generate(target='mihomo'), 0)
        cfg = yaml.safe_load(fixture.output(target='mihomo').read_text())
        for host in ('geminiweb-pa.clients6.google.com', 'alkalimakersuite-pa.clients6.google.com'):
            self.assertEqual(dedicated.first_hit(cfg['rules'], host), aggregate.AI, host)
            self.assertEqual(cfg['dns']['nameserver-policy'].get(host),
                             ['https://1.1.1.1/dns-query', 'https://1.0.0.1/dns-query'], host)


if __name__ == '__main__':
    unittest.main()
