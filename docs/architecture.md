# 架构与模块边界

## 启动方式

- 项目根目录的 `main.py` 是唯一主程序入口。它把同目录下的 `src/` 加入 `sys.path`，再调用 `app.main()`。
- `src/` 直接放源代码，不嵌套包目录：`app.py`、`domain.py` 以及 `core/`、`channels/`、`platform_win/`、`storage/`、`ui/`。
- `src/app.py` 是唯一的组装处：连接系统时钟、通道提供者、SQLite、Qt 主窗口、托盘、全局热键和会话监听。
- 图标等资源放在项目根目录 `resources/`。打包后 `app.resource_path()` 改用 `sys._MEIPASS` 下的 `resources/`。

## 模块分工

| 模块 | 职责 | 明确不做什么 |
| --- | --- | --- |
| `domain.py` | `TaskSpec`、任务范围校验、`TaskRecord`、`TaskProgress`、状态与停止原因 | 不导入 Qt、不调用 Win32、不读写数据库 |
| `core/clock.py` | 可注入的单调时钟协议及真实实现 | 业务逻辑不直接调用 `time.sleep` |
| `core/scheduler.py` | 以 `base + slot × interval` 计算绝对期限；晚到超过一个间隔返回跳过，严重超时返回告警 | 不发送输入、不持久化 |
| `core/task_ledger.py` | 发送前登记预留额度；分批结算；按实际发送量落盘 | 不决定“何时发送” |
| `core/controller.py` | 倒计时、运行、暂停、继续、停止、完成、恢复；在任务线程内驱动调度器与账本 | 不导入 Qt、不直接操作窗口或数据库连接 |
| `channels/base.py` | `Channel` 与 `InputBackend` 小协议、`SendResult` | 不处理界面 |
| `channels/mouse_pad.py` | 点击垫命中判定、遮挡/可见检查、鼠标守卫启停与运行时失败上报 | 不实现 Win32 调用细节 |
| `channels/helper_key.py` | 辅助键映射与发送 | 不改变鼠标或焦点 |
| `channels/calibration.py` | 10 次样本发送与 2 秒等待的纯流程 | 不判断 Tappo 累计数，结果由用户核对 |
| `platform_win/input_send.py` | 64 位 `INPUT` 结构、`SendInput` 的唯一调用边界 | 不决定点击落点 |
| `platform_win/window_probe.py` | 光标位置、窗口矩形、可见性、最小化、`WindowFromPoint` 命中检查 | 不保存任务状态 |
| `platform_win/mouse_guard.py` | 运行期低级鼠标钩子；拦截移出点击垫的事件并通知唤醒 | 不写盘、不更新界面、不做长工作 |
| `platform_win/hotkey.py` | 全局急停热键注册/注销与解析 | 不判断任务是否可开始 |
| `platform_win/session_power.py` | 锁屏/安全桌面/会话断开/显示变化监听；空闲睡眠控制；运行期 1ms 定时精度；输入桌面检查 | 不绕过锁屏或电源策略 |
| `storage/task_store.py` | SQLite 任务表、每日发送统计、预留登记、结算、异常恢复 | 不决定发送次数上限以外的业务规则 |
| `storage/settings_store.py` | 设置、通道校准与表单选择的原子 JSON 读写 | 不保存任务额度 |
| `storage/paths.py` | 优先使用项目根目录 `.temp\`，不可写时回退 `%LOCALAPPDATA%\WuwaTappoSupplement\` | 不写入除 `.temp` 外的项目目录 |
| `ui/` | 表单、点击垫、进度、按钮、托盘、格式化显示与确认对话框 | 不直接发送系统输入、不直接写任务数据库 |

## 状态机

主状态：`idle` → `countdown` → `running` ↔ `paused`，以及终态 `completed` / `stopped` / `failed`。

关键规则：

1. **新任务**：显式点击“开始” → 校验通道校准 → （长任务时二次确认）→ 注册全局急停热键 → 写入 `countdown` 记录 → 倒计时 3 秒 → 激活通道 → 写入 `running` → 第 1 次立即发送。
2. **运行中**：第 k 次预约槽使用 `base_time + slot × interval`。每次发送前重新检查用户命令、会话状态、鼠标守卫上报和通道就绪状态。
3. **晚到处理**：晚到不超过一个间隔仍发送；晚于一个间隔则先跳过该预约槽，不连续补发；原计划槽位走完后，再把缺少的目标次数按完整间隔补发，确保实际发送数等于设定总次数；严重超时（默认 `max(10 × 间隔, 5 秒)` 以上）自动暂停。
4. **暂停**：只在两次发送之间生效，当前完整按下/抬起不会拆开。按实际发送量结算并释放未用预留；卸载鼠标守卫；保留热键；任务参数只读。
5. **继续**：先用剩余次数继续同一任务，从“现在 + 一个完整间隔”开始等待下一次发送，不补发暂停期间欠下的次数。
6. **停止/急停**：结束当前任务并写入 `stopped`；保留记录。未完成记录可以按“以剩余次数新建”重新建任务，但需再次确认，也不会自动开始。
7. **完成**：发送数达到目标立即结算为 `completed`，不再发送任何一次；不自动开箱、不自动续跑。
8. **恢复**：应用启动时把上次 `running` / `countdown` 记录转为 `paused`。已登记但未确认的预留额度按“已经用过”计入 `sent_count`，差额记入 `conservative_deduction`，只可能少补、不会多补。

## 线程

- **Qt 主线程**：窗口、托盘、表单、校准询问、确认对话框、热键/会话服务启停。只把命令转发给控制器，并接收进度/状态信号。
- **任务线程**：`TaskController` 运行倒计时、调度器、账本、通道调用。进度回调限频为约每 100 ms 一次（每秒最多 10 次），经 Qt 信号排队回到界面。
- **鼠标守卫线程**：仅鼠标垫通道运行期间存在，安装 `WH_MOUSE_LL` 钩子并跑消息循环。钩子回调只记录逃逸标志并唤醒控制器。正常暂停、完成、停止、退出都会卸载；即使进程被强制结束，系统也会销毁钩子。
- **全局热键线程**：只在任务运行或暂停期间注册，独立消息循环；回调只设置控制器的停止请求。
- **会话监听线程**：隐藏消息窗口接收锁屏/会话断开/显示变化；失败时退回轮询。回调只向控制器提交暂停请求。

## 账本与恢复

SQLite 每批预留一个额度窗口（默认 10 次）：

1. 发送前 `ensure_reserved()`：若当前窗口已用完，则把下一批上限写入 `tasks.reserved_upto`，事务提交成功后才允许发送。
2. 每次成功发送：内存中 `sent_count + 1`。
3. 满批时 `checkpoint()`：以实际发送量结算一次，并推进窗口。
4. 暂停/停止/完成/失败：按实际发送量结算，释放未用预留。
5. 异常退出：下次启动 `recover_interrupted()`，对活动任务使用 `max(sent_count, reserved_upto)` 作为保守基线，并把差额记入 `conservative_deduction`。

表结构：

- `tasks`：通道、总次数、间隔、辅助键、状态、已确认发送数、预留上限、保守扣除、时间戳、停止原因。
- `daily_sends`：按本地日期累计工具确认发送量，只供界面查看，不设硬上限。

## 数据目录

- 优先目录：项目根目录下的 `.temp\`（不存在时自动创建，已加入 `.gitignore`）
- 打包后的程序：以 `.exe` 所在目录为根，`.temp\` 与 `.exe` 同级
- 回退目录：项目根目录不可写时的 `%LOCALAPPDATA%\WuwaTappoSupplement\`
- 设置：`settings.json`
- 任务库：`tasks.db`
- 日志：`logs\app.log`

日志只应包含启动信息、任务参数、通道、发送数、平均间隔和停止原因，不记录按键内容。程序不联网，不读取 Tappo 的配置、数据库、日志或进程内存。
