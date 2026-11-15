"""
Safe, verified media import for MainBrain VideoDB.

Copies original video footage from removable media to NAS with:
- Duplicate detection (SHA256)
- Safe copying (temp files, atomic rename)
- Manifest persistence (JSON)
- Source validation (from removable_media_discovery)
- Checksum verification
- Retry/resume capability

Project association is optional and handled separately.
"""

import json
import os
import shutil
import hashlib
import uuid
from pathlib import Path
from dataclasses import dataclass, asdict, field
from typing import List, Dict, Optional
from datetime import datetime
import sys

from removable_media_discovery import (
    RemovableMediaDiscovery,
    RemovableDevice,
)


# NAS base path for imported originals
NAS_BASE = Path("/mnt/nas/media/raw_media")

# Supported video extensions (must match removable_media_discovery.VIDEO_EXTS)
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".m4v"}

# Manifest filename
MANIFEST_FILENAME = "import-manifest.json"

# Temporary file suffix during copying
TEMP_SUFFIX = ".tmp"


@dataclass
class ImportFileRecord:
    """Record of a single file in an import operation."""
    original_path: str  # Full path on source device
    relative_path: str  # Path relative to mount point (preserves camera structure)
    dest_path: str  # Full path on NAS
    size_bytes: int
    source_filename: Optional[str] = None
    source_mtime_epoch: Optional[float] = None
    source_mtime_iso: Optional[str] = None
    candidate_reason: str = "new"
    sha256: Optional[str] = None  # Source hash (compatibility field)
    sha256_source: Optional[str] = None  # Calculated after copy
    sha256_dest: Optional[str] = None  # Calculated on dest
    verified: bool = False  # SHA256 match verified or metadata-verified duplicate
    status: str = "pending"  # pending, copying, completed, skipped, failed
    error: Optional[str] = None


@dataclass
class DuplicateRecord:
    """Record of a skipped duplicate file."""
    original_path: str  # Path on source device
    sha256: str  # File hash
    existing_location: str  # Where we found the exact duplicate
    reason: str  # exact_duplicate, filename_collision, etc.


@dataclass
class ImportManifest:
    """Complete import operation manifest."""
    import_id: str
    source_device_id: str  # From removable-media discovery
    source_mount_point: str
    import_timestamp: str  # ISO format
    source_total_files: int = 0
    source_total_bytes: int = 0
    project_id: Optional[str] = None  # Optional project association
    files: List[ImportFileRecord] = field(default_factory=list)
    duplicates: List[DuplicateRecord] = field(default_factory=list)
    
    @property
    def total_files(self) -> int:
        return len(self.files)
    
    @property
    def total_bytes(self) -> int:
        return sum(f.size_bytes for f in self.files)
    
    @property
    def files_completed(self) -> int:
        return sum(1 for f in self.files if f.status == "completed")
    
    @property
    def files_failed(self) -> int:
        return sum(1 for f in self.files if f.status == "failed")
    
    @property
    def files_pending(self) -> int:
        return sum(1 for f in self.files if f.status == "pending")
    
    @property
    def duplicates_skipped(self) -> int:
        return len(self.duplicates)

    @property
    def metadata_duplicates_skipped(self) -> int:
        return sum(1 for d in self.duplicates if d.reason == "metadata_match")

    @property
    def candidate_new(self) -> int:
        return sum(1 for f in self.files if f.candidate_reason == "new")

    @property
    def candidate_ambiguous(self) -> int:
        return sum(1 for f in self.files if f.candidate_reason == "ambiguous")
    
    def to_dict(self) -> Dict:
        """Serialize to dictionary for JSON storage."""
        return {
            "import_id": self.import_id,
            "source_device_id": self.source_device_id,
            "source_mount_point": self.source_mount_point,
            "import_timestamp": self.import_timestamp,
            "source_total_files": self.source_total_files,
            "source_total_bytes": self.source_total_bytes,
            "project_id": self.project_id,
            "files": [asdict(f) for f in self.files],
            "duplicates": [asdict(d) for d in self.duplicates],
            "summary": {
                "source_total_files": self.source_total_files,
                "source_total_bytes": self.source_total_bytes,
                "total_files": self.total_files,
                "total_bytes": self.total_bytes,
                "files_completed": self.files_completed,
                "files_failed": self.files_failed,
                "files_pending": self.files_pending,
                "duplicates_skipped": self.duplicates_skipped,
                "metadata_duplicates_skipped": self.metadata_duplicates_skipped,
                "candidate_new": self.candidate_new,
                "candidate_ambiguous": self.candidate_ambiguous,
            }
        }
    
    @staticmethod
    def from_dict(data: Dict) -> "ImportManifest":
        """Deserialize from dictionary (JSON)."""
        return ImportManifest(
            import_id=data["import_id"],
            source_device_id=data["source_device_id"],
            source_mount_point=data["source_mount_point"],
            import_timestamp=data["import_timestamp"],
            source_total_files=data.get("source_total_files", 0),
            source_total_bytes=data.get("source_total_bytes", 0),
            project_id=data.get("project_id"),
            files=[ImportFileRecord(**f) for f in data.get("files", [])],
            duplicates=[DuplicateRecord(**d) for d in data.get("duplicates", [])],
        )


class SafeMediaImporter:
    """
    Safe importer for removable media to NAS.
    
    Workflow:
    1. preview_import(source_id) - returns ImportManifest with proposed operation
    2. start_import(source_id) - performs actual copy
    """
    
    def __init__(self):
        self.preview_manifest: Optional[ImportManifest] = None
    
    def preview_import(
        self,
        source_id: str,
        project_id: Optional[str] = None,
        check_duplicates: bool = False,
        selected_relative_paths: Optional[List[str]] = None,
    ) -> ImportManifest:
        """
        Preview an import operation without copying anything.
        
        Returns:
            ImportManifest describing what would be imported
        
        Raises:
            ValueError: If source device not found or invalid, or NAS not properly mounted
        """
        # CRITICAL: Verify NAS is properly mounted before proceeding
        # This prevents imports to local fallback storage when NAS is offline
        self._verify_nas_mount(NAS_BASE.parent)
        
        # Discover removable media
        discovery = RemovableMediaDiscovery()
        devices = discovery.discover()
        
        # Find matching device
        device = next((d for d in devices if d.device_id == source_id), None)
        if not device:
            raise ValueError(f"Source device '{source_id}' not found or has no video files")
        
        # Create import manifest
        import_id = str(uuid.uuid4())
        manifest = ImportManifest(
            import_id=import_id,
            source_device_id=device.device_id,
            source_mount_point=device.mount_point,
            import_timestamp=datetime.utcnow().isoformat() + "Z",
            source_total_files=device.total_video_files,
            source_total_bytes=device.total_video_bytes,
            project_id=project_id,
        )
        metadata_index, weak_metadata_index = self._build_existing_metadata_index(exclude_import_id=import_id)
        selected_set = None
        if selected_relative_paths:
            selected_set = {self._normalize_rel_path(p) for p in selected_relative_paths}
            if not selected_set:
                raise ValueError("selected_relative_paths is empty after normalization")
        
        # Prepare destination directory
        dest_dir = NAS_BASE / import_id
        
        # Process each video file
        available_relative_paths: set[str] = set()
        for video_file in device.video_files:
            # Calculate relative path (preserve camera directory structure)
            try:
                rel_path = Path(video_file.path).relative_to(device.mount_point)
            except ValueError:
                # Should not happen, but handle gracefully
                rel_path = Path(video_file.path).name
            normalized_rel = self._normalize_rel_path(str(rel_path))
            available_relative_paths.add(normalized_rel)
            if selected_set is not None and normalized_rel not in selected_set:
                continue

            source_mtime_epoch = self._safe_get_mtime_epoch(Path(video_file.path))
            source_mtime_iso = (
                datetime.utcfromtimestamp(source_mtime_epoch).isoformat() + "Z"
                if source_mtime_epoch is not None
                else None
            )
            
            dest_path = dest_dir / rel_path
            metadata_key = self._metadata_key(
                str(rel_path),
                video_file.size_bytes,
                source_mtime_epoch,
            )
            weak_key = self._weak_metadata_key(str(rel_path), video_file.size_bytes)
            exact_metadata_match = metadata_index.get(metadata_key)
            weak_matches = weak_metadata_index.get(weak_key, [])
            candidate_reason = "new"
            if exact_metadata_match:
                candidate_reason = "metadata_match"
            elif weak_matches:
                legacy_metadata_match = False
                if source_mtime_epoch is not None:
                    for match in weak_matches:
                        imported_at_epoch = match.get("import_timestamp_epoch")
                        if imported_at_epoch is None:
                            continue
                        if source_mtime_epoch <= float(imported_at_epoch) + 2.0:
                            legacy_metadata_match = True
                            exact_metadata_match = match.get("dest_path")
                            break
                if legacy_metadata_match:
                    candidate_reason = "metadata_match"
                else:
                    candidate_reason = "ambiguous"
            
            record = ImportFileRecord(
                original_path=video_file.path,
                relative_path=str(rel_path),
                dest_path=str(dest_path),
                size_bytes=video_file.size_bytes,
                source_filename=Path(video_file.path).name,
                source_mtime_epoch=source_mtime_epoch,
                source_mtime_iso=source_mtime_iso,
                candidate_reason=candidate_reason,
            )

            if candidate_reason == "metadata_match":
                manifest.duplicates.append(
                    DuplicateRecord(
                        original_path=video_file.path,
                        sha256="",
                        existing_location=exact_metadata_match,
                        reason="metadata_match",
                    )
                )
                continue

            if check_duplicates:
                dup = self._check_duplicate(video_file.path, video_file.size_bytes)
                if dup:
                    manifest.duplicates.append(dup)
                    continue

            manifest.files.append(record)

        if selected_set is not None:
            missing = sorted(selected_set - available_relative_paths)
            if missing:
                raise ValueError(
                    f"Selected files are not on source device: {missing[:10]}"
                )
        
        # Check available space on NAS
        available_space = self._get_available_space(dest_dir)
        needed_space = manifest.total_bytes
        
        if needed_space > available_space:
            raise ValueError(
                f"Insufficient space on NAS: need {needed_space / (1024**3):.2f} GB, "
                f"have {available_space / (1024**3):.2f} GB available"
            )
        
        self.preview_manifest = manifest
        return manifest
    
    def start_import(self, source_id: str) -> ImportManifest:
        """
        Execute the import operation.
        
        Must be called after preview_import().
        
        Returns:
            Completed ImportManifest with copy status
        
        Raises:
            ValueError: If source invalid or manifest missing
        """
        if not self.preview_manifest:
            raise ValueError("Call preview_import() first to get confirmation token")
        
        if self.preview_manifest.source_device_id != source_id:
            raise ValueError(f"Source ID mismatch: expected {self.preview_manifest.source_device_id}")
        
        manifest = self.preview_manifest
        
        # CRITICAL: Re-verify NAS is properly mounted immediately before copying
        # This is a second validation to ensure NAS didn't go offline between preview and execute
        self._verify_nas_mount(NAS_BASE.parent)
        
        # Revalidate source device exists and manifest is still valid
        discovery = RemovableMediaDiscovery()
        devices = discovery.discover()
        device = next((d for d in devices if d.device_id == source_id), None)
        if not device:
            raise ValueError(f"Source device '{source_id}' is no longer available")
        
        # Perform actual copy
        dest_dir = NAS_BASE / manifest.import_id
        dest_dir.mkdir(parents=True, exist_ok=True)
        
        try:
            for record in manifest.files:
                self._copy_file_safe(record, device.mount_point)
                self._save_manifest(manifest)
            
            # Persist manifest
            self._save_manifest(manifest)
            
            return manifest
        except Exception:
            # Persist partial state including failures
            self._save_manifest(manifest)
            raise
    
    def _copy_file_safe(
        self,
        record: ImportFileRecord,
        mount_point: str,
        source_sha256: Optional[str] = None,
    ):
        """
        Safely copy a single file with verification.
        
        Process:
        1. Copy to temporary file
        2. Calculate SHA256 of both
        3. Verify match
        4. Atomically rename to final name
        """
        source = Path(record.original_path)
        dest = Path(record.dest_path)
        dest_temp = Path(str(dest) + TEMP_SUFFIX)
        
        try:
            record.status = "copying"
            
            # Ensure destination directory exists
            dest.parent.mkdir(parents=True, exist_ok=True)
            
            # Copy to temporary file
            shutil.copy2(source, dest_temp)
            
            # Calculate SHA256 checksums
            if source_sha256 is None:
                source_sha256 = self._calculate_sha256(source)
            dest_sha256 = self._calculate_sha256(dest_temp)
            
            record.sha256_source = source_sha256
            record.sha256_dest = dest_sha256
            record.sha256 = source_sha256
            
            # Verify checksums match
            if source_sha256 != dest_sha256:
                record.status = "failed"
                record.error = f"Checksum mismatch: {source_sha256} != {dest_sha256}"
                dest_temp.unlink()
                return
            
            # Atomic rename
            dest_temp.rename(dest)
            
            record.verified = True
            record.status = "completed"
        
        except Exception as e:
            record.status = "failed"
            record.error = str(e)
            # Clean up temp file
            if dest_temp.exists():
                try:
                    dest_temp.unlink()
                except Exception:
                    pass

    def _build_existing_hash_index(self, exclude_import_id: Optional[str] = None) -> dict[str, str]:
        """
        Build a hash index of already imported files.

        Returns:
            Mapping of sha256 -> existing destination path
        """
        hash_index: dict[str, str] = {}
        if not NAS_BASE.exists():
            return hash_index

        for import_dir in NAS_BASE.iterdir():
            if not import_dir.is_dir():
                continue
            if exclude_import_id and import_dir.name == exclude_import_id:
                continue

            manifest_path = import_dir / MANIFEST_FILENAME
            if not manifest_path.exists():
                continue

            try:
                with open(manifest_path) as f:
                    manifest_data = json.load(f)
            except (json.JSONDecodeError, IOError):
                continue

            for file_data in manifest_data.get("files", []):
                existing_path = file_data.get("dest_path")
                if not existing_path:
                    continue
                for key in ("sha256", "sha256_dest"):
                    file_hash = file_data.get(key)
                    if file_hash:
                        hash_index[file_hash] = existing_path

        return hash_index

    def _build_existing_metadata_index(
        self,
        exclude_import_id: Optional[str] = None,
    ) -> tuple[dict[tuple[str, int, int], str], dict[tuple[str, int], list[dict]]]:
        """
        Build metadata indexes from previously verified imported files.

        Returns:
            (exact_index, weak_index)
              exact_index key: (relative_path, size_bytes, source_mtime_second)
              weak_index key: (relative_path, size_bytes)
        """
        exact_index: dict[tuple[str, int, int], str] = {}
        weak_index: dict[tuple[str, int], list[dict]] = {}
        if not NAS_BASE.exists():
            return exact_index, weak_index

        for import_dir in NAS_BASE.iterdir():
            if not import_dir.is_dir():
                continue
            if exclude_import_id and import_dir.name == exclude_import_id:
                continue

            manifest_path = import_dir / MANIFEST_FILENAME
            if not manifest_path.exists():
                continue
            try:
                with open(manifest_path) as f:
                    manifest_data = json.load(f)
            except (json.JSONDecodeError, IOError):
                continue

            import_timestamp_epoch = self._parse_timestamp_epoch(manifest_data.get("import_timestamp"))
            for file_data in manifest_data.get("files", []):
                if file_data.get("status") != "completed":
                    continue
                if not file_data.get("verified"):
                    continue

                relative_path = file_data.get("relative_path")
                size_bytes = file_data.get("size_bytes")
                dest_path = file_data.get("dest_path")
                if relative_path is None or size_bytes is None or not dest_path:
                    continue

                weak_key = self._weak_metadata_key(relative_path, int(size_bytes))
                weak_index.setdefault(weak_key, []).append(
                    {
                        "dest_path": dest_path,
                        "source_mtime_epoch": file_data.get("source_mtime_epoch"),
                        "import_timestamp_epoch": import_timestamp_epoch,
                    }
                )

                source_mtime_epoch = file_data.get("source_mtime_epoch")
                if source_mtime_epoch is None:
                    dest_path_obj = Path(dest_path)
                    if dest_path_obj.exists():
                        source_mtime_epoch = self._safe_get_mtime_epoch(dest_path_obj)
                if source_mtime_epoch is None:
                    continue
                exact_key = self._metadata_key(relative_path, int(size_bytes), source_mtime_epoch)
                exact_index[exact_key] = dest_path

        return exact_index, weak_index

    def _normalize_rel_path(self, relative_path: str) -> str:
        return relative_path.replace("\\", "/")

    def _weak_metadata_key(self, relative_path: str, size_bytes: int) -> tuple[str, int]:
        return (self._normalize_rel_path(relative_path), int(size_bytes))

    def _metadata_key(
        self,
        relative_path: str,
        size_bytes: int,
        source_mtime_epoch: Optional[float],
    ) -> tuple[str, int, int]:
        if source_mtime_epoch is None:
            # Distinct sentinel that can never match real timestamps.
            return (self._normalize_rel_path(relative_path), int(size_bytes), -1)
        return (
            self._normalize_rel_path(relative_path),
            int(size_bytes),
            int(round(float(source_mtime_epoch))),
        )

    def _safe_get_mtime_epoch(self, path: Path) -> Optional[float]:
        try:
            return float(path.stat().st_mtime)
        except (OSError, IOError):
            return None

    def _parse_timestamp_epoch(self, timestamp: Optional[str]) -> Optional[float]:
        if not timestamp:
            return None
        try:
            normalized = timestamp.replace("Z", "+00:00")
            return datetime.fromisoformat(normalized).timestamp()
        except ValueError:
            return None
    
    def _check_duplicate(self, file_path: str, size_bytes: int) -> Optional[DuplicateRecord]:
        """
        Check if file is a duplicate (already imported).
        
        Returns:
            DuplicateRecord if duplicate found, None otherwise
        """
        # Calculate hash of source file
        source_sha256 = self._calculate_sha256(Path(file_path))
        
        # Search existing import manifests for matching hash
        if NAS_BASE.exists():
            for import_dir in NAS_BASE.iterdir():
                if not import_dir.is_dir():
                    continue
                
                manifest_path = import_dir / MANIFEST_FILENAME
                if not manifest_path.exists():
                    continue
                
                try:
                    with open(manifest_path) as f:
                        manifest_data = json.load(f)
                    
                    for file_data in manifest_data.get("files", []):
                        # Check both "sha256" (source hash) and "sha256_dest" (destination hash)
                        # for compatibility with different manifest versions
                        if file_data.get("sha256") == source_sha256 or file_data.get("sha256_dest") == source_sha256:
                            return DuplicateRecord(
                                original_path=file_path,
                                sha256=source_sha256,
                                existing_location=file_data["dest_path"],
                                reason="exact_duplicate",
                            )
                
                except (json.JSONDecodeError, IOError):
                    continue
        
        return None
    
    def _calculate_sha256(self, file_path: Path) -> str:
        """Calculate SHA256 hash of a file."""
        sha256_hash = hashlib.sha256()
        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(4096), b""):
                sha256_hash.update(chunk)
        return sha256_hash.hexdigest()
    
    def _get_available_space(self, path: Path) -> int:
        """Get available disk space for a path."""
        statvfs = os.statvfs(path if path.exists() else path.parent)
        return statvfs.f_bavail * statvfs.f_frsize
    
    def _verify_nas_mount(self, destination_path: Path) -> None:
        """
        Verify that the destination path is on the actual NAS, not local storage.
        
        CRITICAL SAFETY CHECK: Prevents imports to local fallback mount when NAS is offline.
        
        Raises:
            ValueError: If destination is not on NAS (wrong filesystem, offline, local fallback)
        
        Checks:
            1. Destination path exists and is writable
            2. Mount type is network (cifs/nfs), NOT local (ext4/ext3/xfs/etc.)
            3. Mount source is network path (//X.X.X.X/*, nfs://*, etc.), NOT local device
            4. Destination is on expected NAS mount point
        """
        # Ensure parent directory exists
        parent = destination_path if destination_path.is_dir() else destination_path.parent
        
        # Check if path exists and is writable (basic sanity check)
        try:
            if not parent.exists():
                raise ValueError(
                    f"Destination path does not exist: {parent}. "
                    "Refusing to create local directories before mount verification."
                )
            if not os.access(parent, os.W_OK):
                raise ValueError(f"Destination path is not writable: {parent}")
        except (OSError, PermissionError) as e:
            raise ValueError(f"Cannot access destination path: {e}")
        
        # Get mount information using /proc/mounts
        try:
            with open("/proc/mounts") as f:
                mounts_content = f.read()
        except IOError as e:
            raise ValueError(f"Cannot read mount information: {e}")
        
        # Resolve the real path (handle symlinks)
        try:
            real_path = parent.resolve()
        except Exception as e:
            raise ValueError(f"Cannot resolve destination path: {e}")
        
        # Find which mount point this path is under
        # Parse /proc/mounts (format: device mount_point filesystem options ...)
        # Sort by mount point depth (longest first) to get most specific match
        mount_candidates = []
        for line in mounts_content.strip().split("\n"):
            if not line.strip() or line.startswith("#"):
                continue
            
            parts = line.split()
            if len(parts) < 3:
                continue
            
            device, mount_point, fs_type = parts[0], parts[1], parts[2]
            
            # Check if our path is under this mount point
            try:
                mount_path = Path(mount_point)
                real_path.relative_to(mount_path)
                # Path is under this mount point - add as candidate
                mount_candidates.append((len(mount_point), device, mount_point, fs_type))
            except ValueError:
                # Not under this mount point
                continue
        
        # Sort by path depth (longest mount points first) and get the most specific match
        mount_found = None
        if mount_candidates:
            mount_candidates.sort(reverse=True)  # Sort by depth descending
            _, device, mount_point, fs_type = mount_candidates[0]
            mount_found = (device, mount_point, fs_type)
        
        if not mount_found:
            raise ValueError(
                f"Cannot determine mount point for {real_path}\n"
                f"Destination may not be accessible"
            )
        
        device, mount_point, fs_type = mount_found
        
        # Validate it's a network mount (not local storage)
        LOCAL_FS_TYPES = {
            "ext4", "ext3", "ext2", "btrfs", "xfs", "reiserfs",
            "jfs", "vfat", "ntfs", "tmpfs", "devtmpfs", "iso9660",
            "fuseblk",  # NTFS mounted via fuseblk
        }
        
        if fs_type in LOCAL_FS_TYPES:
            raise ValueError(
                f"CRITICAL: Destination is on LOCAL filesystem, not NAS!\n"
                f"  Path: {real_path}\n"
                f"  Mount point: {mount_point}\n"
                f"  Filesystem: {fs_type} (local)\n"
                f"  Device: {device}\n\n"
                f"This would cause files to be written to MainBrain's local storage instead of the NAS.\n"
                f"  ACTION REQUIRED:\n"
                f"    1. Check NAS is powered on and connected to network\n"
                f"    2. Verify NAS IP address in /etc/fstab\n"
                f"    3. Run: sudo mount /mnt/nas\n"
                f"    4. Verify with: df -hT /mnt/nas/media\n"
                f"    5. Confirm mount type is 'cifs' or 'nfs', NOT 'ext4'\n"
            )
        
        NETWORK_FS_TYPES = {"cifs", "nfs", "nfs4"}
        if fs_type not in NETWORK_FS_TYPES:
            raise ValueError(
                f"Destination is on unexpected filesystem type: {fs_type}\n"
                f"  Expected: cifs or nfs\n"
                f"  Path: {real_path}\n"
                f"  Mount: {mount_point}"
            )
        
        # Validate device is network source (not local device)
        # Network paths look like: //192.168.1.3/media, nfs://...
        # Local devices look like: /dev/mapper/..., /dev/sd..., etc.
        if device.startswith("/dev/"):
            raise ValueError(
                f"CRITICAL: Mount source is LOCAL device, not network!\n"
                f"  Path: {real_path}\n"
                f"  Device: {device}\n"
                f"  Mount: {mount_point}\n\n"
                f"This suggests the NAS is not mounted, and local fallback is active.\n"
                f"  ACTION REQUIRED:\n"
                f"    1. Ensure NAS is powered on and connected\n"
                f"    2. Run: sudo mount /mnt/nas\n"
                f"    3. Verify NAS is mounted: df -hT /mnt/nas\n"
            )
        
        # All checks passed
        # Log successful validation
        if os.environ.get("VERBOSE_IMPORT"):
            print(f"✓ NAS mount verified")
            print(f"  Device: {device}")
            print(f"  Mount: {mount_point}")
            print(f"  Type: {fs_type}")
            print(f"  Destination: {real_path}")
    
    def _save_manifest(self, manifest: ImportManifest):
        """Persist manifest to disk as JSON."""
        manifest_dir = NAS_BASE / manifest.import_id
        manifest_dir.mkdir(parents=True, exist_ok=True)
        
        manifest_path = manifest_dir / MANIFEST_FILENAME
        with open(manifest_path, "w") as f:
            json.dump(manifest.to_dict(), f, indent=2)
    
    @staticmethod
    def load_manifest(import_id: str) -> Optional[ImportManifest]:
        """Load a previously saved manifest."""
        manifest_path = NAS_BASE / import_id / MANIFEST_FILENAME
        if not manifest_path.exists():
            return None
        
        try:
            with open(manifest_path) as f:
                data = json.load(f)
            return ImportManifest.from_dict(data)
        except (json.JSONDecodeError, IOError):
            return None


def preview_import_operation(source_id: str, project_id: Optional[str] = None) -> Dict:
    """
    Convenience function: preview an import without committing.
    
    Returns:
        Dict representation of what would be imported
    """
    importer = SafeMediaImporter()
    manifest = importer.preview_import(source_id, project_id)
    return manifest.to_dict()


def execute_import_operation(source_id: str, project_id: Optional[str] = None) -> Dict:
    """
    Convenience function: preview and then execute import.
    
    Returns:
        Dict representation of completed import
    """
    importer = SafeMediaImporter()
    importer.preview_import(source_id, project_id)
    result = importer.start_import(source_id)
    return result.to_dict()
