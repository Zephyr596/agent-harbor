# ARM64 原生工作空间实验

只在全新的专用 Ubuntu 24.04 ARM64 测试客机使用。Mac 本机入口通过虚拟化运行该客机，不是 macOS 原生应用安装器，不改变默认 amd64 发行路径。无需公开桌面、Tailscale 或远程服务器。不要在现有工作站、多人主机或生产账号上测试。已验证项和限制见[实验记录](../validation/APPLE-SILICON.md)。

## Mac 本机入口

适用于 Apple Silicon Mac 普通用户，要求 Python 3.10+、Colima 0.10.3、Docker CLI、系统 SSH，除离线包外至少预留 16 GiB 可用磁盘。**应用和镜像可以离线导入，Colima 首次准备客机系统仍可能访问网络**。只在信任本机和 Colima 的环境使用。

首次使用时如果只缺 Colima 或 Docker CLI（也可同时缺少），可选「Prepare missing tools with Homebrew」。需要已有可信的 `/opt/homebrew/bin/brew`，不会替你安装 Homebrew、Python、Docker Desktop 或启动常驻服务。

1. 「Agree and query」允许 Homebrew 通过 Mac 网络读取软件信息并写入缓存。仅接受 `homebrew/core`，目标工具已有安装记录时不接管；若缺少 Colima 但查询到的稳定版本不是 0.10.3，停止安装。没有兼容版本时请使用已有的专用兼容环境，不要强制降级日常工具。
2. 核对列出的工具和版本，只有点「Agree and install」才会复查并请求 Homebrew 安装。安装可能更改共享依赖、命令链接和本机缓存。查询不是锁定软件源的保证，实际安装由 Homebrew 处理。不能接受这些变化时取消，手动准备后刷新。
3. 安装后重新检查本机依赖和 Colima 版本，不自动创建客机。若结果未确认，先核对原进程和本机工具，不自动重试或卸载。工具查询、安装、下载离线包和创建客机分别授权。该入口已模拟测试查询、取消、版本变化与失败分支，尚未在空白 Mac 上实际安装依赖。

双击 [Harbor.command](../mac/Harbor.command)。图形入口先检查 Python 3.10+ 和 ARM64 架构。首次使用窗口检查工具入口、Colima 版本和创建所需空间。`colima_incompatible` 表示与已验证的 0.10.3 不符，`colima_unconfirmed` 表示版本查询失败或超时。请核对启动器能找到的工具，不要为了试用而覆盖日常环境。能读取版本不代表客机或引擎已就绪。可先准备文件，不需要填写代理或启动客机：

- **没有离线包**：选「Download or complete offline bundle」，选择项目外独立空目录，点「Check download size」。查看缺少的组件与预计下载量，再点「Agree and download」。完整包约 1.4 GB，包括 Chrome、Claude 和钥匙串依赖。这里使用的是准备机网络，不是工作空间的应用出口。若中断，请等原进程结束再选同一目录；不要混入其他架构文件。
- **已有离线包**：选「Verify existing offline bundle」，只读检查完整 ARM64 桌面包，不联网。仓库访问超时时，也可在其他机器[准备与校验](#准备与启动)后拷贝到本机。
- 校验通过后，当前窗口记住目录，关闭后不保留路径。真正创建前会再次核验。手动更换目录可重新选择「Verify existing offline bundle」。

1. 选择「Create workspace」并点「Run」。未预先校验时先选择离线包目录，再填写代理 IPv4、TCP 端口和密钥，核对隧道 DNS、桌面时区及可选的预期出口 IP，点「Create and open」。取消选择或取消表单不会创建客机。专用客机使用 3 CPU、4 GiB 内存，系统盘与数据盘容量分别为 26、28 GiB，实际占用可能随使用增长。
2. 后续双击同一入口，选择「Open browser desktop」才会启动已有客机、检查桌面、连接面板，再请求系统浏览器打开本机入口。保持启动窗口开启。点击「Open Claude」后，在 Mac 系统密码窗口创建或解锁工作空间钥匙串，不在网页输入。桌面使用自签名证书，工具在打开前比对隧道和客机证书，不修改系统信任。遇到异常证书不要继续。
3. 关闭网页不会停止工作空间。「Desktop connected」窗口可重新打开浏览器桌面，重新打开前会复核本机证书。要收回资源，先保存并正常退出应用，点「Disconnect」并确认。启动器仍有应用任务时会拒绝断开。断开后回到管理窗口，选择「Stop workspace」并确认才会停机，资料保留。不要删除 `~/.agent-harbor-mac` 或手工替换客机配置。

如果默认浏览器提示证书警告，关闭该标签页，不要跳过警告。可在「Desktop connected」选择「Open desktop in a separate Chrome window」。需要本机 `/Applications` 下的 Google Chrome。启动器会重新核对会话和证书，使用临时配置目录，只为已核对的公钥设置本次浏览器进程的证书例外，不修改系统信任。该例外不是按网址限定的；窗口只用来查看桌面，不要在其中浏览其他网站或登录。它不是工作空间内的 Chrome。断开连接前先关闭该窗口，浏览器进程退出后清理临时目录；强制退出可能留下文件。

首次配置使用 macOS 系统控件，不在浏览器中收集密钥。只支持 `2022-blake3-aes-128-gcm`，密钥是 16 字节数据的 Base64 编码。启动器在本机校验配置，通过已验证的 SSH 会话标准输入交给客机初始化，不把密钥写入启动参数、Mac 状态目录或日志。客机仍会把代理配置保存在私有文件中。请勿通过聊天发送密钥。

**可选：本地构建无终端入口。** 从可信源码根目录执行以下任一命令，输出目录须在源码外，已有同名产物时拒绝覆盖：

```sh
python3 tools/build_mac_app.py "$HOME/Desktop"
python3 tools/build_mac_app.py "$HOME/Desktop" --dmg
```

使用 DMG 时，打开后将 `Agent Harbor.app` 拖入「应用程序」再启动。应用内含构建时校验过的项目副本，使用同一份 Mac 工作空间状态；Python、Colima、Docker 和离线镜像仍需单独准备。应用没有开发者签名或公证，仅供可信源码的本地测试。首次创建可能耗时数分钟；若需查看详细进度，可使用 `.command` 入口，勿同时启动两份。删除此应用不会停止或删除客机。

可选终端入口（在项目根目录运行）：

```sh
mac/Harbor.command create --offline /absolute/path/to/arm64-bundle
mac/Harbor.command status
mac/Harbor.command resources --samples 5
mac/Harbor.command open --no-browser --port 33093
mac/Harbor.command stop
```

无参数启动等同于 `mac/Harbor.command dashboard`。`.command` 方式需保留启动终端，但无需在终端输入退出指令。窗口不常驻、不开放管理端口；刷新不启动客机，不探测公网。桌面就绪后，可选「Check independent egress」并确认，结果只代表这一次检查，刷新即清除。仅在管理窗口内使用「Disconnect」，不要强制退出进程。

「Copy redacted diagnostics」只把窗口的状态枚举与占用标识等放入系统剪贴板，不上传。`mac/Harbor.command diagnose` 输出同格式 JSON，不含 IP、路径、身份、日志或凭据，不读取账号登录状态。`unverified` 包括无法连接、缺少依赖或证据不足；命令成功输出并不表示检查通过。诊断是快照，网络变化或唤醒后请重新检查。

跳过管理窗口可用 `mac/Harbor.command open --setup-dialog`。显式运行 `open` 不带 `--setup-dialog` 可使用原有终端向导和终端解锁。两者已有工作空间时均直接检查并打开，不重新收集或覆盖配置。安装进度和退出操作仍在启动终端。旧版客机没有密码窗口协议时请显式使用 `open`，不自动迁移或回退。

`create` 只创建并安装，不打开页面。首次配置可用 `create` 或 `resume` 的 `--stdin` 从安全管道接收 JSON，字段见[安装说明](INSTALL.md)。`status` 的 `vm` 和 `workspace` 分别表示客机与工作空间，服务运行不是登录验收。`open --allow-links` 可显式启用下文的实验入口。

### 应用退出后怎么看

从桌面面板启动 Chrome 或 Claude 后，查看面板提示，或在 Mac 管理窗口刷新诊断。`last_failures` 按应用返回最近一次失败类别，例如 `{"chrome":"package","claude":"cancelled"}`。没有记录不等于启动成功，仍需核对当前窗口和应用状态。参见[分类排查表](TROUBLESHOOTING.md#原生应用启动与退出)。

面板在客机 `.harbor/last-failure-chrome` 和 `.harbor/last-failure-claude` 中各保留至多一个类别（权限 0600），不保存输入、日志、网址或退出历史。面板重新连接后可读取；同一应用的下一次启动请求被接受时清除旧记录。直接从命令行启动不更新这些记录。面板意外退出或记录写入失败时，信息可能缺失或过期。

### 继续首次安装

保留创建时使用的源码归档或本地应用。同一版本号下的不同文件清单也可能不兼容。首次创建在 Mac 私有目录记录清单摘要，不保存离线包路径或密钥。若启动窗口意外关闭，重新打开原版管理窗口或执行 `mac/Harbor.command diagnose`，不要再创建客机。

- `busy=true`：请等待。状态不明、身份未建立或 `installation=version_mismatch` 时不要删除状态目录、复制签名文件或更换客机配置。
- `installation=interrupted`：确认原操作已结束后，选「Continue first install」并确认。会按需启动同一客机，核验身份和模板。未导入时重新选择离线包；已导入时复用并校验客机内完整桌面包。仅在尚无 `.env` 时重新填写代理，不读取旧密钥到 Mac。取消表单不会提交新配置；已唤醒的客机不会自动关闭。
- 安装成功后回到管理窗口，手动打开浏览器桌面并单独检查出口。文件损坏、锁冲突或权限异常时保留现场，不要刷新校验值、换包覆盖或重建。

终端入口：`mac/Harbor.command resume --offline /absolute/path/to/arm64-bundle`。参数指定原版离线包，已完成导入时不会覆盖客机目录。该操作不是版本升级、旧部署接管或备份恢复。出口变更中断使用下文的「Restore previous egress」，不能用首次安装恢复代替。

入口使用随机命名的独立 Colima 配置，不接管默认实例、不共享 Mac 目录，不开启自动端口转发或 SSH 代理转发。首次信任基于本机创建的 Colima 客机；后续以留在客机内的独立签名密钥验证随机挑战和当前 SSH 主机公钥，随后用专用信任记录严格校验 SSH。只转发 `127.0.0.1` 到客机回环桌面。没有安装系统常驻服务。**同一 Mac 上其他本地进程也可能访问回环入口**，不要在多人机器上启用。

### 首次启动和资源检查

创建或打开失败时，管理窗口会显示[本次故障类别](TROUBLESHOOTING.md#mac-打开失败)。除取消和配置校验错误外，启动结果不明确时，窗口只提供刷新和复制脱敏诊断。请先确认原任务已结束，再刷新；不会自动重试。此类别不写入磁盘，也不会出现在之后单独执行的 `diagnose` 中。

本版新建的 ARM64 工作空间不会随 Docker 自动启动，服务异常退出后也不会由 Docker 自动拉起。关闭浏览器只是断开连接，不会停止工作空间。客机关机后要继续使用，请从管理窗口重新打开工作空间。先前运行的应用和未保存的工作不会因此恢复。

首次安装由 Compose 等待防火墙健康。再次启动已有底座时，启动器先检查容器身份、配置和重启策略，再启动防火墙，核对实际回环端口、健康状态和 IPv4/IPv6 出口规则，才启动代理；启动桌面前再次核对。检查失败会停止后续启动，不会强行关闭已运行的服务。请先查看 `mac/Harbor.command diagnose`，不要手动逐个启动容器。旧客机不会因替换 Mac 启动器自动升级；若 `explicit_start_only` 不通过，请保留原环境并先备份，不要单独重建防火墙。此策略不改变 Ubuntu amd64 部署。

仅当本次新建的客机身份已验证、独立 SSH 或 Docker 检查超时，且系统初始化服务已失败，启动器才考虑恢复。必须再次核对身份、配置、Docker 版本、无容器且没有工作空间或导入暂存目录。确认后只重启一次，再做身份和运行环境检查。不会自动重启已有工作空间、重试安装或删除资料。若仍失败，请保留现场，先检查 `status`。

桌面就绪时，在管理窗口或「Desktop connected」选择「View resource usage」。每次手动采样 3 次，显示 CPU 和内存中位数、容器合计内存的样本峰值，并单列运行中的 Chrome 和 Claude。应用中途启停可能导致本次采样失败。不会持续监控；刷新状态会清除结果，「Copy redacted diagnostics」不含这些数值。

也可另开终端执行 `mac/Harbor.command resources --samples 5`，不启动已停止的客机。`workspace` 包括底座及运行中的原生应用；`host` 指 Linux 客机，不是 Mac 整机。两者统计口径不同，不能相加。详见[资源基准](../validation/RESOURCES.md)。

### 更换或恢复独立出口

仅限包含此功能的 ARM64 实验客机。先保存所有工作，正常退出内部应用并在管理窗口断开连接，**保持客机运行**。在管理窗口选择「Change independent egress」。表单不读取旧密钥；端口与 DNS 的预填值来自模板，不是当前配置。填写完整的新配置并确认，时区和用户身份不变。

工具核对工作空间、应用和本地镜像，停止并移除本组容器，再用原有本机镜像重建防火墙、代理和桌面，重新挂载已有的资料目录。不会联网拉镜像、自动测试公网或切换到直连。**桌面内未保存的工作和进程会丢失。** 须另行选择「Check independent egress」，通过后再登录。若代理不可用，可断开后选择「Restore previous egress」，确认后再次重建并核验。

客机私有文件 `.harbor/egress.json` 含上次配置和密钥（权限 0600，未加密），不要复制、上传或手动修改。只保留一份，下一次切换会覆盖它，成功恢复后移除。此记录不能代替备份。`diagnose` 中 `egress_change` 只返回 `none`、`previous`（有上一份）或 `pending`（变更未完成）。旧版客机缺少字段时不显示变更操作，不要替换客机脚本强行启用。

若发生中断或超时，先确认原操作已结束，再刷新。`pending` 时禁止正常启动、登录或再次切换；选择「Restore previous egress」还原。如镜像、资料、安装摘要或权限异常，保留现场，不要删除恢复记录或覆盖安装。未验证整机突然断电等同于软件中断恢复。

命令行等价入口：`mac/Harbor.command change-egress --stdin --confirm` 从私有管道读取单个 JSON 对象（最多 4096 字节），只接受六个字符串字段 `EGRESS_SERVER_IP`、`EGRESS_SERVER_PORT`、`SS_PASSWORD`、`EXPECTED_EGRESS_IP`（可为空串）、`DNS_UPSTREAM_IP`、`DNS_UPSTREAM_PORT`。不要将密钥写入参数、历史记录或聊天。`mac/Harbor.command restore-egress --confirm` 显式恢复上一份配置。两者均不启动已关机的客机。

### 手动验证独立出口

保持桌面启动窗口开启，另行双击 [Check-Egress.command](../mac/Check-Egress.command)，输入 `CHECK`。等价的终端命令是 `mac/Harbor.command check-egress`，在客机项目目录内则用 `./harbor doctor --experimental-arm64 --egress --json`。终端命令直接执行检查。不会启动已停止的客机，也不需要 Tailscale。普通 `open` 和 `status` 不触发这项公网检查。

通过本地隔离检查后，桌面容器经代理向 `api.ipify.org` 查询公网 IPv4，该服务会看到代理出口 IP。若设置了 `EXPECTED_EGRESS_IP`，要求精确匹配。另尝试直连 `1.1.1.1:443`，预期连接被阻止；这不是代理失败时的备用连接。检查失败时不要登录。单次结果不能证明长期稳定性、应用登录可用性或所有网络路径均已验证。

本版要求直连超时且防火墙 IPv4 OUTPUT 默认丢包计数在测试期间增加。单纯断网、连接被拒、计数不可读或未增加都不能作为成功证据。若该地址和端口恰是配置的代理端点，跳过直连尝试并判定未通过。计数属于整个网络命名空间，可能包含其他进程的流量，不等于逐包归因。旧客机缺少计数证据时，新启动器不会判定通过。

授权后可用 `mac/Harbor.command check-egress --json`。和窗口一样，`egress_detail` 只给出[脱敏类别](TROUBLESHOOTING.md#独立出口诊断)，不返回地址或客机日志。仅退出码 0、`ok=true` 且 `egress=passed` 表示本次通过。结果不会写入工作空间或沿用到下一次刷新。

## 准备与启动

在能下载制品的机器上，用与客机相同版本的工具准备独立离线目录。只复制校验完成的制品，客机只读访问该目录，工作空间与应用资料放在客机私有磁盘上。

```sh
python3 tools/fetch_images.py --arch arm64 --with-claude /absolute/path/to/arm64-bundle
python3 tools/bundle_check.py --arch arm64 /absolute/path/to/arm64-bundle
```

使用 Mac 入口时，到这里返回上节，不需要手动执行客机安装和启动器命令。以下命令用于手动部署，在客机项目目录以普通用户执行。需要 Docker Engine 29.5.2 arm64、Compose、Python 3、curl、dpkg-deb、可用的 AppArmor 与 seccomp，以及临时管理员授权。保留项目原有的安全配置和独立代理，不挂载宿主用户目录或密钥。缺少支持时停止，不切换到模拟或远程主机。

```sh
bundle=/absolute/path/to/arm64-bundle
sudo -v
./harbor doctor --experimental-arm64 --json
./harbor install --experimental-arm64 --offline "$bundle" --json
./harbor doctor --experimental-arm64 --local --json
```

首次安装在终端输入代理参数。自动化可按[安装说明](INSTALL.md)用 `--stdin` 传递配置。安装中断后先检查 `./harbor status --experimental-arm64 --json`，确认没有其他操作再使用原目录继续，不重复写入配置。首次桌面初始化完成后才进行本地诊断。底座就绪不表示应用已启动。桌面仅在客机回环地址的 3001 端口提供 HTTPS；使用受信的本机回环转发，不开放局域网入口。

## 应用与状态

在一个客机终端运行启动器并保持终端开启。**不要在 Webtop 桌面里的终端运行**。需要使用带面板挂载的新实验部署；旧容器不会自动增加挂载。

```sh
python3 tools/native_panel.py --offline /absolute/path/to/arm64-bundle --persistent-profile
```

1. 在浏览器的桌面侧边栏展开「Harbor actions」，选择「Open Chrome」或「Open Claude」。不需要事先启动两个应用。临时体验可将命令末尾改为 `--temporary-profile`，不保留资料。
2. 使用持久 Claude 时，在**客机终端**按提示创建或解锁钥匙串，不在网页输入密码。浏览器首次条款由用户处理。等待期间同一应用不会重复启动，已有窗口可点击切换。
3. 浏览器断线不会关闭应用。使用应用菜单正常退出后可以再次打开。全部退出后在客机终端按 Ctrl+C 结束启动器，再做停机、备份等管理操作。若终端异常退出，先检查 `./harbor status --experimental-arm64 --json`，不要重复发起未确认的请求。

ARM64 下，`Control+Return` 后按 `b` 与 **Open Chrome** 调用同一启动操作。桌面快捷方式中的链接参数（包括 `xdg-open`）以及 `--restore-last-session` 不受此入口支持。请在工作区 Chrome 中打开网页。持久模式仍会保留 Chrome 资料。

启动器只接受来自同 UID 的本地固定请求。Webtop 仅只读挂载 `.harbor/native-panel`，不接收 Docker 套接字、离线目录、宿主命令或账号目录。网页沿用面板的控制权限与同源校验，但桌面内同 UID 的进程也能请求启动；只用于单用户可信桌面。每次启动重新校验官方包并解包，不执行安装脚本。应用与桌面共享 X11 信任边界；不同应用的文件目录分开，但不能视为相互不可信的租户。

### 在浏览器与应用间传文件

新建的 ARM64 工作空间使用固定的 `/config/projects`。在 Webtop 的「文件 → 下载文件」中上传文件，持久模式 Claude 可从 `/config/projects` 打开；将交付物保存到 `/config/projects/Downloads`，再从网页的 `Downloads` 取回。持久模式 Chrome 只挂载这个共享子目录，在 Chrome 中选择 `/config/Downloads`。两款应用都可改写共享下载内容，不要把私密项目放进该目录。

临时应用不挂载项目或下载目录，Webtop 自身的文件仍持久保存。`doctor --experimental-arm64 --local --json` 和应用状态中的 `workspace_files` 分别检查桌面与应用的挂载，不代表完成真实下载。旧实验部署不自动迁移；如挂载目标已有文件或指向链接，先停机备份，不要清空目录来绕过检查。

### 单应用排查

不用面板时，可以在客机分别执行以下前台命令。不要为同一应用同时使用两种启动方式。

```sh
python3 tools/native_session.py chrome --offline /absolute/path/to/arm64-bundle --persistent-profile
python3 tools/native_session.py claude --offline /absolute/path/to/arm64-bundle --persistent-profile
```

`--persistent-profile` 使用项目下的 `native-data/chrome` 和 `native-data/claude`，不导入宿主配置；`--temporary-profile` 使用内存目录，进程退出后丢弃。两项必须且只能选一项。禁止复制已有账号数据。浏览器条款、邮箱验证及授权由用户本人处理。授权回调和实际账号持久化未验收前不使用真实账号。

### Claude 私有钥匙串

持久模式使用 Mac 系统密码窗口或可隐藏输入的客机终端。首次启动在空资料目录下设置并确认独立的非空密码，后续每次新建应用容器都要手动解锁。不要使用账号密码，不要通过命令行、环境变量、脚本或聊天传递密码。自行安全保管密码，备份不能代替密码。

Mac 窗口由本机启动器调用，只在刚主动点击「Open Claude」后输入。意外弹窗应取消。密码经已验证的非交互 SSH 管道传给本次启动进程，不经 Webtop 的请求或状态接口，也不存入 Mac 钥匙串。取消或等待超过五分钟将中止本次启动，不切换到终端输入。待面板显示应用已退出后，可重新点击启动。

`--with-claude` 还下载锁定的 GNOME Keyring、GCR 和 libsecret 组件。旧离线包先在下载机用同一命令补齐再导入。启动器只在 Claude 容器内运行私有会话总线和 Secret Service，临时套接字在内存目录中。密码通过标准输入管道交给守护进程，不写入 Docker 参数或配置。启动前检查默认集合的锁定状态，不允许失败后改用明文模式。临时模式和独立 Chrome 容器不使用这把钥匙串。

若发现旧资料中缺少 `native-data/claude/.local/share/keyrings/login.keyring`、格式异常或权限过宽，启动器拒绝初始化。先保留旧目录并核对停机备份，不要删除或重置钥匙串来消除报错。旧实验目录没有自动迁移路径。输错密码时先检查 `status` 确认没有运行中的 Claude，再重新打开。

```sh
./harbor status --experimental-arm64 --json
python3 tools/native_session.py chrome --check
python3 tools/native_session.py claude --check
```

`status` 一次查询两个应用。`ok` 只表示查询成功；`native_apps` 分别报告 `absent`（未启动）、`awaiting_consent`（等待用户处理条款）、`unverified`（尚未通过检查）或 `ready`（窗口与渲染隔离通过）。持久 Claude 另要求 `checks.keyring_unlocked` 为真，表示查询时默认集合已解锁，不读取应用凭据。`ready` 不代表登录成功。省略 `--json` 可查看中文提示。

只读检查核对容器归属、受限网络、应用挂载、进程策略、i3 窗口与渲染进程。首次 Chrome 条款不是浏览器主窗口，`first_run: true` 时预期检查失败，不要重复启动。通过不证明真实代理出口、登录或回调可用。应用容器与默认桌面有独立的安全策略，详见[权限说明](../validation/APPLE-SILICON.md)。

## 可选的容器间链接实验

**只用合成数据，不使用真实账号。** 普通打开桌面不会授权链接转发。使用本版新建的客机，桌面就绪、两个应用都已退出、没有其他启动器占用时，在 Mac 管理窗口选择「Open desktop with link experiment this time」并确认。已连接时请先保存工作、退出应用，再断开连接。授权只对本次连接生效，不写入配置，不会自动启动转发。终端等价入口为 `mac/Harbor.command open --allow-links`，手动启动 `native_panel.py` 时也可追加 `--allow-links`。

在同一浏览器桌面面板中分别启动 Chrome 和 Claude。两个应用均须通过 `ready` 检查。选择「Start link forwarding」后，等待「Link channel connected」。核验中也可以选择「Stop link forwarding」。连接状态仅表示两个处理器已完成握手，不表示链接已送达、用户已授权或已登录。失败时先检查两个应用窗口，不自动重放链接。未使用面板时，两个应用都为 `ready` 后也可另开客机终端执行：

```sh
python3 tools/native_links.py
```

程序在前台运行，按 Ctrl+C 停止。它将本次核验的两个容器 ID 配对；任一方退出后必须重新检查再连接。不启动公网或回环监听端口，不给应用挂载 Docker 套接字，不访问本机浏览器。默认不连接，也没有系统浏览器兜底。`link_handler: true` 只表示只读处理器挂载通过，不表示已经连接。

- Claude 容器的 HTTPS 处理器仅转发 `https://claude.ai/` 下的链接到隔离 Chrome。Chrome 容器只把 `claude://claude.ai/oauth/callback` 这一实验路径交给 Claude。官方包声明了 `claude` 协议，但**真实登录回调路径尚未确认**。不要据此放开其他域名或协议。
- 链接只作为单一参数传递，不执行 shell。转发工具不打印链接，但应用进程参数、历史记录或应用自身日志可能含敏感信息。不要把授权链接粘贴到命令行、工单或诊断报告。该通道不验证 OAuth 状态，也不证明用户已登录。
- 若任一应用未通过检查，先用 `./harbor status --experimental-arm64` 确认原因。首次条款需要用户自行处理。传递失败时不自动重放，先检查桌面现状。

### 在禁网容器中复测链接

仅在获准销毁的独立 Ubuntu ARM64 客机、空 Docker 引擎和**未安装**的可信源码目录运行。使用同版 ARM64 离线底座包，以已有 Docker 管理授权的普通用户执行，不需要账号和代理：

```sh
python3 -B tools/check_egress_lab.py --links-only --disposable-offline /absolute/path/to/arm64-bundle
```

此模式不运行代理故障演练。导入镜像后，测试在两个 `--network=none` 容器中挂载实际链接处理器和替代应用，用 Docker 标准流建立通道，分别检查 `xdg-open`、`gio open` 的双向参数、反向拒绝和断开清理。测试不运行实际应用，也不代替 `ready` 检查或用户授权。结束后核对容器和测试镜像已移除。异常中断时保留现场，不要使用全局清理命令。

## 退出与恢复

关闭显示页面不等于退出应用。先保存工作并在工作空间中正常退出两个应用，再确认前台命令结束。应用会话持有共享锁；管理操作需要独占锁，残留的原生容器也会阻止停机和备份。不要强行解除锁或删除用户数据。

### 浏览器交互验收（仅限临时客机）

开发者可从可信源码目录使用本机 Chrome、Node.js 和已安装的 Playwright 运行可选实机检查。它会在临时桌面打开一个 GTK 测试输入框，模拟输入与操作文件管理器，向项目和下载目录分别写入约 1 MiB 的合成数据。仅用于全新、无个人资料的独占测试客机，不要与其他浏览器同时操作，不要在真实登录环境运行。首次创建客机可能联网；以下步骤不测试公网出口。

在第一个终端执行，替换完整 ARM64 离线包的绝对路径。记下输出的临时目录。不要更换为真实代理或账号。

```sh
trial=$(mktemp -d /private/tmp/harbor-desktop.XXXXXXXX)
echo "$trial"
printf '%s\n' '{"EGRESS_SERVER_IP":"192.0.2.10","SS_PASSWORD":"MDEyMzQ1Njc4OWFiY2RlZg=="}' |
  mac/Harbor.command create --offline /absolute/path/to/arm64-bundle --state-dir "$trial/state" --stdin
mac/Harbor.command open --no-browser --setup-dialog --state-dir "$trial/state"
```

确认创建成功、回环入口已就绪后，在另一个终端的相同源码目录执行（替换临时目录名）：

```sh
python3 -B tools/check_mac_desktop.py --disposable-state /private/tmp/harbor-desktop.XXXXXXXX/state
```

脚本比对客机与本机入口证书，使用独立无头浏览器和内存剪贴板。检查输入、工具栏双向文本、网页上传与下载、断开期间的合成任务、重连和两种视频尺寸。失败时先确认进程状态，不要在日常环境重试。它不验收真实系统输入法、系统剪贴板、账号或真实 Agent 任务。

结束后在第一个终端按 Ctrl+C 断开连接，再执行 `mac/Harbor.command stop --state-dir "$trial/state"`。核对 `mac/Harbor.command status --state-dir "$trial/state"` 的专用实例名与停机状态。停机不会删除资料；仅在确认无误后清理本次临时客机及其磁盘，最后清理临时目录。不要删除其他实例。

### 导出到 Mac

先断开启动器连接，保持专用客机运行。在管理窗口选择「Stop desktop and export private backup」，阅读目录选择窗口中的提示，再选择本机私有目录并确认。取消选取不会停机。导出后桌面服务停止、客机仍运行；可以重新打开桌面或选择「Stop workspace」释放资源。失败时先刷新状态，不要直接删除客机或重复操作。

**备份没有加密**，包括当前代理密钥、桌面文件、原生应用资料和钥匙串。仅使用可信本机私有磁盘，避开网盘、共享目录与代码仓库。客机和 Mac 各需容纳一份完整副本。请另存同版源码包、离线包和独立钥匙串密码。不包含上一份代理配置、镜像或 Mac 上的客机身份。

命令行等价操作（从与客机完全同版的可信源码执行）：

```sh
mkdir -m 700 "$HOME/Harbor-Private"
mac/Harbor.command backup --destination "$HOME/Harbor-Private" --confirm
```

成功后生成 `harbor-private-<SHA256>.tar`，不覆盖同名文件。请同时保留导出时的源码包。可在管理窗口选择「Verify private backup offline」，选中自己妥善保管的原名文件；即使尚未创建客机也可校验。Mac 不解包，复制诊断只包含校验状态，不包含备份路径或内容。仅需检查文件而不启动桌面时，可[在 Linux 上演练恢复](BACKUP.md#mac-导出包恢复演练)。

### 从备份创建工作空间

只适用于**尚无受管工作空间**的 Apple Silicon Mac。需要导出时的同版源码、ARM64 完整离线包、匹配的客机 UID/GID 和本人可信的原名归档。旧工作空间请先停止，保留原件。不要为显示此入口删除状态目录或客机。摘要用于检测损坏，不证明来源可信。

1. 双击 `mac/Harbor.command`，选择「Create workspace from backup」。先选择私有归档，再选择独立的 ARM64 离线包目录。若已在当前窗口校验离线包，会复用该目录。不要把私有归档放进离线包。
2. 校验文件、同版源码、项目挂载布局与离线包后，再单独确认「Restore and start desktop」。确认前取消不会创建客机。本机至少需 16 GiB 加两倍归档大小；客机磁盘容量另有限制。Colima 初始化系统可能需要联网。
3. 启动器核验客机身份后传入归档，在客机内复核并恢复，使用备份中的独立出口配置，离线安装并启动桌面。不会自动打开浏览器、启动原生应用或验证登录。桌面就绪后，请单独检查独立出口，核对项目、下载和应用资料。

出现中断先确认原操作已结束，再刷新。`installation=restore_pending` 时选「Continue restoring backup」，重新选择同一个归档和离线包；只继续原客机的任务，不重填代理或改用空白安装。无法核对身份、版本、备份或目录布局时保留现场，不清空目录。仅通过离线校验不保证挂载兼容、客机空间足够或账号仍可用。

### 仅在 Linux 客机内操作

以下命令保留副本在客机内，无法防止误删客机。

```sh
./harbor status --experimental-arm64 --json
./harbor stop --experimental-arm64 --json
./harbor backup /absolute/private/new-snapshot --experimental-arm64 --json
./harbor restore /absolute/private/new-snapshot /absolute/private/new-project --json
./harbor start --experimental-arm64 --json
```

恢复只创建新项目；上面最后一条命令启动的是原目录的底座。不要同时启动两份工作空间。应用需要显式重新打开。备份不含离线包；保留同版工具和制品，遵守[备份安全要求](BACKUP.md)。
