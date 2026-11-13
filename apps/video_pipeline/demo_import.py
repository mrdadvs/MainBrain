#!/usr/bin/env python3
"""
Demo: Safe media import workflow with mocked devices.

Shows the complete preview -> token -> import workflow without requiring
a physical SD card or NAS mount.
"""

import tempfile
import shutil
import json
from pathlib import Path
from unittest.mock import patch, MagicMock

from safe_media_import import SafeMediaImporter
from removable_media_discovery import RemovableDevice, VideoFile


def create_mock_source_files():
    """Create temporary source video files."""
    source_dir = Path(tempfile.gettempdir()) / "demo_sdcard" / "DCIM"
    source_dir.mkdir(parents=True, exist_ok=True)
    
    # Create mock video files
    for i in range(3):
        video_file = source_dir / f"VID_{i+1:05d}.mp4"
        video_file.write_bytes(b"mock video data " * 1000)  # ~15 KB
    
    return source_dir.parent


def create_mock_device(source_dir):
    """Create a RemovableDevice pointing to mock files."""
    files = []
    for video_file in (source_dir / "DCIM").glob("*.mp4"):
        files.append(VideoFile(
            path=str(video_file),
            size_bytes=video_file.stat().st_size,
            extension=".mp4",
        ))
    
    return RemovableDevice(
        device_id="sdb1",
        device_name="sdb1",
        mount_point=str(source_dir),
        volume_label="DEMO_CARD",
        filesystem_type="exfat",
        total_video_files=len(files),
        total_video_bytes=sum(f.size_bytes for f in files),
        video_files=files,
        discovery_time="2026-10-31T00:00:00Z",
    )


def demo():
    """Run complete demo workflow."""
    print("=" * 70)
    print("SAFE MEDIA IMPORT - WORKFLOW DEMO")
    print("=" * 70)
    print()
    
    # Create temp NAS directory
    temp_nas = Path(tempfile.gettempdir()) / "demo_nas"
    if temp_nas.exists():
        shutil.rmtree(temp_nas)
    temp_nas.mkdir(parents=True)
    
    # Create mock source files
    source_dir = create_mock_source_files()
    mock_device = create_mock_device(source_dir)
    
    print(f"📱 Mock Removable Device")
    print(f"  Device ID:    {mock_device.device_id}")
    print(f"  Mount:        {mock_device.mount_point}")
    print(f"  Label:        {mock_device.volume_label}")
    print(f"  Videos:       {mock_device.total_video_files}")
    print(f"  Total Size:   {mock_device.total_video_bytes / 1024:.1f} KB")
    print()
    
    try:
        # Patch NAS_BASE to use temp directory
        with patch("safe_media_import.NAS_BASE", temp_nas):
            # Step 1: Preview
            print("Step 1️⃣  PREVIEW IMPORT")
            print("-" * 70)
            
            importer = SafeMediaImporter()
            
            with patch("safe_media_import.RemovableMediaDiscovery") as mock_discovery_class:
                mock_discovery = MagicMock()
                mock_discovery.discover.return_value = [mock_device]
                mock_discovery_class.return_value = mock_discovery
                
                preview = importer.preview_import("sdb1", project_id="sidewalk-chalk-3")
            
            print(f"✓ Preview generated")
            print(f"  Import ID:    {preview.import_id}")
            print(f"  Project:      {preview.project_id}")
            print(f"  Files:        {preview.total_files}")
            print(f"  Total Size:   {preview.total_bytes / 1024:.1f} KB")
            print(f"  Destination:  {temp_nas / preview.import_id}")
            print()
            
            print("Files to import:")
            for f in preview.files:
                size_kb = f.size_bytes / 1024
                print(f"  • {f.relative_path} ({size_kb:.1f} KB)")
            print()
            
            # Step 2: Generate confirmation token
            print("Step 2️⃣  GENERATE CONFIRMATION TOKEN")
            print("-" * 70)
            
            token = importer._generate_confirmation_token(preview)
            print(f"✓ Confirmation token: {token}")
            print(f"  (Token is tied to source device, import ID, and file count)")
            print()
            
            # Step 3: Execute import
            print("Step 3️⃣  EXECUTE IMPORT")
            print("-" * 70)
            
            with patch("safe_media_import.RemovableMediaDiscovery") as mock_discovery_class:
                mock_discovery = MagicMock()
                mock_discovery.discover.return_value = [mock_device]
                mock_discovery_class.return_value = mock_discovery
                
                result = importer.start_import("sdb1", token)
            
            print(f"✓ Import completed")
            print(f"  Files copied:   {result.files_completed} / {result.total_files}")
            print(f"  Files failed:   {result.files_failed}")
            print(f"  Size imported:  {result.total_bytes / 1024:.1f} KB")
            print()
            
            # Verify files were copied
            dest_dir = temp_nas / result.import_id
            copied_files = list(dest_dir.glob("**/*.mp4"))
            print(f"Files in destination directory:")
            for cf in copied_files:
                print(f"  ✓ {cf.relative_to(dest_dir)}")
            print()
            
            # Step 4: Verify manifest
            print("Step 4️⃣  VERIFY IMPORT MANIFEST")
            print("-" * 70)
            
            manifest_path = dest_dir / "import-manifest.json"
            if manifest_path.exists():
                print(f"✓ Manifest saved: {manifest_path}")
                with open(manifest_path) as f:
                    manifest_data = json.load(f)
                
                print()
                print("Manifest summary:")
                print(f"  Import ID:       {manifest_data['import_id']}")
                print(f"  Device:          {manifest_data['source_device_id']}")
                print(f"  Project:         {manifest_data['project_id'] or '(unassigned)'}")
                print(f"  Timestamp:       {manifest_data['import_timestamp']}")
                print(f"  Total Files:     {manifest_data['summary']['total_files']}")
                print(f"  Completed:       {manifest_data['summary']['files_completed']}")
                print(f"  Failed:          {manifest_data['summary']['files_failed']}")
                print()
                
                print("File records:")
                for file_record in manifest_data['files'][:3]:  # Show first 3
                    print(f"  • {file_record['relative_path']}")
                    print(f"    Status:    {file_record['status']}")
                    print(f"    SHA256:    {file_record['sha256_dest'][:16]}...")
                    print(f"    Size:      {file_record['size_bytes'] / 1024:.1f} KB")
                print()
            else:
                print("✗ Manifest not found!")
            
            # Step 5: Show next steps
            print("Step 5️⃣  NEXT STEPS")
            print("-" * 70)
            print("""
The imported originals are now safely stored on NAS:
  Location: /mnt/nas/media/raw_media/{import_id}/

Next, you can:
  1. Characterize videos (transcription, scene detection, thumbnails)
  2. Manually review and assign to projects
  3. Use ML to suggest project associations based on:
     - Transcripts
     - Filenames and dates
     - Visual analysis

All operations preserve the original files and their import metadata.
            """)
    
    finally:
        # Clean up
        shutil.rmtree(source_dir.parent, ignore_errors=True)
        shutil.rmtree(temp_nas, ignore_errors=True)


if __name__ == "__main__":
    demo()
