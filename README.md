# 案例归因台

本地文本分类模型根据标注案例判断问题归属类别，展示判断依据，并将低置信度预测交给人工复核。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 案例登记 | `case` | 案例 | 案例描述、收集渠道、收件日期 |
| 分类树 | `category` | 类别 | 类别名称、父级类别、判定说明 |
| 标注样本 | `annotation` | 标注样本 | 案例编号、标注类别、标注人员 |
| 模型版本 | `model` | 模型版本 | 版本号、训练日期、训练样本数 |
| 预测结果 | `prediction` | 预测结果 | 案例编号、预测类别、置信度 |
| 置信度规则 | `confidence` | 置信度规则 | 规则名称、最低阈值、适用类别 |
| 人工复核 | `review` | 人工复核 | 预测编号、复核人员、复核意见 |
| 纠错反馈 | `feedback` | 纠错反馈（含东站/西站改判票） | 预测编号、错误说明、正确类别、票号、站点、案例编号、办理结果 |
| 性能指标 | `metric` | 性能指标 | 指标名称、当前值、基线值 |
| 指标结算单 | `settlement` | 结算单 + 格子报告 + 报告引用 | 结算单号、基线/复算误分数、接纳改判数、移动明细、冲突拦截 |
| 实体提取 | `entity` | 实体提取 | 案例编号、实体名称、实体类型 |
| 关键词映射 | `keyword` | 关键词映射 | 关键词、映射类别、权重系数 |
| 批量处理 | `batch` | 批量处理 | 任务名称、案例数量、开始时间 |
| 数据来源 | `source` | 数据来源 | 来源名称、来源类型、接入方式 |
| 导出报告 | `export` | 导出报告 | 报告名称、时间范围、包含类别 |
| 审计追踪 | `audit` | 审计追踪 | 操作时间、操作类型、操作人员 |
| 阈值配置 | `threshold` | 阈值配置 | 配置名称、阈值参数、生效范围 |
| 重训触发 | `retrain` | 重训触发 | 触发原因、触发时间、新增样本数 |
| 对比视图 | `comparison` | 对比视图 | 对比名称、版本A、版本B |
| 标签建议 | `tag` | 标签建议 | 案例编号、建议标签、关联案例 |
| 超时提醒 | `overdue` | 超时提醒 | 案例编号、超时时长、提醒次数 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 指标结算单（纠错重新计入模型误分数字）

`settlement` 模块在通用资源管道之外提供专用流程接口（路由 `app/routers/settlement.py`，
领域引擎 `app/services/settlement.py`），前端入口为导航「指标结算单」(`/settlement`，
`frontend/src/views/SettlementView.vue`)。它解决的场景：东站、西站的改判票指向同一个
误分类案例 C16；东站票被独立结算工作台领取后断线、同票多次送达、异地先办后回交实收
材料；西站票迟到时另一质检员已发布新对比结果。

核心不变量（全部由后端单写事务 + SQLite 幂等表保证）：

1. **报告快照冻结**：`POST /api/settlement/reports` 建报告时写入格子（含数字与案例），
   之后任何改判都不改旧快照；`GET /api/settlement/reports/{报告编号}` 可按原格还原
   案例名册、当时格子数字与变化轨迹。每份报告的案例总数不随重复改判变化。
2. **同票多次送达只产生送达记录**：票以 `票号` 为稳定身份，送达以 `票号:送达编号`
   为幂等键；并发同键提交只有一次生效（`idempotency` 表 + `BEGIN IMMEDIATE`）。
3. **同一案例只扣一次**：采纳时抢占 `settled-case:{案例编号}` 键；东站 C16 采纳后，
   西站同案例票再办理只会得到「待核」（冲突对象记录在案），误分数字不二次扣减。
4. **回交同步回写**：`POST /api/settlement/tickets/{票号}/return-materials` 收实收材料，
   把异地分支的引用（`settlement_ref`）与实际参与错例同步回写主结算台账，不会只在对比
   分支上显示已办。
5. **按实际接纳复算**：`GET/POST /api/settlement/recompute` 与结算看板
   `GET /api/settlement/board` 返回
   `复算误分数 = 初版报告格子数字合计(基线) - 去重后已接纳案例数`，并回写
   `metric` 模块的「模型误分数字」行；`POST /api/metric/{id}/actions` 的
   `复算误分数字` 动作走同一引擎。
6. **经纠错反馈办理**：带 `票号` 的 feedback 记录执行 `确认纠错` 即进入结算引擎
   （幂等），东站票采纳、西站票冲突待核；同时自动生成标注样本并持久化跨模块写入。

主要接口：

| 方法与路径 | 用途 |
| --- | --- |
| `GET /api/settlement/board` | 结算单看板：复算指标、移动明细、票台账、引用、本次取用/西站待核/旧报告核对区 |
| `POST /api/settlement/reports` / `GET .../reports/{key}` | 建冻结格子报告 / 还原旧报告 |
| `POST /api/settlement/tickets/deliver` | 送达改判票（幂等） |
| `POST /api/settlement/tickets/{key}/claim\|disconnect\|remote-process\|return-materials\|adopt\|review` | 领取、断线、异地办理、回交材料、采纳、待核 |
| `POST /api/settlement/reconcile` | 结算核对，冲突票落「待核」 |
| `GET/POST /api/settlement/recompute` | 复算预览 / 复算并回写指标 |
| `/api/settlement`、`/api/settlement/{id}/actions` | 通用列表/登记/状态动作（结算单记录） |

前端「载入 C16/C17 验收场景」按钮按题面顺序写入：初版报告（C16 在物流格数字 7、
C17 在售后格数字 4）→ 东站票 D-E-1 → 领取 → 断线 → 西站票 → 西站 V2 更新报告
（物流格数字 6）→ 东站第二次送达 D-E-2。随后在票台账上依次操作
「异地办理 → 回交材料 → 办理反馈原件」，再对西站票「核对待核」，即可看到
误分数字 11 → 10、唯一引用办结、两张票分别为已采纳/待核、最初报告仍按原格打开两笔。
