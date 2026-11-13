#!/usr/bin/env python3
"""
Test NAS mount verification for SafeMediaImporter.

Verifies that:
1. Import is rejected if NAS is not mounted
2. Import is rejected if NAS mount is on local filesystem
3. Import proceeds if NAS is properly mounted (network filesystem)
"""

import unittest
from unittest.mock import patch, MagicMock, mock_open
from pathlib import Path
from safe_media_import import SafeMediaImporter


class TestNASMountValidation(unittest.TestCase):
    """Test NAS mount verification."""
    
    def setUp(self):
        self.importer = SafeMediaImporter()
        self.nas_path = Path("/mnt/nas/media")
    
    def test_nas_properly_mounted_cifs(self):
        """Test that properly mounted CIFS (SMB) NAS passes validation."""
        mounts_content = (
            "//192.168.1.3/media /mnt/nas cifs "
            "username=user,credentials=/root/.nas-credentials,vers=3.0,uid=1000,gid=1000 0 0\n"
            "/dev/mapper/ubuntu--vg-ubuntu--lv / ext4 defaults 0 1\n"
        )
        
        with patch("builtins.open", mock_open(read_data=mounts_content)):
            with patch.object(Path, "resolve", return_value=Path("/mnt/nas/media/raw_media")):
                with patch.object(Path, "exists", return_value=True):
                    with patch.object(Path, "mkdir"):
                        # Should NOT raise
                        self.importer._verify_nas_mount(self.nas_path)
    
    def test_nas_properly_mounted_nfs(self):
        """Test that properly mounted NFS NAS passes validation."""
        mounts_content = (
            "192.168.1.3:/export/media /mnt/nas nfs "
            "rw,relatime,vers=4.1,rsize=1048576,wsize=1048576 0 0\n"
            "/dev/mapper/ubuntu--vg-ubuntu--lv / ext4 defaults 0 1\n"
        )
        
        with patch("builtins.open", mock_open(read_data=mounts_content)):
            with patch.object(Path, "resolve", return_value=Path("/mnt/nas/media/raw_media")):
                with patch.object(Path, "exists", return_value=True):
                    with patch.object(Path, "mkdir"):
                        # Should NOT raise
                        self.importer._verify_nas_mount(self.nas_path)
    
    def test_nas_not_mounted_local_fallback(self):
        """Test that local fallback mount is rejected."""
        mounts_content = (
            "/dev/mapper/ubuntu--vg-ubuntu--lv /mnt/nas ext4 defaults 0 1\n"
            "/dev/mapper/ubuntu--vg-ubuntu--lv / ext4 defaults 0 1\n"
        )
        
        with patch("builtins.open", mock_open(read_data=mounts_content)):
            with patch.object(Path, "resolve", return_value=Path("/mnt/nas/media/raw_media")):
                with patch.object(Path, "exists", return_value=True):
                    with patch.object(Path, "mkdir"):
                        # Should raise ValueError about local filesystem
                        with self.assertRaises(ValueError) as cm:
                            self.importer._verify_nas_mount(self.nas_path)
                        
                        self.assertIn("LOCAL filesystem", str(cm.exception))
                        self.assertIn("ext4", str(cm.exception))
                        self.assertIn("not NAS", str(cm.exception))
    
    def test_nas_local_device_source(self):
        """Test that mount with local device source is rejected."""
        mounts_content = (
            "/dev/sdb1 /mnt/nas ext4 defaults 0 1\n"
            "/dev/mapper/ubuntu--vg-ubuntu--lv / ext4 defaults 0 1\n"
        )
        
        with patch("builtins.open", mock_open(read_data=mounts_content)):
            with patch.object(Path, "resolve", return_value=Path("/mnt/nas/media/raw_media")):
                with patch.object(Path, "exists", return_value=True):
                    with patch.object(Path, "mkdir"):
                        # Should raise ValueError about local device or filesystem
                        with self.assertRaises(ValueError) as cm:
                            self.importer._verify_nas_mount(self.nas_path)
                        
                        # Check for rejection of local mount
                        error_msg = str(cm.exception)
                        self.assertTrue("LOCAL" in error_msg and ("device" in error_msg or "filesystem" in error_msg))
    
    def test_nas_unknown_filesystem_type(self):
        """Test that unknown filesystem types are rejected."""
        mounts_content = (
            "//192.168.1.3/media /mnt/nas unknown_fs "
            "credentials=/root/.nas-credentials 0 0\n"
        )
        
        with patch("builtins.open", mock_open(read_data=mounts_content)):
            with patch.object(Path, "resolve", return_value=Path("/mnt/nas/media/raw_media")):
                with patch.object(Path, "exists", return_value=True):
                    with patch.object(Path, "mkdir"):
                        # Should raise ValueError about unexpected filesystem
                        with self.assertRaises(ValueError) as cm:
                            self.importer._verify_nas_mount(self.nas_path)
                        
                        self.assertIn("unexpected filesystem type", str(cm.exception))
    
    def test_nas_ntfs_local_mount(self):
        """Test that NTFS (local USB/external drive) is rejected."""
        mounts_content = (
            "/dev/sdd1 /mnt/nas ntfs rw,relatime 0 0\n"
        )
        
        with patch("builtins.open", mock_open(read_data=mounts_content)):
            with patch.object(Path, "resolve", return_value=Path("/mnt/nas/media/raw_media")):
                with patch.object(Path, "exists", return_value=True):
                    with patch.object(Path, "mkdir"):
                        # Should raise ValueError about local filesystem
                        with self.assertRaises(ValueError) as cm:
                            self.importer._verify_nas_mount(self.nas_path)
                        
                        self.assertIn("LOCAL filesystem", str(cm.exception))
                        self.assertIn("ntfs", str(cm.exception))
    
    def test_nas_vfat_local_mount(self):
        """Test that VFAT (USB flash drive) is rejected."""
        mounts_content = (
            "/dev/sdc1 /mnt/nas vfat rw,relatime 0 0\n"
        )
        
        with patch("builtins.open", mock_open(read_data=mounts_content)):
            with patch.object(Path, "resolve", return_value=Path("/mnt/nas/media/raw_media")):
                with patch.object(Path, "exists", return_value=True):
                    with patch.object(Path, "mkdir"):
                        # Should raise ValueError about local filesystem
                        with self.assertRaises(ValueError) as cm:
                            self.importer._verify_nas_mount(self.nas_path)
                        
                        self.assertIn("LOCAL filesystem", str(cm.exception))
                        self.assertIn("vfat", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
