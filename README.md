# Background Visual Check

让 AI 在后台查看、点击和验收软件界面的 Codex skill。优先使用无头浏览器、已有 CDP 页面或 Win32 窗口取图，不主动移动系统鼠标或激活用户窗口。

Background screenshots, scoped clicks, and evidence-based visual acceptance for Codex.

## 能做什么

| 能力 | 方式 |
| --- | --- |
| 新网页预览 | 隔离无头 Edge / Chrome，支持本地 HTML 和 localhost |
| 已有网页截图与点击 | 连接已知的本机 CDP 端点，保留页面会话，不主动切换标签页 |
| Windows 窗口截图 | PrintWindow，不还原最小化窗口 |
| 后台点击 | 网页元素、原图坐标、Win32 原生推式按钮及已适配的自绘区域 |
| 视觉检查 | 原图分块、放大、Windows 本地 OCR、参考图差异、DOM 客观断言 |
| 验收汇总 | 逐项绑定截图与证据；失败和证据不足不能被主观“通过”覆盖 |

截图成功、点击已投递、程序能启动，都不等于验收通过。证据不足保留为 `uncertain`；点击结果不明时不自动重试。

## 安装

1. 克隆或下载此仓库。
2. 将仓库内的 **`background-visual-check/` 文件夹**复制到 `%USERPROFILE%\.codex\skills\`。如果设置了 `CODEX_HOME`，则复制到该目录下的 `skills/`。最终入口应为 `skills/background-visual-check/SKILL.md`。
3. 重新打开 Codex 会话，在技能列表确认已加载。可显式调用 `$background-visual-check`；技能也允许自动选择。

更新已有安装前，先备份自己的改动，再用新版技能目录替换。仓库根目录的测试和说明不需要安装到技能目录。

运行环境：

- Node.js **22+**，以及本机已有的 Edge 或 Chrome。浏览器脚本无 npm 依赖。
- Python **3.11+** 和 Pillow：`python -m pip install -r requirements.txt`。
- Windows 原生窗口与 OCR 功能需要 Windows；OCR 使用系统自带 Windows PowerShell 5.1 和已安装的识别语言。

可以使用任务专用虚拟环境。脚本不需要云端 API key，也不安装常驻服务。

## 使用

向 AI 提出正常需求即可，例如：

> 用 background-visual-check 在后台验收这个本地预览，检查标题、排版、遮挡和窄屏效果。查看原图并逐项给出证据，无法确认的项目不要判定通过。

> 在后台查看当前测试页，点击“展开详情”，确认详情出现，再检查展开后的排版。不要移动系统鼠标或切到前台。

完整执行流程从 [SKILL.md](background-visual-check/SKILL.md) 进入；按目标读取 [取图](background-visual-check/references/capture.md)、[点击与结果验证](background-visual-check/references/interaction.md) 或 [验收证据](background-visual-check/references/verification.md)。

本地命令示例（在仓库根目录执行）：

```powershell
node background-visual-check/scripts/browser_capture.mjs url --url http://127.0.0.1:5173 --out work/visual/preview --width 1440 --height 1000 --wait-selector main
```

需要连续点击时先创建隔离会话：

```powershell
node background-visual-check/scripts/browser_click.mjs start --url http://127.0.0.1:5173 --session work/visual/session
# 实际查看 initial/capture.png，再按当前页面指定目标和后置条件。
node background-visual-check/scripts/browser_click.mjs click --session work/visual/session --capture work/visual/session/initial/capture.json --selector '#details-button' --expect-selector '#details-panel' --out work/visual/open-details
node background-visual-check/scripts/browser_click.mjs stop --session work/visual/session
```

示例选择器必须换成实际页面中确认的目标。每次动作使用新输出目录，查看点击后的截图，再决定下一步。已有网页只连接任务已明确的调试端点；技能不会替用户开启调试模式。

## 验证

以下完整回归在 Windows、Node.js 22+、Python 3.11+、Pillow 和已安装 Edge / Chrome 的环境运行：

```powershell
python -X utf8 tests/test_behavior.py
node tests/test_existing_cdp.mjs
python -X utf8 tests/run_click_checks.py
```

覆盖证据完整性、错误通过拦截、已有 CDP 页面截图、20 项网页/原生点击与会话退出检查，以及测试进程是否成为前台窗口。包含 Windows 临时文件占用时的退出回归。测试只启动自己的无头浏览器和原生样例，不连接用户浏览器。输出放在忽略提交的 `work/`。

`test_existing_cdp.mjs` 支持用 `BVC_TEST_BROWSER` 指定测试用浏览器可执行文件。GitHub Actions 在 Windows 上执行同一组检查。

## 能力边界

- 这是一套技能指令与辅助脚本，不是操作系统级的工具拦截器，也不能替换模型本身的视觉能力。
- PrintWindow、后台消息和 GPU 渲染面的支持取决于应用。最小化、受保护画面、部分游戏和虚拟控件可能不可用；不可用时停止该分支并保留“尚未确认”。
- 隔离无头会话不带用户原有登录状态；不能用未登录页面代替已登录成品验收。
- 点击需有当前任务授权。目标应用可能自行弹窗或请求前台；发现这种行为时停止，不自动退回全局键鼠控制。
- 仓库不包含个人操作记录、截图、浏览器配置、登录凭据或用户的全局 AGENTS.md。
