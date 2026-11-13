#!/usr/bin/env python3
"""
CLI tool for testing and demonstrating removable media discovery.

Usage:
    python discover_devices.py                    # List discovered devices
    python discover_devices.py --json             # Output as JSON
    python discover_devices.py --help             # Show this help
"""

import argparse
import json
import sys
from removable_media_discovery import RemovableMediaDiscovery


def main():
    parser = argparse.ArgumentParser(
        description="Discover removable media devices and their video content"
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output results as JSON",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Show detailed file listings",
    )
    
    args = parser.parse_args()
    
    discovery = RemovableMediaDiscovery()
    devices = discovery.discover()
    
    if args.json:
        output = discovery.to_dict()
        print(json.dumps(output, indent=2))
        return 0
    
    if not devices:
        print("No removable media with video files found.")
        return 0
    
    print(f"Found {len(devices)} removable device(s):\n")
    
    for i, device in enumerate(devices, 1):
        print(f"[Device {i}] {device.device_name}")
        print(f"  Device ID:     {device.device_id}")
        print(f"  Mount Point:   {device.mount_point}")
        print(f"  Label:         {device.volume_label or '(no label)'}")
        print(f"  Filesystem:    {device.filesystem_type or 'unknown'}")
        print(f"  Video Files:   {device.total_video_files}")
        print(f"  Total Size:    {device.total_video_bytes / (1024**3):.2f} GB")
        
        if args.verbose and device.total_video_files <= 20:
            print(f"  Video List:")
            for vf in device.video_files:
                size_mb = vf.size_bytes / (1024**2)
                print(f"    • {vf.path} ({size_mb:.1f} MB)")
        elif args.verbose:
            print(f"  Video List (first 20 of {device.total_video_files}):")
            for vf in device.video_files[:20]:
                size_mb = vf.size_bytes / (1024**2)
                print(f"    • {vf.path} ({size_mb:.1f} MB)")
        
        print()
    
    return 0


if __name__ == "__main__":
    sys.exit(main())
