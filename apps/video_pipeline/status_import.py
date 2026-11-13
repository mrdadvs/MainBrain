#!/usr/bin/env python3
"""
Quick reference and status check for Job 4: Safe Media Import

Run this to verify installation and see CLI usage examples.
"""

import sys
import subprocess
from pathlib import Path


def check_files():
    """Verify all Job 4 files exist."""
    print("=" * 70)
    print("JOB 4: SAFE MEDIA IMPORT - STATUS CHECK")
    print("=" * 70)
    print()
    
    files = {
        "safe_media_import.py": "Core import module",
        "test_safe_media_import.py": "18 unit tests",
        "import_media.py": "CLI tool",
        "demo_import.py": "Workflow demo",
        "JOB4_COMPLETION.md": "Documentation",
    }
    
    print("📁 Files Status:")
    all_exist = True
    for filename, desc in files.items():
        path = Path(__file__).parent / filename
        exists = path.exists()
        status = "✓" if exists else "✗"
        print(f"  {status} {filename:40} ({desc})")
        if not exists:
            all_exist = False
    
    print()
    return all_exist


def run_tests():
    """Run unit tests."""
    print("🧪 Running Unit Tests:")
    print("-" * 70)
    
    result = subprocess.run(
        [sys.executable, "-m", "unittest", 
         "test_safe_media_import", "-v"],
        capture_output=True,
        text=True,
    )
    
    if result.returncode == 0:
        # Count tests
        lines = result.stderr.split("\n")
        test_count = len([l for l in lines if l.startswith("test_")])
        print(f"✓ All {test_count} tests PASSED")
    else:
        print(f"✗ Tests FAILED")
        return False
    
    print()
    return True


def show_usage():
    """Show usage examples."""
    print("📖 Usage Examples:")
    print("-" * 70)
    print()
    
    print("CLI Commands:")
    print()
    print("1. List removable devices:")
    print("   python3 import_media.py list")
    print()
    
    print("2. Preview import (without project):")
    print("   python3 import_media.py preview <device_id>")
    print()
    
    print("3. Preview with project association:")
    print("   python3 import_media.py preview <device_id> -p sidewalk-chalk-3")
    print()
    
    print("4. Execute import:")
    print("   python3 import_media.py import <device_id> <confirmation_token>")
    print()
    
    print("5. Check import status:")
    print("   python3 import_media.py status <import_id>")
    print()
    
    print("6. Export manifest as JSON:")
    print("   python3 import_media.py manifest <import_id>")
    print()
    
    print("7. Run demo with mocked device:")
    print("   python3 demo_import.py")
    print()


def show_python_api():
    """Show Python API examples."""
    print("🐍 Python API:")
    print("-" * 70)
    print()
    
    print("from safe_media_import import SafeMediaImporter")
    print()
    
    print("# Create importer")
    print("importer = SafeMediaImporter()")
    print()
    
    print("# Preview (no changes made)")
    print("manifest = importer.preview_import('sdb1', project_id='sidewalk-chalk-3')")
    print("print(f'Would import {manifest.total_files} files to {manifest.import_id}')")
    print()
    
    print("# Generate confirmation token")
    print("token = importer._generate_confirmation_token(manifest)")
    print()
    
    print("# Execute import")
    print("result = importer.start_import('sdb1', token)")
    print("print(f'Imported {result.files_completed} files, failed: {result.files_failed}')")
    print()
    
    print("# Check status later")
    print("loaded = SafeMediaImporter.load_manifest(result.import_id)")
    print("print(f'Status: {loaded.files_completed}/{loaded.total_files} completed')")
    print()


def show_features():
    """Show key features."""
    print("✨ Key Features:")
    print("-" * 70)
    
    features = [
        ("Discovery", "Reuses removable-media-discovery module"),
        ("Safe copying", "Temp files + atomic rename + SHA256 verification"),
        ("Duplicates", "SHA256-based detection across imports"),
        ("Manifests", "JSON audit trail with each import"),
        ("Optional projects", "Project association is separate step"),
        ("Python + CLI", "Both interfaces available"),
        ("Non-destructive", "Never modifies or deletes source files"),
        ("No schema changes", "Works with existing database schema"),
    ]
    
    for name, desc in features:
        print(f"  • {name:20} — {desc}")
    
    print()


def show_workflow():
    """Show import workflow."""
    print("🔄 Import Workflow:")
    print("-" * 70)
    print()
    
    steps = [
        ("1. List Devices", "python3 import_media.py list"),
        ("2. Preview", "python3 import_media.py preview sdb1 -p project_id"),
        ("3. Review", "User reviews files, destination, duplicates"),
        ("4. Confirm", "Copy confirmation token from preview output"),
        ("5. Import", "python3 import_media.py import sdb1 <token>"),
        ("6. Verify", "Files copied to /mnt/nas/media/raw_media/<import_id>/"),
        ("7. Check", "python3 import_media.py status <import_id>"),
    ]
    
    for step, action in steps:
        print(f"  {step:20} → {action}")
    
    print()


def show_destination():
    """Show NAS destination structure."""
    print("📁 NAS Destination Structure:")
    print("-" * 70)
    print()
    
    print("""
/mnt/nas/media/
├── raw_media/
│   └── <import_id>/
│       ├── DCIM/
│       │   ├── video_001.mp4
│       │   └── video_002.mp4
│       ├── Videos/
│       │   └── recording.mkv
│       └── import-manifest.json    ← Audit trail
    """)
    
    print("  • Each import gets unique UUID directory")
    print("  • Original camera folder structure preserved")
    print("  • Manifest records source, destination, checksums, status")
    print()


def show_next_steps():
    """Show future work."""
    print("🚀 Next Steps (Future Jobs):")
    print("-" * 70)
    
    steps = [
        ("Job 5", "MCP Integration - wrap as MCP tools for Librarian"),
        ("Job 6", "Auto-characterization - transcribe + scene detect + thumbs"),
        ("Job 7", "Project Classification - manual or ML-suggested"),
        ("Later", "UI for selection, Buzz notifications, batch operations"),
    ]
    
    for job, desc in steps:
        print(f"  {job:6} → {desc}")
    
    print()


def main():
    """Run all checks."""
    files_ok = check_files()
    tests_ok = run_tests()
    
    if not files_ok:
        print("✗ Missing files")
        return 1
    
    show_features()
    show_usage()
    show_python_api()
    show_workflow()
    show_destination()
    show_next_steps()
    
    print("=" * 70)
    if files_ok and tests_ok:
        print("✓ Job 4: Safe Media Import is ready!")
        print()
        print("Quick start:")
        print("  1. python3 demo_import.py                    # See demo")
        print("  2. python3 import_media.py list              # List devices")
        print("  3. python3 import_media.py preview <id>      # Preview import")
        print()
        print("Full documentation: JOB4_COMPLETION.md")
        return 0
    else:
        print("✗ There are issues to fix")
        return 1


if __name__ == "__main__":
    sys.exit(main())
