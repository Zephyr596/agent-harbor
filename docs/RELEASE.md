# 实验版交付

首个候选版本名为 `v0.1.0-alpha`，不是已发布版本。默认面向 Ubuntu 24.04 x86_64 CPU 新装模板。源码包也包含[Apple Silicon 实验入口](NATIVE-ARM64.md)，不代表已签名的 Mac 安装包。不打包镜像、应用下载、账号、宿主认证或代理密钥。版本变更包括中文和英文入口、Agent 指南、安装向导、诊断、应用命令、离线备份与恢复。

## 本地构建

只在可信的干净工作树构建。确认 `git status --short` 为空并人工审核交付清单，不要将私有运行文件纳入摘要。使用一个全新的输出目录：

```sh
make check
out=$(mktemp -d)
python3 tools/package_release.py v0.1.0-alpha "$out"
python3 tools/package_release.py v0.1.0-alpha "$out" --windows-zip
cd "$out"
sha256sum -c *.sha256
tar -xzf agent-harbor-v0.1.0-alpha.tar.gz
cd agent-harbor-v0.1.0-alpha
./harbor doctor --static --json
```

归档只纳入清单所列普通文件和清单本身，保留执行位并规范化文件顺序、时间与所有者。下载者先核对可信发布者、标签和校验文件，再解压到空目录；SHA-256 只能证明与校验值相符。Mac 可用 `shasum -a 256 -c agent-harbor-v0.1.0-alpha.tar.gz.sha256`。

在全新解压目录中，`./harbor doctor --static --json` 是快速检查。开发者还可以使用 `make check-source` 运行源码包回归（macOS 或 Linux，准备 Make、Bash、Python 3.12 和 Node.js 22），无需 Git 仓库或正在运行的工作空间。发布工作流也会对解压包执行这一步。它验证清单内文件，不检查 Git 中是否有遗漏文件；仓库开发仍须运行 `make check`。

## Windows 源码包

`--windows-zip` 生成 `agent-harbor-v0.1.0-alpha-windows.zip` 和同名 `.sha256`。与 `tar.gz` 使用同一份公开清单，测试逐项比较路径、字节和归档权限，并分别验证重复构建。构建会拒绝大小写重名、设备保留名和 Windows 不可用的路径字符。两个包的根目录同名，请分开解压。Mac 和 Linux 使用 `tar.gz`，不要依赖 ZIP 解压器保留执行位。

草稿流程在独立 Windows 任务中校验 ZIP 摘要、解压、复核文件清单并运行离线包和准备窗口测试，不从仓库补文件。该任务和 Linux 构建均通过后才允许生成草稿。它不安装 WSL，也不是桌面验收。用户操作见 [Windows 指南](WINDOWS.md)。

## Mac 本地构建

从已核验的源码构建 `Agent Harbor.app`，或在 Mac 上运行 `python3 tools/build_mac_app.py "$out" --dmg`。DMG 内含启动器与「应用程序」快捷方式。构建器只复制公开清单内的模板，拒绝写入源码目录或覆盖既有产物。当前为本地试验包，公开分发前需要开发者签名、公证和干净主机验收。见 [Mac 本机入口](NATIVE-ARM64.md#mac-本机入口)。

## GitHub 草稿流程

维护者显式推送形如 `v0.1.0-alpha` 或 `v0.1.0-alpha.1` 的标签后，[工作流](../.github/workflows/release.yml)运行回归、Compose 和 sing-box 模板检查、打包、解压复检。模板检查还会用合成参数构建防火墙，在无网络、未发布端口的临时容器内检查完整规则并模拟缺失一条 DNS 规则。这个测试不改宿主规则，也不代表整组容器冷启动验收。单独的写权限任务仅创建预发布草稿并附上归档和摘要。常规分支推送不创建草稿；本地检查不等于 Actions 或发布成功。

公开前检查真实工作流记录、第三方许可、生成的变更说明、[独立验收单](../validation/CLEAN-HOST.md)及未验证限制。没有实机证据不得将完整流程标为通过。不得把 Cowork、完整浏览器进程沙箱或钥匙串冷启动描述为已支持。

## 升级与保留策略

首版不支持覆盖升级工作站。保留原版本交付包和[私密备份](BACKUP.md)，在隔离环境核对新版本补丁、挂载和固定摘要。恢复要求相同交付版本，跨版本迁移必须独立审核。应用更新只修改指定的应用环境，不清理个人数据或自动删除备份；运营者负责加密存储、保留周期和回滚演练。
