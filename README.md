# TM-Agent

中国大陆商标注册的可行性评估与类别规划智能体。

## 当前状态

| 阶段 | 内容 | 状态 |
|---|---|---|
| M0 | 分类表结构化（45 类 / 群组 / 服务项编号） | 已完成（12,499 标准项 / 19,627 表外 / 492 群组；三案 70/70） |
| M1 | 单案跑通：口语原话 → 业务画像 → 类别 + 群组 + 项目 | 进行中（intake ✅ / route v1 ✅ / assemble ✅ / critic 未开始） |
| M2 | 端到端：出建议书 | 未开始 |
| M3 | 评测基线（金标 3 案 × 输入三档） | 未开始 |

## 目录

```
trademark-agent/
├── src/tm_agent/        核心代码
│   ├── config.py        路径、版本、常量
│   ├── db.py            SQLite schema 与连接
│   ├── catalog.py       分类表导入与查询（工具层底座）
│   └── intake.py        口语原话 → 业务画像（渠道剔除、载体留痕）
├── scripts/
│   ├── tm.py            CLI 入口
│   └── ocr_dump.py      OCR 探针（需外部 Python，仅构建期用）
├── data/
│   ├── knowledge/       知识库：官方 PDF 原件 + manifest（见下）
│   ├── intake/          intake 词表（lexicon.json，手工维护）
│   ├── runs/            每次推理的输入与结果留存（可重放）
│   ├── tm.db            SQLite 数据库（生成物）
│   ├── catalog/         分类表结构化数据
│   └── pages/           渲染出的页面图片（中间产物）
├── docs/                设计文档
└── tests/
```

## 知识库（data/knowledge）

项目的所有事实来源都在项目内，不依赖外部下载目录。

| 文件 | 内容 | 形态 |
|---|---|---|
| `商品与服务项目-20261204.xlsx` | **权威主表**：45 类 / 类似群 / 项目 / 五方 / 编码 / 类型，32,127 行 | 原生表格，直接入库 |
| `ncl-13-2026-changes.pdf` | 2026 版变动说明，10 页 | 有文字层，可直接提取 |
| `ncl-13-2026-full.pdf` | 区分表正文 279 页（**已退役**，仅作人工核对） | 扫描件，无文字层 |
| `manifest.json` | 来源、页数、SHA256、提取方式 | — |

校验完整性：

```powershell
Get-FileHash "data\knowledge\商品与服务项目-20261204.xlsx" -Algorithm SHA256
```

哈希与 `manifest.json` 不一致，说明文件被替换过，需要重新导入。

## 运行

```powershell
# 激活环境
.venv\Scripts\Activate.ps1

# 初始化数据库
python scripts\tm.py init-db

# 导入 45 类起始页索引
python scripts\tm.py load-index

# 导入权威分类数据（标准项 + 表外名称 + 群组）
python scripts\import_catalog_xlsx.py --xlsx "data\knowledge\商品与服务项目-20261204.xlsx"

# 查看状态
python scripts\tm.py stats

# 用真实案件回归校验
python scripts\verify_case.py --case data\cases\C001-quanxingdun\case.json

# 把客户口语原话整理成业务画像（intake 层，见 docs/intake.md）
python scripts\tm.py profile --text "我是做私域社群的，社群内会分享行业资讯和爆款视频拆解教程"

# 按名称模糊检索项目（跨标准项与表外名称）
python scripts\tm.py search --q 云计算 --class 42

# 批量核验一组项目名能否申报（三态 + 近似建议）
python scripts\tm.py validate --names "为商品和服务的买卖双方提供在线市场|云计算|编造的名字"
```

## 关键约定

1. **编号只来自 `catalog_item` 表**。任何输出里的六位编号必须能被 `check_item` 命中，否则视为幻觉。
2. **三态判定**：标准名称（有六位编码）/ 表外可接受名称（无编码，`catalog_extra`）/ 不规范名称。
   区分方式来自官方导出表的「商品编码」列是否为空，不是我们的猜测。
3. **类似群进主键**：同一个名称可以跨多个类似群（`060227 小五金器具` 属 0607/0608/0609），
   丢一个群就漏一次近似判定，所以 `(code, name, group_no)` 才是主键。
4. **页码换算**：印刷页码 + 26 = PDF 页码（仅退役的 PDF 路线需要）。
5. **版本**：`edition = 'NCL13-2026'`。当前实现是整表重灌（单版本），
   README 早前写的「历年并存」属文档超前于实现，待定：主键加 `edition` 还是明确只保一版。
6. **渠道不是商品**：客户说的「私域」「社群」「抖音」不参与类别判断，
   由 `data/intake/lexicon.json` 统一剔除并留痕；自建载体（App/小程序/网站）另判。

## 依赖说明

运行时依赖见 `requirements.txt`（openpyxl、pymupdf）。pymupdf 仅用于读退役 PDF 做人工核对。
早前的 OCR 链路（`ocr_tiles.py` / `build_class.py` / `merge_class.py`）保留在 `scripts/archive/`，
只作历史留档：它会被行高切坏、且漏行不报错，已由官方导出表取代。
