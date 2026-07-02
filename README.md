# Space_Schedule

一个基于 Python + PySide6 + SQLite 开发的 Windows 本地桌面日程管理软件。
简约、安静的"星空 RPG 风格"，数据全部保存在本地。

当前版本：**v0.1.1**（任务管理基础版）

## 技术栈

- Python 3.10
- PySide6
- SQLite（sqlite3 标准库）
- pytest
- Git

## v0.1 功能

- 首页总览：今日待完成 / 已完成 / 完成进度、未来 7 天待办
- 任务总览：新建、编辑、删除、标记完成 / 未完成，排序（支持升序 / 降序切换）与状态筛选
- 左侧导航：首页、任务总览、日历计划、目标中心、周总结、忏悔页、设置
  （后五个模块为占位页，将在后续版本开发）
- 本地 SQLite 存储与迁移框架，重启后数据保留

## 数据位置

用户数据不在项目目录中，统一保存在：

```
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

## 项目结构

```
app/
├─ main.py            应用装配与启动
├─ config/paths.py    统一路径服务（%APPDATA% 定位）
├─ database/          连接封装、迁移框架、仓储
├─ models/            数据模型与枚举
├─ services/          业务规则与输入校验
├─ ui/                主窗口、页面、对话框、主题
└─ utils/logger.py    日志配置
tests/                 pytest 测试
run.py                 启动入口
```
