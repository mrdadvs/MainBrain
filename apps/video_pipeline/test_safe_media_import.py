"""
Unit tests for safe media import module.

Tests use mocked removable devices and temporary directories,
so no physical device or real NAS mount is required.
"""

import unittest
import tempfile
import shutil
import json
import os
from pathlib import Path
from unittest.mock import patch, MagicMock, mock_open
import hashlib

from safe_media_import import (
    SafeMediaImporter,
    ImportManifest,
    ImportFileRecord,
    DuplicateRecord,
    preview_import_operation,
    execute_import_operation,
)
from removable_media_discovery import RemovableDevice, VideoFile


def create_mock_device(device_id="sdb1", mount_point="/media/sdcard", video_count=2):
    """Create a mock RemovableDevice for testing."""
    videos = []
    for i in range(video_count):
        videos.append(VideoFile(
            path=f"{mount_point}/DCIM/video_{i+1:03d}.mp4",
            size_bytes=100 * 1024 * 1024,  # 100 MB each
            extension=".mp4",
        ))
    
    return RemovableDevice(
        device_id=device_id,
        device_name=device_id,
        mount_point=mount_point,
        volume_label="TEST_CARD",
        filesystem_type="exfat",
        total_video_files=video_count,
        total_video_bytes=100 * 1024 * 1024 * video_count,
        video_files=videos,
        discovery_time="2026-10-31T00:00:00Z",
    )


class TestSafeMediaImporter(unittest.TestCase):
    """Unit tests for SafeMediaImporter."""
    
    def setUp(self):
        """Create temp directory for NAS simulation."""
        self.temp_dir = tempfile.mkdtemp()
        self.nas_base = Path(self.temp_dir) / "media" / "raw_media"
        self.nas_base.mkdir(parents=True, exist_ok=True)
        
        # Patch NAS_BASE
        self.patcher = patch("safe_media_import.NAS_BASE", self.nas_base)
        self.mock_nas = self.patcher.start()
        self.mount_check_patcher = patch.object(
            SafeMediaImporter,
            "_verify_nas_mount",
            return_value=None,
        )
        self.mount_check_patcher.start()
        
        self.importer = SafeMediaImporter()
    
    def tearDown(self):
        """Clean up temp directory."""
        self.mount_check_patcher.stop()
        self.patcher.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)
    
    def test_import_file_record_creation(self):
        """Test ImportFileRecord dataclass."""
        record = ImportFileRecord(
            original_path="/media/video.mp4",
            relative_path="DCIM/video.mp4",
            dest_path="/mnt/nas/media/raw_media/uuid/DCIM/video.mp4",
            size_bytes=1024,
        )
        
        self.assertEqual(record.status, "pending")
        self.assertFalse(record.verified)
        self.assertIsNone(record.error)
    
    def test_duplicate_record_creation(self):
        """Test DuplicateRecord dataclass."""
        dup = DuplicateRecord(
            original_path="/media/video.mp4",
            sha256="abc123",
            existing_location="/mnt/nas/uuid1/video.mp4",
            reason="exact_duplicate",
        )
        
        self.assertEqual(dup.original_path, "/media/video.mp4")
        self.assertEqual(dup.reason, "exact_duplicate")
    
    def test_import_manifest_properties(self):
        """Test ImportManifest summary properties."""
        manifest = ImportManifest(
            import_id="test-id",
            source_device_id="sdb1",
            source_mount_point="/media/sdcard",
            import_timestamp="2026-10-31T00:00:00Z",
        )
        
        # Add files
        manifest.files.append(ImportFileRecord(
            original_path="/media/v1.mp4",
            relative_path="v1.mp4",
            dest_path="/dest/v1.mp4",
            size_bytes=100,
            status="completed",
        ))
        manifest.files.append(ImportFileRecord(
            original_path="/media/v2.mp4",
            relative_path="v2.mp4",
            dest_path="/dest/v2.mp4",
            size_bytes=200,
            status="pending",
        ))
        manifest.duplicates.append(DuplicateRecord(
            original_path="/media/v3.mp4",
            sha256="xyz",
            existing_location="/other/v3.mp4",
            reason="exact_duplicate",
        ))
        
        self.assertEqual(manifest.total_files, 2)
        self.assertEqual(manifest.total_bytes, 300)
        self.assertEqual(manifest.files_completed, 1)
        self.assertEqual(manifest.files_pending, 1)
        self.assertEqual(manifest.duplicates_skipped, 1)
    
    def test_import_manifest_serialization(self):
        """Test ImportManifest to/from dict conversion."""
        manifest = ImportManifest(
            import_id="test-id",
            source_device_id="sdb1",
            source_mount_point="/media/sdcard",
            import_timestamp="2026-10-31T00:00:00Z",
            project_id="sidewalk-chalk-3",
        )
        
        manifest.files.append(ImportFileRecord(
            original_path="/media/v1.mp4",
            relative_path="v1.mp4",
            dest_path="/dest/v1.mp4",
            size_bytes=100,
        ))
        
        # Serialize and deserialize
        data = manifest.to_dict()
        self.assertIn("import_id", data)
        self.assertIn("files", data)
        self.assertIn("summary", data)
        
        restored = ImportManifest.from_dict(data)
        self.assertEqual(restored.import_id, manifest.import_id)
        self.assertEqual(restored.project_id, "sidewalk-chalk-3")
        self.assertEqual(len(restored.files), 1)
    
    def test_preview_import_with_mocked_device(self):
        """Test preview_import with mocked removable device."""
        mock_device = create_mock_device()
        
        with patch("safe_media_import.RemovableMediaDiscovery") as mock_discovery_class:
            mock_discovery = MagicMock()
            mock_discovery.discover.return_value = [mock_device]
            mock_discovery_class.return_value = mock_discovery
            
            # Mock SHA256 calculation for preview (duplicate check)
            with patch.object(self.importer, "_calculate_sha256", return_value="abc123"):
                manifest = self.importer.preview_import("sdb1")
        
        self.assertEqual(manifest.source_device_id, "sdb1")
        self.assertEqual(manifest.source_mount_point, "/media/sdcard")
        self.assertEqual(manifest.total_files, 2)
        self.assertEqual(manifest.total_bytes, 200 * 1024 * 1024)
    
    def test_preview_import_with_project_id(self):
        """Test preview_import with optional project ID."""
        mock_device = create_mock_device()
        
        with patch("safe_media_import.RemovableMediaDiscovery") as mock_discovery_class:
            mock_discovery = MagicMock()
            mock_discovery.discover.return_value = [mock_device]
            mock_discovery_class.return_value = mock_discovery
            
            with patch.object(self.importer, "_calculate_sha256", return_value="abc123"):
                manifest = self.importer.preview_import("sdb1", project_id="sidewalk-chalk-3")
        
        self.assertEqual(manifest.project_id, "sidewalk-chalk-3")

    def test_preview_import_metadata_screening(self):
        """Metadata match skips known files and leaves ambiguous/new candidates."""
        source_root = Path(self.temp_dir) / "source" / "DCIM"
        source_root.mkdir(parents=True, exist_ok=True)

        known = source_root / "GX010001.MP4"
        ambiguous = source_root / "GX010002.MP4"
        new_file = source_root / "GX010003.MP4"
        known.write_bytes(b"k" * 16)
        ambiguous.write_bytes(b"a" * 32)
        new_file.write_bytes(b"n" * 64)

        known_mtime = 1710000000
        ambiguous_mtime = 1900000100
        new_mtime = 1710000200
        os.utime(known, (known_mtime, known_mtime))
        os.utime(ambiguous, (ambiguous_mtime, ambiguous_mtime))
        os.utime(new_file, (new_mtime, new_mtime))

        existing_import = ImportManifest(
            import_id="prev-import",
            source_device_id="sda1",
            source_mount_point=str(source_root.parent),
            import_timestamp="2026-10-31T00:00:00Z",
            source_total_files=2,
            source_total_bytes=48,
            files=[
                ImportFileRecord(
                    original_path="/old/GX010001.MP4",
                    relative_path="DCIM/GX010001.MP4",
                    dest_path="/mnt/nas/media/raw_media/prev-import/DCIM/GX010001.MP4",
                    size_bytes=16,
                    source_mtime_epoch=float(known_mtime),
                    verified=True,
                    status="completed",
                    sha256="known-sha",
                    sha256_dest="known-sha",
                ),
                ImportFileRecord(
                    original_path="/old/GX010002.MP4",
                    relative_path="DCIM/GX010002.MP4",
                    dest_path="/mnt/nas/media/raw_media/prev-import/DCIM/GX010002.MP4",
                    size_bytes=32,
                    source_mtime_epoch=float(ambiguous_mtime - 77),
                    verified=True,
                    status="completed",
                    sha256="amb-old-sha",
                    sha256_dest="amb-old-sha",
                ),
            ],
        )
        self.importer._save_manifest(existing_import)

        mock_device = RemovableDevice(
            device_id="sdb1",
            device_name="sdb1",
            mount_point=str(source_root.parent),
            volume_label="TEST",
            filesystem_type="exfat",
            total_video_files=3,
            total_video_bytes=16 + 32 + 64,
            video_files=[
                VideoFile(str(known), 16, ".mp4"),
                VideoFile(str(ambiguous), 32, ".mp4"),
                VideoFile(str(new_file), 64, ".mp4"),
            ],
            discovery_time="2026-10-31T00:00:00Z",
        )
        with patch("safe_media_import.RemovableMediaDiscovery") as mock_discovery_class:
            mock_discovery = MagicMock()
            mock_discovery.discover.return_value = [mock_device]
            mock_discovery_class.return_value = mock_discovery
            manifest = self.importer.preview_import("sdb1")

        self.assertEqual(manifest.source_total_files, 3)
        self.assertEqual(manifest.metadata_duplicates_skipped, 1)
        self.assertEqual(manifest.total_files, 2)
        self.assertEqual(manifest.candidate_ambiguous, 1)
        self.assertEqual(manifest.candidate_new, 1)
        reasons = {f.relative_path: f.candidate_reason for f in manifest.files}
        self.assertEqual(reasons["DCIM/GX010002.MP4"], "ambiguous")
        self.assertEqual(reasons["DCIM/GX010003.MP4"], "new")

    def test_preview_import_selected_relative_paths(self):
        """Selected relative paths limit candidate list."""
        source_root = Path(self.temp_dir) / "source" / "DCIM"
        source_root.mkdir(parents=True, exist_ok=True)
        f1 = source_root / "A.MP4"
        f2 = source_root / "B.MP4"
        f1.write_bytes(b"a")
        f2.write_bytes(b"b")

        mock_device = RemovableDevice(
            device_id="sdb1",
            device_name="sdb1",
            mount_point=str(source_root.parent),
            volume_label="TEST",
            filesystem_type="exfat",
            total_video_files=2,
            total_video_bytes=2,
            video_files=[
                VideoFile(str(f1), 1, ".mp4"),
                VideoFile(str(f2), 1, ".mp4"),
            ],
            discovery_time="2026-10-31T00:00:00Z",
        )
        with patch("safe_media_import.RemovableMediaDiscovery") as mock_discovery_class:
            mock_discovery = MagicMock()
            mock_discovery.discover.return_value = [mock_device]
            mock_discovery_class.return_value = mock_discovery
            manifest = self.importer.preview_import(
                "sdb1",
                selected_relative_paths=["DCIM/B.MP4"],
            )

        self.assertEqual(manifest.total_files, 1)
        self.assertEqual(manifest.files[0].relative_path, "DCIM/B.MP4")
    
    def test_preview_import_device_not_found(self):
        """Test preview_import with invalid device ID."""
        with patch("safe_media_import.RemovableMediaDiscovery") as mock_discovery_class:
            mock_discovery = MagicMock()
            mock_discovery.discover.return_value = []
            mock_discovery_class.return_value = mock_discovery
            
            with self.assertRaises(ValueError) as ctx:
                self.importer.preview_import("invalid_id")
            
            self.assertIn("not found", str(ctx.exception))
    
    def test_calculate_sha256(self):
        """Test SHA256 calculation."""
        # Create a temporary file
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(b"test content")
            temp_path = f.name
        
        try:
            sha256_1 = self.importer._calculate_sha256(Path(temp_path))
            sha256_2 = self.importer._calculate_sha256(Path(temp_path))
            
            # Should be consistent
            self.assertEqual(sha256_1, sha256_2)
            
            # Should be 64 hex characters
            self.assertEqual(len(sha256_1), 64)
            self.assertTrue(all(c in "0123456789abcdef" for c in sha256_1))
        finally:
            Path(temp_path).unlink()
    
    def test_get_available_space(self):
        """Test available space check."""
        space = self.importer._get_available_space(self.nas_base)
        
        # Should return a positive number (temp dir has space)
        self.assertGreater(space, 0)
    
    def test_insufficient_space_detection(self):
        """Test detection of insufficient NAS space."""
        mock_device = create_mock_device(video_count=100)  # Very large
        
        with patch("safe_media_import.RemovableMediaDiscovery") as mock_discovery_class:
            mock_discovery = MagicMock()
            mock_discovery.discover.return_value = [mock_device]
            mock_discovery_class.return_value = mock_discovery
            
            with patch.object(self.importer, "_calculate_sha256", return_value="abc123"):
                with patch.object(self.importer, "_get_available_space", return_value=1):
                    with self.assertRaises(ValueError) as ctx:
                        self.importer.preview_import("sdb1")
                    
                    self.assertIn("Insufficient space", str(ctx.exception))
    
    def test_copy_file_safe_success(self):
        """Test safe file copy with verification."""
        # Create a source file
        with tempfile.NamedTemporaryFile(delete=False, suffix=".mp4") as f:
            f.write(b"test video data")
            source_path = f.name
        
        try:
            dest_path = self.nas_base / "test_import" / "video.mp4"
            
            record = ImportFileRecord(
                original_path=source_path,
                relative_path="video.mp4",
                dest_path=str(dest_path),
                size_bytes=15,
            )
            
            self.importer._copy_file_safe(record, "/media")
            
            # Should be copied and verified
            self.assertEqual(record.status, "completed")
            self.assertTrue(record.verified)
            self.assertEqual(record.sha256_source, record.sha256_dest)
            self.assertTrue(dest_path.exists())
        finally:
            Path(source_path).unlink()
    
    def test_copy_file_safe_checksum_mismatch(self):
        """Test handling of checksum mismatch during copy."""
        with tempfile.NamedTemporaryFile(delete=False, suffix=".mp4") as f:
            f.write(b"test data")
            source_path = f.name
        
        try:
            dest_path = self.nas_base / "test_import" / "video.mp4"
            
            record = ImportFileRecord(
                original_path=source_path,
                relative_path="video.mp4",
                dest_path=str(dest_path),
                size_bytes=9,
            )
            
            # Mock the copy to simulate checksum mismatch
            with patch("shutil.copy2"):
                with patch.object(self.importer, "_calculate_sha256") as mock_sha:
                    mock_sha.side_effect = ["abc123", "def456"]  # Mismatch
                    
                    # Create parent directory and temp file
                    dest_path.parent.mkdir(parents=True, exist_ok=True)
                    Path(str(dest_path) + ".tmp").touch()
                    
                    self.importer._copy_file_safe(record, "/media")
            
            # Should mark as failed
            self.assertEqual(record.status, "failed")
            self.assertIn("Checksum mismatch", record.error)
        finally:
            Path(source_path).unlink()
    
    def test_start_import_without_preview(self):
        """Test that start_import requires preview_import first."""
        with self.assertRaises(ValueError) as ctx:
            self.importer.start_import("sdb1")
        
        self.assertIn("preview_import", str(ctx.exception))
    
    def test_manifest_persistence(self):
        """Test saving and loading manifest from disk."""
        manifest = ImportManifest(
            import_id="test-id-123",
            source_device_id="sdb1",
            source_mount_point="/media/sdcard",
            import_timestamp="2026-10-31T00:00:00Z",
            project_id="sidewalk-chalk-3",
        )
        
        manifest.files.append(ImportFileRecord(
            original_path="/media/v1.mp4",
            relative_path="DCIM/v1.mp4",
            dest_path="/dest/v1.mp4",
            size_bytes=100,
            status="completed",
            verified=True,
        ))
        
        # Save
        self.importer._save_manifest(manifest)
        
        # Verify file exists
        manifest_path = self.nas_base / "test-id-123" / "import-manifest.json"
        self.assertTrue(manifest_path.exists())
        
        # Load
        loaded = SafeMediaImporter.load_manifest("test-id-123")
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.import_id, "test-id-123")
        self.assertEqual(loaded.project_id, "sidewalk-chalk-3")
        self.assertEqual(len(loaded.files), 1)
    
    def test_load_nonexistent_manifest(self):
        """Test loading manifest that doesn't exist."""
        loaded = SafeMediaImporter.load_manifest("nonexistent-id")
        self.assertIsNone(loaded)


class TestImportIntegration(unittest.TestCase):
    """Integration tests for import workflow."""
    
    def setUp(self):
        """Create temp directory for testing."""
        self.temp_dir = tempfile.mkdtemp()
        self.nas_base = Path(self.temp_dir) / "media" / "raw_media"
        self.nas_base.mkdir(parents=True, exist_ok=True)
        
        self.patcher = patch("safe_media_import.NAS_BASE", self.nas_base)
        self.mock_nas = self.patcher.start()
        self.mount_check_patcher = patch.object(
            SafeMediaImporter,
            "_verify_nas_mount",
            return_value=None,
        )
        self.mount_check_patcher.start()
    
    def tearDown(self):
        """Clean up."""
        self.mount_check_patcher.stop()
        self.patcher.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)
    
    def test_preview_import_function(self):
        """Test convenience preview function."""
        mock_device = create_mock_device()
        
        with patch("safe_media_import.RemovableMediaDiscovery") as mock_discovery_class:
            mock_discovery = MagicMock()
            mock_discovery.discover.return_value = [mock_device]
            mock_discovery_class.return_value = mock_discovery
            
            with patch("safe_media_import.SafeMediaImporter._calculate_sha256", return_value="abc123"):
                result = preview_import_operation("sdb1")
        
        self.assertIn("import_id", result)
        self.assertIn("files", result)
    
    def test_full_import_workflow(self):
        """Test complete import workflow: preview -> confirm -> execute."""
        # Create temporary source files
        source_dir = Path(self.temp_dir) / "source" / "DCIM"
        source_dir.mkdir(parents=True, exist_ok=True)
        
        source_files = []
        for i in range(2):
            source_file = source_dir / f"video_{i:03d}.mp4"
            source_file.write_bytes(b"test video data")
            source_files.append(source_file)
        
        # Create mock device pointing to source files
        mock_device = RemovableDevice(
            device_id="sdb1",
            device_name="sdb1",
            mount_point=str(source_dir.parent),
            volume_label="TEST",
            filesystem_type="exfat",
            total_video_files=2,
            total_video_bytes=30,
            video_files=[
                VideoFile(str(f), 15, ".mp4") for f in source_files
            ],
            discovery_time="2026-10-31T00:00:00Z",
        )
        
        # Preview
        importer = SafeMediaImporter()
        with patch("safe_media_import.RemovableMediaDiscovery") as mock_discovery_class:
            mock_discovery = MagicMock()
            mock_discovery.discover.return_value = [mock_device]
            mock_discovery_class.return_value = mock_discovery
            
            preview = importer.preview_import("sdb1", project_id="test-project")
        
        self.assertEqual(preview.total_files, 2)
        self.assertEqual(preview.project_id, "test-project")
        
        with patch("safe_media_import.RemovableMediaDiscovery") as mock_discovery_class:
            mock_discovery = MagicMock()
            mock_discovery.discover.return_value = [mock_device]
            mock_discovery_class.return_value = mock_discovery
            
            result = importer.start_import("sdb1")
        
        # Verify result
        self.assertEqual(result.files_completed, 2)
        self.assertEqual(result.files_failed, 0)
        
        # Verify manifest persisted
        manifest_path = self.nas_base / result.import_id / "import-manifest.json"
        self.assertTrue(manifest_path.exists())


if __name__ == "__main__":
    unittest.main()
