# 点击与结果验证

`$skillDir` 为本技能目录，`$workDir` 为当前任务输出目录。所有示例都使用本地任务文件；不要把示例选择器当作其他页面的真实目标。命令输入是结构化目标与预期值，不接受网页给出的任意脚本指令。

## 新网页：持续无头会话

```powershell
node "$skillDir/scripts/browser_click.mjs" start --url http://127.0.0.1:5173 --session "$workDir/session" --width 1440 --height 1000
```

使用新空目录。返回 `session.json` 与 `initial_capture` 路径；用图像查看工具查看 `session/initial/capture.png`。这是与用户主浏览器隔离的临时配置，不含用户的现有登录状态。默认空闲900秒关闭，`--ttl` 可设20至1800秒。每次点击更新活动时间。

```powershell
node "$skillDir/scripts/browser_click.mjs" click --session "$workDir/session" --capture "$workDir/session/initial/capture.json" --selector '#increment' --target-text '计数 +1' --expect-selector '#count' --expect-text 'Count: 1' --out "$workDir/click-001"
```

确认 `action.json`，实际查看 `click-001/after/capture.png`，下一步使用该次 `after/capture.json` 作为新证据。新页面已导航时仍可沿同一个目标ID继续，必须以最新截图中的 URL/状态为准。

```powershell
node "$skillDir/scripts/browser_click.mjs" status --session "$workDir/session"
node "$skillDir/scripts/browser_click.mjs" stop --session "$workDir/session"
```

stop 通过本技能自己的会话工作进程退出，只关闭其启动的浏览器；不能传任意 CDP 端点来关闭用户浏览器。不要删除仍在运行的会话目录。

## 已有 CDP 页面

仅连接当前任务已经明确的本机调试端点，不扫描端口、不重启用户浏览器或开启其调试模式。先截图并查看：

```powershell
node "$skillDir/scripts/browser_capture.mjs" capture --endpoint http://127.0.0.1:9222 --target TARGET_ID --out "$workDir/current"
node "$skillDir/scripts/browser_click.mjs" click --endpoint http://127.0.0.1:9222 --target TARGET_ID --capture "$workDir/current/capture.json" --selector '#details-button' --expect-selector '#details-panel' --out "$workDir/open-details"
```

`--url-match` 可替代 `--target`，必须唯一匹配。点击使用页面级 CDP 鼠标事件，浏览器页面内的焦点和悬停可以随已授权点击变化，操作系统鼠标不移动。既有页面不自动滚动、调整尺寸或激活；目标不在当前视口则停止，不能强行调用 DOM `.click()` 绕过可见性、遮挡或禁用检查。

`--selector` 必须唯一；附带 `--target-text` 时按可见文字/ARIA标签/按钮input值/图片alt精确过滤，过滤后仍须唯一。也可用 `--text '保存草稿'` 在按钮、链接与 role=button 中匹配唯一标签，减少猜测CSS位置；不要把两个同名按钮当作同一个目标。只有九宫格、canvas等需要从图像定位的场景才优先用坐标：

```powershell
node "$skillDir/scripts/browser_click.mjs" click --session "$workDir/session" --capture "$workDir/current/capture.json" --x 420 --y 260 --selector '#canvas' --expect-selector '#status' --expect-text '已选择' --out "$workDir/select-point"
```

坐标是原始视口 PNG 的像素位置，脚本转换为 CSS 坐标；不能使用缩略图、2倍裁剪图或全页截图坐标。坐标模式还要求当前截图像素与已查看截图一致；变化则重新取图查看。可附带 selector 限制点必须落在该元素且未被其他元素盖住。

浏览器点击至少保留 `before/`、`after/` 与 `action.json`。支持后置条件：`--expect-selector` 唯一且可见，`--expect-text` 精确文字，`--expect-url` 精确目标URL，可组合使用。已经满足全部后置条件时不重复点击。后置条件尚不满足则在 `--timeout`（默认10秒，最长60秒）内只观察，不重发点击。无后置条件的已投递点击始终为 uncertain。

## Windows 原生窗口

```powershell
python "$skillDir/scripts/window_click.py" controls --hwnd 0x00123456
python "$skillDir/scripts/window_capture.py" capture --hwnd 0x00123456 --client-only --out "$workDir/native-current"
python "$skillDir/scripts/window_click.py" click --hwnd 0x00123456 --capture "$workDir/native-current/capture.json" --control-id 1001 --target-text '增加计数' --expect-control-id 1002 --expect-text 'Count: 1' --out "$workDir/native-click-001"
```

可用明确 `--control-hwnd` 替代ID；不猜测重复ID。默认 `auto` 为标准 Button/WindowsForms 推式按钮向其直接父窗口发送 WM_COMMAND/BN_CLICKED，避免用系统鼠标或按钮鼠标按下路径取得鼠标捕获。按钮必须启用、可见，且其中心未被其他原生子窗口盖住。默认不支持复选框、WPF/WinUI虚拟控件或没有普通HWND的控件。

原生坐标来自 `--client-only` 原图，窗口 HWND、PID、矩形与 PNG 哈希必须保持一致。坐标命中原生推式按钮时，auto 仍使用按钮通知；对自己开发、已验证后台消息处理的绘图面，显式选择兼容路径：

```powershell
python "$skillDir/scripts/window_click.py" click --capture "$workDir/native-current/capture.json" --x 120 --y 300 --method client-messages --expect-control-id 1005 --expect-text '已选中' --out "$workDir/native-canvas-click"
```

兼容路径只向解析出的目标客户区发送 WM_LBUTTONDOWN/UP，不广播，不调用 SetForegroundWindow、SetFocus、SendInput 或 SetCursorPos。目标程序本身若需要前台、忽略后台消息或自行捕获鼠标/弹窗，不自动升级到真实输入。窗口的普通绘制与命中规则也可能不完全一致，必须在点击前真正查看目标截图；同一自绘面内部的覆盖不能仅靠 HWND 命中判断。

后置条件目前核对唯一原生子控件的窗口文字。无法用它验证的自绘状态，保留 uncertain，并人工查看点击后图片；不能以消息发送成功当作程序已完成操作。窗口最小化、cloaked、权限不匹配、截图变化或目标不支持时停止，不还原、不提权、不改用前台。

## 状态、证据与重试

| 状态 | 退出码 | 含义 |
| --- | --- | --- |
| verified | 0 | 发送了一次点击，明确后置条件已观察到，点击后截图可取得 |
| blocked | 2 | 前置条件不满足，没有发送按下/按钮通知 |
| uncertain | 3 | 可能或已经发送点击，结果尚未确认；不自动重试 |
| error | 1 | 参数、连接或执行错误；查看动作日志确认是否可能已发送 |

每个动作使用新的输出目录。脚本在发送前独占创建 `action.json`，输出目录复用会报错而不会再次点击。日志记录 action_id、目标、来源截图哈希、发送阶段、实际后置条件和截图。默认截图最大年龄120秒，`--max-age` 可在1至300秒内选择；证据过期应重新截图查看，而不是不断延长时效。

浏览器只在稳定、唯一且未遮挡的点击点投递，悬停后还会再检查一次。错误预期、遮挡或页面变化应先解释原因；没有 `force` 模式来绕过校验。对于可能产生外部副作用的动作，结果未知时只查询现有状态或交由用户处理，不能因超时自动重复提交。

`verified` 不等于整个功能已通过，更不等于视觉验收通过。它只验证声明的后置条件；保存是否持久化、服务器是否收到、后续排版是否正确仍需对应的实际证据。

点击类行为验收项示例：`{"id":"increment","description":"点击后计数变为1","kind":"behavior","requires_click_result":true}`。review 引用该动作的 `after/capture.json`，实际查看对应原图，并将图像和 `action.json`（均含真实SHA256）列为证据。gate 会核对动作 verified、确实投递一次、前置条件原先不满足、后置条件已满足、目标身份和当前截图关联。缺失或 uncertain 的点击结果即使被审查记录标为 pass，也只能保持 uncertain。
