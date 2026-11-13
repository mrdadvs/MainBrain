#!/usr/bin/env python3
"""
Quick reference and status check for removable media discovery module.
Run this to verify installation and see usage examples.
"""

import sys
import subprocess
from pathlib import Path


def check_files():
    """Verify all required files exist."""
    print("=" * 70)
    print("REMOVABLE MEDIA DISCOVERY - STATUS CHECK")
    print("=" * 70)
    print()
    
    required_files = {
        "removable_media_discovery.py": "Core module",
        "test_removable_media_discovery.py": "Unit tests",
        "discover_devices.py": "CLI tool",
        "demo_discovery.py": "Demo with mocked data",
        "README_REMOVABLE_MEDIA.md": "Documentation",
    }
    
    base_path = Path(__file__).parent
    all_exist = True
    
    print("📁 File Status:")
    for filename, description in required_files.items():
        filepath = base_path / filename
        exists = filepath.exists()
        status = "✓" if exists else "✗"
        print(f"  {status} {filename:40} ({description})")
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
         "test_removable_media_discovery.TestRemovableMediaDiscovery", "-v"],
        capture_output=True,
        text=True,
    )
    
    if result.returncode == 0:
        # Count tests from output
        lines = result.stderr.split("\n")
        test_lines = [l for l in lines if l.startswith("test_")]
        print(f"✓ All {len(test_lines)} tests PASSED")
    else:
        print(f"✗ Tests FAILED")
        print(result.stderr)
        return False
    
    print()
    return True


def show_usage():
    """Show usage examples."""
    print("📖 Usage Examples:")
    print("-" * 70)
    print()
    
    print("1. CLI Discovery (human-readable):")
    print("   $ python3 discover_devices.py")
    print()
    
    print("2. CLI Discovery (JSON output):")
    print("   $ python3 discover_devices.py --json")
    print()
    
    print("3. CLI Discovery (verbose, show all files):")
    print("   $ python3 discover_devices.py --verbose")
    print()
    
    print("4. Demo with mocked device:")
    print("   $ python3 demo_discovery.py")
    print()
    
    print("5. Run all tests:")
    print("   $ python3 -m unittest test_removable_media_discovery -v")
    print()
    
    print("6. Python API:")
    print("   from removable_media_discovery import discover_removable_media")
    print("   devices = discover_removable_media()")
    print("   for device in devices:")
    print("       print(f'{device.mount_point}: {device.total_video_files} videos')")
    print()


def show_features():
    """Show key features."""
    print("✨ Key Features:")
    print("-" * 70)
    
    features = [
        ("Discovery", "Finds mounted USB drives and SD cards"),
        ("Inventory", "Catalogs video files (.mp4, .mov, .mkv, .avi, .m4v)"),
        ("Allowlist", "Only accepts known removable mount points"),
        ("Non-destructive", "Read-only, no mounting or file modification"),
        ("Robust", "Handles errors gracefully, skips inaccessible paths"),
        ("Tested", "16 unit tests, all mocked (no physical device needed)"),
        ("Standalone", "Independent module, doesn't modify pipeline"),
        ("JSON export", "Structured output for integration"),
    ]
    
    for name, description in features:
        print(f"  • {name:15} — {description}")
    
    print()


def show_requirements():
    """Show system requirements."""
    print("🔧 System Requirements:")
    print("-" * 70)
    
    print("  • Python 3.7+")
    print("  • Linux system with:")
    print("    - lsblk command (util-linux package)")
    print("    - /proc/mounts readable (standard on Linux)")
    print("  • No additional Python packages needed")
    print()
    
    print("  All dependencies: subprocess, json, os, pathlib (stdlib only)")
    print()


def show_next_steps():
    """Show future integration points."""
    print("🚀 Next Steps for Integration:")
    print("-" * 70)
    
    steps = [
        ("1. MCP Server", "Wrap discover_removable_media() as MCP tools"),
        ("2. Ingestion", "Allow user to select device → trigger characterize.py"),
        ("3. Notifications", "Buzz integration to notify on device discovery"),
        ("4. UI", "Streamlit viewer or web UI for device selection"),
    ]
    
    for step, description in steps:
        print(f"  {step:20} → {description}")
    
    print()


if __name__ == "__main__":
    # Run checks
    files_ok = check_files()
    tests_ok = run_tests()
    
    # Show information
    show_features()
    show_usage()
    show_requirements()
    show_next_steps()
    
    # Summary
    print("=" * 70)
    if files_ok and tests_ok:
        print("✓ Removable Media Discovery is ready to use!")
        print()
        print("Start with: python3 demo_discovery.py")
        print("See more:   python3 discover_devices.py --help")
        sys.exit(0)
    else:
        print("✗ There are issues to fix")
        sys.exit(1)
