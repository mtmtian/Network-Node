"""Decide from a node's parsed fields whether its server is verified and whose server it is.

A node reaches the aggregate composer in one of two shapes: the generator block
(`  - name: "..."`, then four-space keys) or the one-line JSON of a private snapshot
(`  - {...}`). Both are reduced to the same field dict, so verification and identity
never depend on how the node was quoted. Anything else fails closed, and error text
names no address, key or other node content.
"""
import json
import re

from settings import NAME

ROLE_SENSITIVE, ROLE_TRADING, ROLE_SOCIAL, ROLE_MANUAL_ONLY, ROLE_ORDINARY = '敏感服务', '交易', '社媒', '仅手动', '普通'
SHAPE_ERROR = '节点格式无法识别，已停止（未显示内容）'
NAMING_ERROR = ('快照节点名称必须是「服务器别名/协议」，才能把敏感服务器的所有协议排除在 ⚡ 自动测速之外；'
                '请从汇总主配置文件重新导入（未显示内容）')
NAME_LINE = re.compile(r' {2}- name: ("(?:[^"\\]|\\.)*")')
KEY_LINE = re.compile(r'( {4}| {6})([A-Za-z][A-Za-z0-9_-]*):(?: +(.*))?')
NESTED_LINE = re.compile(r' {6,}\S.*')
REALITY_OPTS = 'reality-opts'


def _nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def _scalar(text):
    if text.startswith('"'):
        value = json.loads(text)
        if not isinstance(value, str):
            raise ValueError(SHAPE_ERROR)
        return value
    # Only the bare words true and false are booleans; every other text, "True" included, stays a string.
    return {'true': True, 'false': False}.get(text, text)


def _generator_fields(lines):
    """Top-level keys, plus the `reality-opts` children; other nested lines only have to be indented."""
    head = NAME_LINE.fullmatch(lines[0])
    if not head:
        raise ValueError(SHAPE_ERROR)
    fields = {'name': json.loads(head[1])}
    header = None
    for line in lines[1:]:
        key = KEY_LINE.fullmatch(line)
        if key and len(key[1]) == 4:
            name, value = key[2], key[3]
            if name in fields or (name == REALITY_OPTS and value):
                raise ValueError(SHAPE_ERROR)
            if value:
                fields[name], header = _scalar(value), None
            else:
                fields[name], header = ({} if name == REALITY_OPTS else None), name
        elif header == REALITY_OPTS:
            if not (key and key[3]) or key[2] in fields[REALITY_OPTS]:
                raise ValueError(SHAPE_ERROR)
            fields[REALITY_OPTS][key[2]] = _scalar(key[3])
        elif not (header and NESTED_LINE.fullmatch(line)):
            raise ValueError(SHAPE_ERROR)
    return fields


def _unique_keys(pairs):
    if len({key for key, _ in pairs}) != len(pairs):
        raise ValueError(SHAPE_ERROR)
    return dict(pairs)


def node_fields(node):
    """Check the fields every consumer reads; return the same dict."""
    opts = node.get(REALITY_OPTS)
    if not _nonempty(node.get('server')) or (opts is not None and not isinstance(opts, dict)):
        raise ValueError(SHAPE_ERROR)
    return node


def parse_node(block):
    """Fields of one rendered node, from either shape; any other shape raises ValueError."""
    try:
        lines = [line.rstrip() for line in block.rstrip('\n').split('\n')]
        if lines[0].startswith('  - {'):
            node = json.loads(block.rstrip('\n')[4:], object_pairs_hook=_unique_keys)
            if len(lines) != 1 or not isinstance(node, dict):
                raise ValueError(SHAPE_ERROR)
        else:
            node = _generator_fields(lines)
        return node_fields(node)
    except (ValueError, AttributeError):
        raise ValueError(SHAPE_ERROR) from None


def node_verified(node):
    """Reality authenticates by key; any other node needs certificate checking on, or a certificate pin.

    `client-fingerprint` only picks the uTLS hello, so it is never a pin. Checking is on only when
    `skip-cert-verify` is absent or exactly false; every other value (null, 0, "false", "True") skips it.
    """
    opts = node.get(REALITY_OPTS)
    if isinstance(opts, dict) and _nonempty(opts.get('public-key')):
        return True
    return (node.get('skip-cert-verify', False) is False
            or any(_nonempty(node.get(key)) for key in ('fingerprint', 'server-cert-fingerprint')))


def node_identity(node):
    """The server address and Reality public key this node stands for."""
    found = {('server', node['server'].strip().lower())}
    opts = node.get(REALITY_OPTS)
    if isinstance(opts, dict) and _nonempty(opts.get('public-key')):
        found.add(('reality-key', opts['public-key'].strip()))
    return found


def server_alias(name):
    """The server alias of an `alias/protocol` node name."""
    alias, slash, protocol = name.partition('/')
    if not (slash and protocol and '/' not in protocol and NAME.fullmatch(alias)):
        raise ValueError(NAMING_ERROR)
    return alias


def check_roles(fields_by_name, roles):
    """Servers with different roles may share no server address and no Reality key.

    `roles` maps alias to role; every other alias is ordinary. Two aliases of one role may share a server.
    """
    owners = {}
    for name, node in fields_by_name.items():
        alias = server_alias(name)
        role = roles.get(alias, ROLE_ORDINARY)
        for element in node_identity(node):
            first_alias, first_role = owners.setdefault(element, (alias, role))
            if first_role != role:
                raise ValueError(f'服务器隔离冲突：{first_alias}（{first_role}）与 {alias}（{role}）'
                                 '指向同一台服务器或共用 Reality 公钥，不同用途的服务器必须各自独立')


def check_servers(fields, roles, general_nodes, sensitive, excluded_aliases, *, daily=False):
    """What would make a render impossible, found before any group is built; returns the ⚡ 自动测速 pool.

    `fields` holds every node of the config, `general_nodes` those that may be tested at all,
    `excluded_aliases` the servers kept for sensitive traffic.
    """
    check_roles(fields, roles)
    pool = [name for name in general_nodes
            if server_alias(name) not in excluded_aliases and not name.endswith('/Reality-WARP')
            and node_verified(fields[name])]
    if not pool:
        raise ValueError('⚡ 自动测速没有可用节点：需要至少一台非敏感、非交易、非社媒、非手动专用服务器上已校验证书的节点')
    if not daily and not all(node_verified(fields[name]) for name in sensitive):
        raise ValueError('敏感服务主备节点必须已校验服务器证书')
    return pool
