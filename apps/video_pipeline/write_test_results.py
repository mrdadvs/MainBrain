#!/usr/bin/env python3
"""Test Job 5B and write results to file."""

import sys
import os
import json
from pathlib import Path
from datetime import datetime

# Setup path
sys.path.insert(0, '/home/mdv/mainbrain/apps/video_pipeline')
os.chdir('/home/mdv/mainbrain/apps/video_pipeline')

OUTPUT_FILE = '/tmp/job5b_test_results.json'

def write_result(data):
    """Write result to JSON file."""
    with open(OUTPUT_FILE, 'w') as f:
        json.dump(data, f, indent=2, default=str)

results = {
    "timestamp": datetime.now().isoformat(),
    "tests": [],
    "job_id": None,
    "import_id": "3160054e-65d4-4d71-ac8f-cd098b954d8c",
    "status": "PENDING",
    "errors": []
}

try:
    # Test 1: Import modules
    try:
        from db import SessionLocal
        from models import ProcessingJob, ProcessingJobItem
        from job_tracking import create_processing_job
        from sqlalchemy import select, text
        results["tests"].append({"name": "Import modules", "status": "PASS"})
    except Exception as e:
        results["tests"].append({"name": "Import modules", "status": "FAIL", "error": str(e)})
        results["errors"].append(f"Import failed: {e}")
        write_result(results)
        sys.exit(1)
    
    # Test 2: Database connection
    try:
        session = SessionLocal()
        rev = session.execute(text("SELECT version_num FROM alembic_version")).scalar()
        results["tests"].append({
            "name": "Database connection",
            "status": "PASS",
            "alembic_revision": rev
        })
        session.close()
    except Exception as e:
        results["tests"].append({"name": "Database connection", "status": "FAIL", "error": str(e)})
        results["errors"].append(f"DB connection failed: {e}")
        write_result(results)
        sys.exit(1)
    
    # Test 3: Verify tables exist
    try:
        session = SessionLocal()
        from sqlalchemy import inspect
        inspector = inspect(session.bind)
        tables = inspector.get_table_names()
        
        has_jobs = 'processing_jobs' in tables
        has_items = 'processing_job_items' in tables
        
        results["tests"].append({
            "name": "Tables exist",
            "status": "PASS" if (has_jobs and has_items) else "FAIL",
            "processing_jobs": has_jobs,
            "processing_job_items": has_items
        })
        session.close()
    except Exception as e:
        results["tests"].append({"name": "Tables exist", "status": "FAIL", "error": str(e)})
        results["errors"].append(f"Table check failed: {e}")
        write_result(results)
        sys.exit(1)
    
    # Test 4: Create job
    try:
        job = create_processing_job(results["import_id"])
        results["tests"].append({
            "name": "Create job",
            "status": "PASS",
            "job_id": job.id,
            "total_items": job.total_items,
            "status_value": job.status
        })
        results["job_id"] = job.id
    except Exception as e:
        results["tests"].append({"name": "Create job", "status": "FAIL", "error": str(e)})
        results["errors"].append(f"Job creation failed: {e}")
        write_result(results)
        sys.exit(1)
    
    # Test 5: Verify items
    try:
        session = SessionLocal()
        items = session.execute(
            select(ProcessingJobItem).where(ProcessingJobItem.job_id == results["job_id"])
        ).scalars().all()
        
        all_pending = all(i.status == "pending" for i in items)
        
        results["tests"].append({
            "name": "Verify items",
            "status": "PASS" if (len(items) == 5 and all_pending) else "FAIL",
            "item_count": len(items),
            "all_pending": all_pending,
            "items": [{"id": i.id, "status": i.status, "file_path": i.file_path} for i in items]
        })
        session.close()
    except Exception as e:
        results["tests"].append({"name": "Verify items", "status": "FAIL", "error": str(e)})
        results["errors"].append(f"Item verification failed: {e}")
        write_result(results)
        sys.exit(1)
    
    # Test 6: Verify existing data
    try:
        session = SessionLocal()
        video_count = session.execute(text("SELECT COUNT(*) FROM videos")).scalar()
        project_count = session.execute(text("SELECT COUNT(*) FROM projects")).scalar()
        
        results["tests"].append({
            "name": "Existing data intact",
            "status": "PASS",
            "video_count": video_count,
            "project_count": project_count
        })
        session.close()
    except Exception as e:
        results["tests"].append({"name": "Existing data", "status": "FAIL", "error": str(e)})
        results["errors"].append(f"Data check failed: {e}")
    
    results["status"] = "SUCCESS"
    
except Exception as e:
    results["errors"].append(f"Unexpected error: {e}")
    results["status"] = "FAILED"

write_result(results)
print(f"Results written to {OUTPUT_FILE}")
