"""Application settings loaded from environment variables."""
from __future__ import annotations

import os
from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8",
        case_sensitive=False, extra="ignore",
    )

    # General
    app_name: str = "iac-drift-detector"
    app_env: Literal["development", "staging", "production"] = "development"
    app_version: str = "1.0.0"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    secret_key: str = "change-me"
    jwt_secret: str = "change-me-jwt-secret"
    jwt_algorithm: str = "HS256"
    jwt_expiry_minutes: int = 60
    cors_origins: str = "http://localhost:3000,http://localhost:8000"
    api_v1_prefix: str = "/api/v1"

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    # Database
    postgres_host: str = "postgres"
    postgres_port: int = 5432
    postgres_user: str = "iac"
    postgres_password: str = "iac_dev_password_change_in_prod"
    postgres_db: str = "iac_drift"
    database_url: str = "postgresql+asyncpg://iac:iac_dev_password_change_in_prod@postgres:5432/iac_drift"
    db_pool_size: int = 20
    db_max_overflow: int = 10
    db_echo: bool = False

    # Redis
    redis_host: str = "redis"
    redis_port: int = 6379
    redis_url: str = "redis://redis:6379/0"
    redis_cache_ttl_mutable: int = 300
    redis_cache_ttl_static: int = 3600

    # Celery
    celery_broker_url: str = "redis://redis:6379/0"
    celery_result_backend: str = "redis://redis:6379/1"
    celery_task_time_limit: int = 1800
    celery_task_soft_time_limit: int = 1500

    # OIDC
    oidc_issuer: str = "http://keycloak:8080/realms/iac-drift"
    oidc_client_id: str = "iac-drift-frontend"
    oidc_client_secret: str = "change-me"
    oidc_redirect_uri: str = "http://localhost:3000/api/auth/callback"
    default_admin_user: str = "admin"
    default_admin_password: str = "admin"
    default_viewer_user: str = "viewer"
    default_viewer_password: str = "viewer"

    # AWS
    aws_enabled: bool = False
    aws_regions: str = "us-east-1"
    aws_accounts: str = ""
    aws_access_key_id: str = ""
    aws_secret_access_key: str = ""
    aws_session_token: str = ""
    aws_session_name: str = "iac-drift-scanner"
    aws_session_duration: int = 3600
    aws_max_retries: int = 5
    aws_connect_timeout: int = 10
    aws_read_timeout: int = 60
    aws_max_resources_per_type: int = 1000
    aws_rate_limit_qps: int = 10

    @property
    def aws_regions_list(self) -> list[str]:
        return [r.strip() for r in self.aws_regions.split(",") if r.strip()]

    # GCP
    gcp_enabled: bool = False
    gcp_projects: str = ""
    gcp_sa_key_path: str = ""
    google_application_credentials: str = ""
    gcp_max_resources_per_type: int = 1000
    gcp_rate_limit_qps: int = 10

    @property
    def gcp_projects_list(self) -> list[str]:
        return [p.strip() for p in self.gcp_projects.split(",") if p.strip()]

    # Azure
    azure_enabled: bool = False
    azure_subscriptions: str = ""
    azure_tenant_id: str = ""
    azure_client_id: str = ""
    azure_client_secret: str = ""
    azure_max_resources_per_type: int = 1000
    azure_rate_limit_qps: int = 10

    @property
    def azure_subscriptions_list(self) -> list[str]:
        return [s.strip() for s in self.azure_subscriptions.split(",") if s.strip()]

    # Terraformer
    terraformer_bin: str = "/usr/local/bin/terraformer"
    terraformer_output_dir: str = "/data/scans"
    terraform_bin: str = "terraform"

    # Drift
    drift_interval_minutes: int = 5
    drift_full_scan_hours: int = 24
    drift_incremental: bool = True
    drift_semantic_equivalence: bool = True
    drift_cascade_analysis: bool = True

    compliance_rules_path: str = "/compliancerules/cis_controls_full.json"

    # Compliance
    compliance_interval_hours: int = 24
    prowler_bin: str = "/usr/local/bin/prowler"
    opa_url: str = "http://opa:8181"
    opa_policy_path: str = "/policies"

    # GNN
    gnn_inference_url: str = "http://gnn-inference:8001"
    gnn_model_path: str = "/app/checkpoints/gnn_v1.pt"
    gnn_batch_size: int = 64
    gnn_partition_threshold: int = 1000
    gnn_device: str = "cpu"

    # LLM
    ollama_url: str = "http://ollama:11434"
    ollama_model: str = "llama3:8b"
    groq_api_key: str = ""
    groq_model: str = "llama-3.1-70b-versatile"
    llm_backend: Literal["ollama", "groq"] = "ollama"
    llm_temperature: float = 0.3
    llm_max_tokens: int = 2000

    # Cost
    infracost_bin: str = "/usr/local/bin/infracost"
    infracost_api_key: str = ""
    cost_cache_ttl: int = 3600

    # Observability
    otel_service_name: str = "iac-drift-detector"
    otel_exporter_otlp_endpoint: str = "http://otel-collector:4317"
    prometheus_multiproc_dir: str = "/tmp/prometheus"
    loki_url: str = "http://loki:3100"

    # Misc
    public_url: str = "http://localhost:3000"
    cloudflare_tunnel_token: str = ""

    # Policy webhooks
    policy_webhook_url: str | None = None  # If set, POST violations here
    policy_webhook_timeout: int = 10  # seconds

    @property
    def has_aws_creds(self) -> bool:
        return bool(
            self.aws_access_key_id or self.aws_accounts
            or os.getenv("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI")
            or os.getenv("AWS_ROLE_ARN")
            or os.path.exists("/var/run/secrets/aws")
        )

    @property
    def has_gcp_creds(self) -> bool:
        return bool(
            self.gcp_sa_key_path or os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
            or os.path.exists("/var/run/secrets/google")
        )

    @property
    def has_azure_creds(self) -> bool:
        return bool(
            self.azure_client_id and self.azure_client_secret
            or os.getenv("AZURE_FEDERATED_TOKEN_FILE")
            or os.path.exists("/var/run/secrets/azure/tokens")
        )


@lru_cache(maxsize=1)
def get_settings():
    return Settings()


settings = get_settings()