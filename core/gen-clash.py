#!/usr/bin/env python3
"""Generate Stash-first, Mihomo-compatible YAML configs, one shared identity per client.

Reads deploy.conf (DEVICES, REALITY_PORT, REALITY_SNI) and
.secrets.env (STATIC_IP, REALITY_PUBLIC, REALITY_SHORTID, HY2_PORT,
ANYTLS_PORT, ANYTLS_PASS, and per-device REALITY_UUID_<dev> / HY2_PASS_<dev>).

Reality/Hysteria2 use per-device credentials. AnyTLS uses one automatically
managed password per profile; removing a device rotates it during deployment.
Strict routing uses Reality only; daily routing also offers HY2/AnyTLS.
"""
import pathlib
import os
import re
import sys
import argparse
import hashlib
from settings import FILE_PREFIX_PATTERN, load_settings, validate
from client_output import write_outputs
from client_policy import adapt_config, protect_lightpanda
from sensitive_policy import domain_rules, app_rules

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--check", action="store_true", help="只检查输出是否与当前配置一致，不写文件")
parser.add_argument("--client", choices=("stash", "mihomo", "both"), default="both", help="客户端目标，默认同时生成两份")
parser.add_argument("--identity", help="复用的已有凭据身份；不创建或轮换服务器账号")
args = parser.parse_args()

ROOT = pathlib.Path(os.environ.get("NETWORK_NODE_ROOT", pathlib.Path(__file__).resolve().parent.parent))
PROFILE = os.environ.get("NETWORK_NODE_PROFILE", "").strip()
STATE_DIR = pathlib.Path(
    os.environ.get(
        "NETWORK_NODE_STATE_DIR",
        ROOT / "profiles" / PROFILE if PROFILE else ROOT,
    )
)
OUT_DIR = pathlib.Path(os.environ.get("NETWORK_NODE_CLIENTS_DIR", ROOT / "clash-configs"))


try:
    env = load_settings(STATE_DIR)
    if args.identity:
        env["CLIENT_IDENTITY"] = args.identity
    targets = ("stash", "mihomo") if args.client == "both" else (args.client,)
    for target in targets:
        validate(env | {"CLIENT_TARGET": target})
except (ValueError, OSError) as exc:
    sys.exit(f"ERROR: {exc}")
if env.get("CLIENT_CONFIG_ENABLE", "true") == "false":
    print("此 profile 已停用客户端配置输出，跳过生成和一致性检查")
    sys.exit(0)
AI_STRICT_MODE = env.get("AI_STRICT_MODE", "false") == "true"
FILE_PREFIX = env.get("CLIENT_FILE_PREFIX", "").strip() or PROFILE

devices = env.get("DEVICES", "mac iphone").split()
safe_name = FILE_PREFIX_PATTERN
if not FILE_PREFIX or not safe_name.fullmatch(FILE_PREFIX):
    sys.exit(
        "ERROR: CLIENT_FILE_PREFIX（或 profile 名）只能包含 1-64 位字母、数字、点、下划线和连字符"
    )
if not devices or len(devices) != len(set(devices)):
    sys.exit("ERROR: DEVICES 不能为空或包含重复设备名")
unsafe_devices = [device for device in devices if not safe_name.fullmatch(device)]
if unsafe_devices:
    sys.exit(f"ERROR: DEVICES 包含不安全设备名 {unsafe_devices}")

# Keep server account inventory intact; client files share one existing identity.
identity = args.identity or env.get("CLIENT_IDENTITY", "").strip() or ("mac" if "mac" in devices else devices[0])
if identity not in devices:
    sys.exit("ERROR: CLIENT_IDENTITY/--identity 必须是 DEVICES 中的已有身份")

PRIVACY_MODE = env.get("PRIVACY_MODE", "false") == "true"
required = ["DEVICES", "STATIC_IP", "REALITY_PORT", "REALITY_PUBLIC", "REALITY_SHORTID",
            "HY2_PORT", "ANYTLS_PORT", "ANYTLS_PASS"]
missing = [k for k in required if not env.get(k)]
if missing:
    sys.exit(f"ERROR: 缺少必要变量 {missing}（应由部署入口自动生成，请检查 profile 状态）")
if not env.get(f"REALITY_UUID_{identity}") or not env.get(f"HY2_PASS_{identity}"):
    sys.exit(f"ERROR: 设备 {identity} 缺少 REALITY_UUID_{identity} / HY2_PASS_{identity}")

HY2_PORT_RANGE = env.get("HY2_PORT_RANGE", "").strip()
HY2_HOP_INTERVAL = env.get("HY2_HOP_INTERVAL", "").strip()
HY2_SNI = env.get("HY2_SNI", "www.bing.com").strip() or "www.bing.com"
HY2_ACME_ENABLE = env.get("HY2_ACME_ENABLE", "false") == "true"
HY2_ACME_DOMAIN = env.get("HY2_ACME_DOMAIN", "").strip()
if HY2_ACME_ENABLE and not HY2_ACME_DOMAIN:
    sys.exit("ERROR: HY2_ACME_ENABLE=true 但缺少 HY2_ACME_DOMAIN")
HY2_CLIENT_SNI = HY2_ACME_DOMAIN if HY2_ACME_ENABLE else HY2_SNI
HY2_SKIP_CERT_VERIFY = "false" if HY2_ACME_ENABLE else "true"
HY2_CERT_SHA256 = env.get("HY2_CERT_SHA256", "").replace(":", "").lower()
if HY2_CERT_SHA256 and not re.fullmatch(r"[0-9a-f]{64}", HY2_CERT_SHA256):
    sys.exit("ERROR: HY2_CERT_SHA256 必须是 64 位 SHA256 指纹")
HY2_OBFS_ENABLE = env.get("HY2_OBFS_ENABLE", "false") == "true"
HY2_OBFS_PASSWORD = env.get("HY2_OBFS_PASSWORD", "").strip()
if HY2_OBFS_ENABLE and not HY2_OBFS_PASSWORD:
    sys.exit("ERROR: HY2_OBFS_ENABLE=true 但缺少 HY2_OBFS_PASSWORD")

# ── Hysteria2 Brutal 拥塞控制（可选）──
# 只有同时设置 HY2_UP / HY2_DOWN 才注入 up/down，激活 Brutal（无视丢包按固定带宽发送），
# 这是 Hysteria2 在跨太平洋丢包链路上提速的核心。值必须填你实测速度的 ~80%——填太高会
# 自伤丢包反而更慢。留空 = 保持 Hysteria2 默认动态 CC（向后兼容，与历史行为一致）。
HY2_UP = env.get("HY2_UP", "").strip()
HY2_DOWN = env.get("HY2_DOWN", "").strip()


def node_ref_block(names):
    return "\n".join(f'      - "{name}"' for name in names)


def direct_proxy_blocks(dev_uuid, hy2_password):
    hy2_port = (
        f"    ports: {HY2_PORT_RANGE}\n"
        if HY2_PORT_RANGE
        else f"    port: {env['HY2_PORT']}\n"
    )
    hy2_hop = f"    hop-interval: {HY2_HOP_INTERVAL}\n" if HY2_HOP_INTERVAL else ""
    hy2_obfs = ""
    if HY2_OBFS_ENABLE:
        hy2_obfs = (
            "    obfs: salamander\n"
            f"    obfs-password: {HY2_OBFS_PASSWORD}\n"
        )

    reality = f'''  - name: "US-Reality"
    type: vless
    server: {env['STATIC_IP']}
    port: {env['REALITY_PORT']}
    uuid: {dev_uuid}
    network: tcp
    tls: true
    udp: true
    flow: xtls-rprx-vision
    servername: "{env.get('REALITY_SNI', '')}"
    sni: "{env.get('REALITY_SNI', '')}"
    client-fingerprint: chrome
    reality-opts:
      public-key: {env['REALITY_PUBLIC']}
      short-id: "{env['REALITY_SHORTID']}"
'''
    hy2 = f'''  - name: "US-HY2"
    type: hysteria2
    server: {env['STATIC_IP']}
{hy2_port}    password: "{hy2_password}"
    sni: {HY2_CLIENT_SNI}
    skip-cert-verify: {HY2_SKIP_CERT_VERIFY}
    alpn:
      - h3
{HY2_PIN}{HY2_BW}{hy2_hop}{hy2_obfs}'''
    if CLIENT_TARGET == "stash":
        hy2 = hy2.replace("    password:", "    auth:")
    anytls = f'''  - name: "US-AnyTLS"
    type: anytls
    server: {env['STATIC_IP']}
    port: {env['ANYTLS_PORT']}
    password: "{env['ANYTLS_PASS']}"
    sni: {HY2_SNI}
    skip-cert-verify: true
    client-fingerprint: chrome
    udp: true
'''
    return reality, hy2, anytls

TEMPLATE_PATH = pathlib.Path(__file__).with_name("client.yaml.tmpl")
TEMPLATE = TEMPLATE_PATH.read_text()


rendered = {}
template_revision = hashlib.sha256(
    pathlib.Path(__file__).read_bytes() + TEMPLATE_PATH.read_bytes()
    + pathlib.Path(__file__).with_name("settings.py").read_bytes()
    + pathlib.Path(__file__).with_name("client_policy.py").read_bytes()
    + pathlib.Path(__file__).with_name("sensitive_policy.py").read_bytes()
    + pathlib.Path(__file__).with_name("sensitive-services.json").read_bytes()
).hexdigest()[:12]
for CLIENT_TARGET in targets:
    HY2_PIN = ""
    if not HY2_ACME_ENABLE and HY2_CERT_SHA256:
        pin_field = "server-cert-fingerprint" if CLIENT_TARGET == "stash" else "fingerprint"
        HY2_PIN = f'    {pin_field}: "{HY2_CERT_SHA256}"\n'
    HY2_BW = f'    up: "{HY2_UP}"\n    down: "{HY2_DOWN}"\n' if HY2_UP and HY2_DOWN else ""
    if CLIENT_TARGET == "stash" and HY2_UP and HY2_DOWN:
        def mbps(value):
            match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([kmg]?bps)?", value, re.I)
            return float(match[1]) * {None: 1, "bps": 0.000001, "kbps": 0.001, "mbps": 1, "gbps": 1000}[match[2].lower() if match[2] else None]
        HY2_BW = f"    up-speed: {mbps(HY2_UP):g}\n    down-speed: {mbps(HY2_DOWN):g}\n"
    reality_proxy, hy2_proxy, anytls_proxy = direct_proxy_blocks(
        env[f"REALITY_UUID_{identity}"], identity + ":" + env[f"HY2_PASS_{identity}"]
    )
    ai_nodes = ["US-Reality"]
    nodes = node_ref_block(["US-Reality", "US-HY2", "US-AnyTLS"])
    cn_policy_options = (
        '      - "🌐 代理流量"\n      - DIRECT'
        if PRIVACY_MODE
        else '      - DIRECT\n      - "🌐 代理流量"'
    )

    yaml = TEMPLATE.format(
        CONFIG_LABEL="config — device: shared",
        PROFILE_OWNER=PROFILE or FILE_PREFIX,
        TARGET_LABEL=CLIENT_TARGET,
        STRICT_LABEL=str(AI_STRICT_MODE).lower(),
        TEMPLATE_REVISION=template_revision,
        SENSITIVE_RULES=domain_rules("🤖 AI 隐私出口"),
        APP_RULES=app_rules(CLIENT_TARGET, "🤖 AI 隐私出口"),
        DNS_FOLLOW_RULE="  follow-rule: true" if CLIENT_TARGET == "stash" else "  respect-rules: true",
        STUN_PROTOCOL_RULE="  - PROTOCOL,STUN,🤖 AI 隐私出口" if CLIENT_TARGET == "stash" else "",
        SERVER_LABEL=(
            f"{env['STATIC_IP']} | primary: VLESS+Reality:{env['REALITY_PORT']} | "
            f"{'reserved' if AI_STRICT_MODE else 'fallback'}: Hysteria2:{env['HY2_PORT']}/udp, AnyTLS:{env['ANYTLS_PORT']}/tcp"
        ),
        REALITY_PROXY=reality_proxy,
        HY2_PROXY=hy2_proxy,
        ANYTLS_PROXY=anytls_proxy,
        AI_PROXIES=node_ref_block(ai_nodes),
        CN_POLICY_OPTIONS=cn_policy_options,
        FALLBACK_PROXIES=nodes,
        AUTO_PROXIES=nodes,
        MANUAL_PROXIES=nodes,
        ALL_PROXIES=nodes,
        **env,
    )
    yaml = adapt_config(yaml, CLIENT_TARGET, AI_STRICT_MODE, ai_nodes)
    yaml = protect_lightpanda(yaml, CLIENT_TARGET)
    rendered[OUT_DIR / CLIENT_TARGET / f"{FILE_PREFIX}.yaml"] = yaml

try:
    current = True
    for target in targets:
        directory = OUT_DIR / target
        result = write_outputs(directory, PROFILE or FILE_PREFIX,
                               {path: text for path, text in rendered.items() if path.parent == directory},
                               check=args.check)
        current = result and current
except (ValueError, OSError) as exc:
    sys.exit(f"ERROR: {exc}")
if args.check:
    print("配置与当前源一致" if current else "配置缺失或已过期；请运行 render")
    sys.exit(0 if current else 1)
print(f"全部 {len(targets)} 份共享身份客户端 配置已写入 {OUT_DIR}；AI 严格模式={AI_STRICT_MODE}")
