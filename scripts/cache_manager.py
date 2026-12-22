import hashlib
import json
import logging
import threading
import time
import uuid
from pathlib import Path
from typing import Any, cast

import polars as pl

# Windows では、置換先を他者（ウイルススキャナ・インデクサ・別プロセスの読み込み）が
# 開いている間、os.replace が PermissionError になる。短い待機を挟んで再試行する（合計約1.3秒）。
_REPLACE_RETRY_DELAYS = (0.01, 0.02, 0.04, 0.08, 0.16, 0.32, 0.64)


def _retry_sleep(seconds: float) -> None:
    time.sleep(seconds)


def _replace_with_retry(src: Path, dst: Path) -> None:
    for delay in _REPLACE_RETRY_DELAYS:
        try:
            src.replace(dst)
            return
        except PermissionError:
            _retry_sleep(delay)
    src.replace(dst)


class CacheManager:
    """
    Manages local caching of OpenData API responses using Parquet files.

    Thread-safe: Hub.get_many はスレッド並列で同じインスタンスを共有するため、
    メタデータの更新はロック下で行い、ファイルは一時ファイル経由の os.replace で原子的に書く。
    """

    def __init__(self, cache_dir: str = ".cache"):
        # Resolve path relative to opendata-skill root if possible
        self.cache_dir = Path(cache_dir).resolve()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.metadata_file = self.cache_dir / "cache_metadata.json"
        self._lock = threading.RLock()
        self.metadata = self._load_metadata()

    def _load_metadata(self) -> dict[str, Any]:
        if self.metadata_file.exists():
            try:
                with self.metadata_file.open(encoding="utf-8") as f:
                    return cast(dict[str, Any], json.load(f))
            except Exception as e:
                logging.warning(f"Failed to load cache metadata: {e}")
        return {}

    def _atomic_write(self, path: Path, write: Any) -> None:
        tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            write(tmp)
            _replace_with_retry(tmp, path)
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError as e:
                # 後始末の失敗で本来の例外を上書きしない
                logging.warning(f"Failed to remove temporary cache file {tmp}: {e}")

    def _save_metadata(self) -> None:
        # 呼び出し元がロックを保持していること
        snapshot = json.dumps(self.metadata, indent=2)
        self._atomic_write(self.metadata_file, lambda p: p.write_text(snapshot, encoding="utf-8"))

    def _generate_key(self, source: str, params: dict[str, Any]) -> str:
        """Generates a unique key based on source and parameters."""
        param_str = json.dumps(params, sort_keys=True)
        hash_obj = hashlib.md5(f"{source}_{param_str}".encode())
        return hash_obj.hexdigest()

    def get(self, source: str, params: dict[str, Any]) -> pl.DataFrame | None:
        """Retrieves data from cache if available and not expired."""
        key = self._generate_key(source, params)
        with self._lock:
            entry = self.metadata.get(key)

        if not entry:
            return None

        # Check expiration
        expires_at = entry.get("expires_at", 0)
        if time.time() > expires_at:
            logging.info(f"Cache expired for {source} with key {key}")
            return None

        file_path = self.cache_dir / f"{key}.parquet"
        if not file_path.exists():
            return None

        try:
            return pl.read_parquet(file_path)
        except Exception as e:
            # 読めないキャッシュはミス扱い（再取得で上書きされる）
            logging.warning(f"Failed to read cache file {file_path}: {e}")
            return None

    def set(self, source: str, params: dict[str, Any], df: pl.DataFrame, ttl_hours: int = 24) -> None:
        """Saves data to cache with a specified TTL."""
        if df.is_empty():
            return

        key = self._generate_key(source, params)
        file_path = self.cache_dir / f"{key}.parquet"

        try:
            self._atomic_write(file_path, df.write_parquet)
            with self._lock:
                self.metadata[key] = {
                    "source": source,
                    "params": params,
                    "created_at": time.time(),
                    "expires_at": time.time() + (ttl_hours * 3600),
                    "rows": len(df)
                }
                self._save_metadata()
            logging.info(f"Cached {len(df)} rows for {source} (expires in {ttl_hours}h)")
        except Exception as e:
            # キャッシュ保存はベストエフォート（取得結果そのものは呼び出し元に返る）
            logging.warning(f"Failed to save cache for {source}: {e}")

    def clear(self) -> None:
        """Clears all cached data."""
        with self._lock:
            for file in self.cache_dir.glob("*.parquet"):
                file.unlink()
            self.metadata = {}
            self._save_metadata()
