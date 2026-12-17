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
6. **准备一个合成项目**：在 `/config/projects/demo-api` 放一个小仓库，让 Claude Code 能跑一个持续 1–2 分钟的任务（例如「为 utils.py 补单元测试并运行」）。

## 分镜（约 40 秒）

| # | 时长 | 画面 | 要证明的点 |
| --- | --- | --- | --- |
| 1 | 6 秒 | 双击 `mac/Harbor.command`，管理窗口出现，选择 **Open browser desktop** → **Run**，浏览器打开桌面 | 本机一键打开，浏览器里就是桌面 |
| 2 | 8 秒 | 打开 Selkies 侧栏 → 展开 **Harbor actions** → **Open Chrome**，Chrome 窗口打开一个测试页面（如 `example.com`） | 工作区内有独立 Chrome |
| 3 | 8 秒 | 点 **Workspace 2**，终端里 Claude Code 正在 `demo-api` 中执行任务，输出在滚动 | 智能体在工作区里干活 |
| 4 | 10 秒 | 关闭浏览器标签页，停 2 秒；从管理窗口选 **Reopen browser desktop**，回到同一个桌面，任务输出比之前更多 | 关掉标签页，任务照跑 |
| 5 | 8 秒 | 在工作区终端运行 `curl -m 5 https://1.1.1.1`，显示超时/失败 | 直连被阻断 |

第 5 镜不要运行会显示出口 IP 的命令（如 `curl api.ipify.org`）。如果想展示「代理正常」，用管理窗口的 **Check independent egress** 结果页，并确认画面里没有 IP。

镜头之间可以直接剪掉等待时间，但不要剪成看起来比实际更快的「假连续」：第 4 镜的断开和重连要保留在画面里。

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
