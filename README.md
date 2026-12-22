# 衣答 · 服装 AI 客服项目

面向男女装单店铺的 AI 客服演示项目，电脑端优先。后端为 FastAPI + SQLite，前端为 React + TypeScript + Ant Design，本地检索使用 BGE 小模型，默认关闭云端生成调用。

## 功能范围

- 买家聊天：选码、面料/洗护/发货/退换政策问答、图片观察、人工接管
- 管理端：知识配置、会话复核、商品与订单演示、模型设置、审计记录
- 规则与检索分离：已发布知识引用、按条件判断售后、缺信息先追问
- 可复现测试：包含买家模拟修复回归测试（`tests/test_buyer_sim_fix_*.py`）

## 目录结构

```text
backend/        FastAPI 后端、Pydantic 模型、检索与业务规则
frontend/       React + TypeScript + Vite 前端源码
scripts/        本地启停、管理员初始化、模型检查与验收辅助脚本
tests/          回归测试与测试夹具
evaluation/     脱敏后的测试夹具数据（仅演示用）
data/           运行库、附件、模型（已被 .gitignore 排除）
```

## 快速启动

要求：Python 3.12、Node.js 24（或满足 `frontend/package.json` 的 Node 版本）。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.\.venv\Scripts\python.exe -m pip install -r backend\requirements-model.txt
npm.cmd --prefix frontend ci --no-fund --no-audit
copy .env.example .env
```

首次使用前：

```powershell
# 初始化本地管理员（交互式输入至少 12 位密码）
.\.venv\Scripts\python.exe scripts\init-admin.py

# 可选：检查本地模型文件
.\.venv\Scripts\python.exe scripts\model-probe.py verify-model

# 构建前端并由 FastAPI 托管
npm.cmd --prefix frontend run build
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-local.ps1
```

访问：

- 买家：`http://127.0.0.1:8010/chat`
- 管理员：`http://127.0.0.1:8010/admin/login`

## 环境变量与安全

- 复制 `.env.example` 为 `.env` 后填写自己的模型地址和密钥；**不要把 `.env` 提交到仓库**。
- `CLOUD_CALLS_ENABLED=false` 为默认值，关闭云端调用；开启前请自行确认授权和费用。
- 如通过 HTTPS 域名或内网穿透访问，请设置 `COOKIE_SECURE=true`，并将实际访问域名加入 `ALLOWED_ORIGINS`。
- 演示/公网分享前，请使用独立的演示数据库与演示附件目录，不要使用真实聊天记录或个人照片。
- 本项目是单店铺本地演示版本，未做公网生产容量、并发与运维保障验收。

## 测试

测试必须使用隔离数据库，不能直接指向日常库：

```powershell
$testRoot = Join-Path ([System.IO.Path]::GetTempPath()) ('yida-test-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $testRoot | Out-Null
$env:DATABASE_PATH = Join-Path $testRoot 'test.sqlite3'
$env:ATTACHMENTS_DIR = Join-Path $testRoot 'attachments'
$env:CLOUD_CALLS_ENABLED = 'false'
.\.venv\Scripts\python.exe -m pytest -q
```

仓库内包含买家模拟与相关回归测试（482 项）；涉及私有评测素材和真实图片的验收脚本未随仓库发布。

## 许可与声明

本项目为个人学习与作品集项目，商品、政策和对话数据均为演示/模拟用途；不包含真实交易、订单、库存或退款操作。