---
name: clash-proxy-dns-transfer-ops
description: "本机 clash-rs 代理与 DNS 分流配置规范、大文件后台传输与数据抢救的操作约定"
---

# Clash 代理、DNS 分流与传输操作规范

## 适用场景
- 需要修改本机 clash-rs 代理配置、调整 DNS 分流或直连规则
- 需要下载大文件、跨主机传输、远程 Linux 操作
- 数据丢失/磁盘异常时的应急处理
- 做浏览器相关技术调研

## 配置修改要点（2026-12-22 起是 Rust 版 clash-rs，Verge/mihomo 已卸载）
1. 本地层（规则/组/节点 prepend）源在 `/mnt/Storage/projects/System/scripts/clash-rs/layers/*.yaml`，装到 `/etc/clash-rs/layers/`；合成脚本 `/usr/local/bin/clash-rs-refresh`（源 `scripts/clash-rs/refresh-config.py`），产出 `/var/lib/clash-rs/config.yaml` 并自动留 `.bak`。
2. 改完跑 `sudo clash-rs-refresh`：它拉订阅 → 合层 → `clash-rs -t` 校验 → 原子替换 → 走 `/run/clash-rs/ctl.sock` 热载；校验失败不动旧配置，不用重启整机。
3. 订阅与自建节点在 `/etc/clash-rs/subscription.url`、`/etc/clash-rs/selfhosted.yaml`（0600）。订阅必须带 Clash 系 UA，否则只回 36 个 ss 节点。
4. clash-rs 不认 mihomo 专属键（`unified-delay`/`find-process-mode`/`#组名` DNS 后缀/`max-failed-times`），代理组引用不存在的节点名会直接起不来。详细差异见 `docs/clash-rs代理内核.md`。
5. 下载类流量走 DIRECT：Steam 国内下载需原生直连大陆 CDN，其余走代理；Steam SDR 段靠 `tun.route-exclude-address` 走内核直连（不写进规则）。

## DNS 上游口径
- `nameserver`：只留国内加密上游，2026-12-22 起是纯 DoT（`tls://223.5.5.5:853`、`tls://223.6.6.6:853`）——DoH 每次查询新建/断开 TLS 连接，journal 里 80 条/分的 `dns client background task is finished, likely connection closed` 就是它；`nameserver-policy` 已整条清空（订阅给节点域名配的 4 个 edgequery DoH 一直 H2 broken pipe，223.5.5.5 就能解析）。
- 海外域名：交给 `fallback`（1.1.1.1 / 8.8.8.8 DoH），clash-rs 不支持 `#代理组` 后缀，用 `respect-rules: true` + 两条 `IP-CIDR,1.1.1.1/32` / `8.8.8.8/32` → `🔰节点选择` 的规则让它经代理走；`fallback-filter` 的 `geoip-code: CN` + 强制 domain 列表（google/googleapis/youtube/facebook）兜底。
- `default-nameserver`：保留 223.5.5.5 / 119.29.29.29，仅作 DoH 主机名引导。

## 传输与远程执行
- 大文件打包/传输放后台执行并轮询进度（tar 打包超时、SCP 600s 超时改用后台 rsync 轮询）；单文件可接受 20-30 分钟、2-3 MB/s。
- 远程 Linux SSH 凭据在 `~/.ssh/` 下登录脚本中（如 `~/.ssh/xianxia-prod.sh`），未配置 `~/.ssh/config`。
- 本机 shell 为 Nushell：复杂远端命令写成脚本文件执行，避免内联引号拼接。
- 规避 `pkill -f "xxx.uproject"` 这类自匹配自身命令行的自杀模式。
- 磁盘/内存放不下的大文件，先列出具体清单交由用户决定处理方式。

## 浏览器与技术调研
- 访问境外站点统一用 ego 浏览器方案，不用 Google Chrome。
- 浏览器调研坚持只读：只查官方源码与协议文档，不调用 Target.createTarget/evaluate/Input 等变更命令，不读用户数据库或密钥，不动 GUI/系统/生产。
- 结论须给出一手 URL 与行号、最小可验证路线和否决条件。

## 数据丢失应急
- 立即停止往问题盘写入，等用户确认后再抢救（停挂载跑 ntfsundelete / 整盘镜像）。
- 或按「克隆远端 → 会话缓存回填 → 重编 → 重跑自检」流程恢复。

## 检查清单
- [ ] 改动前已备份
- [ ] `sudo clash-rs-refresh` 输出「已更新并热载」，未重启整机
- [ ] nameserver 无明文 UDP，fallback 经 respect-rules 走代理组
- [ ] Steam/CDN 域名已 DIRECT
- [ ] 长任务已后台化并轮询
- [ ] 境外访问用 ego 而非 Chrome
- [ ] pkill 模式不自匹配
- [ ] 数据异常时先停写再等确认
