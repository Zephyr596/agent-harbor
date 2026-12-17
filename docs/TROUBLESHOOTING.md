# 安装和恢复

Apple Silicon 本机实验请先运行 `mac/Harbor.command diagnose`。首次部署未结束见[继续首次安装](NATIVE-ARM64.md#继续首次安装)；更换出口未完成见[恢复上次出口](NATIVE-ARM64.md#更换或恢复独立出口)。Windows 入口异常用 `.\Harbor.cmd --check` 检查源码和图形组件；工作区异常见[启动进度与排错](WINDOWS.md#启动进度与排错)。下表面向默认 Ubuntu 部署。

| 现象或错误 | 下一步 |
| --- | --- |
| `integrity` | 对照可信版本检查差异；不要重新生成摘要来消除报警。 |
| `preflight` | 查看 `checks` 中的失败项。Mac 只能做静态验证。检查 Ubuntu、项目分区、依赖、Docker 服务、`sudo -v`、自定义覆盖文件。 |
| `private_env` / `configuration` | 核对 `.env` 是普通文件且权限为 600；确认 IPv4、端口、时区及密钥格式。切勿分享文件。 |
| `pull` / `build` / `up` 或中断 | 先确认原任务已停止，查看 `./harbor status` 和本机日志。修复空间、权限或镜像访问后，在原目录执行 `./harbor install`，不再传入配置。已准备好的桌面不会重新播种，缺失容器按需创建。 |
| `offline_install` | 用 `--json` 查看 `offline_stage`。`verify_offline` 失败请用同版下载工具补齐并重传；`load_offline` 核对磁盘和 containerd 存储；`firewall_offline` 检查临时挂载权限；`up_offline` 核对容器状态和日志。再次执行时保留 [`--offline 目录`](INSTALL.md#离线镜像安装)。 |
| `existing` / `conflict` / `drift` / `changed` | 停止自动操作。核对项目目录、容器归属、私有状态与备份。向导会检查暂存记录，拒绝接管来源不明的文件。不要删除安装记录或清空 HOME 强行重试。 |
| `online` / `snapshot` | 确认所有容器停止、目标在项目外且不存在、版本和 UID/GID 一致。详见[离线恢复](BACKUP.md)。 |
| `local` | 检查 `deployment_identity` 是否指向当前目录，`ready_proot` 与 `desktop_https` 是否已就绪。`firewall_healthy`、`ordered_egress_rules` 或 `live_desktop_netns` 失败时暂停使用，核对两套 OUTPUT 规则和共享网络，不能单独重建防火墙。 |
| 运行检查失败 | 分开核对桌面就绪、隧道、出口断言和 Serve 配置。不要开放公网端口或添加直连 DNS。见[运维诊断](REPRODUCE.md#10-验收与日常运维)。 |
| 桌面黑屏或 Claude 登录失效 | 先排查传输，不先重启整组服务。参见[桌面恢复](DESKTOP-RECOVERY.md)、[钥匙串](SECRET-SERVICE.md)和[升级备份](CLAUDE-UPDATES.md)。 |

更新前保存工作并在维护窗口停机，私密备份完整目录与权限。恢复到隔离目录，验证版本、UID/GID 和测试文件，不要用新装命令覆盖已有数据。详见[迁移与升级](REPRODUCE.md#12-持久化迁移和升级)。

## Mac 打开失败

管理窗口在本次打开失败后提供 `open_failure`。需要协助时可在刷新前复制脱敏诊断。窗口不再沿用之前的桌面或出口通过状态。`vm=unverified` 不表示客机不存在，请勿删除状态目录。

| 类别 | 下一步 |
| --- | --- |
| `cancelled` / `configuration` | 尚未创建。需要时重新填写本机表单，不要粘贴代理密钥到聊天。 |
| `busy` / `timeout` / `unconfirmed` | 先核对原任务是否仍在运行，再刷新。只有确认安装中断后才使用原版启动器继续安装。 |
| `identity` / `certificate` | 停止连接，核对客机身份、原配置和本机端口占用。不要忽略证书警告或接管其他实例。 |
| `policy` / `firewall` | 保留原环境与备份，核对同版源码、容器策略和出口规则。不要单独重建防火墙或绕过启动检查。 |
| `services` / `desktop` / `connection` | 核对整组服务、本地桌面检查和已有面板连接，避免同时运行两个启动器。 |

## 独立出口诊断

Mac 管理窗口执行「Check independent egress」后，可在刷新前复制脱敏诊断。`egress_detail` 说明本次结果。检查失败时先不要登录，不要关闭防火墙、添加直连 DNS 或自动切换代理。

| 类别 | 含义和下一步 |
| --- | --- |
| `local` | 本地检查失败，未做公网探测。刷新本机状态，先排查服务和隔离。 |
| `direct` | 未确认直连阻断。核对客机版本、出口规则、共享网络和 `direct_drop_observed`，不要把断网当成隔离成功。 |
| `proxy` | 代理未返回有效公网 IPv4。核对代理参数、隧道 DNS 和检测服务可用性，不能据此断定密钥错误。 |
| `mismatch` | 实际出口与预期不一致。向代理提供方确认地址，不要直接取消预期地址校验。 |
| `unconfirmed` | 客机未运行、版本不兼容或检查中断。检查 `diagnose`，先确认前一次操作已结束。 |
| `matched` | 本次检查通过，返回值与配置的预期出口一致。 |
| `unspecified` | 本次检查通过，但未设置预期地址，不能据此确认是否使用了指定 IP。 |

## 原生应用启动与退出

Apple Silicon 实验版可在面板或 `mac/Harbor.command diagnose` 的 `last_failures` 中查看[最近一次失败类别](NATIVE-ARM64.md#应用退出后怎么看)。先确认应用是否仍在运行，不要连续点击启动。

| 类别 | 下一步 |
| --- | --- |
| `cancelled` | 输入被取消、打断或不可用。确认管理窗口已连接，准备好后再试。 |
| `package` | 检查对应版本的 ARM64 离线包是否完整，以及客机解包空间。不要跳过校验。 |
| `keyring_input` | 检查密码输入和资料目录权限，保留原资料，不要重置钥匙串。 |
| `keyring_start` | 核对原钥匙串密码及解锁状态，不要改用明文存储。 |
| `preflight` | 检查桌面就绪状态、隔离检查和工作空间是否正在变更。 |
| `container` | 核对客机 Docker 状态、镜像和应用入口，不要放宽容器权限。 |
| `process` | 会话异常退出，检查可用内存、磁盘与当前应用状态。 |
| `launcher` | 面板未能创建启动进程。检查客机资源与启动器连接。 |
| `unknown` | 没有可识别的退出类别。记录操作顺序并提供脱敏诊断。 |

类别只提示排查方向。持久模式 Claude 的退出码 78 和容器命令的 125–127 也可能来自应用自身，不能据此认定密码错误或容器故障。
