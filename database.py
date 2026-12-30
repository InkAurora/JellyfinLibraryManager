"""
Database management for torrent tracking in the Jellyfin Library Manager.
"""

import os
import json
import re
import shutil
import threading
import time
from datetime import datetime
from typing import Dict, List, Optional, Any
from config import ANIME_FOLDER, MEDIA_FOLDERS, NOTIFICATION_RETENTION_HOURS, SERIES_FOLDER


_db_file_lock = threading.RLock()


_INFOHASH_PATTERN = re.compile(r'^[A-Fa-f0-9]{40,64}$')


def _normalize_infohash(value: Any) -> Optional[str]:
    """Normalize and validate an infohash before persisting it."""
    infohash = str(value or "").strip()
    if not infohash or infohash.upper() == "N/A":
        return None
    if not _INFOHASH_PATTERN.fullmatch(infohash):
        return None
    return infohash.lower()


def _get_storage_base_folder() -> str:
    """Get the app root used for database/notification storage."""
    return os.path.dirname(os.path.abspath(__file__))


def _migrate_legacy_storage_file(filename: str, destination: str) -> None:
    """Move a global file from the old media-folder location when needed."""
    if os.path.exists(destination):
        return

    legacy_folders: List[str] = []
    if isinstance(ANIME_FOLDER, str) and ANIME_FOLDER.strip():
        legacy_folders.append(ANIME_FOLDER)
    if isinstance(SERIES_FOLDER, str) and SERIES_FOLDER.strip():
        legacy_folders.append(SERIES_FOLDER)
    if isinstance(MEDIA_FOLDERS, (list, tuple)):
        legacy_folders.extend(
            folder for folder in MEDIA_FOLDERS
            if isinstance(folder, str) and folder.strip()
        )

    destination_folder = os.path.dirname(destination)
    for legacy_folder in legacy_folders:
        legacy_path = os.path.join(os.path.abspath(legacy_folder), filename)
        if os.path.abspath(legacy_path) == os.path.abspath(destination):
            continue
        if not os.path.isfile(legacy_path):
            continue

        try:
            os.makedirs(destination_folder, exist_ok=True)
            shutil.move(legacy_path, destination)
            print(f"Moved {filename} to app root: {destination}")
        except OSError as exc:
            print(f"⚠️  Warning: Could not move {legacy_path} to app root: {exc}")
        return


def _get_default_storage_path(filename: str) -> str:
    """Return an app-root path, migrating the former media-folder file."""
    destination = os.path.join(_get_storage_base_folder(), filename)
    _migrate_legacy_storage_file(filename, destination)
    return destination


def _write_text_durably(path: str, text: str) -> None:
    """Replace a file so that a crash leaves either the old or the new content.

    The data is flushed to disk before the rename. Without that, a power loss or
    a system crash can leave a file with the right size but only zero bytes.
    """
    temp_path = f"{path}.tmp"
    with open(temp_path, 'w', encoding='utf-8') as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())

    for attempt in range(5):
        try:
            os.replace(temp_path, path)
            return
        except PermissionError:
            # Windows refuses the rename while another program has the file open.
            if attempt == 4:
                raise
            time.sleep(0.05)


class TorrentDatabase:
    """Class to manage the torrent tracking database."""
    
    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path or self._get_default_db_path()
    
    def _get_default_db_path(self) -> str:
        """Get the default path to the torrent database file."""
        return _get_default_storage_path("torrent_database.json")

    def _get_next_torrent_id(self, torrents: List[Dict[str, Any]]) -> int:
        """Get the next monotonic torrent ID."""
        max_id = 0
        for torrent in torrents:
            try:
                torrent_id = int(torrent.get("id", 0))
                if torrent_id > max_id:
                    max_id = torrent_id
            except (TypeError, ValueError):
                continue
        return max_id + 1
    
    @property
    def backup_path(self) -> str:
        """Second copy of the database, used when the main file is unreadable."""
        return f"{self.db_path}.bak"

    @staticmethod
    def _read_database_file(path: str) -> Dict[str, Any]:
        """Read one database file. Raises ValueError when its content is damaged."""
        with open(path, 'r', encoding='utf-8') as f:
            db_data = json.load(f)
        if not isinstance(db_data, dict) or not isinstance(db_data.get("torrents"), list):
            raise ValueError("not a torrent database")
        return db_data

    def load(self) -> Dict[str, Any]:
        """Load the torrent database from file, or from its backup when the file is damaged."""
        with _db_file_lock:
            damaged = False
            try:
                return self._read_database_file(self.db_path)
            except FileNotFoundError:
                pass
            except Exception as e:
                damaged = isinstance(e, ValueError)
                print(f"⚠️  Warning: Could not load torrent database: {e}")

            try:
                db_data = self._read_database_file(self.backup_path)
                print("⚠️  Warning: Using the backup copy of the torrent database.")
                return db_data
            except FileNotFoundError:
                pass
            except Exception as e:
                print(f"⚠️  Warning: Could not load torrent database backup: {e}")

            if damaged:
                # Keep the damaged file for recovery; the next save would overwrite it.
                damaged_path = f"{self.db_path}.damaged-{datetime.now():%Y%m%d-%H%M%S}"
                try:
                    os.replace(self.db_path, damaged_path)
                    print(f"⚠️  Warning: Moved the damaged torrent database to {damaged_path}")
                except OSError as e:
                    print(f"⚠️  Warning: Could not move the damaged torrent database: {e}")
            return {"torrents": [], "last_updated": None}
    
    def save(self, db_data: Dict[str, Any]) -> bool:
        """Save the torrent database to file."""
        with _db_file_lock:
            try:
                # Ensure the database folder exists
                os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
                
                db_data["last_updated"] = datetime.now().isoformat()
                text = json.dumps(db_data, indent=2, ensure_ascii=False)
                _write_text_durably(self.db_path, text)
            except Exception as e:
                print(f"❌ Error saving torrent database: {e}")
                return False

            try:
                _write_text_durably(self.backup_path, text)
            except Exception as e:
                print(f"⚠️  Warning: Could not save torrent database backup: {e}")
            return True
    
    def add_torrent(self, torrent_info: Dict[str, Any]) -> Optional[int]:
        """Add a torrent to the tracking database."""
        with _db_file_lock:
            normalized_infohash = _normalize_infohash(torrent_info.get("infohash"))
            if normalized_infohash is None:
                print("⚠️  Warning: Skipping torrent tracking entry because the infohash is missing or invalid.")
                return None

            db_data = self.load()
            next_torrent_id = self._get_next_torrent_id(db_data.get("torrents", []))
            source_download_path = torrent_info.get("source_download_path", torrent_info.get("download_path", "Default"))
            library_path = torrent_info.get("library_path", "")
            media_type = torrent_info.get("media_type")
            if not media_type:
                media_type = "anime" if torrent_info.get("anilist_info") else "unknown"
            media_metadata = torrent_info.get("media_metadata", torrent_info.get("anilist_info", {}))
            anilist_info = torrent_info.get("anilist_info")
            if anilist_info is None:
                anilist_info = media_metadata if media_type == "anime" else {}
            
            # Create torrent entry
            torrent_entry = {
                "id": next_torrent_id,
                "title": torrent_info.get("title", "Unknown"),
                "size": torrent_info.get("size", "Unknown"),
                "seeds": torrent_info.get("seeds", 0),
                "leechers": torrent_info.get("leechers", 0),
                "downloads": torrent_info.get("downloads", 0),
                "infohash": normalized_infohash,
                "category": torrent_info.get("category", "N/A"),
                "link": torrent_info.get("link", "N/A"),
                "source_download_path": source_download_path,
                "library_path": library_path,
                "download_path": source_download_path,
                "media_type": media_type,
                "media_metadata": media_metadata,
                "added_date": datetime.now().isoformat(),
                "status": "added",
                "anilist_info": anilist_info
            }
            
            db_data["torrents"].append(torrent_entry)
            
            if self.save(db_data):
                return torrent_entry["id"]
            return None

    def update_torrent_paths(self, torrent_id: int, source_download_path: Optional[str] = None, library_path: Optional[str] = None) -> bool:
        """Update tracked torrent source/library path fields."""
        with _db_file_lock:
            db_data = self.load()

            for torrent in db_data["torrents"]:
                if torrent["id"] == torrent_id:
                    if source_download_path is not None:
                        torrent["source_download_path"] = source_download_path
                        torrent["download_path"] = source_download_path
                    if library_path is not None:
                        torrent["library_path"] = library_path
                    torrent["path_updated"] = datetime.now().isoformat()
                    break

            return self.save(db_data)
    
    def get_tracked_torrents(self) -> List[Dict[str, Any]]:
        """Get all tracked torrents from the database."""
        db_data = self.load()
        return db_data.get("torrents", [])
    
    def update_torrent_status(self, torrent_id: int, status: str) -> bool:
        """Update the status of a tracked torrent."""
        with _db_file_lock:
            db_data = self.load()
            
            for torrent in db_data["torrents"]:
                if torrent["id"] == torrent_id:
                    torrent["status"] = status
                    torrent["status_updated"] = datetime.now().isoformat()
                    break
            
            return self.save(db_data)
    
    def get_torrent_by_id(self, torrent_id: int) -> Optional[Dict[str, Any]]:
        """Get a torrent by its ID."""
        torrents = self.get_tracked_torrents()
        for torrent in torrents:
            if torrent["id"] == torrent_id:
                return torrent
        return None
    
    def remove_torrents_by_infohash(self, infohash: str) -> int:
        """Remove all torrents from the database that match the given infohash. Returns number removed."""
        with _db_file_lock:
            db_data = self.load()
            before = len(db_data["torrents"])
            db_data["torrents"] = [t for t in db_data["torrents"] if t.get("infohash") != infohash]
            removed = before - len(db_data["torrents"])
            self.save(db_data)
            return removed


class NotificationManager:
    """Class to manage completion notifications."""
    
    def __init__(self, notifications_path: Optional[str] = None):
        self.notifications_path = notifications_path or self._get_default_notifications_path()
    
    def _get_default_notifications_path(self) -> str:
        """Get the default path to the notifications file."""
        return _get_default_storage_path("torrent_notifications.json")
    
    def save_completion_notifications(self, completed_torrents: List[Dict[str, Any]]) -> None:
        """Save notification about completed torrents for later display."""
        with _db_file_lock:
            try:
                notifications = []
                if os.path.exists(self.notifications_path):
                    try:
                        with open(self.notifications_path, 'r', encoding='utf-8') as f:
                            notifications = json.load(f)
                    except Exception as e:
                        print(f"⚠️  Warning: Could not read existing notifications: {e}")
                        notifications = []
                
                # Add new notifications
                for torrent in completed_torrents:
                    media_type = torrent.get("media_type", "anime")
                    media_metadata = torrent.get("media_metadata", torrent.get("anilist_info", {}))
                    media_title = media_metadata.get("title", torrent.get("title", "Unknown"))
                    if media_type == "series":
                        message = f"'{media_title}' has been automatically added to your series library!"
                    elif media_type == "movie":
                        message = f"'{media_title}' has been automatically added to your movie library!"
                    else:
                        message = f"'{media_title}' has been automatically added to your anime library!"
                    
                    notification = {
                        'timestamp': datetime.now().timestamp(),
                        'anime_title': media_title,  # Backward compatibility key
                        'media_title': media_title,
                        'media_type': media_type,
                        'torrent_title': torrent.get('title', 'Unknown'),
                        'torrent_id': torrent.get('id'),
                        'message': message
                    }
                    notifications.append(notification)
                
                # Keep only recent notifications (last 24 hours)
                current_time = datetime.now().timestamp()
                retention_seconds = max(1, int(NOTIFICATION_RETENTION_HOURS * 3600))
                notifications = [n for n in notifications if current_time - n['timestamp'] < retention_seconds]
                
                # Save notifications
                os.makedirs(os.path.dirname(self.notifications_path), exist_ok=True)
                with open(self.notifications_path, 'w', encoding='utf-8') as f:
                    json.dump(notifications, f, indent=2)
                    
            except Exception as e:
                print(f"⚠️  Warning: Could not save completion notifications: {e}")
    
    def get_pending_notifications(self) -> List[Dict[str, Any]]:
        """Get and clear pending completion notifications."""
        with _db_file_lock:
            try:
                if not os.path.exists(self.notifications_path):
                    return []
                
                with open(self.notifications_path, 'r', encoding='utf-8') as f:
                    notifications = json.load(f)
                
                # Clear the notifications file after reading
                with open(self.notifications_path, 'w', encoding='utf-8') as f:
                    json.dump([], f)
                
                return notifications
                
            except Exception as e:
                print(f"⚠️  Warning: Could not read pending notifications: {e}")
                return []


# Global instances for backward compatibility
_torrent_db = TorrentDatabase()
_notification_manager = NotificationManager()


def get_torrent_db_path() -> str:
    """Get the path to the torrent database file. (Legacy function)"""
    return _torrent_db.db_path


def load_torrent_database() -> Dict[str, Any]:
    """Load the torrent database from file. (Legacy function)"""
    return _torrent_db.load()


def save_torrent_database(db_data: Dict[str, Any]) -> bool:
    """Save the torrent database to file. (Legacy function)"""
    return _torrent_db.save(db_data)


def add_torrent_to_database(torrent_info: Dict[str, Any]) -> Optional[int]:
    """Add a torrent to the tracking database. (Legacy function)"""
    return _torrent_db.add_torrent(torrent_info)


def get_tracked_torrents() -> List[Dict[str, Any]]:
    """Get all tracked torrents from the database. (Legacy function)"""
    return _torrent_db.get_tracked_torrents()


def update_torrent_status(torrent_id: int, status: str) -> bool:
    """Update the status of a tracked torrent. (Legacy function)"""
    return _torrent_db.update_torrent_status(torrent_id, status)


def update_torrent_paths(torrent_id: int, source_download_path: Optional[str] = None, library_path: Optional[str] = None) -> bool:
    """Update tracked torrent source/library paths. (Legacy function)"""
    return _torrent_db.update_torrent_paths(torrent_id, source_download_path, library_path)


def get_pending_notifications() -> List[Dict[str, Any]]:
    """Get and clear pending completion notifications. (Legacy function)"""
    return _notification_manager.get_pending_notifications()


def remove_torrent_from_database_by_infohash(infohash: str) -> int:
    """Remove all torrents from the database that match the given infohash. (Legacy function)"""
    return _torrent_db.remove_torrents_by_infohash(infohash)
