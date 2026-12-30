# Huawei VRP / H3C Comware — BGP 排障参考

- 常用只读采证命令（由 ProbeGateway 模板映射，禁止裸 Shell）：
  - `display bgp peer {neighbor} verbose`
- 重点字段与判读：
  - `Last error` 含 `Hold Timer Expired`：优先排查底层链路抖动、光衰、MTU 不一致或控制平面 CPU 拥塞。
  - `Last error` 含 `Authentication` / `Cease`：优先排查密钥变更、prefix-limit 超限或对端主动 shutdown。
  - `BGP current state: Idle` 且伴随 `ConnectRetry` 增长：检查直连接口状态与 TCP 179 可达性。
