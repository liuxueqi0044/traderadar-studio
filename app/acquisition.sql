CREATE TABLE IF NOT EXISTS acquisition_settings (
 id INTEGER PRIMARY KEY CHECK(id=1), config TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS acquisition_cache (
 url TEXT PRIMARY KEY, domain TEXT NOT NULL, fetched INTEGER NOT NULL,
 page TEXT NOT NULL, pdf BLOB
);
CREATE INDEX IF NOT EXISTS acquisition_age ON acquisition_cache(fetched);
CREATE INDEX IF NOT EXISTS acquisition_domain ON acquisition_cache(domain, fetched);
