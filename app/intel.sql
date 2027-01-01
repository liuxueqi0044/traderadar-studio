-- A node is a business entity, not a website. Distinct operating units can share a domain.
CREATE TABLE IF NOT EXISTS intel_nodes(
 id INTEGER PRIMARY KEY, demo INTEGER NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL,
 key TEXT NOT NULL, company_id INTEGER REFERENCES companies, url TEXT NOT NULL DEFAULT '',
 UNIQUE(demo,kind,key));
CREATE INDEX IF NOT EXISTS intel_company ON intel_nodes(company_id,kind);
CREATE TABLE IF NOT EXISTS intel_aliases(
 node_id INTEGER REFERENCES intel_nodes, alias TEXT NOT NULL, key TEXT NOT NULL,
 source TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(node_id,key));
CREATE INDEX IF NOT EXISTS intel_alias_by_key ON intel_aliases(key);
-- Assertions are append-only. Opposing observations coexist until a person corrects one.
CREATE TABLE IF NOT EXISTS intel_facts(
 id INTEGER PRIMARY KEY, src INTEGER NOT NULL REFERENCES intel_nodes, dst INTEGER NOT NULL REFERENCES intel_nodes,
 relation TEXT NOT NULL, polarity INTEGER NOT NULL CHECK(polarity IN(-1,0,1)),
 study_id INTEGER REFERENCES studies, eid INTEGER REFERENCES evidence, mid INTEGER REFERENCES materials,
 source TEXT NOT NULL, location TEXT NOT NULL DEFAULT '', quote TEXT NOT NULL,
 region TEXT NOT NULL DEFAULT '', event_date TEXT NOT NULL DEFAULT '', until_date TEXT NOT NULL DEFAULT '',
 observed TEXT DEFAULT CURRENT_TIMESTAMP, origin TEXT NOT NULL, params TEXT NOT NULL DEFAULT '{}',
 corrects INTEGER REFERENCES intel_facts, identity TEXT NOT NULL UNIQUE);
CREATE INDEX IF NOT EXISTS intel_out ON intel_facts(src,relation,dst);
CREATE INDEX IF NOT EXISTS intel_in ON intel_facts(dst,relation,src);
CREATE INDEX IF NOT EXISTS intel_corrects ON intel_facts(corrects);
CREATE INDEX IF NOT EXISTS intel_eid ON intel_facts(eid);
CREATE INDEX IF NOT EXISTS intel_mid ON intel_facts(mid);
CREATE TABLE IF NOT EXISTS intel_seen(
 kind TEXT NOT NULL, ref INTEGER NOT NULL, node_id INTEGER REFERENCES intel_nodes,
 PRIMARY KEY(kind,ref));
-- Customer requirements are scoped to one opportunity, never to a whole domain.
CREATE TABLE IF NOT EXISTS intel_requirements(
 id INTEGER PRIMARY KEY, oid INTEGER NOT NULL REFERENCES opportunities, details TEXT NOT NULL, source TEXT NOT NULL,
 revision_id INTEGER REFERENCES revisions, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS intel_req ON intel_requirements(oid,id);
CREATE TABLE IF NOT EXISTS intel_ack(
 oid INTEGER PRIMARY KEY REFERENCES opportunities, revision_id INTEGER REFERENCES revisions);
CREATE TRIGGER IF NOT EXISTS intel_ack_review AFTER INSERT ON feedback
 BEGIN
  INSERT INTO intel_ack(oid,revision_id)
    SELECT NEW.opportunity_id,max(r.id) FROM revisions r JOIN opportunities o ON o.product_id=r.product_id
    WHERE o.id=NEW.opportunity_id
    ON CONFLICT(oid) DO UPDATE SET revision_id=excluded.revision_id;
 END;
-- Manual identity decisions only. Never rewrite opportunity, evidence, batch or feedback keys.
CREATE TABLE IF NOT EXISTS intel_links(
 id INTEGER PRIMARY KEY, keeper INTEGER NOT NULL REFERENCES companies, attached INTEGER NOT NULL REFERENCES companies,
 reason TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP, ended TEXT, CHECK(keeper<>attached));
CREATE UNIQUE INDEX IF NOT EXISTS intel_link_active ON intel_links(attached) WHERE ended IS NULL;
CREATE INDEX IF NOT EXISTS intel_link_keeper ON intel_links(keeper);
CREATE INDEX IF NOT EXISTS intel_material_match ON evidence(source,location,opportunity_id);
CREATE INDEX IF NOT EXISTS intel_source_obs ON observations(evidence_id,study_id);
CREATE INDEX IF NOT EXISTS intel_material_source ON materials(study_id,source,location,id);

