-- Photon AI Engine 01 — Migration 001: Core 6-Schema Relational Foundation, Fencing Functions & RLS
-- Compatible with native PostgreSQL 17+ and 18+.

CREATE SCHEMA IF NOT EXISTS runtime;
CREATE SCHEMA IF NOT EXISTS evidence;
CREATE SCHEMA IF NOT EXISTS intelligence;
CREATE SCHEMA IF NOT EXISTS verification;
CREATE SCHEMA IF NOT EXISTS profiles;
CREATE SCHEMA IF NOT EXISTS audit;

-- Prevent PUBLIC access to all Engine 01 schemas
REVOKE ALL ON SCHEMA runtime FROM PUBLIC;
REVOKE ALL ON SCHEMA evidence FROM PUBLIC;
REVOKE ALL ON SCHEMA intelligence FROM PUBLIC;
REVOKE ALL ON SCHEMA verification FROM PUBLIC;
REVOKE ALL ON SCHEMA profiles FROM PUBLIC;
REVOKE ALL ON SCHEMA audit FROM PUBLIC;

-- =============================================================================
-- AUDIT: Migration tracking & immutable audit log
-- =============================================================================
CREATE TABLE IF NOT EXISTS audit.schema_migrations (
    version text PRIMARY KEY CHECK (length(trim(version)) > 0),
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    applied_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE IF NOT EXISTS audit.retention_policies (
    tenant_id text PRIMARY KEY CHECK (length(trim(tenant_id)) > 0),
    evidence_retention_days integer NOT NULL DEFAULT 90 CHECK (evidence_retention_days BETWEEN 1 AND 3650),
    profile_retention_days integer NOT NULL DEFAULT 365 CHECK (profile_retention_days BETWEEN 1 AND 3650),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE IF NOT EXISTS audit.audit_events (
    event_id bigserial PRIMARY KEY,
    tenant_id text NOT NULL CHECK (length(trim(tenant_id)) > 0),
    run_id text,
    actor text NOT NULL CHECK (length(trim(actor)) > 0),
    event_type text NOT NULL CHECK (length(trim(event_type)) > 0),
    details jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX IF NOT EXISTS idx_audit_events_tenant_run
    ON audit.audit_events (tenant_id, run_id, created_at DESC);

-- =============================================================================
-- RUNTIME: Businesses, runs, lease-fenced agent tasks, attempts & events
-- =============================================================================
CREATE TABLE IF NOT EXISTS runtime.businesses (
    tenant_id text NOT NULL CHECK (length(trim(tenant_id)) > 0),
    business_id text NOT NULL CHECK (length(trim(business_id)) > 0),
    business_name text NOT NULL CHECK (length(trim(business_name)) > 0),
    official_website text,
    authorized_domains text[] NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, business_id)
);

CREATE TABLE IF NOT EXISTS runtime.analysis_runs (
    tenant_id text NOT NULL CHECK (length(trim(tenant_id)) > 0),
    run_id text NOT NULL CHECK (length(trim(run_id)) > 0),
    business_id text NOT NULL,
    state text NOT NULL DEFAULT 'running'
        CHECK (state IN ('running', 'completed', 'failed', 'cancelled')),
    budget jsonb NOT NULL DEFAULT '{}'::jsonb,
    input_digest text NOT NULL CHECK (input_digest ~ '^[0-9a-f]{64}$'),
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz,
    PRIMARY KEY (tenant_id, run_id),
    FOREIGN KEY (tenant_id, business_id)
        REFERENCES runtime.businesses (tenant_id, business_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS runtime.agent_tasks (
    tenant_id text NOT NULL,
    run_id text NOT NULL,
    task_id text NOT NULL CHECK (length(trim(task_id)) > 0),
    agent_id text NOT NULL CHECK (agent_id ~ '^A(0[1-9]|1[0-4])$'),
    priority integer NOT NULL DEFAULT 50 CHECK (priority BETWEEN 0 AND 1000),
    depends_on text[] NOT NULL DEFAULT '{}',
    state text NOT NULL DEFAULT 'ready'
        CHECK (state IN ('pending', 'ready', 'running', 'succeeded', 'failed', 'cancelled')),
    generation bigint NOT NULL DEFAULT 0 CHECK (generation >= 0),
    attempt_count integer NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    max_retries integer NOT NULL DEFAULT 2 CHECK (max_retries >= 0),
    worker_id text,
    lease_until timestamptz,
    payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    result jsonb,
    last_error text,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, run_id, task_id),
    FOREIGN KEY (tenant_id, run_id)
        REFERENCES runtime.analysis_runs (tenant_id, run_id) ON DELETE CASCADE,
    CHECK ((state = 'running') = (lease_until IS NOT NULL)),
    CHECK ((state = 'succeeded') = (result IS NOT NULL))
);

CREATE INDEX IF NOT EXISTS idx_agent_tasks_claimable
    ON runtime.agent_tasks (tenant_id, run_id, state, priority ASC, task_id ASC);

CREATE TABLE IF NOT EXISTS runtime.task_attempts (
    tenant_id text NOT NULL,
    run_id text NOT NULL,
    task_id text NOT NULL,
    generation bigint NOT NULL CHECK (generation >= 1),
    worker_id text NOT NULL CHECK (length(trim(worker_id)) > 0),
    state text NOT NULL DEFAULT 'running'
        CHECK (state IN ('running', 'succeeded', 'failed', 'expired', 'cancelled')),
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz,
    error_message text,
    PRIMARY KEY (tenant_id, run_id, task_id, generation),
    FOREIGN KEY (tenant_id, run_id, task_id)
        REFERENCES runtime.agent_tasks (tenant_id, run_id, task_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS runtime.agent_execution_events (
    event_id bigserial PRIMARY KEY,
    tenant_id text NOT NULL,
    run_id text NOT NULL,
    task_id text NOT NULL,
    agent_id text NOT NULL CHECK (agent_id ~ '^A(0[1-9]|1[0-4])$'),
    phase text NOT NULL
        CHECK (phase IN ('observe', 'assess', 'decide', 'execute', 'evaluate', 'emit', 'terminate')),
    action_type text NOT NULL,
    reason text NOT NULL,
    payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (tenant_id, run_id, task_id)
        REFERENCES runtime.agent_tasks (tenant_id, run_id, task_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_agent_events_run
    ON runtime.agent_execution_events (tenant_id, run_id, event_id ASC);

-- =============================================================================
-- EVIDENCE: Sources, documents, immutable snapshots, sections, anchors & manifests
-- =============================================================================
CREATE TABLE IF NOT EXISTS evidence.sources (
    tenant_id text NOT NULL,
    run_id text NOT NULL,
    source_id text NOT NULL CHECK (length(trim(source_id)) > 0),
    source_url text NOT NULL CHECK (length(trim(source_url)) > 0),
    source_type text NOT NULL CHECK (length(trim(source_type)) > 0),
    source_family text NOT NULL CHECK (length(trim(source_family)) > 0),
    origin text NOT NULL CHECK (length(trim(origin)) > 0),
    reliability text NOT NULL CHECK (reliability IN ('high', 'medium', 'low', 'unverified')),
    discovered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, run_id, source_id),
    FOREIGN KEY (tenant_id, run_id)
        REFERENCES runtime.analysis_runs (tenant_id, run_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS evidence.documents (
    tenant_id text NOT NULL,
    run_id text NOT NULL,
    document_id text NOT NULL CHECK (length(trim(document_id)) > 0),
    source_id text NOT NULL,
    content_type text NOT NULL DEFAULT 'text/html',
    title text,
    language text DEFAULT 'en',
    published_at timestamptz,
    retrieved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, run_id, document_id),
    FOREIGN KEY (tenant_id, run_id, source_id)
        REFERENCES evidence.sources (tenant_id, run_id, source_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS evidence.evidence_snapshots (
    tenant_id text NOT NULL,
    run_id text NOT NULL,
    snapshot_id text NOT NULL CHECK (length(trim(snapshot_id)) > 0),
    document_id text NOT NULL,
    raw_sha256 text NOT NULL CHECK (raw_sha256 ~ '^[0-9a-f]{64}$'),
    byte_length integer NOT NULL CHECK (byte_length >= 0),
    raw_content text NOT NULL,
    captured_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, run_id, snapshot_id),
    FOREIGN KEY (tenant_id, run_id, document_id)
        REFERENCES evidence.documents (tenant_id, run_id, document_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS evidence.document_sections (
    tenant_id text NOT NULL,
    run_id text NOT NULL,
    section_id text NOT NULL CHECK (length(trim(section_id)) > 0),
    document_id text NOT NULL,
    origin text NOT NULL CHECK (length(trim(origin)) > 0),
    section_type text NOT NULL DEFAULT 'narrative',
    heading_path text[] NOT NULL DEFAULT '{}',
    body text NOT NULL CHECK (length(trim(body)) > 0),
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    subject text NOT NULL CHECK (length(trim(subject)) > 0),
    validity_period text NOT NULL CHECK (length(trim(validity_period)) > 0),
    source_family text NOT NULL CHECK (length(trim(source_family)) > 0),
    source_url text NOT NULL CHECK (length(trim(source_url)) > 0),
    search_tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', body)) STORED,
    PRIMARY KEY (tenant_id, run_id, section_id),
    FOREIGN KEY (tenant_id, run_id, document_id)
        REFERENCES evidence.documents (tenant_id, run_id, document_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_document_sections_fts
    ON evidence.document_sections USING GIN (search_tsv);

CREATE TABLE IF NOT EXISTS evidence.evidence_manifests (
    tenant_id text NOT NULL,
    run_id text NOT NULL,
    manifest_sha256 text NOT NULL CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$'),
    section_count integer NOT NULL CHECK (section_count >= 0),
    registered_by text NOT NULL CHECK (length(trim(registered_by)) > 0),
    registered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, run_id, manifest_sha256),
    FOREIGN KEY (tenant_id, run_id)
        REFERENCES runtime.analysis_runs (tenant_id, run_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS evidence.evidence_anchors (
    tenant_id text NOT NULL,
    run_id text NOT NULL,
    anchor_id text NOT NULL CHECK (length(trim(anchor_id)) > 0),
    section_id text NOT NULL,
    section_sha256 text NOT NULL CHECK (section_sha256 ~ '^[0-9a-f]{64}$'),
    start_offset integer NOT NULL CHECK (start_offset >= 0),
    end_offset integer NOT NULL CHECK (end_offset > start_offset),
    quote text NOT NULL CHECK (length(trim(quote)) > 0),
    PRIMARY KEY (tenant_id, run_id, anchor_id),
    FOREIGN KEY (tenant_id, run_id, section_id)
        REFERENCES evidence.document_sections (tenant_id, run_id, section_id) ON DELETE CASCADE
);

-- =============================================================================
-- INTELLIGENCE: Entities, aliases, candidate claims, links & knowledge graph
-- =============================================================================
CREATE TABLE IF NOT EXISTS intelligence.entities (
    tenant_id text NOT NULL,
    run_id text NOT NULL,
    entity_id text NOT NULL CHECK (length(trim(entity_id)) > 0),
    entity_type text NOT NULL CHECK (length(trim(entity_type)) > 0),
    canonical_name text NOT NULL CHECK (length(trim(canonical_name)) > 0),
    attributes jsonb NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY (tenant_id, run_id, entity_id),
    FOREIGN KEY (tenant_id, run_id)
        REFERENCES runtime.analysis_runs (tenant_id, run_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS intelligence.entity_aliases (
    tenant_id text NOT NULL,
    run_id text NOT NULL,
    entity_id text NOT NULL,
    alias text NOT NULL CHECK (length(trim(alias)) > 0),
    PRIMARY KEY (tenant_id, run_id, entity_id, alias),
    FOREIGN KEY (tenant_id, run_id, entity_id)
        REFERENCES intelligence.entities (tenant_id, run_id, entity_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS intelligence.candidate_claims (
    tenant_id text NOT NULL,
    run_id text NOT NULL,
    claim_id text NOT NULL CHECK (length(trim(claim_id)) > 0),
    subject_entity text NOT NULL CHECK (length(trim(subject_entity)) > 0),
    predicate text NOT NULL CHECK (length(trim(predicate)) > 0),
    object_value jsonb NOT NULL,
    scope jsonb NOT NULL DEFAULT '{}'::jsonb,
    units text,
    currency text,
    validity_period text NOT NULL CHECK (length(trim(validity_period)) > 0),
    assertion_origin text NOT NULL
        CHECK (assertion_origin IN ('declared', 'documented', 'advertised', 'inferred', 'observed')),
    source_url text NOT NULL,
    supporting_quote text NOT NULL,
    snapshot_id text NOT NULL,
    document_hash text NOT NULL CHECK (document_hash ~ '^[0-9a-f]{64}$'),
    source_type text NOT NULL,
    source_family text NOT NULL,
    source_reliability text NOT NULL CHECK (source_reliability IN ('high', 'medium', 'low', 'unverified')),
    calibrated_confidence double precision
        CHECK (calibrated_confidence IS NULL OR (calibrated_confidence >= 0.0 AND calibrated_confidence <= 1.0)),
    verification_status text NOT NULL
        CHECK (verification_status IN ('verified', 'supported', 'inferred', 'contradicted', 'unknown')),
    extractor_version text NOT NULL,
    inference_rule_id text,
    agent_id text NOT NULL CHECK (agent_id ~ '^A(0[1-9]|1[0-4])$'),
    functional_verified boolean NOT NULL DEFAULT false,
    PRIMARY KEY (tenant_id, run_id, claim_id),
    FOREIGN KEY (tenant_id, run_id)
        REFERENCES runtime.analysis_runs (tenant_id, run_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_candidate_claims_lookup
    ON intelligence.candidate_claims (tenant_id, run_id, predicate, verification_status);

CREATE TABLE IF NOT EXISTS intelligence.claim_evidence_links (
    tenant_id text NOT NULL,
    run_id text NOT NULL,
    claim_id text NOT NULL,
    anchor_id text NOT NULL,
    stance text NOT NULL CHECK (stance IN ('supporting', 'refuting')),
    PRIMARY KEY (tenant_id, run_id, claim_id, anchor_id, stance),
    FOREIGN KEY (tenant_id, run_id, claim_id)
        REFERENCES intelligence.candidate_claims (tenant_id, run_id, claim_id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, run_id, anchor_id)
        REFERENCES evidence.evidence_anchors (tenant_id, run_id, anchor_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS intelligence.kg_relationships (
    tenant_id text NOT NULL,
    run_id text NOT NULL,
    relationship_id text NOT NULL CHECK (length(trim(relationship_id)) > 0),
    source_entity_id text NOT NULL,
    relation_type text NOT NULL CHECK (length(trim(relation_type)) > 0),
    target_entity_id text NOT NULL,
    evidence_claim_ids text[] NOT NULL CHECK (array_length(evidence_claim_ids, 1) >= 1),
    validity_period text NOT NULL,
    conflicting boolean NOT NULL DEFAULT false,
    PRIMARY KEY (tenant_id, run_id, relationship_id),
    FOREIGN KEY (tenant_id, run_id, source_entity_id)
        REFERENCES intelligence.entities (tenant_id, run_id, entity_id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, run_id, target_entity_id)
        REFERENCES intelligence.entities (tenant_id, run_id, entity_id) ON DELETE CASCADE
);

-- =============================================================================
-- VERIFICATION: Contradictions, verification outcomes & confidence records
-- =============================================================================
CREATE TABLE IF NOT EXISTS verification.contradictions (
    tenant_id text NOT NULL,
    run_id text NOT NULL,
    contradiction_id text NOT NULL CHECK (length(trim(contradiction_id)) > 0),
    subject_entity text NOT NULL,
    predicate text NOT NULL,
    scope jsonb NOT NULL DEFAULT '{}'::jsonb,
    validity_period text NOT NULL,
    claim_ids text[] NOT NULL CHECK (array_length(claim_ids, 1) >= 2),
    reason text NOT NULL,
    PRIMARY KEY (tenant_id, run_id, contradiction_id),
    FOREIGN KEY (tenant_id, run_id)
        REFERENCES runtime.analysis_runs (tenant_id, run_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS verification.verification_results (
    tenant_id text NOT NULL,
    run_id text NOT NULL,
    verification_id text NOT NULL CHECK (length(trim(verification_id)) > 0),
    overall_status text NOT NULL
        CHECK (overall_status IN (
            'not_independently_verified',
            'internally_consistent',
            'conflicts_detected',
            'insufficient_evidence'
        )),
    total_claims integer NOT NULL CHECK (total_claims >= 0),
    supported_claims integer NOT NULL CHECK (supported_claims >= 0),
    contradicted_claims integer NOT NULL CHECK (contradicted_claims >= 0),
    downgraded_claims integer NOT NULL CHECK (downgraded_claims >= 0),
    unknown_fields text[] NOT NULL DEFAULT '{}',
    verified_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, run_id, verification_id),
    FOREIGN KEY (tenant_id, run_id)
        REFERENCES runtime.analysis_runs (tenant_id, run_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS verification.confidence_records (
    tenant_id text NOT NULL,
    run_id text NOT NULL,
    field_name text NOT NULL CHECK (length(trim(field_name)) > 0),
    raw_score double precision CHECK (raw_score IS NULL OR (raw_score >= 0.0 AND raw_score <= 1.0)),
    calibrated_confidence double precision
        CHECK (calibrated_confidence IS NULL OR (calibrated_confidence >= 0.0 AND calibrated_confidence <= 1.0)),
    abstained boolean NOT NULL DEFAULT false,
    calibration_method text NOT NULL,
    PRIMARY KEY (tenant_id, run_id, field_name),
    FOREIGN KEY (tenant_id, run_id)
        REFERENCES runtime.analysis_runs (tenant_id, run_id) ON DELETE CASCADE
);

-- =============================================================================
-- PROFILES: Versioned machine-readable business profiles
-- =============================================================================
CREATE TABLE IF NOT EXISTS profiles.business_profiles (
    tenant_id text NOT NULL,
    run_id text NOT NULL,
    profile_version integer NOT NULL CHECK (profile_version >= 1),
    business_id text NOT NULL,
    manifest_sha256 text NOT NULL CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$'),
    profile_sha256 text NOT NULL CHECK (profile_sha256 ~ '^[0-9a-f]{64}$'),
    verification_status text NOT NULL,
    profile_json jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, run_id, profile_version),
    FOREIGN KEY (tenant_id, run_id)
        REFERENCES runtime.analysis_runs (tenant_id, run_id) ON DELETE CASCADE
);

-- =============================================================================
-- DETERMINISTIC RUNTIME SCHEDULING & FENCING FUNCTIONS (SECURITY INVOKER)
-- =============================================================================
CREATE OR REPLACE FUNCTION runtime.claim_task(
    p_tenant text,
    p_run text,
    p_worker_id text,
    p_lease_seconds integer DEFAULT 30
)
RETURNS SETOF runtime.agent_tasks
LANGUAGE plpgsql
SET search_path = runtime, pg_catalog
AS $$
DECLARE
    v_task runtime.agent_tasks%ROWTYPE;
    v_run_state text;
BEGIN
    IF p_lease_seconds <= 0 THEN
        RAISE EXCEPTION 'lease_seconds must be positive';
    END IF;

    SELECT state INTO v_run_state
    FROM runtime.analysis_runs
    WHERE tenant_id = p_tenant AND run_id = p_run;

    IF v_run_state IS NULL OR v_run_state <> 'running' THEN
        RETURN;
    END IF;

    -- Promote pending tasks whose dependencies have all succeeded
    UPDATE runtime.agent_tasks pt
    SET state = 'ready', updated_at = clock_timestamp()
    WHERE pt.tenant_id = p_tenant
      AND pt.run_id = p_run
      AND pt.state = 'pending'
      AND NOT EXISTS (
          SELECT 1
          FROM unnest(pt.depends_on) AS dep(dep_id)
          LEFT JOIN runtime.agent_tasks dt
            ON dt.tenant_id = pt.tenant_id
           AND dt.run_id = pt.run_id
           AND dt.task_id = dep.dep_id
          WHERE dt.state IS DISTINCT FROM 'succeeded'
      );

    -- Expire timed-out running leases (either re-queue if retries remain or mark failed)
    UPDATE runtime.task_attempts ta
    SET state = 'expired', finished_at = clock_timestamp()
    FROM runtime.agent_tasks t
    WHERE ta.tenant_id = t.tenant_id
      AND ta.run_id = t.run_id
      AND ta.task_id = t.task_id
      AND ta.generation = t.generation
      AND ta.state = 'running'
      AND t.tenant_id = p_tenant
      AND t.run_id = p_run
      AND t.state = 'running'
      AND t.lease_until <= clock_timestamp();

    UPDATE runtime.agent_tasks
    SET state = CASE WHEN attempt_count > max_retries THEN 'failed' ELSE 'ready' END,
        lease_until = NULL,
        worker_id = NULL,
        last_error = CASE WHEN attempt_count > max_retries THEN 'lease_expired_retries_exhausted' ELSE 'lease_expired' END,
        updated_at = clock_timestamp()
    WHERE tenant_id = p_tenant
      AND run_id = p_run
      AND state = 'running'
      AND lease_until <= clock_timestamp();

    -- Deterministically claim highest-priority (lowest integer), lowest task_id ready task
    WITH candidate AS (
        SELECT tenant_id, run_id, task_id
        FROM runtime.agent_tasks
        WHERE tenant_id = p_tenant
          AND run_id = p_run
          AND state = 'ready'
        ORDER BY priority ASC, task_id ASC
        FOR UPDATE SKIP LOCKED
        LIMIT 1
    )
    UPDATE runtime.agent_tasks t
    SET state = 'running',
        generation = t.generation + 1,
        attempt_count = t.attempt_count + 1,
        worker_id = p_worker_id,
        lease_until = clock_timestamp() + make_interval(secs => p_lease_seconds),
        updated_at = clock_timestamp()
    FROM candidate c
    WHERE (t.tenant_id, t.run_id, t.task_id) = (c.tenant_id, c.run_id, c.task_id)
    RETURNING t.* INTO v_task;

    IF NOT FOUND THEN
        RETURN;
    END IF;

    INSERT INTO runtime.task_attempts (tenant_id, run_id, task_id, generation, worker_id, state)
    VALUES (v_task.tenant_id, v_task.run_id, v_task.task_id, v_task.generation, p_worker_id, 'running');

    RETURN NEXT v_task;
END;
$$;

CREATE OR REPLACE FUNCTION runtime.finish_task(
    p_tenant text,
    p_run text,
    p_task_id text,
    p_generation bigint,
    p_result jsonb
)
RETURNS boolean
LANGUAGE plpgsql
SET search_path = runtime, pg_catalog
AS $$
DECLARE
    v_updated integer;
BEGIN
    UPDATE runtime.agent_tasks
    SET state = 'succeeded',
        lease_until = NULL,
        result = p_result,
        updated_at = clock_timestamp()
    WHERE tenant_id = p_tenant
      AND run_id = p_run
      AND task_id = p_task_id
      AND state = 'running'
      AND generation = p_generation
      AND lease_until > clock_timestamp();

    GET DIAGNOSTICS v_updated = ROW_COUNT;
    IF v_updated = 0 THEN
        RETURN false;
    END IF;

    UPDATE runtime.task_attempts
    SET state = 'succeeded', finished_at = clock_timestamp()
    WHERE tenant_id = p_tenant
      AND run_id = p_run
      AND task_id = p_task_id
      AND generation = p_generation;

    -- Promote newly unblocked dependents immediately
    UPDATE runtime.agent_tasks pt
    SET state = 'ready', updated_at = clock_timestamp()
    WHERE pt.tenant_id = p_tenant
      AND pt.run_id = p_run
      AND pt.state = 'pending'
      AND NOT EXISTS (
          SELECT 1
          FROM unnest(pt.depends_on) AS dep(dep_id)
          LEFT JOIN runtime.agent_tasks dt
            ON dt.tenant_id = pt.tenant_id
           AND dt.run_id = pt.run_id
           AND dt.task_id = dep.dep_id
          WHERE dt.state IS DISTINCT FROM 'succeeded'
      );

    RETURN true;
END;
$$;

CREATE OR REPLACE FUNCTION runtime.fail_task(
    p_tenant text,
    p_run text,
    p_task_id text,
    p_generation bigint,
    p_error text
)
RETURNS boolean
LANGUAGE plpgsql
SET search_path = runtime, pg_catalog
AS $$
DECLARE
    v_updated integer;
BEGIN
    UPDATE runtime.agent_tasks
    SET state = CASE WHEN attempt_count <= max_retries THEN 'ready' ELSE 'failed' END,
        lease_until = NULL,
        worker_id = NULL,
        last_error = p_error,
        updated_at = clock_timestamp()
    WHERE tenant_id = p_tenant
      AND run_id = p_run
      AND task_id = p_task_id
      AND state = 'running'
      AND generation = p_generation
      AND lease_until > clock_timestamp();

    GET DIAGNOSTICS v_updated = ROW_COUNT;
    IF v_updated = 0 THEN
        RETURN false;
    END IF;

    UPDATE runtime.task_attempts
    SET state = 'failed', finished_at = clock_timestamp(), error_message = p_error
    WHERE tenant_id = p_tenant
      AND run_id = p_run
      AND task_id = p_task_id
      AND generation = p_generation;

    RETURN true;
END;
$$;

CREATE OR REPLACE FUNCTION runtime.cancel_run(
    p_tenant text,
    p_run text,
    p_reason text
)
RETURNS integer
LANGUAGE plpgsql
SET search_path = runtime, audit, pg_catalog
AS $$
DECLARE
    v_cancelled integer;
BEGIN
    UPDATE runtime.analysis_runs
    SET state = 'cancelled', finished_at = clock_timestamp()
    WHERE tenant_id = p_tenant AND run_id = p_run AND state = 'running';

    UPDATE runtime.agent_tasks
    SET state = 'cancelled', lease_until = NULL, worker_id = NULL,
        last_error = p_reason, updated_at = clock_timestamp()
    WHERE tenant_id = p_tenant AND run_id = p_run
      AND state IN ('pending', 'ready', 'running');

    GET DIAGNOSTICS v_cancelled = ROW_COUNT;

    INSERT INTO audit.audit_events (tenant_id, run_id, actor, event_type, details)
    VALUES (p_tenant, p_run, 'coordinator', 'run_cancelled', jsonb_build_object('reason', p_reason, 'cancelled_tasks', v_cancelled));

    RETURN v_cancelled;
END;
$$;

CREATE OR REPLACE FUNCTION audit.purge_tenant_run(
    p_tenant text,
    p_run text,
    p_actor text
)
RETURNS boolean
LANGUAGE plpgsql
SET search_path = runtime, audit, pg_catalog
AS $$
DECLARE
    v_deleted integer;
BEGIN
    DELETE FROM runtime.analysis_runs
    WHERE tenant_id = p_tenant AND run_id = p_run;
    GET DIAGNOSTICS v_deleted = ROW_COUNT;

    IF v_deleted > 0 THEN
        INSERT INTO audit.audit_events (tenant_id, run_id, actor, event_type, details)
        VALUES (p_tenant, p_run, p_actor, 'authorized_run_purge', jsonb_build_object('deleted_runs', v_deleted));
        RETURN true;
    END IF;
    RETURN false;
END;
$$;

REVOKE ALL ON ALL FUNCTIONS IN SCHEMA runtime FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA audit FROM PUBLIC;

-- =============================================================================
-- ROW-LEVEL SECURITY (ENABLED + FORCED ON ALL TENANT-SCOPED TABLES)
-- =============================================================================
DO $$
DECLARE
    tbl text;
    tables text[] := ARRAY[
        'runtime.businesses',
        'runtime.analysis_runs',
        'runtime.agent_tasks',
        'runtime.task_attempts',
        'runtime.agent_execution_events',
        'evidence.sources',
        'evidence.documents',
        'evidence.evidence_snapshots',
        'evidence.document_sections',
        'evidence.evidence_manifests',
        'evidence.evidence_anchors',
        'intelligence.entities',
        'intelligence.entity_aliases',
        'intelligence.candidate_claims',
        'intelligence.claim_evidence_links',
        'intelligence.kg_relationships',
        'verification.contradictions',
        'verification.verification_results',
        'verification.confidence_records',
        'profiles.business_profiles',
        'audit.audit_events',
        'audit.retention_policies'
    ];
BEGIN
    FOREACH tbl IN ARRAY tables LOOP
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', tbl);
        EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', tbl);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %s', tbl);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %s USING (tenant_id = current_setting(''photon.tenant_id'', true)) WITH CHECK (tenant_id = current_setting(''photon.tenant_id'', true))',
            tbl
        );
    END LOOP;
END $$;
