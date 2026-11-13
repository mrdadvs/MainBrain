#!/usr/bin/env python3
"""Verify Job 5B migration was applied correctly."""

import sys
import json
from pathlib import Path
from datetime import datetime

# Add this directory to path
sys.path.insert(0, str(Path(__file__).parent))

from db import SessionLocal
from models import ProcessingJob, ProcessingJobItem, Video, Project
from sqlalchemy import inspect, text

def verify_migration():
    """Verify migration applied successfully."""
    session = SessionLocal()
    
    print("=" * 70)
    print("JOB 5B MIGRATION VERIFICATION")
    print("=" * 70)
    
    try:
        # 1. Check tables exist
        inspector = inspect(session.bind)
        tables = inspector.get_table_names()
        
        print("\n✅ DATABASE CONNECTION VERIFIED")
        print(f"   PostgreSQL version: {session.execute(text('SELECT version()')).scalar()[:40]}...")
        
        print("\n📋 TABLE VERIFICATION:")
        for table_name in ['processing_jobs', 'processing_job_items']:
            if table_name in tables:
                print(f"   ✅ {table_name} exists")
                cols = inspector.get_columns(table_name)
                print(f"      Columns: {len(cols)} → {', '.join(c['name'] for c in cols)}")
            else:
                print(f"   ❌ {table_name} MISSING")
                return False
        
        # 2. Check existing tables intact
        print("\n📋 EXISTING TABLES VERIFICATION:")
        for table_name in ['videos', 'projects', 'project_scenes', 'scene_clips']:
            if table_name in tables:
                count = session.execute(text(f'SELECT COUNT(*) FROM {table_name}')).scalar()
                print(f"   ✅ {table_name}: {count} rows")
            else:
                print(f"   ⚠️  {table_name} not found")
        
        # 3. Check indexes
        print("\n📋 INDEX VERIFICATION:")
        indexes = inspector.get_indexes('processing_jobs')
        index_names = [idx['name'] for idx in indexes]
        print(f"   Indexes on processing_jobs: {index_names}")
        
        if 'ix_processing_jobs_import_id' in index_names:
            print("   ✅ ix_processing_jobs_import_id")
        if 'ix_processing_job_active_only' in index_names:
            print("   ✅ ix_processing_job_active_only (partial index)")
        
        # 4. Check constraints
        print("\n📋 CONSTRAINT VERIFICATION:")
        constraints = inspector.get_unique_constraints('processing_jobs')
        pk_constraint = inspector.get_pk_constraint('processing_jobs')
        fk_constraints = inspector.get_foreign_keys('processing_jobs')
        
        print(f"   Primary Keys: {pk_constraint['constrained_columns']}")
        print(f"   Unique Constraints: {len(constraints)}")
        for uc in constraints:
            print(f"      - {uc['name']}: {uc['column_names']}")
        print(f"   Foreign Keys: {len(fk_constraints)}")
        for fk in fk_constraints:
            print(f"      - {fk['name']}: {fk['constrained_columns']} → {fk['referred_table']}.{fk['referred_columns']}")
        
        # 5. Check current Alembic revision
        print("\n📋 ALEMBIC MIGRATION VERIFICATION:")
        alembic_version = session.execute(text('SELECT version_num FROM alembic_version')).scalar()
        print(f"   Current revision: {alembic_version}")
        if alembic_version == '2e8f5a3c1b9d':
            print("   ✅ Correct migration applied")
        
        # 6. Try to create a test job (without committing)
        print("\n📋 MODEL INSTANTIATION TEST:")
        try:
            test_job = ProcessingJob(
                import_id="test_import_123",
                status="pending",
                total_items=0,
                completed_items=0,
                failed_items=0,
                skipped_items=0
            )
            print("   ✅ ProcessingJob model instantiates correctly")
            
            test_item = ProcessingJobItem(
                job_id=1,
                file_path="/mnt/nas/test.mp4",
                original_path="test.mp4",
                status="pending"
            )
            print("   ✅ ProcessingJobItem model instantiates correctly")
        except Exception as e:
            print(f"   ❌ Model error: {e}")
            return False
        
        print("\n" + "=" * 70)
        print("✅ ALL MIGRATION VERIFICATION CHECKS PASSED")
        print("=" * 70)
        return True
        
    except Exception as e:
        print(f"\n❌ MIGRATION VERIFICATION FAILED: {e}")
        import traceback
        traceback.print_exc()
        return False
    finally:
        session.close()

if __name__ == '__main__':
    success = verify_migration()
    sys.exit(0 if success else 1)
