-- Original files and rendered pages are content-addressed on disk. Keep business
-- provenance independent of derived search vectors, so a page can be reused.
CREATE TABLE IF NOT EXISTS catalog_documents(
 id INTEGER PRIMARY KEY, digest TEXT NOT NULL UNIQUE, filename TEXT NOT NULL,
 kind TEXT NOT NULL, size INTEGER NOT NULL, pages_count INTEGER NOT NULL,
 created TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS catalog_pages(
 id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES catalog_documents,
 number INTEGER NOT NULL, width INTEGER NOT NULL, height INTEGER NOT NULL,
 body TEXT NOT NULL, method TEXT NOT NULL, language TEXT NOT NULL, warning TEXT NOT NULL,
 blocks TEXT NOT NULL, tables_json TEXT NOT NULL, models TEXT NOT NULL, specs TEXT NOT NULL,
 UNIQUE(document_id,number)
);
CREATE TABLE IF NOT EXISTS catalog_sources(
 id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES catalog_documents,
 study_id INTEGER REFERENCES studies, source TEXT NOT NULL, filename TEXT NOT NULL,
 page_id INTEGER REFERENCES catalog_pages, created TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX IF NOT EXISTS catalog_source_key ON catalog_sources(
 document_id,ifnull(study_id,0),source,ifnull(page_id,0));
CREATE INDEX IF NOT EXISTS catalog_study ON catalog_sources(study_id,document_id);
CREATE TABLE IF NOT EXISTS catalog_assets(
 id INTEGER PRIMARY KEY, page_id INTEGER NOT NULL REFERENCES catalog_pages,
 kind TEXT NOT NULL, bbox TEXT NOT NULL, caption TEXT NOT NULL, vector BLOB NOT NULL,
 thumbnail BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS catalog_asset_page ON catalog_assets(page_id);
CREATE TABLE IF NOT EXISTS catalog_lines(
 id INTEGER PRIMARY KEY, page_id INTEGER NOT NULL REFERENCES catalog_pages,
 table_index INTEGER NOT NULL, row_index INTEGER NOT NULL, raw TEXT NOT NULL,
 normalized TEXT NOT NULL, UNIQUE(page_id,table_index,row_index)
);
CREATE TABLE IF NOT EXISTS catalog_products(
 id INTEGER PRIMARY KEY, page_id INTEGER NOT NULL REFERENCES catalog_pages,
 product_id INTEGER NOT NULL REFERENCES products, locator TEXT NOT NULL, quote TEXT NOT NULL,
 created TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(page_id,product_id,locator)
);
CREATE TABLE IF NOT EXISTS catalog_vision(
 id INTEGER PRIMARY KEY, page_id INTEGER NOT NULL REFERENCES catalog_pages,
 study_id INTEGER NOT NULL REFERENCES studies, model TEXT NOT NULL, cost REAL, prompt TEXT NOT NULL,
 body TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS catalog_vision_page ON catalog_vision(page_id);
-- Keep ordinary writes cheap. The search path drains these keys in small batches.
CREATE TABLE IF NOT EXISTS catalog_pending(
 kind TEXT NOT NULL, ref INTEGER NOT NULL, PRIMARY KEY(kind,ref)
);
CREATE VIRTUAL TABLE IF NOT EXISTS catalog_fts USING fts5(
 kind UNINDEXED, ref UNINDEXED, words, tokenize='unicode61 remove_diacritics 2'
);
