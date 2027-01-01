PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS products(
 id INTEGER PRIMARY KEY, name TEXT NOT NULL, model TEXT NOT NULL COLLATE NOCASE, moq INTEGER NOT NULL,
 specs TEXT NOT NULL DEFAULT '', demo INTEGER DEFAULT 0, created TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(demo,model));
CREATE TABLE IF NOT EXISTS revisions(
 id INTEGER PRIMARY KEY, product_id INTEGER REFERENCES products, old_moq INTEGER, moq INTEGER, snapshot TEXT,
 created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS studies(
 id INTEGER PRIMARY KEY, goal TEXT NOT NULL, mode TEXT, market TEXT, product_id INTEGER REFERENCES products,
 demo INTEGER DEFAULT 0, ai INTEGER DEFAULT 0, budget REAL DEFAULT 0, spent REAL DEFAULT 0, rounds INTEGER DEFAULT 0,
 status TEXT DEFAULT 'queued', summary TEXT DEFAULT '', created TEXT DEFAULT CURRENT_TIMESTAMP, updated TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS companies(
 id INTEGER PRIMARY KEY, name TEXT NOT NULL, domain TEXT, country TEXT DEFAULT '', url TEXT DEFAULT '', demo INTEGER DEFAULT 0);
CREATE UNIQUE INDEX IF NOT EXISTS domain_key ON companies(demo,domain) WHERE domain IS NOT NULL;
CREATE INDEX IF NOT EXISTS company_name ON companies(name COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS opportunities(
 id INTEGER PRIMARY KEY, company_id INTEGER REFERENCES companies, product_id INTEGER REFERENCES products,
 quantity INTEGER, gap TEXT DEFAULT '', stage TEXT DEFAULT '待核实', role TEXT DEFAULT '', reason TEXT DEFAULT '',
 reopened INTEGER DEFAULT 0, reconsidered INTEGER DEFAULT 0, draft TEXT DEFAULT '', updated TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE UNIQUE INDEX IF NOT EXISTS opp_key ON opportunities(company_id,ifnull(product_id,0));
CREATE TABLE IF NOT EXISTS results(
 study_id INTEGER REFERENCES studies, opportunity_id INTEGER REFERENCES opportunities, PRIMARY KEY(study_id,opportunity_id));
CREATE TABLE IF NOT EXISTS evidence(
 id INTEGER PRIMARY KEY, opportunity_id INTEGER REFERENCES opportunities, category TEXT NOT NULL, source TEXT NOT NULL,
 location TEXT DEFAULT '', quote TEXT NOT NULL, emails TEXT DEFAULT '', phones TEXT DEFAULT '', models TEXT DEFAULT '',
 created TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(opportunity_id,category,source,location,quote));
CREATE TABLE IF NOT EXISTS observations(
 study_id INTEGER REFERENCES studies, evidence_id INTEGER REFERENCES evidence, PRIMARY KEY(study_id,evidence_id));
CREATE TABLE IF NOT EXISTS feedback(
 id INTEGER PRIMARY KEY, opportunity_id INTEGER REFERENCES opportunities, stage TEXT, note TEXT,
 quantity INTEGER, gap TEXT, moq INTEGER, due TEXT, outcome TEXT DEFAULT '', created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS jobs(
 id INTEGER PRIMARY KEY, study_id INTEGER REFERENCES studies, kind TEXT, payload TEXT, state TEXT DEFAULT 'queued',
 result TEXT DEFAULT '', created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS jobs_state ON jobs(state, id);
CREATE TABLE IF NOT EXISTS logs(
 id INTEGER PRIMARY KEY, study_id INTEGER REFERENCES studies, kind TEXT, message TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS ledger(
 id INTEGER PRIMARY KEY, study_id INTEGER REFERENCES studies, model TEXT, input_tokens INTEGER,
 output_tokens INTEGER, cost REAL, state TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY, config TEXT);

CREATE TABLE IF NOT EXISTS materials(
 id INTEGER PRIMARY KEY, study_id INTEGER REFERENCES studies, source TEXT, location TEXT, body TEXT, models TEXT,
 created TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(study_id,source,location,body));
-- A research path owns one independent goal and job queue. Siblings share their root budget.
CREATE TABLE IF NOT EXISTS paths(
 study_id INTEGER PRIMARY KEY REFERENCES studies, root_id INTEGER NOT NULL REFERENCES studies, parent_id INTEGER REFERENCES studies,
 owner TEXT NOT NULL DEFAULT '后台', version INTEGER NOT NULL DEFAULT 1, hypothesis TEXT DEFAULT '', kind TEXT DEFAULT '', 
 open_question TEXT DEFAULT '', conclusion TEXT DEFAULT '', recipe_id INTEGER, handed_at TEXT, prior_status TEXT DEFAULT '',
 UNIQUE(root_id, study_id));
CREATE INDEX IF NOT EXISTS path_tree ON paths(root_id,parent_id);
INSERT OR IGNORE INTO paths(study_id,root_id,kind) SELECT id,id,coalesce(mode,'') FROM studies;
CREATE TRIGGER IF NOT EXISTS path_seed AFTER INSERT ON studies BEGIN
 INSERT INTO paths(study_id,root_id,kind) VALUES(NEW.id,NEW.id,coalesce(NEW.mode,''));
END;
CREATE TABLE IF NOT EXISTS handoffs(
 study_id INTEGER REFERENCES studies, token TEXT, owner TEXT, version INTEGER, response TEXT, stamp TEXT DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(study_id,token));
CREATE TABLE IF NOT EXISTS recipes(
 id INTEGER PRIMARY KEY, study_id INTEGER REFERENCES studies, name TEXT NOT NULL, query TEXT DEFAULT '', goal TEXT, instructions TEXT,
 mode TEXT, market TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS signals(
 id INTEGER PRIMARY KEY, source TEXT NOT NULL, code TEXT NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL,
 publish_date TEXT DEFAULT '', body TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(source,code));
CREATE TABLE IF NOT EXISTS signal_studies(
 signal_id INTEGER REFERENCES signals, study_id INTEGER REFERENCES studies, PRIMARY KEY(signal_id,study_id));
CREATE TABLE IF NOT EXISTS watches(
 id INTEGER PRIMARY KEY, kind TEXT, title TEXT, target TEXT NOT NULL, study_id INTEGER REFERENCES studies,
 options TEXT DEFAULT '{}', interval_h INTEGER NOT NULL, keyword TEXT DEFAULT '', enabled INTEGER DEFAULT 1,
 next_at TEXT DEFAULT CURRENT_TIMESTAMP, checked TEXT, state TEXT DEFAULT 'queued', last_error TEXT DEFAULT '',
 created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS observations_web(
 id INTEGER PRIMARY KEY, watch_id INTEGER REFERENCES watches ON DELETE CASCADE, snapshot TEXT NOT NULL, event TEXT NOT NULL,
 diff TEXT NOT NULL, seen INTEGER DEFAULT 0, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS obs_web_latest ON observations_web(watch_id,id);
CREATE INDEX IF NOT EXISTS cost_sid ON ledger(study_id);
CREATE INDEX IF NOT EXISTS log_sid ON logs(study_id,id);
CREATE INDEX IF NOT EXISTS history_ref ON observations(study_id,evidence_id);
CREATE INDEX IF NOT EXISTS job_sid ON jobs(study_id,state);
CREATE TABLE IF NOT EXISTS cloud_routes(id INTEGER PRIMARY KEY CHECK(id=1), config TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS comparisons(
 id INTEGER PRIMARY KEY, demo INTEGER NOT NULL, a INTEGER REFERENCES studies, b INTEGER REFERENCES studies, 
 seconds INTEGER NOT NULL, report TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS feedback_recent ON feedback(opportunity_id,id);
