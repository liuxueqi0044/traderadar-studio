-- A board and its columns belong to one study. Cells point to the shared opportunity.
CREATE TABLE IF NOT EXISTS batch_boards (
 sid INTEGER PRIMARY KEY REFERENCES studies(id) ON DELETE CASCADE,
 paused INTEGER NOT NULL DEFAULT 0, workers INTEGER NOT NULL DEFAULT 3,
 floor INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS batch_columns (
 sid INTEGER NOT NULL REFERENCES batch_boards ON DELETE CASCADE, key TEXT NOT NULL,
 label TEXT NOT NULL, kind TEXT NOT NULL, deps TEXT NOT NULL, gate TEXT NOT NULL,
 prompt TEXT NOT NULL DEFAULT '', field TEXT NOT NULL DEFAULT 'keywords',
 position INTEGER NOT NULL, PRIMARY KEY(sid,key), UNIQUE(sid,label)
);
CREATE TABLE IF NOT EXISTS batch_runs (
 id INTEGER PRIMARY KEY, sid INTEGER NOT NULL REFERENCES batch_boards ON DELETE CASCADE,
 mode TEXT NOT NULL, language TEXT NOT NULL, targets TEXT NOT NULL,
 reused INTEGER NOT NULL DEFAULT 0, scheduled INTEGER NOT NULL DEFAULT 0,
 created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS batch_runs_sid ON batch_runs(sid,id);
CREATE TABLE IF NOT EXISTS batch_versions (
 oid INTEGER PRIMARY KEY REFERENCES opportunities(id) ON DELETE CASCADE, rev INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS batch_cells (
 sid INTEGER NOT NULL, oid INTEGER NOT NULL, key TEXT NOT NULL,
 version INTEGER NOT NULL, rev INTEGER NOT NULL, run_id INTEGER NOT NULL REFERENCES batch_runs,
 state TEXT NOT NULL, mode TEXT NOT NULL, language TEXT NOT NULL, deep INTEGER NOT NULL DEFAULT 0,
 priority INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
 value TEXT NOT NULL DEFAULT '{}', refs TEXT NOT NULL DEFAULT '[]', reason TEXT NOT NULL DEFAULT '',
 provider TEXT NOT NULL DEFAULT '', cost REAL NOT NULL DEFAULT 0, elapsed INTEGER NOT NULL DEFAULT 0,
 ticket TEXT, expires INTEGER, edited INTEGER NOT NULL DEFAULT 0, updated TEXT DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(sid,oid,key),
 FOREIGN KEY(sid,key) REFERENCES batch_columns(sid,key) ON DELETE CASCADE,
 FOREIGN KEY(sid,oid) REFERENCES results(study_id,opportunity_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS batch_queue ON batch_cells(state,run_id,priority,oid);
CREATE INDEX IF NOT EXISTS batch_summary ON batch_cells(sid,state);
CREATE UNIQUE INDEX IF NOT EXISTS batch_tickets ON batch_cells(ticket) WHERE ticket IS NOT NULL;
-- Only one record per completed attempt. Includes failed validations and edited versions.
CREATE TABLE IF NOT EXISTS batch_history (
 id INTEGER PRIMARY KEY, sid INTEGER, oid INTEGER, key TEXT, version INTEGER, run_id INTEGER,
 state TEXT, provider TEXT, elapsed INTEGER, cost REAL, reason TEXT, value TEXT,
 refs TEXT, mode TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS batch_hist ON batch_history(sid,oid,key,id);
CREATE TABLE IF NOT EXISTS batch_receipts (
 ticket TEXT PRIMARY KEY, sid INTEGER, fingerprint TEXT, response TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS batch_events (
 id INTEGER PRIMARY KEY AUTOINCREMENT, sid INTEGER NOT NULL, oid INTEGER, key TEXT,
 event TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS batch_cursor ON batch_events(sid,id);
CREATE INDEX IF NOT EXISTS batch_results_oid ON results(opportunity_id,study_id);
CREATE INDEX IF NOT EXISTS batch_feedback_oid ON feedback(opportunity_id,id);
CREATE INDEX IF NOT EXISTS batch_product_oid ON opportunities(product_id,id);
-- A change to source data invalidates snapshots and pending Agent tickets across studies.
CREATE TRIGGER IF NOT EXISTS batch_new_result AFTER INSERT ON results
 WHEN EXISTS(SELECT 1 FROM batch_boards WHERE sid=NEW.study_id)
 BEGIN
  INSERT OR IGNORE INTO batch_versions(oid) VALUES(NEW.opportunity_id);
  INSERT INTO batch_events(sid,oid,event) VALUES(NEW.study_id,NEW.opportunity_id,'row');
 END;
CREATE TRIGGER IF NOT EXISTS batch_removed_result AFTER DELETE ON results
 WHEN EXISTS(SELECT 1 FROM batch_boards WHERE sid=OLD.study_id)
 BEGIN
  INSERT INTO batch_events(sid,oid,event) VALUES(OLD.study_id,OLD.opportunity_id,'row');
 END;
CREATE TRIGGER IF NOT EXISTS batch_version_changed AFTER UPDATE OF rev ON batch_versions
 BEGIN
  INSERT INTO batch_events(sid,oid,event)
   SELECT study_id,NEW.oid,'row' FROM results JOIN batch_boards ON sid=study_id WHERE opportunity_id=NEW.oid;
 END;
CREATE TRIGGER IF NOT EXISTS batch_new_evidence AFTER INSERT ON evidence
 BEGIN UPDATE batch_versions SET rev=rev+1 WHERE oid=NEW.opportunity_id; END;
CREATE TRIGGER IF NOT EXISTS batch_changed_evidence AFTER UPDATE ON evidence
 BEGIN UPDATE batch_versions SET rev=rev+1 WHERE oid IN (OLD.opportunity_id,NEW.opportunity_id); END;
CREATE TRIGGER IF NOT EXISTS batch_deleted_evidence AFTER DELETE ON evidence
 BEGIN UPDATE batch_versions SET rev=rev+1 WHERE oid=OLD.opportunity_id; END;
CREATE TRIGGER IF NOT EXISTS batch_changed_opportunity
 AFTER UPDATE OF role,stage,reason,quantity,gap,product_id,reopened ON opportunities
 WHEN OLD.role IS NOT NEW.role OR OLD.stage IS NOT NEW.stage OR OLD.reason IS NOT NEW.reason
 OR OLD.quantity IS NOT NEW.quantity OR OLD.gap IS NOT NEW.gap OR OLD.product_id IS NOT NEW.product_id
 OR OLD.reopened IS NOT NEW.reopened
 BEGIN UPDATE batch_versions SET rev=rev+1 WHERE oid=NEW.id; END;
CREATE TRIGGER IF NOT EXISTS batch_changed_feedback AFTER INSERT ON feedback
 BEGIN UPDATE batch_versions SET rev=rev+1 WHERE oid=NEW.opportunity_id; END;
CREATE TRIGGER IF NOT EXISTS batch_changed_product AFTER UPDATE ON products
 BEGIN UPDATE batch_versions SET rev=rev+1 WHERE oid IN (SELECT id FROM opportunities WHERE product_id=NEW.id); END;
CREATE TRIGGER IF NOT EXISTS batch_changed_company AFTER UPDATE OF name,domain,url,country ON companies
 WHEN OLD.name IS NOT NEW.name OR OLD.domain IS NOT NEW.domain OR OLD.url IS NOT NEW.url OR OLD.country IS NOT NEW.country
 BEGIN UPDATE batch_versions SET rev=rev+1 WHERE oid IN (SELECT id FROM opportunities WHERE company_id=NEW.id); END;

CREATE TRIGGER IF NOT EXISTS batch_updated_feedback AFTER UPDATE ON feedback
 BEGIN UPDATE batch_versions SET rev=rev+1 WHERE oid IN (OLD.opportunity_id,NEW.opportunity_id); END;
CREATE TRIGGER IF NOT EXISTS batch_removed_feedback AFTER DELETE ON feedback
 BEGIN UPDATE batch_versions SET rev=rev+1 WHERE oid=OLD.opportunity_id; END;
