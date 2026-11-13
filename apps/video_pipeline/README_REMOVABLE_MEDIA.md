# Removable Media Discovery Module

A lightweight, independent Python module that discovers mounted removable USB storage and SD cards, inventorying available video files without modifying or mounting devices.

## Overview

This module enables the MainBrain VideoDB to locate and catalog video files on external removable media (USB drives, SD cards, etc.). It integrates cleanly with the existing video pipeline while remaining completely independent.

**Key Characteristics:**
- ✅ Read-only discovery (no mounting, copying, or file modification)
- ✅ Uses Linux kernel information (`lsblk`, `/proc/mounts`)
- ✅ Restricted allowlist prevents system drive/NAS confusion
- ✅ Handles missing devices and permission errors gracefully
- ✅ Comprehensive unit tests with mocked data (no physical device needed)
- ✅ Small, single-purpose module (~300 lines)
- ✅ JSON output format for integration with other tools

## Files Created

```
/home/mdv/mainbrain/apps/video_pipeline/
├── removable_media_discovery.py      (Core module: ~300 lines)
├── test_removable_media_discovery.py (Unit tests: 16 tests, all mocked)
├── discover_devices.py               (CLI tool for discovery)
├── demo_discovery.py                 (Demo with mocked device)
└── README_REMOVABLE_MEDIA.md         (This file)
```

## Core Features

### 1. Device Discovery

Identifies removable block devices using:
- **`lsblk --json`** → Block device metadata (removable flag, label, fstype)
- **`/proc/mounts`** → Active mount points and filesystem types

### 2. Removable Media Validation

Only accepts mount points matching an allowlist:
```python
/media/          # Standard Linux removable media
/mnt/usb*        # USB mounts
/mnt/sd*         # SD card mounts
/run/media/      # GNOME automounter
```

Explicitly rejects:
- System directories (`/sys`, `/proc`, `/dev`, `/boot`, `/tmp`)
- NAS mounts (`/mnt/nas`, `/media/nas`)
- Internal storage (`/home`, `/opt`)

### 3. Video File Inventory

For each valid removable device:
- Recursively scans all directories (including `DCIM`, `Videos`, etc.)
- Catalogs video files: `.mp4`, `.mov`, `.mkv`, `.avi`, `.m4v`
- Records per-file size and extension
- Aggregates totals: file count, total bytes
- Captures device metadata: device name, mount point, volume label, filesystem type

### 4. Structured Output

Returns `RemovableDevice` dataclass with:
```python
@dataclass
class RemovableDevice:
    device_id: str                    # e.g., "sdb1"
    device_name: str                  # e.g., "sdb1"
    mount_point: str                  # e.g., "/media/sdcard"
    volume_label: Optional[str]       # e.g., "MYSDCARD"
    filesystem_type: Optional[str]    # e.g., "exfat"
    total_video_files: int
    total_video_bytes: int
    video_files: List[VideoFile]      # Full list of discovered videos
    discovery_time: str               # ISO format timestamp
```

## Usage

### 1. Python API

```python
from removable_media_discovery import discover_removable_media

# Discover all removable media with video files
devices = discover_removable_media()

for device in devices:
    print(f"Found {device.total_video_files} videos on {device.mount_point}")
    print(f"  Label: {device.volume_label}")
    print(f"  Size:  {device.total_video_bytes / (1024**3):.2f} GB")
    
    for video in device.video_files:
        print(f"    - {video.path} ({video.size_bytes / (1024**2):.1f} MB)")
```

### 2. CLI Tool

```bash
# Basic discovery (human-readable output)
python3 discover_devices.py

# Verbose output with file listings
python3 discover_devices.py --verbose

# JSON output (for integration)
python3 discover_devices.py --json
```

**Example Output:**
```
Found 1 removable device(s):

[Device 1] sdb1
  Device ID:     sdb1
  Mount Point:   /media/sdcard
  Label:         MYSDCARD
  Filesystem:    exfat
  Video Files:   4
  Total Size:    1.12 GB

  Video List:
    • /media/sdcard/DCIM/video_001.mp4 (100.0 MB)
    • /media/sdcard/DCIM/video_002.mov (250.0 MB)
    • /media/sdcard/Videos/recording_01.mkv (500.0 MB)
    • /media/sdcard/Videos/recording_02.mp4 (300.0 MB)
```

### 3. Demo with Mocked Device

```bash
# Shows what output looks like with a mocked removable device
python3 demo_discovery.py
```

## Testing

### Run All Tests

```bash
python3 -m unittest test_removable_media_discovery -v
```

**Test Results:**
```
Ran 16 tests in 0.005s
OK
```

### Test Coverage

| Test | Purpose |
|------|---------|
| `test_is_valid_removable_mount_allowlist` | Allowlist recognition |
| `test_is_valid_removable_mount_rejects_system` | System path rejection |
| `test_is_valid_removable_mount_rejects_nas` | NAS/internal storage rejection |
| `test_get_mount_info_parsing` | `/proc/mounts` parsing |
| `test_get_block_devices_parsing` | `lsblk --json` parsing |
| `test_get_block_devices_removable_filter` | Removable device filtering |
| `test_scan_device_missing_mount_point` | Missing mount point handling |
| `test_scan_device_no_videos` | Device with no videos |
| `test_scan_device_with_videos` | Successful video discovery |
| `test_discover_full_workflow` | End-to-end with mocked devices |
| `test_discover_no_devices` | No removable devices found |
| `test_discover_lsblk_command_failure` | lsblk error handling |
| `test_video_file_dataclass` | VideoFile object |
| `test_removable_device_to_dict` | RemovableDevice serialization |
| `test_to_dict_full_workflow` | Full JSON export |
| `test_discovery_function` | Convenience function |

All tests use mocked `lsblk` output and `/proc/mounts` data—**no physical device required**.

## Linux Permissions & Mounting Considerations

### Required Permissions

```bash
# User must be able to:
# 1. Read /proc/mounts (world-readable by default)
# 2. Execute lsblk (usually in PATH for all users)
# 3. Read mount points (group membership may be needed)

# Typical setup:
ls -la /proc/mounts          # -r--r--r-- 1 root root
which lsblk                   # /usr/bin/lsblk
ls -ld /media                 # drwxr-xr-x 3 root root
```

### Device Mounting

**This module does NOT:**
- Mount or unmount devices
- Create mount points
- Modify mount options

**Devices must be:**
- Physically connected
- Already mounted by the OS (via udev/systemd automount, or manually)
- Readable by the user running the discovery

### Typical Automounting Setup

Most modern Linux desktops auto-mount removable media:

```bash
# GNOME/Ubuntu automount locations:
/media/username/LABEL        # Nautilus/Files auto-mounts here

# Manual mount example:
sudo mount /dev/sdb1 /media/usb
python3 discover_devices.py  # Will find it

# Unmount when done (device still present for discovery):
sudo umount /media/usb
```

### Common Mount Paths Supported

| Mount Point | Typical Use | Support |
|-------------|------------|---------|
| `/media/` | Standard Linux | ✅ Yes |
| `/mnt/usb` | Manual USB mounts | ✅ Yes |
| `/mnt/sd` | Manual SD mounts | ✅ Yes |
| `/run/media/user/` | GNOME automount | ✅ Yes |
| `/mnt/nas` | NAS storage | ❌ Blocked |
| `/mnt/archive` | Internal drives | ❌ Blocked |

## Error Handling

The module gracefully handles:

| Error | Behavior |
|-------|----------|
| Missing `lsblk` command | Returns empty list, logs warning |
| Unreadable `/proc/mounts` | Returns empty list, logs warning |
| Missing mount point | Skips device, continues |
| Permission denied on directory | Skips directory, continues |
| File deleted during scan | Skips file, continues |
| No video files on device | Device not included in results |

## Example JSON Output

```json
{
  "discovery_time": "2026-10-31T02:03:19Z",
  "device_count": 1,
  "devices": [
    {
      "device_id": "sdb1",
      "device_name": "sdb1",
      "mount_point": "/media/sdcard",
      "volume_label": "MYSDCARD",
      "filesystem_type": "exfat",
      "total_video_files": 4,
      "total_video_bytes": 1205862400,
      "video_files": [
        {
          "path": "/media/sdcard/DCIM/video_001.mp4",
          "size_bytes": 104857600,
          "extension": ".mp4"
        }
      ],
      "discovery_time": "2026-10-31T02:03:19Z"
    }
  ]
}
```

## Integration Notes

### For Future MCP Server

The `discover_removable_media()` function can be wrapped as an MCP tool:

```python
# In future mcp_server.py
@mcp_tool()
def list_removable_devices():
    """List removable media with video files."""
    devices = discover_removable_media()
    return {
        "device_count": len(devices),
        "devices": [d.to_dict() for d in devices],
    }
```

### For Pipeline Integration

Pair with existing `characterize.py` for manual ingestion workflow:

```bash
# 1. Discover removable media
python3 discover_devices.py --json > /tmp/devices.json

# 2. User selects device and video file
# (future UI/MCP integration)

# 3. Ingest selected videos
characterize.py video /media/sdcard/DCIM/video_001.mp4
```

## Dependencies

- Python 3.7+
- Linux system with:
  - `lsblk` command (util-linux package)
  - `/proc/mounts` accessible

No additional Python packages required (uses only stdlib: `json`, `subprocess`, `os`, `pathlib`, `dataclasses`, `datetime`).

## What's NOT Included

Per requirements, this module does NOT:
- ❌ Copy, move, or delete files
- ❌ Mount or unmount devices
- ❌ Characterize or ingest videos
- ❌ Integrate with MCP
- ❌ Integrate with Buzz
- ❌ Modify the existing video pipeline

All of these are intentionally separate, to-be-implemented features.

## Next Steps

Once removable media discovery is verified:

1. **MCP Integration** → Wrap `discover_removable_media()` as MCP tools
2. **Ingestion Trigger** → Allow user to select discovered devices → trigger `characterize.py`
3. **Buzz Integration** → Notify user of new media discovery
4. **UI Enhancement** → Show discovered devices in Streamlit viewer or web UI

## Troubleshooting

### No devices found

```bash
# Check if device is mounted
mount | grep media

# If not mounted, mount it manually
sudo mkdir -p /media/usb
sudo mount /dev/sdb1 /media/usb

# Re-run discovery
python3 discover_devices.py
```

### "No removable media with video files found"

Device may be mounted but:
- Contains no video files (check with `ls`)
- Filesystem not in allowlist (check with `mount`)
- Device not marked as removable (check with `lsblk`)

### Permission denied errors

```bash
# Check mount point permissions
ls -ld /media/sdcard

# May need to add user to group:
sudo usermod -aG plugdev $USER
# Logout and login to apply

# Or use sudo:
sudo python3 discover_devices.py
```

## License & Ownership

Part of MainBrain VideoDB project. Independent module, separate from video pipeline.
