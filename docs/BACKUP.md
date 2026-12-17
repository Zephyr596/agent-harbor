# 离线备份、恢复与回滚

适用范围：由当前版本 `./harbor install` 创建的单人 CPU 工作站。用安装时的普通宿主管理员执行。备份和恢复耗时与数据总量有关，需要容纳一份完整副本的空间。只使用可信的本地私有文件系统；不要在聊天、Git、共享网盘或公开制品中传递快照。

## 备份

保存工作，正常退出应用，安排维护窗口。关闭所有其他写入程序，期间不要从其他终端操作 Docker。以下目录为示例，备份目标必须尚不存在，且在项目外。

```sh
mkdir -m 700 -p "$HOME/harbor-private"
sudo -v
./harbor stop
./harbor status
./harbor backup "$HOME/harbor-private/before-update" --json
```

备份只读检查容器是否停止，不会替你停止或启动服务。复制 `.env` 与整个 `webtop-data/`，保留普通文件、目录、硬链接和符号链接，跳过运行时 Unix socket。副本逐项核对内容、路径、模式、UID/GID 和链接目标，成功后才发布到目标路径。报告 `files`、`bytes`、`skipped_sockets`。拒绝无法保留所有者的副本、特殊设备和 FIFO。不是磁盘镜像，不保证保留 ACL、扩展属性和挂载点。若权限不符，保留原件，由管理员按[私密迁移流程](REPRODUCE.md#12-持久化迁移和升级)处理，不要递归放宽权限。

若存在 `native-data/`，备份和恢复也会校验并复制其中的原生应用资料、`projects/` 项目和 `downloads/` 共享下载。仅复制 `webtop-data/` 会漏掉新 ARM64 工作空间的文件。必须先退出全部应用；临时应用资料不会进入备份。客机内的快照不能防止删除客机造成的数据丢失。实验命令见 [ARM64 指南](NATIVE-ARM64.md)。

**副本没有加密**。其中包含代理密钥、账号、浏览器和钥匙串状态。`snapshot.json` 用于发现损坏，不是防伪签名。另行保存相同版本的可信交付包及其摘要。快照不含镜像、Tailscale 身份、SSH 密钥或宿主系统配置。

## Mac 导出包恢复演练

需要让新客机运行桌面时，请看[从备份创建工作空间](NATIVE-ARM64.md#从备份创建工作空间)。下文只在独立目录还原文件，不创建客机或启动服务。

按 [Mac 导出指南](NATIVE-ARM64.md#导出到-mac)保存到工作空间之外。归档通过已核验的客机连接传输，Mac 核对接收内容的 SHA-256 后才发布。只恢复自己生成并全程妥善保管的可信包；文件名中的摘要只能发现意外损坏，不能验证来源。不要双击展开或交给陌生人处理。

建议先在 Mac 管理窗口选择「Verify private backup offline」。无需启动客机。校验器只读归档，核对文件名摘要、快照内容与权限信息，并用包内 `.env` 和当前源码清单核对部署指纹；不打印配置、不跟随符号链接、不解包。`verified` 不证明来源可信、恢复成功或登录仍有效。`version_mismatch` 时请找回导出时的源码；其他失败也请保留原件，不要改名或继续解包。

在独立、可信的 Linux 测试环境中，以与备份一致的普通 UID/GID 操作，使用同版源码。将归档私密传到项目外权限为 700 的目录，保留原文件名和 600 权限。以下在源码根目录执行，把 `archive` 换成实际绝对路径。命令行路径可能出现在本地进程列表中。只需校验时用 `python3 -B tools/private_check.py "$archive"`。恢复需要足够空间容纳一份完整工作空间，不要用 root。

```sh
set -eu
umask 077
archive="$HOME/harbor-private/harbor-private-替换为实际摘要.tar"
target="$HOME/harbor-private/recovered"
./harbor restore --archive "$archive" "$target" --json
"$target/harbor" doctor --static --json
```

`--archive` 会先核验归档，再直接写入私有临时目录，不需要手工解包。复核文件树、权限、所有者、配置及模板后，才发布到尚不存在的目标；即使已有空目录也不会覆盖。恢复不启动服务。核对测试文件和权限，不启动第二份工作空间。未提供替换原客机或跨版本迁移功能。演练目录同样含未加密资料，请私密保管。

## 在新目录演练恢复

从与备份完全相同版本的可信工作树或解压目录执行。备份目录需为 700，目标为项目和备份之外的新绝对路径，父目录必须已存在。跨机器私密传输时保留权限与链接，在相同 UID/GID 下操作。

```sh
./harbor restore "$HOME/harbor-private/before-update" "$HOME/harbor-private/recovered" --json
cd "$HOME/harbor-private/recovered"
./harbor doctor --static
```

恢复不调用 Docker。它从当前交付清单复制程序，验证快照及副本，根据 `.env` 重新生成代理配置和安装记录。原工作站、备份、已有目标都不会被覆盖。核对测试文件摘要、应用目录和权限；不要在还有同名容器的主机上启动第二套工作站。演练后可在**原目录**用 `./harbor start` 恢复原服务。

## 应用更新与回滚

1. 先完成上述备份与恢复演练，再回原目录启动，等待桌面就绪。正常退出 Claude，运行 `./harbor app status`，确认 `running` 和 `recovery` 为 `False`。
2. `./harbor app update-claude` 只应用 `claude-update.lock.json` 的固定版本，走原有包校验、依赖模拟、应用备份与审计。不会自动追踪最新版。之后确认版本、原文件、钥匙串和应用启动情况。参见[应用更新记录](CLAUDE-UPDATES.md)。
3. 失败时先核对进程和更新记录，勿直接清理恢复标记。若只需恢复应用程序，按下节停机切换应用层；若个人配置也损坏，再评估整站恢复。

### 仅回滚 Claude 应用层

仅接受本部署在更新前用 `./harbor backup` 创建的可信目录快照，不接受桌面内生成的 `.tar.gz`。要求配置和交付版本一致，保留原应用目录和足够空间容纳另一份应用层。先保存新增工作，不要在另一终端启动容器。

```sh
./harbor stop
./harbor app rollback-claude "$HOME/harbor-private/before-update" --json
```

检查返回的 `rollback.version` 与目标版本一致后再 `./harbor start`，等待桌面就绪并执行 `./harbor app status`。核对应用启动、登录、文件、钥匙串。命令验证整份快照、固定基线标记与包安装记录，只替换 Claude 的 PRoot 目录，**不会回退项目、个人配置或钥匙串**。应用层内另装的开发工具也会回到快照版本。旧版程序不一定兼容新版个人配置，不能保证登录状态可用。

切换前的应用层和原有更新标记保存在 `rollback.retained` 指向的私有目录，不自动清除，不包含在下一份工作站备份中。常规切换异常会尝试恢复原目录；如果进程被中断，`./harbor status --json` 的 `rollback_pending` 为真时，先确认原任务已终止且容器均停止，再执行 `./harbor app abort-rollback` 撤销未完成的切换。该命令不能撤销已经完成的回滚。若状态异常，保持停机并保留 `.harbor/` 及原始快照，不手工删除标记。

### 整站回滚

使用更新前的 `restore` 副本，**不包含备份后的新增工作**，先单独留存新数据并停止旧站。在获授权的独立干净主机上，从恢复目录执行 `./harbor doctor` 和 `./harbor install`；保留恢复的 HOME，不重新播种。重新认证私有访问，再按[验收单](../validation/CLEAN-HOST.md)复核。不要并行运行两套同账号工作站。

本地回归覆盖合成数据复制、篡改拒绝、权限、链接、恢复后模拟启动；真实用户资料、完整 PRoot、整机冷启动和跨机回滚仍待实测。
