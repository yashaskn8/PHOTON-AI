-- Synthetic database assertions, not independently authored. Never run against production.
BEGIN;
SET search_path = bue_candidate, pg_catalog;
INSERT INTO analysis_runs VALUES ('a','run'),('b','run');
INSERT INTO tasks(tenant_id,run_id,task_id,agent) VALUES ('a','run','t','A06'),('b','run','t','A06');
DO $$
DECLARE g1 bigint; g2 bigint; bad boolean;
BEGIN
 SELECT generation INTO STRICT g1 FROM claim_task('a','run');
 IF g1 <> 1 THEN RAISE EXCEPTION 'first lease generation'; END IF;
 IF EXISTS(SELECT 1 FROM claim_task('a','run')) THEN RAISE EXCEPTION 'double claim'; END IF;
 UPDATE tasks SET lease_until=clock_timestamp()-interval '1 second' WHERE tenant_id='a';
 SELECT generation INTO STRICT g2 FROM claim_task('a','run');
 IF g2 <> 2 THEN RAISE EXCEPTION 'recovery generation'; END IF;
 SELECT finish_task('a','run','t',g1,'{"bad":true}') INTO bad;
 IF bad THEN RAISE EXCEPTION 'stale worker overwrite'; END IF;
 IF NOT finish_task('a','run','t',g2,'{"ok":true}') THEN RAISE EXCEPTION 'valid worker rejected'; END IF;
 IF finish_task('a','run','t',g2,'{"duplicate":true}') THEN RAISE EXCEPTION 'duplicate completion'; END IF;
 IF (SELECT state FROM tasks WHERE tenant_id='b') <> 'ready' THEN RAISE EXCEPTION 'unrelated task altered'; END IF;
 BEGIN
 INSERT INTO tasks(tenant_id,run_id,task_id,agent) VALUES ('c','run','t','A06');
 RAISE EXCEPTION 'orphan task accepted';
 EXCEPTION WHEN foreign_key_violation THEN NULL;
 END;
END $$;
ROLLBACK;
