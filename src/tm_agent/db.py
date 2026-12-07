"""SQLite 存储层：schema、连接、初始化。

设计原则：
1. catalog_item 是编号的唯一合法来源，任何编号输出都必须能在此表命中。
2. 分类表按 edition 并存，升级不覆盖历史。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS catalog_class (
    class_no      INTEGER PRIMARY KEY,
    short_name    TEXT,          -- 行业俗称，如「广告销售」
    official_name TEXT,          -- 区分表原文标题，待 OCR 补全
    catalog_page  INTEGER,       -- 目录标注页码
    pdf_page      INTEGER,       -- 实际 PDF 页码 = catalog_page + 26
    loaded_at     TEXT
);

CREATE TABLE IF NOT EXISTS catalog_group (
    class_no    INTEGER NOT NULL,
    group_no    TEXT    NOT NULL,   -- 如 3501 / #3505（带 # 为无效类似群）
    group_name  TEXT,
    is_valid    INTEGER NOT NULL DEFAULT 1,
    source_page INTEGER,
    PRIMARY KEY (class_no, group_no)
);

CREATE TABLE IF NOT EXISTS catalog_item (
    code        TEXT    NOT NULL,   -- 六位，如 350111 / C350001
    name        TEXT    NOT NULL,
    class_no    INTEGER NOT NULL,
    group_no    TEXT    NOT NULL,
    five_party  INTEGER NOT NULL DEFAULT 0,  -- 是否五方共同接受
    item_type   TEXT,               -- 尼斯商品 / 中国特有 …
    tags        TEXT,               -- ※ / C / 等标记
    edition     TEXT    NOT NULL,
    status      TEXT    NOT NULL DEFAULT 'valid',  -- valid / deleted / added
    source_page INTEGER,
    raw         TEXT,
    -- 区分表存在两种「一对多」，主键因此必须含群组：
    --   1) 同码异名：350015 会计 / 簿记
    --   2) 同名同码跨群：060227 小五金器具 同时属 0607 / 0608 / 0609
    -- 丢群组就等于漏掉一次近似判定，所以群组必须进主键。
    PRIMARY KEY (code, name, group_no)
);

CREATE INDEX IF NOT EXISTS idx_item_class_group ON catalog_item(class_no, group_no);
CREATE INDEX IF NOT EXISTS idx_item_name        ON catalog_item(name);
CREATE INDEX IF NOT EXISTS idx_item_edition     ON catalog_item(edition);

-- 《区分表》以外可接受名称：官方查询系统里「商品编码」为空的那一类。
-- 它们合法、可申报，但没有六位编号，因此不能塞进 catalog_item（那张表以编号为骨架）。
CREATE TABLE IF NOT EXISTS catalog_extra (
    class_no    INTEGER NOT NULL,
    group_no    TEXT    NOT NULL,
    name        TEXT    NOT NULL,
    five_party  INTEGER NOT NULL DEFAULT 0,   -- 是否五方共同接受
    source      TEXT,
    -- 同样存在「同名跨群」，主键含群组
    PRIMARY KEY (class_no, name, group_no)
);

CREATE INDEX IF NOT EXISTS idx_extra_name ON catalog_extra(name);
"""


def connect(path: Path | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path or DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db(path: Path | None = None) -> sqlite3.Connection:
    conn = connect(path)
    conn.executescript(SCHEMA)
    conn.commit()
    return conn
