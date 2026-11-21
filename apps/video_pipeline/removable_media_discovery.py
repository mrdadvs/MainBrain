"""
Removable Media Discovery Module

Discovers mounted removable USB storage and SD cards without modifying or mounting them.
Returns structured information about available video files on each device.

This module is independent of the main video pipeline and serves as a discovery tool only.
"""

import json
import subprocess
import os
import sys
from pathlib import Path
from dataclasses import dataclass, asdict
from typing import List, Dict, Optional
from datetime import datetime

from media_types import SUPPORTED_EXTENSIONS, is_excluded_path

# System directories that should be excluded from removable device scanning
# Note: /run is intentionally excluded because /run/media/ is used for removable media
SYSTEM_MOUNT_PREFIXES = {
    "/sys",
    "/proc",
    "/dev",
    "/boot",
    "/var/run",
    "/tmp",
    "/snap",
    "/",  # root filesystem
}

# NAS and internal storage to exclude
EXCLUDED_MOUNT_POINTS = {
    "/mnt/nas",
    "/media/nas",
    "/mnt/storage",
    "/home",
    "/opt",
}

# Allowlist of mount point patterns for removable media
REMOVABLE_MOUNT_PATTERNS = {
    "/media/",      # Standard Linux removable media mount point
    "/mnt/usb",     # USB mounts
    "/mnt/sd",      # SD card mounts
    "/mnt/gopro",   # GoPro camera mounts
    "/run/media/",  # GNOME automounting
}

PSEUDO_FS_TYPES = {
    "proc", "sysfs", "tmpfs", "devtmpfs", "overlay", "squashfs", "cgroup",
    "cgroup2", "securityfs", "pstore", "mqueue", "tracefs", "debugfs",
}


@dataclass
class VideoFile:
    """Represents a single video file found on removable media."""
    path: str
    size_bytes: int
    extension: str


@dataclass
class RemovableDevice:
    """Structured information about a discovered removable device."""
    device_id: str  # Stable identifier (device name from lsblk)
    device_name: str  # e.g., "sdb1"
    mount_point: str  # e.g., "/media/usb"
    volume_label: Optional[str]  # From filesystem, if available
    filesystem_type: Optional[str]  # e.g., "vfat", "exfat", "ntfs"
    total_video_files: int
    total_video_bytes: int
    video_files: List[VideoFile]
    discovery_time: str  # ISO format timestamp
    
    def to_dict(self):
        """Convert to dictionary for JSON serialization."""
        return {
            "device_id": self.device_id,
            "device_name": self.device_name,
            "mount_point": self.mount_point,
            "volume_label": self.volume_label,
            "filesystem_type": self.filesystem_type,
            "total_video_files": self.total_video_files,
            "total_video_bytes": self.total_video_bytes,
            "video_files": [
                {"path": vf.path, "size_bytes": vf.size_bytes, "extension": vf.extension}
                for vf in self.video_files
            ],
            "discovery_time": self.discovery_time,
        }


class RemovableMediaDiscovery:
    """
    Discovers mounted removable devices and their video content.
    
    Does NOT:
    - Mount or unmount devices
    - Copy, modify, or delete files
    - Characterize videos
    - Treat system drives or NAS as removable media
    """

    def __init__(self):
        self.devices: List[RemovableDevice] = []
        roots_env = os.getenv("MB_REMOVABLE_MEDIA_ROOTS", "").strip()
        if roots_env:
            self.removable_mount_patterns = {
                root.strip() for root in roots_env.split(":") if root.strip()
            }
        else:
            self.removable_mount_patterns = set(REMOVABLE_MOUNT_PATTERNS)

    def discover(self) -> List[RemovableDevice]:
        """
        Discover all mounted removable devices with video content.
        
        Returns:
            List of RemovableDevice objects, or empty list if none found
        """
        self.devices = []
        
        # Get block device information and current mounts
        block_devices = self._get_block_devices() or []
        mount_info = self._get_mount_info()

        # Cross-reference removable devices with mount points
        if mount_info:
            for device in block_devices:
                if device.get("rm") is False:  # Skip non-removable devices
                    continue

                device_name = device.get("name", "")

                # Find mount points for this device
                for mount_point in mount_info.get(device_name, []):
                    if self._is_valid_removable_mount(mount_point):
                        removable_dev = self._scan_device(
                            device_name=device_name,
                            mount_point=mount_point,
                            fstype=mount_info.get(f"{device_name}_fstype", "unknown"),
                            label=device.get("label"),
                        )
                        if removable_dev:
                            self.devices.append(removable_dev)

        # Container fallback: discover directly from mounts when lsblk visibility is limited.
        self._discover_from_mount_entries(block_devices)
        
        return self.devices

    def _discover_from_mount_entries(self, block_devices: List[Dict]):
        known_mounts = {d.mount_point for d in self.devices}
        device_by_name = {d.get("name"): d for d in block_devices if d.get("name")}

        for entry in self._get_mount_entries():
            device = entry["device"]
            mount_point = entry["mount_point"]
            fstype = entry["fstype"]

            if mount_point in known_mounts:
                continue
            if fstype in PSEUDO_FS_TYPES:
                continue
            if not self._is_valid_removable_mount(mount_point):
                continue

            if device.startswith("/dev/"):
                device_name = device.replace("/dev/", "")
            else:
                device_name = Path(mount_point).name or mount_point

            meta = device_by_name.get(device_name) or {}
            if meta.get("rm") is False:
                continue

            removable_dev = self._scan_device(
                device_name=device_name,
                mount_point=mount_point,
                fstype=fstype,
                label=meta.get("label"),
            )
            if removable_dev:
                self.devices.append(removable_dev)
                known_mounts.add(mount_point)

    def _get_block_devices(self) -> Optional[List[Dict]]:
        """
        Get block device information using lsblk --json.
        
        Returns:
            List of device dicts with 'name' and 'rm' (removable) keys, or None on error
        """
        try:
            output = subprocess.run(
                ["lsblk", "--json", "--output", "NAME,RM,FSTYPE,LABEL,TYPE"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if output.returncode != 0:
                print(f"Warning: lsblk failed: {output.stderr}", file=sys.stderr)
                return None
            
            data = json.loads(output.stdout)
            devices = data.get("blockdevices", [])
            
            # Flatten nested device structure (lsblk shows partitions under devices)
            flat_devices = []
            for dev in devices:
                flat_devices.append(dev)
                # Also include partitions
                children = dev.get("children", [])
                for child in children:
                    flat_devices.append(child)
            
            return flat_devices
        except (subprocess.TimeoutExpired, json.JSONDecodeError, FileNotFoundError) as e:
            print(f"Warning: Failed to get block devices: {e}", file=sys.stderr)
            return None

    def _get_mount_info(self) -> Dict[str, List[str]]:
        """
        Parse /proc/mounts to build device -> mount_points mapping.
        
        Returns:
            Dict mapping device names to list of mount points
        """
        mount_map = {}
        fstype_map = {}
        
        try:
            with open("/proc/mounts", "r") as f:
                for line in f:
                    parts = line.strip().split()
                    if len(parts) < 3:
                        continue
                    
                    device = parts[0]
                    mount_point = parts[1]
                    fstype = parts[2]
                    
                    # Extract device name from full path (e.g., "sdb1" from "/dev/sdb1")
                    if device.startswith("/dev/"):
                        dev_name = device.replace("/dev/", "")
                        if dev_name not in mount_map:
                            mount_map[dev_name] = []
                        mount_map[dev_name].append(mount_point)
                        fstype_map[f"{dev_name}_fstype"] = fstype
        except (IOError, OSError) as e:
            print(f"Warning: Failed to read /proc/mounts: {e}", file=sys.stderr)
        
        # Merge fstype info
        mount_map.update(fstype_map)
        return mount_map

    def _get_mount_entries(self) -> List[Dict[str, str]]:
        entries: List[Dict[str, str]] = []
        try:
            with open("/proc/mounts", "r") as f:
                for line in f:
                    parts = line.strip().split()
                    if len(parts) < 3:
                        continue
                    entries.append(
                        {
                            "device": parts[0],
                            "mount_point": parts[1],
                            "fstype": parts[2],
                        }
                    )
        except (IOError, OSError) as e:
            print(f"Warning: Failed to read /proc/mounts: {e}", file=sys.stderr)
        return entries

    def _is_valid_removable_mount(self, mount_point: str) -> bool:
        """
        Check if mount point is a valid removable media location.
        
        Uses an allowlist of known removable mount patterns and excludes system paths.
        """
        # Reject system and NAS mount points
        for excluded in EXCLUDED_MOUNT_POINTS:
            if mount_point == excluded or mount_point.startswith(excluded + "/"):
                return False
        
        for system_prefix in SYSTEM_MOUNT_PREFIXES:
            if mount_point == system_prefix or mount_point.startswith(system_prefix + "/"):
                return False
        
        # Check allowlist
        for pattern in self.removable_mount_patterns:
            if mount_point.startswith(pattern):
                return True
        
        return False

    def _scan_device(
        self,
        device_name: str,
        mount_point: str,
        fstype: str,
        label: Optional[str],
    ) -> Optional[RemovableDevice]:
        """
        Scan a mounted removable device for video files.
        
        Returns:
            RemovableDevice object if videos found, None otherwise
        """
        try:
            if not os.path.isdir(mount_point):
                return None
            
            video_files: List[VideoFile] = []
            total_bytes = 0
            
            # Recursively search for video files, including DCIM and common camera folders
            for root, dirs, files in os.walk(mount_point):
                # Skip access-denied directories gracefully
                try:
                    for filename in files:
                        ext = os.path.splitext(filename)[1].lower()
                        if ext in SUPPORTED_EXTENSIONS:
                            full_path = os.path.join(root, filename)
                            if is_excluded_path(full_path):
                                continue
                            try:
                                size = os.path.getsize(full_path)
                                video_files.append(
                                    VideoFile(
                                        path=full_path,
                                        size_bytes=size,
                                        extension=ext,
                                    )
                                )
                                total_bytes += size
                            except (OSError, IOError):
                                # File might have been deleted or become inaccessible
                                continue
                except (PermissionError, OSError):
                    # Skip directories we can't read
                    continue
            
            # Only return device if video files found
            if video_files:
                return RemovableDevice(
                    device_id=device_name,
                    device_name=device_name,
                    mount_point=mount_point,
                    volume_label=label,
                    filesystem_type=fstype if fstype != "unknown" else None,
                    total_video_files=len(video_files),
                    total_video_bytes=total_bytes,
                    video_files=video_files,
                    discovery_time=datetime.utcnow().isoformat() + "Z",
                )
            
            return None
        except Exception as e:
            print(f"Warning: Error scanning {mount_point}: {e}", file=sys.stderr)
            return None

    def to_dict(self) -> Dict:
        """Convert discovered devices to dictionary for JSON export."""
        return {
            "discovery_time": datetime.utcnow().isoformat() + "Z",
            "device_count": len(self.devices),
            "devices": [dev.to_dict() for dev in self.devices],
        }


def discover_removable_media() -> List[RemovableDevice]:
    """
    Convenience function to discover removable media.
    
    Returns:
        List of RemovableDevice objects
    """
    discovery = RemovableMediaDiscovery()
    return discovery.discover()


if __name__ == "__main__":
    # Simple CLI test
    print("Discovering removable media devices...", file=sys.stderr)
    discovery = RemovableMediaDiscovery()
    devices = discovery.discover()
    
    if not devices:
        print("No removable media with video files found.")
        sys.exit(0)
    
    print(f"Found {len(devices)} removable device(s) with video files:\n")
    
    for i, device in enumerate(devices, 1):
        print(f"Device {i}: {device.device_name}")
        print(f"  Mount point: {device.mount_point}")
        print(f"  Label: {device.volume_label or '(none)'}")
        print(f"  Filesystem: {device.filesystem_type or 'unknown'}")
        print(f"  Video files: {device.total_video_files}")
        print(f"  Total size: {device.total_video_bytes / (1024**3):.2f} GB")
        
        if device.total_video_files <= 10:
            print(f"  Videos:")
            for vf in device.video_files:
                size_mb = vf.size_bytes / (1024**2)
                print(f"    - {os.path.basename(vf.path)} ({size_mb:.1f} MB)")
        else:
            print(f"  (showing first 10 of {device.total_video_files} videos)")
            for vf in device.video_files[:10]:
                size_mb = vf.size_bytes / (1024**2)
                print(f"    - {os.path.basename(vf.path)} ({size_mb:.1f} MB)")
        
        print()
