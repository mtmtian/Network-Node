"""Decide from a node's parsed fields whether its server is verified and whose server it is.

Decode only the generator fields used for verification and identity; leave
all credential text untouched. Reject unknown shapes without logging node data.
"""
import ipaddress
import json
import re

from settings import NAME

ROLE_SENSITIVE, ROLE_TRADING, ROLE_SOCIAL, ROLE_MANUAL_ONLY, ROLE_ORDINARY = '敏感服务', '交易', '社媒', '仅手动', '普通'
SHAPE_ERROR = '节点格式无法识别，已停止（未显示内容）'
NAMING_ERROR = '节点名称必须是「服务器别名/协议」（未显示内容）'
NAME_LINE = re.compile(r' {2}- name: "(?:[^"\\]|\\.)*"')
KEY_LINE = re.compile(r'( {4}| {6})([A-Za-z][A-Za-z0-9_-]*):(?: +(.*))?')
NESTED_LINE = re.compile(r' {6,}\S.*')
REALITY_OPTS = 'reality-opts'
PUBLIC_KEY = 'public-key'
# The only generator fields that are decoded: yes/no switches first, then text.
FLAG_FIELDS = ('tls', 'skip-cert-verify')
READ_FIELDS = (*FLAG_FIELDS, 'type', 'server', 'fingerprint', 'server-cert-fingerprint')
# The key a client reads a certificate pin from; `client-fingerprint` is a uTLS hello, never a pin.
PIN_KEYS = {'stash': 'server-cert-fingerprint', 'mihomo': 'fingerprint'}
PLAIN_WORD = re.compile(r'[A-Za-z0-9_.:/+=-]+')
# Plain words YAML reads as null, a boolean or a number, not as text.
NOT_TEXT = re.compile(r'(?i)null|true|false|[-+]?(?:(?:\d[\d_]*(?:\.[\d_]*)?|\.\d[\d_]*)(?:e[-+]?\d+)?|0[xob][\da-f_]+|\.inf|\.nan)')
UNREADABLE = object()


def _nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def _decode(text, flag):
    """The value of a field verification or identity reads, or UNREADABLE when its spelling is not one plain reading.

    A double-quoted value must be a whole JSON string (a YAML-only escape such as \\x41 is not); a bare word
    must be plain text, or exactly true or false for a switch. Quotes of any other kind, comments and flow
    syntax are all unreadable.
    """
    if text.startswith('"'):
        try:
            value = json.loads(text)
        except ValueError:
            return UNREADABLE
        return value if isinstance(value, str) else UNREADABLE
    if flag:
        return {'true': True, 'false': False}.get(text, UNREADABLE)
    return text if PLAIN_WORD.fullmatch(text) and not NOT_TEXT.fullmatch(text) else UNREADABLE


def parse_node(block):
    """Check the block's shape; decode only READ_FIELDS and the `reality-opts` public key."""
    lines = [line.rstrip() for line in block.rstrip('\n').split('\n')]
    if not NAME_LINE.fullmatch(lines[0]):
        raise ValueError(SHAPE_ERROR)
    # `name` is already taken by the first line; a second one would leave a group naming a node that is not there.
    fields, seen, nested, header = {}, {'name'}, set(), None
    for line in lines[1:]:
        key = KEY_LINE.fullmatch(line)
        if key and len(key[1]) == 4:
            name, value = key[2], key[3]
            if name in seen or (name == REALITY_OPTS and value):
                raise ValueError(SHAPE_ERROR)
            seen.add(name)
            header = None if value else name
            if name == REALITY_OPTS:
                fields[name] = {}
            elif name in READ_FIELDS:
                fields[name] = _decode(value, name in FLAG_FIELDS) if value else None
        elif header == REALITY_OPTS:
            if not (key and key[3]) or key[2] in nested:
                raise ValueError(SHAPE_ERROR)
            nested.add(key[2])
            if key[2] == PUBLIC_KEY:
                fields[REALITY_OPTS][PUBLIC_KEY] = _decode(key[3], False)
        elif not (header and NESTED_LINE.fullmatch(line)):
            raise ValueError(SHAPE_ERROR)
    if not _nonempty(fields.get('server')) or not _nonempty(fields.get('type')):
        raise ValueError(SHAPE_ERROR)
    return fields


def node_verified(node, target):
    """Whether the node proves its server to the client `target`; whatever is not positively verified is not.

    The protocol decides first, then the proof that protocol actually uses:
    - VLESS needs `tls` exactly true. With a `reality-opts` block the proof is its non-empty `public-key` alone,
      so a block without a key proves nothing; without a block it is certificate checking or a pin.
    - HY2 and AnyTLS are always TLS, so the proof is certificate checking or a pin; a `reality-opts` block on
      them is ignored.
    - Any other type is unverified, whatever fields it carries.
    Checking is on only when `skip-cert-verify` is absent or exactly false; every other value (null, 0, "false",
    "True") skips it. A pin is a non-empty string in the key `target` reads; `client-fingerprint` is never one.
    """
    kind, opts = node.get('type'), node.get(REALITY_OPTS)
    if kind == 'vless':
        if node.get('tls') is not True:
            return False
        if opts is not None:
            return _nonempty(opts.get(PUBLIC_KEY))
    elif kind not in ('hysteria2', 'anytls'):
        return False
    return node.get('skip-cert-verify', False) is False or _nonempty(node.get(PIN_KEYS[target]))


def canonical_host(value):
    """One spelling per server address: IP literals compressed (brackets dropped), host names lower case without a root dot.

    An IPv4-mapped IPv6 literal (`::ffff:203.0.113.20`, `::ffff:cb00:7114`, in any spelling) is the IPv4 address
    it carries. IPv4-compatible (`::203.0.113.20`) and NAT64 (`64:ff9b::203.0.113.20`) literals stay IPv6, and an
    IPv4 text with leading zeros, which Python rejects as an address, stays a host name.
    Whether a host name and an IP address are the same server is not decided; nothing is resolved.
    """
    text = value.strip()
    try:
        address = ipaddress.ip_address(text[1:-1] if text[:1] == '[' and text[-1:] == ']' else text)
    except ValueError:
        return text.lower().removesuffix('.')
    return (getattr(address, 'ipv4_mapped', None) or address).compressed


def _identity(host=None, key=None):
    """The identity elements of a server: its canonical address and its Reality public key (compared as given)."""
    return ({('server', canonical_host(host))} if _nonempty(host) else set()) | (
        {('reality-key', key.strip())} if _nonempty(key) else set())


def node_identity(node):
    """The server address and Reality public key this node stands for.

    Any Reality key the node carries counts, whatever its type or `tls` says: verification ignores a leftover
    key, but here it can only add a conflict between roles, never hide one.
    """
    opts = node.get(REALITY_OPTS)
    return _identity(node['server'], opts.get(PUBLIC_KEY) if opts else None)


def source_identity(settings):
    """A source's configured address and Reality key may identify a shared server."""
    return _identity(settings.get('STATIC_IP'), settings.get('REALITY_PUBLIC'))


def server_alias(name):
    """The server alias of an `alias/protocol` node name."""
    alias, slash, protocol = name.partition('/')
    if not (slash and protocol and '/' not in protocol and NAME.fullmatch(alias)):
        raise ValueError(NAMING_ERROR)
    return alias


def check_roles(fields_by_name, roles, claims=None):
    """Servers with different roles may share no server address and no Reality key.

    `roles` maps alias to role; every other alias is ordinary. Two aliases of one role may share a server.
    `claims` maps alias to identity elements its source profile adds to what its nodes show. A claim counts only
    for an alias with at least one node in `fields_by_name`: a source that emits nothing into this config holds
    no server in it.
    """
    identities = {}
    for name, node in fields_by_name.items():
        identities.setdefault(server_alias(name), set()).update(node_identity(node))
    for alias, elements in (claims or {}).items():
        if alias in identities:
            identities[alias] |= elements
    owners = {}
    for alias, elements in identities.items():
        role = roles.get(alias, ROLE_ORDINARY)
        for element in sorted(elements):
            first_alias, first_role = owners.setdefault(element, (alias, role))
            if first_role != role:
                raise ValueError(f'服务器隔离冲突：{first_alias}（{first_role}）与 {alias}（{role}）'
                                 '指向同一台服务器或共用 Reality 公钥，不同用途的服务器必须各自独立')


def check_servers(fields, roles, general_nodes, sensitive, excluded_aliases, target, *, daily=False, claims=None,
                  ordered=False):
    """Validate role isolation and build the verified latency or ordered fallback pool.

    `fields` holds every node of the config, `general_nodes` those that may be tested at all,
    `excluded_aliases` the servers kept for sensitive traffic, `target` the client that reads the config.
    """
    check_roles(fields, roles, claims)
    pool = [name for name in general_nodes
            if server_alias(name) not in excluded_aliases
            and node_verified(fields[name], target)]
    if not pool:
        if ordered:
            raise ValueError('overseas_fallback 没有可用的已校验节点')
        raise ValueError('⚡ 自动测速没有可用节点：需要至少一台非敏感、非交易、非社媒、非手动专用服务器上已校验证书的节点')
    if not daily and not all(node_verified(fields[name], target) for name in sensitive):
        raise ValueError('敏感服务主备节点必须已校验服务器证书')
    return pool
