#!/usr/bin/env python3
"""Create pending processing job from test import."""

import sys
import os
from pathlib import Path

# Ensure we can import from current directory
sys.path.insert(0, '/home/mdv/mainbrain/apps/video_pipeline')
os.chdir('/home/mdv/mainbrain/apps/video_pipeline')

# Import what we need
from db import SessionLocal
from models import ProcessingJob, ProcessingJobItem
from job_tracking import create_processing_job
from sqlalchemy import select, text, inspect

# Test import ID (from test import)
TEST_IMPORT_ID = "3160054e-65d4-4d71-ac8f-cd098b954d8c"

def main():
    print("="*80)
    print("JOB 5B MIGRATION AND JOB CREATION TEST")
    print("="*80)
    
    session = SessionLocal()
    
    # Step 1: Verify database connection
    print("\n[1/7] DATABASE CONNECTION TEST")
    try:
        result = session.execute(text("SELECT version()")).scalar()
        print(f"✅ Connected to PostgreSQL")
        print(f"   {result[:60]}...")
    except Exception as e:
        print(f"❌ Database connection failed: {e}")
        return False
    
    # Step 2: Verify tables exist
    print("\n[2/7] SCHEMA VERIFICATION")
    try:
        inspector = inspect(session.bind)
        tables = inspector.get_table_names()
        
        for table in ['processing_jobs', 'processing_job_items', 'videos']:
            if table in tables:
                col_count = len(inspector.get_columns(table))
                print(f"✅ {table}: {col_count} columns")
            else:
                print(f"❌ {table}: NOT FOUND")
                return False
    except Exception as e:
        print(f"❌ Schema verification failed: {e}")
        return False
    
    # Step 3: Check current Alembic revision
    print("\n[3/7] ALEMBIC REVISION CHECK")
    try:
        revision = session.execute(text("SELECT version_num FROM alembic_version")).scalar()
        print(f"✅ Current revision: {revision}")
        if revision != "2e8f5a3c1b9d":
            print(f"❌ Expected revision 2e8f5a3c1b9d, got {revision}")
            return False
    except Exception as e:
        print(f"❌ Revision check failed: {e}")
        return False
    
    # Step 4: Verify existing data is intact
    print("\n[4/7] EXISTING DATA INTEGRITY CHECK")
    try:
        video_count = session.execute(text("SELECT COUNT(*) FROM videos")).scalar()
        project_count = session.execute(text("SELECT COUNT(*) FROM projects")).scalar()
        print(f"✅ Existing videos: {video_count}")
        print(f"✅ Existing projects: {project_count}")
    except Exception as e:
        print(f"❌ Data integrity check failed: {e}")
        return False
    
    # Step 5: Check for existing jobs
    print("\n[5/7] EXISTING JOBS CHECK")
    try:
        existing_jobs = session.execute(text("SELECT COUNT(*) FROM processing_jobs")).scalar()
        print(f"✅ Existing processing jobs: {existing_jobs}")
    except Exception as e:
        print(f"❌ Jobs check failed: {e}")
        return False
    
    session.close()
    
    # Step 6: Try to create job from manifest
    print("\n[6/7] CREATE PROCESSING JOB FROM MANIFEST")
    try:
        job = create_processing_job(TEST_IMPORT_ID)
        print(f"✅ Job created successfully")
        print(f"   Job ID: {job.id}")
        print(f"   Import ID: {job.import_id}")
        print(f"   Status: {job.status}")
        print(f"   Total items: {job.total_items}")
        
        # Verify items were created
        session = SessionLocal()
        items = session.execute(
            select(ProcessingJobItem).where(ProcessingJobItem.job_id == job.id)
        ).scalars().all()
        print(f"   Items created: {len(items)}")
        
        if len(items) != 5:
            print(f"❌ Expected 5 items, got {len(items)}")
            return False
        
        # Verify all items are pending
        all_pending = all(item.status == "pending" for item in items)
        if all_pending:
            print(f"✅ All items are pending")
        else:
            print(f"❌ Not all items are pending")
            return False
        
        session.close()
        job_id = job.id
        
    except Exception as e:
        print(f"❌ Job creation failed: {e}")
        import traceback
        traceback.print_exc()
        return False
    
    # Step 7: Verify job persisted
    print("\n[7/7] JOB PERSISTENCE VERIFICATION")
    try:
        session = SessionLocal()
        retrieved_job = session.get(ProcessingJob, job_id)
        if retrieved_job:
            print(f"✅ Job retrieved from database")
            print(f"   ID: {retrieved_job.id}")
            print(f"   Status: {retrieved_job.status}")
            print(f"   Items: {len(retrieved_job.items)}")
        else:
            print(f"❌ Job not found in database")
            return False
        session.close()
    except Exception as e:
        print(f"❌ Persistence check failed: {e}")
        return False
    
    print("\n" + "="*80)
    print("✅ ALL TESTS PASSED")
    print("="*80)
    print(f"\nPending Job ID: {job_id}")
    print(f"Import ID: {TEST_IMPORT_ID}")
    print(f"Files in job: 5")
    print(f"Status: All pending")
    print("\nMigration is ready for production use.")
    
    return True

if __name__ == '__main__':
    success = main()
    sys.exit(0 if success else 1)
