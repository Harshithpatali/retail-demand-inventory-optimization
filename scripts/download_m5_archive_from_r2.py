"""Download the original M5 source archive from Cloudflare R2.

This avoids dependence on the paused Supabase Storage project during research
reproduction. The archive is extracted into data/raw for the existing pipeline.
"""
from __future__ import annotations

import os
import zipfile
from pathlib import Path

import boto3
from botocore.config import Config

ROOT = Path(__file__).resolve().parents[1]
BUCKET = os.getenv("R2_BUCKET", "m5-retail-analytics")
KEY = os.getenv("R2_ARCHIVE_KEY", "raw/m5-forecasting-accuracy.zip")
ARCHIVE = ROOT / ".m5_download" / "m5_source.zip"
RAW = ROOT / "data" / "raw"


def main() -> None:
    required = ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY")
    missing = [key for key in required if not os.getenv(key)]
    if missing:
        raise RuntimeError("Missing R2 credentials: " + ", ".join(missing))

    client = boto3.client(
        "s3",
        endpoint_url=f"https://{os.environ['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com",
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
        region_name="auto",
        config=Config(signature_version="s3v4", retries={"max_attempts": 5}),
    )
    ARCHIVE.parent.mkdir(parents=True, exist_ok=True)
    client.download_file(BUCKET, KEY, str(ARCHIVE))
    if not ARCHIVE.is_file() or ARCHIVE.stat().st_size < 1_000_000:
        raise RuntimeError("The R2 M5 archive is missing or unexpectedly small.")

    RAW.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(ARCHIVE) as bundle:
        members = [m for m in bundle.namelist() if Path(m).name in {
            "sales_train_evaluation.csv", "sales_train_validation.csv",
            "calendar.csv", "sell_prices.csv",
        }]
        required_names = {"calendar.csv", "sell_prices.csv"}
        available = {Path(m).name for m in members}
        if not required_names.issubset(available) or not (
            {"sales_train_evaluation.csv", "sales_train_validation.csv"} & available
        ):
            raise RuntimeError(f"Archive is missing required M5 files: {sorted(available)}")
        for member in members:
            target = RAW / Path(member).name
            with bundle.open(member) as source, target.open("wb") as dest:
                while block := source.read(1024 * 1024):
                    dest.write(block)
    print(f"Downloaded s3://{BUCKET}/{KEY} ({ARCHIVE.stat().st_size:,} bytes)")
    print("Extracted:", ", ".join(sorted(p.name for p in RAW.glob("*.csv"))))


if __name__ == "__main__":
    main()
