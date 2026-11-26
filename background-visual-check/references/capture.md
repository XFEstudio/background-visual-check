# 运行与取图

将 `$skillDir` 设为本 SKILL.md 所在目录，`$workDir` 设为任务输出目录。不要把示例变量照抄为空。优先复用已知运行时；`python` 仅为 WindowsApps 占位程序时，调用 `mcp__codex_app.load_workspace_dependencies` 获取实际 Python 路径。Pillow 缺失时在任务专用环境安装，不静默改变全局环境。

## 新网页：无头浏览器

```powershell
node "$skillDir/scripts/browser_capture.mjs" url --url http://127.0.0.1:5173 --out "$workDir/web" --width 1440 --height 1000 --wait-selector "main" --checks "$workDir/requirements.json"
```

支持 `file:///C:/.../index.html`。默认使用已安装 Edge/Chrome，也可 `--browser 'C:/.../chrome.exe'`。指定 `--wait-text '订单完成'` 等待关键内容，`--full-page` 抓完整页面；用另一目录、另一尺寸重跑移动端场景。完整页面截图不代表每个视口都正确。脚本默认不改网页状态，等待超时会保留截图并返回 uncertain。

`--checks` 在同一页面只读执行已冻结的文字/几何断言，写出 `web-assertions.json`，绑定需求文件哈希、截图哈希、URL 和实际视口。抓到有缺陷的图仍可返回 captured；缺陷状态由断言报告与最终 gate 判断，不得将捕获退出码当作验收结果。明确视口的断言使用视口截图；完整页面截图不改变断言采用的当前视口范围。

需要先点击新建页面时，使用 [后台点击](interaction.md) 中的持续无头会话，或复用已授权的 headless Playwright 会话。`browser_capture.mjs` 仍只负责截图与只读断言；点击由独立的 `browser_click.mjs` 显式执行。

无头模式使用临时、独立配置目录并在结束后关闭自己启动的进程。它不会附加用户主浏览器。不得把未登录页面替代为已登录成品来验收。

## 已有网页：只读 CDP

先从当前任务配置/会话确认实际调试端点；不要扫描全部端口。端点仅支持本机。

```powershell
node "$skillDir/scripts/browser_capture.mjs" targets --endpoint http://127.0.0.1:9222
node "$skillDir/scripts/browser_capture.mjs" capture --endpoint http://127.0.0.1:9222 --target TARGET_ID --out "$workDir/current-tab"
```

也可 `--url-match 'localhost:5173/editor'`，要求恰好匹配一个目标。抓取当前视口和 DOM 只读摘要，不调用 `bringToFront`、`Target.activateTarget`、滚动或视口修改。既有页面不支持 `--full-page`，避免为扩展截图改变用户滚动和页面大小。浏览器若只在激活后提供画面，则停止该分支。宿主浏览器工具限制仍然适用，不能借 CLI 绕开。

## Windows 后台窗口

```powershell
python "$skillDir/scripts/window_capture.py" list --title '预览'
python "$skillDir/scripts/window_capture.py" capture --hwnd 0x00012345 --out "$workDir/native"
```

`list` 只枚举可见顶级窗口及标题、进程、尺寸、最小化状态，不含屏幕像素。可用 `--pid` 缩小范围。`capture --title ...` 或 `--pid ...` 仅在唯一匹配时可用，推荐显式 HWND。

输出 `capture.png`、`capture.json`。默认抓窗口含边框，`--client-only` 仅客户区；裁剪坐标使用生成 PNG 的物理像素。隔离子进程有超时，避免 PrintWindow 持续阻塞。窗口最小化、DWM cloaked、无尺寸、黑/白/纯色图或 API 失败返回非零与 uncertain；从不自动还原窗口。后台帧是否为最新状态仍需界面内容/应用状态交叉确认，不能由成功返回值证明。

`foreground_before/after` 与 `foreground_unchanged` 为诊断信息；用户同时切换程序也会改变它，因此变化不必然证明脚本抢焦点。脚本从不调用激活、窗口移动、输入或桌面抓屏 API。

## 本地 OCR

```powershell
python "$skillDir/scripts/visual_evidence.py" ocr --image "$workDir/native/capture.png" --out "$workDir/ocr.json" --language zh-Hans-CN
```

使用 Windows 内置 OCR，离线输出行、单词、像素边框及来源哈希。指定语言未安装时如实失败；不要默默改语言。省略 `--language` 则采用系统配置。过大图片先分块；OCR 未识别到文字不是证明该文字不存在。需要交叉检查时在原图对应坐标复核，不能仅信 OCR。

## 原理与边界

- [PrintWindow](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-printwindow)：由目标程序绘制，可能阻塞或不实现有效内容。
- [CDP Page.captureScreenshot](https://chromedevtools.github.io/devtools-protocol/tot/Page/#method-captureScreenshot)：通过页面渲染面取图；此脚本不主动激活目标。
- [Windows OCR](https://learn.microsoft.com/en-us/uwp/api/windows.media.ocr.ocrengine)：本地文字及位置识别，结果可能有误。

这些方法不保证所有 GPU、游戏、DRM 或最小化界面可用。没有后台取图能力时，应明确说明视觉未完成，不能以静态源码推测画面。
