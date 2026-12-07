# 商标建议书工作台（TM-Agent）

给商标代理人用的建议书生成器。填商标名和客户业务描述，输出一份可以给客户看的 Word 建议书：报哪几类、每类报哪些项目、官费多少、在先有什么挡路。

原来手工做一单要小半天，现在一分半到两分钟出初稿，人复核一遍就能发。

## 能做什么

一条链路七步：

1. **名称合规前置筛查** —— 禁用标志、地名、显著性缺失、不良影响，命中就拦下，不浪费检索
2. **建档** —— 商标名、申请人、业务描述落盘，可中断可恢复
3. **判类** —— DeepSeek 三次采样投票，输出类别 + 类似群 + 具体项目
4. **近似检索** —— 驱动本地 Edge 登录商标局官网，按类检索在先商标
5. **选品** —— 按业务描述挑具体服务项目，控制在每类 10 项
6. **风险** —— 按类似群重叠、名称近似度分四档（必报/应报/问客户/防御）
7. **出报告** —— Markdown + Word，含核验清单和官费测算

## 快速开始

### 环境

Windows 10/11。Python 3.10（其他版本没测过）。

### 安装

```powershell
git clone <仓库地址> trademark-agent
cd trademark-agent
python -m venv .venv310
.venv310\Scripts\Activate.ps1
pip install -r requirements.txt
```

`rapidocr-onnxruntime` 第一次跑会下载约 15 MB 模型，需要联网。

### 配置密钥

```powershell
copy .env.example .env
notepad .env
```

填自己的 DeepSeek key。`.env` 已在 `.gitignore` 里，不会进仓库。

### 数据

仓库已经带了分类库 `data/tm.db`（45 类 / 492 群 / 12,499 标准项 / 19,627 表外名称），**开箱即用，不用导入**。

想自己从官方表重建：

```powershell
python scripts\import_catalog_xlsx.py --xlsx "data\knowledge\商品与服务项目-20261204.xlsx"
```

### 跑起来

网页版：

```powershell
python app\server.py
```

然后浏览器打开 `http://127.0.0.1:8765`。

桌面窗口版：

```powershell
python app\client.py
```

打包成单个 exe：

```powershell
pyinstaller --noconsole --onefile --icon app\icon.ico --name 商标建议书工作台 app\client.py
```

产出的 exe 放在 `dist\`，需要把 `app/`、`data/`、`src/`、`.venv310/` 一起放在 exe 同级目录。

## 检索功能的前置条件

第 4 步要登录商标局官网，这件事只能人工做一次：

1. 装 Edge
2. 用下面的命令开一个带调试端口的 Edge，手动登录 `https://wcjs.sbj.cnipa.gov.cn/`

```powershell
Start-Process "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" -ArgumentList "--remote-debugging-port=9222", "--user-data-dir=`"$PWD\data\edgeprofile`"", "--profile-directory=Default"
```

登录态存在 `data/edgeprofile` 里，之后脚本复用。这个目录不会进仓库。

**不登录也能用**，只是检索会返回空，报告里在先商标一节会标注"未检索"。判类、选品、官费测算都正常。

## 数据说明

随仓库提供（运行必需，都是公开数据）：

| 文件 | 内容 |
|---|---|
| `data/tm.db` | 商品分类库，5.5 MB，从官方导出表生成 |
| `data/knowledge/商品与服务项目-20261204.xlsx` | 官方导出表原件，32,127 行 |
| `data/knowledge/ncl-13-2026-changes.pdf` | 2026 版相对上一版的变动说明 |
| `data/knowledge/rules/商标驳回风险判定规则.md` | 驳回理由全集与商品类似判断口径 |
| `data/knowledge/manifest.json` | 来源、SHA256、提取方式 |

不随仓库（体积过大或含业务数据）：`注册商标基本信息.csv`（170 MB）、`image_26.zip`（1.7 GB）、区分表正文 PDF（107 MB），以及案件档案、检索结果、客户报告。这几项只在本地诊断用，主流程不依赖。

## 已知限制

- **名称近似靠 OCR 读缩略图。** 商标局接口不返回汉字名，只能抓图上文字识别。生僻字会认错（"开境"读成"π境"），两字名共用一个字的情况容易误判。报告里保留原图，人工核对那一列不能省。
- **拿不到对方的具体商品项目。** 接口只返回到类似群，同一群里"广告策划"和"广告牌出租"是否类似，还得看项目。标"撞车"的建议点开官网确认。
- **拼音和图形近似没做。** 同音异形（金玺 / 金喜）靠"仅一字之差"能抓一部分，图形商标完全没覆盖。
- **成功率是近似密度估算，不是法律结论。** 三档（高 / 较高 / 中），不设"低"——报就有机会，标低等于劝退。

## 目录

```
trademark-agent/
├── app/                     客户端
│   ├── client.py            桌面窗口（pywebview）
│   ├── server.py            零依赖 HTTP 服务，七步链路
│   └── index.html           单页前端
├── src/tm_agent/            核心模块
│   ├── config.py            路径与常量
│   ├── db.py                SQLite schema
│   ├── catalog.py           分类表导入与查询
│   ├── intake.py            口语原话 → 业务画像
│   ├── screen.py            名称合规前置筛查
│   ├── router.py            判类（多采样投票）
│   ├── llm.py               DeepSeek 调用
│   ├── namecheck.py         名称合规规则
│   ├── marks_ocr.py         缩略图文字识别与相似度
│   ├── assemble.py          选品组装
│   ├── report.py            报告生成
│   └── docx_export.py       Word 导出
├── scripts/                 命令行工具
│   ├── tm.py                CLI 入口
│   ├── search_marks.py      商标局近似检索
│   ├── build_risk.py        风险分级
│   ├── pub_fetch.py         公告页取核定项目
│   ├── cdp.py               Chrome DevTools 协议封装
│   ├── import_catalog_xlsx.py  官方表入库
│   └── archive/             早期 OCR 路线（历史留档）
├── data/
│   ├── knowledge/           知识库（见上）
│   ├── catalog/             导入中间件
│   ├── tm.db                分类库
│   └── cases/               案件档案（运行时生成，不进仓库）
├── docs/                    设计文档
└── tests/
```

## 技术约定

1. **编号只来自 `catalog_item` 表。** 输出里任何六位编号必须能被 `check_item` 命中，否则视为幻觉。
2. **三态判定**：标准名称（有六位编码）/ 表外可接受名称（无编码，在 `catalog_extra`）/ 不规范名称。区分依据是官方导出表「商品编码」列是否为空，不是猜测。
3. **类似群进主键。** 同一名称可跨多个类似群（`060227 小五金器具` 属 0607/0608/0609），丢一个群就漏一次近似判定，所以 `(code, name, group_no)` 才是主键。
4. **版本**：`edition = 'NCL13-2026'`，整表重灌，单版本。
5. **渠道不是商品。** 客户说的「私域」「社群」「抖音」不参与类别判断，由 `data/intake/lexicon.json` 统一剔除并留痕；自建载体（App / 小程序 / 网站）另判。
6. **近似两要件。** 名称相同或近似 **且** 商品子项类似，两个同时成立才构成障碍。同名但类别、子项不同，面对消费者不同，不构成近似。

## 命令行跑单案

```powershell
# 四条命令走完一单
python scripts\tm.py screen --name "筑境"
python scripts\tm.py route-llm --name "筑境" --brief "品牌全案策划，含广告宣传和 VI 设计" --samples 3
python scripts\search_marks.py 筑境 35
python scripts\build_risk.py --job <任务号>
```

更细的用法见 `使用说明.md`，设计背景见 `docs/`。
