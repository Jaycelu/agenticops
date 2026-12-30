# Cisco IOS/NX-OS / Juniper Junos — BGP 排障参考

- 常用只读采证命令（由 ProbeGateway 模板映射）：
  - Cisco: `show ip bgp neighbors {neighbor}`
  - Junos: `show bgp neighbor {neighbor}`
- 重点字段与判读：
  - `Hold time expired` / `keepalive` 丢失：排查链路丢包、BFD 状态与 CoPP 限速。
  - `Peer closed the session` / `Cease/Max-Prefix`：核对前缀上限策略与近期变更记录（NetBox changelogs）。
