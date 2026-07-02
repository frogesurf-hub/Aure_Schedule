# Space_Schedule

一个基于 Python + PySide6 + SQLite 开发的 Windows 本地桌面日程管理软件。
简约、安静的“星空 RPG 风格”，数据全部保存在本地。

当前版本：**v0.3.1**（任务—目标关联版已完成）

## 技术栈

- Python 3.10
- PySide6
- SQLite（sqlite3 标准库）
- pytest
- Git

## 已实现功能

### 任务管理

- 首页今日统计、当前逾期任务与未来 7 天待办
- 任务新建、编辑、删除、完成 / 恢复未完成
- 任务延期、多次延期及延期历史
- 当前逾期派生判定与逾期事件基础记录
- 全部 / 未完成 / 已延期 / 已逾期 / 已完成筛选
- 截止日期、重要程度、创建时间的升降序排序
- 新建 / 编辑任务时可多选关联目标（含已完成、已归档目标）
- 任务总览以“首个目标 +N”显示紧凑关联摘要，悬停可查看完整列表

任务数据库状态仍只有 `pending` 和 `completed`；`delayed` 与 `overdue`
只在展示和筛选时派生。

### 目标中心

- 独立目标中心页面
- 年目标、学期 / 半年目标、月目标、周目标
- 目标新建、编辑、删除与手动进度维护
- 显式标记完成、恢复进行中、归档与恢复归档
- 按类型、状态筛选，并支持结束日期、创建时间、进度、类型排序
- 首页最多显示 3 个近期进行中目标
- 每个目标显示互斥的关联任务统计：完成、逾期、延期、普通未完成
- 关联任务详情按当前截止日期排序，并提供前往任务总览入口
- 首页当前目标显示“关联任务完成 X / Y”摘要
- SQLite v4 migration，可从 v0.3 原地升级并保留任务、目标及历史数据

目标进度达到 100% 不会自动完成；完成状态必须由用户主动确认。
任务与目标是多对多上下文关系：关联任务的状态变化只更新统计摘要，
不会自动修改目标进度或目标状态。

## 暂未实现

v0.3.1 不包含目标层级、自动目标进度 / 自动完成目标、子任务、周期任务、
分类与标签、提醒、Windows 通知、系统托盘、开机启动、周总结、
本地 AI / Ollama、忏悔页正式 UI、自动备份、搜索快捷添加、
云同步或账号系统。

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
├─ database/          连接、迁移、任务 / 目标 / 关联仓储
├─ models/            Task / Goal / 关联统计模型与枚举
├─ services/          任务、目标和关联统计业务规则
├─ ui/                主窗口、页面、对话框、主题
└─ utils/logger.py    日志配置
tests/                 pytest 测试
run.py                 启动入口
```