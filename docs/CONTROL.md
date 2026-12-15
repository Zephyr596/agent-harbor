# 宿主机任务接口

适用于需要查询任务进度、断线后取回结果的本机工具。偶尔部署直接使用 [CLI](INSTALL.md) 即可，不需要启动服务。控制服务是可选的前台进程，不安装系统服务，不提供网页，也不开放 TCP 端口。

## 只读试用

在可信项目目录，以非 root 宿主管理员执行 `./harbor control`。保持前台终端打开。在同一主机的另一终端进入同一目录，用同一个用户执行：

```sh
socket="$PWD/.harbor/control.sock"
curl --unix-socket "$socket" -fsS http://localhost/v1/capabilities
job=$(python3 -c 'import uuid; print(uuid.uuid4().hex)')
printf '%s\n' "$job"
curl --unix-socket "$socket" -fsS -H 'Content-Type: application/json' \
  -d "{\"id\":\"$job\",\"operation\":\"static\"}" http://localhost/v1/jobs
curl --unix-socket "$socket" -fsSN "http://localhost/v1/jobs/$job/events"
curl --unix-socket "$socket" -fsS "http://localhost/v1/jobs/$job"
```

这里的 `localhost` 只是 HTTP 请求头所需的主机名；客户端必须指定 Unix 套接字。示例只验证交付文件，不启动容器。无任务时在前台按 Ctrl+C 退出。运行中的任务不要通过强杀控制进程来取消，先确认实际进程和服务状态。

## 操作授权

| 操作 | 范围 |
| --- | --- |
| `static`、`preflight`、`local` | 默认可用；分别对应文件校验、安装预检、本机运行检查 |
| `status`、`apps` | 默认可用；分别查询容器、应用状态，不返回桌面日志 |
| `runtime` | 单独启用；包含 Serve 检查、外部 IP 查询和直连阻断探测 |
| `install` | 单独启用；必须先在宿主机通过 `./harbor init` 配置，不接受密钥输入 |
| `start`、`stop` | 分别启用；停止前必须保存工作 |
| `install-chrome`、`install-claude`、`setup-keyring`、`update-claude` | 分别启用；使用普通桌面用户执行固定动作，更新前先[备份](BACKUP.md) |

例如 `./harbor control --allow install --allow start` 只在默认操作之外开放这两项。**授权在本次服务运行期间持续有效**，同一宿主账号的所有进程都可请求，不能把它当成每个请求的人工审批。维护完成后退出。需要 Docker 权限时由管理员在启动终端核实授权；凭据失效时先核对原任务，不扩大 sudo 权限。初始化、私有入口、备份路径、恢复、回滚、卸载均不通过服务开放。

## 请求与进度

- `GET /v1/capabilities`：返回当前允许的 `operations` 和正在执行的 `active` 任务 ID。它不表示工作站已就绪。
- `POST /v1/jobs`：仅收 `application/json`，最多 512 字节，只接受 `id`（32 位小写十六进制）与 `operation`。不支持命令、参数、路径、环境变量、配置或 URL。首次接受返回 202，不代表执行成功。
- `GET /v1/jobs/<id>`：返回状态、按时间排列的 `events`，以及可用时的 `result`。结果只保留布尔检查、受限服务状态、应用版本、错误码等；不存储原始标准输出、私有入口或密钥。
- `GET /v1/jobs/<id>/events`：SSE 流，事件编号从 1 开始。断线后使用 `Last-Event-ID: 2` 从第三条继续。到达终态后关闭连接。客户端断线不会取消任务。
- 同一 ID、同一操作重发返回 200 和原记录，不重新执行；同一 ID 改用不同操作返回 409。服务一次只执行一个任务，忙时返回 409，不排队。未授权操作返回 403，无效请求返回 400，未知任务返回 404。

`accepted` → `running` → `succeeded` / `failed` / `interrupted`。完成以终态和各项检查为准；`failed` 不代表操作完全没有生效。`interrupted` 指未取得可靠结果，**不代表底层任务已经退出**。服务重启将未完记录标为中断，不自动重放。确认进程和容器状态、核对安装记录或恢复标记后，确需继续才使用新的 ID。服务不替代部署锁和应用操作锁。

## 存储与限制

`.harbor/` 和 `.harbor/jobs/` 必须由当前账号拥有且仅自己可访问；套接字和任务记录权限为 600。任务记录保存在项目外发包不包含的 `.harbor/jobs/`，随服务重启保留。不要公开上传。需要清理时先停服务、核对所有任务，清理记录也会丢失对应 ID 的去重保护。不要将控制目录挂载到桌面、转发给其他账号或通过反向代理暴露给网络。

路径过长导致 Unix 套接字绑定失败时，在新装时选择较短的可信目录。不要为此移动已部署目录或删除活动套接字。只有静态检查与本机任务协议可以在非 Ubuntu 客户端做开发验证；容器操作仍要求受支持的 Ubuntu 主机。
