# 政务材料审批系统

基于 Hermes AI Agent 的政务材料审批系统，将 AI 鉴别过程可视化，让审批人员清晰地看到每一个鉴别步骤的推理逻辑。

## 项目概述

本项目是一个面向政务场景的材料真伪鉴别工作台，核心理念是"像老审批员一样思考"。系统采用视觉-语言大模型对上传的材料图片进行智能鉴别，支持多材料批量审批，并将 AI 的推理过程以流式方式实时展示。

## 技术架构

### 核心组件

1. **Web 服务层** (`server.py` - 端口 8902)
   - 基于 FastAPI 的 Web 应用
   - 用户认证、工单管理、规则配置
   - 代理转发至 Hermes Agent 服务

2. **Hermes Agent 服务层** (`hermes_agent_server.py` - 端口 8901)
   - Agent 运行时服务
   - 异步技能执行
   - SSE 流式事件推送

3. **Skills 层** (`skills/material_auth/`)
   - 材料鉴别技能
   - 视觉分析工具

## 项目结构

```
hermes-agents/
├── index.html              # 前端页面
├── server.py               # Web 服务 (8902)
├── hermes_agent_server.py  # Hermes Agent 服务 (8901)
├── .env.example            # 环境变量示例
├── .gitignore              # Git 忽略文件
├── SPEC.md                 # 设计规格
├── skills/
│   └── material_auth/      # 材料鉴别技能
│       ├── SKILL.md        # 技能说明
│       ├── service/        # 技能服务
│       │   ├── api.py
│       │   └── start.sh
│       └── tools/          # 技能工具
│           ├── __init__.py
│           └── vl_analyzer.py
├── data/                   # 数据存储 (git ignored)
│   ├── users.json
│   ├── orders.json
│   └── rules.json
└── uploads/                # 上传文件 (git ignored)
```

## 快速开始

### 前置要求

- Python 3.8+
- 视觉-语言大模型服务 (如 Qwen-VL, Claude-V 等)

### 1. 环境配置

```bash
# 复制环境变量配置
cp .env.example .env
# 编辑 .env 文件，配置 API Key 等
```

### 2. 启动 Hermes Agent 服务

```bash
# 在项目根目录启动
python hermes_agent_server.py
```

Hermes Agent 服务将在 `http://localhost:8901` 启动。

### 3. 启动 Web 服务

```bash
# 在新终端启动
python server.py
```

Web 服务将在 `http://localhost:8902` 启动。

### 4. 访问系统

在浏览器中打开 `http://localhost:8902`，使用以下默认账号登录：

- 用户名: `admin`
- 密码: `admin123`

## Skill 迁移至 Hermes 运行 API Server

### 技能结构

将技能迁移至 Hermes 框架，需要遵循以下目录结构：

```
skills/
└── <skill-name>/
    ├── SKILL.md              # 技能文档
    ├── service/              # 技能服务（可选）
    │   ├── api.py
    │   └── start.sh
    └── tools/                # 技能工具
        ├── __init__.py
        └── <tool-name>.py
```

### 技能配置

在 `hermes_agent_server.py` 中注册技能：

```python
# 技能注册示例
skills = {
    "identify-material": {
        "skill_path": "skills/material_auth",
        "entry_point": "identify"
    }
}
```

### 调用技能 API

```python
# 异步调用技能
POST /async-skills/{skill-name}
Content-Type: application/json
{
    "args": {...},
    "kwargs": {...}
}

# SSE 流式订阅
GET /async-events/{run_id}
```

## 审批 Agent 介绍

### 核心功能

1. **材料鉴别**
   - 支持多种材料类型（身份证、营业执照、合同等）
   - 视觉-语言模型分析图片内容
   - 多维度鉴别结果

2. **推理过程可视化**
   - 流式展示 AI 思考过程
   - 每一步推理都有清晰的说明
   - 支持展开/折叠历史步骤

3. **批量处理**
   - 多材料同时上传
   - 并行审批处理
   - 统一结果汇总

4. **人工复核**
   - 对存疑材料进行高亮标记
   - 支持人工确认和修正
   - 完整的审批链路追溯

### 审批流程

```
┌─────────────┐    ┌─────────────┐    ┌──────────────┐    ┌──────────────┐
│ 创建工单    │ -> │ 上传材料    │ -> │ 提交审批    │ -> │ 流式展示    │
└─────────────┘    └─────────────┘    └──────────────┘    └──────────────┘
                                                         │
                                                         v
                                              ┌──────────────┐
                                              │ 结果汇总    │
                                              └──────────────┘
                                                         │
                                                         v
                                              ┌──────────────┐
                                              │ 人工复核    │
                                              └──────────────┘
```

## 功能特性

### 1. 工单管理
- 创建、编辑、删除工单
- 按状态筛选工单
- 关键词搜索
- 批量操作（批量审批、批量停止）

### 2. 材料鉴别
- 多图片上传
- 实时 AI 鉴别
- 置信度评分
- 疑点标记

### 3. 审批规则配置
- 自定义鉴别规则
- 规则模板管理
- 适用材料类型配置

### 4. 用户管理
- 多角色权限管理
- 用户状态管理
- 操作日志记录

### 5. 数据安全
- 本地数据存储
- 权限隔离
- 操作审计

## API 文档

### Web 服务 API (8902)

| 接口 | 方法 | 说明 |
|------|------|------|
| `/api/auth/login` | POST | 用户登录 |
| `/api/auth/logout` | POST | 用户登出 |
| `/api/users` | GET | 用户列表 |
| `/api/users` | POST | 创建用户 |
| `/api/orders` | GET | 工单列表 |
| `/api/orders` | POST | 创建工单 |
| `/api/orders/{id}` | GET | 工单详情 |
| `/api/orders/{id}/submit` | POST | 提交审批 |
| `/api/orders/{id}/stream` | GET | SSE 流式事件 |
| `/api/orders/batch-cancel` | POST | 批量停止审批 |
| `/api/rules` | GET | 规则列表 |
| `/api/rules` | POST | 创建规则 |

### Hermes Agent API (8901)

| 接口 | 方法 | 说明 |
|------|------|------|
| `/async-skills/{skill-name}` | POST | 异步执行技能 |
| `/async-events/{run_id}` | GET | SSE 事件流 |
| `/skills/{skill-name}` | POST | 同步执行技能 |

## 开发指南

### 本地开发

1. 确保两个服务都在运行
2. 修改 `index.html` 刷新即可看到效果
3. 修改 Python 文件需要重启服务

### 扩展新技能

1. 在 `skills/` 目录下创建新技能文件夹
2. 按照技能结构编写代码
3. 在 `hermes_agent_server.py` 中注册技能
4. 重启 Hermes 服务

### 常见问题

见 [TROUBLESHOOTING.md](./TROUBLESHOOTING.md)

## 许可证

本项目仅供学习和研究使用。
