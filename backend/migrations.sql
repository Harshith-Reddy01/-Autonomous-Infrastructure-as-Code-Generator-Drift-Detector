-- IaC Drift Detector - PostgreSQL 15+ schema
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "pg_trgm";

CREATE TABLE users (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    username VARCHAR(255) UNIQUE NOT NULL,
    email VARCHAR(255) UNIQUE NOT NULL,
    hashed_password VARCHAR(255),
    role VARCHAR(50) NOT NULL DEFAULT 'viewer',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_login TIMESTAMPTZ
);
CREATE INDEX idx_users_username ON users(username);

CREATE TABLE audit_log (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    action VARCHAR(100) NOT NULL,
    resource_type VARCHAR(100),
    resource_id VARCHAR(500),
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    ip_address VARCHAR(45),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_audit_log_user ON audit_log(user_id, created_at DESC);

CREATE TABLE cloud_accounts (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    provider VARCHAR(50) NOT NULL,
    account_id VARCHAR(255) NOT NULL,
    alias VARCHAR(255),
    role_arn VARCHAR(500),
    external_id VARCHAR(255),
    regions JSONB NOT NULL DEFAULT '[]'::jsonb,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    last_scan_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(provider, account_id)
);

CREATE TABLE scans (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    cloud_account_id UUID NOT NULL REFERENCES cloud_accounts(id) ON DELETE CASCADE,
    provider VARCHAR(50) NOT NULL,
    status VARCHAR(50) NOT NULL DEFAULT 'pending',
    scan_type VARCHAR(50) NOT NULL DEFAULT 'full',
    regions JSONB NOT NULL DEFAULT '[]'::jsonb,
    resource_count INTEGER NOT NULL DEFAULT 0,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    error_message TEXT,
    output_dir VARCHAR(500),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    initiator VARCHAR(255)
);

CREATE TABLE resources (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    scan_id UUID NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
    cloud_account_id UUID NOT NULL REFERENCES cloud_accounts(id) ON DELETE CASCADE,
    provider VARCHAR(50) NOT NULL,
    resource_type VARCHAR(100) NOT NULL,
    external_id VARCHAR(500) NOT NULL,
    name VARCHAR(500) NOT NULL,
    region VARCHAR(100),
    attributes JSONB NOT NULL DEFAULT '{}'::jsonb,
    tags JSONB NOT NULL DEFAULT '{}'::jsonb,
    monthly_cost NUMERIC(10, 2),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_resources_scan ON resources(scan_id);
CREATE INDEX idx_resources_type ON resources(provider, resource_type);
CREATE INDEX idx_resources_attrs ON resources USING GIN (attributes);

CREATE TABLE relationships (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    source_id UUID NOT NULL REFERENCES resources(id) ON DELETE CASCADE,
    target_id UUID NOT NULL REFERENCES resources(id) ON DELETE CASCADE,
    relationship_type VARCHAR(100) NOT NULL,
    edge_features JSONB NOT NULL DEFAULT '{}'::jsonb,
    UNIQUE(source_id, target_id, relationship_type)
);

CREATE TABLE state_snapshots (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    cloud_account_id UUID NOT NULL REFERENCES cloud_accounts(id) ON DELETE CASCADE,
    scan_id UUID REFERENCES scans(id) ON DELETE SET NULL,
    snapshot_data JSONB NOT NULL,
    resource_count INTEGER NOT NULL,
    valid_from TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    valid_to TIMESTAMPTZ,
    changed_by VARCHAR(255),
    change_reason VARCHAR(500)
);
CREATE INDEX idx_snapshots_time ON state_snapshots(cloud_account_id, valid_from DESC);

CREATE TABLE state_diffs (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    snapshot_from_id UUID NOT NULL REFERENCES state_snapshots(id) ON DELETE CASCADE,
    snapshot_to_id UUID NOT NULL REFERENCES state_snapshots(id) ON DELETE CASCADE,
    diff_data JSONB NOT NULL,
    resources_added INTEGER NOT NULL DEFAULT 0,
    resources_modified INTEGER NOT NULL DEFAULT 0,
    resources_removed INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE drift_events (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    resource_id UUID NOT NULL REFERENCES resources(id) ON DELETE CASCADE,
    scan_id UUID NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
    severity VARCHAR(50) NOT NULL,
    attribute_name VARCHAR(255) NOT NULL,
    declared_value JSONB,
    actual_value JSONB,
    semantic_equivalent BOOLEAN NOT NULL DEFAULT FALSE,
    cascade_affected JSONB NOT NULL DEFAULT '[]'::jsonb,
    root_cause VARCHAR(500),
    detected_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    remediated BOOLEAN NOT NULL DEFAULT FALSE,
    remediation_plan JSONB
);
CREATE INDEX idx_drift_severity ON drift_events(severity, detected_at DESC);

CREATE TABLE compliance_scans (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    cloud_account_id UUID NOT NULL REFERENCES cloud_accounts(id) ON DELETE CASCADE,
    provider VARCHAR(50) NOT NULL,
    framework VARCHAR(100) NOT NULL,
    status VARCHAR(50) NOT NULL DEFAULT 'pending',
    pass_count INTEGER NOT NULL DEFAULT 0,
    fail_count INTEGER NOT NULL DEFAULT 0,
    manual_count INTEGER NOT NULL DEFAULT 0,
    score NUMERIC(5, 2) NOT NULL DEFAULT 0.00,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE compliance_findings (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    scan_id UUID NOT NULL REFERENCES compliance_scans(id) ON DELETE CASCADE,
    control_id VARCHAR(50) NOT NULL,
    control_title VARCHAR(500) NOT NULL,
    severity VARCHAR(50) NOT NULL,
    status VARCHAR(50) NOT NULL,
    resource_id UUID REFERENCES resources(id) ON DELETE SET NULL,
    evidence JSONB NOT NULL DEFAULT '{}'::jsonb,
    remediation_guidance TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_findings_scan ON compliance_findings(scan_id);

CREATE TABLE policies (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    name VARCHAR(255) UNIQUE NOT NULL,
    description TEXT,
    provider VARCHAR(50),
    severity VARCHAR(50) NOT NULL DEFAULT 'medium',
    rego_content TEXT NOT NULL,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    version INTEGER NOT NULL DEFAULT 1,
    author VARCHAR(255),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE blast_radius_results (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    plan_id VARCHAR(255) NOT NULL,
    affected_resources JSONB NOT NULL,
    graph_size INTEGER NOT NULL,
    model_version VARCHAR(50) NOT NULL,
    confidence NUMERIC(4, 3) NOT NULL,
    summary TEXT,
    cost_impact JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE cost_estimates (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    plan_id VARCHAR(255),
    resource_id UUID REFERENCES resources(id) ON DELETE SET NULL,
    current_monthly NUMERIC(10, 2) NOT NULL DEFAULT 0.00,
    projected_monthly NUMERIC(10, 2) NOT NULL DEFAULT 0.00,
    monthly_delta NUMERIC(10, 2) NOT NULL,
    breakdown JSONB NOT NULL DEFAULT '{}'::jsonb,
    currency VARCHAR(10) NOT NULL DEFAULT 'USD',
    source VARCHAR(50) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE approval_requests (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    plan_id VARCHAR(255) NOT NULL,
    title VARCHAR(500) NOT NULL,
    description TEXT,
    plan_data JSONB NOT NULL,
    blast_radius_id UUID REFERENCES blast_radius_results(id) ON DELETE SET NULL,
    cost_estimate_id UUID REFERENCES cost_estimates(id) ON DELETE SET NULL,
    llm_summary TEXT,
    status VARCHAR(50) NOT NULL DEFAULT 'pending',
    requested_by VARCHAR(255) NOT NULL,
    reviewed_by VARCHAR(255),
    review_comments TEXT,
    decision_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_approvals_status ON approval_requests(status, created_at DESC);

CREATE TABLE approval_comments (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    approval_id UUID NOT NULL REFERENCES approval_requests(id) ON DELETE CASCADE,
    "user" VARCHAR(255) NOT NULL,
    comment TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_comments_approval ON approval_comments(approval_id, created_at);

CREATE TABLE generated_iac (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    request_id VARCHAR(255) NOT NULL,
    source VARCHAR(50) NOT NULL,
    natural_language_input TEXT,
    structured_json JSONB NOT NULL,
    terraform_hcl TEXT NOT NULL,
    pulumi_typescript TEXT NOT NULL,
    validation_report JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by VARCHAR(255)
);
CREATE INDEX idx_generated_iac_request ON generated_iac(request_id);
