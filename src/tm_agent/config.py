"""全局配置：路径、版本、常量。

知识库随项目走（data/knowledge），换机器不需要改任何路径。
只有在项目内副本缺失时才回退到原始下载位置。
"""

from pathlib import Path

# 项目根：src/tm_agent/config.py -> 上溯两级
ROOT = Path(__file__).resolve().parents[2]

DATA_DIR = ROOT / "data"
CATALOG_DIR = DATA_DIR / "catalog"
PAGES_DIR = DATA_DIR / "pages"
CASES_DIR = DATA_DIR / "cases"
KNOWLEDGE_DIR = DATA_DIR / "knowledge"
DB_PATH = DATA_DIR / "tm.db"

# 《类似商品和服务区分表——基于尼斯分类第十三版（2026 文本）》
EDITION = "NCL13-2026"

# 【权威数据源】商品/服务项目官方导出表（中国商标网 wcjs.sbj.cnipa.gov.cn/gs 的「下载」）
# 六列：国际分类 / 类似群 / 商品服务项目 / 五方 / 商品编码 / 商品类型
# 入库请用 scripts/import_catalog_xlsx.py，不要再用 PDF OCR 路线。
CATALOG_XLSX = KNOWLEDGE_DIR / "商品与服务项目-20261204.xlsx"

# 【已退役】正文扫描件：279 页、无文字层。保留仅作人工核对与页码参照，
# 不再参与数据入库（OCR 漏行不可自证，已由官方导出表取代）。
CATALOG_PDF = KNOWLEDGE_DIR / "ncl-13-2026-full.pdf"
# 变动说明：10 页，有文字层，可用于查「本年度改了什么」
CHANGES_PDF = KNOWLEDGE_DIR / "ncl-13-2026-changes.pdf"

# 兼容旧路径：项目内副本不存在时回退（只读，不作长期依赖）
_FALLBACK_CATALOG = Path(r"E:\L\Downloads\尼斯分类.pdf")
if not CATALOG_PDF.exists() and _FALLBACK_CATALOG.exists():
    CATALOG_PDF = _FALLBACK_CATALOG

# 印刷页码 + PAGE_OFFSET = PDF 页码（实测，见 docs/class-index.md）
PAGE_OFFSET = 26


def ensure_dirs() -> None:
    for d in (DATA_DIR, CATALOG_DIR, PAGES_DIR, CASES_DIR, KNOWLEDGE_DIR):
        d.mkdir(parents=True, exist_ok=True)
