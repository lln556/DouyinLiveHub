"""从历史 user_contributions 表幂等回填 user_avatar_history，并可选缓存本地文件。"""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
import sys
import time
from typing import Dict, List, Optional, Tuple

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from models.database import UserAvatarHistory, UserContribution, get_china_now
from services.avatar_history import (
    AvatarHistoryService,
    FETCH_STATUS_PENDING,
    is_trackable_user_id,
    normalize_avatar_key,
)
from services.data_service import DataService, is_blank_nickname


def _to_naive_dt(value: Optional[datetime]) -> datetime:
    dt = value or get_china_now()
    return dt.replace(tzinfo=None) if getattr(dt, 'tzinfo', None) is not None else dt


def backfill_avatar_history_db(
    data_service: DataService,
    *,
    batch_size: int = 1000,
    scan_chunk_size: int = 10000,
    dry_run: bool = False,
) -> Dict[str, int]:
    """将 user_contributions 中可追踪的历史头像幂等批量回填到 user_avatar_history。"""
    data_service.create_tables()

    scanned_rows = 0
    skipped_rows = 0
    aggregated: Dict[Tuple[str, str], dict] = {}

    session = data_service.get_session()
    try:
        last_id = 0
        while True:
            rows = (
                session.query(
                    UserContribution.id,
                    UserContribution.user_id,
                    UserContribution.user_name,
                    UserContribution.user_avatar,
                    UserContribution.updated_at,
                    UserContribution.created_at,
                )
                .filter(
                    UserContribution.id > last_id,
                    UserContribution.user_avatar.isnot(None),
                    UserContribution.user_avatar != '',
                )
                .order_by(UserContribution.id.asc())
                .limit(scan_chunk_size)
                .all()
            )
            if not rows:
                break
            last_id = rows[-1][0]
            for _, raw_uid, raw_name, raw_avatar, updated_at, created_at in rows:
                scanned_rows += 1
                if not is_trackable_user_id(raw_uid):
                    skipped_rows += 1
                    continue
                avatar_key = normalize_avatar_key(raw_avatar)
                if not avatar_key:
                    skipped_rows += 1
                    continue

                uid = raw_uid.strip()[:50]
                surl = raw_avatar.strip()[:500]
                ts = _to_naive_dt(updated_at or created_at)
                clean_name = (
                    raw_name[:100]
                    if isinstance(raw_name, str) and not is_blank_nickname(raw_name)
                    else None
                )

                pair = (uid, avatar_key)
                entry = aggregated.get(pair)
                if entry is None:
                    aggregated[pair] = {
                        'user_id': uid,
                        'avatar_key': avatar_key,
                        'avatar_uri': None,
                        'source_url': surl,
                        'local_path': None,
                        'fetch_status': FETCH_STATUS_PENDING,
                        'observed_user_name': clean_name,
                        'observed_names': [clean_name] if clean_name else [],
                        'seen_count': 1,
                        'first_seen_at': ts,
                        'last_seen_at': ts,
                    }
                else:
                    entry['seen_count'] += 1
                    if ts < entry['first_seen_at']:
                        entry['first_seen_at'] = ts
                    if ts >= entry['last_seen_at']:
                        entry['last_seen_at'] = ts
                        entry['source_url'] = surl
                        if clean_name is not None:
                            entry['observed_user_name'] = clean_name
                    elif entry['observed_user_name'] is None and clean_name is not None:
                        entry['observed_user_name'] = clean_name
                    if clean_name is not None and clean_name not in entry['observed_names']:
                        entry['observed_names'].append(clean_name)
                        if len(entry['observed_names']) > 20:
                            entry['observed_names'] = entry['observed_names'][-20:]

        items = list(aggregated.values())
        users_with_multiple = 0
        counts_by_user: Dict[str, int] = defaultdict(int)
        for item in items:
            counts_by_user[item['user_id']] += 1
        users_with_multiple = sum(1 for c in counts_by_user.values() if c > 1)

        written_batches = 0
        if not dry_run and items:
            is_sqlite = data_service.engine.dialect.name == 'sqlite'
            insert_fn = sqlite_insert if is_sqlite else mysql_insert
            for idx in range(0, len(items), batch_size):
                chunk = items[idx:idx + batch_size]
                stmt = insert_fn(UserAvatarHistory).values(chunk)
                incoming = stmt.excluded if is_sqlite else stmt.inserted
                is_newer = or_(
                    UserAvatarHistory.last_seen_at.is_(None),
                    UserAvatarHistory.last_seen_at < incoming.last_seen_at,
                )
                updates = {
                    'source_url': case((is_newer, incoming.source_url), else_=UserAvatarHistory.source_url),
                    'observed_user_name': case(
                        (
                            and_(
                                incoming.observed_user_name.isnot(None),
                                or_(is_newer, UserAvatarHistory.observed_user_name.is_(None)),
                            ),
                            incoming.observed_user_name,
                        ),
                        else_=UserAvatarHistory.observed_user_name,
                    ),
                    'observed_names': case(
                        (UserAvatarHistory.observed_names.is_(None), incoming.observed_names),
                        else_=UserAvatarHistory.observed_names,
                    ),
                    'first_seen_at': case(
                        (
                            or_(
                                UserAvatarHistory.first_seen_at.is_(None),
                                UserAvatarHistory.first_seen_at > incoming.first_seen_at,
                            ),
                            incoming.first_seen_at,
                        ),
                        else_=UserAvatarHistory.first_seen_at,
                    ),
                    'seen_count': case(
                        (
                            or_(
                                UserAvatarHistory.seen_count.is_(None),
                                UserAvatarHistory.seen_count < incoming.seen_count,
                            ),
                            incoming.seen_count,
                        ),
                        else_=UserAvatarHistory.seen_count,
                    ),
                    'last_seen_at': case((is_newer, incoming.last_seen_at), else_=UserAvatarHistory.last_seen_at),
                }
                if is_sqlite:
                    stmt = stmt.on_conflict_do_update(
                        index_elements=['user_id', 'avatar_key'],
                        set_=updates,
                    )
                else:
                    stmt = stmt.on_duplicate_key_update(**updates)
                session.execute(stmt)
                session.commit()
                written_batches += 1

        return {
            'scanned_rows': scanned_rows,
            'skipped_rows': skipped_rows,
            'unique_avatar_rows': len(items),
            'unique_users': len(counts_by_user),
            'multi_avatar_users': users_with_multiple,
            'written_batches': written_batches,
        }
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def cache_pending_avatars(
    data_service: DataService,
    *,
    cache_dir: Optional[Path] = None,
    only_multi_avatar: bool = False,
    limit: Optional[int] = None,
    concurrency: int = 4,
    delay_seconds: float = 0.02,
    avatar_service: Optional[AvatarHistoryService] = None,
) -> Dict[str, int]:
    """将待缓存的历史头像按 avatar_key 去重下载到本地存档。"""
    session = data_service.get_session()
    try:
        query = session.query(
            UserAvatarHistory.user_id,
            UserAvatarHistory.avatar_key,
            UserAvatarHistory.source_url,
        ).filter(
            UserAvatarHistory.fetch_status == FETCH_STATUS_PENDING
        )
        if only_multi_avatar:
            multi_users = (
                select(UserAvatarHistory.user_id)
                .group_by(UserAvatarHistory.user_id)
                .having(func.count(UserAvatarHistory.id) > 1)
            )
            query = query.filter(UserAvatarHistory.user_id.in_(multi_users))
        query = query.order_by(UserAvatarHistory.last_seen_at.desc(), UserAvatarHistory.id.desc())
        if limit is not None and limit > 0:
            query = query.limit(int(limit))
        pending_rows = query.all()
    finally:
        session.close()

    by_key: Dict[str, List[Tuple[str, str]]] = defaultdict(list)
    for uid, akey, surl in pending_rows:
        by_key[akey].append((uid, surl))

    owned_service = avatar_service is None
    svc = avatar_service or AvatarHistoryService(
        data_service,
        cache_dir=cache_dir,
        enabled=True,
        local_cache_enabled=True,
    )

    stats = {
        'pending_rows': len(pending_rows),
        'unique_keys': len(by_key),
        'downloaded': 0,
        'hit_disk': 0,
        'failed': 0,
    }

    def _process_key_group(akey: str, members: List[Tuple[str, str]]) -> Tuple[int, int, int]:
        downloaded = 0
        hit_disk = 0
        failed = 0
        for idx, (uid, surl) in enumerate(members):
            outcome = svc.cache_record(uid, akey, surl)
            if outcome == 'downloaded':
                downloaded += 1
                if delay_seconds > 0:
                    time.sleep(delay_seconds)
            elif outcome == 'hit_disk':
                hit_disk += 1
            elif outcome == 'failed':
                failed += 1
                if idx == 0 and delay_seconds > 0:
                    time.sleep(delay_seconds)
        return downloaded, hit_disk, failed

    try:
        workers = max(1, int(concurrency))
        if workers == 1 or len(by_key) <= 1:
            for akey, members in by_key.items():
                d, h, f = _process_key_group(akey, members)
                stats['downloaded'] += d
                stats['hit_disk'] += h
                stats['failed'] += f
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = [
                    pool.submit(_process_key_group, akey, members)
                    for akey, members in by_key.items()
                ]
                for fut in as_completed(futures):
                    d, h, f = fut.result()
                    stats['downloaded'] += d
                    stats['hit_disk'] += h
                    stats['failed'] += f
    finally:
        if owned_service:
            svc.close()

    return stats


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='回填历史用户头像基线并可选下载本地缓存。')
    parser.add_argument('--batch-size', type=int, default=1000, help='每次批量 upsert 行数（默认 1000）')
    parser.add_argument('--dry-run', action='store_true', help='仅统计扫描结果，不写数据库也不下载文件')
    parser.add_argument('--cache-local', action='store_true', help='回填后同步下载本地头像缓存')
    parser.add_argument('--only-multi-avatar', action='store_true', help='本地缓存仅处理已有多张历史头像的用户')
    parser.add_argument('--limit', type=int, default=None, help='最多下载缓存多少条待缓存记录')
    parser.add_argument('--concurrency', type=int, default=4, help='本地下载并发数（默认 4）')
    parser.add_argument('--delay', type=float, default=0.02, help='单线程每次网络下载后的停顿秒数（默认 0.02）')
    args = parser.parse_args(argv)

    data_service = DataService()
    try:
        t0 = time.monotonic()
        db_stats = backfill_avatar_history_db(
            data_service,
            batch_size=max(1, args.batch_size),
            dry_run=args.dry_run,
        )
        print(f"DB backfill completed in {time.monotonic() - t0:.2f}s: {db_stats}")

        if args.cache_local and not args.dry_run:
            t1 = time.monotonic()
            cache_stats = cache_pending_avatars(
                data_service,
                only_multi_avatar=args.only_multi_avatar,
                limit=args.limit,
                concurrency=args.concurrency,
                delay_seconds=max(0.0, args.delay),
            )
            print(f"Local cache completed in {time.monotonic() - t1:.2f}s: {cache_stats}")
    finally:
        data_service.close_session()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
