#!/usr/bin/env python3
"""
CLI tool for safe media import from removable devices to NAS.

Usage:
    python3 import_media.py list          # List available removable devices
    python3 import_media.py preview ID    # Preview import from device ID
    python3 import_media.py preview ID -p PROJECT_ID  # Preview with project
    python3 import_media.py import ID                  # Execute import
    python3 import_media.py status IMPORT_ID           # Check import status
"""

import sys
import argparse
import json
from pathlib import Path

from removable_media_discovery import discover_removable_media
from safe_media_import import SafeMediaImporter, SafeMediaImporter as Importer


def cmd_list_devices():
    """List all available removable devices with video files."""
    devices = discover_removable_media()
    
    if not devices:
        print("No removable devices with video files found.")
        return 0
    
    print(f"\n📱 Available Devices ({len(devices)}):\n")
    
    for i, device in enumerate(devices, 1):
        print(f"  [{i}] {device.device_name}")
        print(f"      Device ID:    {device.device_id}")
        print(f"      Mount:        {device.mount_point}")
        print(f"      Label:        {device.volume_label or '(none)'}")
        print(f"      Filesystem:   {device.filesystem_type or 'unknown'}")
        print(f"      Videos:       {device.total_video_files}")
        print(f"      Total Size:   {device.total_video_bytes / (1024**3):.2f} GB")
        print()
    
    return 0


def cmd_preview(device_id: str, project_id: str = None, selected_relative_paths=None):
    """Preview an import operation."""
    try:
        importer = SafeMediaImporter()
        manifest = importer.preview_import(
            device_id,
            project_id=project_id,
            selected_relative_paths=selected_relative_paths,
        )
        
        print(f"\n✓ Import Preview")
        print(f"{'=' * 70}")
        print(f"Import ID:       {manifest.import_id}")
        print(f"Source Device:   {manifest.source_device_id}")
        print(f"Mount Point:     {manifest.source_mount_point}")
        print(f"Project:         {manifest.project_id or '(unassigned)'}")
        print(f"Destination:     /mnt/nas/media/raw_media/{manifest.import_id}/")
        print()
        
        print(f"Videos on Card:    {manifest.source_total_files}")
        print(f"Metadata Dups:     {manifest.metadata_duplicates_skipped}")
        print(f"Candidates:        {manifest.total_files} (new={manifest.candidate_new}, ambiguous={manifest.candidate_ambiguous})")
        print(f"Total Size:        {manifest.total_bytes / (1024**3):.2f} GB ({manifest.total_bytes / (1024**2):.0f} MB)")
        print()
        
        if manifest.files:
            print("Videos:")
            for f in manifest.files:
                size_mb = f.size_bytes / (1024**2)
                print(f"  • {f.relative_path} ({size_mb:.1f} MB)")
            print()
        
        if manifest.duplicates:
            print(f"Duplicates (will be skipped): {manifest.duplicates_skipped}")
            for d in manifest.duplicates:
                print(f"  • {Path(d.original_path).name} (already at {d.existing_location})")
            print()
        
        print("To proceed with import, use:")
        print(f"  python3 import_media.py import {device_id}")
        print()
        
        return 0
    
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def cmd_import(device_id: str, _token: str = "", selected_relative_paths=None):
    """Execute import operation."""
    try:
        importer = SafeMediaImporter()
        manifest = importer.preview_import(device_id, selected_relative_paths=selected_relative_paths)
        
        print(f"\n⏳ Importing from {device_id}...")
        print(f"{'=' * 70}")
        
        result = importer.start_import(device_id)
        
        print(f"\n✓ Import Complete")
        print(f"{'=' * 70}")
        print(f"Import ID:       {result.import_id}")
        print(f"Files Imported:  {result.files_completed} / {result.total_files}")
        print(f"Size:            {result.total_bytes / (1024**3):.2f} GB")
        print(f"Location:        /mnt/nas/media/raw_media/{result.import_id}/")
        print()
        
        if result.files_failed > 0:
            print(f"⚠ {result.files_failed} files failed to copy")
            for f in result.files:
                if f.status == "failed":
                    print(f"  • {f.relative_path}: {f.error}")
            print()
        
        if result.duplicates_skipped > 0:
            print(f"ℹ Skipped {result.duplicates_skipped} duplicate files")
            print()
        
        print(f"Manifest saved to:")
        print(f"  /mnt/nas/media/raw_media/{result.import_id}/import-manifest.json")
        print()
        
        return 0 if result.files_failed == 0 else 1
    
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def cmd_status(import_id: str):
    """Check status of a previous import."""
    manifest = Importer.load_manifest(import_id)
    
    if not manifest:
        print(f"Error: Import '{import_id}' not found", file=sys.stderr)
        return 1
    
    print(f"\n📋 Import Status")
    print(f"{'=' * 70}")
    print(f"Import ID:       {manifest.import_id}")
    print(f"Timestamp:       {manifest.import_timestamp}")
    print(f"Source Device:   {manifest.source_device_id}")
    print(f"Mount Point:     {manifest.source_mount_point}")
    print(f"Project:         {manifest.project_id or '(unassigned)'}")
    print()
    
    print(f"Status:")
    print(f"  Completed:     {manifest.files_completed} / {manifest.total_files}")
    print(f"  Failed:        {manifest.files_failed}")
    print(f"  Pending:       {manifest.files_pending}")
    print(f"  Total Size:    {manifest.total_bytes / (1024**3):.2f} GB")
    print()
    
    if manifest.files_pending > 0:
        print(f"Files Pending:")
        for f in manifest.files:
            if f.status == "pending":
                print(f"  • {f.relative_path}")
        print()
    
    if manifest.files_failed > 0:
        print(f"Files Failed:")
        for f in manifest.files:
            if f.status == "failed":
                print(f"  • {f.relative_path}: {f.error}")
        print()
    
    if manifest.duplicates_skipped > 0:
        print(f"Duplicates Skipped: {manifest.duplicates_skipped}")
        print()
    
    print(f"Files:")
    for f in manifest.files:
        size_mb = f.size_bytes / (1024**2)
        status_icon = "✓" if f.status == "completed" else "✗" if f.status == "failed" else "⏳"
        print(f"  {status_icon} {f.relative_path} ({size_mb:.1f} MB) - {f.status}")
    
    print()
    return 0


def cmd_manifest_json(import_id: str):
    """Output manifest as JSON."""
    manifest = Importer.load_manifest(import_id)
    
    if not manifest:
        print(f"Error: Import '{import_id}' not found", file=sys.stderr)
        return 1
    
    print(json.dumps(manifest.to_dict(), indent=2))
    return 0


def main():
    parser = argparse.ArgumentParser(
        description="Safe media import from removable devices to NAS"
    )
    
    subparsers = parser.add_subparsers(dest="command", help="Command to execute")
    
    # list command
    subparsers.add_parser("list", help="List available removable devices")
    
    # preview command
    preview_parser = subparsers.add_parser("preview", help="Preview import from device")
    preview_parser.add_argument("device_id", help="Device ID (from list command)")
    preview_parser.add_argument("-p", "--project", dest="project_id", 
                               help="Optional project ID for association")
    preview_parser.add_argument(
        "--select",
        action="append",
        default=[],
        help="Relative path to import explicitly (repeat for multiple)",
    )
    
    # import command
    import_parser = subparsers.add_parser("import", help="Execute import")
    import_parser.add_argument("device_id", help="Device ID")
    import_parser.add_argument("token", nargs="?", default="", help="Deprecated (ignored)")
    import_parser.add_argument(
        "--select",
        action="append",
        default=[],
        help="Relative path to import explicitly (repeat for multiple)",
    )
    
    # status command
    status_parser = subparsers.add_parser("status", help="Check import status")
    status_parser.add_argument("import_id", help="Import ID (UUID)")
    
    # manifest command
    manifest_parser = subparsers.add_parser("manifest", help="Show import manifest as JSON")
    manifest_parser.add_argument("import_id", help="Import ID (UUID)")
    
    args = parser.parse_args()
    
    if args.command == "list":
        return cmd_list_devices()
    elif args.command == "preview":
        selected = args.select if args.select else None
        return cmd_preview(args.device_id, args.project_id, selected_relative_paths=selected)
    elif args.command == "import":
        selected = args.select if args.select else None
        return cmd_import(args.device_id, args.token, selected_relative_paths=selected)
    elif args.command == "status":
        return cmd_status(args.import_id)
    elif args.command == "manifest":
        return cmd_manifest_json(args.import_id)
    else:
        parser.print_help()
        return 1


if __name__ == "__main__":
    sys.exit(main())
