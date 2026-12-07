-- Candidate schema, not a qualified migration. Execute only in a disposable database.
CREATE SCHEMA bue_candidate;
SET search_path = bue_candidate, pg_catalog;
CREATE TABLE analysis_runs (
 tenant_id text NOT NULL, run_id text NOT NULL,
 PRIMARY KEY (tenant_id, run_id)
);
CREATE TABLE sections (
 tenant_id text NOT NULL, run_id text NOT NULL, section_id text NOT NULL,
 origin text NOT NULL, body text NOT NULL, sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
 PRIMARY KEY (tenant_id, run_id, section_id),
 FOREIGN KEY (tenant_id, run_id) REFERENCES analysis_runs
);
CREATE TABLE tasks (
 tenant_id text NOT NULL, run_id text NOT NULL, task_id text NOT NULL,
 agent text NOT NULL, state text NOT NULL DEFAULT 'ready' CHECK (state IN ('ready','running','succeeded','failed')),
 generation bigint NOT NULL DEFAULT 0 CHECK (generation >= 0),
 lease_until timestamptz, result jsonb,
 PRIMARY KEY (tenant_id, run_id, task_id),
 FOREIGN KEY (tenant_id, run_id) REFERENCES analysis_runs,
 CHECK ((state = 'running') = (lease_until IS NOT NULL)),
 CHECK ((state = 'succeeded') = (result IS NOT NULL))
);
-- Lease claim is scoped to one run; generation is a fencing token.
CREATE FUNCTION claim_task(p_tenant text, p_run text)
RETURNS SETOF tasks LANGUAGE sql SET search_path = bue_candidate, pg_catalog AS $$
 WITH candidate AS (
  SELECT tenant_id,run_id,task_id FROM tasks
  WHERE tenant_id=p_tenant AND run_id=p_run AND
   (state='ready' OR (state='running' AND lease_until<=clock_timestamp()))
  ORDER BY task_id FOR UPDATE SKIP LOCKED LIMIT 1
 )
 UPDATE tasks t SET state='running', generation=t.generation+1,
 lease_until=clock_timestamp()+interval '30 seconds'
 FROM candidate c WHERE (t.tenant_id,t.run_id,t.task_id)=(c.tenant_id,c.run_id,c.task_id)
 RETURNING t.*;
$$;
CREATE FUNCTION finish_task(p_tenant text,p_run text,p_task text,p_generation bigint,p_result jsonb)
RETURNS boolean LANGUAGE sql SET search_path = bue_candidate, pg_catalog AS $$
 WITH done AS (
 UPDATE tasks SET state='succeeded',lease_until=NULL,result=p_result
 WHERE (tenant_id,run_id,task_id)=(p_tenant,p_run,p_task)
 AND state='running' AND generation=p_generation AND lease_until>clock_timestamp()
 RETURNING 1
 ) SELECT EXISTS(SELECT 1 FROM done);
$$;
-- No deployment grants or RLS policy yet. Do not expose this schema to tenants.
REVOKE ALL ON SCHEMA bue_candidate FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA bue_candidate FROM PUBLIC;
