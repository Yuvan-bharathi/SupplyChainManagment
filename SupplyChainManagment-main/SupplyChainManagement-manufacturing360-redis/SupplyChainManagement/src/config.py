"""Application configuration managed via Pydantic Settings."""

import logging
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.data.m360_guard import is_protected_url

_PLACEHOLDER_DB_URL = "postgresql://neondb_owner:<PASSWORD>@ep-xxxx.us-east-2.aws.neon.tech/neondb?sslmode=require"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

    # Database
    database_url: str = Field(
        default="postgresql://neondb_owner:<PASSWORD>@ep-xxxx.us-east-2.aws.neon.tech/neondb?sslmode=require",
        description="PostgreSQL NeonDB pooled connection string with sslmode=require"
    )
    db_pool_min_size: int = Field(default=1, ge=1)
    db_pool_max_size: int = Field(default=10, ge=1)

    # Data backend (manufacturing360 + Redis migration; see agent_architecture_analysis/12_*.md).
    # "postgres" keeps today's behaviour (every table in the current Postgres database).
    # "hybrid" reads reference data from the read-only manufacturing360 database and keeps agent state in Redis.
    data_backend: Literal["postgres", "hybrid"] = Field(
        default="postgres",
        description="postgres = current behaviour; hybrid = manufacturing360 (read-only) + Redis",
    )
    manufacturing_database_url: str | None = Field(
        default=None,
        description="Read-only manufacturing360 connection string (used only when DATA_BACKEND=hybrid)",
    )
    redis_url: str = Field(
        default="redis://localhost:6379/0",
        description="Redis connection URL for agent state and seeded data (used only when DATA_BACKEND=hybrid)",
    )
    redis_key_prefix: str = Field(default="scm", description="Namespace prefix for every Redis key")
    seed_rng_seed: int = Field(default=360, description="Fixed seed so synthetic data is identical on every run")

    blocked_protected_settings: list[str] = Field(
        default_factory=list, exclude=True,
        description="Names of legacy database settings that pointed at manufacturing360 and were disabled",
    )

    @model_validator(mode="after")
    def _never_use_manufacturing360_as_a_legacy_database(self) -> "Settings":
        """Hard rule: manufacturing360 is read-only and only reachable through src.data.m360.

        A legacy URL (DATABASE_URL / INVENTORY_DATABASE_URL) that points at it would let old code paths write there,
        so it is disabled. A DATABASE_URL that targets manufacturing360 is moved to MANUFACTURING_DATABASE_URL when that
        is not set (the read-only sync uses it), then replaced by an unusable placeholder.
        """
        blocked: list[str] = []
        mfg = self.manufacturing_database_url
        if is_protected_url(self.database_url, mfg):
            if not (mfg or "").strip():
                self.manufacturing_database_url = self.database_url
            self.database_url = _PLACEHOLDER_DB_URL
            blocked.append("DATABASE_URL")
        if is_protected_url(self.inventory_database_url, self.manufacturing_database_url):
            self.inventory_database_url = None
            blocked.append("INVENTORY_DATABASE_URL")
        self.blocked_protected_settings = blocked
        if blocked:
            logging.getLogger("config").warning(
                "%s pointed at manufacturing360 and was disabled: that database is read-only and only reachable "
                "through the manufacturing360 sync (MANUFACTURING_DATABASE_URL).", ", ".join(blocked))
        return self

    @property
    def effective_manufacturing_db_url(self) -> str:
        """Return the manufacturing360 URL (fail fast if unset or still a placeholder)."""
        url = (self.manufacturing_database_url or "").strip()
        if not url:
            raise ValueError(
                "MANUFACTURING_DATABASE_URL is missing. Set it in .env when DATA_BACKEND=hybrid "
                "(read-only manufacturing360 connection string)."
            )
        if any(ph in url for ph in ("<PASSWORD>", "YOUR_PASSWORD")):
            raise ValueError("MANUFACTURING_DATABASE_URL contains an unreplaced placeholder.")
        return url

    # Mailbox (Ethereal or Mailpit)
    mail_server_type: Literal["ethereal", "mailpit", "generic_imap"] = Field(default="ethereal")
    smtp_host: str = Field(default="smtp.ethereal.email")
    smtp_port: int = Field(default=587)
    smtp_user: str = Field(default="")
    smtp_password: str = Field(default="")
    
    imap_host: str = Field(default="imap.ethereal.email")
    imap_port: int = Field(default=993)
    imap_user: str = Field(default="")
    imap_password: str = Field(default="")
    mail_poll_folder: str = Field(default="INBOX")
    mail_processed_folder: str = Field(default="Processed")

    # Domo AI Services LLM Settings
    domo_instance: str = Field(
        default="",
        description="Domo instance domain prefix (e.g. 'mycompany' for https://mycompany.domo.com)"
    )
    domo_developer_token: SecretStr = Field(
        default=SecretStr(""),
        description="Secret Domo developer token passed in X-DOMO-Developer-Token header"
    )
    domo_model_id: str | None = Field(
        default=None,
        description="Optional Domo model ID; empty string or None uses Domo default model"
    )
    llm_timeout_seconds: int = Field(default=60, ge=5)
    llm_max_retries: int = Field(default=2, ge=0)
    temperature: float = Field(default=0.0)

    domo_native_tools: bool = Field(
        default=False,
        description="Send native tool specs to Domo and accept native tool calls (enable only after "
        "scripts/probe_domo_tool_calling.py reports SUPPORTED); JSON-in-text stays the fallback",
    )

    @property
    def domo_base_url(self) -> str:
        """Construct full base URL for the Domo instance."""
        inst = self.domo_instance.strip()
        if not inst:
            return ""
        if inst.startswith(("http://", "https://")):
            inst = inst.split("://")[1]
        inst = inst.rstrip("/")
        inst = inst.removesuffix(".domo.com")
        return f"https://{inst}.domo.com"

    def get_domo_token_value(self) -> str:
        """Safely retrieve plaintext token value for HTTP header generation only."""
        return self.domo_developer_token.get_secret_value()

    # Scheduler and Agent loop
    poll_interval_seconds: int = Field(default=60, ge=5)
    agent_recursion_limit: int = Field(default=15, ge=5)

    # Inventory Agent Settings
    default_plant_id: str = Field(default="P01", description="Default manufacturing plant ID (P01 or P02)")
    production_lead_days: int = Field(default=7, ge=0, description="Lead days required for production")
    buffer_days: int = Field(default=3, ge=0, description="Safety buffer days before customer requested date")
    reservation_ttl_days: int = Field(default=14, ge=1, description="Days before soft reservations expire")
    plan_ttl_minutes: int = Field(default=60, ge=5, description="Minutes before draft inventory check plan expires")
    inventory_database_url: str | None = Field(default=None, description="Optional DB URL for inventory_agent_service role")

    # Inventory Agent v3 Allocation Settings
    allocation_horizon_days: int = Field(default=30, ge=1, description="Conflict detection horizon in days by need_by_date")
    conflict_scan_enabled: bool = Field(default=True, description="Enable periodic safety-net allocation conflict scan")
    conflict_scan_minutes: int = Field(default=60, ge=1, description="Interval in minutes for safety-net conflict scans")
    signal_min_confidence: float = Field(default=0.8, ge=0.0, le=1.0, description="Minimum confidence for risk signals to affect cost")
    proposal_ttl_hours: int = Field(default=8, ge=1, description="How long a planner has to approve a proposal (hours before expiry)")
    auto_approve_max_value: float = Field(default=0.0, ge=0.0, description="Must remain 0.0; no autonomous allocation commits")
    allocation_agent_mode: Literal["fast", "react"] = Field(
        default="fast",
        description="fast: code builds and prices the options, the AI reads notes and chooses (2 short calls, ~20-40 s). "
        "react: the original tool-calling loop (12-20 calls, 4-9 min per conflict).",
    )
    allocation_parallel_workers: int = Field(default=4, ge=1, le=16, description="Conflicts worked on at the same time in a scan")

    # Event Dispatcher & Order Orchestrator Settings
    dispatch_poll_seconds: int = Field(default=10, ge=1, description="Fallback polling interval for scm.order_events dispatcher")
    dispatch_max_attempts: int = Field(default=5, ge=1, description="Maximum retry attempts before marking an event failed")
    orch_poll_seconds: int = Field(default=10, ge=1, description="Fallback polling interval for Order Orchestrator consumer")
    orch_max_attempts: int = Field(default=5, ge=1, description="Maximum retry attempts for Orchestrator outbox events")
    orch_claim_lease_seconds: int = Field(default=900, ge=60, description="Claim lease; an event still processing after this (dead worker) is requeued")
    batch_window_seconds: float = Field(default=10.0, ge=0.0, description="Micro-batching window for simultaneous same-plant orders")
    allow_hard_reallocation: bool = Field(default=False, description="Must remain false; hard reservations are never preempted")
    preempt_min_saving_pct: float = Field(default=5.0, ge=0.0, description="Minimum net saving % required to recommend preemption")
    reallocation_cooldown_hours: int = Field(
        default=24,
        ge=1,
        description="Cooldown hours during which a reallocation recipient cannot act as donor for the displaced order",
    )

    # Downstream RFQ, Dummy Planning, Transport & Delivery Date Settings
    rfq_mode: Literal["agentic", "deterministic"] = Field(
        default="agentic",
        description="Execution mode for RFQ supplier selection agent",
    )
    date_percentile: Literal["P50", "P80", "P90"] = Field(
        default="P80",
        description="Conservative duration percentile used for supplier & transit estimates",
    )
    ship_partial_allowed: bool = Field(
        default=True,
        description="Business assumption: allow reporting split-lot delivery dates alongside single complete date",
    )
    auto_commit_promise: bool = Field(
        default=False,
        description="Must remain false; delivery dates are proposals pending planner confirmation",
    )
    allow_high_risk: bool = Field(
        default=False,
        description="Exclude high-risk suppliers unless explicitly enabled",
    )
    inbound_qc_days: int = Field(default=1, ge=0)
    post_prod_days: int = Field(default=1, ge=0)
    fg_handling_days: int = Field(default=1, ge=0)
    min_samples: int = Field(default=5, ge=1)
    history_months: int = Field(default=18, ge=1)
    planning_horizon_days: int = Field(default=120, ge=1)

    @property
    def effective_inventory_db_url(self) -> str:
        """Return required database URL using inventory_agent_service credentials (fail fast if unset)."""
        url = (self.inventory_database_url or "").strip()
        if not url and "INVENTORY_DATABASE_URL" in self.blocked_protected_settings:
            raise ValueError(
                "INVENTORY_DATABASE_URL pointed at manufacturing360 and was disabled (the application never writes "
                "there). Use a different database, or run with DATA_BACKEND=hybrid."
            )
        if not url:
            raise ValueError(
                "INVENTORY_DATABASE_URL is missing. Set INVENTORY_DATABASE_URL in .env or environment "
                "using the least-privilege inventory_agent_service role (hard-coded credential fallbacks are disabled)."
            )
        if any(ph in url for ph in ("<PASSWORD>", "<INVENTORY_DB_PASSWORD>", "YOUR_PASSWORD")):
            raise ValueError(
                "INVENTORY_DATABASE_URL contains an unreplaced placeholder. Provide real credentials in .env or environment."
            )
        return url

    # Observability
    langchain_tracing_v2: bool = Field(default=False)
    langchain_api_key: str = Field(default="")
    langchain_project: str = Field(default="email-order-intake")
    otel_exporter_otlp_endpoint: str = Field(
        default="",
        description="OTLP/HTTP collector endpoint; tracing is enabled only when set and opentelemetry is installed",
    )
    otel_service_name: str = Field(default="scm-agent-backend")

    # ------------------------------------------------------------------
    # Production platform (API contract, security, integrations)
    # ------------------------------------------------------------------
    app_env: Literal["local", "dev", "staging", "production"] = Field(
        default="local",
        description="Deployment environment; 'staging'/'production' forbid AUTH_MODE=disabled",
    )
    auth_mode: Literal["oidc", "hs256", "disabled"] = Field(
        default="hs256",
        description="oidc = verify RS256 tokens via JWKS (SSO); hs256 = shared-secret JWT (service-to-service/dev)",
    )
    auth_jwt_secret: SecretStr = Field(default=SecretStr(""), description="HS256 shared secret (>= 32 chars)")
    auth_issuer: str = Field(default="", description="Expected token issuer (iss)")
    auth_audience: str = Field(default="scm-agent-api", description="Expected token audience (aud)")
    auth_jwks_url: str = Field(default="", description="OIDC JWKS URL, e.g. https://login.microsoftonline.com/<tenant>/discovery/v2.0/keys")
    auth_roles_claim: str = Field(default="roles", description="Token claim holding the user's roles")
    auth_name_claim: str = Field(default="name")
    auth_tenant_claim: str = Field(default="tid")
    auth_clock_skew_seconds: int = Field(default=60, ge=0)
    approval_limit_planner: float = Field(default=500000.0, ge=0, description="Max order value a planner may approve")
    approval_limit_senior_planner: float = Field(default=5000000.0, ge=0)
    cors_allow_origins: str = Field(default="", description="Comma-separated UI origins allowed by CORS")
    idempotency_ttl_hours: int = Field(default=24, ge=1)

    # Webhooks (outbound event delivery to UI backend / ERP / Teams)
    webhook_signing_secret: SecretStr = Field(default=SecretStr(""), description="HMAC-SHA256 secret for webhook signatures")
    webhook_timeout_seconds: float = Field(default=10.0, gt=0)
    webhook_max_attempts: int = Field(default=8, ge=1)

    # LLM resilience & cost accounting
    llm_circuit_failure_threshold: int = Field(default=5, ge=1)
    llm_circuit_reset_seconds: int = Field(default=120, ge=5)
    llm_cost_per_1k_input_tokens: float = Field(default=0.0, ge=0)
    llm_cost_per_1k_output_tokens: float = Field(default=0.0, ge=0)
    prompt_policy_version: str = Field(default="2026.12", description="Version tag stamped on every agent decision")

    # Customer & supplier communications (drafts always need human approval unless explicitly enabled)
    mail_from_address: str = Field(default="", description="From address for outbound customer/supplier mail")
    comms_auto_send: bool = Field(default=False, description="Must stay false in production: drafts require approval")
    company_name: str = Field(default="Our Company")
    company_address: str = Field(default="", description="Registered address printed on generated documents")
    document_accent_color: str = Field(default="#0B7A6E", pattern=r"^#[0-9A-Fa-f]{6}$",
                                       description="Brand colour for generated documents")

    # Quotes
    quote_validity_days: int = Field(default=15, ge=1)
    quote_default_margin_pct: float = Field(default=20.0, ge=0)
    quote_default_transit_days: int = Field(default=3, ge=0, description="Working days assumed for delivery when no lane history")
    quote_price_history_lines: int = Field(default=10, ge=1)

    # Risk monitor
    risk_scan_minutes: int = Field(default=60, ge=5)
    agent_jobs_in_poller: bool = Field(
        default=True, description="Run agent jobs inside the mail poller; set false when a separate `workers` process runs them"
    )
    risk_at_risk_slack_days: int = Field(default=2, ge=0, description="Orders with slack below this are flagged at-risk")

    # Intake enhancements
    ocr_enabled: bool = Field(default=True, description="OCR scanned PDFs when pytesseract + tesseract are available")
    customer_match_threshold: float = Field(default=0.86, ge=0.5, le=1.0)
    field_review_confidence: float = Field(default=0.75, ge=0.0, le=1.0)

    # Production planning
    planning_provider: Literal["dummy", "finite_capacity"] = Field(
        default="dummy",
        description="'finite_capacity' uses the PuLP MILP scheduler over scm.capacity_calendar",
    )
    planning_solver_seconds: int = Field(default=10, ge=1, le=120, description="MILP time limit per planning request")

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.cors_allow_origins.split(",") if o.strip()]

    @property
    def is_production_like(self) -> bool:
        return self.app_env in ("staging", "production")


def get_settings() -> Settings:
    """Return loaded settings instance."""
    return Settings()
