# 工作站能做什么

面向一位可信使用者的浏览器工作环境。比如电商运营人员可以在“我的文件”上传商品表，在桌面整理资料，再下载生成的文案。它不提供模型、账号、订阅或代理服务器。

Apple Silicon 可选[本机实验](NATIVE-ARM64.md)，无需远程服务器。管理窗口与脱敏诊断随源码提供。专用客机依赖 Mac 保持运行；[实测范围](../validation/APPLE-SILICON.md)不等于真实账号或网络验收。Windows 尚无本机安装器。下表为默认 Ubuntu x86_64 路线。

| 能力 | 已有证据 | 尚不能承诺 |
| --- | --- | --- |
| 主机与安装 | [固定模板和隔离启动](../validation/DELIVERY-VALIDATION.md)，[独立 Ubuntu CPU 离线安装与服务停启](../validation/CLEAN-HOST.md) | 完整联网验收、断电重启和无人值守恢复 |
| 文件与通知 | [源机上传下载和在线通知](../validation/files-notifications.json) | 离线推送、自动备份 |
| 远程访问 | 私有 Tailscale HTTPS 或 SSH；[Mac 操作记录](../CURRENT-ENVIRONMENT.md) | Windows 输入、剪贴板和文件往返 |
| 应用 | 内部 Chrome 为登录验证必备，可[离线安装](INSTALL.md#离线镜像安装)；Claude Desktop 和 Code CLI 可选；[源机升级](CLAUDE-UPDATES.md)、[离线应用层回滚](BACKUP.md)合成数据测试 | 新机邮箱授权、Cowork、整机冷启动后的钥匙串解锁、真实用户应用回滚 |
| 网络 | 仅 Shadowsocks-2022 IPv4 TCP；DNS 随隧道；[验证范围](../validation/DELIVERY-VALIDATION.md) | 任意协议、所有冷启动竞态、服务可用性 |
| 隔离 | 单人桌面，限制网络、禁用桌面 sudo | VM、多租户、Chromium/Electron 进程沙箱 |

[安装](INSTALL.md) · [安全](SECURITY.md) · [发布前验收](../validation/CLEAN-HOST.md)
