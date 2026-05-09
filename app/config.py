from functools import lru_cache
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    oidc_issuer: str
    oidc_audience: str
    oidc_jwks_uri: str | None = None
    oidc_default_rate_limit: int = 60
    jwks_cache_ttl: int = 300

    keydb_url: str

    s3_bucket: str
    s3_prefix: str = "logs"
    aws_access_key_id: str
    aws_secret_access_key: str
    aws_region: str = "us-east-1"
    aws_endpoint_url: str | None = None

    log_dir: str = "/data/logs"
    log_level: str = "INFO"
    s3_sync_interval: int = 300
    port: int = 8000
    config_path: str = "/app/config.yaml"

    aws_account_id: str = ""
    deployment_environment: str = "production"
    service_name: str = ""

    model_config = {"env_file": ".env", "extra": "ignore"}


@lru_cache
def get_settings() -> Settings:
    return Settings()
