# 仓库总览与维护说明

这份说明回答三个问题：仓库各部分负责什么、一次部署如何流转、日常修改应该改哪里。

## 一句话定位

这是一个“共享代理核心 + VPS 部署入口 + 每台服务器独立 profile”的自托管节点部署仓库。

- 共享核心负责协议、密钥、服务端配置和 Stash-first/Mihomo-compatible YAML 生成。
- provider 只负责服务器连接、加固和防火墙。
- profile 负责把某一台服务器的地址、密钥、SSH 私钥和客户端状态隔离开。

## 目录职责

```text
deploy-vps.sh                  部署入口
node.py                        单个 profile 的本地校验与 YAML 生成
aggregate.py                   多服务器汇总与 Stash 发布
subscription.py                私有 Mihomo 订阅发布
core/                          共享部署与客户端生成核心
providers/                     通用 VPS 适配器
cloud/subscription/            私有订阅 Worker
config/                        不含密钥的默认配置模板
profiles/<profile>/            本地敏感状态，不提交
clash-configs/                 生成的客户端 YAML，不提交
tests/                         部署、生成器、下载、Stash 兼容断言和 Mihomo 集成测试
docs/                          架构、排障和运维说明
```

### `core/` 内部边界

| 文件 | 责任 |
|---|---|
| `common.sh` | profile 路径、配置/密钥加载、密钥写入和日志辅助函数 |
| `secrets.sh` | 本地生成或复用端口、UUID 和密码 |
| `deploy.sh` | 编排共享部署流程，调用 provider 和客户端生成器 |
| `setup-server.sh` | 在远端安装 Xray、Hysteria2、AnyTLS 和 systemd 服务 |
| `download.sh` | 下载、SHA256 校验、缓存和二进制替换 |
| `gen-clash.py` | 用一个共享身份生成 Stash/Mihomo 单服务器配置 |
| `client_aggregate.py` | 汇总多个源 profile，生成主配置和可选的单服务器文件 |
| `settings.py` | 统一字面值解析、校验和 SSH 连接设置保存 |
| `client.yaml.tmpl` / `client_policy.py` | 共享规则、严格/日常分流与客户端字段差异 |
| `client_output.py` | 精确输出归属、写入锁与文件替换 |

## 部署路径

### CStoneCloud / 已有 Debian/Ubuntu VPS

```bash
./deploy-vps.sh --profile cstone-next --host <VPS_PUBLIC_IP> \
  --ssh-key "$HOME/.ssh/cstone_ed25519" \
  --copy-config-from cstonecloud-cuii-a
```

优先在商家面板绑定 SSH 公钥；只有面板注入失败时才加 `--install-key`。VPS 适配器负责可选的交互式公钥安装、远端 readiness、创建 `mt` 管理员、UFW 和文件上传。每台 VPS 必须使用唯一 profile，避免误读另一台服务器的状态。迁移时只复制旧 profile 的非密钥 `deploy.conf`，不会复制凭据或客户端 YAML；新 profile 会将 `CLIENT_FILE_PREFIX` 重置为自己的名称，避免覆盖旧节点配置。

曾用过 CDN Tunnel、WARP 或 GCP 托管的机器，重跑前先[核对旧服务](vps-migration.md#check-retired-services-before-deploying)。

## 一次部署的实际顺序

```text
入口脚本：校验已有 profile 或复制来源的本地配置
  ↓
provider 预检与读取连接设置
  ↓
只读检查 OS、架构、权限、systemd 与旧服务标记
  ↓
创建/读取 profile，生成/复用本地凭据
  ↓
连接并加固服务器，配置 UFW
  ↓
上传 server-env.sh 和安装脚本
  ↓
安装并重启服务，回收 Reality 公钥
  ↓
生成 stash/<profile>.yaml 与 mihomo/<profile>.yaml
```

使用 `--install-key` 时，公钥安装发生在预检阶段，早于只读检查。

新机迁移与回滚见 [VPS 迁移运行手册](vps-migration.md)，Xray、Hysteria2、AnyTLS 和 systemd 的保留/退出条件见 [协议栈评估](protocol-stack.md)。

## 节点和流量关系

每个 profile 生成三条直连节点：

```text
US-Reality  ───────────────→ VPS IP:443
US-HY2      ───────────────→ VPS IP:随机 UDP 端口
US-AnyTLS   ───────────────→ VPS IP:随机 TCP 端口
```

- 默认 `AI_STRICT_MODE=false`、`PRIVACY_MODE=false`：普通国内流量直连，AI 核心服务及其已知依赖固定 AI 组。AI 规则先于广告和国内域名/IP 规则，未匹配的其他流量默认代理。
- AI 组只使用 Reality 和 Xray IPv4 出口。普通海外流量可使用 HY2/AnyTLS 故障切换。Apple 基础服务与 Spotify 保留原直连策略。
- `PRIVACY_MODE` 决定国内组首次选择；国内 DoH 解析器 IP 显式关联国内组，DNS 连接随该组选择，默认直连。其他业务 DNS 固定走 AI 组；节点域名独立加密解析。
- 静态内网规则先于 NTP/STUN；既有 AI 监控、认证依赖保护保留，并补充 OpenAI 官方网络白名单。未知第三方请求无法可靠归因到具体页面，漏网依赖需要补精确规则。
- `AI_STRICT_MODE=true` 仅为可选的全公网 AI 路由：国内也代理，只保留 AI/广告两个策略组及两个动态规则集，AI 线路不可用时公网业务失败。日常使用保持 false。

## Profile 和文件安全边界

每台服务器只允许有一个本地状态包：

```text
profiles/<profile>/
├── deploy.conf       # 本机部署参数
├── .secrets.env      # 工具自动管理的端口、UUID、密码
├── connection.conf   # SSH 连接参数，无需每次重填
└── ssh/              # 本机 SSH 私钥
```

这些内容全部属于敏感本地状态，不应提交、上传或粘贴到聊天。生成的 YAML 也含真实地址和凭据，因此默认只保存在本机/设备同步目录，不进入 Git。

公共代码只应依赖环境变量和 profile 状态，不要把某台服务器的 IP、域名、Token 或 SSH 文件写进 `core/`、`providers/`、`README.md` 或测试样例。

客户端文件默认命名为 `stash/<profile>.yaml` 和 `mihomo/<profile>.yaml`，`CLIENT_FILE_PREFIX` 可指定独立前缀。设备 ID 只支持 1-64 位字母、数字、下划线；前缀还可包含点和连字符。生成器验证所选目标后写入，以精确归属清单清理已登记且未手工修改的旧文件；不会用短前缀通配符删除长前缀 profile 的输出。未知旧文件保留。

密码不需要记忆。`python3 node.py status --profile <profile>` 只显示存储位置。移除设备并部署会自动轮换 profile 共享的 AnyTLS 密码，删除移除设备的其他凭据；剩余设备需重新导入新 YAML。仅 `render` 不触发轮换或服务器撤销。

### 交接时的文件边界

交接或同步仓库时，只同步公共代码、测试和不含凭据的文档。以下内容始终留在本机或设备同步目录，不应进入提交、压缩包、工单或聊天：

- `profiles/` 下的 `deploy.conf`、`.secrets.env` 和 `ssh/` 私钥；
- `clash-configs/` 下的客户端 YAML；
- 本机 MCP、浏览器或其他工具配置，例如 `config/mcporter.json`。

如果部署时临时通过 `VPS_SSH_KEY=/path/to/private-key` 指定了外部私钥，交接前应将它放回对应的 `profiles/<profile>/ssh/`，并确认权限为 `600`。仓库只记录使用方式，不记录私钥路径、内容或服务器凭据。

## 常用维护动作

### 重跑同一台服务器

```bash
./deploy-vps.sh --profile <profile>
```

重跑会复用本地凭据、已有管理员和已保存的 connection.conf；旧 profile 未保存过连接设置时，首次仍需传入 SSH 参数。只有修改服务端参数、协议凭据或组件版本时，才需要重跑；只改客户端规则时不需要重启服务器。

### 只重新生成客户端 YAML

```bash
python3 node.py render --profile <profile>
python3 node.py check --profile <profile>
```

### 汇总多台服务器

计划写法、生成和发布见[双客户端汇总](aggregate-routing.md)。旧的快照或按设备计划需先[迁移](aggregate-routing.md#旧计划迁移)。

## 修改时的判断规则

- 协议、systemd、服务端入站：改 `core/`。
- VPS 登录、加固、UFW、文件传输：改 `providers/`。
- 默认参数：改 `config/deploy.conf.example`。
- 用户操作路径和故障处理：改 `README.md` 或 `docs/`。
- 新增或修复行为：先补 `tests/`，再改实现。
- 客户端共享 YAML：优先使用 Stash 已文档化的格式；Mihomo-only 语法必须拆分客户端目标并补回归测试。
- 不要为了单台服务器的特殊值修改共享核心；放入对应 profile。

## 发布前检查

```bash
python3 -m unittest discover -s tests -p 'test_*.py' -v
for script in deploy-vps.sh core/*.sh providers/*.sh; do
  bash -n "$script" || exit
done
git diff --check
git ls-files profiles
```

最后一条必须没有输出。生成的 profile、SSH 私钥、`.secrets.env` 和客户端 YAML 都不应进入提交。

交接说明至少应记录：当前分支和提交、已验证的测试/语法检查、主动维护的 profile 名称，以及未同步的本地敏感状态；不要在交接文本中粘贴节点密码、UUID、Token、私钥或客户端 YAML 内容。
