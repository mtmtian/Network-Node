# Troubleshooting Notes

## Node Timeout But Server Is Running

This note records a real failure mode: the client showed proxy node timeouts, while the server and proxy services were still running normally.

### Symptoms

- The client imports the generated YAML successfully.
- All proxy nodes show timeout during testing.
- Rule providers may still load, or may be unrelated to the failure.
- The server is running and the proxy ports are reachable from the public Internet.

### Root Cause

The generated client YAML pointed to an outdated IP address:

- `STATIC_IP` in `profiles/<profile>/.secrets.env` had an old value.
- The server had a different current public IP.
- Service credentials and ports were correct, but clients were connecting to the wrong address.

When the client reports the node itself as timeout, check the server address first. Routing rules only decide where traffic goes after a proxy connection exists; they do not normally break the proxy handshake itself.

### Checks

1. Compare the server's current public IP in the provider panel with the `server` value of the node in the client.
2. Check that the local YAML matches the local profile. This does not contact the server or detect a changed IP:

```bash
python3 node.py check --profile <profile>
```

3. If the address is correct, check the provider firewall, UFW, ports, and the `xray`, `hysteria`, and `anytls` services.

### Fix

1. If the same server has a new IP, rerun the deployment with the new address. It reuses the existing credentials, saves the address, and regenerates both client files. It also reinstalls and restarts the proxy services:

```bash
./deploy-vps.sh --profile <profile> --host <NEW_PUBLIC_IP>
```

2. If only the YAML is missing or outdated, render it locally instead. No server restart is needed:

```bash
python3 node.py render --profile <profile>
```

3. If an aggregate plan uses this profile, render and publish the aggregate files again.
4. Synchronize distribution copies and reload the YAML on each device. Verify the active client actually uses the new node configuration.

For a replacement server, use a new profile and follow the [VPS migration runbook](vps-migration.md).

### Prevention

- Treat each `profiles/<profile>/` directory as one local state bundle; keep generated clients in `clash-configs/` and never mix profile state or `ssh/` files.
- Confirm with the provider that the public IP is static. If it changes, update the profile and client YAML immediately.
- Do not commit profile `.secrets.env`, SSH keys, or generated client YAML; they contain real server details and credentials.

## 中文总结：节点 Timeout 但服务端正常

客户端显示“节点 timeout”时，优先检查节点地址、端口、防火墙、服务状态或协议兼容；规则集只影响连接建立后的分流。

这次故障的根因是 `profiles/<profile>/.secrets.env` 里的 `STATIC_IP` 仍是旧地址，而服务器的公网 IP 已变化。服务、端口和凭据都正常，客户端只是连到了错误地址。

处理方式：

1. 在商家面板核对当前公网 IP，并与客户端节点的 `server` 比较。
2. 同一台服务器换了 IP 时，运行 `./deploy-vps.sh --profile <profile> --host <NEW_PUBLIC_IP>`。它复用原凭据并更新 YAML，也会重装并重启代理服务。
3. 只有 YAML 过期时，运行 `python3 node.py render --profile <profile>`，不需要重启服务器。
4. 汇总计划用到这个 profile 时，重新生成并发布汇总文件。
5. 同步 iCloud 等分发副本，在客户端重新加载，并验证实际代理连接。
