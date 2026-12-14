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
ABSENT = object()
SHAPE_ERROR = '节点格式无法识别'
SENSITIVE_ERROR = '敏感服务主备节点必须已校验服务器证书'
CONTRACT_ERROR = '不符合导入契约'


# ----------------------------------------------------------------------------- 1. verification, unit level
# One value per spelling the dimension can take. Each dimension lists the symbolic values a row may hold.
TYPES = ('vless', 'hysteria2', 'anytls', 'trojan', 'vmess')
TLS = ('absent', 'true', 'false', 'text')                       # text: the string "true"
SKIP = ('absent', 'false', 'true', 'null', 'text-false', 'zero')  # text-false: the string "false"; zero: the number 0
PINS = ('absent', 'set', 'empty')
HELLO = ('absent', 'chrome')
REALITY = ('absent', 'empty-block', 'blank-key', 'key')
TARGETS = ('stash', 'mihomo')

# How a snapshot JSON line holds each value.
JSON_TLS = {'absent': ABSENT, 'true': True, 'false': False, 'text': 'true'}
JSON_SKIP = {'absent': ABSENT, 'false': False, 'true': True, 'null': None, 'text-false': 'false', 'zero': 0}
JSON_PIN = {'absent': ABSENT, 'set': PIN, 'empty': ''}
JSON_HELLO = {'absent': ABSENT, 'chrome': 'chrome'}
JSON_REALITY = {'absent': ABSENT, 'empty-block': {}, 'blank-key': {'public-key': ''}, 'key': {'public-key': 'placeholder-key'}}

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


def json_node(row):
    fields = {'name': 'cand/Reality', 'type': row['type'], 'server': '203.0.113.9', 'port': 443}
    for key, table, dimension in (('tls', JSON_TLS, 'tls'), ('skip-cert-verify', JSON_SKIP, 'skip'),
                                  ('server-cert-fingerprint', JSON_PIN, 'stash_pin'), ('fingerprint', JSON_PIN, 'mihomo_pin'),
                                  ('client-fingerprint', JSON_HELLO, 'hello'), ('reality-opts', JSON_REALITY, 'reality')):
        if table[row[dimension]] is not ABSENT:
            fields[key] = table[row[dimension]]
    return '  - ' + json.dumps(fields) + '\n'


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

    def test_table_1_every_row_in_both_shapes(self):
        checked = {'json': 0, 'generator': 0}
        for row in verification_rows():
            expected = verified_by_spec(row)
            with self.subTest(label(row)):
                checked['json'] += 1
                snapshot = node_identity.node_verified(node_identity.parse_node(json_node(row)), row['target'])
                self.assertEqual(snapshot, expected, 'snapshot JSON line')
                for text in generator_nodes(row):
                    checked['generator'] += 1
                    block = node_identity.node_verified(node_identity.parse_node(text), row['target'])
                    self.assertEqual(block, expected, f'generator block {text!r}')
                    self.assertEqual(block, snapshot, 'the two shapes agree')
        self.assertEqual(checked['json'], EXPECTED_ROWS)
        # null has two generator spellings, everything else one: every row is also checked as a generator block.
        self.assertEqual(checked['generator'], EXPECTED_ROWS + EXPECTED_ROWS // len(SKIP))


# ----------------------------------------------------------------------------- 2. verification through the entry
def candidate(**fields):
    return {'name': 'cand/Reality', 'type': 'vless', 'server': '203.0.113.60', 'port': 443, 'uuid': UUID, 'network': 'tcp',
            'tls': True, 'udp': True, 'flow': 'xtls-rprx-vision', 'servername': 'www.example.com', **fields}


def key_block(key='placeholder-key-60'):
    return {'reality-opts': {'public-key': key, 'short-id': '0123456789abcdef'}}


def plain_vless(**fields):
    return isolation.cdn('cand', 'cdn-cand.example.com', **fields)


def plain_hy2(**fields):
    return dict(isolation.hy2('cand', 60, **fields), name='cand/HY2')


def plain_anytls(**fields):
    return dict(isolation.anytls('cand', 60, **fields), name='cand/AnyTLS')


def drop_none(node):
    return {key: value for key, value in node.items() if value is not None}


# (label, node, joins the auto pool in Stash, in Mihomo, sensitive fallback)
# sensitive: 'accepted', 'unverified' (a VLESS some client cannot verify) or 'contract' (not a VLESS: never a fallback).
# A snapshot stores one spelling, Mihomo's `fingerprint`; the import turns an HY2 pin in Stash's key into it.
ENTRY_ROWS = (
    ('VLESS Reality key, checking skipped', candidate(**{'skip-cert-verify': True}, **key_block()), True, True, 'accepted'),
    ('VLESS Reality key, tls true, no certificate fields', candidate(**key_block()), True, True, 'accepted'),
    ('VLESS plain, CA checked', plain_vless(), True, True, 'accepted'),
    ('VLESS plain, skip + pin in the Mihomo key', plain_vless(**{'skip-cert-verify': True, 'fingerprint': PIN}), False, True, 'unverified'),
    ('VLESS plain, skip + pin in the Stash key', plain_vless(**{'skip-cert-verify': True, 'server-cert-fingerprint': PIN}), True, False, 'unverified'),
    ('HY2 checking on', plain_hy2(**{'skip-cert-verify': False}), True, True, 'contract'),
    ('HY2 no checking field', plain_hy2(), True, True, 'contract'),
    ('HY2 skip + pin in the Mihomo key', plain_hy2(**{'skip-cert-verify': True, 'fingerprint': PIN}), True, True, 'contract'),
    ('HY2 skip + pin in the Stash key (import renames it)', plain_hy2(**{'skip-cert-verify': True, 'server-cert-fingerprint': PIN}), True, True, 'contract'),
    ('HY2 checking on, leftover empty Reality block', plain_hy2(**{'skip-cert-verify': False, 'reality-opts': {}}), True, True, 'contract'),
    ('AnyTLS checking on', plain_anytls(**{'skip-cert-verify': False}), True, True, 'contract'),
    ('AnyTLS checking on, leftover Reality block without a key', plain_anytls(**{'skip-cert-verify': False, 'reality-opts': {'short-id': '00'}}), True, True, 'contract'),
    ('AnyTLS skip + pin in the Mihomo key', plain_anytls(**{'skip-cert-verify': True, 'fingerprint': PIN}), False, True, 'contract'),
    ('AnyTLS skip + pin in the Stash key', plain_anytls(**{'skip-cert-verify': True, 'server-cert-fingerprint': PIN}), True, False, 'contract'),
    # V1: a leftover Reality key proves nothing outside VLESS with tls on
    ('V1 VLESS tls false + leftover Reality key', candidate(tls=False, **key_block()), False, False, 'unverified'),
    ('V1 VLESS tls missing + Reality key', drop_none(candidate(tls=None, **key_block())), False, False, 'unverified'),
    ('V1 VLESS tls "true" text + Reality key', candidate(tls='true', **key_block()), False, False, 'unverified'),
    ('V1 AnyTLS skip, no pin, leftover Reality key', plain_anytls(**{'skip-cert-verify': True}, **key_block()), False, False, 'contract'),
    ('V1 HY2 skip, no pin, leftover Reality key', plain_hy2(**{'skip-cert-verify': True}, **key_block()), False, False, 'contract'),
    ('VLESS Reality block without a key', candidate(**{'reality-opts': {'short-id': '00'}}), False, False, 'unverified'),
    ('VLESS Reality block with a blank key, CA checked', candidate(**{'skip-cert-verify': False, 'reality-opts': {'public-key': ''}}), False, False, 'unverified'),
    ('VLESS plain tls false, CA checked', plain_vless(tls=False), False, False, 'unverified'),
    ('HY2 skip, only a uTLS hello', plain_hy2(**{'skip-cert-verify': True, 'client-fingerprint': 'chrome'}), False, False, 'contract'),
    ('HY2 skip "false" text', plain_hy2(**{'skip-cert-verify': 'false'}), False, False, 'contract'),
    ('HY2 skip null', plain_hy2(**{'skip-cert-verify': None}), False, False, 'contract'),
    ('HY2 skip 0', plain_hy2(**{'skip-cert-verify': 0}), False, False, 'contract'),
    ('HY2 skip + empty pin', plain_hy2(**{'skip-cert-verify': True, 'fingerprint': ''}), False, False, 'contract'),
)
ENTRY_REFUSED_TYPES = ('trojan', 'vmess')


@unittest.skipUnless(yaml, 'PyYAML required')
class ImportCase(isolation.SnapshotCase):
    """import_snapshot() and then generate(), as an operator migrating an existing client file would."""

    def source(self, nodes, sensitive=('cstone/Reality',)):
        path = self.root / 'source.yaml'
        groups = [{'name': aggregate.SENSITIVE, 'type': 'fallback', 'proxies': list(sensitive)}]
        path.write_text(json.dumps({'proxies': nodes, 'proxy-groups': groups}, ensure_ascii=False))
        return path

    def import_into(self, name, nodes, sensitive=('cstone/Reality',)):
        return fixtures.import_snapshot(self.root, name, self.source(nodes, sensitive))

    def pools(self, name):
        self.assertEqual(aggregate.generate(self.root, name), 0)
        self.assertEqual(aggregate.generate(self.root, name, check=True), 0)
        return {target: yaml.safe_load((self.root / 'clash-configs' / target / f'{name}.yaml').read_text()) for target in CLIENTS}


class EntryVerificationTest(ImportCase):
    def test_table_2_an_imported_node_joins_the_auto_pool_only_where_its_fields_verify_it(self):
        base = [isolation.reality('cstone', 20), isolation.reality('lax', 21)]
        for number, (text, node, stash, mihomo, _) in enumerate(ENTRY_ROWS):
            with self.subTest(text):
                name = f'pool{number}'
                self.import_into(name, [*base, node])
                for target, cfg in self.pools(name).items():
                    joins = {'stash': stash, 'mihomo': mihomo}[target]
                    self.assertEqual(isolation.auto_pool(cfg), ['lax/Reality'] + ([node['name']] if joins else []), target)

    def test_table_2_an_imported_sensitive_fallback_must_be_a_vless_verified_in_both_clients(self):
        for number, (text, node, _, _, outcome) in enumerate(ENTRY_ROWS):
            with self.subTest(text):
                name = f'fallback{number}'
                nodes = [isolation.reality('cstone', 20), isolation.reality('lax', 21), node]
                sensitive = ('cstone/Reality', node['name'])
                if outcome == 'accepted':
                    self.import_into(name, nodes, sensitive)
                    for target, cfg in self.pools(name).items():
                        groups = {g['name']: g for g in cfg['proxy-groups']}
                        self.assertEqual(groups[aggregate.SENSITIVE]['proxies'], list(sensitive), target)
                        self.assertEqual(isolation.auto_pool(cfg), ['lax/Reality'], target)
                else:
                    message = SENSITIVE_ERROR if outcome == 'unverified' else CONTRACT_ERROR
                    with self.assertRaisesRegex(ValueError, message) as caught:
                        self.import_into(name, nodes, sensitive)
                    self.assertNotIn('203.0.113', str(caught.exception))
                    self.assertFalse((self.root / 'profiles' / name).exists())

    def test_table_2_other_node_types_are_refused_at_the_door(self):
        for kind in ENTRY_REFUSED_TYPES:
            with self.subTest(kind):
                node = dict(plain_hy2(**{'skip-cert-verify': False}), type=kind, name=f'cand/{kind}')
                with self.assertRaisesRegex(ValueError, CONTRACT_ERROR):
                    self.import_into('other', [isolation.reality('cstone', 20), isolation.reality('lax', 21), node])
                self.assertFalse((self.root / 'profiles' / 'other').exists())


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
# Brackets and surrounding spaces have no generator spelling (a bracket opens a YAML flow sequence), so these rows are
# checked as snapshot JSON lines only.
JSON_ONLY_ADDRESS_ROWS = ('surrounding spaces', 'IPv6 brackets', 'IPv6 brackets, upper case, expanded',
                          'IPv4-mapped bracketed', 'IPv4-mapped bracketed upper case hex', 'bracketed and expanded IPv4-mapped')
OTHER_ROLES = (node_identity.ROLE_TRADING, node_identity.ROLE_SOCIAL, node_identity.ROLE_MANUAL_ONLY, node_identity.ROLE_SENSITIVE)


def address_node(host, key):
    return '  - ' + json.dumps({'name': 'x', 'type': 'vless', 'server': host, 'port': 443, 'tls': True,
                               'reality-opts': {'public-key': key}}) + '\n'


def address_block(host, key):
    return f'  - name: "x"\n    type: vless\n    server: {host}\n    port: 443\n    tls: true\n    reality-opts:\n      public-key: {key}\n'


def address_shapes(text):
    return [('json', address_node)] + ([] if text in JSON_ONLY_ADDRESS_ROWS else [('block', address_block)])


class AddressTableTest(isolation.SnapshotCase):
    def test_table_3_check_roles_refuses_one_server_under_two_roles_and_allows_one_role(self):
        for text, a, b, same in ADDRESS_PAIRS:
            for shape, build in address_shapes(text):
                fields = {'one/Reality': node_identity.parse_node(build(a, 'placeholder-key-1')),
                          'two/Reality': node_identity.parse_node(build(b, 'placeholder-key-2'))}
                for role in OTHER_ROLES:
                    with self.subTest(f'{text} [{shape}] {role} vs ordinary'):
                        roles = {'one': role}
                        if same:
                            with self.assertRaisesRegex(ValueError, f'服务器隔离冲突：one（{role}）与 two（普通）') as caught:
                                node_identity.check_roles(fields, roles)
                            self.assertNotIn('203.0.113', str(caught.exception))
                            self.assertNotIn('example.com', str(caught.exception))
                        else:
                            node_identity.check_roles(fields, roles)
                with self.subTest(f'{text} [{shape}] one role on both'):
                    for role in (node_identity.ROLE_ORDINARY, *OTHER_ROLES):
                        node_identity.check_roles(fields, {'one': role, 'two': role})

    def test_table_3_a_snapshot_plan_refuses_a_sensitive_and_an_ordinary_alias_on_one_server(self):
        for text, a, b, same in ADDRESS_PAIRS:
            with self.subTest(text):
                nodes = [dict(isolation.reality('cstone', 20), server=a), dict(isolation.reality('lax', 21), server=b)]
                self.snapshot(nodes)
                if same:
                    message = self.assert_refused('服务器隔离冲突：cstone（敏感服务）与 lax（普通）')
                    self.assertNotIn('203.0.113', message)
                    self.assertNotIn('example.com', message)
                else:
                    for target, cfg in self.render().items():
                        self.assertEqual(isolation.auto_pool(cfg), ['lax/Reality'], target)

    def test_table_3_a_snapshot_plan_allows_two_ordinary_aliases_on_one_server_however_spelled(self):
        for text, a, b, _ in ADDRESS_PAIRS:
            with self.subTest(text):
                nodes = [dict(isolation.reality('cstone', 20), server='198.51.100.77'), dict(isolation.reality('lax', 21), server=a),
                         dict(isolation.reality('copy', 22), server=b)]
                self.snapshot(nodes)
                for target, cfg in self.render().items():
                    self.assertEqual(isolation.auto_pool(cfg), ['lax/Reality', 'copy/Reality'], target)


# ----------------------------------------------------------------------------- 4. source claims
def settings_of(path):
    return dict(line.split('=', 1) for line in path.read_text().splitlines() if '=' in line)


class SourceClaimTableTest(unittest.TestCase):
    """A source that emits no node into a config, or a CDN that is not generated, never causes a conflict."""

    def world(self, *, devices='mac iphone', cdn='disabled', share='none', against='cstone', legacy=False,
              gcloud_cdn_only=False, lax_cdn=False):
        fixture = fixtures.AggregateTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture, self.root = fixture, fixture.root
        if not legacy:
            fixture.shared_plan()
        fixture.add_source('probe', 'probe', pin=False)
        fixture.save_plan()
        if gcloud_cdn_only:
            self.conf('backup', CDN_ONLY='true')
        if lax_cdn:
            self.conf('fast', CDN_ENABLE='true', CDN_HOSTNAME='cdn-shared.example.com')
        host = {('CDN host', 'gcloud'): 'cdn.example.com', ('CDN host', 'lax'): 'cdn-shared.example.com'}.get((share, against), 'cdn-probe.example.com')
        self.conf('probe', DEVICES=devices, CDN_HOSTNAME=host,
                  **{'disabled': {'CDN_ENABLE': 'false'}, 'no-ws-path': {'CDN_ENABLE': 'true', 'CDN_WS_PATH': None},
                     'generated': {'CDN_ENABLE': 'true'}, 'only': {'CDN_ENABLE': 'true', 'CDN_ONLY': 'true'}}[cdn])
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

    def outputs(self, device='mac'):
        name = 'routing.yaml' if 'credential_identity' in self.fixture.plan else f'routing-{device}.yaml'
        return {target: self.root / 'clash-configs' / target / name for target in CLIENTS}

    def assert_conflict(self, first, second, role='普通'):
        with self.assertRaisesRegex(ValueError, f'服务器隔离冲突：{first}（敏感服务）与 {second}（{role}）') as caught:
            self.fixture.generate()
        for private in ('203.0.113', 'example.com', 'AAAA', 'BBBB', 'CCCC', 'DDDD'):
            self.assertNotIn(private, str(caught.exception))
        for device in ('mac', 'iphone'):
            for path in self.outputs(device).values():
                self.assertFalse(path.exists(), path)

    def assert_pool(self, expected, device='mac'):
        self.assertEqual(self.fixture.generate(), 0)
        for target, path in self.outputs(device).items():
            self.assertEqual(sorted(isolation.auto_pool(yaml.safe_load(path.read_text()))), sorted(expected), (device, target))

    # What the probe adds to the ⚡ 自动测速 pool beside lax/Reality, by CDN state; lax's HY2 is unpinned and stays out.
    POOL = {'disabled': ('probe/Reality',), 'no-ws-path': ('probe/Reality',),
            'generated': ('probe/Reality', 'probe/CDN'), 'only': ('probe/CDN',)}

    # The spec of a conflict between the probe (ordinary) and a source of another role, written as patterns. A source's
    # STATIC_IP and REALITY_PUBLIC count whenever it emits a node into the config; a CDN host name counts only as
    # the `server` of a CDN node the generator emitted. A source that emits nothing there holds no server in it.
    CONFLICT_PATTERNS = (
        {'emits': {'yes'}, 'share': {'STATIC_IP', 'REALITY_PUBLIC'}},
        {'emits': {'yes'}, 'share': {'CDN host'}, 'cdn': {'generated', 'only'}},
    )

    def conflicts_by_spec(self, emits, share, cdn):
        row = {'emits': 'yes' if emits else 'no', 'share': share, 'cdn': cdn}
        return any(all(row[key] in allowed for key, allowed in pattern.items()) for pattern in self.CONFLICT_PATTERNS)

    @unittest.skipUnless(yaml, 'PyYAML required')
    def test_table_4_a_sensitive_source_against_the_probe_in_a_shared_identity_plan(self):
        for devices, cdn, share in itertools.product(('mac iphone', 'iphone'), ('disabled', 'no-ws-path', 'generated', 'only'),
                                                     ('none', 'STATIC_IP', 'REALITY_PUBLIC', 'CDN host')):
            emits = 'mac' in devices.split()
            against = 'gcloud' if share == 'CDN host' else 'cstone'
            with self.subTest(f'probe DEVICES={devices} CDN {cdn} shares {share} with {against} (different roles)'):
                self.world(devices=devices, cdn=cdn, share=share, against=against)
                if self.conflicts_by_spec(emits, share, cdn):
                    self.assert_conflict(against, 'probe')
                else:
                    self.assert_pool(['lax/Reality', *(self.POOL[cdn] if emits else ())])

    @unittest.skipUnless(yaml, 'PyYAML required')
    def test_table_4_a_cdn_only_sensitive_source_still_holds_its_address_and_key(self):
        # (probe DEVICES, probe CDN, shared, conflict): the sensitive profile emits its CDN node only
        for devices, cdn, share, conflict in (('mac iphone', 'disabled', 'STATIC_IP', True), ('mac iphone', 'disabled', 'REALITY_PUBLIC', True),
                                              ('mac iphone', 'generated', 'CDN host', True), ('mac iphone', 'disabled', 'none', False),
                                              ('iphone', 'disabled', 'STATIC_IP', False)):
            with self.subTest(f'CDN-only gcloud, probe DEVICES={devices} CDN {cdn} shares {share}'):
                self.world(devices=devices, cdn=cdn, share=share, against='gcloud', gcloud_cdn_only=True)
                if conflict:
                    self.assert_conflict('gcloud', 'probe')
                else:
                    self.assert_pool(['lax/Reality', *(self.POOL[cdn] if 'mac' in devices.split() else ())])

    @unittest.skipUnless(yaml, 'PyYAML required')
    def test_table_4_two_ordinary_sources_may_share_whatever_they_emit(self):
        for cdn, share in (('disabled', 'STATIC_IP'), ('disabled', 'REALITY_PUBLIC'), ('generated', 'CDN host')):
            with self.subTest(f'probe CDN {cdn} shares {share} with lax (same role)'):
                self.world(cdn=cdn, share=share, against='lax', lax_cdn=share == 'CDN host')
                self.assert_pool(['lax/Reality', *(('lax/CDN',) if share == 'CDN host' else ()), *self.POOL[cdn]])

    @unittest.skipUnless(yaml, 'PyYAML required')
    def test_table_4_per_device_configs_judge_each_device_on_its_own_nodes(self):
        # Legacy devices plan: one config per device. The probe emits only into the iphone config.
        with self.subTest('iphone-only probe shares STATIC_IP with the sensitive source: both are in the iphone config'):
            self.world(devices='iphone', share='STATIC_IP', legacy=True)
            self.assert_conflict('cstone', 'probe')
        with self.subTest('iphone-only probe shares nothing'):
            self.world(devices='iphone', legacy=True)
            self.assert_pool(['lax/Reality'], 'mac')
            self.assert_pool(['lax/Reality', 'probe/Reality'], 'iphone')
        with self.subTest('iphone-only probe shares STATIC_IP with the ordinary lax'):
            self.world(devices='iphone', share='STATIC_IP', against='lax', legacy=True)
            self.assert_pool(['lax/Reality'], 'mac')
            self.assert_pool(['lax/Reality', 'probe/Reality'], 'iphone')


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


# ----------------------------------------------------------------------------- 6. the three GitHub review comments
@unittest.skipUnless(yaml, 'PyYAML required')
class ReviewCommentTest(ImportCase):
    def test_comment_1_serialized_snapshot_nodes_are_judged_by_fields_not_by_text(self):
        # An imported HY2 that skips certificate checking and has no pin stays out of the auto pool;
        # a sensitive fallback VLESS that cannot be verified is refused at the import.
        skipping = plain_hy2(**{'skip-cert-verify': True})
        self.import_into('first', [isolation.reality('cstone', 20), isolation.reality('lax', 21), skipping])
        for target, cfg in self.pools('first').items():
            self.assertEqual(isolation.auto_pool(cfg), ['lax/Reality'], target)
        unverified = plain_vless(**{'skip-cert-verify': True})
        with self.assertRaisesRegex(ValueError, SENSITIVE_ERROR):
            self.import_into('second', [isolation.reality('cstone', 20), isolation.reality('lax', 21), dict(unverified, name='gcloud/CDN')],
                             ('cstone/Reality', 'gcloud/CDN'))
        self.assertFalse((self.root / 'profiles' / 'second').exists())

    def test_comment_2_a_sensitive_server_is_excluded_whole_by_alias_and_never_shares_a_machine(self):
        # Names without an `alias/` prefix are refused, so no sensitive node can hide from the exclusion by its name.
        unqualified = dict(isolation.reality('cstone', 20), name='US-Reality')
        with self.assertRaisesRegex(ValueError, '服务器别名/协议'):
            self.import_into('third', [unqualified, isolation.reality('lax', 21)], ('US-Reality',))
        self.assertFalse((self.root / 'profiles' / 'third').exists())
        # A same-machine sibling under another alias is refused across roles.
        sibling = isolation.hy2('lax', 20, **{'skip-cert-verify': False})
        with self.assertRaisesRegex(ValueError, '服务器隔离冲突：cstone（敏感服务）与 lax（普通）'):
            self.import_into('fourth', [isolation.reality('cstone', 20), isolation.reality('lax', 21), sibling])
        self.assertFalse((self.root / 'profiles' / 'fourth').exists())

    def test_comment_3_strict_mihomo_with_google_ai_following_sensitive_routes_the_studio_backends_to_ai(self):
        fixture = fixtures.AggregateTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.shared_plan()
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
