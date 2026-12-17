# Windows 本机实验：准备与诊断

本阶段支持[准备专用 WSL 环境](#准备专用环境)、准备 amd64 离线包、检查专用环境、测试容器隔离、演练代理与 DNS 故障，以及[临时桌面预览](#临时桌面预览)和[离线工作区](#离线工作区)。只有「Prepare dedicated environment」会创建发行版并在其中安装 Docker，且需单独确认；其他操作不创建发行版、不安装 Docker。Windows 本机运行、休眠恢复、Chrome 和登录尚未通过验收。不要为通过检查而改动日常使用的 WSL、Docker Desktop、代理或防火墙。

## 核对源码 ZIP

如果拿到的是维护者生成的 Windows 源码包和对应的 `.sha256` 文件，先核实来源和版本。以下以候选版本为例，尚不代表已经发布。把两个文件放在同一空目录，在该目录打开 PowerShell。不要使用 GitHub 自动生成的同名项目源码快照替代交付包。

```powershell
$prefix = 'agent-harbor-v0.1.0-alpha'
$archive = "$prefix-windows.zip"
$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $archive -ErrorAction Stop).Hash.ToLowerInvariant()
if ((Get-Content -Raw -LiteralPath "$archive.sha256" -ErrorAction Stop).Trim() -cne "$hash  $archive") { throw 'ZIP checksum mismatch' }
if (Test-Path -LiteralPath source) { throw 'Use an empty directory' }
Expand-Archive -LiteralPath $archive -DestinationPath source -ErrorAction Stop
Set-Location "source/$prefix" -ErrorAction Stop
```

有任何报错就停止，不覆盖已有目录。这个 ZIP 是源码，不是可执行安装器，也不含镜像或应用。若已使用可信仓库，可直接从源码根目录开始。

## 使用窗口

使用带 Tk 的 Windows x64 Python 3.10+。双击解压目录中的 **`Harbor.cmd`**，或在该目录的 PowerShell 执行 `.\Harbor.cmd`。入口优先使用 `py.exe -3`，未找到时使用 `python.exe`。运行期间保留命令窗口。不要以管理员身份启动。

入口先核对公开清单和文件摘要，再打开「Workspaces」页。没有下载、WSL 操作、Docker 连接或自动安装。已有专用环境时，先在「Diagnostics and temporary preview」页按需核对状态；下面的操作是独立选项，不必依次执行。首次可只准备离线包。实际启动工作区前请阅读[离线工作区](#离线工作区)或[联网工作区实验](#联网工作区实验)。

只检查入口可运行 `.\Harbor.cmd --check`。它会在后台创建并关闭窗口，不进入客机。若提示 `Source check failed`，请从可信来源重新解压到空目录，勿自行重算摘要。Git 用户应使用包含 `.gitattributes` 的全新检出，避免自动换行转换改变文件。入口自检不能替代核实发布来源或解压前的 ZIP 校验。

1. 没有离线包时，选择「Download or complete offline bundle」，指定项目外的独立空目录。先检查本地文件和空间，显示待补齐组件与预计下载量。确认后才通过本机网络下载固定镜像、防火墙依赖和内部 Chrome（完整包约 1.76 GB），需要 curl。请使用仅自己可写的本地目录，不要混用 ARM64 目录或使用共享、同步目录。中断后确认原任务已结束，再选同一目录。会复用完整文件，并尝试续传已知大小且至少 8 MiB 的 `.partial` 文件。Windows 文件锁和续传仍待实机验证。
2. 已有离线包时，选择「Verify existing offline bundle」。不需要联网、WSL 或 Docker。通过仅表示所需文件匹配当前版本的固定摘要，不证明可启动或已完成部署。
3. 「View lab environment status」只查询 WSL 清单和运行清单，不进入发行版，不返回系统中的其他发行版名称。只识别精确命名的 `AgentHarbor-Lab`。没有专用测试环境时到此停止，不要改名接管现有环境。
4. 如拥有独立、可信且已经运行的该实验环境，确认后可选择「Check lab environment」。通过系统 WSL 入口在指定发行版以默认用户运行固定的只读 Python 检查，不请求管理员权限。发现停机时跳过；状态查询和执行之间若刚好停机，WSL 调用仍可能唤醒它。不会自动重试或切换到默认发行版。
5. 「Check dedicated engine」需要单独确认。复查基础条件后，核对客机内 Docker 服务和本地套接字，再查询引擎信息及 Compose 版本。需要已运行、无容器的专用引擎。日常环境有容器时不要为通过检查而清理它们。
6. 「Rehearse offline transfer」需要再次确认。选择已有的 amd64 离线包。通过本机校验后，复查专用环境和引擎，使用标准输入发送已核验的公开制品，不挂载 Windows 文件夹。客机在 `/var/tmp` 下新建临时目录，逐项落盘复核 SHA-256 并清理。需额外约 1.76 GB，保留至少 1 GiB 余量。不会执行离线包、导入镜像或创建容器。强制退出或断电可能留下 `.harbor-trial-` 开头的临时目录；先确认任务已结束，不要批量清理。

7. 「Test local connection」不需要离线包。单独确认后，复查专用环境和空引擎，在客机的 `127.0.0.1:3001` 临时监听，最多等待连接 10 秒。Windows 只连接本机同一地址，接收 32 字节随机数据，与客机通过 WSL 返回的摘要核对。成功后监听结束。不改转发设置，不启动浏览器，不访问公网。若已有服务使用该端口，请跳过，勿停止原服务。

8. 「Test offline container isolation」会实际修改专用引擎，**仅适用于没有任何镜像和容器的独立测试环境**。选择完整 amd64 离线包并单独确认。校验后仅传输约 3.8 MB 的固定 Alpine 镜像，核对传输摘要、离线导入并检查镜像 ID。以非 root 用户运行一次性容器，不拉取镜像、不挂载宿主目录、不发布端口。检查只有回环接口、根目录只读、权限能力已清空、NoNewPrivs 和 seccomp 过滤生效。结束后仅删除本次标签并复查容器和镜像清单。不能据此认定桌面网络隔离或代理出口已通过。

9. 「Test shared firewall」需要单独确认，限无容器和镜像、回环 3001 端口空闲的专用环境。选择完整 amd64 包后，只传入固定 Alpine、四个防火墙依赖和经清单核对的两个脚本。禁网构建后，临时防火墙只增加自己网络命名空间内的 `NET_ADMIN`，仅发布客机 `127.0.0.1:3001`。核对实际规则后，启动共享该网络的只读非 root 容器，确认网络命名空间一致、直连回环 TCP 53 被拒且对应计数增加。Windows 从回环 3001 接收随机数据并比对摘要。全程使用文档地址，不需要代理密钥，不做公网探测。不会修改宿主防火墙。端口被占用时停止，不要停掉原服务。

10. 「Rehearse proxy and DNS failure」仅在空白专用引擎上单独确认。选择 amd64 离线目录，仅传输底座镜像、防火墙依赖和校验过的公开模板，不发送 Chrome、`.env` 或账号资料。使用内部 Docker 网络 `192.0.2.0/24`，若与已有路由冲突请跳过。用合成密钥启动临时 Shadowsocks-2022 客户端和服务端、DNS、HTTP 测试端点及防火墙。Webtop 镜像只作为测试客户端和端点，不启动桌面。不发布端口、不使用真实代理、不探测公网。请等待任务结束，不要并行操作引擎。

`resume_refused` 表示服务器拒绝续传。工具会丢弃该文件的残片，不自动重试；用户可确认后重新选择相同目录，缺失的文件从头下载。`download_incomplete` 时先检查剩余空间、权限、网络和并发下载。不要手动重命名残片，也不要把未校验的目录直接传入客机。

## 没有 WSL 时

在「Workspaces」页选择「No WSL? Install guide」，或在**以管理员身份打开的 PowerShell** 执行微软的安装命令：

```powershell
wsl --install --no-distribution
```

这一步安装 WSL 系统组件，Ubuntu 发行版由后续的 Harbor 专用环境步骤准备。若 Windows 提示重启，先保存工作再重启。回到普通 PowerShell，运行 `wsl --status` 检查状态，然后重新双击 `Harbor.cmd`，选择「Prepare dedicated environment」。已有可用 WSL 2 时跳过安装命令。若 WSL 未就绪，请先按 [Microsoft WSL 安装说明](https://learn.microsoft.com/windows/wsl/install)核对硬件虚拟化和系统功能。缺少管理员权限时，请由设备管理员安装 WSL。离线包可独立准备。

## 准备专用环境

首次使用前需要一个专用 WSL 2 发行版 `AgentHarbor-Lab`。不必自行制作根文件系统：在「Workspaces」页选择「Prepare dedicated environment」，指定项目外、本机固定磁盘上的目录（至少 16 GiB 可用）。确认后启动器：

1. 通过本机网络从 Canonical 下载固定日期的官方 Ubuntu 24.04 WSL 镜像（`20240423`，约 340 MB），核对固定大小与 SHA-256，不符即丢弃，不注册。目录中已有同名镜像时重新校验后复用。
2. 用 `wsl --import` 在所选目录下注册 `AgentHarbor-Lab`（WSL 2）。已有同名发行版或同名子目录时停止，不覆盖、不改名接管。
3. 以 root 在其中运行[固定配置脚本](../tools/wsl_prepare.py)：从 Ubuntu 快照 `20261201T000000Z` 安装 `docker.io`、`docker-compose-v2`、`python3`、`curl`，创建无密码登录、无 sudo、属于 `docker` 组的普通用户 `harbor`，启用 systemd 管理的 Docker，并写入关闭 Windows 磁盘挂载与互操作的 `/etc/wsl.conf`。日志留在客机 `/var/log/agent-harbor-provision.log`。
4. 停止该发行版，使设置生效。完成后用「View lab environment status」应显示已停止；新建工作区时勾选「Allow wake this time」。

前提为 Windows 10 22H2 / 11 x64，已启用 WSL 2。缺少 WSL 时先走[系统安装步骤](#没有-wsl-时)。专用环境准备不使用 Docker Desktop、不改动其他发行版。若此前没有任何发行版，`AgentHarbor-Lab` 可能成为默认发行版。命令行等价：

```powershell
py -3 -B tools/windows_workspace.py prepare-guest --folder D:\Labs --confirm
```

`ok=true`、`registered=true`、`provisioned=true` 同时出现才表示完成。`provision_failed` 表示已注册但配置未完成，常见原因是 WSL 内无法联网；确认原任务结束后可执行 `wsl --unregister AgentHarbor-Lab`（会删除该环境全部数据）再重新准备，启动器不会自动注销。2026-12-15 在 Linux 上以 apt 3.0.4（非镜像自带的 2.7.14）用私有状态目录对 Ubuntu noble 源设置同一快照：apt 自动改用 `snapshot.ubuntu.com/ubuntu/20261201T000000Z`，`docker.io` 与 `docker-compose-v2` 的候选版本分别为 29.1.3 与 2.40.3，与独立 Ubuntu 主机验收版本一致；镜像固定摘要已对照 Canonical 的 SHA256SUMS。该流程已有模拟测试，尚未在 Windows 实机验收，结果请按[验收指南](ACCEPTANCE.md#windows-x64)记录。

## 手动导入专用环境（命令行实验）

已用其他方式准备好可信根文件系统时可选用此路径；一般用户请使用上一节。


仅供已安装 WSL 2 且没有 `AgentHarbor-Lab` 的测试机。需要自行准备**可信、无个人资料、已配置好引擎的 Ubuntu 24.04 x64 根文件系统**和从独立可信渠道取得的 SHA-256。此路径不下载镜像。它不是桌面离线包，也不是源码 ZIP。未知来源的系统镜像即使摘要匹配也不要使用。

先只读检查普通未压缩 `.tar`（最多 8 GiB）。检查覆盖系统版本、普通用户、部分 x64 可执行文件和 `etc/wsl.conf`；要求 `boot.systemd=true`、`user.default` 指向普通用户、`automount.enabled=false`、`automount.mountFsTab=false`、`interop.enabled=false` 和 `interop.appendWindowsPath=false`，不接受其他设置。不能据此证明镜像安全、Docker 可用或网络隔离。

```powershell
$digest = Read-Host '可信的 SHA-256'
py -3 -B tools/wsl_image.py D:\images\rootfs.tar --sha256 $digest
```

核对 `ok=true` 后，由用户单独授权以下注册操作。选择项目外、仅自己可写的本地固定磁盘目录，预留两倍镜像大小加 10 GiB。注册会持久创建 `D:\Labs\AgentHarbor-Lab` 和同名 WSL 2 发行版；如果此前没有发行版，请注意首次注册可能影响默认环境。不要并行操作 WSL。

```powershell
py -3 -B tools/windows_workspace.py import-guest --image D:\images\rootfs.tar --sha256 $digest --folder D:\Labs --confirm
```

工具重新校验临时副本，不覆盖现有目录或同名发行版。`registered=true` 仅表示注册后清单匹配，未进入客机或启动桌面。`attempted=true` 且失败时可能已有残留，先核对任务、目录和 WSL 清单，勿重试、注销或删除。当前仅有合成镜像和模拟注册测试，未在 Windows 实机验证。

## 专用环境与按需唤醒

先在「Diagnostics and temporary preview」选择「View lab environment status」。准备离线包不要求安装 WSL。要运行桌面，请按结果选择：

| 状态 | 下一步 |
| --- | --- |
| `wsl_missing` | 先在 Windows 中启用 WSL 2（启动器不安装系统功能），再刷新。 |
| `dedicated_guest_missing` | 选择[「Prepare dedicated environment」](#准备专用环境)创建 `AgentHarbor-Lab`。不使用默认发行版，不要改名接管日常环境。已有可信专用镜像时也可[手动导入](#手动导入专用环境命令行实验)。 |
| `guest=running` | 依次确认「Check lab environment」「Check dedicated engine」，处理未通过项。无需勾选唤醒。 |
| `guest=stopped` | 如果确认这是自己准备的可信专用环境，可在新建或重开时勾选「Allow wake this time」，并在单独弹窗确认。否则保持停止。 |

专用环境清单：唯一且精确命名的 `AgentHarbor-Lab`，WSL 2、Ubuntu 24.04 x86_64、ext4 根目录、至少 10 GiB 可用空间；默认普通用户、Python 3.10+、curl、systemd。不能共享 Windows 目录、互操作入口或 Docker Desktop 套接字。需要随专用环境就绪的独立本地 Docker Engine、Compose 和空引擎。请勿为通过检查放宽权限或隔离。具体限制见[检查范围](#检查范围)。

唤醒默认关闭，仅供持久工作区使用。离线交互终端示例：`py -3 tools/windows_workspace.py resume --folder D:\harbor-amd64 --wake --confirm`。仅在初检和启动前复查都确认已停止时发起唤醒。进入客机可能运行其启动服务。启动进程等待 Docker 服务就绪（约 45 秒），不主动安装或启动服务。客机和 Windows 端复查通过后才发送身份摘要；模板、镜像和代理设置还需通过后续检查。处于 `wake` 阶段的失败可能已经启动了客机，先查看状态，不自动重试。停机只结束桌面会话，不强制终止发行版或其他 WSL 任务。此路径目前只有模拟测试，未实机验收。

## 离线工作区

与两分钟预览不同，这个实验会在专用客机内保留文件和桌面设置。**仅使用合成数据，不要登录或保存重要资料。** 不接收真实代理配置，不提供外网或内部 Chrome；代理目标指向容器自身回环，不回退到宿主网络。仅在可信单用户机器上使用，其他本机用户也可能连接回环端口。

1. 使用已运行或单独授权唤醒的 `AgentHarbor-Lab`、空白专用引擎、空闲的回环 3001 端口和项目外的 amd64 离线包。用户主目录须在 `/home` 下、属于当前用户、与根目录同一文件系统，且不可由组或其他用户写入。不要并行运行其他引擎任务。
2. 首次选「New offline workspace」。就绪后点「Open desktop」，使用[独立浏览器窗口](#独立浏览器窗口)。关闭窗口不会停机。
3. 保存文件后选择「Stop and keep」。等待停机确认，再关闭管理窗口。停机会结束运行中的应用并移除本次容器和镜像，不保留进程或容器内未写入 `/config` 的内容。不会关闭整个 WSL。
4. 下次选择「Reopen offline workspace」，使用同版源码和离线包。默认每次启动重新传输底座，也可[选择缓存](#底座缓存)。每次都会重新检查本机 HTTPS 和隔离。只重开自己信任的桌面，保存的启动程序可能随桌面运行。

交互式终端也可选择以下一条，启动后按回车停机。不可用管道代替终端。

```powershell
py -3 tools/windows_workspace.py create --folder D:\harbor-amd64 --confirm
py -3 tools/windows_workspace.py resume --folder D:\harbor-amd64 --confirm
```

`ok=true`、`session.stopped=true`、`session.retained=true` 只表示本次停机清理及目录身份核对成功，不验证每个文件。`deployment=false` 仍表示没有安装常驻服务。每个专用用户仅一个 `~/.agent-harbor-lab`，`webtop-data` 保存桌面，`identity.json` 记录模板摘要、用户及目录身份，不是防篡改签名。删除发行版会丢失数据。未提供迁移、升级或自动修复。

如遇 `session_unconfirmed`、中断或目录不匹配，先核对原任务、端口、引擎与保留目录。首次就绪前中断可能留下没有身份记录的目录；工具拒绝覆盖或接管。不要删除记录、自动重试或批量清理。

## 底座缓存

「Workspaces」页第二步可选底座来源。仅影响持久工作区，不影响临时预览和诊断。缓存以专用客机用户为单位，离线和联网桌面可复用同一份公开制品，不共享桌面数据。

| 选项 | 用途 |
| --- | --- |
| 每次传输（默认） | 从 Windows 目录校验并传输。不会读取、覆盖或清除已有缓存。 |
| 传输并缓存 | 新建或重开时传输，在客机 `~/.agent-harbor-base-amd64` 保留约 1.12 GB 公开底座。已有缓存必须通过校验，不覆盖。 |
| 从缓存重开 | 仅用于重开。无需选择 Windows 离线目录，仍传输并校验同版公开模板，在客机重新校验镜像和防火墙依赖。 |

缓存不包括 Chrome 安装包、桌面目录和密钥，也不会挂入桌面。联网工作区仍须每次填写代理。停机时仍会移除引擎中的容器和镜像，重开仍需要导入镜像和启动服务。保留原始离线包；缓存不是备份。缓存缺失、损坏或占用时停止，不自动下载或改用其他来源。确认上次任务已经结束后，可改选「Transfer each time」。即使后续启动失败，已写好的缓存也可能保留。

命令行示例（仅离线工作区，分别执行，按回车停机）：

```powershell
py -3 tools/windows_workspace.py create --folder D:\harbor-amd64 --cache save --confirm
py -3 tools/windows_workspace.py resume --cache reuse --confirm
```

已有工作区也可以用 `resume --folder DIRECTORY --cache save --confirm` 准备缓存。成功复用时 `session.cache=reuse`、`session.files=0`、`session.bytes=0`，计数只统计离线制品，不包括模板和会话消息。

## 启动进度与排错

启动中断或忘记上次创建结果时，先确认原任务结束，再在「Diagnostics and temporary preview」选择「Recovery check」，或单独授权 `py -3 tools/windows_workspace.py recovery --confirm`。仅在专用客机及空引擎检查通过时查看两个目录的身份记录，不传离线包或代理设置，不启动桌面，不修复或清理文件。可能唤醒 WSL。

读取 `recovery.offline` 和 `recovery.connected`：`missing` 只表示当前用户下未找到，确认首次使用才新建；`templates_match` 表示离线记录与当前模板匹配；`identity_present` 仅表示联网目录与记录结构匹配，不能证明版本或出口参数正确。后两者都需用户确认来源可信再重开。`profile_unsafe` 或 `profile_unconfirmed` 时保留现场；`recovery_unconfirmed` 时先检查原窗口、引擎和用户权限。结果是即时观察，不检查缓存、端口、应用或账号，不授权自动重试。

新建或重开会先校验本机离线包（缓存重开除外）。传输前只发送工作区身份摘要，不包含密钥；联网模式把非密钥配置也计入摘要。客机会先检查空引擎、客机回环端口和目录身份。下列拒绝发生在传输模板、镜像和密钥之前：

| 错误 | 建议 |
| --- | --- |
| `session_busy` | 同一客机用户的持久工作区从预检到停机清理互斥。请返回原窗口等待，不要并行操作引擎。 |
| `profile_missing` | 确认专用用户和工作区类型。离线和联网目录不互通，只有首次使用才新建。 |
| `profile_exists` | 已有匹配的工作区，不覆盖。确认来源可信后选择重开。 |
| `profile_unsafe` | 检查目录归属、权限、挂载或符号链接，不接管其他目录。 |
| `profile_unconfirmed` | 核对首次使用的源码版本、原非密钥配置和目录身份记录；首次中断也可能导致记录缺失。不要重写记录。 |
| `engine_not_empty` / `port_unavailable` | 查看已有任务和客机端口占用，不停止无关服务，不改防火墙。 |

开始传输后仍会复查引擎和工作区。窗口显示当前阶段；离线命令行的进度写到标准错误，最终 JSON 写到标准输出。`session_unconfirmed` 的 `stage` 是最后进入的阶段，不是根因或清理成功证明。

- `engine`、`bundle`、`preflight`、`transfer`：检查专用环境、离线包、可用空间和传输状态。
- `templates`、`cache`：检查同版源码、客机缓存目录及空间，不要为了通过校验而改写制品。
- `configuration`、`images`、`isolation`：检查时区及代理参数、镜像导入、桌面和防火墙。不能放宽隔离策略。
- `chrome`、`egress`、`window`：分别核对安装与策略、代理和隧道 DNS、内部窗口。只用于联网工作区，不能证明登录成功。
- `https`、`running`、`stop`：核对本机回环证书、会话是否意外断开、是否完成停机。未确认前不要重复启动。

## 独立浏览器窗口

在离线或联网工作区启动后，点「Open desktop」。程序重新核对会话和 `https://127.0.0.1:3001/` 的证书，再用系统安装的 Edge 或 Chrome 打开独立窗口。关闭后可再次点击。未检测到浏览器或证书变化时不会回退到个人浏览器。命令行入口和两分钟预览不启用此窗口。

此窗口只用于查看桌面，不是工作区内的 Chrome。每次使用新的临时浏览器目录，不加载日常用户配置。仅对本次已核对的服务器公钥设置浏览器证书例外，不改系统信任，不关闭全部证书验证。公钥例外适用于这个浏览器进程，并非只限某个网址；不要在其中浏览其他网站、登录或安装扩展。若浏览器仍提示证书异常，请停止。请在停机前关闭独立窗口，浏览器进程退出后程序清理临时目录；强制退出可能残留文件。

## 联网工作区实验

只在图形窗口开放，和离线工作区使用不同目录，不会把离线桌面切换到联网模式。沿用离线工作区的专用客机、空引擎、可信单用户环境及端口要求。**尚未完成 Windows 实机验收。不要登录账号、传入私人文件或跳过证书警告。**

1. 选择「New connected workspace」及完整 amd64 离线包。自行填写兼容的 `2022-blake3-aes-128-gcm` 代理 IPv4、TCP 端口（不能为 53）、16 字节 Base64 密钥、隧道 DNS IPv4 和 TCP 端口、显示时区及可选的预期公网 IPv4。不附送代理，不提供本机直连模式。
2. 选择「Confirm network check and start」会进入专用客机、加载桌面、安装内部 Chrome，并通过代理向 `api.ipify.org` 查询公网 IPv4。还会尝试直连 `1.1.1.1:443`，只有超时且观察到防火墙丢包计数增加才通过。不要把该地址和端口组合用作代理。检查可能产生公网流量，若不能接受请取消。检查失败不会自动切换出口。
3. 程序检查 Chrome 版本、安装标记及代理策略文件，出口检查通过后请求打开内部 Chrome。看到首次启动提示不等于已接受条款。内部 Chrome 未启用进程沙箱；窗口和公网探测结果不能证明浏览器登录、全部流量或后续出口始终正常。
4. 点「Open desktop」。遇证书警告请停止，不修改系统信任。保存并关闭独立窗口后选「Stop and keep」。下次选择「Reopen connected workspace」，使用同版模板和相同非密钥参数，重新输入密钥。重开会加载保存的启动程序并复用 Chrome，不重装或自动升级。仅打开自己信任的工作区。

联网桌面在专用客机的 `~/.agent-harbor-connected/webtop-data`。身份记录绑定目录、模板和非密钥配置摘要，允许轮换密钥，不支持更换代理地址或迁移。密钥经标准输入传递，不放入命令行或身份记录。运行时 `.env` 和 sing-box 配置以私有文件临时存放于客机 `/var/tmp`，正常停机时删除；异常中断可能残留。不要把日志、配置或桌面目录发给他人。

安装完成后即记录目录身份，所以首次出口检查失败也可能已经保留工作区。先核对原任务、引擎和目录状态；确认已停机且身份记录完整后才选择重开。不要重复新建、覆盖目录或绕过检查。

## 临时桌面预览

仅使用可信、已运行的 `AgentHarbor-Lab`。需要无容器和镜像的专用引擎、空闲的本机及客机回环 3001 端口和 amd64 离线目录。请勿与其他任务并行操作引擎。以下两个按钮是独立操作，选择其一即可：

- **Check temporary desktop**：确认后传入公开模板、镜像与防火墙依赖，离线启动临时 Webtop、sing-box 和防火墙。检查隔离、桌面就绪、本机 HTTPS 证书与 Selkies 页面，不打开浏览器。就绪约 20 秒后开始清理。
- **2-minute browser preview**：执行同样的检查，成功后请求默认浏览器打开 `https://127.0.0.1:3001/`。从客机报告就绪起约 120 秒后清理。窗口关闭不会提前停止客机任务。请等管理窗口报告结束后关闭预览标签页。

这是一次性空白桌面，**不要登录、上传文件、粘贴敏感信息或保留工作**。只用合成配置，代理目标指向容器网络自身的回环，不提供外网或应用登录。不会导入 Chrome 安装包。程序只在专用通道取得的证书摘要与本机连接匹配后发送页面请求，不修改系统信任。默认浏览器会独立验证证书；若出现警告请停止，不添加证书例外。所有本机用户可能访问回环端口，只在可信的单用户环境使用。

`desktop_trial.desktop=true`、`desktop_trial.cleaned=true` 和 `ok=true` 同时出现才表示程序检查及清理通过，`deployment=false` 仍然适用。此结果不证明浏览器已显示视频或能操作键鼠。`desktop_unconfirmed` 时先检查实际任务、引擎、临时目录和端口，勿自动重试或清空引擎。强制退出可能留下临时文件、容器、镜像或网络。

### 测试内部 Chrome

这是独立于上述两个按钮的离线检查。选择「Test internal Chrome」，确认后将完整 amd64 包传入空白专用环境，在临时桌面中以普通用户安装并启动 Chrome。不打开 Windows 浏览器，也不需要主机安装 Chrome。命令行等价操作：

```powershell
py -3 tools/windows_workspace.py desktop --folder D:\harbor-amd64 --confirm --chrome
```

此模式与 `--preview`、`--interaction` 互斥。除了临时桌面检查和清理通过，还要求离线层、安装版本和托管代理策略文件匹配，并检测到以下状态之一：

- `desktop_trial.chrome=awaiting_consent`：检测到首次启动提示，程序不接受条款，随后清理。不是可登录状态。
- `desktop_trial.chrome=window`：检测到 Chrome 窗口，没有检测到已知首次启动提示。不能据此推断条款状态、代理连通性或邮箱验证成功。

Chrome 进程沙箱未启用，仅限空白测试环境。没有公网出口，不要登录或保存资料。若 PRoot 无法运行，停止并核对环境，不放宽容器权限。无论结果如何，均不保留安装。

### 可选：开发者交互验收

仅在明确同意自动启动浏览器、发送模拟输入和传输合成文件后，单独运行：

```powershell
py -3 tools/windows_workspace.py desktop --folder D:\harbor-amd64 --confirm --interaction
```

沿用临时桌面的前提，不能与 `--preview` 同用。仅此模式额外需要 Windows 主机上的 Node.js、可由测试脚本加载的 `playwright` 模块和 Google Chrome；不自动安装。它使用临时无头浏览器、固定本次证书公钥和模拟剪贴板，不使用个人浏览器配置，不修改系统证书信任。这里的 Chrome 是桌面查看器，不是工作区内用于邮箱验证的 Chrome。

程序检查视频帧、鼠标点击、英文与模拟中文输入、工具栏剪贴板、中文文件名上传及下载。关闭浏览器上下文后，客机处理合成文件，再用两倍像素密度重连并核对原文件和结果摘要。除普通检查的成功字段外，还须 `desktop_trial.interaction=true`。这不验证系统输入法、真实剪贴板、持久安装或账号登录。

## Agent 操作约定

在 Windows 终端、源码包根目录运行。下载、进入客机、连接引擎、临时传输、回环测试、容器测试与共享防火墙测试须按操作分别取得授权；不要按下列顺序自动批量执行。

```powershell
py -3 tools/probe_host.py
py -3 tools/bundle_check.py --arch amd64 --plan D:\harbor-amd64
py -3 tools/windows_workspace.py verify --folder D:\harbor-amd64
py -3 tools/windows_workspace.py download --folder D:\harbor-amd64 --confirm
py -3 tools/windows_workspace.py status
py -3 tools/windows_workspace.py probe --confirm
py -3 tools/windows_workspace.py engine --confirm
py -3 tools/windows_workspace.py trial --folder D:\harbor-amd64 --confirm
py -3 tools/windows_workspace.py loopback --confirm
py -3 tools/windows_workspace.py container --folder D:\harbor-amd64 --confirm
py -3 tools/windows_workspace.py firewall --folder D:\harbor-amd64 --confirm
py -3 tools/windows_workspace.py egress-lab --folder D:\harbor-amd64 --confirm
py -3 tools/windows_workspace.py desktop --folder D:\harbor-amd64 --confirm
py -3 tools/windows_workspace.py desktop --folder D:\harbor-amd64 --confirm --preview
```

读取 JSON，始终以 `deployment=false` 为准。`status` 只观察，`guest=stopped` 不等于错误；`probe` 不连接引擎，`next=ask_before_engine` 表示应另行询问。`engine_checked=true` 表示获得了引擎结果，不表示所有检查通过。`engine_unconfirmed` 表示无法确认服务、套接字或只读响应。`trial` 成功时返回 `ok=true` 和 `trial.files`、`trial.bytes`。失败时不要自行启动或安装组件。`next=manual_validation` 不是安装授权。默认 Linux 安装器在检测到 WSL 时拒绝创建、安装、启动及更新；保留静态验证、能力查询及已有工作站的状态查询和停机。

`bundle_check.py --plan` 是独立的[只读下载估算](INSTALL.md#离线镜像安装)，不能替代 `verify`。`loopback` 须同时返回 `ok=true` 和 `loopback=true`，只确认本次 Windows → 客机回环连接。`loopback_unconfirmed` 表示未能确认目标、响应或进程正常结束。先检查端口占用和 WSL 本机回环转发，不要切换到客机网卡地址、开放防火墙或自动重试。2026-12-15 在 Mac 以两个 Python 进程和临时回环端口验证了数据核对和监听退出；不是 Windows 实测，不证明 Docker 端口发布、浏览器 HTTPS、局域网隔离或应用出口。

`container` 只有 `ok=true`、`container=true`、`cleaned=true` 同时出现才表示通过。`engine_not_empty` 表示导入前发现已有制品。`container_unconfirmed` 包括超时、导入失败、隔离检查失败或清理未确认。中断可能留下测试容器、`agent-harbor/trial` 镜像或引擎缓存；请先人工确认运行状态，不要自动重试或批量删除。

`firewall` 需同时返回 `ok=true`、`firewall=true`、`loopback=true`、`cleaned=true`。`firewall_unconfirmed` 表示构建、规则、监听、连接或清理至少一项未确认。请检查实验环境和端口，不要自动重试或批量清理。成功也不代表真实代理、隧道 DNS、桌面 HTTPS 或局域网不可达已经验收。

`egress-lab` 需要额外授权，成功时 `ok=true`、`egress_lab.cleaned=true`，`egress_lab.phases` 依次为 `baseline`、`dns-down`、`dns-restored`、`proxy-down`、`proxy-restored`、`client-down`、`client-restored`。DNS 停止后域名请求应失败，代理访问 IP 仍可用；服务端或客户端停止时两者均应失败。每阶段核对 HTTP 直连、TCP/UDP DNS、内置 DNS 的阻断计数。清理后核对容器、镜像和网络清单。`egress_lab_unconfirmed` 表示未确认演练或清理完成，可能有残留资源或 `/var/tmp/.harbor-egress-` 临时目录。先检查任务、空间和专用引擎，不自动重试或批量删除。

## 检查范围

引擎检查要求本机 systemd 的 `docker.service` 正在运行，`/run/docker.sock` 由 root 持有，无其他用户权限，连接对端为对应的 dockerd 或经核对的 systemd 监听单元。只通过该连接读取 `/v1.47/info`，提取架构、内核匹配、默认数据路径、容器计数和内置 seccomp 标识等布尔值。Compose 使用固定客户端和独立环境查询版本。不会把完整引擎响应、代理信息、系统路径或发行版清单返回窗口。非默认布局、缺少访问权限或不兼容的接口可能导致检查失败；不要开放套接字权限、使用 sudo 或切换共享引擎。

2026-12-14 在 Mac 的独立 Ubuntu 24.04 ARM64 客机上进行组件验证。默认入口正确拒绝非 WSL、非 x64 环境。在同一空客机内分别调用底层组件：Docker 29.5.2 的架构检查为假，其余五项引擎检查为真；通过已核验的 SSH 管道传输 35 个 amd64 文件（1757438387 字节），落盘摘要匹配，截断和损坏数据均被拒绝，未残留临时目录或创建容器。已删除测试客机。此测试未使用 Windows、WSL 传输通道或真实 Windows 窗口，不代表端到端通过。

2026-12-15 在 Mac 上从已验证的 amd64 包生成 3,809,280 字节的 Alpine 测试归档。另在空白 Ubuntu ARM64 客机上用固定 ARM64 Alpine 镜像直接调用同一容器测试函数，实际导入、运行时限制和清理通过，复查容器及镜像清单为空，客机已删除。该客机的 x64 引擎检查为假；未通过 Windows 或 WSL 入口运行，不能替代 amd64 实机验证。

2026-12-15 在另一个空白 ARM64 客机中用同版防火墙脚本及 ARM64 制品运行共享网络测试。规则、容器网络命名空间、TCP 53 拒绝计数、回环随机数据比对、容器和镜像清理均通过。Mac 经临时 SSH 回环转发连接 Docker 发布端口，不是 WSL 的本机转发。测试客机已删除。

2026-12-15 在独立 Ubuntu ARM64 客机上测试出口演练组件。经 SSH 传入公开模板和 34 个 ARM64 底座文件（1,085,281,836 字节）。使用实际防火墙、sing-box 和 Webtop 镜像完成七阶段演练，复查容器、镜像、网络及临时目录清理后删除客机。该机器不满足 x64 条件，使用的是底层演练函数，不是 Windows 或 WSL 端到端测试。没有公网、真实密钥或登录测试。

2026-12-15 在独立 Ubuntu ARM64 客机中传入桌面模板和 34 个 ARM64 制品，实际启动三项服务并通过本地隔离检查。Mac 经 SSH 回环转发比对证书并收到 HTTP 200 和 Selkies 页面标记。检查结束后确认容器、镜像、网络和临时目录清理，已删除客机。未打开浏览器，此次不是 Windows、WSL 或 amd64 运行验收。

2026-12-15 在另一台临时 Ubuntu ARM64 客机上，经 Mac SSH 回环和本机无头 Chrome 验证交互流程。首次视频 1280×800，重连 2048×1536，1,048,832 字节样本和处理结果核对通过。已确认清理并删除客机。使用 ARM64 底层函数，不含 Windows 启动器、WSL 转发或 amd64 实机验证。

2026-12-15 在 Mac 上用独立进程传输并校验完整 amd64 包（35 个文件，1,757,438,387 字节），用实际安装器接收并重新核对 639,114,820 字节的 Chrome 层。只读核对包内 `google-chrome-stable` 版本为 `157.0.8103.78-1`。已清理临时目录。未执行 amd64 安装、启动或登录；窗口与清理回执仅有模拟测试。

2026-12-15 在 Mac 新建临时 Ubuntu ARM64 客机，分两次传入底座并启动桌面。首次以 `abc` 写入项目文件和 `/config` 设置样本，停机清空引擎后重开，读回两项内容。两次均核对回环 HTTPS 和清理回执，最后删除客机。使用 SSH 和 ARM64 独立项目挂载，不是 Windows、WSL 或 amd64 实测。随后调整的首次就绪前身份写入、断开和目录替换拒绝仅通过本机单元测试。

2026-12-15 在 Mac 使用合成配置验证输入限制、就绪握手、代理与 DNS 配置渲染、独立目录、密钥轮换和变更代理地址拒绝。模拟引擎及应用回执测试了出口证据缺失时停止启动 Chrome、重开不重装、停机回执检查。未使用真实代理或账号，未在 Windows 上启动联网工作区。

2026-12-15 在 Mac 上用临时自签名 HTTPS 服务和无头 Chrome 检查独立查看器。公钥摘要与 OpenSSL 一致；公钥匹配时服务收到页面请求，错误公钥时未收到 HTTP 请求。替换证书时启动前的完整证书核对拒绝连接。未验证 Windows Edge、图形窗口或实际 WSL 转发。

2026-12-15 在 Mac 的临时 Git 目录开启 `core.autocrlf=true`，检出过滤结果与当次全部 210 个交付文件逐字节一致。中文路径 ZIP 解压后核对了非 Windows 拒绝及修改模板后的摘要拒绝；另以本机 Tk 隐藏窗口检查初始禁用状态和两个标签页。未执行 Windows 命令解释器或实机窗口。

2026-12-15 在 Mac 的另一台临时 Ubuntu ARM64 客机上复核启动进度。重开不存在的目录返回 `profile_missing`，重复创建返回 `profile_exists`，两次均只发送身份摘要，没有传输模板或镜像。正常创建和重开各传入 34 个 ARM64 制品，依次收到 `images`、`isolation`、`https`，本机证书与页面检查通过。首次以 `abc` 写入的项目样本在重开时读回，两次停机均确认保留目录、清空引擎，随后删除客机。使用 SSH 和 ARM64 底层组件，不包括 WSL、真实联网或账号验收。

2026-12-15 在 Mac 用完整 amd64 包测试缓存：35 个文件中只保留 34 个底座文件（1,118,323,567 字节），不含 Chrome。复用通过离线校验，篡改临时副本后拒绝复用。未运行 amd64 镜像。

同日在临时 Ubuntu ARM64 客机用 SSH 验证：实际监听 3001 时拒绝启动，连接关闭后可启动。首次传入 34 个文件（1,085,281,836 字节），停止后立即从缓存重开，离线制品传输为 0 字节，读回项目样本。两次回环 HTTPS 检查通过，停机后引擎均为空，已删除客机。两次从会话开始到 HTTPS 阶段分别约 33 秒和 37 秒，不含客机初始化；本次仅证实减少传输，未证实启动提速。不是 Windows 或 WSL 实测。

## 仍需验证

- 用真实 Windows x64 机器核对窗口、WSL 输出格式、停机观察、发行版选择、中文路径及磁盘占用。模拟测试并不能替代实机。
- 内核标识、挂载类型、互操作标志和服务身份是初筛，不能证明 Windows 文件完全不可见、引擎完全独占或网络隔离。
- 在专用环境分别验证用户权限、引擎及 Compose、离线导入、回环发布、共享防火墙命名空间、隧道 DNS 与失效阻断，再验证浏览器入口、文件往返、重连、休眠和恢复。通过前不得将 Windows 列为正式安装平台。
