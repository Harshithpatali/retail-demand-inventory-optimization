"""Upload data-science experiment reports to Cloudflare R2."""
from __future__ import annotations
import os
from pathlib import Path
import boto3
from botocore.config import Config

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"reports/data_science_completion"
BUCKET=os.getenv("R2_BUCKET","m5-retail-analytics")
PREFIX=os.getenv("R2_REPORT_PREFIX","reports/data_science_completion")

def main():
    names=("R2_ACCOUNT_ID","R2_ACCESS_KEY_ID","R2_SECRET_ACCESS_KEY")
    missing=[n for n in names if not os.getenv(n)]
    if missing: raise RuntimeError("Missing R2 secrets: "+", ".join(missing))
    s3=boto3.client("s3",endpoint_url=f"https://{os.environ['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com",
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
        region_name="auto",config=Config(signature_version="s3v4",retries={"max_attempts":5}))
    count=0
    for path in sorted(OUT.rglob("*")):
        if path.is_file():
            key=f"{PREFIX}/{path.relative_to(OUT).as_posix()}"
            s3.upload_file(str(path),BUCKET,key)
            print(f"Uploaded {key} ({path.stat().st_size:,} bytes)")
            count+=1
    if not count: raise RuntimeError("No data-science reports were generated.")
    print(f"Published {count} report files to R2.")
if __name__=="__main__": main()
