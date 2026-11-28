# 岩土工程勘察数据管理系统

岩土工程师、钻探技师和试验员共同管理勘察钻孔数据，记录岩土样品试验结果，核验地层分层后按勘察规范编制报告。

这是一个前后端分离的管理平台：前端 Vue 3 + Vite + TypeScript，后端 FastAPI（Python）。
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
| 项目登记 | `project_register` | 勘察项目 | 项目编号、项目名称、工程地点 |
| 钻孔记录 | `borehole_record` | 钻孔档案 | 钻孔编号、所属项目、钻孔深度 |
| 地层划分 | `stratum_layer` | 地层记录 | 所属钻孔、层序编号、层底深度 |
| 土样采集 | `soil_sample` | 土样档案 | 样品编号、取样钻孔、取样深度 |
| 室内试验 | `lab_test` | 试验记录 | 试验编号、样品编号、试验项目 |
| 原位测试 | `in_situ_test` | 测试记录 | 测试编号、测试钻孔、测试类型 |
| 岩样鉴定 | `rock_sample` | 岩样档案 | 岩样编号、取样钻孔、岩石名称 |
| 水文观测 | `groundwater_obs` | 水文记录 | 钻孔编号、初见水位、稳定水位 |
| 钻探日志 | `drilling_log` | 钻探记录 | 钻孔编号、钻进回次、进尺深度 |
| 测绘布点 | `survey_point` | 测点档案 | 测点编号、所属项目、坐标X |
| 剖面图编绘 | `profile_section` | 剖面资料 | 剖面编号、所属项目、剖面起点 |
| 承载力分析 | `bearing_capacity` | 分析结果 | 分析对象、持力层深度、承载力特征值 |
| 物探测试 | `seismic_survey` | 物探数据 | 测线编号、测试方法、测线长度 |
| 参数统计 | `parameter_stat` | 统计成果 | 统计范围、参数名称、样本数量 |
| 勘察报告 | `survey_report` | 报告编制 | 报告编号、所属项目、报告章节、钻孔编号、校核区段 |
| 缺证补勘单 | `supplement_order` | 补勘单 | 补勘单号、钻孔编号、欠缺区段、已补覆盖 |
| 质量审查 | `quality_check` | 审查记录 | 审查对象、审查类型、审查标准 |
| 仪器标定 | `equipment_calib` | 标定记录 | 仪器名称、仪器编号、标定日期 |
| 数据归档 | `data_archive` | 归档档案 | 归档对象、归档类型、数据量 |

## 约定

- 全部模块共享前端工作台和一套资源路由。各模块的业务规则位于 `backend/app/services/`。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 缺证补勘流程

勘察报告遇到岩芯记录不连续时，按孔段分别校核，缺失钻深转成缺证补勘单：

1. 勘察报告登记时填写 `钻孔编号` 与 `校核区段(m)`；同一 `报告编号` 下可以有多个
   可分别校核的孔段（例如 ZK-A1 的 19.0-22.0m 与 38.0-38.5m）。
2. 校核员 `提交校核`（`POST /api/survey_report/{id}/check`）时，系统只用同项目、
   同钻孔、有真实取样区间的岩样核对覆盖。签收范围按区间求交计算，缺 0.5 米也算
   未覆盖，不能并入已鉴定的整段。回执包含 `已签收区段(m)`、`欠缺区段(m)`、
   `办件结果`（全部签收 / 部分签收 / 全部留待补齐）和关联的 `缺证补勘单号`。
3. 有欠缺时自动生成缺证补勘单（`supplement_order`），也可在导航栏的「缺证补勘单」
   独立入口登记和办理。
4. 补勘到件通过 `POST /api/supplement_order/{id}/arrivals` 或 `提交到件` 动作登记。
   到件必须同项目同钻孔，其他孔的连续采样会被拒绝；覆盖量按本单欠缺区间的并集
   重新计算，同一到件编号/样品重复提交只返回原结果，不会把 0.5 米加两次。
5. 欠缺区段补齐后报告自动回到 `待审定`；未补齐时 `审定通过`/`批准发布` 会被拒绝，
   未取得补齐证据的区段不能作为已复核的完整依据。

辅助表 `supplement_arrival` 只记录到件流水，与 `supplement_order` 一样不计入原有
18 个业务模块的总数和跨模块统计。
