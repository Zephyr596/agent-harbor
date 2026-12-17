# 产品页演示视频录制脚本

用于替换产品页首屏截图（`site/assets/desktop.png`）。目标：一段约 40 秒、无声、循环播放的真实录屏，界面全部为英文，只用测试账号和合成数据。

## 录制前准备

1. **用最新版本**：Mac 启动器、桌面面板和 `harbor` 提示已改为英文（提交 `d4d1ed0`）。按平常的更新方式让工作空间用上这一版，确认 Harbor 面板显示 **Harbor actions**、**Open Claude**、**Open Chrome**。
2. **桌面背景改成英文**：现有演示背景上的「打开浏览器与 Claude…」「界面演示 · 模拟数据」「持久远程桌面」等文字要换成英文，或换成纯色背景。
3. **Selkies 语言**：侧栏的「屏幕设置」「音频设置」由 Selkies 按浏览器语言显示。录制用的浏览器把首选语言设为 English，再刷新桌面。
4. **隐私检查**：
   - 只用测试 Google/Claude 账号，不登录本人账号。
   - 画面里不能出现代理 IP、密钥、Tailscale 机器名、真实邮箱、本机用户名和路径。
   - 关掉 Mac 通知（专注模式），隐藏菜单栏里的私人图标。
5. **窗口**：浏览器窗口约 1600×1000（16:10），缩放 100%，隐藏书签栏和扩展图标。地址栏保持 `https://localhost:3001`。
6. **准备合成任务**：在工作区 2 用测试账号打开 Claude Desktop，收起历史侧栏并新建对话。用英文提示词，例如 `Review this fictional API design and propose six tests for pagination, label normalization, and duplicate event handling. Use synthetic examples and explain each expected result.`。有 Claude Code 权限时，也可以在 `/config/projects/demo-api` 用 CLI 运行合成项目任务。

## 分镜（约 40 秒）

| # | 时长 | 画面 | 要证明的点 |
| --- | --- | --- | --- |
| 1 | 6 秒 | 双击 `mac/Harbor.command`，管理窗口出现，选择 **Open browser desktop** → **Run**，浏览器打开桌面 | 本机一键打开，浏览器里就是桌面 |
| 2 | 4–6 秒 | 在工作区的普通 Chrome 窗口用持久资料打开一个公开示例页，再展开 Selkies 侧栏的 **Harbor actions** | 工作区内有独立 Chrome |
| 3 | 8 秒 | 点 **Workspace 2**，在 Claude Desktop 的新对话中提交合成任务，展示回复开始生成 | Claude Desktop 在隔离工作区中运行 |
| 4 | 6–8 秒 | 关闭桌面显示标签页再打开，或在同一标签页离开桌面再返回，回到同一个 Claude Desktop 窗口和对话 | 断开后可回到原有会话 |
| 5 | 约 3 秒 | 在工作区终端运行 `curl -q --noproxy '*' --max-time 5 https://1.1.1.1`，保留命令和实际超时结果，剪去等待 | 直连被阻断 |

第 5 镜不要运行会显示出口 IP 的命令（如 `curl api.ipify.org`）。如果想展示「代理正常」，用管理窗口的 **Check independent egress** 结果页，并确认画面里没有 IP。

镜头之间可以剪掉等待时间，第 4 镜保留实际离开桌面和重新连接的画面。若显示浏览器空白页，用字幕说明这是离开桌面后的空白页。Claude Desktop 的对话只能展示同一会话恢复。若使用 Claude Code 并在重连后观察到本地任务继续输出，才用这段画面证明任务持续运行。

## 录制与导出

1. 在 Mac 上按 Cmd+Shift+5，选「录制所选部分」，框住浏览器窗口（第 1、4 镜要包含管理窗口，可录整个屏幕再裁剪）。
2. 录完在 QuickTime 里裁掉首尾。
3. 用 ffmpeg 压缩（`brew install ffmpeg`）：

   ```bash
   ffmpeg -i demo.mov -vf "scale=1600:-2,fps=30" -c:v libx264 -crf 26 -preset slow -pix_fmt yuv420p -movflags +faststart -an demo.mp4
   ffmpeg -ss 3 -i demo.mp4 -frames:v 1 -q:v 3 demo-poster.jpg
   ```

   目标：`demo.mp4` 不超过约 8 MB；超出就把 `-crf` 调到 28–30。

## 交给我之后

把 `demo.mp4` 和 `demo-poster.jpg` 放进仓库的 `site/assets/`（或告诉我路径）。我会：

- 把首屏截图换成静音、自动循环、`playsinline` 的视频，并以海报图作为加载前和「减少动态效果」时的画面；
- 去掉首屏上的示意浮标，改成说明「真实录屏，测试账号与合成数据」；
- 同步中英文页面，更新 `docs/images/` 里仍是中文界面的侧栏截图（如果你一并截了英文版）；
- 运行 `make check` 后再请你确认提交。
