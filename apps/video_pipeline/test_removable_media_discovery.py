"""
Unit tests for removable media discovery module.

Tests use mocked lsblk and /proc/mounts data so no physical device is required.
"""

import unittest
from unittest.mock import patch, mock_open, MagicMock
import json
import sys
from io import StringIO

from removable_media_discovery import (
    RemovableMediaDiscovery,
    RemovableDevice,
    VideoFile,
    discover_removable_media,
)


# Mock data for lsblk --json output
MOCK_LSBLK_OUTPUT = {
    "blockdevices": [
        {
            "name": "sda",
            "rm": False,
            "fstype": "ext4",
            "label": "ubuntu-root",
            "type": "disk",
            "children": [
                {
                    "name": "sda1",
                    "rm": False,
                    "fstype": "ext4",
                    "label": "ubuntu-root",
                    "type": "part",
                }
            ],
        },
        {
            "name": "sdb",
            "rm": True,
            "fstype": None,
            "label": None,
            "type": "disk",
            "children": [
                {
                    "name": "sdb1",
                    "rm": True,
                    "fstype": "exfat",
                    "label": "MYSDCARD",
                    "type": "part",
                }
            ],
        },
        {
            "name": "sdc",
            "rm": True,
            "fstype": None,
            "label": None,
            "type": "disk",
            "children": [
                {
                    "name": "sdc1",
                    "rm": True,
                    "fstype": "vfat",
                    "label": "USBSTICK",
                    "type": "part",
                }
            ],
        },
    ]
}

# Mock data for /proc/mounts
MOCK_MOUNTS = """sysfs /sys sysfs rw,nosuid,nodev,noexec,relatime 0 0
proc /proc proc rw,nosuid,nodev,noexec,relatime 0 0
udev /dev devtmpfs rw,nosuid,relatime 0 0
/dev/mapper/ubuntu--vg-ubuntu--lv / ext4 rw,relatime 0 0
/dev/sda1 /boot ext4 rw,relatime 0 0
/dev/sdb1 /media/sdcard exfat rw,nosuid,nodev,relatime 0 0
/dev/sdc1 /run/media/user/usb vfat rw,nosuid,nodev,relatime 0 0
"""


class TestRemovableMediaDiscovery(unittest.TestCase):
    """Unit tests for RemovableMediaDiscovery class."""

    def setUp(self):
        """Create fresh discovery instance for each test."""
        self.discovery = RemovableMediaDiscovery()

    def test_is_valid_removable_mount_allowlist(self):
        """Test that allowlisted mount points are recognized."""
        self.assertTrue(self.discovery._is_valid_removable_mount("/media/usb"))
        self.assertTrue(self.discovery._is_valid_removable_mount("/media/sdcard"))
        self.assertTrue(self.discovery._is_valid_removable_mount("/mnt/usb"))
        self.assertTrue(self.discovery._is_valid_removable_mount("/mnt/sd/card"))
        self.assertTrue(self.discovery._is_valid_removable_mount("/run/media/user/usb"))

    def test_is_valid_removable_mount_rejects_system(self):
        """Test that system paths are rejected."""
        self.assertFalse(self.discovery._is_valid_removable_mount("/"))
        self.assertFalse(self.discovery._is_valid_removable_mount("/sys"))
        self.assertFalse(self.discovery._is_valid_removable_mount("/proc"))
        self.assertFalse(self.discovery._is_valid_removable_mount("/dev"))
        self.assertFalse(self.discovery._is_valid_removable_mount("/boot"))
        self.assertFalse(self.discovery._is_valid_removable_mount("/tmp"))

    def test_is_valid_removable_mount_rejects_nas(self):
        """Test that NAS and internal storage are rejected."""
        self.assertFalse(self.discovery._is_valid_removable_mount("/mnt/nas"))
        self.assertFalse(self.discovery._is_valid_removable_mount("/mnt/nas/archive"))
        self.assertFalse(self.discovery._is_valid_removable_mount("/media/nas"))
        self.assertFalse(self.discovery._is_valid_removable_mount("/home"))
        self.assertFalse(self.discovery._is_valid_removable_mount("/opt"))

    def test_get_mount_info_parsing(self):
        """Test parsing of /proc/mounts data."""
        with patch("builtins.open", mock_open(read_data=MOCK_MOUNTS)):
            mount_info = self.discovery._get_mount_info()

        self.assertIn("sdb1", mount_info)
        self.assertEqual(mount_info["sdb1"], ["/media/sdcard"])
        self.assertIn("sdc1", mount_info)
        self.assertEqual(mount_info["sdc1"], ["/run/media/user/usb"])
        self.assertIn("sdb1_fstype", mount_info)
        self.assertEqual(mount_info["sdb1_fstype"], "exfat")

    def test_get_block_devices_parsing(self):
        """Test parsing of lsblk JSON output."""
        with patch(
            "subprocess.run"
        ) as mock_run:
            mock_run.return_value = MagicMock(
                returncode=0,
                stdout=json.dumps(MOCK_LSBLK_OUTPUT),
                stderr="",
            )
            devices = self.discovery._get_block_devices()

        self.assertIsNotNone(devices)
        # Should flatten children devices
        self.assertTrue(any(d.get("name") == "sdb1" for d in devices))
        self.assertTrue(any(d.get("name") == "sdc1" for d in devices))

    def test_get_block_devices_removable_filter(self):
        """Test that only removable devices are returned."""
        with patch(
            "subprocess.run"
        ) as mock_run:
            mock_run.return_value = MagicMock(
                returncode=0,
                stdout=json.dumps(MOCK_LSBLK_OUTPUT),
                stderr="",
            )
            devices = self.discovery._get_block_devices()

        # sda should have rm=False, sdb and sdc should have rm=True
        removable = [d for d in devices if d.get("rm")]
        self.assertTrue(any(d.get("name") in ["sdb", "sdb1"] for d in removable))
        self.assertTrue(any(d.get("name") in ["sdc", "sdc1"] for d in removable))

    def test_scan_device_missing_mount_point(self):
        """Test handling of missing/inaccessible mount points."""
        result = self.discovery._scan_device(
            device_name="sdb1",
            mount_point="/nonexistent/mount",
            fstype="exfat",
            label="NONEXISTENT",
        )
        self.assertIsNone(result)

    def test_scan_device_no_videos(self):
        """Test handling of device with no video files."""
        mock_walk = [
            ("/media/empty", [], ["readme.txt", "document.pdf"]),
        ]
        with patch("os.path.isdir", return_value=True):
            with patch("os.walk", return_value=mock_walk):
                with patch("os.path.getsize", return_value=1024):
                    result = self.discovery._scan_device(
                        device_name="sdb1",
                        mount_point="/media/empty",
                        fstype="vfat",
                        label="EMPTY",
                    )

        self.assertIsNone(result)

    def test_scan_device_with_videos(self):
        """Test successful scanning of device with video and still image files."""
        mock_walk = [
            ("/media/camera", ["DCIM"], []),
            ("/media/camera/DCIM", [], ["video1.mp4", "video2.mov", "photo.jpg"]),
        ]

        with patch("os.path.isdir", return_value=True):
            with patch("os.walk", return_value=mock_walk):
                with patch("os.path.getsize") as mock_size:
                    # Return different sizes for each file
                    mock_size.side_effect = [1024 * 1024 * 100, 1024 * 1024 * 150, 1024 * 1024 * 5]
                    result = self.discovery._scan_device(
                        device_name="sdb1",
                        mount_point="/media/camera",
                        fstype="exfat",
                        label="CAMERA",
                    )

        self.assertIsNotNone(result)
        self.assertEqual(result.device_name, "sdb1")
        self.assertEqual(result.mount_point, "/media/camera")
        self.assertEqual(result.volume_label, "CAMERA")
        self.assertEqual(result.filesystem_type, "exfat")
        self.assertEqual(result.total_video_files, 3)
        self.assertEqual(result.total_video_bytes, 1024 * 1024 * 255)
        self.assertEqual(len(result.video_files), 3)

    def test_video_file_dataclass(self):
        """Test VideoFile dataclass."""
        vf = VideoFile(path="/media/camera/video.mp4", size_bytes=1024, extension=".mp4")
        self.assertEqual(vf.path, "/media/camera/video.mp4")
        self.assertEqual(vf.size_bytes, 1024)
        self.assertEqual(vf.extension, ".mp4")

    def test_removable_device_to_dict(self):
        """Test RemovableDevice serialization to dict."""
        device = RemovableDevice(
            device_id="sdb1",
            device_name="sdb1",
            mount_point="/media/sdcard",
            volume_label="MYCARD",
            filesystem_type="exfat",
            total_video_files=2,
            total_video_bytes=250 * 1024 * 1024,
            video_files=[
                VideoFile("/media/sdcard/video1.mp4", 100 * 1024 * 1024, ".mp4"),
                VideoFile("/media/sdcard/video2.mov", 150 * 1024 * 1024, ".mov"),
            ],
            discovery_time="2026-10-31T12:00:00Z",
        )

        result = device.to_dict()
        self.assertEqual(result["device_id"], "sdb1")
        self.assertEqual(result["device_name"], "sdb1")
        self.assertEqual(result["total_video_files"], 2)
        self.assertEqual(result["total_video_bytes"], 250 * 1024 * 1024)
        self.assertEqual(len(result["video_files"]), 2)

    def test_discover_full_workflow(self):
        """Test full discovery workflow with mocked lsblk and mounts."""
        mock_walk_sdcard = [
            ("/media/sdcard", ["DCIM"], []),
            ("/media/sdcard/DCIM", [], ["dsc001.mp4", "dsc002.mov"]),
        ]

        mock_walk_usb = [
            ("/run/media/user/usb", ["Videos"], []),
            ("/run/media/user/usb/Videos", [], ["recording.mkv"]),
        ]

        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(
                returncode=0,
                stdout=json.dumps(MOCK_LSBLK_OUTPUT),
                stderr="",
            )
            with patch("builtins.open", mock_open(read_data=MOCK_MOUNTS)):
                with patch("os.path.isdir", return_value=True):
                    # Mock os.walk to return different data for different mount points
                    def walk_side_effect(path):
                        if path == "/media/sdcard":
                            return mock_walk_sdcard
                        elif path == "/run/media/user/usb":
                            return mock_walk_usb
                        else:
                            return []

                    with patch("os.walk", side_effect=walk_side_effect):
                        with patch("os.path.getsize") as mock_size:
                            mock_size.side_effect = [
                                100 * 1024 * 1024,  # dsc001.mp4
                                150 * 1024 * 1024,  # dsc002.mov
                                200 * 1024 * 1024,  # recording.mkv
                            ]
                            devices = self.discovery.discover()

        self.assertEqual(len(devices), 2)
        
        # Check SD card device
        sdcard = next((d for d in devices if d.mount_point == "/media/sdcard"), None)
        self.assertIsNotNone(sdcard)
        self.assertEqual(sdcard.device_name, "sdb1")
        self.assertEqual(sdcard.volume_label, "MYSDCARD")
        self.assertEqual(sdcard.total_video_files, 2)
        
        # Check USB device
        usb = next((d for d in devices if d.mount_point == "/run/media/user/usb"), None)
        self.assertIsNotNone(usb)
        self.assertEqual(usb.device_name, "sdc1")
        self.assertEqual(usb.volume_label, "USBSTICK")
        self.assertEqual(usb.total_video_files, 1)

    def test_discover_no_devices(self):
        """Test discovery when no removable devices are present."""
        empty_lsblk = {"blockdevices": []}
        empty_mounts = ""

        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(
                returncode=0,
                stdout=json.dumps(empty_lsblk),
                stderr="",
            )
            with patch("builtins.open", mock_open(read_data=empty_mounts)):
                devices = self.discovery.discover()

        self.assertEqual(len(devices), 0)

    def test_discover_lsblk_command_failure(self):
        """Test handling of lsblk command failure."""
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(
                returncode=1,
                stdout="",
                stderr="lsblk failed",
            )
            with patch.object(self.discovery, "_get_mount_entries", return_value=[]):
                devices = self.discovery.discover()

        self.assertEqual(len(devices), 0)

    def test_discovery_function(self):
        """Test convenience discovery function."""
        empty_lsblk = {"blockdevices": []}

        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(
                returncode=0,
                stdout=json.dumps(empty_lsblk),
                stderr="",
            )
            with patch("builtins.open", mock_open(read_data="")):
                result = discover_removable_media()

        self.assertIsInstance(result, list)


class TestIntegration(unittest.TestCase):
    """Integration tests."""

    def test_to_dict_full_workflow(self):
        """Test conversion of discovery results to dict."""
        device = RemovableDevice(
            device_id="sdb1",
            device_name="sdb1",
            mount_point="/media/sdcard",
            volume_label="MYCARD",
            filesystem_type="exfat",
            total_video_files=1,
            total_video_bytes=100 * 1024 * 1024,
            video_files=[
                VideoFile("/media/sdcard/video.mp4", 100 * 1024 * 1024, ".mp4"),
            ],
            discovery_time="2026-10-31T12:00:00Z",
        )

        discovery = RemovableMediaDiscovery()
        discovery.devices = [device]
        
        result_dict = discovery.to_dict()
        
        self.assertIn("discovery_time", result_dict)
        self.assertIn("device_count", result_dict)
        self.assertIn("devices", result_dict)
        self.assertEqual(result_dict["device_count"], 1)
        self.assertEqual(len(result_dict["devices"]), 1)


if __name__ == "__main__":
    unittest.main()
