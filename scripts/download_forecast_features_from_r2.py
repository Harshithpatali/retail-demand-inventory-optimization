"""Download the curated forecasting panel from Cloudflare R2 for experiments."""
from __future__ import annotations
import os
from pathlib import Path
import boto3
from botocore.config import Config

ROOT = Path(__file__).resolve().parents[1]
BUCKET = os.getenv("R2_BUCKET", "m5-retail-analytics")
KEY = os.getenv("R2_FEATURES_KEY", "processed/processed/forecast_features.parquet")
DEST = ROOT / "data/processed/forecast_features.parquet"

def main() -> None:
    required = ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY")
    missing = [name for name in required if not os.getenv(name)]
    if missing:
        raise RuntimeError("Missing required GitHub Actions secrets: " + ", ".join(missing))
    client = boto3.client(
        "s3",
        endpoint_url=f"https://{os.environ['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com",
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
        region_name="auto",
        config=Config(signature_version="s3v4", retries={"max_attempts": 5}),
    )
    DEST.parent.mkdir(parents=True, exist_ok=True)
    client.download_file(BUCKET, KEY, str(DEST))
    if not DEST.is_file() or DEST.stat().st_size == 0:
        raise RuntimeError(f"R2 object downloaded empty: s3://{BUCKET}/{KEY}")
    print(f"Downloaded s3://{BUCKET}/{KEY} ({DEST.stat().st_size:,} bytes)")

if __name__ == "__main__":
    main()
