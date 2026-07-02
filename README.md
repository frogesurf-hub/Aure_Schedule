# Space_Schedule

一个基于 Python + PySide6 + SQLite 开发的 Windows 本地桌面日程管理软件。
简约、安静的“星空 RPG 风格”，数据全部保存在本地。

当前版本：**v0.2.0**（延期与当前逾期管理已完成）

## 技术栈

- Python 3.10
- PySide6
- SQLite（sqlite3 标准库）
- pytest
- Git

## 已实现功能

- 首页总览：今日待完成 / 已完成 / 完成进度
- 首页独立“已逾期任务”区域与未来 7 天待办
- 任务总览：新建、编辑、删除、标记完成 / 未完成
- 任务延期：保留截止时间、支持多次延期并记录完整历史
- 当前逾期判定：按当前截止日期和可选截止时间即时计算
- 派生状态筛选：全部 / 未完成 / 已延期 / 已逾期 / 已完成
- 截止日期、重要程度、创建时间的升降序排序
- 逾期事件基础记录：去重，并在完成或延期时标记解决方式
- 本地 SQLite 存储与版本化迁移，保留 v0.1 已有任务
- 左侧导航：首页、任务总览，以及日历计划、目标中心、周总结、忏悔页、设置占位入口

数据库中的任务基础状态仍只有 `pending` 和 `completed`。`delayed` 与 `overdue`
只在展示和筛选时派生，不写入 `tasks.status`。

## 暂未实现

v0.2 不包含提醒、Windows 通知、系统托盘、开机启动、目标系统、周总结、
本地 AI / Ollama，以及忏悔页正式 UI。导航中的相关页面仍为占位页。

## 数据位置

用户数据不在项目目录中，统一保存在：

```text
%APPDATA%\Space_Schedule\
├─ data\space_schedule.db   数据库
└─ logs\space_schedule.log  运行日志
```

## 运行

```powershell
Set-Location "F:\Ai_project\Space_Schedule"
.\.venv\Scripts\python.exe run.py
```

## 测试

```powershell
.\.venv\Scripts\python.exe -m pytest
```

测试数据库由 pytest 写入临时目录，不会触碰用户真实数据。

## 项目结构

```text
app/
├─ main.py            应用装配与启动
├─ config/paths.py    统一路径服务（%APPDATA% 定位）
├─ database/          连接封装、迁移框架、任务/历史仓储
├─ models/            任务、延期历史、逾期事件数据模型
├─ services/          业务规则、派生状态与事件协调
├─ ui/                主窗口、页面、对话框、主题
└─ utils/logger.py    日志配置
tests/                 pytest 测试
run.py                 启动入口
```