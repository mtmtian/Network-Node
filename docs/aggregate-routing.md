# 双客户端汇总与白名单分流

`aggregate.py` 从明确列出的本地源 profile 生成客户端配置，默认同时输出 Stash 和 Mihomo（Clash Verge Rev）。共用节点来源与分流意图，各自输出原生字段。生成不部署服务器、不切换客户端；发布是显式操作。

## 精简策略（两端主配置）

选用 `"mihomo_main_policy": "compact"` 时，Stash 和 Mihomo 都按下表显示。使用[单源计划](../config/compact-jp.json.example)或[三源计划](../config/compact-routing.json.example)，把各个 `profile` 和共享凭据身份替换成本机已有的名称。新建独立的汇总 profile，保存为 `profiles/<汇总名>/aggregate.json`。只接受示例中的字段，不混用旧分组或单服务器输出开关。

| 顺序 | 可见组 | 默认和可选项 |
|---|---|---|
| 1 | 🤖 AI 与账号 | 默认「🤖 AI 与账号·同机容灾」，其后依次可手选 jp/Reality、jp/HY2、jp/AnyTLS |
| 2 | 🌐 普通海外 | 隐藏主备，或手动选择 |
| 3 | 📈 交易 | 隐藏主备，或手动选择。省略 `trading_proxy` 时没有此组，交易域名优先走普通海外 |
| 4 | 🇨🇳 国内直连 | DIRECT，或普通海外 |
| 5 | 🛑 广告拦截 | REJECT，或 DIRECT |
| 6 | 🔧 手动选择 | 全部节点，包括未校验的协议。所有切到手动的组共享这次选择 |

**AI 与账号。** `sensitive` 只填一个已校验的 Reality 主节点，例如 `["jp/Reality"]`。隐藏的同机容灾组按 Reality → HY2 顺序探测，Reality 恢复后优先切回。只有目标客户端能校验证书的同机 HY2 才会加入。未校验的 HY2 仅供手选。当前 AnyTLS 服务端重启时会重新生成证书，客户端没有固定指纹，AnyTLS 始终仅供手选。所有选项都来自同一个别名，全部失效时不会借用其他服务器或直连。手选单个协议会停止自动切换，更新订阅后请确认客户端选择了「🤖 AI 与账号·同机容灾」。

**启用前核对出口。** Reality 的 Xray 出站固定走 IPv4，HY2 和 AnyTLS 未强制 IPv4。同机的不同协议可能使用不同公网地址。首次启用或换机时，逐个手选协议，分别核对 IPv4 和 IPv6 出口，尤其要检查双栈服务器。若账号需要固定出口且结果不一致，请固定选择已核实的 Reality。

`overseas_fallback` 按列出的顺序做健康检查和故障切换，首选恢复后优先使用它。允许显式列入 AI 服务器上的节点，仍检查不同用途的别名是否共用地址或 Reality 公钥。交易服务器不能列入。缺少指定节点会停止生成，未通过目标客户端证书校验的节点只供手动选择，主备全被排除时停止生成。三源示例中，已校验的日本节点排在 lax/Reality 前，交易自动出口只用香港的 Reality 和已校验的同机 HY2。换主备只需调整清单和相应的源。

局域网和基础设施规则之后，交易域名优先。AI、Meta、TikTok、LINE、广告平台与归因服务、Siri、Apple AI 及 iCloud 专用代理都走 AI 与账号，明确的账号域名用 Cloudflare 解析。广告拦截后，Apple 基础服务、Spotify 和国内域名走国内直连，使用国内解析器。X、YouTube、Telegram、Threads 等走普通海外，普通海外使用 Google 解析。海外域名规则先于国内 IP，最后 MATCH 走普通海外。动态规则依赖客户端加载的清单和地理数据。Mihomo 保留 Lightpanda 置顶保护和交易客户端无主机名兜底，Stash 仍靠交易域名分流。

### 单源汇总沿用源订阅链接

例如源名为 `primary`，汇总名为 `jp-compact`。本地继续分别持有 `primary.yaml` 和 `jp-compact.yaml`，保留原归属。先生成、检查，并确认客户端配置符合预期。仅在确认要更新原订阅时运行发布命令。

```bash
python3 aggregate.py render --profile jp-compact
python3 aggregate.py check --profile jp-compact
python3 subscription.py publish --profile jp-compact --subscription-name primary
python3 subscription.py verify --profile jp-compact --subscription-name primary
```

`--subscription-name` 只允许单源 compact 主配置的 publish 和 verify 使用，必须恰好等于唯一源 profile 名。发布前仍按汇总名校验归属、源和成品。省略参数会使用汇总名作为新订阅名。原令牌和链接不变，勿再用单机发布命令覆盖该订阅。若需恢复原单机策略，先核对并重新生成单机成品，再用原单机 profile 发布并验证。仅回退代码不会恢复远端 KV。

## 默认严格策略的分流约定

以下约定适用于默认的 `mihomo_main_policy: strict`、未启用 `unmatched_overseas` 的 Stash 及单服务器文件。Stash 主配置开启普通海外兜底后的差异见[未匹配流量](#未匹配流量)。不要把默认严格策略覆盖到已启用 daily 的线上主订阅。

| 顺序 | 流量 | 默认出口 |
|---|---|---|
| 1 | 本机、局域网、私有地址 | DIRECT |
| 2 | IBKR、TradingView 域名（`core/trading-services.json`） | 📈 交易；未配置交易服务器时为普通海外 |
| 3 | AI、Meta 商业相关及共享域名、TikTok Shop/广告、认证与上传依赖、Mac 上的 Antigravity 应用 | 敏感服务主备 |
| 4 | 明确的广告拦截规则 | REJECT |
| 5 | 国内域名白名单 `cn`、`apple-cn` | DIRECT |
| 6 | 普通海外服务清单 | 自动测速 |
| 7 | 所有未匹配的 TCP / UDP | 敏感服务主备 |

准确优先级以生成的 rules 为准：已有业务保护规则保留在广告拦截前。白名单来自 MetaCubeX 的国内域名集合；这是可更新的域名清单，不是“任何 .cn 域名”或“任何大陆 IP”。不再用 `.cn` 后缀、`cn-ip`、`GEOIP,CN` 自动放行。Spotify 和全球 Apple/iCloud 服务没有额外直连豁免，Apple 国内白名单仍可直连。

敏感服务按照 `sensitive` 数组顺序选择，例如 cstone/Reality → backup/Reality，不自动扩展到其他节点或 DIRECT。数组只接受 `服务器别名/Reality`。主备切换会改变出口 IP。未匹配流量直接 `MATCH,🛡 敏感服务`，不跟随普通业务组的手动选择。AI 策略组只允许指定敏感主备，不能切到全节点手动组。

普通海外使用 53 个上游服务规则集与 7 项本地补充（70 条），覆盖影音、游戏、新闻、学习、开发下载和通讯，包括 YouTube、Netflix、Telegram、Spotify、Twitch、Reddit、Wikipedia、Threads 等。用户指定的 IBKR、TradingView 另放 `core/trading-services.json`（2 项、18 条），不属于普通清单，见下文。完整来源及取舍见 [普通服务清单来源与边界](ordinary-services-sources.md)。`🌐 普通海外` 默认选择 `⚡ 自动测速`，也可手动改为敏感主备或指定节点。测速组每 300 秒检查节点，不包含 DIRECT；Mihomo 设置 50 ms 切换容差。主配置的测速池排除：`sensitive` 列出的服务器（该服务器的全部协议）、交易服务器、社媒服务器、`manual_only_sources`，以及未校验服务器身份的节点。是否已校验按节点解析后的字段、按目标客户端分别判断，并且默认不通过（fail closed）。判断先看协议，再看该协议实际使用的认证：VLESS 需要 `tls` 恰为 true；带 `reality-opts` 块时只由非空 `public-key` 证明（块里没有公钥或公钥为空，什么也证明不了），不带块时需要 `skip-cert-verify` 缺省或恰为 false（由 CA 校验），或带证书指纹；HY2 与 AnyTLS 始终是 TLS，在 `skip-cert-verify` 缺省或恰为 false，或带证书指纹时已校验，它们带的 `reality-opts` 块（例如从 Reality 节点改造后残留的）被忽略；其他类型一律未校验，不论带什么字段。`skip-cert-verify` 为 true 或任何其他取值（null、0、字符串 "true"、"false"、"True"）都按跳过校验处理，VLESS 的 `tls` 为 false、缺失或字符串同样不算，即使它还留着 Reality 公钥。证书指纹只认目标客户端自己读取的键，且必须非空：Mihomo 读 `fingerprint`，Stash 读 `server-cert-fingerprint`，写在另一端的键里不算；`client-fingerprint` 只决定 uTLS 伪装，永远不算指纹。从生成器文本只解码 `type`、`server`、`tls`、`skip-cert-verify`、两种指纹和 `reality-opts.public-key`，其余行只检查缩进格式，原样输出（密码里合法的 YAML 转义如 `\x41` 不受影响）；被读取的字段若写法有歧义（带注释、单引号、YAML 才有的转义、`null`、数字等），该节点视为未校验，`server` 或 `type` 读不出则按无法识别处理；节点块里重复的键（包括第二个 `name`，以及 `reality-opts` 下重复的 `public-key`）同样无法识别。无法识别的节点格式会让生成失败，不写任何文件。池为空时生成失败，不回退到全部节点。单服务器文件保留本服务器的节点，同样排除未校验节点。

排除整台服务器依赖节点名为「服务器别名/协议」（如 `cstone/Reality`），由汇总器按 `sources` 里的别名生成。每个别名按一种用途（敏感、交易、独立社媒、仅手动或普通）隔离。社媒显式借用敏感别名时，仍按敏感服务器检查：用途不同的两个别名若共用同一服务器地址或 Reality 公钥，生成失败并指出两个别名和用途；用途相同的两个普通别名可以共用同一台服务器。比较前先规整写法：主机名转小写并去掉一个末尾的根点（`Edge.Example.com.` 与 `edge.example.com` 是同一台）；IP 字面量（IPv4，或带或不带方括号的 IPv6）按标准压缩写法比较（`2001:DB8:0:0::1`、`[2001:db8::1]` 与 `2001:db8::1` 是同一台）；IPv4-mapped IPv6（`::ffff:203.0.113.20`、`::ffff:cb00:7114`、`0:0:0:0:0:ffff:203.0.113.20`，带不带方括号、大小写不限）按它携带的 IPv4 比较，与 `203.0.113.20` 是同一台；以下几种与该 IPv4 不是同一台：IPv4-compatible（`::203.0.113.20`）、NAT64（`64:ff9b::203.0.113.20`），以及带前导零的 IPv4 文本（`203.0.113.020`，Python 不认它是 IP，按主机名处理）；Reality 公钥按原文比较。边界：不做任何解析也不查询 DNS，主机名与它解析出的 IP、两个不同主机名指向同一台机器，都不会被当作同一台服务器，这类共用要在计划里自己避免。生成器节点里的 `server` 必须是不带括号的普通写法，带方括号的 IPv6 在 YAML 里是流序列，读不出，生成会失败。每个源 profile 自己的 `STATIC_IP`、`REALITY_PUBLIC` 也算进该别名的身份。这两个值只算当前这份配置里至少有一个节点的别名：不向该配置输出节点的源（例如计划用 `mac` 凭据身份，而该源的 `DEVICES` 只有 `iphone`）不占有任何服务器，不会造成冲突。这些值只用于比较，错误信息只写别名和用途，不输出地址或公钥。测速衡量探测延迟，不代表带宽、流媒体解锁或业务可用性。未识别的 TWS 地址仍走敏感兜底。

普通规则集在 `core/ordinary-rulesets.json` 按类别维护，少量补充在 `core/ordinary-services.json`；八层路由顺序由 `core/aggregate-rules.yaml.tmpl` 明确声明（交易域名在第 2 层之后单列一块），不引入全 Google、共享 CDN 或“非大陆即测速”的规则。已知敏感规则优先，国内白名单与广告规则也先于普通清单。新增静态域名若与 AI、Meta 或业务保护域名重叠，或试图放行共享云根域，生成会失败并保留旧成品；动态敏感规则集发生重叠时由顺序保证敏感优先。未知依赖留在敏感兜底，因此清单并不承诺完整覆盖每款应用。域名规则不能区分同域名中的业务用途，例如 Telegram AI 机器人也会跟随 Telegram 出口。

普通服务直接引用 MetaCubeX 固定提交的 MRS 子清单，业务重叠由更早的敏感规则覆盖，不自动跟随远端增加普通服务。Threads 已按用户选择纳入普通组，不因属于 Meta 而统一归入敏感；无法按路径拆分的 Facebook/Instagram 商业与普通请求继续使用敏感出口。Telegram 网段来源为 https://core.telegram.org/resources/cidr.txt （核对日期 2026-09-25）；TradingView widget 域名参考 https://en.tradingview.com/widget-docs/tutorials/web-components/configuring/ ；IBKR 域名参考其知识库「IBKR 连接主机」表（KB 2816，2026-12-15 核对）。域名参考数据：https://github.com/MetaCubeX/meta-rules-dat/tree/meta/geo/geosite 。

Stash 的 `PROTOCOL,STUN` 无法直接迁移到 Mihomo。本方案不靠 STUN 协议或常见端口补丁实现隐私兜底：两个客户端都将未命中白名单的未知 TCP/UDP 送往敏感主备。明确命中国内域名白名单的 UDP 仍直连；命中普通服务清单的 UDP 使用普通海外组，这是恢复测速后明确允许的例外。Mihomo 的 TUN 排除本机、RFC1918、链路本地和 CGNAT 地址，保护局域网与 Tailscale 等私网路由。DNS 劫持仅处理进入 TUN 的 DNS，不代表应用自带加密 DNS 也会被接管。

IPv6 沿用当前配置的关闭状态；不能据此宣称操作系统所有 IPv6 出口均已封堵。完整隐私验收还需实际客户端接管、IPv6、WebRTC 与应用自带 DNS 测试。

Agent 的模型 API 请求与访问资料网站的请求分别匹配规则。普通网站出口变化不会自动改变模型 API 出口；但网站会看到它收到的连接出口，Agent 也可能从定位、验证码或工具返回内容中得知变化。X 当前不在普通清单中，继续走敏感兜底。已保留 Antigravity 的进程优先规则；无法据此保证独立浏览器、子工具或远程抓取服务也走同一出口。

## 一份方案、两份客户端文件

计划保存在 `profiles/<汇总 profile>/aggregate.json`。可用模板见 [`config/aggregate.json.example`](../config/aggregate.json.example)，其中的 `profile` 须换成本机已有的源 profile。带敏感备用服务器的最小写法：

```json
{
  "sources": [
    {"profile": "primary", "name": "cstone"},
    {"profile": "secondary", "name": "backup"},
    {"profile": "fast", "name": "lax"}
  ],
  "sensitive": ["cstone/Reality", "backup/Reality"],
  "credential_identity": "mac"
}
```

`sensitive` 列出的服务器不进入「⚡ 自动测速」，所以计划至少要有一台不在其中的普通服务器（上例的 `lax`），否则测速池为空、生成会失败。每台服务器各用自己的地址和 Reality 公钥。

`credential_identity` 只指定复用源 profile 中哪套已存在的凭据。它不是新的设备输出维度，不创建用户、不改服务器、不删除其他身份。选择 `mac` 后，同一 Stash 文件可供 Mac/iPhone 使用，两者共享该身份，不能再单独撤销。文件与头部不标记设备。Mac 进程规则保留在共享文件中；iOS 不执行进程规则，依靠域名分流。

```bash
python3 aggregate.py render --profile routing
python3 aggregate.py check --profile routing
# 仅重建某一端，另一端不受影响
python3 aggregate.py render --profile routing --client mihomo
```

输出（权限 600，目录 700）：

```text
clash-configs/stash/routing.yaml
clash-configs/mihomo/routing.yaml
```

单服务器 `node.py render --profile <profile>` 也默认输出 `stash/<prefix>.yaml` 和 `mihomo/<prefix>.yaml`，两者复用 `CLIENT_IDENTITY`（未指定时优先 mac）。服务器账号清单保留，不再按设备输出。

两个客户端完整生成后才开始写出；每个客户端分别维护归属清单。生成时持有所有源 profile 的操作锁，源设置或凭据在此期间变化则停止。生成失败保留旧输出；磁盘故障时逐文件原子替换不构成跨文件事务，应修复后重新 render/check。

## 旧计划迁移

只接受含 `sources`、`sensitive`、`credential_identity` 的计划。旧计划会停止生成并保留已有成品。修改前先备份汇总 profile，再按下表处理：

| 旧写法 | 迁移 |
|---|---|
| `devices` + `client` | 删除这两项，加入 `credential_identity`，填一个已有身份，如 `mac`。敏感服务器的 `DEVICES` 必须包含它；其他源缺少它时不会输出节点 |
| `snapshot: "nodes.json"` | 删除 `snapshot`，用本机已有的源 profile 写 `sources`，再加入 `credential_identity`。缺少源 profile 时先从备份恢复，不能再从客户端 YAML 导入 |
| 任何 `别名/CDN` 出口 | 改为 `别名/Reality`。先确认客户端网络能直连该服务器 |
| 源 profile 启用了 CDN 或 WARP | 先[核对旧服务](vps-migration.md#check-retired-services-before-deploying)，再把旧开关改为 `false` |

其他选项保持不变。改完后运行：

```bash
python3 aggregate.py render --profile routing
python3 aggregate.py check --profile routing
```

首次成功生成会改用 `routing.yaml`，并删除归属清单中已登记且未手工修改的旧 `routing-mac.yaml` / `routing-iphone.yaml`；未登记或改过的文件会保留。iCloud 副本、云端订阅和 `nodes.json` 不会自动清理。各设备确认改用新文件后，再人工处理旧副本。

## Mihomo 主订阅的现役日常策略

新增的 `balanced` 策略组合手动敏感出口、普通海外兜底、Google + Cloudflare 解析、Apple 功能分流及可选 OMB agy 固定出口，见 [OMB agy 与 balanced 主订阅](omb-agy-routing.md)。下面的表格描述兼容保留的旧 daily 策略。

共享计划可添加 `"mihomo_main_policy": "daily"`。原有的 `strict`（默认）、`daily` 和 `balanced` 仅作用于 **Mihomo 主配置**，Stash、单服务器输出及单节点生成器保持各自原策略。另有双端共用的 `compact`，见上文。拼写错误停止生成。

| 项目 | daily 主配置 |
|---|---|
| 敏感出口 | 仍只允许计划中的指定节点；使用 select 手动选择，不自动 fallback |
| AI 优先规则 | 增补 Apple AI relay、Microsoft/Copilot 认证、X、Google AI 端点及 ChatGPT 实时连接依赖 |
| Apple | AI/Siri 特例优先；基础服务组默认 DIRECT，可选普通海外或敏感服务；Private Relay 走普通海外 |
| 国内与兜底 | 普通海外明确规则及 `geolocation-!cn` 之后，`cn-ip` / `GEOIP,CN` 走国内组，最后 MATCH 普通海外 |
| DNS | AI 用 Cloudflare，敏感业务用 Quad9 与 DNS.SB 并行（任一家不可达时不拖慢解析），普通海外用 Google，Apple 基础服务/国内用国内解析器；按规则派生精确域名策略 |
| 规则下载 | 所有 rule-provider 与 raw.githubusercontent.com 使用普通海外 |
| Lightpanda | 10 条进程限定的私网拒绝规则仍置顶 |

daily 保留原有规则的相对顺序。共用规则在 `core/client_aggregate.py` 和 `core/aggregate-rules.yaml.tmpl`，daily 专属部分在 `core/aggregate_daily.py`。更改清单时，生产基线哈希测试会提示评估路由差异，不应直接更新期望值来消除失败。

本机 routing 计划已迁移到共享 mac 凭据身份、开启 standalone 和 daily；源服务器配置、账号清单不变。此次仅 render Mihomo。已有 Stash 成品与 iCloud 文件未改写；未来显式 render Stash 会按共享计划生成共享文件名，不再生成两份设备文件，执行前应核对设备使用情况。

## IBKR 与 TradingView 专用出口

目标：交易线路「📈 交易」只承载 IBKR 与 TradingView 两个客户端的流量；这两个客户端的流量不被国内、地区或敏感规则抢走；无关流量不上交易服务器。

在汇总计划的 `sources` 加入独立服务器，再设置可选的 `"trading_proxy": "tradesrv/Reality"`。主配置会出现「📈 交易」策略组，只有两个选项：

- 「📈 交易·主备」（默认）使用 fallback，固定为同一服务器上的 Reality → 已校验 HY2，所以 `trading_proxy` 必须写成 `<别名>/Reality`，写其他协议会停止生成。Reality 以公钥认证，HY2 带证书指纹或由 CA 校验（`skip-cert-verify: false`）才算已校验，未校验的 HY2 不加入。AnyTLS 永远不进入自动组。Reality 节点缺失或未校验时停止生成。
- 「🔧 手动选择」列出主配置全部节点，用于交易服务器故障时临时换到其他地区。切换这里的节点会同时影响所有当前选用「🔧 手动选择」的组。

**域名规则（两端）。** 域名清单在 `core/trading-services.json`（IBKR 含 `ibllc.com`、`ibllc.com.cn` 交易网关及各地区站点，TradingView 含 `tradingview-widget.com`），与 `core/ordinary-services.json` 使用同一格式、同一套校验（格式、共享云根域、与 AI/敏感域名重叠、重复），两份清单不得共有任何域名。它们渲染为单独一块，位置在第 2 层（DNS 基础设施与规则下载）之后、第 3 层敏感服务之前，因此排在 `RULE-SET,cn`、地区规则、`GEOSITE`、关键词、端口和 ASN 规则之前，不会被国内规则集抢走（例如 `interactivebrokers.hk` 同时出现在国内域名集合里）。这一块始终生成：配置了 `trading_proxy` 时指向「📈 交易」，否则指向「🌐 普通海外」，单服务器文件也一样。域名按后缀匹配整段，`evilibllc.com`、`ibllc.com.evil.cn` 这类相似域名不会命中。

**进程兜底（仅 Mihomo）。** macOS 的 Mihomo 主配置在全部域名规则和普通清单之后、国内 IP 与 MATCH 之前加一条规则，只处理没有主机名的连接（例如客户端直接连 IP 的行情或网关连接）：`AND,((PROCESS-PATH-REGEX,<路径>),(NOT,((DOMAIN-REGEX,.)))),📈 交易`。路径正则用 `^…$` 锚定，只允许 `/Applications` 或其前加一级 `/Users/<用户>` 下的这五个可执行文件：`TradingView.app` 主程序及 `TradingView Helper`，`IBKR Desktop` 的 `JavaApplicationStub`、自带 JRE 的 `bin/java` 和 Qt 的 `QtWebEngineProcess`。其他程序（包括同一 JRE 的 `jrunscript`、`.install4j` 里的 Updater/Restarter、`TradingView Helper (GPU)` 等变体）不命中。正则不含逗号，只有成对括号，因为 Mihomo 的逻辑规则解析会统计载荷里的每个括号。有主机名的连接，例如客户端里的 YouTube、Google 登录、广告和统计请求，不满足 NOT 条件，仍按各自的域名规则走。iOS 客户端忽略进程规则，单服务器文件不生成这条规则。

**Stash 的边界。** Stash 不生成任何指向「📈 交易」的进程规则：Stash 文档没有说明 `PROCESS-NAME` 能否放进 `AND`，也没有说明 `DOMAIN-REGEX` 如何处理空主机名，且没有路径正则；本地无法运行 Stash 验证，所以 Stash 只依靠上面的域名规则。直连 IP 的交易客户端连接在 Stash 上会按普通规则走。

使用 `trading_proxy` 的服务器别名必须独立于敏感服务和 Google AI，也不能与社媒服务器相同。独立指服务器本身：两个别名即使分属不同 profile，只要共用同一服务器地址或 Reality 公钥，生成就会失败。

交易服务器不进入「⚡ 自动测速」和 Google AI 选项。通过「🔧 手动选择」仍可明确选择它。未配置 `trading_proxy` 时，IBKR 和 TradingView 继续走普通海外。

## 社媒出口

已配置 `trading_proxy` 的主配置可额外设置 `"social_services": ["youtube", "telegram", "threads", "x"]` 和 `"social_proxy": "socialsrv/HY2"`。`social_proxy` 必须引用 `sources` 中已校验的 `<别名>/Reality` 或 `<别名>/HY2` 节点。交易、仅手动及显式指定的 Google AI 出口不能与社媒共用服务器。启用社媒却未指定 `social_proxy`、使用 AnyTLS、沿用旧 `social_protocol` 均会停止生成。

独立社媒服务器退出时，可以让 `social_proxy` 明确引用 `sensitive` 中同一别名的已校验节点。若原服务器不再使用，同时从 `sources` 移除旧条目，保留 `sensitive`、`social_services` 和交易设置。社媒仍用自己的测速组，只测试借用服务器上的已校验 Reality 和 HY2，不改变敏感组、AI 组、普通测速池和该敏感服务器的单机输出。另设别名指向同一地址或公钥不能代替显式借用。两组会共享带宽和故障风险。恢复独立社媒时，只需加入新源、改回 `social_proxy` 并重新生成。

两端会为所列服务生成唯一的社媒入口「💬 社媒」，选项为「💬 社媒·自动测速」（默认，在社媒服务器已校验的 Reality、HY2 之间 url-test）和「🔧 手动选择」（与交易等组共享全部节点）。YouTube Music 使用现有 YouTube 专用域名，Telegram 复用已有域名和公网网段，Threads 复用固定版本的专用规则集。

只有「📈 交易·主备」和「💬 社媒·自动测速」带有 `hidden: true`。它们仍是各自父组的首选项。[Stash](https://stash.wiki/proxy-protocols/proxy-groups#隐藏策略组) 会在外层列表隐藏这两个组，[Mihomo](https://wiki.metacubex.one/en/config/proxy-groups/) 通过 API 返回隐藏标记，显示效果取决于前端支持。

Threads 可单独选入本组。共享 Meta 资源、其他 AI、通用登录依赖、规则下载和未匹配流量继续遵守原规则。可另外启用 `x`。X 与站内 Grok 共用 `x.com`，启用 `x` 时两者的请求都会跟随该域名。`grok` 不再是社媒选项：`social_services` 里出现它会报错并提示迁移（删除即可）。Grok 专用域名 `grok.com`、`api.x.ai` 及其他 `x.ai` 子域、Grokipedia 无论怎样配置都走「🤖 AI / Meta 服务」，x.com 上的 Grok 跟随 X。

## 2026-12-15 覆盖补充

- AI：`core/sensitive-services.json` 的 `additional_ai` 增加后缀 `sora.com`、`poe.com`、`labs.google`、`jules.google.com`、`character.ai`、`suno.com`、`ideogram.ai`、`openai.azure.com`，以及精确主机 `pplx-res.cloudinary.com`、`openaiapi-site.azureedge.net`、`api.together.xyz`。两端都送往「🤖 AI / Meta 服务」（经「🛡 敏感服务」）。没有加入整个 `google.com`、`googleapis.com`、`ggpht.com`、`github.com` 等共享根域，所以 `cloudinary.com`、`together.xyz`、`azureedge.net` 的其他主机不受影响。
- 社媒：`core/ordinary-services.json` 的 YouTube 增加 `yt3.ggpht.com`、`youtubekids.com`、`yt.be`，Telegram 增加 `tx.me`、`telegram.space`。启用对应社媒服务时跟随「💬 社媒」，否则走普通海外；`ggpht.com` 的其他主机不变。
- 保持不变：Google AI 跟随敏感服务（无「✨ Google AI」组）、Grok/`x.ai` 走 AI、X 域名上的 Grok 跟随 X、`unmatched_overseas: true` 时 MATCH 为「🌐 普通海外」，国内、Apple 与广告拦截规则及策略组不变。

## 按主配置节点生成单服务器文件

共享计划设置 `"standalone": true` 后，默认 render 同时生成主配置与符合条件的服务器独立文件，每份都有 Stash / Mihomo 两种格式。文件名的 routing 表示来自主配置，后缀是服务器名。交易、独立社媒和 `manual_only_sources` 服务器只出现在主配置里。

按模板的 `cstone`、`lax` 两台服务器，敏感组只有 `cstone/Reality`，没有备用出口。两种客户端都会生成 `routing.yaml`、`routing-cstone.yaml` 和 `routing-lax.yaml`。

单服务器文件直接复用主配置当次生成的节点与凭据，不再从旧部署目录另取一份节点。默认与严格主配置共用 DNS、规则和规则集；启用 daily 时，仅主配置使用日常策略，单服务器仍保持严格策略。每个节点必须采用合法的 `server/protocol` 名称；会检查每台服务器可用的 Reality 敏感出口，无可用出口则停止生成。单机文件的 AI 流量使用该服务器的 Reality。这只是单机使用方式，不代表该出口具有住宅属性或已通过 AI 账号风控。单机文件无法提供跨服务器主备；主配置仍是日常推荐。

```bash
python3 aggregate.py render --profile routing
python3 aggregate.py check --profile routing
# 将主配置与两份单服务器 Stash 文件一起发布到 iCloud
python3 aggregate.py publish --profile routing --client stash
# 每个 HTTPS 发布显式指定需要的服务器
python3 subscription.py publish --profile routing --server cstone
python3 subscription.py publish --profile routing --server lax
```

历史部署目录不是当前汇总节点的清单。以主配置中的服务器别名为准，使用带主配置前缀的单机文件，避免误选历史部署生成的同名文件。退役节点或旧分设备输出不自动删除，清理前核对使用者及归属。

源 profile 是节点参数的唯一来源，变化后应先更新源 profile，再 render/publish。

## 客户端适配

- HY2：Stash `auth` / `server-cert-fingerprint` / `up-speed,down-speed`；Mihomo `password` / `fingerprint` / `up,down`。
- DNS：Stash `follow-rule`，Mihomo `respect-rules`；节点 bootstrap 单独解析。
- 测速：Stash 使用节点 benchmark 参数；Mihomo 使用策略组测速 URL。主备只做健康检查，不改变指定顺序。
- 应用规则：Stash 的包路径前缀与 Mihomo 的 `PROCESS-PATH-REGEX` 分别生成。
- TUN：Mihomo 显式配置 TUN、DNS 劫持、私网排除；Stash 由应用管理增强模式。
- DNS：敏感域名使用敏感组解析器；国内白名单使用国内解析器；其余解析器默认也通过敏感主备。已知解析器端点和节点 bootstrap 是必要的解析基础设施，不能与业务白名单完全等同。

Clash Verge 的应用设置可能覆盖订阅里的 TUN/DNS/端口设置。成功导入不代表已经启用 TUN，也不证明最终规则未被全局/订阅扩展改写。检查客户端最终运行配置和连接日志，不能只检查源 YAML。

## 发布与导入

### Stash：iCloud

```bash
python3 aggregate.py publish --profile routing --client stash
# 可显式指定已存在的分发目录
python3 aggregate.py publish --profile routing --client stash --icloud-dir /path/to/Stash/Documents
```

默认发布到 macOS Stash iCloud 容器的 `Documents`，共享计划下文件名为 `routing.yaml`。发布前检查源配置是否过期；拒绝覆盖归属不明的同名文件和符号链接。其他订阅、旧分端文件保持原样。命令不主动调用 Stash 切换或重载接口，但客户端可能自行监测、同步或重载文件，因此 iCloud publish 不能视为完全没有运行影响。本地写入成功与 iPhone 已收到同步是不同验证阶段。

### Clash Verge：私有 HTTPS

采用 Cloudflare Workers Free + 私有 KV + `workers.dev`，无需购买或续费个人域名。账户应维持 Workers Free；部署不要求付费套餐或 R2。端点只读取本地验证后的 Mihomo 成品，不上传 profiles 或服务器管理文件。部署与维护见 [订阅服务](../cloud/subscription/README.md)。

```bash
python3 aggregate.py render --profile routing
python3 aggregate.py publish --profile routing --client mihomo
python3 subscription.py verify --profile routing
python3 subscription.py copy-link --profile routing
# 或调用 Verge URL scheme，并在客户端检查结果
python3 subscription.py import --profile routing
```

随机订阅令牌保存在 macOS 钥匙串；Worker 仅保存 SHA256 校验值。无令牌、错误令牌与未知路径返回 404，不提供公开目录。响应禁止缓存，关闭 Worker 请求日志和跟踪，避免完整 URL 被应用日志记录。完整 URL 等同订阅密码；复制后只粘贴到可信客户端。客户端本身需要保存 URL，因此客户端数据仍应视为私密。

发布先校验源与成品一致，写 KV 后读回，再从 HTTPS 端点逐字节核对并测试未授权访问。KV 有跨区域传播延迟，若端点仍是旧版本，稍后运行 verify，不重复写入。写入后的验证失败不意味着自动回滚。订阅默认建议每 24 小时更新，最终周期由客户端决定。

`workers.dev` 不依赖个人域名续费，但中国大陆首次下载的可达性取决于网络；当前代理下成功下载不代表关代理后也可用。可随时从本地 `clash-configs/mihomo/routing.yaml` 首次导入，再设置订阅。导入和订阅下载不代表 TUN 已启用或客户端扩展未改写规则。

官方依据：
- https://www.clashverge.dev/guide/url_schemes.html
- https://developers.cloudflare.com/workers/platform/pricing/
- https://developers.cloudflare.com/kv/platform/pricing/
- https://developers.cloudflare.com/kv/concepts/how-kv-works/

## 验证

```bash
python3 -m pip install -r requirements-test.txt
python3 -m unittest discover -s tests -p 'test_*.py'
```

真实内核校验与隔离路由测试：设置 `MIHOMO_BIN` 为 Mihomo 可执行文件、`MIHOMO_DATA_DIR` 为已有公开地理数据库所在目录，再执行：

```bash
python3 -m unittest discover -s tests -p 'test_aggregate*.py'
```

`test_aggregate_runtime.py` 使用真实 Mihomo、回环 HTTP 出口和确定性规则集夹具，验证敏感域名优先于国内与普通清单、国内/局域网直连、清单内服务使用测速出口、未知域名与非白名单 `.cn` 使用敏感兜底。夹具让测速组选中 BACKUP、敏感主备仍选 PRIMARY，以实际响应区分两种出口；同时覆盖 Google 共享域及伪装成 YouTube 的域名。域名直连使用受控 NXDOMAIN 和内核日志验证路由选择，不外连真实站点。测试还将兜底故意改为 DIRECT，确认能识别错误。设置 `ORDINARY_RULESET_DIR` 指向固定提交的完整 MRS 文件目录（以服务名命名）时，测试用真实上游数据并从控制接口核对全部规则集已加载；未设置时使用最小离线规则集夹具。另以真实 HTTP 404 验证普通规则无缓存时回到敏感兜底。它不启用 TUN，不改系统代理，不证明真实节点连通性、UDP 转发或 Stash/iPhone 的实际运行状态。

交易和社媒的自动组只使用各自服务器上已校验的 Reality、HY2：交易固定为 Reality → HY2（`trading_proxy` 必须是 Reality），社媒从 `social_proxy` 指定的 Reality 或 HY2 开始，另一种协议在后。两台服务器不同，不能共用。设置 `trading_manual_alternatives: true` 后，这些服务器的 AnyTLS 也会出现在手动选择中（仅手动）。

`test_aggregate_dedicated.py` 用只含占位名的合成服务器，对两个客户端检查：交易域名先于所有宽规则（局域网和私有地址的 DIRECT 规则除外；用一个小型首条命中求值器，配合假的国内规则集，核对 `www.interactivebrokers.hk`、`mcgw1.ibllc.com.cn` 等命中「📈 交易」，`evilibllc.com`、`ibllc.com.evil.cn` 等不命中）；进程规则恰好一条、正则只命中五个可执行文件；测速池成员精确且不含敏感、交易、社媒、手动专用或未校验节点；与交易共用服务器的社媒与 `social_protocol` 被拒绝且不写文件；新增 AI 与社媒主机路由到预期的组；Google AI 跟随模式在 Stash 与 Mihomo 三种主策略下，`geminiweb-pa`、`alkalimakersuite-pa`、`waa-pa`、`people-pa` 的 `clients6.google.com` 主机首条命中 AI 组并带 AI 解析策略；`unmatched_overseas` 在三种主策略下的缺省、true、false 行为，以及写了却不是布尔值（null、字符串、数字、列表、对象）时停止生成；三种 Mihomo 主策略都带 agy 与 Antigravity 的进程规则并指向 AI 组，Stash 没有。`test_aggregate_equivalence.py` 用表格枚举节点校验、服务器地址写法、源身份和重复键的等价类，每行期望值按本文规则手写，不调用被测代码计算。`test_aggregate_isolation.py` 覆盖按目标客户端读取的指纹键、有歧义或无法识别的字段、凭据转义的原样输出，以及用途不同的服务器共用地址或 Reality 公钥时停止生成。真实 Mihomo（`MIHOMO_BIN`）另做 `-t` 配置检查。

## Google AI 跟随敏感组

设置 `"google_ai_follow_sensitive": true`（不能同时设置 `google_ai_select`、`stash_google_ai_proxy`、`mihomo_google_ai_exits`、`mihomo_agy_proxy`）后，两端不再生成「✨ Google AI」组，也不钉死具体节点。原先指向该组或固定节点的 Google AI 网页、登录、OAuth、Studio 后端、NotebookLM 与 Antigravity/agy 进程规则保持原位置和原域名，目标改为「🤖 AI / Meta 服务」，随「🛡 敏感服务」的选择变化；这些域名的解析也改用 AI 组的 DoH。不扩大到其他 Google 域名。Stash 使用静态规则（它没有进程匹配）。Mihomo 的 strict、daily、balanced 三种主策略都走同一条日常/balanced 的 Google AI 路径（`google_ai_rules` 加网页补充规则，保护的主机与 daily 相同，目标为「🤖 AI / Meta 服务」），所以 strict 的 Mihomo 也带 agy 与 Antigravity 的进程规则，不再只有静态主机规则。strict 本来就拒绝 `mihomo_google_ai_exits` 和 `mihomo_agy_proxy`，因此 strict 里只有跟随模式会走这条路径。四种渲染（Stash，Mihomo 的三种主策略）中，网页、登录、Studio 后端（`alkalimakersuite-pa`、`waa-pa`、`people-pa`、`geminiweb-pa` 的 `clients6.google.com` 主机）、NotebookLM 等主机都首条命中 AI 组并带对应的 AI 解析策略，与 `unmatched_overseas` 并用时这些后端也不会落到「🌐 普通海外」。

## 未匹配流量

**Stash 主配置启用 `unmatched_overseas: true` 时，以及 Mihomo 主配置使用 daily 时**，以下规则共同生效。单服务器文件、Mihomo strict 和 balanced 沿用自己的策略。

1. 在 `RULE-SET,ai` 后按 DNS 使用的同一类别 `GEOSITE,category-ai-!cn` 匹配 AI 组，覆盖域名型 MRS 无法保存的正则，例如 ChatGPT 的动态 Web PubSub 主机。更早的专用规则仍优先。
2. `ads-lite` 加 `no-resolve`，保留域名拦截和已有目标 IP 的匹配。代价是仅有域名且不命中广告域名规则时，不再专门为广告 IP 段查 DNS，可能放过共用这些地址的广告。Telegram 清单内的域名和裸 IP 仍按原规则分流。清单外的域名即使最终解析到 Telegram 网段，后面的 `IP-CIDR,no-resolve` 也可能因尚无 IP 而跳过，改走普通海外。
3. 国内白名单和明确的业务规则之后，已知海外域名按 `GEOSITE,geolocation-!cn` 走普通海外。其余连接依次检查 `cn-ip`、`GEOIP,CN`，命中走国内组，最后才用 MATCH。Stash 需加载新增的 `cn-ip` 规则集。未分类域名仍用原来的海外加密解析器，未收录的海外服务如果解析到国内地址，仍可能直连。

更新时检查[规则集](https://stash.wiki/rules/rule-set)和 [GeoSite、GeoIP 数据库](https://stash.wiki/rules/rule-types)是否可用。规则集和数据库版本不同，命中结果可能不同。若出现敏感服务走错出口，先恢复上一份配置，再核对 DNS、规则命中和选中的节点。

默认（不写 `unmatched_overseas`）时各策略保持自己的兜底：Stash 和 Mihomo strict 的 MATCH 是「🛡 敏感服务」，Mihomo daily/balanced 是「🌐 普通海外」。`unmatched_overseas` 一旦写了就必须是布尔值：`null`、字符串（如 `"true"`）、数字、列表和对象都会停止生成，不会被当作缺省。写 `"unmatched_overseas": true` 后，两端、所有主策略的 MATCH 都指向「🌐 普通海外」，不另建兜底组；单服务器文件不变。显式写 `false` 只在 strict 下有意义（与默认相同）；与 `mihomo_main_policy` 的 daily 或 balanced 并用会停止生成，因为这两种策略的未匹配流量固定走「🌐 普通海外」，不能被关闭。已知敏感、AI/Meta、国内白名单和专用业务规则仍在 MATCH 之前生效。
