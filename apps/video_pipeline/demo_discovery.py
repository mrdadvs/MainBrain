#!/usr/bin/env python3
"""
Demo script showing removable media discovery with mocked data.

This demonstrates what the output looks like when devices are discovered.
It uses the mocked lsblk and /proc/mounts data from the test suite.
"""

import json
from unittest.mock import patch, MagicMock, mock_open
from removable_media_discovery import RemovableMediaDiscovery


# Mock data
MOCK_LSBLK_OUTPUT = {
    "blockdevices": [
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
    ]
}

MOCK_MOUNTS = """/dev/sdb1 /media/sdcard exfat rw,nosuid,nodev,relatime 0 0
"""


def demo_with_mocked_device():
    """Run discovery with mocked device data and show output."""
    
    # Mock os.walk to return sample video files
    mock_walk = [
        ("/media/sdcard", ["DCIM", "Videos"], []),
        ("/media/sdcard/DCIM", [], ["video_001.mp4", "video_002.mov", "IMG_001.jpg"]),
        ("/media/sdcard/Videos", [], ["recording_01.mkv", "recording_02.mp4"]),
    ]
    
    print("=" * 70)
    print("REMOVABLE MEDIA DISCOVERY - DEMO WITH MOCKED DEVICE")
    print("=" * 70)
    print()
    
    with patch("subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=json.dumps(MOCK_LSBLK_OUTPUT),
            stderr="",
        )
        with patch("builtins.open", mock_open(read_data=MOCK_MOUNTS)):
            with patch("os.path.isdir", return_value=True):
                with patch("os.walk", return_value=mock_walk):
                    with patch("os.path.getsize") as mock_size:
                        # Return realistic file sizes
                        mock_size.side_effect = [
                            100 * 1024 * 1024,   # video_001.mp4 (100 MB)
                            250 * 1024 * 1024,   # video_002.mov (250 MB)
                            500 * 1024 * 1024,   # recording_01.mkv (500 MB)
                            300 * 1024 * 1024,   # recording_02.mp4 (300 MB)
                        ]
                        
                        discovery = RemovableMediaDiscovery()
                        devices = discovery.discover()
    
    if not devices:
        print("ERROR: No devices discovered")
        return
    
    print(f"✓ Discovered {len(devices)} removable device(s)\n")
    
    for i, device in enumerate(devices, 1):
        print(f"[Device {i}]")
        print(f"  Device ID:      {device.device_id}")
        print(f"  Device Name:    {device.device_name}")
        print(f"  Mount Point:    {device.mount_point}")
        print(f"  Volume Label:   {device.volume_label}")
        print(f"  Filesystem:     {device.filesystem_type}")
        print(f"  Video Files:    {device.total_video_files}")
        print(f"  Total Size:     {device.total_video_bytes / (1024**3):.2f} GB ({device.total_video_bytes / (1024**2):.0f} MB)")
        print()
        
        print(f"  Video Files Found:")
        for vf in device.video_files:
            size_mb = vf.size_bytes / (1024**2)
            print(f"    • {vf.path} ({size_mb:.1f} MB, {vf.extension})")
        print()
    
    # Show JSON output
    print("-" * 70)
    print("JSON OUTPUT FORMAT")
    print("-" * 70)
    print()
    output_dict = discovery.to_dict()
    print(json.dumps(output_dict, indent=2))


if __name__ == "__main__":
    demo_with_mocked_device()
