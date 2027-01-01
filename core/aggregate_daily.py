"""Mihomo daily sections. The main Stash and daily fallback is composed in client_aggregate."""

OVERSEAS_DNS = ('8.8.8.8', '8.8.4.4')
X_SUFFIXES = ('x.com', 'twitter.com', 'twimg.com', 't.co')


def apple_ai_rules(ai):
    return (''.join(f'  - DOMAIN,{host},{ai}\n' for host in (
        'apple-relay.apple.com', 'apple-relay.cloudflare.com',
        'apple-relay.fastly-edge.com', 'cp4.cloudflare.com'))
        + f'  - DOMAIN-SUFFIX,smoot.apple.com,{ai}\n')


def overseas_dns_rules(overseas):
    return ''.join(f'  - IP-CIDR,{ip}/32,{overseas},no-resolve\n' for ip in OVERSEAS_DNS)


def daily_sections(ai, sensitive, overseas, apple, *, x_proxy=None, compact=False):
    def rules(kind, names, policy):
        return ''.join(f'  - {kind},{name},{policy}\n' for name in names)

    ai_rules = (
        apple_ai_rules(ai)
        + rules('DOMAIN', ('login.live.com', 'login.microsoftonline.com', 'login.microsoft.com',
                          'login.windows.net', 'odc.officeapps.live.com', 'graph.microsoft.com',
                          'substrate.office.com', 'privacy.microsoft.com',
                          'cdn.odc.officeapps.live.com', 'logincdn.msauth.net'), ai)
        + rules('DOMAIN-SUFFIX', ('copilot.microsoft.com', 'copilot.cloud.microsoft', 'copilot.com'), ai)
        + ('' if compact else rules('DOMAIN-SUFFIX', X_SUFFIXES, x_proxy or ai))
        + rules('DOMAIN', ('aida.googleapis.com', 'aisandbox-pa.googleapis.com'), ai)
        + rules('DOMAIN-SUFFIX', ('chatgpt.livekit.cloud',), ai))
    relay_policy = ai if compact else overseas
    relay = (rules('DOMAIN', ('mask-api.fe.apple-dns.net', 'mask-api.icloud.com',
                             'mask-t.apple-dns.net', 'mask.apple-dns.net'), relay_policy)
             + rules('DOMAIN-SUFFIX', ('mask-h2.icloud.com', 'mask.icloud.com'), relay_policy))
    return dict(
        CAPTIVE_RULE='' if compact else rules('DOMAIN', ('captive.apple.com',), 'DIRECT'),
        OVERSEAS_DNS_RULES=overseas_dns_rules(overseas),
        DOWNLOAD_POLICY=overseas, ADDITIONAL_AI_RULES=ai_rules,
        APPLE_TIME_RULE=rules('DOMAIN-SUFFIX', ('time.apple.com',), apple),
        SIRI_RULE=rules('DOMAIN', ('guzzoni.apple.com',), sensitive),
        RELAY_RULES=relay, RELAY_POLICY=relay_policy,
        APPLE_RULES=rules('DOMAIN-SUFFIX', ('apple.com', 'icloud.com', 'icloud-content.com',
                                         'mzstatic.com', 'apple-dns.net', 'aaplimg.com',
                                         'cdn-apple.com', 'itunes.com'), apple),
        FINAL_POLICY=overseas)
