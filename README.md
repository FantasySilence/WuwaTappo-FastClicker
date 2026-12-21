# WuwaTappo 受控连点器

面向 Windows 10/11 x64 的任务式补充输入工具：由用户填写**总次数**和**间隔**，显式点击开始，按绝对时间表发送模拟输入，到数即停、暂停不欠账。支持两条互相独立的发送通道：

- **鼠标垫通道**：只向工具自己的点击垫发送完整的鼠标左键动作；每次发送前检查垫子可见、未被遮挡、光标在垫内；运行期间鼠标试图移出会被拦下并自动暂停。
- **辅助键通道**：发送一个少用的辅助键（默认 F24）的完整按下与抬起，不占用鼠标；用于较长时间的任务。

## 风险提示（请先阅读）

- 本工具只是生成模拟输入，**不保证 Tappo 当前版本会计数，也不保证不会被判定异常**。每条通道都必须先用 10 次输入实测计数。
- 官方《鸣潮》公平运营声明反对宏脚本等破坏公平的工具；桌宠绑定游戏账号，请在使用前自行判断账号风险。本工具不提供、也不承诺任何绕过计数或检测的办法。
- 十万次、接近三小时的长任务会放大规则风险和版本失效风险；期间请自行安排电源设置，工具不能绕过锁屏或电源策略。
- 只建议在普通桌面场景手动使用，不在游戏对局、带反作弊的受保护程序、远程或共享会话中启动。
- 不自动开箱、不读取 Tappo 数据、不联网、不随系统启动、不自动续跑。

## 运行

环境：Windows 10/11 x64、Python 3.11 及以上（推荐 3.12 x64）、PySide6。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe main.py
```

如果不想以可编辑方式安装项目，也可以直接安装依赖清单（已包含运行时和开发测试依赖）：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

入口是项目根目录的 `main.py`：它把 `src/` 加入导入路径后启动 Qt 应用。`src/` 下直接放源码，不嵌套包目录。

## 使用流程

1. 首次使用先点击“校准当前通道”，按提示记下 Tappo 当前累计数并发送 10 次，再核对是否恰好增加 10。两条通道需要分别校准；换辅助键后也要重新校准。
2. 填写总次数（1～9,999,999）和点击间隔（0.05～86400 秒）。间隔和等效频率会双向换算并同时显示，预计耗时实时更新。
3. 选择通道并点击“开始”。十万次或预计半小时以上的任务会再确认一次；倒计时 3 秒后开始。
4. 运行中参数只读。可以暂停、继续、停止；默认全局急停热键为 `Ctrl+Alt+X`，只在任务运行或暂停期间注册。热键注册失败时不允许开始。
5. 达到目标次数后任务自动停止；用户自己回 Tappo 核对累计数并手动开箱。停止或异常中断后不会自动续跑。

鼠标垫通道要求主窗口可见并最小化会自动暂停；辅助键通道可以最小化后继续运行，托盘提示会显示任务仍在运行。程序关闭、退出、锁屏、切换安全桌面、会话断开、显示变化、点击垫不可见或被遮挡、光标移出或输入接口拒绝事件时都会先停止发送并保存任务状态。

## 数据与日志

任务数据优先保存在项目根目录下的 `.temp\` 文件夹中；该文件夹不存在时会自动创建：

```text
<项目根目录>\.temp\
├─ settings.json      # 设置与通道校准记录
├─ tasks.db           # 任务、预留额度、恢复与每日统计
└─ logs\app.log       # 简短诊断（不含按键内容）
```

如果项目根目录不可写（例如打包后的程序放在受保护目录），会自动回退到 `%LOCALAPPDATA%\WuwaTappoSupplement\`，目录结构相同。
打包后的程序以 `.exe` 所在目录为根，因此任务数据文件夹 `.temp\` 与 `.exe` 位于同一目录。

任务在发送前先登记本批可用额度并落盘，再发送输入；正常暂停/结束按实际发送量结算；异常退出后重新打开只恢复到“已暂停”，已登记但未确认的少量额度按已经用过处理，界面会标出因恢复而保守扣除的数量。

## 开发与检查

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m mypy src
```

测试使用假时钟、假通道、假存储，不会真的点击桌面。输入结构体的真实调用验证使用隔离脚本手动进行：

```powershell
.\.venv\Scripts\python.exe tools\smoke_win32.py --mode mouse --count 10 --interval 0.1
.\.venv\Scripts\python.exe tools\smoke_win32.py --mode key --key F24 --count 10 --interval 0.1
```

## 打包

```powershell
.\.venv\Scripts\python.exe -m PyInstaller packaging\wuwa-tappo-supplement.spec --noconfirm
```

默认生成目录式程序 `dist\wuwa-tappo-supplement\`；也可以运行 `tools\build.ps1`（加 `-Installer` 时调用 Inno Setup，生成物依赖本机安装 Inno Setup）。安全软件可能提示输入注入与鼠标钩子，外部分发应签名，并在干净虚拟机中验证首次运行。

## 进一步阅读

- [架构与模块边界](docs/architecture.md)
- [通道校准步骤与失败记录](docs/calibration.md)
- [任务方案与完整范围](outline.md)（本机工作文档，未纳入版本控制）
