"""Publish all expanded research outputs to Cloudflare R2 with a SHA-256 manifest."""
from __future__ import annotations
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import boto3
from botocore.config import Config

ROOT = Path(__file__).resolve().parents[1]
BUCKET = os.getenv("R2_BUCKET", "m5-retail-analytics")
PREFIX = os.getenv("R2_RESEARCH_PREFIX", "reports/research_expansion")
SOURCES = {
    "report": ROOT / "reports/research_expansion",
    "full_population_eda": ROOT / "reports/eda/full_data",
    "full_population_forecasting": ROOT / "reports/full_population_forecasting",
    "rolling_origin_tables": ROOT / "reports/tables",
    "detailed_200_series": ROOT / "reports/data_science_completion",
}
INCLUDE_TABLE_PREFIXES = ("rolling_origin_refit_", "inventory_sensitivity_")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> None:
    required = ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY")
    missing = [name for name in required if not os.getenv(name)]
    if missing:
        raise RuntimeError("Missing R2 credentials: " + ", ".join(missing))
    s3 = boto3.client(
        "s3",
        endpoint_url=f"https://{os.environ['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com",
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
        region_name="auto",
        config=Config(signature_version="s3v4", retries={"max_attempts": 5}),
    )
    objects = []
    for label, root in SOURCES.items():
        if not root.exists():
            raise FileNotFoundError(f"Research output directory is missing: {root}")
        for path in sorted(p for p in root.rglob("*") if p.is_file()):
            if label == "rolling_origin_tables" and not path.name.startswith(INCLUDE_TABLE_PREFIXES):
                continue
            if label == "detailed_200_series" and path.name in {"fixed_origin_predictions.json"}:
                # Large prediction payloads are preserved in the GitHub artifact;
                # compact diagnostics and reports are published to R2.
                continue
            relative = path.relative_to(root).as_posix()
            key = f"{PREFIX}/{label}/{relative}"
            s3.upload_file(str(path), BUCKET, key)
            objects.append({
                "key": key, "bytes": path.stat().st_size, "sha256": sha256(path),
                "source": str(path.relative_to(ROOT)),
            })
            print(f"Uploaded s3://{BUCKET}/{key} ({path.stat().st_size:,} bytes)")
    if not objects:
        raise RuntimeError("No research outputs were uploaded.")
    manifest = {
        "project": "retail-demand-inventory-optimization",
        "research_track": "expanded_m5_research",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "bucket": BUCKET,
        "prefix": PREFIX,
        "object_count": len(objects),
        "objects": objects,
        "scope_note": "Full-population descriptive/forecast outputs cover 30,490 M5 series. Rolling-origin detailed diagnostics and covariate/censoring/inventory experiments use the curated 200-series panel unless each output states otherwise.",
        "evidence_boundary": "Synthetic censoring is not stockout identification. Inventory replay is simulation, not realized savings. Operational validation requires external inventory and cost records.",
    }
    manifest_path = ROOT / "reports/research_expansion" / "r2_publication_manifest.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    key = f"{PREFIX}/r2_publication_manifest.json"
    s3.put_object(
        Bucket=BUCKET, Key=key, Body=manifest_path.read_bytes(),
        ContentType="application/json",
    )
    print(f"Published {len(objects)} research objects and manifest to s3://{BUCKET}/{PREFIX}/")


if __name__ == "__main__":
    main()
